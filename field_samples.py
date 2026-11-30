"""Trace every A01 data item to a synthetic value and its actual carrier."""
import argparse
import csv
import hashlib
import json
import struct
from collections import Counter
from pathlib import Path

from a02_samples import UNCONFIRMED_STANDARD
from fixtures import fixture_manifest, group_resources
from group_expectations import FIELDS, GROUPS, STANDARD_FIELDS
from local_field_samples import local_field_samples, local_map_files


def require(ok, message):
    if not ok:
        raise ValueError(message)


def decode_las_fields(data, name):
    sections = {}
    active = ""
    for raw in data.decode("ascii").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("~"):
            active = line[1].upper()
            sections[active] = []
        else:
            sections[active].append(line)
    curves = [s.split(":", 1) for s in sections["C"]]
    samples = [list(map(float, s.split())) for s in sections["A"]]
    require(all(len(s) == len(curves) for s in samples), "LAS samples disagree with curve section")
    null_line = next(s for s in sections["W"] if s.startswith("NULL."))
    marker = float(null_line.split(":", 1)[0].split(".", 1)[1])
    raw = [s[1] for s in samples]
    depth_mnemonic, depth_unit = curves[0][0].strip().split(".", 1)
    curve_mnemonic, curve_unit = curves[1][0].strip().split(".", 1)
    return {
        91: {"file": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)},
        92: curves[1][1].strip(), 93: curve_mnemonic, 94: curve_unit,
        95: {"axis": depth_mnemonic, "unit": depth_unit, "samples": [s[0] for s in samples]},
        96: {"raw": raw, "null": marker, "values": [None if n == marker else n for n in raw]},
    }


def decode_segy_fields(data, name):
    require(len(data) >= 3840, "Truncated SEG-Y fixture")
    sample_interval, = struct.unpack_from(">H", data, 3216)
    fmt, = struct.unpack_from(">H", data, 3224)
    ext_headers, = struct.unpack_from(">h", data, 3504)
    require(fmt == 5 and ext_headers >= 0, "Fixture profile requires IEEE float32 and counted extended headers")
    offset = 3600 + 3200 * ext_headers
    lines, crosslines, amplitudes, delays, intervals = [], [], [], [], []
    while offset < len(data):
        require(offset + 240 <= len(data), "Partial trace header")
        delay, = struct.unpack_from(">h", data, offset + 108)
        count, interval = struct.unpack_from(">HH", data, offset + 114)
        inline, crossline = struct.unpack_from(">ii", data, offset + 188)
        require(count and offset + 240 + 4 * count <= len(data), "Partial trace samples")
        lines.append(inline)
        crosslines.append(crossline)
        delays.append(delay)
        intervals.append(interval)
        amplitudes.append(list(struct.unpack_from(f">{count}f", data, offset + 240)))
        offset += 240 + 4 * count
    return {
        149: {"file": name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)},
        151: {"inlineRange": [min(lines), max(lines)], "crosslineRange": [min(crosslines), max(crosslines)],
              "traceCount": len(lines)},
        152: {"delayMs": delays, "binaryIntervalUs": sample_interval, "traceIntervalUs": intervals},
        154: amplitudes,
    }


