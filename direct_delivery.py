"""A separately registered software session reads only explicitly addressed results."""
import json

from protocol_io import require, shape, string, strings
from store import PROJECT, RECIPIENT, page, uid


def directed(db):
    return [row for row in db.execute("SELECT * FROM converted_uploads ORDER BY submission,id")
            if RECIPIENT in json.loads(row["receivers"])]


def package_rows(db, software, version):
    batches = {}
    for row in directed(db):
        batches.setdefault(row["submission"], row["completed"])
    return [{"id": batch, "packageName": "Synthetic directed results", "software": software, "creator": "sim-user",
             "softwareVerison":version,"createDate":at} for batch,at in batches.items()]


def listing(db, platform, query, source):
    shape(query, ("bot", "current", "size", "types"),
          ("bos", "projectId", "packageId", "startTime", "endTime", "source", "creator", "resourceName"))
    types = strings(query["types"])
    require(set(types) <= {model["typeId"] for model in platform.models("upload")}, "unauthorized shared dataset")
    objects = strings(query["bos"]) if "bos" in query else []
    candidates = []
    for row in directed(db):
        item = json.loads(row["body"])
        if (row["type"] not in types or item["bot"] != query["bot"] or (objects and item["bo"] not in objects)
                or query.get("packageId", row["submission"]) != row["submission"]
                or query.get("projectId", PROJECT) != PROJECT or query.get("source", source) != source
                or query.get("creator", "sim-user") != "sim-user"
                or query.get("resourceName", "") not in item["resourceName"]
                or query.get("startTime", "") > row["completed"] or
                (query.get("endTime") and query["endTime"] < row["completed"])):
            continue
        seed = next(s for s in platform.seeds if s["typeId"] == row["type"])
        candidates.append({**{k: item[k] for k in ("resourceId", "resourceName", "typeId", "bo", "bot")},
                           "crs": item.get("crs",""), "typeCode": seed["typeCode"], "dataType": seed["dataType"]})
    return page(candidates, query["current"], query["size"])


def convert(db, body):
    shape(body, ("bot", "typeId", "resources"), ("crs",))
    require(isinstance(body["resources"], list) and body["resources"], "resources required")
    rows = directed(db)
    seen = set()
    results = []
    for selection in body["resources"]:
        shape(selection, ("resourceId",), ("resourceName", "bo", "bot"))
        rid = string(selection["resourceId"])
        require(rid not in seen, "duplicate delivery selection")
        seen.add(rid)
        matches = [row for row in rows if row["resource"] == rid and row["type"] == body["typeId"]]
        require(len(matches) == 1, "result not directed to this recipient or resource ID ambiguous")
        row = matches[0]
        require(len(json.loads(row["files"]))==1,"no registered direct-download member selection for this multi-file result")
        item = json.loads(row["body"])
        require(body["bot"] == item["bot"] and all(selection[k] == item[k] for k in selection),
                "directed resource identity mismatch")
        lid = uid("recipient-log")
        crs=body.get("crs","")
        require(isinstance(crs,str),"invalid target CRS")
        db.execute("INSERT INTO logs(id,resource,type,files,direction,request_crs) VALUES(?,?,?,?,'down',?)",
                   (lid,rid,row["type"],row["files"],crs))
        db.execute("INSERT INTO recipient_download VALUES(?)",(lid,))
        results.append({"resourceId": rid, "logId": lid})
    return results


def check_log_role(db, ids, recipient):
    for lid in strings(ids):
        is_recipient = db.execute("SELECT 1 FROM recipient_download WHERE log_id=?", (lid,)).fetchone() is not None
        require(is_recipient == recipient, "conversion log belongs to another session")


def downloadable(db, fid):
    rows = db.execute("SELECT l.files FROM logs l JOIN recipient_download r ON l.id=r.log_id "
                      "JOIN conversion_results c ON l.id=c.log_id WHERE c.state='SUCCESS'")
    return any(fid in json.loads(row["files"]) for row in rows)
