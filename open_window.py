"""Start the local VDB workstation session or open its standalone demonstration."""
import argparse
import http.client
import json
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from desktop_lock import desktop_lock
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


def start_session(root, helper_port, api_port, full, wait_for_scene=False):
    ready=root/"server.json"
    helper_port,api_port=persistent_ports(ready,helper_port,api_port)
    background={"creationflags":subprocess.CREATE_NO_WINDOW} if os.name=="nt" else {"start_new_session":True}
    env=os.environ.copy()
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
            raise RuntimeError("This directory belongs to a different access mode; choose a separate directory")
    launched=not match_existing(ready,helper_port,api_port,full)
    if launched:
        with (root/"server.log").open("ab") as log:
            proc=subprocess.Popen([sys.executable,"-B",str(Path(__file__).with_name("server.py")),
                                  "--state",str(root/"platform"),"--ready-file",str(ready),"--desktop-session",
                                  "--port",str(api_port),"--helper-port",str(helper_port),
                                  *(["--wait-for-scene"] if wait_for_scene else []),
                                  *(["--simulate-cec","--tls-cert",str(certs/"server.pem"),
                                     "--tls-key",str(certs/"server.key")] if full else [])],
                                  env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,**background)
        # The server atomically publishes its own ready file, so a host killed
        # between process launch and login can recover the same server.
        for _ in range(100):
            if match_existing(ready,helper_port,api_port,full):
                launched = json.loads(ready.read_text(encoding="utf-8"))["pid"] == proc.pid
                if not launched:
                    proc.wait(timeout=10)
                break
            if proc.poll() is not None:
                raise RuntimeError("Simulator did not start. Check server.log and the two loopback ports.")
            time.sleep(.1)
        else:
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
            else:
                # Verify a reused session against this directory's CA and both grants.
                # Running another full sign-in here would revoke existing workstations.
                from acceptance import LocalPeer, check
                data = reply["data"]
                check(data.get("domain") == endpoints["base"] and data.get("software") == SOFTWARE
                      and data.get("softwareVersion") == VERSION and data.get("ticket"),
                      "Existing helper returned an unexpected workstation identity")
                peer = LocalPeer.from_endpoint(endpoints, certs/"trust.crt")
                peer.ticket = data["ticket"]
                for upload in ("true", "false"):
                    catalog = peer.call("GET", "/resource/modelResources?upload="+upload)
                    check(isinstance(catalog, list) and any(row.get("typeCode")=="VDB_3" for row in catalog),
                          "Existing workstation lacks the registered strata grant")
        except Exception:
            if launched:
                proc.terminate()
                proc.wait(timeout=10)
            raise
    env.update({"PALEO_VDB_SIM_API_PORT":str(endpoints["apiPort"]),
                "PALEO_VDB_SIM_HELPER_PORT":str(endpoints["helperPort"])})
    return endpoints,env


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session-only",action="store_true",help="initialize CEC and HTTPS for a host and print its local endpoints")
    p.add_argument("--build",type=Path,help="native build directory for the standalone demonstration window")
    p.add_argument("--directory",required=True,type=Path,help="writable local simulator state directory")
    p.add_argument("--project",type=Path,help="open an existing data-service project without adding sample data")
    p.add_argument("--helper-port",type=int,help="local helper port, or 0 to allocate")
    p.add_argument("--port",type=int,help="local VDB port, or 0 to allocate")
    p.add_argument("--web-admin",action="store_true",help="open a loopback web manager for the full local VDB session")
    p.add_argument("--admin-port",type=int,default=0,help="local web manager port, or 0 to allocate")
    p.add_argument("--open-browser",action="store_true",help="display the web manager in the default browser")
    p.add_argument("--quick-demo", action="store_true",
                   help="use the earlier preauthorized HTTP demo in a separate directory")
    args=p.parse_args()
    if args.web_admin and (args.session_only or args.quick_demo or args.project or args.build):
        p.error("--web-admin manages the local HTTPS simulator in its own state directory")
    if (args.open_browser or args.admin_port) and not args.web_admin:
        p.error("--open-browser and --admin-port require --web-admin")
    if args.helper_port is None:
        args.helper_port = 0 if args.web_admin else 19876
    if args.port is None:
        args.port = 0 if args.web_admin else 19877
    if args.admin_port and (not 1024 <= args.admin_port <= 65535 or
                            args.admin_port in (9876,args.helper_port,args.port)):
        p.error("choose a distinct unprivileged simulator admin port or 0")
    if args.session_only and (args.project or args.build or args.quick_demo):
        p.error("--session-only operates in its own state directory and requires the full HTTPS session")
    if not (args.web_admin or args.session_only or args.build):
        p.error("--build is required to open the standalone window")
    if not all(0 <= value <= 65535 for value in (args.port,args.helper_port)) or (args.port and args.port==args.helper_port):
        p.error("choose distinct local ports between 1 and 65535, or 0")
    root=args.directory.resolve()
    project=(args.project or root/"project").resolve()
    if args.project and not (project/"data.sqlite").is_file():
        p.error("--project must point to an existing data-service workspace")
    if any((folder/"data.sqlite").is_file() for folder in (root,*root.parents)):
        p.error("choose a dedicated simulator state directory outside of your project")
    if not (args.web_admin or args.session_only):
        ui=executable(args.build,"paleo_vdb_local_window")
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    with desktop_lock(root/"startup.lock",timeout=60):
        endpoints,env=start_session(root,args.helper_port,args.port,not args.quick_demo,wait_for_scene=args.web_admin)
        if args.web_admin:
            from web_manager import ensure_manager
            manager=ensure_manager(root,endpoints,args.admin_port)
    if args.web_admin or args.session_only:
        reply = {key:endpoints[key] for key in ("helperPort","apiPort","base","instanceId")}
        reply.update(protocolVersion=1,trustAnchor=env["PALEO_VDB_SIM_CA"])
        if args.web_admin:
            reply["adminUrl"]=manager["adminUrl"]
            if args.open_browser:
                import webbrowser
                webbrowser.open(manager["adminUrl"])
        print(json.dumps(reply,ensure_ascii=True))
        return
    if not args.project:
        agent=executable(args.build,"paleo_vdb_local_agent")
        driver=executable(args.build,"vdb_simulator_e2e")
        subprocess.run([str(driver),"--prepare",str(agent),str(project)],check=True,env=env,timeout=60)
    with (root/"window.log").open("ab") as log:
        window=subprocess.Popen([str(ui),str(project)],env=env,stdout=log,stderr=log)
    time.sleep(1)
    if window.poll() is not None:
        raise RuntimeError("The local window closed during startup. See window.log.")
    print(json.dumps({"windowPid":window.pid,"project":str(project),"service":endpoints},
                     ensure_ascii=False))


if __name__=="__main__":
    main()