def write_local_inputs(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in local_map_files().items():
        (folder / name).write_bytes(data)
    values = local_field_samples()
    path = folder / "local-field-samples.json"
    path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    require(loaded == values, "Local samples were not read back intact")
    for name, digest in loaded["166"].items():
        require(hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, "Local map member changed")


def fixture_metadata(resource):
    # A standalone specimen can illustrate ID roles before any exchanges exist.
    # The native acceptance path replaces these with this run's actual receipts.
    return {
        174: {"bo": resource["bo"], "bot": resource["bot"]}, 175: resource["typeId"],
        176: resource["resourceId"], 177: {"fileId": "synth-file-example", "logId": "synth-log-example"},
        178: {"packageId": resource["packageId"], "pushDataBachId": "synth-scene-example"},
        179: {"sha256": resource["sha256"], "sourceId": "synth-source-example"},
        180: "pending-review", 181: {"localRevision": "synth-local-v1", "platformVersionMapping": "unconfirmed"},
    }


def build_samples(resources, local_values, metadata=None):
    groups = {g["sourceRow"]: g for g in GROUPS}
    by_code = {r["typeCode"]: r for r in resources}
    json_rows = {c: json.loads(r["content"]) for c, r in by_code.items() if r["dataType"] == "json"}
    curve = by_code["VDB_5"]
    volume = by_code["VDB_2067"]
    binaries = {**decode_las_fields(curve["content"], curve["fileName"]),
                **decode_segy_fields(volume["content"], volume["fileName"])}
    fields = {(f["group"], f["row"]): f["wire"] for f in STANDARD_FIELDS}
    synthetic_meta = metadata is None
    if synthetic_meta:
        metadata = fixture_metadata(by_code["VDB_3"])
    samples = []
    for field in FIELDS:
        n = field["row"]
        group = groups[field["group"]]
        code = group["code"]
        keys = [fields[field["group"], i] for i in field["standardRows"]]
        if n in metadata:
            carrier = "metadata-example" if synthetic_meta else "exchange-receipt"
            value = metadata[n]
        elif str(n) in local_values:
            carrier = "project-local"
            value = local_values[str(n)]
        elif n in binaries:
            carrier = "binary-file"
            value = binaries[n]
        elif n == 134:
            # A01 lists a geometric object as one item. A02 supplies ordered points.
            carrier = "json-geometry"
            keys = ["Index", "Fault_Name", "X", "Y", "Longitude", "Latitude"]
            value = [{k: r[k] for k in keys} for r in json_rows[code]]
        else:
            require(bool(keys) and code in json_rows, f"A01 row {n} lacks a field carrier")
            carrier = "json-file"
            value = [{key: r[key] for key in keys if key in r} for r in json_rows[code]]
            require(all(any(k in r and r[k] is not None for r in value) for k in keys),
                    f"A01 row {n} lacks a populated registered key {keys}")
        require(value is not None and value != "" and value != [], f"Empty A01 sample {n}")
        samples.append({"row": n, "groupRow": group["sourceRow"], "dataset": group["name"],
                        "typeCode": code, "label": field["label"], "codeA01": field["codeA01"],
                        "modelKeys": keys, "carrier": carrier, "value": value,
                        "directions": {d: group[d] for d in ("download", "scene", "upload")}})
    require([r["row"] for r in samples] == list(range(4, 182)), "A01 rows must be contiguous and unique")
    require({r["groupRow"] for r in samples} == set(groups), "A01 group coverage mismatch")
    return samples


def write_reports(root, samples, resources, *, acceptance=False, local_readback=None):
    (root / "field-samples.json").write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
    standard = json.loads(Path(__file__).with_name("standard_json_fields.json").read_text(encoding="utf-8"))
    registered = {r["typeCode"]: json.loads(r["content"]) for r in resources if r["dataType"] == "json"}
    rows = []
    for code, schema in standard.items():
        for key, (kind, precision, required) in schema.items():
            values = [r[key] for r in registered[code] if r.get(key) is not None]
            if key in UNCONFIRMED_STANDARD.get(code, {}):
                require(not values and not kind and not required, f"{code}.{key} policy changed")
                values = [UNCONFIRMED_STANDARD[code][key]]
                carrier = "candidate-only"
            else:
                require(bool(values), f"Missing A02 sample {code}.{key}")
                carrier = "json-file"
            rows.append(dict(typeCode=code, field=key, wireType=kind, decimals=precision,
                             required=required, carrier=carrier, values=values))
    (root / "standard-field-samples.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    write_pending_report(root, samples, rows)
    with (root / "逐字段样本覆盖.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["A01行", "数据组", "项目字段", "A01标准码原文", "关联A02字段", "样本载体",
                         "实际样本值", "下载", "场景", "上传", "验证范围"])
        for sample in samples:
            carrier = sample["carrier"]
            if carrier == "project-local" and local_readback is not None:
                scope = f"正式工区按来源 {local_readback['sourceId']} 只读重开并逐项比对；未启用独立交换字段"
            elif carrier == "project-local":
                scope = "本地样例文件已重读；独立交换字段待依附件确认"
            elif carrier == "exchange-receipt":
                scope = "本次真实的模拟运行收据与本地修订；平台版本对应关系待确认"
            elif acceptance:
                returned = sample["directions"]["upload"] != "待确认"
                scope = "工作站原件及修订已重开核对" + ("；接收端独立下载比对" if returned else "；上传方向待确认")
            else:
                scope = "独立合成样本值校验"
            writer.writerow([sample["row"], sample["dataset"], sample["label"], sample["codeA01"],
                             " / ".join(sample["modelKeys"]), carrier,
                             json.dumps(sample["value"], ensure_ascii=False, separators=(",", ":")),
                             *sample["directions"].values(), scope])
    return Counter(row["carrier"] for row in rows)


def write_pending_report(root, samples, standard):
    field_definitions = {f["row"]: f for f in FIELDS}
    notes = {
        27: "项目编码 Top_MD 与本组标准 MD 是同一层顶测深；双键同时出现须一致。",
        31: "项目标注待确认，二期井分层标准列 STRATA_LEVEL 为必填。",
        48: "项目列 string，井斜表将 Hor_Branch_Num 列为 int；样本按文件模型取整数，保留该差异。",
        134: "下载仅验证有序点和原始标记；闭环、环组、空洞和拓扑含义仍待确认。",
        137: "项目列 int，A02 按字符串保留主测线编号和前导零。",
        138: "项目列 int，A02 按字符串保留联络测线编号和前导零。",
        142: "项目深度域 Z 的单位是 m，A02 数据集页列 ms；保留原值，未换算。",
        181: "本地修订可核实；平台版本和本地修订之间的映射待登记。",
    }
    fields = []
    for s in samples:
        n = s["row"]
        declaration = field_definitions[n]
        reasons = []
        if s["carrier"] == "project-local":
            reasons.append("使用工作站本地样例；该项没有已启用的独立文件交换定义。")
        if declaration["requirement"] == "待确认" or declaration["codeA01"] == "待确认":
            reasons.append("A01 对字段约束或标准编码注明待确认。")
        if n in notes:
            reasons.append(notes[n])
        if reasons:
            fields.append({"row": n, "group": s["dataset"], "field": s["label"], "reasons": reasons,
                           "sample": s["value"]})
    directions = []
    for g in GROUPS:
        unresolved = [d for d in ("download", "scene", "upload") if g[d] == "待确认"]
        if unresolved or g["kind"] != "dataset":
            directions.append({"group": g["name"], "groupRow": g["sourceRow"], "typeCode": g["code"],
                               "scope": g["kind"], "directionsWithoutFormat": unresolved,
                               "independentRegistrationAvailable": g["kind"] == "dataset" and g["download"] != "待确认"})
    pending = {"projectFields": fields, "datasetDirectionsAndRegistration": directions,
               "untypedStandardKeys": [s for s in standard if s["carrier"] == "candidate-only"]}
    (root / "pending-fields-and-directions.json").write_text(
        json.dumps(pending, ensure_ascii=False, indent=2), encoding="utf-8")


def export(root):
    root.mkdir(parents=True, exist_ok=False)
    resources = group_resources()
    for r in resources:
        folder = root / "inputs" / r["typeCode"]
        folder.mkdir(parents=True)
        (folder / r["fileName"]).write_bytes(r["content"])
    write_local_inputs(root / "local-inputs")
    samples = build_samples(resources, fixture_manifest()["localFieldSamples"])
    counts = write_reports(root, samples, resources)
    print(f"{len(samples)} A01 items in {len(GROUPS)} groups; A02 {dict(counts)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new directory for samples and coverage")
    export(parser.parse_args().output)
