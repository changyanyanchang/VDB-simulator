"""Exercise the optional test CEC, helper and VDB service as one local session."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from local_access import LocalAccess, TEST_LOGIN, TEST_PASSWORD
from protocol_io import ContractError
from store import SOFTWARE, VERSION
from test_protocol import request


class CecLifecycleTest(unittest.TestCase):
    def test_expiry_attempt_limit_and_one_time_use(self):
        with tempfile.TemporaryDirectory() as root:
            now = [1.]
            access = LocalAccess(root, lambda: now[0])
            platform = SimpleNamespace(granted=threading.Event(), tickets={})
            def challenge():
                result = access.dispatch("/local-cec/login", {"login": TEST_LOGIN, "password": TEST_PASSWORD}, platform)
                sms = json.loads(access.mailbox.read_text())
                self.assertEqual(result["challenge"], sms["challenge"])
                return sms
            sms = challenge()
            now[0] += 121
            with self.assertRaisesRegex(ContractError, "expired"):
                access.dispatch("/local-cec/verify", sms, platform)
            self.assertFalse(access.mailbox.exists())
            sms = challenge()
            for _ in range(3):
                with self.assertRaisesRegex(ContractError, "rejected"):
                    access.dispatch("/local-cec/verify", dict(sms, code="invalid"), platform)
            with self.assertRaisesRegex(ContractError, "unknown"):
                access.dispatch("/local-cec/verify", sms, platform)
            sms = challenge()
            access.dispatch("/local-cec/verify", sms, platform)
            with self.assertRaisesRegex(ContractError, "unknown"):
                access.dispatch("/local-cec/verify", sms, platform)

    def test_tunnel_and_helper_control_actual_catalog_requests(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ready = root / "ready.json"
            state = root / "state"
            proc = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("server.py")),
                                     "--simulate-cec", "--state", str(state), "--port", "0",
                                     "--helper-port", "0", "--ready-file", str(ready)], stdout=subprocess.DEVNULL)
            try:
                for _ in range(250):
                    if ready.exists():
                        break
                    self.assertIsNone(proc.poll(), "CEC simulator exited")
                    time.sleep(.04)
                addresses = json.loads(ready.read_text())
                helper = addresses["helperPort"]
                def post(path, data):
                    _, _, raw = request(helper, "POST", path, json.dumps(data),
                                        {"Content-Type": "application/json"})
                    return json.loads(raw)
                def catalog(ticket):
                    _, _, raw = request(addresses["apiPort"], "GET", "/vdb/sim/resource/modelResources?upload=false",
                                        headers={"Ticket": ticket})
                    return json.loads(raw)
                identity = dict(software=SOFTWARE, softwareVersion=VERSION)
                self.assertEqual(post("/getTicket", identity), {"code": 1, "data": None, "msg": "Credential not found"})
                self.assertNotEqual(post("/local-cec/login", {"login": TEST_LOGIN, "password": "wrong"})["code"], 0)
                issued = post("/local-cec/login", {"login": TEST_LOGIN, "password": TEST_PASSWORD})["data"]
                sms = json.loads((state / "local-cec-sms.json").read_text())
                self.assertEqual(sms["challenge"], issued["challenge"])
                auth = post("/local-cec/verify", sms)["data"]
                self.assertNotEqual(post("/local-cec/grant", auth)["code"], 0)
                self.assertEqual(post("/local-cec/connect", auth)["code"], 0)
                self.assertNotEqual(post("/getTicket", identity)["code"], 0)
                grant = post("/local-cec/grant", auth)["data"]
                self.assertEqual(grant["domain"], addresses["base"])
                self.assertEqual(post("/save", grant)["code"], 0)
                response = post("/getTicket", identity)["data"]
                self.assertEqual(response["software"], SOFTWARE)
                self.assertTrue(any(row["typeCode"] == "VDB_3" for row in catalog(response["ticket"])["data"]))
                for action in ("disconnect", "connect"):
                    self.assertEqual(post("/local-cec/" + action, auth)["code"], 0)
                    self.assertNotEqual(post("/getTicket", identity)["code"], 0)
                    self.assertNotEqual(catalog(response["ticket"])["code"], 0)
                    self.assertNotEqual(post("/save", grant)["code"], 0)
                self.assertEqual(post("/save", post("/local-cec/grant", auth)["data"])["code"], 0)
                self.assertNotEqual(catalog(response["ticket"])["code"], 0)
                self.assertEqual(catalog(post("/getTicket", identity)["data"]["ticket"])["code"], 0)
                self.assertEqual(post("/local-cec/logout", auth)["code"], 0)
                self.assertNotEqual(post("/local-cec/connect", auth)["code"], 0)
            finally:
                proc.terminate()
                proc.wait(timeout=10)
