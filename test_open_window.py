"""A persisted workstation registration must retain its service prefix after restart."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

from acceptance import start_server
from local_tls import generate
from open_window import match_existing, persistent_ports


class DesktopRestartTest(unittest.TestCase):
    def test_packaged_session_is_source_independent_and_shared_by_two_hosts(self):
        source = Path(__file__).resolve().parent
        manifest = json.loads((source/"desktop-runtime.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root/"installed runtime"
            runtime.mkdir()
            for name in manifest["files"]:
                shutil.copy2(source/name, runtime/name)
            state = root/"用户模拟状态"
            command = [sys.executable, "-B", str(runtime/"open_window.py"),
                       "--session-only", "--directory", str(state), "--helper-port", "0", "--port", "0"]
            # Isolate from the checkout and any build machine's PYTHONPATH. The
            # local module directory remains discoverable by normal script execution.
            env = dict(os.environ, PYTHONPATH="")
            hosts = [subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for _ in range(2)]
            ready = state/"server.json"
            def stop_owned_server():
                if not ready.is_file() or not match_existing(ready,0,0):
                    return
                pid=json.loads(ready.read_text(encoding="utf-8"))["pid"]
                os.kill(pid, signal.SIGTERM)
                for _ in range(100):
                    if not match_existing(ready,0,0):
                        return
                    time.sleep(.05)
                self.fail("The isolated test server failed to close")
            try:
                sessions = []
                for host in hosts:
                    stdout,stderr = host.communicate(timeout=80)
                    self.assertEqual(host.returncode, 0, stderr.decode("utf-8","replace"))
                    sessions.append(json.loads(stdout))
                first,second = sessions
                self.assertEqual(first,second)
                self.assertEqual(set(first),{"protocolVersion","base","apiPort","helperPort","trustAnchor","instanceId"})
                self.assertEqual(first["protocolVersion"],1)
                self.assertEqual(first["base"],f"https://127.0.0.1:{first['apiPort']}/vdb/sim")
                self.assertTrue(Path(first["trustAnchor"]).is_file())
                self.assertTrue(match_existing(ready,first["helperPort"],first["apiPort"]))
                self.assertTrue(json.loads((state/"handshake.json").read_text(encoding="utf-8"))["completed"])
                self.assertFalse((state/"project").exists())
                self.assertFalse((state/"data.sqlite").exists())
                self.assertFalse((runtime/"tls").exists())
                fake_project = root/"existing project"
                fake_project.mkdir()
                db = fake_project/"data.sqlite"
                db.write_bytes(b"workspace sentinel")
                for guarded_state in (fake_project, fake_project/"simulated"):
                    guarded = command.copy()
                    guarded[guarded.index(str(state))]=str(guarded_state)
                    self.assertNotEqual(subprocess.run(guarded,env=env,cwd=root,capture_output=True).returncode,0)
                self.assertEqual(list(fake_project.iterdir()),[db])
                self.assertEqual(db.read_bytes(),b"workspace sentinel")
                stop_owned_server()
                restarted=subprocess.run(command,env=env,cwd=root,capture_output=True,timeout=80,check=True)
                current=json.loads(restarted.stdout)
                self.assertNotEqual(current["instanceId"],first["instanceId"])
                self.assertEqual({k:v for k,v in current.items() if k!="instanceId"},
                                 {k:v for k,v in first.items() if k!="instanceId"})
                web_command = ["--web-admin" if s == "--session-only" else s for s in command]
                def launch_manager():
                    host = subprocess.run(web_command, env=env, cwd=root, capture_output=True, timeout=40)
                    self.assertEqual(host.returncode, 0, host.stderr.decode("utf-8", "replace"))
                    return json.loads(host.stdout)
                web = launch_manager()
                self.assertEqual(web["instanceId"], current["instanceId"])
                self.assertEqual(web, launch_manager())
                try:
                    for asset in ("", "admin.css", "admin.js", "api/catalog"):
                        with urlopen(web["adminUrl"] + asset, timeout=10) as response:
                            content = response.read()
                            self.assertTrue(content)
                            if asset == "api/catalog":
                                self.assertEqual(len(json.loads(content)["groups"]), 25)
                finally:
                    stop_owned_server()
                    for _ in range(200):
                        if not (state/"web-manager.json").exists():
                            break
                        time.sleep(.1)
                    self.assertFalse((state/"web-manager.json").exists())
            finally:
                for host in hosts:
                    if host.poll() is None:
                        host.terminate()
                    host.wait(timeout=10)
                stop_owned_server()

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
