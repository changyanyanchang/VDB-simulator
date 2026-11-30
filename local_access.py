"""Optional loopback test double for the documented CEC sign-in and tunnel lifecycle."""
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

from protocol_io import require, shape

TEST_LOGIN = "local-cec-operator"
TEST_PASSWORD = "local-training-only"
ROUTES = frozenset({"/local-cec/login", "/local-cec/verify", "/local-cec/connect",
                    "/local-cec/disconnect", "/local-cec/grant", "/local-cec/logout"})


def matches(actual, expected):
    return isinstance(actual, str) and bool(expected) and hmac.compare_digest(
        actual.encode("utf-8"), expected.encode("utf-8"))


class LocalAccess:
    def __init__(self, state_directory, clock=time.monotonic):
        self.mailbox = Path(state_directory) / "local-cec-sms.json"
        self.mailbox.unlink(missing_ok=True)
        self.clock = clock
        self.lock = threading.Lock()
        self.session = ""
        self.connected = False
        self.challenge = ""
        self.code = ""
        self.attempts = 0
        self.expires = 0.0

    def clear_challenge(self):
        self.challenge = ""
        self.code = ""
        self.attempts = 0
        self.mailbox.unlink(missing_ok=True)

    def tunnel_open(self):
        with self.lock:
            return self.connected

    def revoke_workstation(self, platform):
        self.connected = False
        platform.granted.clear()
        for role in ("workstation", "recipient"):
            platform.tickets[role] = secrets.token_urlsafe(32)

    def dispatch(self, path, body, platform):
        """Mock control routes are isolated from the versioned VDB API namespace."""
        with self.lock:
            if path == "/local-cec/login":
                shape(body, ("login", "password"))
                require(matches(body["login"], TEST_LOGIN) and matches(body["password"], TEST_PASSWORD),
                        "test login rejected")
                self.clear_challenge()
                self.challenge = secrets.token_urlsafe(16)
                self.code = f"{secrets.randbelow(1000000):06d}"
                self.expires = self.clock() + 120
                with tempfile.NamedTemporaryFile(dir=self.mailbox.parent, delete=False, mode="w",
                                                 encoding="utf-8") as message:
                    json.dump({"challenge": self.challenge, "code": self.code}, message)
                os.replace(message.name, self.mailbox)
                return {"challenge": self.challenge, "expiresInSeconds": 120}
            if path == "/local-cec/verify":
                shape(body, ("challenge", "code"))
                require(matches(body["challenge"], self.challenge), "unknown test challenge")
                if self.clock() >= self.expires:
                    self.clear_challenge()
                    require(False, "test challenge expired")
                if not matches(body["code"], self.code):
                    self.attempts += 1
                    if self.attempts >= 3:
                        self.clear_challenge()
                    require(False, "test code rejected")
                self.clear_challenge()
                self.revoke_workstation(platform)
                self.session = secrets.token_urlsafe(24)
                return {"session": self.session}
            require(path in ROUTES, "unknown test CEC control")
            shape(body, ("session",))
            require(matches(body["session"], self.session), "test CEC sign-in required")
            if path == "/local-cec/grant":
                require(self.connected, "test tunnel is closed")
                return {"domain": platform.base, "loginName": platform.local_login,
                        "ticket": platform.tickets["workstation"]}
            self.connected = path == "/local-cec/connect"
            if not self.connected:
                self.revoke_workstation(platform)
                if path == "/local-cec/logout":
                    self.session = ""
                    self.clear_challenge()
            return {"tunnelOpen": self.connected}
