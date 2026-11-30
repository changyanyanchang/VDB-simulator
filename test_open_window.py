"""A persisted workstation registration must retain its service prefix after restart."""
import json
import tempfile
import unittest
from pathlib import Path

from open_window import persistent_ports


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
