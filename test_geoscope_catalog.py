"""Reproduce the handbook's GeoScope catalog with local-only IDs and bytes."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from acceptance import LocalPeer, check, start_server
from handshake_flow import establish_session, helper_response
from local_tls import generate
from site_fixtures import GEOSCOPE_SOFTWARE, GEOSCOPE_VERSION


# SHA-256 of sorted code<TAB>name<LF> pairs transcribed independently from handbook page 5.
HANDBOOK_NAMES_SHA256 = "ba92646a94f6a8aa6bc10be516d0f5f7a846bd8472e1751e3cd209786d74d499"


def verify_handbook_catalog(root):
    certificates = root / "certificates"
    generate(certificates, "self-signed")
    proc, ready = start_server(root, 0, 0, profile="geoscope-catalog", simulate_cec=True,
                               tls_directory=certificates, lose_first_submit_reply=False)
    try:
        identity = {"software": GEOSCOPE_SOFTWARE, "softwareVersion": GEOSCOPE_VERSION}
        trust = certificates / "trust.crt"
        handshake = establish_session(ready, root / "platform", trust, root / "handshake.json",
                                      software=GEOSCOPE_SOFTWARE, version=GEOSCOPE_VERSION)
        check(handshake["completed"], "GeoScope cold session did not finish")
        for variation in ({"software": "geoscope"}, {"softwareVersion": "5.0.0"}):
            status, result = helper_response(ready, "/getTicket", {**identity, **variation})
            check(status == 200 and result["code"] != 0, "Unknown software registration was accepted")
        peer = LocalPeer.from_endpoint(ready, trust)
        status, reply = helper_response(ready, "/getTicket", identity)
        check(status == 200 and reply["code"] == 0, "Valid registered helper session unavailable")
        peer.ticket = reply["data"]["ticket"]
        observations = {}
        for direction, flag in (("download", "false"), ("upload", "true")):
            rows = peer.call("GET", "/resource/modelResources?upload=" + flag)
            pairs = sorted((r["typeCode"], r["typeName"]) for r in rows)
            digest = hashlib.sha256("".join(f"{c}\t{n}\n" for c, n in pairs).encode("utf-8")).hexdigest()
            check(len(rows) == len({r["typeId"] for r in rows}) == 23, "Unexpected GeoScope catalog size")
            check(digest == HANDBOOK_NAMES_SHA256, "Catalog codes or names differ from the handbook")
            check(all(r["typeId"].startswith("sim-") for r in rows), "Catalog IDs must be synthetic")
            tops = next(r for r in rows if r["typeCode"] == "VDB_3")
            check(tops["isTable"] == 1 and tops["botPts"] == {"井筒": ["井分层"]}
                  and tops["metaFeilds"] == [{"bot": "井筒", "ptCode": None, "metaDataDtos": []}],
                  "Well-top owner or metadata differs from the site observation")
            observations[direction] = {"count": len(rows), "pairsSha256": digest, "models": rows}
        dataset = next(r for r in observations["download"]["models"] if r["typeCode"] == "VDB_3")
        page = peer.call("POST", "/exchange/getResourceList", {
            "types": [dataset["typeId"]], "bot": "井筒", "current": 1, "size": 10, "packageId": "sim-package-1",
        })
        check(page["total"] == 1 and len(page["records"]) == 1, "Expected one local site-sample resource")
        resource = page["records"][0]["resourceId"]
        log = peer.call("POST", "/exchange/downloadResources", {
            "typeId": dataset["typeId"], "bot": "井筒", "resources": [{"resourceId": resource}],
        })[0]["logId"]
        for expected in ("WAIT", "PROCESS", "SUCCESS"):
            result = peer.call("POST", "/exchange/getDownloadStatus", [log])[0]
            check(result["id"] == log and result["statusCode"] == expected, "Unexpected conversion status")
        raw = peer.call("GET", "/exchange/downloadFile/" + result["fileId"], raw=True)
        layers = json.loads(raw)
        check(len(layers) == 8 and all(r["Well_Name"] == "SYN-TOPS-REVIEW" and "Bottom_MD" not in r
                                      for r in layers), "Incomplete synthetic layer tops did not round-trip")
        observations["sample"] = {"rows": len(layers), "fileSha256": hashlib.sha256(raw).hexdigest()}
        (root / "catalog-check.json").write_text(json.dumps(observations, indent=2, ensure_ascii=False) + "\n",
                                               encoding="utf-8")
    finally:
        proc.terminate()
        proc.wait(timeout=10)


class GeoScopeCatalogTest(unittest.TestCase):
    def test_cold_start_both_catalogs_and_well_tops(self):
        with tempfile.TemporaryDirectory() as root:
            verify_handbook_catalog(Path(root))
