"""Exercise the platform and the data-service decoder against identical attachment-derived cases."""
import argparse
import csv
import json
import subprocess
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

from conversion import ConversionFailure, STANDARD, VALIDATORS
from fixtures import group_resources
from group_expectations import FIELDS, GROUPS, STANDARD_FIELDS


def project_required(code):
    group = next(g["sourceRow"] for g in GROUPS if g["code"] == code)
    columns = {f["row"]: f["wire"] for f in STANDARD_FIELDS if f["group"] == group}
    return {columns[i] for f in FIELDS if f["group"] == group and f["requirement"] == "必填"
            for i in f["standardRows"]}


def record_bytes(record, key=None, number=None):
    if number is None:
        return json.dumps([record], ensure_ascii=False).encode("utf-8")
    # Insert an exact JSON number lexeme so the producer cannot round away an excess decimal.
    sentinel = "__matrix_numeric_lexeme__"
    raw = json.dumps([{**record, key: sentinel}], ensure_ascii=False)
    assert raw.count(sentinel) == 1
    return raw.replace(json.dumps(sentinel), number).encode("utf-8")


def cases():
    for source in group_resources():
        code = source["typeCode"]
        data = source["content"]
        def test(key, name, body, platform, native=None):
            return code, key, name, body, platform, platform if native is None else native
        yield test("", "complete-file", data, True)
        if code == "VDB_5":
            yield test("~ASCII", "missing-samples", data.split(b"~ASCII")[0], False)
            for category, replacement in (("sample-column-missing", b"1.0"), ("sample-not-numeric", b"1.0 unknown")):
                yield test("GR", category, data.replace(b"1.0 45.5", replacement), False)
            continue
        if code == "VDB_2067":
            yield test("trace", "truncated-last-sample", data[:-1], False)
            yield test("trace", "no-trace", data[:3600], False)
            yield test("binary-header", "unknown-sample-format", data[:3224]+b"\x7f\x7f"+data[3226:], False)
            continue
        records = json.loads(data)
        required = project_required(code)
        for key, (kind, places, mandatory) in STANDARD[code].items():
            row = next((r for r in records if r.get(key) is not None), records[0])
            # Both services may obtain either VDB_1 identity from its documented counterpart.
            copy_name = code == "VDB_1" and key in ("Well_Name","Wellbore_Name")
            may_omit = copy_name or not mandatory
            native_may_omit = may_omit and (copy_name or key not in required)
            yield test(key, "missing", record_bytes({k:v for k,v in row.items() if k != key}),
                       may_omit, native_may_omit)
            yield test(key, "null", record_bytes({**row,key:None}), may_omit, native_may_omit)
            yield test(key, "wrong-type", record_bytes({**row,key:{"value":1}}), False)
            if code == "VDB_314" and not kind:
                yield test(key, "unconfirmed-nonnull", record_bytes({**row,key:"001"}), False)
            elif kind == "date":
                yield test(key, "leap-year", record_bytes({**row,key:"2024-02-29"}), True)
                yield test(key, "invalid-day", record_bytes({**row,key:"2023-02-29"}), False)
            elif kind in ("decimal", "double"):
                number = Decimal(str(row[key]))
                if places is not None:
                    exact = format(number, f".{places}f")
                    yield test(key, "trailing-zero", record_bytes(row,key,exact+("0" if "." in exact else ".0")), True)
                    excess = exact+("1" if "." in exact else ".1")
                    yield test(key, "excess-precision", record_bytes(row,key,excess), False)
                yield test(key, "boolean-as-number", record_bytes({**row,key:True}), False)
            elif kind == "int":
                yield test(key, "fractional-integer", record_bytes(row,key,"1.5"), False)
                yield test(key, "integer-beyond-binary64", record_bytes(row,key,"9007199254740993"), True)
            elif mandatory and not copy_name:
                yield test(key, "blank-required", record_bytes({**row,key:"  "}), False)
        if code == "VDB_1":
            original=records[0]
            for val in (None, "  ", ""):
                yield test("Well_Name+Wellbore_Name", "both-empty-"+repr(val),
                           record_bytes({**original,"Well_Name":val,"Wellbore_Name":val}),False)


def run(native=None, output=None):
    results=[]
    with tempfile.TemporaryDirectory(prefix="vdb-field-cases-") as scratch:
        root=Path(scratch)
        manifest=[]
        for i,(code,key,label,body,expected,native_expected) in enumerate(cases()):
            suffix={"VDB_5":".las","VDB_2067":".sgy"}.get(code,".json")
            file=root/(str(i)+suffix)
            file.write_bytes(body)
            actual=True
            reason=""
            try:
                VALIDATORS[code](file)
            except ConversionFailure as error:
                actual=False
                reason=str(error)
            results.append(dict(dataset=code,field=key,case=label,expectedPlatform=expected,
                                platform=actual,platformReason=reason,expectedNative=native_expected))
            manifest.append(json.dumps({"code":code,"file":str(file)},ensure_ascii=False))
        if native:
            result=subprocess.run([str(native),"--check-batch"],input="\n".join(manifest)+"\n",
                                  capture_output=True,encoding="utf-8",check=True,timeout=180)
            answers=[json.loads(line) for line in result.stdout.splitlines()]
            if len(answers)!=len(results):
                raise ValueError(f"Native decoder returned {len(answers)} answers for {len(results)} files")
            for row,answer in zip(results,answers):
                if type(answer.get("ok")) is not bool:
                    raise ValueError("Native decoder response lacks a boolean verdict")
                row.update(native=answer["ok"],nativeReason=answer.get("error",""))
    if output:
        output.mkdir(parents=True,exist_ok=False)
        with (output/"field-rule-cases.csv").open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=results[0])
            writer.writeheader()
            writer.writerows(results)
    failures=[r for r in results if r["expectedPlatform"]!=r["platform"] or
              (native and r["expectedNative"]!=r["native"])]
    counts=dict(cases=len(results), datasets=len({r["dataset"] for r in results}),
                jsonKeys=len({(r["dataset"],r["field"]) for r in results if r["case"]=="missing"}),
                nativeTested=bool(native), failures=len(failures), byCase=dict(Counter(r["case"] for r in results)))
    if output:
        (output/"summary.json").write_text(json.dumps(counts,indent=2,ensure_ascii=False),encoding="utf-8")
    if failures:
        raise ValueError(f"{len(failures)} contract mismatches; first cases: " +
                         json.dumps(failures[:6],ensure_ascii=False))
    return counts


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-batch",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    print(json.dumps(run(args.native_batch,args.output),ensure_ascii=False))
