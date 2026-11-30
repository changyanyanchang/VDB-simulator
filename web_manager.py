"""Run one loopback web manager for the lifetime of a local simulator instance."""
import argparse
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from contextlib import closing

from desktop_lock import desktop_lock


def live_manager(path, instance, requested_port):
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        port = info["adminPort"]
        if (info["instanceId"] != instance or type(port) is not int or
                not 1024 <= port <= 65535 or requested_port not in (0, port) or
                info["adminUrl"] != f"http://127.0.0.1:{port}/"):
            return None
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1)) as conn:
            conn.request("GET", "/api/instance")
            reply = conn.getresponse()
            if reply.status == 200 and json.loads(reply.read(2048)).get("instanceId") == instance:
                return info
    except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
        pass
    return None


def ensure_manager(root, ready, port):
    receipt = root / "web-manager.json"
    existing = live_manager(receipt, ready["instanceId"], 0)
    if existing:
        if port and existing["adminPort"] != port:
            raise RuntimeError("This simulator already has a web manager on a different port")
        return existing
    background = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    with (root / "web-manager.log").open("ab") as log:
        child = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--directory", str(root),
             "--port", str(port), "--instance", ready["instanceId"]],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, **background)
    for _ in range(150):
        current = live_manager(receipt, ready["instanceId"], port)
        if current:
            return current
        if child.poll() is not None:
            raise RuntimeError("Local web manager could not start. See web-manager.log")
        time.sleep(.1)
    child.terminate()
    child.wait(timeout=10)
    raise RuntimeError("Timed out opening the local web manager. See web-manager.log")


def serve(root, port, instance):
    from admin_server import create_admin_server
    from open_window import match_existing

    ready_path = root / "server.json"
    receipt = root / "web-manager.json"
    # If the platform was restarted, the previous manager releases the lock
    # after its next lifecycle check. An orphan may never take over its successor.
    with desktop_lock(root / "web-manager-owner.lock", timeout=10):
        ready = json.loads(ready_path.read_text(encoding="utf-8"))
        if (ready["instanceId"] != instance or not match_existing(ready_path, 0, 0) or
                port and port in (ready["helperPort"], ready["apiPort"])):
            raise RuntimeError("The web manager requires the matching local HTTPS/CEC platform")
        with create_admin_server(ready, root / "tls" / "trust.crt", port) as server:
            bound = server.server_address[1]
            info = dict(instanceId=instance, adminPort=bound, adminUrl=f"http://127.0.0.1:{bound}/",
                        pid=os.getpid())
            tmp = receipt.with_suffix(".tmp")
            tmp.write_text(json.dumps(info), encoding="utf-8")
            os.replace(tmp, receipt)
            server.timeout = 1
            failures = 0
            next_check = time.monotonic() + 3
            try:
                while failures < 2:
                    server.handle_request()
                    if time.monotonic() >= next_check:
                        try:
                            if json.loads(ready_path.read_text(encoding="utf-8"))["instanceId"] != instance:
                                break
                            alive = match_existing(ready_path, ready["helperPort"], ready["apiPort"])
                        except (OSError, ValueError, KeyError, TypeError):
                            alive = False
                        failures = 0 if alive else failures + 1
                        next_check = time.monotonic() + 3
            finally:
                receipt.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--instance", required=True)
    args = parser.parse_args()
    serve(args.directory, args.port, args.instance)
