"""Start the local-only VDB protocol fixture and its isolated workstation helper."""
import argparse
import hmac
import json
import os
import secrets
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from decimal import Decimal
from contextlib import nullcontext
from urllib.parse import parse_qs, quote, unquote, urlsplit
import direct_delivery
from conversion import ERROR_TYPES
from desktop_lock import desktop_lock
from reference_data import crs_lookup, dataset_mappings, dropdown, item_mappings
from local_access import LocalAccess, ROUTES as CEC_ROUTES

from protocol_io import ContractError, MultipartReader, integer, length, read_json, require, shape
from store import PACKAGE, PROJECT, RECIPIENT, SCENARIO, SCENE_BATCH, SOFTWARE, VERSION, Platform, page

PREFIX="/vdb/sim"
# Simulated collaborative-platform sign-in, with no relation to real credentials.
LOCAL_PLATFORM_SESSION="synthetic-collaboration-session-v1"
PLATFORM_SOFTWARE="paleo-vdb-receiver"
FIXTURE_LOGIN="sim-workstation-operator"


class LocalServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,port):
        self.tls_context=None
        super().__init__(("127.0.0.1",port),Handler)

    def process_request_thread(self, request, client_address):
        if self.tls_context is not None:
            access=self.simulator.access
            if access is not None and not access.tunnel_open():
                # A workstation with no simulated route cannot negotiate business TLS.
                self.shutdown_request(request)
                return
            try:
                request.settimeout(10)
                request=self.tls_context.wrap_socket(request, server_side=True)
            except OSError:
                self.shutdown_request(request)
                return
        super().process_request_thread(request, client_address)


class Simulator:
    def __init__(self,directory,prepublish,lose_first,delegated_ticket=None,profile="standard",
                 mapping_body="array",crs_parameters="query",software=SOFTWARE,version=VERSION,
                 scene_batch=SCENE_BATCH,failed_scene_resources=(),required_metadata=False,conversion_fault=None,
                 multipart_numbers="integer",strata_members=(),survey_origins=None):
        self.store=Platform(directory,prepublish,profile,scene_batch,failed_scene_resources,required_metadata,
                            conversion_fault,multipart_numbers,strata_members,survey_origins)
        self.software, self.version = software, version
        self.mapping_body, self.crs_parameters = mapping_body, crs_parameters
        self.lose_first=lose_first
        self.lock=threading.Lock()
        self.tickets={role:secrets.token_urlsafe(32) for role in ("workstation","platform","recipient")}
        self.granted=threading.Event()
        self.access=None
        self.local_login=FIXTURE_LOGIN
        self.wire_trace=None
        if os.environ.get("VDB_SIM_TEST_TRACE"):
            from protocol_evidence import WireTrace
            self.wire_trace=WireTrace(os.environ["VDB_SIM_TEST_TRACE"])
        self.provisioning=delegated_ticket is not None
        if self.provisioning:
            self.tickets["workstation"]=delegated_ticket
        else:
            self.granted.set()
        with self.store.session() as db:
            stored = db.execute("SELECT value FROM config WHERE key='registration'").fetchone()
            registration = json.dumps([software,version])
            require(not stored or stored[0]==registration,"state belongs to a different software registration")
            db.execute("INSERT OR IGNORE INTO config VALUES('registration',?)",(registration,))
            db.execute("""CREATE TABLE IF NOT EXISTS wire_audit(
                id INTEGER PRIMARY KEY,listener TEXT,role TEXT,method TEXT,route TEXT,outcome TEXT,
                request_bytes INTEGER,response_bytes INTEGER,duration_ms INTEGER)""")

    def consume_fault(self):
        with self.lock:
            take=self.lose_first
            self.lose_first=False
            return take


