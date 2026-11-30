"""Exercise a management-initiated scene using the installed data foundation and an independent VDB reader."""
import argparse
from contextlib import closing
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit

from acceptance import LocalPeer, check, start_server
from all_groups import save, software_peer
from fixtures import group_resources
from group_expectations import FIELDS, GROUPS
from group_receiver import pages
from handshake_flow import establish_session
from local_tls import generate
from store import PACKAGE, PROJECT, SOFTWARE


class Admin:
    def __init__(self, url):
        parts = urlsplit(url)
        check(parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.port and
              not parts.username and not parts.password and parts.path in ("", "/") and
              not parts.query and not parts.fragment, "Expected a local management URL")
        self.port = parts.port
        self.origin = f"http://127.0.0.1:{self.port}"
        self.csrf = None

    def call(self, path, payload=None, *, download=False):
        check(path.startswith("/") and not path.startswith("//"), "Expected a relative management route")
        headers = {}
        data = None
        if payload is not None:
            headers = {"Content-Type": "application/json", "Origin": self.origin,
                       "X-CSRF-Token": self.csrf}
            data = json.dumps(payload).encode()
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=25)) as conn:
            conn.request("GET" if data is None else "POST", path, data, headers)
            response = conn.getresponse()
            content = response.read()
            check(response.status == 200, f"Management request {path.split('?')[0]} returned {response.status}")
            if download:
                check("attachment" in response.getheader("Content-Disposition", "").lower(),
                      "Expected a downloadable VDB file")
                return content
            return json.loads(content)


def verify_catalog(groups):
    by_name = {entry["name"]: entry for entry in groups}
    check(len(groups) == len(by_name) == len(GROUPS), "Missing or duplicate workbook groups")
    for source in GROUPS:
        group = by_name[source["name"]]
        check((group["code"] or "") == source["code"], f"{source['name']}: VDB code differs")
        fields = [(f["row"], f["codeA01"], f["label"], f["shape"], f["unit"], f["requirement"])
                  for f in FIELDS if f["group"] == source["sourceRow"]]
        check([(f["row"], f["code"], f["name"], f["type"], f["unit"], f["requirement"])
               for f in group["fields"]] == fields, f"{source['name']}: workbook fields differ")
        for output, direction in (("push", "scene"), ("download", "download"), ("upload", "upload")):
            permitted = source["kind"] == "dataset" and source[direction] != "待确认"
            check(group["permissions"][output] is permitted, f"{source['name']}: incorrect {output} permission")
    return {key: sum(g["permissions"][key] for g in groups) for key in ("push", "download", "upload")}


def source_visible(peer, sample, type_id):
    scope = {"packageId": PACKAGE, "projectId": PROJECT, "types": [type_id],
             "bot": sample["bot"], "bos": [sample["bo"]], "current": 1, "size": 100}
    records = peer.call("POST", "/exchange/getResourceList", scope)["records"]
    return any(row["resourceId"] == sample["id"] for row in records)


def native_stage(stage, args, env, project, receipt):
    subprocess.run([str(args.driver), "--project-" + stage, str(args.agent), str(project), str(receipt)],
                   cwd=str(project.parent), env=env, check=True, timeout=100)


def independent_read(ready, anchor, resource_id, file_id):
    reader = LocalPeer.from_endpoint(ready, anchor)
    reader.login()
    matches = []
    for package in pages(reader, "/exchange/searchAllPackageList", software=SOFTWARE):
        for resource in pages(reader, "/exchange/getResourceListBySynergistic", packageId=package["id"]):
            if resource["id"] == resource_id:
                matches.append(resource)
    check(len(matches) == 1 and matches[0]["vdbFileId"] == file_id and
          matches[0]["typeCode"] == "VDB_1" and matches[0]["bo"] == "SYN-01",
          "Independent VDB reader found a different return")
    data = reader.call("GET", "/exchange/downloadFile/" + file_id, raw=True)
    rows = json.loads(data)
    check(isinstance(rows, list) and len(rows) == 1, "Expected one wellhead record")
    row = rows[0]
    check((row["Well_Name"], row["Wellbore_Name"], row["Horizontal_coordinate_system"], row["Coord_Units"],
           row["Longitude"], row["Latitude"]) == ("SYN-01", "SIDE-1", "EPSG:32650", "m", 117.015039, 30.014668)
          and math.isclose(row["X"], 501450.26340, abs_tol=.001, rel_tol=0)
          and math.isclose(row["Y"], 3320410.78284, abs_tol=.001, rel_tol=0),
          "Recipient file differs from the published well and independent coordinate control")
    return data


