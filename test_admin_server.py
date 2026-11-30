"""Exercise the browser boundary and both VDB identities over real loopback sockets."""
import hashlib
import json
import threading
import unittest
from contextlib import contextmanager
from urllib.parse import urlencode

from admin_server import create_admin_server
from fixtures import group_resources, seed_resources
from group_expectations import FIELDS, GROUPS
from server import PREFIX
from test_extended_protocol import converted, logged, running, upload
from test_protocol import request


@contextmanager
def console(**settings):
    with running(**settings) as ports:
        ready = {"apiPort": ports[1], "helperPort": ports[0], "instanceId": "web-integration-test",
                 "base": f"http://127.0.0.1:{ports[1]}{PREFIX}"}
        with create_admin_server(ready, None, mapping_body=settings.get("mapping_body", "array")) as web:
            thread = threading.Thread(target=web.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            thread.start()
            try:
                yield ports, Browser(web.server_port)
            finally:
                web.shutdown()
                thread.join()


class Browser:
    def __init__(self, port):
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.catalog = self.get("/api/catalog")
        self.headers = {"Origin": self.origin, "X-CSRF-Token": self.catalog["csrf"], "Content-Type": "application/json"}

    def get(self, path):
        status, _, raw = request(self.port, "GET", path)
        assert status == 200, raw
        return json.loads(raw)

    def post(self, path, data, status=200, headers=None):
        actual, _, body = request(self.port, "POST", path, json.dumps(data),
                                  self.headers if headers is None else headers)
        assert actual == status, (actual, body)
        return json.loads(body)


def upload_row(ports, sender, seed, resource_id, files):
    ids = [upload(ports[1], sender.ticket, {**seed, "fileName": name, "content": data}) for name, data in files]
    row = {k: seed[k] for k in ("bo", "bot", "typeId", "resourceName")}
    return {**row, "resourceId": resource_id, "fileIds": ",".join(ids)}


class WebBoundary(unittest.TestCase):
    def test_all_groups_live_grants_selected_push_and_failures(self):
        samples = seed_resources()
        failure_id = samples[0]["resourceId"]
        with console(mapping_body="object", failed_scene_resources=[failure_id]) as (_, browser):
            groups = browser.catalog["groups"]
            self.assertEqual(len(groups), len(GROUPS))
            self.assertEqual(len({g["id"] for g in groups}), 25)
            self.assertEqual(sum(len(g["fields"]) for g in groups), len(FIELDS))
            self.assertCountEqual((s["id"] for g in groups for s in g["samples"]), (s["resourceId"] for s in samples))
            self.assertEqual({k: sum(g["permissions"][k] for g in groups) for k in ("push", "download", "upload")},
                             {"push": 18, "download": 21, "upload": 19})
            self.assertEqual(browser.get("/api/instance")["instanceId"], browser.catalog["instanceId"])
            allowed = [s["id"] for g in groups if g["permissions"]["push"] for s in g["samples"]]
            denied = next(s["id"] for g in groups if not g["permissions"]["push"] for s in g["samples"])
            browser.post("/api/push", {"sampleIds": [allowed[0], denied]}, 403)
            browser.post("/api/push", {"sampleIds": [allowed[0], allowed[0]]}, 400)
            self.assertEqual(browser.get("/api/batches")["batches"], [])
            batch = browser.post("/api/push", {"sampleIds": allowed})
            self.assertCountEqual([r["resourceId"] for r in batch["members"]], allowed)
            self.assertCountEqual([(r["resourceId"], r["status"]) for r in batch["members"]],
                                  [(rid, "FAIL" if rid == failure_id else "SUCCESS") for rid in allowed])
            self.assertTrue(next(r["errorDetail"] for r in batch["members"] if r["status"] == "FAIL"))
            retry = browser.post("/api/push", {"sampleIds": allowed[:1]})
            self.assertEqual(retry["batchId"], batch["batchId"])
            self.assertEqual(len(retry["members"]), 1)
            self.assertEqual(len(browser.get("/api/batches")["batches"][0]["members"]), len(allowed))

    def test_same_origin_and_session_bound_mutations(self):
        with console() as (_, browser):
            push = {"sampleIds": [seed_resources()[0]["resourceId"]]}
            for invalid in ({"Origin": "http://localhost"}, {"X-CSRF-Token": ""}, {"Host": "untrusted.example"},
                            {"Sec-Fetch-Site": "cross-site"}):
                self.assertIn("error", browser.post("/api/push", push, 403, {**browser.headers, **invalid}))
            browser.post("/api/push", push, 415, {**browser.headers, "Content-Type": "text/plain"})
            browser.post("/api/push", {"sampleIds": ["missing"]}, 400)
            self.assertEqual(request(browser.port, "GET", "/api/catalog", headers={"Host": "attacker.example"})[0], 403)
            self.assertEqual(browser.get("/api/batches"), {"batches": []})
            self.assertEqual(browser.get("/api/results"), {"results": []})
            ref = {"packageId": "missing", "resourceId": "unlisted", "fileId": "unknown"}
            browser.post("/api/verify", ref, 404)
            self.assertEqual(request(browser.port, "GET", "/api/download?" + urlencode(ref))[0], 404)

    def test_all_return_formats_real_bytes_and_independent_comparisons(self):
        with console() as (ports, browser):
            sender = logged(ports)
            records = {}
            outgoing = []
            for sample in group_resources():
                if not sample["upload"]:
                    continue
                rid = "web-result-" + sample["typeCode"]
                data = sample["content"]
                if sample["typeCode"] == "VDB_1":
                    # Same records and fields, with a distinct wire representation.
                    data = json.dumps(json.loads(data), ensure_ascii=False, indent=4, sort_keys=True).encode()
                outgoing.append(upload_row(ports, sender, sample, rid, [(sample["fileName"], data)]))
                records[rid] = sample
            logs = sender.call("POST", "/exchange/saveResourceList", {"resourceList": outgoing})
            self.assertEqual(browser.get("/api/results"), {"results": []})
            converted(self, sender, logs)
            results = browser.get("/api/results")["results"]
            self.assertCountEqual([r["id"] for r in results], records)
            for r in results:
                with self.subTest(code=r["code"]):
                    s = records[r["id"]]
                    self.assertEqual((r["code"], r["bo"], r["bot"]), (s["typeCode"], s["bo"], s["bot"]))
                    self.assertEqual(len(r["files"]), 1)
                    ref = {"packageId": r["packageId"], "resourceId": r["id"], "fileId": r["files"][0]["id"]}
                    v = browser.post("/api/verify", {**ref, "sampleId": s["resourceId"]})
                    self.assertTrue(v["valid"], v["diagnostic"])
                    self.assertEqual((v["name"], v["format"], v["comparison"]), (s["fileName"], s["dataType"], "match"))
                    status, headers, data = request(browser.port, "GET", v["downloadUrl"])
                    self.assertEqual(status, 200)
                    self.assertIn("attachment", headers["Content-Disposition"])
                    self.assertEqual((v["bytes"], v["sha256"]), (len(data), hashlib.sha256(data).hexdigest()))
                    if r["code"] == "VDB_1":
                        self.assertNotEqual(v["sha256"], s["sha256"])
                        for expected, outcome in ((v["sha256"], "match"), (s["sha256"], "different")):
                            self.assertEqual(browser.post("/api/verify", {**ref, "expectedSha256": expected})["comparison"], outcome)
                        self.assertEqual(browser.post("/api/verify", ref)["comparison"], "not-compared")
                        self.assertEqual(json.loads(v["preview"]), json.loads(data))
                    if s["dataType"] == "sgy":
                        self.assertEqual(v["preview"], data[:128].hex(" "))

    def test_multifile_receipts_keep_members_separate(self):
        seed = seed_resources()[0]
        with console(strata_members=["main.json", "side.json"]) as (ports, browser):
            sender = logged(ports)
            parts = [(name, json.dumps([row], ensure_ascii=False).encode())
                     for name, row in zip(("main.json", "side.json"), json.loads(seed["content"]))]
            row = upload_row(ports, sender, seed, "two-members", parts)
            converted(self, sender, sender.call("POST", "/exchange/saveResourceList", {"resourceList": [row]}))
            result, = browser.get("/api/results")["results"]
            self.assertEqual(len(result["files"]), 2)
            for member, (name, data) in zip(result["files"], parts):
                ref = {"packageId": result["packageId"], "resourceId": result["id"], "fileId": member["id"]}
                verify = browser.post("/api/verify", {**ref, "expectedSha256": hashlib.sha256(data).hexdigest()})
                self.assertEqual((verify["name"], verify["comparison"]), (name, "match"))
                self.assertEqual(request(browser.port, "GET", verify["downloadUrl"])[2], data)
                browser.post("/api/verify", {**ref, "packageId": "wrong-package"}, 404)


if __name__ == "__main__":
    unittest.main()
