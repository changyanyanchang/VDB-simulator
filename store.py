"""Independent, durable model of the synthetic platform. No project SQLite imports."""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime
from decimal import Decimal
from functools import partial
from pathlib import Path
from uuid import uuid4

from conversion import ConversionFailure, ERROR_TYPES, VALIDATORS, json_value
from coordinate_models import SYNTHETIC_SURVEY_ORIGINS, crs_code, index_survey_origins, reproject_wellheads
from fixtures import seed_resources
from site_fixtures import SITE_RESOURCE, geoscope_catalog, site_sample, validate_producer_file
from scene_mapping import convert_source_slice, make_source_slice
from protocol_io import ContractError, filename, integer, require, shape, string, strings

SOFTWARE = "paleo-vdb-fixture"
VERSION = "1.0.0"
RECIPIENT = "sim-reader"
SCENARIO = "sim-side-scenario"
SCENE_BATCH = "sim-scene-batch-1"
PACKAGE = "sim-package-1"
PROJECT = "sim-project"


def uid(prefix):
    return prefix + "-" + uuid4().hex


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def page(rows, current, size):
    require(0 < integer(size) <= 1000 and integer(current), "invalid page")
    first = (current - 1) * size
    return {"current": current, "size": size, "total": len(rows), "pages": (len(rows)+size-1)//size,
            "records": rows[first:first + size]}


