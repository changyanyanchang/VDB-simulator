"""Run both local certificate profiles through a real helper and HTTPS business listener."""
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from local_tls import find_openssl, generate
from store import SOFTWARE, VERSION


class LocalTlsTest(unittest.TestCase):
    def test_explicit_openssl_in_a_restricted_host(self):
        with patch.dict(os.environ, {"PALEO_VDB_SIM_OPENSSL": sys.executable, "PATH": ""}):
            self.assertEqual(Path(find_openssl()), Path(sys.executable))
        for value in ("relative-openssl", str(Path(sys.executable).with_name("missing-openssl"))):
            with self.subTest(value=value), patch.dict(os.environ, {"PALEO_VDB_SIM_OPENSSL": value}):
                with self.assertRaisesRegex(ValueError, "absolute path"):
                    find_openssl()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def start(self, mode):
        certs = self.root / mode
        generate(certs, mode)
        ready = self.root / (mode + ".json")
        proc = subprocess.Popen([
            sys.executable, "-B", str(Path(__file__).with_name("server.py")),
            "--state", str(self.root / ("state-" + mode)), "--port", "0", "--helper-port", "0",
            "--tls-cert", str(certs / "server.pem"), "--tls-key", str(certs / "server.key"),
            "--ready-file", str(ready)], stdout=subprocess.DEVNULL)
        def stop():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)
        self.addCleanup(stop)
        for _ in range(250):
            if ready.exists():
                return certs, json.loads(ready.read_text(encoding="utf-8"))
            if proc.poll() is not None:
                self.fail(f"HTTPS simulator exited with {proc.returncode}")
            time.sleep(.04)
        self.fail("HTTPS simulator did not become ready")

    def check_profile(self, mode):
        certs, ready = self.start(mode)
        expected = f"https://127.0.0.1:{ready['apiPort']}/vdb/sim"
        self.assertEqual(ready["base"], expected)
        helper = http.client.HTTPConnection("127.0.0.1", ready["helperPort"], timeout=4)
        self.addCleanup(helper.close)
        helper.request("POST", "/getTicket", json.dumps(dict(software=SOFTWARE, softwareVersion=VERSION)),
                       {"Content-Type": "application/json"})
        reply = json.load(helper.getresponse())
        self.assertEqual(reply["code"], 0)
        self.assertEqual(reply["data"]["domain"], expected)
        trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        trust.load_verify_locations(cafile=str(certs / "trust.crt"))
        client = http.client.HTTPSConnection("127.0.0.1", ready["apiPort"], context=trust, timeout=5)
        self.addCleanup(client.close)
        for direction in ("false", "true"):
            client.request("GET", "/vdb/sim/resource/modelResources?upload=" + direction,
                           headers={"Ticket": reply["data"]["ticket"]})
            response = client.getresponse()
            result = json.load(response)
            self.assertEqual(response.status, 200)
            self.assertEqual(result["code"], 0)
            self.assertTrue(any(row["typeCode"] == "VDB_3" for row in result["data"]))
        for context, name in ((ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "localhost"),
                              (trust, "unregistered.invalid")):
            with socket.create_connection(("127.0.0.1", ready["apiPort"]), timeout=4) as sock:
                with self.assertRaises(ssl.SSLCertVerificationError):
                    context.wrap_socket(sock, server_hostname=name)

    def test_development_self_signed(self):
        self.check_profile("self-signed")

    def test_site_root_and_issuer(self):
        self.check_profile("chain")
