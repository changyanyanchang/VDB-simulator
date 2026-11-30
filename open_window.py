"""Open a persistent loopback-only exchange window for an existing test build."""
import argparse
import http.client
import json
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from store import SOFTWARE, VERSION
from local_tls import generate


def persistent_ports(ready, helper_port, api_port):
    # The saved work area's registration includes its service URL. Reuse an
    # auto-assigned pair on restart even when the old process has exited.
    if ready.is_file() and (not helper_port or not api_port):
        info=json.loads(ready.read_text(encoding="utf-8"))
        old_helper,old_api=info["helperPort"],info["apiPort"]
        if (type(old_helper) is not int or type(old_api) is not int or
                not 0<old_helper<65536 or not 0<old_api<65536 or old_helper==old_api):
            raise ValueError("The saved simulator port pair is invalid")
        helper_port=helper_port or old_helper
        api_port=api_port or old_api
    if helper_port and helper_port==api_port:
        raise ValueError("The helper and business service need distinct local ports")
    return helper_port,api_port


def executable(build, name):
    name += ".exe" if os.name=="nt" else ""
    for folder in (build, build/"vdb", build/"Release", build/"vdb"/"Release"):
        path=folder/name
        if path.is_file():
            return path.resolve()
    raise RuntimeError(f"Build target {name} first")


def match_existing(ready, helper_port, api_port, full=True):
    if not ready.exists():
        return False
    try:
        info=json.loads(ready.read_text(encoding="utf-8"))
        helper, api = info["helperPort"], info["apiPort"]
        if (type(helper) is not int or type(api) is not int or not 0 < helper < 65536 or
                not 0 < api < 65536 or helper_port not in (0, helper) or api_port not in (0, api) or
                info.get("base") != f"{'https' if full else 'http'}://127.0.0.1:{api}/vdb/sim"):
            return False
        if full:
            from handshake_flow import helper_response
            if info.get("accessMode") != "cec" or not info.get("instanceId"):
                return False
            status, reply = helper_response(info, "/local-cec/status", {})
            data = reply.get("data") or {}
            return (status == 200 and reply.get("code") == 0 and
                    data.get("instanceId") == info["instanceId"] and data.get("base") == info["base"])
        with closing(http.client.HTTPConnection("127.0.0.1",helper,timeout=1)) as client:
            client.request("POST","/getTicket",json.dumps({"software":SOFTWARE,"softwareVersion":VERSION}),
                           {"Content-Type":"application/json"})
            response=client.getresponse()
            body=json.loads(response.read(16384))
            session=body.get("data") if isinstance(body,dict) else None
            return (response.status==200 and isinstance(body,dict) and type(body.get("code")) is int and body["code"]==0
                    and isinstance(session,dict) and session.get("domain")==info["base"]
                    and session.get("software")==SOFTWARE and session.get("softwareVersion")==VERSION
                    and isinstance(session.get("ticket"),str) and bool(session["ticket"].strip()))
    except (KeyError,TypeError,OSError,ValueError,http.client.HTTPException):
        return False


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build",required=True,type=Path)
    p.add_argument("--directory",required=True,type=Path,help="dedicated local demonstration directory")
    p.add_argument("--project",type=Path,help="open an existing data-service project without adding sample data")
    p.add_argument("--helper-port",type=int,default=19876,help="local helper port, or 0 to allocate")
    p.add_argument("--port",type=int,default=19877,help="local VDB port, or 0 to allocate")
    p.add_argument("--quick-demo", action="store_true",
                   help="use the earlier preauthorized HTTP demo in a separate directory")
    args=p.parse_args()
    if not all(0 <= value <= 65535 for value in (args.port,args.helper_port)) or (args.port and args.port==args.helper_port):
        p.error("choose distinct local ports between 1 and 65535, or 0")
    root=args.directory.resolve()
    project=(args.project or root/"project").resolve()
    if args.project and not (project/"data.sqlite").is_file():
        p.error("--project must point to an existing data-service workspace")
    root.mkdir(parents=True,exist_ok=True)
    ui=executable(args.build,"paleo_vdb_local_window")
    ready=root/"server.json"
    helper_port,api_port=persistent_ports(ready,args.helper_port,args.port)
    background={"creationflags":subprocess.CREATE_NO_WINDOW} if os.name=="nt" else {"start_new_session":True}
    env=os.environ.copy()
    full=not args.quick_demo
    env.pop("PALEO_VDB_SIM_CA", None)
    env.pop("PALEO_VDB_SIM_ISSUER", None)
    certs=root/"tls"
    if full:
        if not certs.exists():
            generate(certs, "self-signed")
        env["PALEO_VDB_SIM_CA"]=str(certs/"trust.crt")
    if ready.exists():
        previous=json.loads(ready.read_text(encoding="utf-8"))
        if (previous.get("accessMode")=="cec") != full:
            p.error("this directory belongs to a different access mode; choose a separate demo directory")
    launched=not match_existing(ready,helper_port,api_port,full)
    if launched:
        new_ready=root/"server-start.json"
        new_ready.unlink(missing_ok=True)
        with (root/"server.log").open("ab") as log:
            proc=subprocess.Popen([sys.executable,"-B",str(Path(__file__).with_name("server.py")),
                                  "--state",str(root/"platform"),"--ready-file",str(new_ready),
                                  "--port",str(api_port),"--helper-port",str(helper_port),
                                  *(["--simulate-cec","--tls-cert",str(certs/"server.pem"),
                                     "--tls-key",str(certs/"server.key")] if full else [])],
                                  env=env,stdout=log,stderr=log,**background)
        for _ in range(100):
            if new_ready.exists():
                new_ready.replace(ready)
                break
            if proc.poll() is not None:
                raise RuntimeError("Simulator did not start. Check server.log and the two loopback ports.")
            time.sleep(.1)
        if not match_existing(ready,helper_port,api_port,full):
            proc.terminate();proc.wait()
            raise RuntimeError("The synthetic helper did not confirm this simulator")
    endpoints=json.loads(ready.read_text(encoding="utf-8"))
    if full:
        from handshake_flow import establish_session, helper_response
        try:
            # Reopening a live window must not revoke a working agent's grant.
            status, reply=helper_response(endpoints, "/getTicket", dict(software=SOFTWARE,softwareVersion=VERSION))
            if launched or status != 200 or reply.get("code") != 0:
                establish_session(endpoints, root/"platform", certs/"trust.crt", root/"handshake.json",
                                  require_cold=launched)
        except Exception:
            if launched:
                proc.terminate()
                proc.wait(timeout=10)
            raise
    env.update({"PALEO_VDB_SIM_API_PORT":str(endpoints["apiPort"]),
                "PALEO_VDB_SIM_HELPER_PORT":str(endpoints["helperPort"])})
    if not args.project:
        agent=executable(args.build,"paleo_vdb_local_agent")
        driver=executable(args.build,"vdb_simulator_e2e")
        subprocess.run([str(driver),"--prepare",str(agent),str(project)],check=True,env=env,timeout=60)
    with (root/"window.log").open("ab") as log:
        window=subprocess.Popen([str(ui),str(project)],env=env,stdout=log,stderr=log)
    time.sleep(1)
    if window.poll() is not None:
        raise RuntimeError("The local window closed during startup. See window.log.")
    print(json.dumps({"windowPid":window.pid,"project":str(project),"service":json.loads(ready.read_text())},
                     ensure_ascii=False))


if __name__=="__main__":
    main()