class Platform:
    def __init__(self, root, prepublish, profile="standard", scene_batch=SCENE_BATCH, failed_scene_resources=(),
                 required_metadata=False,conversion_fault=None,multipart_numbers="integer",strata_members=(),
                 survey_origins=None):
        require(profile in ("standard", "site-sample", "geoscope-catalog"), "unknown registration profile")
        self.profile = profile
        self.site_producer = profile in ("site-sample", "geoscope-catalog")
        self.scene_batch = string(scene_batch)
        self.failed_scene_resources = set(failed_scene_resources)
        self.required_metadata = required_metadata
        self.conversion_fault = conversion_fault
        require(not conversion_fault or conversion_fault in ERROR_TYPES,"unknown protocol failure code")
        self.multipart_numbers = multipart_numbers
        self.strata_members = tuple(filename(name) for name in strata_members)
        require(not self.strata_members or (len(self.strata_members)==2 and len(set(self.strata_members))==2),
                "local stratigraphy manifest requires two distinct member names")
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "simulator.sqlite"
        require(self.path.exists() or not any(self.root.iterdir()), "use an empty or existing simulator directory")
        self.blobs = self.root / "blobs"
        self.blobs.mkdir(exist_ok=True)
        with self.session() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,name TEXT,sha TEXT,size INTEGER);
            CREATE TABLE IF NOT EXISTS staged_uploads(file_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS resources(id TEXT PRIMARY KEY,type TEXT,body TEXT,files TEXT,
                                                 package TEXT,project TEXT,created TEXT,source TEXT,visible INTEGER);
            CREATE TABLE IF NOT EXISTS logs(id TEXT PRIMARY KEY,resource TEXT,type TEXT,files TEXT,
                        direction TEXT,checks INTEGER DEFAULT 0,submission TEXT,body TEXT,receivers TEXT);
            CREATE TABLE IF NOT EXISTS conversion_results(
                log_id TEXT PRIMARY KEY REFERENCES logs(id),state TEXT NOT NULL,error_type TEXT NOT NULL,message TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS conversion_inputs(log_id TEXT NOT NULL,ordinal INTEGER NOT NULL,
                         file_id TEXT NOT NULL,PRIMARY KEY(log_id,ordinal));
            CREATE VIEW IF NOT EXISTS converted_uploads AS
                SELECT l.* FROM logs l JOIN conversion_results o ON o.log_id=l.id
                WHERE l.direction='up' AND o.state='SUCCESS';
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,name TEXT,size INTEGER,width INTEGER,merged INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS parts(id TEXT,number INTEGER,sha TEXT,size INTEGER,PRIMARY KEY(id,number));
            CREATE TABLE IF NOT EXISTS scene(batch TEXT,resource TEXT,status TEXT,PRIMARY KEY(batch,resource));
            CREATE TABLE IF NOT EXISTS scene_inputs(resource TEXT PRIMARY KEY,source_sha TEXT,fixture_sha TEXT);
            CREATE TABLE IF NOT EXISTS scene_files(batch TEXT,resource TEXT,source_sha TEXT,output_sha TEXT,
                                                   PRIMARY KEY(batch,resource));
            CREATE TABLE IF NOT EXISTS recipient_download(log_id TEXT PRIMARY KEY);
            """)
            old = db.execute("SELECT value FROM config WHERE key='version'").fetchone()
            require(old is None or old[0] == "1", "incompatible simulator state")
            db.execute("INSERT OR IGNORE INTO config VALUES('version','1')")
            if "completed" not in {col[1] for col in db.execute("PRAGMA table_info(logs)")}:
                db.execute("ALTER TABLE logs ADD COLUMN completed TEXT NOT NULL DEFAULT ''")
            if "request_crs" not in {col[1] for col in db.execute("PRAGMA table_info(logs)")}:
                db.execute("ALTER TABLE logs ADD COLUMN request_crs TEXT NOT NULL DEFAULT ''")
            if "detail" not in {col[1] for col in db.execute("PRAGMA table_info(scene)")}:
                db.execute("ALTER TABLE scene ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
            existing_profile = db.execute("SELECT value FROM config WHERE key='profile'").fetchone()
            # State directories created before profiles existed always use the standard model.
            previous_profile = existing_profile[0] if existing_profile else ("standard" if old else profile)
            require(previous_profile == profile, "state was created with a different registration profile")
            db.execute("INSERT OR IGNORE INTO config VALUES('profile',?)", (profile,))
            saved_origins = db.execute("SELECT value FROM config WHERE key='survey_origins'").fetchone()
            if survey_origins is None:
                survey_origins = (json.loads(saved_origins[0], parse_float=Decimal) if saved_origins else
                                  SYNTHETIC_SURVEY_ORIGINS if profile=="standard" else [])
            self.survey_origins = index_survey_origins(survey_origins)
            if saved_origins:
                require(index_survey_origins(json.loads(saved_origins[0], parse_float=Decimal)) == self.survey_origins,
                        "state was created with different survey origins")
            db.execute("INSERT OR IGNORE INTO config VALUES('survey_origins',?)", (json_value(survey_origins),))
            if not db.execute("SELECT 1 FROM config WHERE key='tracked_uploads'").fetchone():
                # Existing v1 states contain seeds, previously converted source files,
                # and ordinary/multipart uploads. Recover outstanding sender file IDs.
                sources={fid for sql in ("SELECT files FROM resources", "SELECT files FROM logs WHERE direction='down'")
                         for row in db.execute(sql) for fid in json.loads(row[0])}
                uploads={fid for row in db.execute("SELECT files FROM logs WHERE direction='up'") for fid in json.loads(row[0])}
                uploads.update(row[0] for row in db.execute("SELECT id FROM files") if row[0] not in sources)
                db.executemany("INSERT OR IGNORE INTO staged_uploads VALUES(?)",((fid,) for fid in uploads))
                db.execute("INSERT INTO config VALUES('tracked_uploads','1')")
            self.seeds = [site_sample()] if self.site_producer else seed_resources()
            require(self.failed_scene_resources <= {s["resourceId"] for s in self.seeds if s["scene"]},
                    "unknown scene-failure fixture")
            self.type_codes = {s["typeId"]: s["typeCode"] for s in self.seeds}
            initial_push = []
            for item in self.seeds:
                rid = item["resourceId"]
                data = item["content"]
                sha = hashlib.sha256(data).hexdigest()
                require(sha == item["sha256"], "fixture digest mismatch")
                if item["scene"]:
                    stored_source=db.execute("SELECT fixture_sha FROM scene_inputs WHERE resource=?", (rid,)).fetchone()
                    if not stored_source or stored_source[0]!=sha:
                        source_bytes=make_source_slice(item)
                        source_sha=self.store_bytes(source_bytes)
                        db.execute("INSERT OR REPLACE INTO scene_inputs VALUES(?,?,?)",(rid,source_sha,sha))
                old_resource = db.execute("SELECT files FROM resources WHERE id=?", (rid,)).fetchone()
                if old_resource:
                    old_file_ids = json.loads(old_resource["files"])
                    old_file = db.execute("SELECT sha FROM files WHERE id=?", (old_file_ids[0],)).fetchone()
                    if old_file and old_file["sha"] == sha:
                        continue
                    if (old_file and item["scene"] and stored_source and stored_source[0] == sha and
                        db.execute("SELECT 1 FROM scene_files WHERE resource=? AND output_sha=?",
                                   (rid, old_file["sha"])).fetchone()):
                        # A published scene may have added documented fields to the original slice.
                        continue
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    path = Path(tmp) / "seed"
                    path.write_bytes(data)
                    self.save_blob(path, sha)
                fid = uid("file")
                db.execute("INSERT INTO files VALUES(?,?,?,?)", (fid, item["fileName"], sha, len(data)))
                row = {k: item[k] for k in ("resourceId", "resourceName", "typeId", "typeCode", "dataType", "bo", "bot", "crs")}
                if old_resource:
                    # Already issued logs retain the original IDs and their immutable files.
                    db.execute("UPDATE resources SET files=?,body=? WHERE id=?", (json.dumps([fid]), json.dumps(row), rid))
                    continue
                db.execute("INSERT INTO resources VALUES(?,?,?,?,?,?,?,?,?)",
                           (rid, row["typeId"], json.dumps(row), json.dumps([fid]), PACKAGE, PROJECT, now(), "sim-source",
                            int(not item["scene"])))
                if prepublish and item["scene"]:
                    initial_push.append({"id":rid,"typeId":item["typeId"]})
            if initial_push:
                self.push(db,{"scenarioId":SCENARIO,"dataSource":"sim-source","dtoList":initial_push})
            for old_log in db.execute("SELECT l.* FROM logs l LEFT JOIN conversion_results o ON o.log_id=l.id "
                                      "WHERE l.checks>=3 AND o.log_id IS NULL"):
                self.conversion_result(db, old_log)

    @contextmanager
    def session(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def save_blob(self, path, sha):
        dest = self.blobs / sha
        if not dest.exists():
            os.replace(path, dest)
        return dest

    def store_bytes(self, data):
        sha=hashlib.sha256(data).hexdigest()
        if not (self.blobs/sha).is_file():
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                path=Path(tmp)/"data"
                path.write_bytes(data)
                self.save_blob(path,sha)
        return sha

    def validator_for(self, code, source_crs):
        validator = VALIDATORS.get(code)
        if code == "VDB_4" and source_crs:
            try:
                crs = crs_code(source_crs)
            except ConversionFailure:
                return validator  # no confirmed origin in this CRS
            return partial(validator, survey_origins=self.survey_origins.get(crs))
        return validator

    def validated_blob(self, path, validator):
        if not validator(path):
            return path
        # Keep the received file immutable. Stream the corrected array to a
        # new content-addressed blob only when a registered conversion applies.
        return self.write_converted_blob(lambda output: validator(path, output=output))

    def write_converted_blob(self, write):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            converted = Path(folder) / "normalized.json"
            with converted.open("w", encoding="utf-8", newline="\n") as output:
                write(output)
            digest = hashlib.sha256()
            with converted.open("rb") as content:
                while block := content.read(1024 * 1024):
                    digest.update(block)
            return self.save_blob(converted, digest.hexdigest())

    def models(self, direction="download"):
        if self.profile == "geoscope-catalog":
            return geoscope_catalog()
        models = {}
        for item in self.seeds:
            if not item[direction]:
                continue
            tid = item["typeId"]
            typename = "井分层" if self.profile=="site-sample" else tid
            model = models.setdefault(tid, {"typeId": tid, "typeCode": item["typeCode"], "typeName": typename,
                "typePath": "/sim/" + tid, "isTable": int(item["dataType"] == "json"),
                "metaFeilds": [], "botPts": {}})
            if item["bot"] not in model["botPts"]:
                model["botPts"][item["bot"]] = [typename]
                fields = [{"metaCode":"reviewRef","metaName":"Synthetic review reference","metaDataType":"string",
                           "metaDataValue":None,"required":True}] if self.required_metadata and direction=="upload" else []
                model["metaFeilds"].append({"bot":item["bot"],"ptCode":item["typeCode"],"metaDataDtos":fields})
        return list(models.values())

    def listing(self, db, query, software=SOFTWARE):
        shape(query, ("bot","current","size","types"),
              ("bos","projectId","packageId","startTime","endTime","source","creator","resourceName"))
        string(query["bot"])
        types = strings(query["types"])
        require(set(types) <= {m["typeId"] for m in self.models()}, "unauthorized types")
        objects = strings(query["bos"]) if "bos" in query else []
        result = []
        for r in db.execute("SELECT * FROM resources WHERE visible=1 ORDER BY id"):
            item = json.loads(r["body"])
            if item["bot"] != query["bot"] or r["type"] not in types or (objects and item["bo"] not in objects):
                continue
            if any(query.get(k) and query[k] != r[col] for k,col in (("projectId","project"),("packageId","package"))):
                continue
            if query.get("source") and query["source"] not in (r["source"],software):
                continue
            if query.get("creator") not in (None,"","sim-user") or query.get("resourceName","") not in item["resourceName"]:
                continue
            if query.get("startTime","") > r["created"] or (query.get("endTime") and query["endTime"] < r["created"]):
                continue
            result.append({**item,"creator":"sim-user","source":software,"createTime":r["created"],
                           "typeName":"井分层" if self.site_producer else item["typeId"],
                           "workArea":"" if self.site_producer else "Synthetic work area",
                           "vdbFileId":json.loads(r["files"])[0],"epObject":item["bo"],"epObjectType":item["bot"]})
        if self.site_producer and not query.get("packageId"):
            result = [row for row in result for _ in range(2)]
        return page(result, query["current"], query["size"])

    def convert(self, db, body):
        shape(body, ("bot","typeId","resources"), ("crs",))
        require(isinstance(body["resources"], list) and body["resources"], "resources required")
        result = []
        seen = set()
        for item in body["resources"]:
            shape(item, ("resourceId",), ("bo","bot","resourceName"))
            rid = string(item["resourceId"])
            require(rid not in seen, "duplicate resource")
            seen.add(rid)
            r = db.execute("SELECT * FROM resources WHERE id=? AND type=? AND visible=1",(rid,body["typeId"])).fetchone()
            require(r and json.loads(r["body"])["bot"] == body["bot"], "resource outside requested dataset")
            require(all(item[k] == json.loads(r["body"])[k] for k in ("bo","bot","resourceName") if k in item),
                    "resource identity mismatch")
            lid = uid("log")
            crs=body.get("crs","")
            require(isinstance(crs,str),"invalid target CRS")
            db.execute("INSERT INTO logs(id,resource,type,files,direction,request_crs) VALUES(?,?,?,?,'down',?)",
                       (lid,rid,r["type"],r["files"],crs))
            result.append({"resourceId":rid,"logId":lid})
        return result

    def conversion_result(self, db, log):
        previous = db.execute("SELECT * FROM conversion_results WHERE log_id=?", (log["id"],)).fetchone()
        if previous:
            return previous
        inputs = json.loads(log["files"])
        db.executemany("INSERT OR IGNORE INTO conversion_inputs(log_id,ordinal,file_id) VALUES(?,?,?)",
                       ((log["id"], n, fid) for n, fid in enumerate(inputs)))
        state, error_type, message = "SUCCESS", "", ""
        db.execute("SAVEPOINT conversion_files")
        try:
            if self.conversion_fault:
                raise ConversionFailure(self.conversion_fault, "Simulated exchange diagnostic: "+self.conversion_fault)
            type_code = self.type_codes.get(log["type"])
            seed = next((s for s in self.seeds if s["typeId"]==log["type"]), {})
            source_crs = seed.get("crs", "") if log["direction"]=="down" else json.loads(log["body"]).get("crs", "")
            validator = self.validator_for(type_code, source_crs)
            if self.site_producer and log["direction"] == "down" and log["resource"] == SITE_RESOURCE:
                validator = validate_producer_file
            if validator is None:
                raise ConversionFailure("DataModelMappingMissError", "No conversion model registered for dataset")
            converted = []
            for fid in inputs:
                f = db.execute("SELECT name,sha,size FROM files WHERE id=?", (fid,)).fetchone()
                if not f or not (self.blobs / f["sha"]).is_file():
                    raise ConversionFailure("DataFileDownloadError", "Conversion input unavailable")
                path = self.blobs / f["sha"]
                if path.stat().st_size != f["size"]:
                    raise ConversionFailure("DataFileDownloadError", "Conversion input incomplete")
                digest = hashlib.sha256()
                with path.open("rb") as source:
                    while block := source.read(1024 * 1024):
                        digest.update(block)
                if digest.hexdigest() != f["sha"]:
                    raise ConversionFailure("DataFileDownloadError", "Conversion input checksum differs")
                converted_path=self.validated_blob(path,validator)
                converted_path=self.convert_coordinates(log,converted_path,validator)
                output=fid
                if converted_path!=path or log["direction"]=="down":
                    # The file resource in §4.8 and the post-conversion file in
                    # §4.10 are independent identities even if their bytes match.
                    output=uid("converted-file")
                    db.execute("INSERT INTO files VALUES(?,?,?,?)",
                               (output,f["name"],converted_path.name,converted_path.stat().st_size))
                converted.append(output)
            if converted != inputs:
                db.execute("UPDATE logs SET files=? WHERE id=?",(json.dumps(converted),log["id"]))
        except ConversionFailure as exc:
            state, error_type, message = "FAIL", exc.code, str(exc)
        except UnicodeError:
            state, error_type, message = "FAIL", "SoftFileParseError", "Invalid exchange text encoding"
        except OSError:
            state, error_type, message = "FAIL", "DataFileServerError", "Conversion storage unavailable"
        if state == "FAIL":
            db.execute("ROLLBACK TO conversion_files")
        db.execute("RELEASE conversion_files")
        db.execute("INSERT INTO conversion_results VALUES(?,?,?,?)", (log["id"],state,error_type,message))
        db.execute("UPDATE logs SET checks=?,completed=? WHERE id=?", (3 if state == "SUCCESS" else 2, now(), log["id"]))
        return db.execute("SELECT * FROM conversion_results WHERE log_id=?", (log["id"],)).fetchone()

    def convert_coordinates(self,log,path,validator):
        # The sender supplies the source CRS on upload and requests a target CRS
        # on download. A missing CRS keeps the local model's registered default.
        requested=(log["request_crs"] if log["direction"]=="down" else json.loads(log["body"]).get("crs",""))
        if not requested:
            return path
        seed=next(s for s in self.seeds if s["typeId"]==log["type"])
        default=seed["crs"] or "EPSG:4326"
        if requested==default:
            return path
        requested,registered=crs_code(requested),crs_code(default)
        if requested==registered:
            return path
        if self.type_codes[log["type"]]!="VDB_1":
            raise ConversionFailure("DataModelMappingMissError","No coordinate transformation registered for this dataset")
        source,target=(registered,requested) if log["direction"]=="down" else (requested,registered)
        output=self.write_converted_blob(partial(reproject_wellheads,path,source,target))
        validator(output)
        return output

    def statuses(self, db, ids):
        ids = strings(ids)
        # Concurrent polls must advance an individual log only once per request.
        db.execute("BEGIN IMMEDIATE")
        result = []
        for lid in reversed(ids):
            r = db.execute("SELECT * FROM logs WHERE id=?", (lid,)).fetchone()
            require(r, "unknown conversion log")
            item = {"id":lid,"resourceId":r["resource"],"typeId":r["type"]}
            if r["checks"] < 2:
                item["statusCode"] = ("WAIT", "PROCESS")[r["checks"]]
                db.execute("UPDATE logs SET checks=checks+1 WHERE id=?", (lid,))
            else:
                outcome = self.conversion_result(db, r)
                item["statusCode"] = outcome["state"]
                if outcome["state"] == "SUCCESS":
                    files = db.execute("SELECT files FROM logs WHERE id=?", (lid,)).fetchone()[0]
                    item["fileId"] = json.loads(files)[0]
                else:
                    item.update(errorType=outcome["error_type"], errMsg=outcome["message"])
            result.append(item)
        return result

    def upload(self, db, part):
        name,path,size,sha = part
        require(0 < size < 4_000_000_000, "ordinary upload outside fixture profile")
        fid = uid("file")
        self.save_blob(path,sha)
        db.execute("INSERT INTO files VALUES(?,?,?,?)",(fid,name,sha,size))
        db.execute("INSERT INTO staged_uploads VALUES(?)",(fid,))
        return fid

    def task(self, db, body):
        shape(body, ("fileName","totalSize","partSize"), ("fileId",))
        def field(key):
            n=body[key]
            if self.multipart_numbers=="string":
                require(isinstance(n,str) and n.isascii() and n.isdigit() and len(n)<=19,"expected decimal byte string")
                n=int(n)
            require(integer(n)<=2**63-1,"multipart byte range exceeded")
            return n
        name, size, width = filename(body["fileName"]), field("totalSize"), field("partSize")
        count=(size+width-1)//width
        require(count<=65536 and width<=200*1024*1024, "part plan beyond local test budget")
        if "fileId" in body:
            fid=string(body["fileId"])
            old=db.execute("SELECT * FROM tasks WHERE id=?",(fid,)).fetchone()
            require(old and (old["name"],old["size"],old["width"])==(name,size,width), "changed multipart plan")
            if old["merged"]:
                return {"id":fid,"isMerge":True}
        else:
            fid=uid("multipart")
            db.execute("INSERT INTO tasks(id,name,size,width) VALUES(?,?,?,?)",(fid,name,size,width))
        present={r[0] for r in db.execute("SELECT number FROM parts WHERE id=?",(fid,))}
        return {"id":fid,"isMerge":False,"parts":[{"partNumber":n,"uploaded":n in present} for n in range(1,count+1)]}

    def part(self, db, body):
        fid=string(body["fileId"])
        require(body["partNumber"].isascii() and body["partNumber"].isdigit(), "invalid part number")
        number=integer(int(body["partNumber"]))
        task=db.execute("SELECT * FROM tasks WHERE id=?",(fid,)).fetchone()
        require(task and not task["merged"],"unknown or merged task")
        _,path,size,sha=body["partData"]
        require(size>0 and size==min(task["width"],task["size"]-(number-1)*task["width"]), "wrong part length")
        old=db.execute("SELECT sha FROM parts WHERE id=? AND number=?",(fid,number)).fetchone()
        require(old is None or old[0]==sha,"conflicting part content")
        self.save_blob(path,sha)
        db.execute("INSERT OR IGNORE INTO parts VALUES(?,?,?,?)",(fid,number,sha,size))
        return True

    def merge(self, db, body, folder):
        shape(body,("fileId",))
        fid=string(body["fileId"])
        task=db.execute("SELECT * FROM tasks WHERE id=?",(fid,)).fetchone()
        require(task,"unknown multipart task")
        if not task["merged"]:
            path=Path(folder)/"merged"
            actual=0
            digest=hashlib.sha256()
            with path.open("xb") as out:
                for number,r in enumerate(db.execute("SELECT * FROM parts WHERE id=? ORDER BY number",(fid,)),1):
                    require(number==r["number"],"missing part")
                    with (self.blobs/r["sha"]).open("rb") as inp:
                        while block:=inp.read(1024*1024):
                            out.write(block)
                            digest.update(block)
                            actual+=len(block)
            require(actual==task["size"],"missing part")
            sha=digest.hexdigest()
            self.save_blob(path,sha)
            db.execute("INSERT INTO files VALUES(?,?,?,?)",(fid,task["name"],sha,actual))
            db.execute("INSERT INTO staged_uploads VALUES(?)",(fid,))
            db.execute("UPDATE tasks SET merged=1 WHERE id=?",(fid,))
        return "merged"

    def submit(self,db,body):
        shape(body,("resourceList",),("receivers",))
        people=strings(body["receivers"]) if "receivers" in body else []
        require(set(people) <= {RECIPIENT}, "unknown recipient")
        rows=body["resourceList"]
        require(isinstance(rows,list) and 0<len(rows)<=128,"invalid resource list")
        models={m["typeId"]:m for m in self.models("upload")}
        batch=uid("result-package")
        logs=[]
        seen=set()
        for item in rows:
            shape(item,("bo","bot","fileIds","resourceId","resourceName","typeId"),
                  ("workArea","epObject","epObjectType","crs","resourceDesc","metadatas"))
            for k in ("bo","bot","fileIds","resourceId","resourceName","typeId"):
                string(item[k])
            model=models.get(item["typeId"])
            require(model and item["bot"] in model["botPts"], "dataset or object type not authorized")
            provided=item.get("metadatas",[])
            require(isinstance(provided,list), "expected metadata list")
            if self.required_metadata:
                require(len(provided)==1, "registered review metadata required")
                meta=provided[0]
                shape(meta,("metaCode","metaDataValue"),("required","metaDataType","metaName"))
                require(meta["metaCode"]=="reviewRef" and isinstance(meta["metaDataValue"],str)
                        and meta["metaDataValue"].strip() and meta.get("metaDataType","string")=="string"
                        and meta.get("required",True) is True, "invalid registered review metadata")
            else:
                require(not provided, "fixture model has no registered metadata fields")
            rid=item["resourceId"]
            require(rid not in seen,"duplicate resource")
            seen.add(rid)
            files=strings(item["fileIds"].split(","))
            member_names=[]
            for fid in files:
                member=db.execute("SELECT f.name FROM files f JOIN staged_uploads u ON u.file_id=f.id WHERE f.id=?",
                                  (fid,)).fetchone()
                require(member,"file was not uploaded or merged for this registration")
                member_names.append(member["name"])
            if model["typeCode"]=="VDB_3" and self.strata_members:
                require(tuple(member_names)==self.strata_members,"resources must match the registered ordered member manifest")
            else:
                require(len(files)==1,"multiple members require a registered dataset manifest")
            lid=uid("log")
            db.execute("INSERT INTO logs(id,resource,type,files,direction,submission,body,receivers) VALUES(?,?,?,?,'up',?,?,?)",
                       (lid,rid,item["typeId"],json.dumps(files),batch,json.dumps(item),json.dumps(people)))
            logs.append(lid)
        return list(reversed(logs))

    def push(self,db,body,software=SOFTWARE):
        # Isolated fixture explicitly selects the request-image variant of §4.23.
        shape(body,("dataSource","dtoList","scenarioId"),("projectId","receivers","software","localMapping"))
        require(string(body["dataSource"])=="sim-source","unknown synthetic scene data source")
        require(body["scenarioId"]==SCENARIO and body.get("projectId",PROJECT)==PROJECT and
                body.get("software",software)==software,"unknown synthetic scenario")
        if "receivers" in body:
            require(set(strings(body["receivers"])) <= {RECIPIENT}, "unknown scene recipient")
        require("localMapping" not in body or isinstance(body["localMapping"], bool),"localMapping must be boolean")
        require(isinstance(body["dtoList"],list) and body["dtoList"],"dtoList must be an array")
        allowed = {s["resourceId"]: s for s in self.seeds if s["scene"]}
        seen = set()
        for item in body["dtoList"]:
            shape(item,("id","typeId"),("crs","inputFormat"))
            rid=string(item["id"])
            seed=allowed.get(rid)
            require(seed and seed["typeId"] == item["typeId"], "dataset not registered for scene push")
            require(rid not in seen, "duplicate resource in scene push")
            seen.add(rid)
            if "inputFormat" in item:
                form = string(item["inputFormat"]).lower()
                require(form == seed["dataType"] or (seed["dataType"] == "sgy" and form in ("seg-y","segy")),
                        "input format differs from registered scene format")
            r=db.execute("SELECT * FROM resources WHERE id=? AND type=?",(rid,item["typeId"])).fetchone()
            require(r,"unknown synthetic source slice")
            detail = ""
            try:
                if rid in self.failed_scene_resources:
                    raise ConversionFailure("TransRecordsError","Synthetic source transformation failed")
                source_sha=db.execute("SELECT source_sha FROM scene_inputs WHERE resource=?",(rid,)).fetchone()[0]
                raw=(self.blobs/source_sha).read_bytes()
                if hashlib.sha256(raw).hexdigest()!=source_sha:
                    raise ConversionFailure("DataFileDownloadError","Synthetic source slice digest changed")
                output=convert_source_slice(seed,raw)
                output_sha=self.store_bytes(output)
                validator=self.validator_for(seed["typeCode"],item.get("crs",seed["crs"]))
                output_sha=self.validated_blob(self.blobs/output_sha,validator).name
                if item.get("crs"):
                    source_crs,target_crs=crs_code(item["crs"]),crs_code(seed["crs"] or "EPSG:4326")
                    if source_crs!=target_crs:
                        if seed["typeCode"]!="VDB_1":
                            raise ConversionFailure("DataModelMappingMissError","Scene coordinate conversion not registered")
                        output_sha=self.write_converted_blob(
                            partial(reproject_wellheads,self.blobs/output_sha,source_crs,target_crs)).name
                        validator(self.blobs/output_sha)
                current_id=json.loads(r["files"])[0]
                current_file=db.execute("SELECT sha FROM files WHERE id=?",(current_id,)).fetchone()
                if current_file["sha"]!=output_sha:
                    fid=uid("scene-file")
                    db.execute("INSERT INTO files VALUES(?,?,?,?)",
                               (fid,seed["fileName"],output_sha,(self.blobs/output_sha).stat().st_size))
                    db.execute("UPDATE resources SET files=? WHERE id=?",(json.dumps([fid]),rid))
                db.execute("UPDATE resources SET visible=1,created=? WHERE id=? AND visible=0",(now(),rid))
                db.execute("INSERT OR REPLACE INTO scene_files VALUES(?,?,?,?)",(self.scene_batch,rid,source_sha,output_sha))
            except ConversionFailure as exc:
                detail=exc.code+": "+str(exc)
            except OSError:
                detail="DataFileDownloadError: synthetic source slice unavailable"
            db.execute("INSERT OR REPLACE INTO scene(batch,resource,status,detail) VALUES(?,?,?,?)",
                       (self.scene_batch,rid,"FAIL" if detail else "SUCCESS",detail))
        return True
