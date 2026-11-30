"""The workstation launcher and full dataset acceptance share the verified login flow."""
import json
import tempfile
import unittest
from pathlib import Path

from acceptance import LocalPeer, start_server
from handshake_flow import establish_session, helper_response
from local_access import TEST_LOGIN, TEST_PASSWORD
from local_tls import generate
from store import SOFTWARE, VERSION


class WorkstationHandshakeTest(unittest.TestCase):
    def test_cold_and_running_service(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            certs = root / "certs"
            generate(certs, "self-signed")
            anchor = certs / "trust.crt"
            server, ready = start_server(root, 0, 0, simulate_cec=True, tls_directory=certs,
                                         lose_first_submit_reply=False)
            try:
                identity = dict(software=SOFTWARE, softwareVersion=VERSION)
                previous = None
                for cold in (True, False):
                    receipt = root / ("cold.json" if cold else "resumed.json")
                    observed = establish_session(ready, root / "platform", anchor, receipt, require_cold=cold)
                    self.assertTrue(observed["completed"])
                    self.assertEqual(observed, json.loads(receipt.read_bytes()))
                    steps = {s["step"]: s for s in observed["steps"]}
                    self.assertEqual("cold-helper-no-credential" in steps, cold)
                    self.assertEqual(steps["download-catalog"]["entries"], 21)
                    self.assertEqual(steps["upload-catalog"]["entries"], 19)
                    status, reply = helper_response(ready, "/getTicket", identity)
                    self.assertEqual((status, reply["code"]), (200, 0))
                    current = reply["data"]["ticket"]
                    report = receipt.read_text(encoding="utf-8")
                    for secret in (current, TEST_LOGIN, TEST_PASSWORD):
                        self.assertNotIn(secret, report)
                    if previous:
                        self.assertNotEqual(previous, current)
                        status, reply = helper_response(ready, "/decryptTicket", {"ticket": previous})
                        self.assertEqual((status, reply["code"]), (200, 1))
                    peer = LocalPeer.from_endpoint(ready, anchor)
                    peer.ticket = current
                    self.assertTrue(peer.call("GET", "/resource/modelResources?upload=true"))
                    previous = current
            finally:
                server.terminate()
                server.wait(timeout=10)