class Handler(BaseHTTPRequestHandler):
    # The fixture intentionally exposes no upstream transport and logs no headers.
    protocol_version="HTTP/1.0"
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.reply(None,405,1,"method not defined by this fixture profile")

    def reply(self,data,http=200,code=0,msg=""):
        body=json.dumps({"code":code,"data":data,"msg":msg},ensure_ascii=False).encode("utf-8")
        self.outcome="success" if http==200 and code==0 else "rejected"
        self.response_bytes=len(body)
        self.send_response(http)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self,method):
        started=time.monotonic()
        self.outcome="interrupted"
        self.response_bytes=0
        role="unauthenticated"
        route="unknown"
        try:
            state=self.server.simulator
            addr=urlsplit(self.path)
            require(not addr.scheme and not addr.netloc, "absolute target not allowed")
            params=parse_qs(addr.query,keep_blank_values=True)
            require(all(len(v)==1 for v in params.values()),"duplicate query parameter")
            query={k:v[0] for k,v in params.items()}
            if state.access is not None:
                if self.server.helper and addr.path=="/local-cec/status":
                    route=addr.path
                    require(method=="POST" and not query,"invalid test CEC request")
                    shape(read_json(self), ())
                    self.reply({"instanceId":state.instance_id, "base":state.base,
                                "tunnelOpen":state.access.tunnel_open()})
                    return
                if self.server.helper and addr.path in CEC_ROUTES:
                    route=addr.path
                    require(method=="POST" and not query,"invalid test CEC request")
                    self.reply(state.access.dispatch(route,read_json(self),state))
                    return
            if self.server.helper:
                require(method=="POST" and not query and addr.path in ("/getTicket","/save","/decryptTicket","/logout"),"unknown helper request")
                route=addr.path
                require(not self.headers.get("Ticket"),"Ticket header sent to helper")
                if route=="/logout":
                    self.reply(None,410,1,"workstation logout retired in V2.7")
                    return
                data=read_json(self)
                if route=="/decryptTicket":
                    shape(data,("ticket",))
                    require(state.granted.is_set() and isinstance(data["ticket"], str),"Credential not found")
                    token=data["ticket"].encode()
                    matched=next((k for k in ("workstation","recipient")
                                  if hmac.compare_digest(state.tickets[k].encode(),token)),None)
                    require(matched,"unknown workstation ticket")
                    self.reply({"software":state.software if matched=="workstation" else PLATFORM_SOFTWARE,
                                "softwareVersion":state.version,"loginName":FIXTURE_LOGIN if matched=="workstation" else RECIPIENT})
                    return
                if route=="/save":
                    require(state.provisioning,"no delegated test grant is pending")
                    shape(data,("domain","ticket","loginName"))
                    with (state.access.lock if state.access else state.lock):
                        require(state.access is None or state.access.connected,"local CEC tunnel is closed")
                        require(data["domain"]==state.base and data["loginName"]==FIXTURE_LOGIN
                                and isinstance(data["ticket"],str)
                                and hmac.compare_digest(data["ticket"].encode(),state.tickets["workstation"].encode()),
                                "grant does not match local simulation")
                        state.granted.set()
                    self.reply(None,msg="保存成功（Save success）")
                    return
                shape(data,("software","softwareVersion"))
                identities={state.software:"workstation", PLATFORM_SOFTWARE:"recipient"}
                require(isinstance(data["software"],str) and data["software"] in identities
                        and data["softwareVersion"]==state.version,"unregistered software")
                require(state.granted.is_set(),"Credential not found")
                self.reply({**data,"domain":state.base,"ticket":state.tickets[identities[data["software"]]]})
                return
            require(addr.path.startswith(PREFIX+"/"),"unknown request prefix")
            endpoint=addr.path[len(PREFIX):]
            # Never log query strings, incoming headers or arbitrary user paths.
            if endpoint.startswith("/exchange/downloadFile/"):
                route="/exchange/downloadFile/{fileId}"
            elif endpoint in ("/user/generateVDBTicket","/resource/modelResources","/exchange/packageNameList",
                    "/basic/sourceList","/basic/relatedSoftwareList","/user/getDeptTree","/exchange/getResourceList",
                    "/exchange/downloadResources","/exchange/getDownloadStatus","/exchange/uploadFile",
                    "/exchange/getMultipartlargefile","/exchange/multipartUploadlargefile","/exchange/mergeChunkedfiles",
                    "/exchange/saveResourceList","/exchangeResource/oioToSoftware","/pushDataMsg/resourceList",
                    "/exchange/searchAllPackageList","/exchange/getResourceListBySynergistic",
                    "/resource/pageBosByArea","/resource/pageBosByBot","/projectBoRelInfo/getProjectList",
                    "/crs/getCrsListByPage","/softScenarioMapping/queryDatasetMapping","/softScenarioMapping/queryDataItems"):
                route=endpoint
            if state.access is not None and not state.access.tunnel_open():
                self.reply(None,503,1,"local CEC tunnel is closed")
                return
            if (method,endpoint)==("GET","/user/generateVDBTicket"):
                shape(query,("software","softwareVersion"))
                require(query["software"] in (PLATFORM_SOFTWARE,state.software) and query["softwareVersion"]==state.version,"unknown simulated registration")
                if self.headers.get("Authorization")!="Bearer "+LOCAL_PLATFORM_SESSION:
                    self.reply(None,401,1,"synthetic platform session required")
                    return
                self.reply(state.tickets["platform"])
                return
            token=self.headers.get("Ticket","").encode("utf-8")
            role=next((k for k,v in state.tickets.items() if hmac.compare_digest(v.encode(),token)),None)
            if not role:
                self.reply(None,401,1,"local session expired or absent")
                return
            if state.access is not None and role in ("workstation","recipient") and not state.granted.is_set():
                self.reply(None,401,1,"workstation grant required")
                return
            if state.store.site_producer and role=="workstation" and (method,endpoint)==("POST","/basic/relatedSoftwareList"):
                self.reply(None,500,1,"simulated related-software service unavailable")
                return
            with state.store.session() as db:
                if method=="GET" and endpoint.startswith("/exchange/downloadFile/"):
                    require(not query,"unexpected download parameter")
                    self.download(db,unquote(endpoint.split("/")[-1]),role)
                    return
                result=self.operation(db,role,method,endpoint,query,state.store)
            # Emulate a committed POST whose reply never reached the workstation.
            if endpoint=="/exchange/saveResourceList" and state.consume_fault():
                self.outcome="committed-reply-interrupted"
                self.response_bytes=8
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length","100")
                self.end_headers()
                self.wfile.write(b'{"code":')
                self.wfile.flush()
                self.close_connection=True
                return
            self.reply(result)
        except (ContractError,ValueError,UnicodeError) as exc:
            self.reply(None,200,1,str(exc))
        except (ConnectionError,socket.timeout):
            self.close_connection=True
        except (OSError,sqlite3.Error):
            self.reply(None,500,1,"local simulator storage operation failed")
        finally:
            size=self.headers.get("Content-Length","0")
            declared=int(size) if size.isascii() and size.isdigit() and len(size)<19 else None
            if self.server.simulator.wire_trace:
                self.server.simulator.wire_trace.record(method,route,role,self.outcome)
            with self.server.simulator.store.session() as audit:
                audit.execute("INSERT INTO wire_audit(listener,role,method,route,outcome,request_bytes,response_bytes,duration_ms) "
                              "VALUES(?,?,?,?,?,?,?,?)",("helper" if self.server.helper else "platform",
                              role or "unauthenticated",method,route,self.outcome,declared,self.response_bytes,
                              round((time.monotonic()-started)*1000)))

    def download(self,db,fid,role):
        require(fid and "/" not in fid and "\\" not in fid,"invalid file identifier")
        f=db.execute("SELECT * FROM files WHERE id=?",(fid,)).fetchone()
        require(f,"unknown file")
        if role=="platform":
            require(any(fid in json.loads(row["files"]) for row in db.execute(
                "SELECT files FROM converted_uploads")), "result conversion incomplete")
        elif role=="recipient":
            require(direct_delivery.downloadable(db,fid),"file outside recipient conversion")
        else:
            own=db.execute("SELECT 1 FROM staged_uploads WHERE file_id=?",(fid,)).fetchone()
            completed=db.execute("SELECT l.files FROM logs l JOIN conversion_results c ON c.log_id=l.id "
                                 "WHERE l.direction='down' AND c.state='SUCCESS' "
                                 "AND NOT EXISTS(SELECT 1 FROM recipient_download d WHERE d.log_id=l.id)")
            require(own or any(fid in json.loads(row[0]) for row in completed),"file outside completed workstation conversion")
        self.send_response(200)
        self.send_header("Content-Type","application/octet-stream")
        self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+quote(f["name"],safe=""))
        self.send_header("Content-Length",str(f["size"]))
        self.end_headers()
        with (self.server.simulator.store.blobs/f["sha"]).open("rb") as fp:
            shutil.copyfileobj(fp,self.wfile,1024*1024)
        self.outcome="success"
        self.response_bytes=f["size"]

    @staticmethod
    def pagination(q):
        for k in ("current","size"):
            require(q[k].isdigit() and len(q[k])<=9,"invalid page")
        return integer(int(q["current"])),integer(int(q["size"]))

    def operation(self,db,role,method,ep,q,platform):
        state=self.server.simulator
        if (method,ep)==("GET","/softScenarioMapping/queryDatasetMapping"):
            return dataset_mappings(platform,q,state.software,state.version)
        if (method,ep)==("POST","/softScenarioMapping/queryDataItems"):
            require(not q,"unexpected mapping query parameter")
            return item_mappings(platform,read_json(self),state.mapping_body)
        if role=="platform":
            return self.collaboration(db,method,ep,q,platform)
        if method=="GET" and ep in ("/resource/pageBosByArea","/resource/pageBosByBot","/projectBoRelInfo/getProjectList"):
            return dropdown(platform,ep,q,RECIPIENT if role=="recipient" else FIXTURE_LOGIN)
        if (method,ep)==("POST","/crs/getCrsListByPage"):
            if state.crs_parameters=="body":
                require(not q,"CRS lookup configured for JSON body")
                return crs_lookup(read_json(self),True)
            require(length(self,0)==0,"CRS lookup configured for query parameters")
            return crs_lookup(q,False)
        if (method,ep)==("GET","/resource/modelResources"):
            shape(q,("upload",),("packageId","relatedSoftwareId"))
            require(q["upload"] in ("true","false"),"upload direction must be explicit")
            if role=="recipient":
                if q["upload"]=="true" or q.get("relatedSoftwareId"): return []
                models=platform.models("upload")
                if "packageId" in q:
                    types={r["type"] for r in direct_delivery.directed(db) if r["submission"]==q["packageId"]}
                    return [m for m in models if m["typeId"] in types]
                return models
            if q.get("packageId",PACKAGE)!=PACKAGE or q.get("relatedSoftwareId","sim-receiver")!="sim-receiver":
                return []
            return platform.models("upload" if q["upload"] == "true" else "download")
        if (method,ep)==("GET","/exchange/packageNameList"):
            shape(q,("current","size"),("software","creator"))
            rows=(direct_delivery.package_rows(db,state.software,state.version) if role=="recipient" else
                  [{"id":PACKAGE,"packageName":"Synthetic input","software":state.software,"creator":"sim-user",
                    "createDate":db.execute("SELECT MIN(created) FROM resources").fetchone()[0],
                    "softwareVerison":state.version}])
            if q.get("software",state.software) not in (state.software,"sim-source") or q.get("creator","sim-user")!="sim-user":
                rows=[]
            return page(rows,*self.pagination(q))
        require(not q,"unexpected query parameter")
        if (method,ep)==("GET","/basic/sourceList"):
            return [{"softwareId":"sim-source","softwareName":"Synthetic source","software":state.software,"versionEx":state.version}]
        if (method,ep)==("POST","/basic/relatedSoftwareList"):
            require(length(self,0)==0,"unexpected related-software body")
            return [{"softwareId":"sim-receiver","softwareName":"Synthetic receiver","software":PLATFORM_SOFTWARE,"versionEx":state.version}]
        if (method,ep)==("POST","/user/getDeptTree"):
            require(length(self,0)==0,"unexpected organization query body")
            return [{"id":"sim-div","parentId":"","name":"Simulation","sort":1,
                     "userList":[{"id":"sim-user-id","username":RECIPIENT,"nickName":"Synthetic reader","deptId":"sim-div"}],
                     "children":[{"id":"sim-dept","parentId":"sim-div","name":"Test recipients","sort":1,
                                  "userList":[],"children":[]}]}]
        require(method=="POST","method not defined")
        if ep=="/exchange/getDownloadStatus":
            ids=read_json(self)
            direct_delivery.check_log_role(db,ids,role=="recipient")
            return platform.statuses(db,ids)
        if role=="recipient":
            if ep=="/exchange/getResourceList": return direct_delivery.listing(db,platform,read_json(self),state.software)
            if ep=="/exchange/downloadResources": return direct_delivery.convert(db,read_json(self))
            raise ContractError("recipient registration allows only directed downloads")
        if ep=="/exchange/getResourceList":
            return platform.listing(db,read_json(self),state.software)
        controls={"/exchange/downloadResources":platform.convert,
            "/exchange/saveResourceList":platform.submit,
            "/exchange/getMultipartlargefile":platform.task}
        if ep in controls:
            return controls[ep](db,read_json(self))
        with tempfile.TemporaryDirectory(dir=platform.root) as tmp:
            if ep=="/exchange/uploadFile":
                fields=MultipartReader(self).parse(tmp,{"fileContent"},"fileContent")
                return platform.upload(db,fields["fileContent"])
            if ep=="/exchange/multipartUploadlargefile":
                fields=MultipartReader(self).parse(tmp,{"partData","fileId","partNumber"},"partData")
                return platform.part(db,fields)
            if ep=="/exchange/mergeChunkedfiles":
                return platform.merge(db,read_json(self),tmp)
        raise ContractError("endpoint outside the local test profile")

    def collaboration(self,db,method,ep,q,platform):
        state=self.server.simulator
        if (method,ep)==("POST","/exchangeResource/oioToSoftware"):
            require(not q,"unexpected push parameter")
            return platform.push(db,read_json(self),state.software)
        if (method,ep)==("POST","/pushDataMsg/resourceList"):
            shape(q,("pushDataBachId",))
            require(length(self,0)==0,"unexpected batch query body")
            results=[]
            for r in db.execute("SELECT s.*,r.body,r.created FROM scene s JOIN resources r ON r.id=s.resource WHERE s.batch=?",(q["pushDataBachId"],)):
                item=json.loads(r["body"])
                results.append({"id":r["resource"],"resourceId":r["resource"],"pushDataId":r["batch"],"status":r["status"],
                                "typeName":item["typeCode"],"createBy":"sim-user","createDate":r["created"],
                                "errorDetail":r["detail"],
                                **{k:item[k] for k in ("bo","bot","typeId")}})
            return results
        if (method,ep)==("GET","/exchange/searchAllPackageList"):
            shape(q,("current","size"),("software","creator"))
            rows=[{"id":r[0],"packageName":"Synthetic results","creator":"sim-user","software":state.software,
                   "softwareVerison":state.version,"createDate":r[1]}
                  for r in db.execute("SELECT submission,MIN(completed) FROM converted_uploads GROUP BY submission ORDER BY submission")]
            if q.get("software",state.software)!=state.software or q.get("creator","sim-user")!="sim-user":
                rows=[]
            result=page(rows,*self.pagination(q))
            result["pages"]=(len(rows)+result["size"]-1)//result["size"]
            return result
        if (method,ep)==("GET","/exchange/getResourceListBySynergistic"):
            shape(q,("current","size"),("packageId","source","creator"))
            models={m["typeId"]:m for m in platform.models()}
            items=[]
            for r in db.execute("SELECT * FROM converted_uploads ORDER BY id"):
                if q.get("packageId",r["submission"])!=r["submission"]:
                    continue
                if q.get("source",state.software)!=state.software or q.get("creator","sim-user")!="sim-user":
                    continue
                body=json.loads(r["body"])
                for fid in json.loads(r["files"]):
                    items.append({"id":r["resource"],"typeCode":models[r["type"]]["typeCode"],"typeName":models[r["type"]]["typeName"],
                                  "resourceName":body["resourceName"],"bo":body["bo"],"bot":body["bot"],"source":state.software,"vdbFileId":fid})
            return page(items,*self.pagination(q))
        raise ContractError("endpoint outside the local collaborative-platform profile")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state",required=True,type=Path)
    parser.add_argument("--helper-port",type=int,default=19876)
    parser.add_argument("--port",type=int,default=19877)
    parser.add_argument("--ready-file",type=Path)
    parser.add_argument("--desktop-session",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--wait-for-scene",action="store_true",help="Start new fixtures unpublished until a simulated scene push")
    parser.add_argument("--lose-first-submit-reply",action="store_true")
    parser.add_argument("--wait-for-grant",action="store_true",help="Require a matching synthetic /save before the first helper session")
    parser.add_argument("--simulate-cec",action="store_true",help="Require a synthetic login, SMS challenge, local tunnel and helper grant")
    parser.add_argument("--profile",choices=("standard","site-sample","geoscope-catalog"),default="standard")
    parser.add_argument("--mapping-body",choices=("array","object"),default="array",
                        help="Choose the local §4.22 example-array or table-object layout")
    parser.add_argument("--crs-parameters",choices=("query","body"),default="query",
                        help="Choose the local §4.19 parameter-table or JSON example layout")
    parser.add_argument("--software",help="Registered synthetic sender software code")
    parser.add_argument("--software-version",help="Registered synthetic software version")
    parser.add_argument("--scene-batch",default=SCENE_BATCH,help="Batch supplied by the simulated scene coordinator")
    parser.add_argument("--require-metadata",action="store_true",help="Register a mandatory synthetic reviewRef upload field")
    parser.add_argument("--conversion-error",choices=ERROR_TYPES,help="Return this §5.2 diagnostic in terminal conversion logs")
    parser.add_argument("--multipart-numbers",choices=("integer","string"),default="integer",
                        help="Registered §4.14.1 size encoding (parameter types or example strings)")
    parser.add_argument("--strata-members",nargs=2,default=[],metavar=("FIRST","SECOND"),
                        help="Register an explicit two-member upload contract for VDB_3, in order")
    parser.add_argument("--survey-origins",type=Path,
                        help="JSON registrations of confirmed projected metre wellheads and displacement bases")
    parser.add_argument("--fail-scene-resource",action="append",default=[],metavar="RESOURCE_ID",
                        help="Accept a scene push but return FAIL for this source in §4.24")
    parser.add_argument("--tls-cert",type=Path,help="PEM server certificate, optionally followed by intermediates")
    parser.add_argument("--tls-key",type=Path,help="PEM private key for the ephemeral local test service")
    args=parser.parse_args()
    survey_origins = None
    if args.survey_origins:
        with args.survey_origins.open(encoding="utf-8-sig") as stream:
            survey_origins = json.load(stream, parse_float=Decimal)
        if not isinstance(survey_origins, list):
            parser.error("--survey-origins must supply an array of explicit registrations")
    if args.simulate_cec and args.wait_for_grant:
        parser.error("--simulate-cec generates its own grant; choose one provisioning mode")
    grant=os.environ.pop("PALEO_VDB_TEST_DELEGATED_TICKET",None) if args.wait_for_grant else None
    if args.wait_for_grant and not grant:
        parser.error("--wait-for-grant needs a synthetic ticket from the local test launcher")
    if bool(args.tls_cert)!=bool(args.tls_key):
        parser.error("--tls-cert and --tls-key must be supplied together")
    if args.profile=="geoscope-catalog":
        from site_fixtures import GEOSCOPE_SOFTWARE, GEOSCOPE_VERSION
        if args.software not in (None,GEOSCOPE_SOFTWARE) or args.software_version not in (None,GEOSCOPE_VERSION):
            parser.error("the geoscope-catalog profile requires its exact recorded software and version")
        args.software, args.software_version = GEOSCOPE_SOFTWARE, GEOSCOPE_VERSION
    else:
        args.software = SOFTWARE if args.software is None else args.software
        args.software_version = VERSION if args.software_version is None else args.software_version
    if not args.software.strip() or args.software==PLATFORM_SOFTWARE or not args.software_version.strip():
        parser.error("choose a distinct nonempty synthetic sender identity and version")
    if args.fail_scene_resource and not args.wait_for_scene:
        parser.error("--fail-scene-resource requires --wait-for-scene")
    # Reserve both loopback listeners before changing any persistent simulator state.
    owner = desktop_lock(args.state.parent/"service-owner.lock", timeout=0) if args.desktop_session else nullcontext()
    with owner, LocalServer(args.helper_port) as helper, LocalServer(args.port) as api:
        if args.tls_cert:
            from local_tls import configure_https
            configure_https(api,args.tls_cert,args.tls_key)
        state=Simulator(args.state,not args.wait_for_scene,args.lose_first_submit_reply,grant,args.profile,
                        args.mapping_body,args.crs_parameters,args.software,args.software_version,
                        args.scene_batch,args.fail_scene_resource,args.require_metadata,args.conversion_error,
                        args.multipart_numbers,args.strata_members,survey_origins)
        scheme="https" if args.tls_cert else "http"
        state.base=f"{scheme}://127.0.0.1:{api.server_port}{PREFIX}"
        if args.simulate_cec:
            state.access=LocalAccess(args.state)
            state.granted.clear()
            state.provisioning=True
        for server,is_helper in ((helper,True),(api,False)):
            server.simulator=state
            server.helper=is_helper
        state.instance_id=secrets.token_hex(16)
        ready={"helperPort":helper.server_port,"apiPort":api.server_port,"base":state.base,"pid":os.getpid(),
               "instanceId":state.instance_id,"accessMode":"cec" if args.simulate_cec else
               ("delegated" if args.wait_for_grant else "preauthorized")}
        helper_thread=threading.Thread(target=helper.serve_forever,daemon=True)
        helper_thread.start()
        if args.ready_file:
            tmp=args.ready_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(ready),encoding="utf-8")
            os.replace(tmp,args.ready_file)
        print(json.dumps(ready),flush=True)
        try:
            api.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            helper.shutdown()
            helper_thread.join()


if __name__=="__main__":
    main()
