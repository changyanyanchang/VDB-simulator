"""Verify the generated simulator files through the native SDK in a fresh project."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile

from fixtures import VERSION, fixture_manifest, seed_resources
from group_expectations import FIELDS, GROUPS, STANDARD_FIELDS
from conversion import ConversionFailure, validate_json_file


def verify_matrix(scratch):
    manifest = fixture_manifest()
    actual = {g["typeCode"]: g for g in manifest["groups"]}
    for operation in ("download", "scene", "upload"):
        supported = {g["code"] for g in GROUPS if g["kind"] == "dataset"
                     and g[operation] in ("JSON", "LAS", "SEG-Y", "原始 LAS", "原始 SEG-Y")}
        if {code for code,g in actual.items() if g[operation]} != supported:
            raise ValueError("A01 direction mismatch: " + operation)
    for group in GROUPS:
        fixture = actual.get(group["code"])
        if not fixture or fixture["format"] != "json":
            continue
        rows = fixture["rows"]
        keys = {key for row in rows for key in row}
        sheet = {f["row"]: f for f in STANDARD_FIELDS if f["group"] == group["sourceRow"]}
        mandatory = {f["wire"] for f in sheet.values() if f["requirement"] == "必填"}
        if not rows or any(not mandatory.issubset(row) for row in rows):
            raise ValueError("Missing A02 required values: " + group["code"])
        for key in sorted(mandatory):
            incomplete = dict(rows[0])
            del incomplete[key]
            if group["code"] == "VDB_1" and key == "Well_Name" and incomplete.get("Wellbore_Name"):
                # A02 井头信息 L3 supplies either name from the other.
                scratch.write_text(json.dumps([incomplete], ensure_ascii=False), encoding="utf-8")
                validate_json_file(scratch, code=group["code"])
                incomplete.pop("Wellbore_Name")
            scratch.write_text(json.dumps([incomplete], ensure_ascii=False), encoding="utf-8")
            try:
                validate_json_file(scratch, code=group["code"])
            except ConversionFailure as error:
                if error.code != "ItemValueNUllError":
                    raise
            else:
                raise ValueError(f"{group['code']}: converter accepted missing required field {key}")
        for project_field in FIELDS:
            if project_field["group"] == group["sourceRow"]:
                for number in project_field["standardRows"]:
                    if sheet[number]["wire"] not in keys:
                        raise ValueError(f"Missing mapped A01 row {project_field['row']} in {group['code']}")


def verify(executable):
    # A change to these bytes requires an explicit fixture-version decision.
    expected_v4 = {
        "90071992547409931": "d7e41e0ee9eb00582a057fc907d067d2553411ffdc713b7866af303b71f10260",
        "90071992547409932": "7821731ef7fa19499149f6c7e0fe9b0f445691a9f4a878476a4f5973f9d78df7",
        "90071992547409933": "7a627f4daa8cc6652ad9f95373d0872869f22c17e6e7a621901f4d62e6fe6a56",
        "90071992547409934": "70bcfe5548581df5e54ec341074aead58f6e09e50a00c8ad0b8f49de602f87c8",
    }
    data = seed_resources()
    original = {r["resourceId"]: r["sha256"] for r in data if r["resourceId"] in expected_v4}
    if VERSION != "4" or original != expected_v4 or len({r["resourceId"] for r in data}) != len(data):
        raise ValueError("unexpected fixture version, resource identity or SHA-256")
    with tempfile.TemporaryDirectory(prefix="paleo-vdb-fixtures-") as temp:
        verify_matrix(Path(temp) / "incomplete.tmp")
        for item in data:
            (Path(temp) / item["fileName"]).write_bytes(item["content"])
        subprocess.run([executable, "--simulator-fixtures", temp], check=True, timeout=60)


if __name__ == "__main__":
    verify(sys.argv[1])
