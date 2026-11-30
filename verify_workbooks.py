"""Reconcile the simulator manifest with user-supplied original A01 and A02 workbooks.

The simulator and this verifier need only the Python standard library. Pass
workbook paths at runtime. The source workbooks are not part of the repository.
"""
import argparse
import hashlib
import json
import posixpath
import re
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from group_expectations import FIELDS, GROUPS, SOURCE_SHA256, STANDARD_FIELDS

M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


class Workbook:
    def __init__(self, archive):
        self.zip = archive
        sheets = ET.fromstring(archive.read("xl/workbook.xml")).find(M + "sheets")
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        paths = {r.attrib["Id"]: posixpath.normpath(posixpath.join("xl", r.attrib["Target"])).lstrip("/")
                 for r in rels}
        self.sheets = {s.attrib["name"]: paths[s.attrib[RID]] for s in sheets}
        self.strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            self.strings = ["".join(t.text or "" for t in si.iter(M + "t")) for si in shared]

    def cells(self, name):
        root = ET.fromstring(self.zip.read(self.sheets[name]))
        rows = {}
        for row in root.find(M + "sheetData"):
            cells = {}
            for c in row.findall(M + "c"):
                kind = c.get("t")
                v = c.findtext(M + "v", default="")
                if kind == "s":
                    v = self.strings[int(v)]
                elif kind == "inlineStr":
                    v = "".join(t.text or "" for t in c.iter(M + "t"))
                if v.strip():
                    cells[re.match("[A-Z]+", c.attrib["r"]).group()] = v.strip()
            if cells:
                rows[int(row.attrib["r"])] = cells
        return rows


def equal(location, actual, expected):
    if actual != expected:
        raise ValueError(f"{location}: original {actual!r} / simulator {expected!r}")


def verify_workbooks(project_path, standard_path):
    schema = json.loads(Path(__file__).with_name("standard_json_fields.json").read_text(encoding="utf-8"))
    with ZipFile(project_path) as z:
        a01 = Workbook(z).cells("Data_service（数据底座）")
    equal("A01 data rows", {r for r in a01 if r > 3 and a01[r].get("A", "").isdigit()},
          {f["row"] for f in FIELDS})
    equal("A01 groups", {r for r in a01 if r > 3 and "C" in a01[r]}, {g["sourceRow"] for g in GROUPS})
    for f in FIELDS:
        for col, key in (("F", "label"), ("L", "codeA01"), ("P", "shape"), ("S", "unit"), ("U", "requirement")):
            equal(f"A01 {col}{f['row']}", a01[f["row"]].get(col, ""), f[key])
    count = 0
    with ZipFile(standard_path) as z:
        a02 = Workbook(z)
        catalog = a02.cells("数据编目V2.0")
        for g in GROUPS:
            start = g["sourceRow"]
            for col, key in (("C", "name"), ("H", "download"), ("I", "scene"), ("J", "upload")):
                equal(f"A01 {col}{start}", a01[start][col], g[key])
            if g["code"]:
                equal(f"A01 D{start}", a01[start]["D"], g["code"])
                equal(f"A02 catalogue G{g['catalogRow']}", catalog[g["catalogRow"]]["G"], g["code"])
            if g["name"] not in a02.sheets:
                continue
            sheet = a02.cells(g["name"])
            for f in (f for f in STANDARD_FIELDS if f["group"] == start):
                equal(f"{g['name']} C{f['row']}", sheet[f["row"]]["C"], f["wire"])
            if g["code"] not in schema:
                continue
            # The stratigraphy sheet inserts a format column before the type.
            cols = {label: col for col, label in sheet[2].items()}
            type_col = cols["数据类型"]
            decimals_col = cols["小数位数"]
            required_col = cols.get("必填约束") or cols["约束"]
            actual = {}
            for n, row in sheet.items():
                if n < 3 or not row.get("A", "").isdigit() or not row.get("C"):
                    continue
                name = row["C"]
                if name in actual:
                    raise ValueError(f"{g['name']} C{n}: duplicate {name}")
                precision = row.get(decimals_col, "")
                actual[name] = [row.get(type_col, ""), int(precision) if precision.isdigit() else None,
                                row.get(required_col) == "必填"]
            equal(g["name"] + " wire definitions", actual, schema[g["code"]])
            count += len(actual)
    for label, path in (("A01", project_path), ("A02", standard_path)):
        equal(label + " SHA-256", hashlib.sha256(path.read_bytes()).hexdigest(), SOURCE_SHA256[label])
    return {"groups": len(GROUPS), "projectRows": len(FIELDS), "registeredJsonFields": count}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="A01 project data items workbook")
    parser.add_argument("standard", type=Path, help="A02 VDB exchange standard workbook")
    args = parser.parse_args()
    print(json.dumps(verify_workbooks(args.project, args.standard), ensure_ascii=False))
