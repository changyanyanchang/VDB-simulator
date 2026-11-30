"""A persisted workstation registration must retain its service prefix after restart."""
import json
import tempfile
import unittest
from pathlib import Path

from acceptance import start_server
from local_tls import generate
from open_window import match_existing, persistent_ports


class DesktopRestartTest(unittest.TestCase):
    def test_auto_assignment_then_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "server.json"
            self.assertEqual(persistent_ports(path, 0, 0), (0, 0))
            path.write_text(json.dumps({"helperPort": 31111, "apiPort": 31112}))
            self.assertEqual(persistent_ports(path, 0, 0), (31111, 31112))
            self.assertEqual(persistent_ports(path, 32211, 0), (32211, 31112))
            with self.assertRaises(ValueError):
                persistent_ports(path, 31112, 0)

    def test_opening_a_cold_cec_workspace_recognizes_only_its_own_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            certs = root / "tls"
            generate(certs, "self-signed")
            process, endpoints = start_server(root, 0, 0, simulate_cec=True, tls_directory=certs)
            try:
                saved = root / "desktop.json"
                saved.write_text(json.dumps(endpoints), encoding="utf-8")
                self.assertTrue(match_existing(saved, 0, 0))
                self.assertFalse(match_existing(saved, 0, 0, full=False))
                endpoints["instanceId"] = "previous-instance"
                saved.write_text(json.dumps(endpoints), encoding="utf-8")
                self.assertFalse(match_existing(saved, 0, 0))
            finally:
                process.terminate()
                process.wait(timeout=10)