def exercise(args, ready, anchor, admin, output, *, pushed_by_browser):
    handshake = json.loads((output / "handshake.json").read_text(encoding="utf-8"))
    check(handshake["completed"] and handshake["platformTransport"] == "https" and
          handshake["base"] == ready["base"] and len(handshake["steps"]) >= 24,
          "The simulator did not complete its local CEC and trusted HTTPS handshake")
    catalog = admin.call("/api/catalog")
    admin.csrf = catalog["csrf"]
    check(catalog["instanceId"] == ready["instanceId"], "Management and workstation address different platforms")
    groups = catalog["groups"]
    counts = verify_catalog(groups)
    check(counts == {"push": 18, "download": 21, "upload": 19}, "Incorrect grant totals")
    group = next(g for g in groups if g["code"] == "VDB_1")
    seed = next(s for s in group_resources() if s["typeCode"] == "VDB_1")
    sample = next(s for s in group["samples"] if s["id"] == seed["resourceId"])
    software = software_peer(ready, anchor)
    if not pushed_by_browser:
        check(not source_visible(software, sample, group["typeId"]), "Wellhead already visible before Web push")
        batch = admin.call("/api/push", {"sampleIds": [sample["id"]]})
        check(any(row["resourceId"] == sample["id"] and row["status"] == "SUCCESS" for row in batch["members"]),
              "The requested sample was not confirmed by the scene")
    batches = admin.call("/api/batches")["batches"]
    selected = [b["batchId"] for b in batches for row in b["members"]
                if row["resourceId"] == sample["id"] and row["status"] == "SUCCESS"]
    check(len(selected) == 1 and source_visible(software, sample, group["typeId"]),
          "Expected one confirmed scene push visible to the data foundation")
    check(not any(row["id"] == "sim-projected-result" for row in admin.call("/api/results")["results"]),
          "Use a fresh simulator state for this test. It already contains the control result")
    baseline = {"instanceId": ready["instanceId"], "groups": len(groups), "fields": len(FIELDS), "grants": counts,
                "catalog": [{"name": g["name"], "code": g["code"], "permissions": g["permissions"]}
                            for g in groups], "sample": sample["id"], "batchId": selected[0],
                "action": "browser" if pushed_by_browser else "management-api"}
    save(output / "catalog-and-push.json", baseline)

    project = output / "project"
    workstation = output / "workstation.json"
    env = dict(os.environ, PALEO_VDB_SIM_API_PORT=str(ready["apiPort"]),
               PALEO_VDB_SIM_HELPER_PORT=str(ready["helperPort"]), PALEO_VDB_SIM_CA=str(anchor),
               PDS_TEST_WELLHEAD_BORE="SIDE-1")
    env.pop("PALEO_VDB_SIM_ISSUER", None)
    native_stage("receive", args, env, project, workstation)
    check((project / "data.sqlite").is_file(), "Native data foundation did not create its project")
    native_stage("send", args, env, project, workstation)
    native = json.loads(workstation.read_text(encoding="utf-8"))
    check(native["well"] == "SYN-01" and native["bore"] == "SIDE-1" and native["fileCrs"] == "EPSG:3857"
          and native["sourceId"] > 0 and native["revision"] > 0, "Native reopen did not recover the well")

    rows = [r for r in admin.call("/api/results")["results"] if r["id"] == native["resultId"]]
    check(len(rows) == 1 and len(rows[0]["files"]) == 1 and rows[0]["code"] == "VDB_1",
          "Returned wellhead not unique in management results")
    result = rows[0]
    selection = {"resourceId": result["id"], "packageId": result["packageId"], "fileId": result["files"][0]["id"]}
    independently_read = independent_read(ready, anchor, result["id"], selection["fileId"])
    digest = hashlib.sha256(independently_read).hexdigest()
    verified = admin.call("/api/verify", {**selection, "expectedSha256": digest})
    check(verified["valid"] and verified["comparison"] == "match" and verified["sha256"] == digest and
          verified["bytes"] == len(independently_read), "Web verifier disagrees with independent receiver")
    wrong = "0" * 64 if digest != "0" * 64 else "1" * 64
    mismatch = admin.call("/api/verify", {**selection, "expectedSha256": wrong})
    check(mismatch["comparison"] == "different", "Incorrect reference digest reported as identical")
    content = admin.call(verified["downloadUrl"], download=True)
    check(content == independently_read, "Browser download differs from the independent VDB receiver's file")
    (output / "received-wellhead.json").write_bytes(content)
    receipt = output / "receiver.json"
    save(receipt, {**selection, "resultId": result["id"], "receiverSha256": digest, "bytes": len(content),
                   "comparison": verified["comparison"], "wrongDigestComparison": mismatch["comparison"],
                   "row": json.loads(content)[0]})
    native_stage("readback", args, env, project, receipt)
    save(output / "summary.json", {**{k: baseline[k] for k in ("instanceId", "groups", "fields", "grants", "sample", "batchId", "action")},
                                   "well": native["well"], "bore": native["bore"], "reopenedRevision": native["revision"],
                                   "resultId": result["id"], "fileId": selection["fileId"],
                                   "receiverSha256": digest, "downloadedBytes": len(content),
                                   "nativeReadbackRecorded": True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("driver", "agent"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--output", type=Path, help="new directory in which to retain the project and public receipts")
    parser.add_argument("--after-browser-push", action="store_true", help="use an already pushed wellhead on a live local session")
    parser.add_argument("--state", type=Path, help="dedicated state directory of that running session")
    parser.add_argument("--admin-url", help="management URL printed by open_window.py")
    args = parser.parse_args()
    if args.after_browser_push != bool(args.state and args.admin_url) or bool(args.state) != bool(args.admin_url):
        parser.error("supply --after-browser-push, --state and --admin-url together")
    for key in ("driver", "agent"):
        file = getattr(args, key).resolve()
        if not file.is_file():
            parser.error(f"Missing {key}: {file}")
        setattr(args, key, file)
    with tempfile.TemporaryDirectory(prefix="vdb-web-roundtrip-") as temporary:
        output = args.output.resolve() if args.output else Path(temporary) / "evidence"
        output.mkdir(parents=True, exist_ok=False)
        if args.after_browser_push:
            state = args.state.resolve()
            ready = json.loads((state / "server.json").read_text(encoding="utf-8"))
            shutil.copyfile(state / "handshake.json", output / "handshake.json")
            exercise(args, ready, state / "tls" / "trust.crt", Admin(args.admin_url), output, pushed_by_browser=True)
        else:
            from admin_server import create_admin_server
            state = Path(temporary)
            certs = state / "tls"
            anchor = certs / "trust.crt"
            generate(certs, "self-signed")
            server, ready = start_server(state, 0, 0, simulate_cec=True, tls_directory=certs, lose_first_submit_reply=False)
            try:
                establish_session(ready, state / "platform", anchor, output / "handshake.json")
                with create_admin_server(ready, anchor) as httpd:
                    worker = threading.Thread(target=httpd.serve_forever, daemon=True)
                    worker.start()
                    try:
                        exercise(args, ready, anchor, Admin(f"http://127.0.0.1:{httpd.server_port}"), output,
                                 pushed_by_browser=False)
                    finally:
                        httpd.shutdown()
                        worker.join()
            finally:
                server.terminate()
                server.wait(timeout=10)
        print("Verified the native workstation and independent VDB recipient.")
        if args.output:
            print(f"Evidence: {output}")


if __name__ == "__main__":
    main()
