"""Verify the local CEC, helper and trusted HTTPS service as a single workstation session."""
import argparse
import hashlib
import http.client
import json
import socket
import ssl
import tempfile
from contextlib import closing
from pathlib import Path

from acceptance import LocalPeer, check
from local_access import TEST_LOGIN, TEST_PASSWORD
from store import SOFTWARE, VERSION


def helper_response(ready, path, payload):
    """The loopback helper remains plain HTTP even when the granted platform requires TLS."""
    with closing(http.client.HTTPConnection("127.0.0.1", ready["helperPort"], timeout=8)) as conn:
        conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
        response = conn.getresponse()
        return response.status, json.loads(response.read())


def establish_session(ready, state_dir, trust_anchor, evidence_file, *, software=SOFTWARE,
                      version=VERSION, require_cold=True):
    """Perform a fresh synthetic sign-in and leave the tunnel and verified grant active.

    Use require_cold=False to sign in again on a running simulator. Returned evidence contains
    only verified observations. Credentials never leave the local process or simulated mailbox.
    """
    identity = {"software": software, "softwareVersion": version}
    peer = LocalPeer.from_endpoint(ready, trust_anchor)
    check(peer.trust is not None, "Handshake acceptance requires a trusted local HTTPS platform")
    steps = []
    evidence = {"software": software, "softwareVersion": version, "base": ready["base"],
                "helperTransport": "http-loopback", "platformTransport": "https", "steps": steps,
                "completed": False}
    target = Path(evidence_file)

    def record():
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(target)

    def step(name, path, payload, *, code=0, http=200, message=None):
        status, reply = helper_response(ready, path, payload)
        check(status == http and type(reply.get("code")) is int and reply["code"] == code
              and (message is None or reply.get("msg") == message), f"Unexpected {name} response")
        steps.append({"step": name, "path": path, "http": status, "code": code})
        return reply.get("data")

    def tls(ctx, hostname):
        with socket.create_connection(("127.0.0.1", ready["apiPort"]), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as conn:
                return conn.version(), hashlib.sha256(conn.getpeercert(binary_form=True)).hexdigest()

    def catalog_status(label, expected_http, ticket=None):
        with closing(http.client.HTTPSConnection("127.0.0.1", ready["apiPort"], context=peer.trust, timeout=8)) as conn:
            headers = {"Ticket": ticket} if ticket else {}
            conn.request("GET", peer.prefix + "/resource/modelResources?upload=false", headers=headers)
            response = conn.getresponse()
            result = json.loads(response.read())
            check(response.status == expected_http and result["code"] != 0, f"Unexpected {label} response")
            steps.append({"step": label, "http": response.status, "code": result["code"]})

    try:
        if require_cold:
            step("cold-helper-no-credential", "/getTicket", identity, code=1, message="Credential not found")
            evidence["initial"] = "Credential not found"
        step("incorrect-login-denied", "/local-cec/login", {"login": TEST_LOGIN, "password": "wrong"}, code=1)
        issued = step("password-accepted", "/local-cec/login", {"login": TEST_LOGIN, "password": TEST_PASSWORD})
        sms = json.loads((Path(state_dir) / "local-cec-sms.json").read_text(encoding="utf-8"))
        check(issued["challenge"] == sms["challenge"] and len(sms["code"]) == 6 and sms["code"].isdigit(),
              "Expected a matching local one-time SMS")
        step("incorrect-code-denied", "/local-cec/verify", dict(sms, code="invalid"), code=1)
        session = step("sms-accepted", "/local-cec/verify", sms)
        step("sms-replay-denied", "/local-cec/verify", sms, code=1)
        step("grant-before-tunnel-denied", "/local-cec/grant", session, code=1)
        # The synthetic closed tunnel drops TLS before the server sends its certificate. An untrusted
        # certificate would prove the peer was reachable and must not count as a disconnected tunnel.
        try:
            tls(peer.trust, "127.0.0.1")
        except (ssl.SSLEOFError, ConnectionResetError, ConnectionAbortedError):
            steps.append({"step": "business-before-tunnel-denied", "tlsHandshakeCompleted": False,
                          "scope": "simulated transport isolation"})
        else:
            raise RuntimeError("Business TLS was reachable before the synthetic tunnel opened")
        opened = step("tunnel-open", "/local-cec/connect", session)
        check(opened["tunnelOpen"] is True, "Local CEC did not open the tunnel")
        step("connected-but-unprovisioned", "/getTicket", identity, code=1, message="Credential not found")
        grant = step("workstation-grant-issued", "/local-cec/grant", session)
        check(grant["domain"] == ready["base"], "Local grant names an unexpected platform")
        step("wrong-domain-denied", "/save", dict(grant, domain=ready["base"] + "/other"), code=1)
        step("wrong-domain-did-not-provision", "/getTicket", identity, code=1, message="Credential not found")
        step("workstation-grant-saved", "/save", grant)
        step("unregistered-version-denied", "/getTicket", dict(identity, softwareVersion="unregistered"), code=1)
        result = step("registered-software-ticket", "/getTicket", identity)
        check(all(result.get(k) == v for k, v in identity.items()) and result.get("domain") == ready["base"]
              and grant["ticket"] and result.get("ticket") == grant["ticket"], "Unexpected delegated session")
        decoded = step("v2.7-workstation-identity", "/decryptTicket", {"ticket": result["ticket"]})
        check(all(decoded.get(k) == v for k, v in identity.items()) and decoded.get("loginName") == grant["loginName"],
              "Decrypted local identity disagrees with the grant")
        for name, ctx, host in (
                ("untrusted-certificate-denied", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "127.0.0.1"),
                ("wrong-server-name-denied", peer.trust, "unregistered.invalid")):
            try:
                tls(ctx, host)
            except ssl.SSLCertVerificationError:
                steps.append({"step": name, "verified": True})
            else:
                raise RuntimeError(f"{name} failed")
        protocol, fingerprint = tls(peer.trust, "127.0.0.1")
        steps.append({"step": "trusted-certificate-and-ip-san", "tls": protocol, "leafSha256": fingerprint})
        catalog_status("no-ticket-denied", 401)
        catalog_status("invalid-ticket-denied", 401, "invalid-synthetic-ticket")
        peer.ticket = result["ticket"]
        for direction in ("download", "upload"):
            catalogs = peer.call("GET", "/resource/modelResources?upload=" + ("true" if direction == "upload" else "false"))
            check(isinstance(catalogs, list) and any(row.get("typeCode") == "VDB_3" for row in catalogs),
                  f"Expected the synthetic strata grant in the {direction} catalog")
            steps.append({"step": direction + "-catalog", "entries": len(catalogs)})
        evidence.update(wrongTargetRejected=True, saved=True, verifiedTicket=True, completed=True)
        return evidence
    finally:
        record()


def main():
    from acceptance import start_server
    from local_tls import generate
    from site_fixtures import GEOSCOPE_SOFTWARE, GEOSCOPE_VERSION

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new directory for a sanitized handshake receipt")
    parser.add_argument("--profile", choices=("geoscope-catalog", "standard"), default="geoscope-catalog",
                        help="recorded GeoScope catalog shape or synthetic project registration")
    parser.add_argument("--tls-mode", choices=("self-signed", "chain"), default="self-signed",
                        help="development self-signed certificate or site root and intermediate")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    software, version = ((GEOSCOPE_SOFTWARE, GEOSCOPE_VERSION) if args.profile == "geoscope-catalog"
                         else (SOFTWARE, VERSION))
    receipt = out / "handshake.json"
    with tempfile.TemporaryDirectory(prefix="vdb-handshake-") as temp:
        state = Path(temp)
        certs = state / "tls"
        generate(certs, args.tls_mode)
        proc, ready = start_server(state, 0, 0, simulate_cec=True, tls_directory=certs,
                                   profile=args.profile, lose_first_submit_reply=False)
        try:
            evidence = establish_session(ready, state / "platform", certs / "trust.crt", receipt,
                                         software=software, version=version)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    counts = [row["entries"] for row in evidence["steps"] if "entries" in row]
    expected_counts = [23, 23] if args.profile == "geoscope-catalog" else [21, 19]
    evidence.update(profile=args.profile, certificateProfile=args.tls_mode, completed=counts == expected_counts)
    receipt.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    check(evidence["completed"], "The configured software received an unexpected directional catalog")
    print(json.dumps({"profile": args.profile, "certificateProfile": args.tls_mode, "steps": len(evidence["steps"]),
                      "downloadCatalog": counts[0], "uploadCatalog": counts[1], "receipt": str(receipt)},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
