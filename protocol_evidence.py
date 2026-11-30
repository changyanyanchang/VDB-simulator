"""Evidence collector for the loopback test suite. Events contain no payloads or headers."""
import argparse
import csv
import json
import os
import sys
import threading
import unittest
from collections import Counter
from pathlib import Path
from uuid import uuid4


# Each row refers to the actual HTTP verb and route in V2.7. §4.14 has three messages.
ROUTES = [
    ("4.1", "POST", "/getTicket"), ("4.2", "POST", "/logout"),
    ("4.3", "GET", "/resource/modelResources"), ("4.4", "GET", "/resource/pageBosByArea"),
    ("4.5", "GET", "/resource/pageBosByBot"), ("4.6", "GET", "/projectBoRelInfo/getProjectList"),
    ("4.7", "POST", "/exchange/saveResourceList"), ("4.8", "POST", "/exchange/getResourceList"),
    ("4.9", "POST", "/exchange/downloadResources"), ("4.10", "POST", "/exchange/getDownloadStatus"),
    ("4.11", "GET", "/basic/sourceList"), ("4.12", "GET", "/exchange/downloadFile/{fileId}"),
    ("4.13", "POST", "/exchange/uploadFile"), ("4.14.1", "POST", "/exchange/getMultipartlargefile"),
    ("4.14.2", "POST", "/exchange/multipartUploadlargefile"),
    ("4.14.3", "POST", "/exchange/mergeChunkedfiles"), ("4.15", "GET", "/exchange/packageNameList"),
    ("4.16", "GET", "/user/generateVDBTicket"), ("4.17", "GET", "/exchange/searchAllPackageList"),
    ("4.18", "GET", "/exchange/getResourceListBySynergistic"), ("4.19", "POST", "/crs/getCrsListByPage"),
    ("4.20", "POST", "/decryptTicket"), ("4.21", "GET", "/softScenarioMapping/queryDatasetMapping"),
    ("4.22", "POST", "/softScenarioMapping/queryDataItems"), ("4.23", "POST", "/exchangeResource/oioToSoftware"),
    ("4.24", "POST", "/pushDataMsg/resourceList"), ("4.25", "POST", "/user/getDeptTree"),
    ("4.26", "POST", "/basic/relatedSoftwareList"),
]


class WireTrace:
    def __init__(self, directory):
        self.path = Path(directory) / (uuid4().hex + ".jsonl")
        self.lock = threading.Lock()

    def record(self, method, route, role, outcome):
        row = [method, route, role, outcome]
        with self.lock, self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")


def verify(output):
    output.mkdir(parents=True, exist_ok=False)
    trace = output / "requests"
    trace.mkdir()
    os.environ["VDB_SIM_TEST_TRACE"] = str(trace.resolve())
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent), "test_*.py")
    with (output / "tests.log").open("w", encoding="utf-8") as log:
        result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    counts = Counter()
    for path in trace.glob("*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            method, route, _, outcome = json.loads(line)
            counts[method, route, outcome] += 1
    checks = []
    for section, method, route in ROUTES:
        success = counts[method, route, "success"]
        rejection = counts[method, route, "rejected"]
        passed = (success == 0 and rejection > 0) if section == "4.2" else success > 0
        checks.append(dict(section=section, method=method, route=route, success=success,
                           rejected=rejection, passed=passed))
    with (output / "protocol.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(checks[0]))
        writer.writeheader()
        writer.writerows(checks)
    summary = dict(testCount=result.testsRun, skipped=len(result.skipped),
                   suitePassed=result.wasSuccessful(), missing=[r["section"] for r in checks if not r["passed"]])
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary))
    return result.wasSuccessful() and not result.skipped and not summary["missing"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run simulator tests and verify observed requests against §4.1–4.26.")
    parser.add_argument("--output", required=True, type=Path, help="new directory for the report, logs and request counts")
    sys.exit(0 if verify(parser.parse_args().output) else 1)
