"""Cross-reference A01 project rules, A02 file declarations and an optional native run."""
import csv
import json
from collections import Counter

from group_expectations import FIELDS, GROUPS


PROJECT_SHEET = "Data_service（数据底座）"
LENGTHS = {170: 64, 171: 64, 172: 1000, 173: 128}
# Non-empty A01 column R cells. A blank is kept distinct from zero decimals.
PRECISION = {10: 2, 23: 2, 51: 2, 52: 2, 53: 2, 54: 2, 61: 2, 62: 4, 63: 4,
             64: 2, 65: 2, 66: 2, 67: 2, 70: 3, 71: 3, 72: 4, 73: 4, 74: 4,
             78: 2, 104: 2, 105: 2, 110: 2, 111: 2, 126: 2, 133: 2, 141: 2,
             142: 2, 146: 2, 168: 2, 169: 2}

# Source locations plus the specific unresolved question. These augment the tabular
# types/units rather than inventing a project-specific enum, default or conversion.
ROW_NOTES = {
    7: "井型传字符串；项目未附场景分类代码与显示名称的完整字典。",
    24: "A02 井分层!I4 对单名补全使用问句；井头信息的名称双向复制不外推到井分层。",
    25: "A01 U25 要求井筒。A02 井分层!H5 留空；缺少井筒的真实样型须复核工区归属。",
    27: "A01 L27 为 Top_MD，A02 井分层!C8 为 MD。二者并存应一致。I8 的 MD/TVDSS 备注不提供测深与海拔垂深的换算依据。",
    31: "A01 必填性待确认；A02 井分层!H7/I7 明确为必填，取界、系、统、组、段（含亚段）。",
    32: "项目标枚举，A02 登记字符串；没有完整接触关系字典或顶底接触如何合并的规则。",
    45: "A02 井斜数据!H18 要求由井口计算。须确认同井、已知的参照系和可比较的东西向偏移。",
    46: "A02 井斜数据!H19 要求由井口计算。须确认同井、已知的参照系和可比较的南北向偏移。",
    48: "A01 P48 为字符串；A02 井斜数据!D21:E21 为 double、小数位0。从项目分支标签到数字的映射待确认。",
    66: "岩石密度和颗粒密度使用不同标准键；颗粒密度的 A02 单位格为空。",
    83: "A01 U83 要求 MD，A02 时深关系!H5:H6 说 MD/TVDSS 可选其一且默认 TVDSS，G6 又标 TVDSS 必填。缺值优先级待确认。",
    85: "A01 K85 关联位置深度信息，A02 时深关系!G6/H5:H6 的要求有歧义。缺起算面时不在 MD/TVD/TVDSS 间复制。",
    99: "A01 L99 并列 Strata_Name/Layer_Name，A02 本表登记 Layer_Name。其他来源名称如何合并待确认。",
    134: "A02 列出分组标记和点坐标；嵌套环、孔洞、闭环与拓扑规则未登记。",
    136: "项目体 ID 和 A02 调查名称不是同一标识，跨项目 ID/名称绑定待确认。",
    137: "A01 P137 为 int，A02 传 string；保留原始测线文本和前导零，转入纯数值标识的策略待确认。",
    138: "A01 P138 为 int，A02 传 string；保留原始测线文本和前导零，转入纯数值标识的策略待确认。",
    142: "A01 S142 为 m，A02 解释层位_深度域_3D!F6 为 ms 且 H6 标注深度域。单位冲突，原数值保留待核。",
    162: "项目有多个关联层位，A02 每个记录为一个层名。场景格式与数组拆分约定待确认。",
    164: "项目几何与 A02 点经纬度已有对照。图件、外环、孔洞和坐标配准的传输约定待确认。",
    165: "项目允许字符串或整数，本地保留边界标记。A02 沉积相!D7/H7 登记整数及正整数组号，传输方向待确认。",
    166: "项目保存图件和配准文件；交付文件成员、编码、顺序及参考系约定待确认。",
    178: "上传包与场景推送批次来自不同协议字段；不得互换。具体必填条件依流程确认。",
    181: "本地成果有修订号，平台版本与本地修订号的映射尚无定义。",
}
RULES = {
    4: "A02 井头信息!L3:L4：两名仅一方有值时双向补全，均有值时保留各自值。",
    5: "A02 井头信息!L3:L4：两名仅一方有值时双向补全，均无值时缺少标识。",
    33: "A01 K33：相同单位及深度基准下，斜厚为层底测深减层顶测深。",
    34: "A01 K34：相同单位及深度基准下，垂厚为底界垂深减顶界垂深。",
    74: "平均孔喉半径和中值孔喉半径使用各自标准键。",
    91: "A02 测井曲线!H7：LAS 2.0；按 A01 J91 回传原件。",
    95: "由 LAS 深度轴读取原始采样深度和单位。",
    96: "读取 LAS 的 NULL 标记，仅将匹配该标记的样点识别为空值。",
    121: "A02 断层_时间域_3D!H4：Index 用 1、2、3……作分组标记。",
    129: "A02 断层_时间域_2D!H9：Index 用 1、2、3……作分组标记。",
    134: "A02 断层多边形!H8：Index 用 1、2、3……作分组标记。",
    149: "A02 数据编目V2.0!F85：SEG-Y；按 A01 J149 回传原件。",
    152: "首样时间和采样间隔分别从已知 SEG-Y 文件头、道头读取并保留源单位。",
    159: "A02 单井相!D8 未填类型，A01 P159 明确 string。",
    160: "A02 单井相!D9 未填类型，A01 P160 明确 string。",
    170: "A01 W170 限定岩心、井壁取心、岩屑录井、测井相、气测、成像测井、地震。",
    173: "A01 W173：证据类型为测井相时，测井相标识必填。",
}
GROUP_NOTES = {
    22: "钻井基础有标准模型页，但编目无独立登记编码。",
    162: "沉积相虽有编目和标准字段，岩相统计表的三个文件格式均待确认。",
    167: "单井相证据表无独立 VDB 编码；A01 的工程字段在本地核查。",
    174: "资源、修订和交换收据随实际业务记录核对，无独立地质数据集。",
}
EXTRA_PENDING = [
    ("井分层", "ELEVATION_TOP / ELEVATION_BOTTOM", "A02 井分层!I19:I20", "生成逻辑是问句，未给出高程参考面与转换公式。"),
    ("井分层", "X / Y", "A02 井分层!I23:I24", "坐标属于层顶、中点或层底未确定。"),
    ("解释层位_深度域_3D", "Inline / Crossline / Survey_Name", "A02 解释层位_深度域_3D!D7:D9", "三个字段的文件类型均为空。"),
    ("单井相证据表", "长度计量", "A01 Q170:Q173", "已给出 64/64/1000/128；平台未登记该表，也未说明编码字节和字符的计量差异。"),
    ("已登记日期字段", "date", "A02 井头信息!D19:D21 等日期类型格", "合成文件验证有效日历日期 YYYY-MM-DD；其他日期编码布局待软件模型确认。"),
]

def pending_notes(n, requirement, code, project_note=""):
    notes = [ROW_NOTES[n]] if n in ROW_NOTES else []
    if requirement == "条件必填" and n != 173:
        notes.append("项目表未写完整触发条件；另按已登记的文件必填约束核对。")
    if requirement == "待确认" or code == "待确认" or project_note == "待确认":
        notes.append("项目表标注待确认。")
    return notes


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def compare_run(acceptance):
    from field_samples import build_samples
    from fixtures import group_resources
    from local_field_samples import local_field_samples
    if acceptance is None:
        return {s["row"]: s for s in build_samples(group_resources(), local_field_samples())}, {}
    results = json.loads((acceptance / "results.json").read_bytes())
    receivers = json.loads((acceptance / "receiver.json").read_bytes())
    readbacks = json.loads((acceptance / "workstation-readback.json").read_bytes())
    if [r["sourceRow"] for r in results] != [g["sourceRow"] for g in GROUPS]:
        raise ValueError("Native run does not contain all 25 workbook groups in order")
    for group, result in zip(GROUPS, results):
        code = group["code"]
        if group["kind"] != "dataset" or group["download"] == "待确认":
            if not result.get("registration", {}).get("localProof"):
                raise ValueError(f"{group['name']}: missing local readback evidence")
            continue
        if result["workstation"]["reopened"] is not True:
            raise ValueError(f"{code}: missing reopened workstation data")
        if group["upload"] == "待确认":
            if "receiver" in result:
                raise ValueError(f"{code}: unexpected return on an unconfirmed upload direction")
            continue
        receiver = receivers[f"result-{code}"]
        ack = readbacks[f"result-{code}"]
        if (receiver != result["receiver"] or ack != result["readBack"] or ack["stage"] != "read-back"
                or receiver["fileId"] != result["submission"]["fileId"]
                or receiver["sha256"] != result["submission"]["sha256"]):
            raise ValueError(f"{code}: native and receiver receipts disagree")
    records = json.loads((acceptance / "field-samples.json").read_bytes())
    if [r["row"] for r in records] != [f["row"] for f in FIELDS]:
        raise ValueError("Native run does not contain every A01 field in source order")
    with (acceptance / "逐字段样本覆盖.csv").open(encoding="utf-8-sig", newline="") as stream:
        run = {int(r["A01行"]): r for r in csv.DictReader(stream)}
    for field, sample in zip(FIELDS, records):
        item = run[field["row"]]
        if (field["label"] != sample["label"] or item["项目字段"] != sample["label"]
                or item["样本载体"] != sample["carrier"] or json.loads(item["实际样本值"]) != sample["value"]):
            raise ValueError(f"A01 F{field['row']}: inconsistent native run and field receipt")
    return {r["row"]: r for r in records}, run


def protocol_references(sample):
    if sample["carrier"] == "project-local":
        return "工区本地字段，无独立接口"
    if sample["carrier"] in ("exchange-receipt", "metadata-example"):
        return "§4.3、4.7–4.12、4.15–4.18、4.23–4.24（依资源角色）"
    result = ["§4.3、4.8–4.12（获取已登记的下载文件）"]
    if sample["directions"]["scene"] != "待确认":
        result.append("§4.21–4.24（场景推送）")
    if sample["directions"]["upload"] != "待确认":
        result.append("§4.7、4.13/4.14、4.15–4.18（上传及协同读取）")
    return "；".join(result)


def collect(project, standard, samples, run):
    a01 = project.cells(PROJECT_SHEET)
    audit, pending, definitions = [], [], []
    def unresolved(group, field, location, reason):
        pending.append({"数据组": group, "字段或方向": field, "原件位置": location, "待明确的问题": reason})

    for group in GROUPS:
        start, name = group["sourceRow"], group["name"]
        sheet = standard.cells(name) if name in standard.sheets else {}
        columns = {label: col for col, label in sheet.get(2, {}).items()}
        required = columns.get("必填约束") or columns.get("约束")
        directions = [(col, group[key]) for col, key in (("H","download"), ("I","scene"), ("J","upload"))]
        for col, fmt in directions:
            if fmt == "待确认":
                unresolved(name, a01[3][col].replace("\n",""), f"A01 {col}{start}", "项目表没有确定此方向的传输格式。")
        if start in (22, 162, 167):
            unresolved(name, "独立交换登记", f"A01 D{start}", GROUP_NOTES[start])
        for i, row in sheet.items():
            if not row.get("A","").isdigit() or "C" not in row:
                continue
            def get(label):
                return row.get(columns.get(label), "")
            definitions.append({"A02字段位置":f"{name}!C{i}", "编目编码":group["code"],
                "键名": row["C"], "类型": get("数据类型"), "小数位":get("小数位数"),
                "单位":get("单位"), "标准约束":row.get(required,""),
                "规则或备注位置":" / ".join(f"{name}!{col}{i}" for label, col in columns.items()
                    if label in ("备注","数据规则","枚举值（附录字典）","后台计算服务规则","转换计算逻辑") and col in row)})
        for field in (f for f in FIELDS if f["group"] == start):
            n = field["row"]
            row = a01[n]
            label, sample = field["label"], samples[n]
            carrier = sample["carrier"]
            model_rows = list(field["standardRows"])
            if n == 134:
                model_rows = [i for i, r in sheet.items() if r.get("C") in sample["modelKeys"]]
            for sr in model_rows:
                if sr not in sheet:
                    raise ValueError(f"{name}!C{sr}: missing source field")
            def cell_values(c):
                return " / ".join(f"{sheet[i]['C']}={sheet[i].get(c) or '未注明'}" for i in model_rows)
            notes = pending_notes(n, row.get("U"), row.get("L"), row.get("W"))
            for note in notes:
                unresolved(name, label, f"A01 第{n}行", note)
            scope = GROUP_NOTES.get(start, "")
            if carrier == "project-local" and not scope:
                scope = "保留在工区；没有项目已启用的独立交换字段。"
            audit.append({
                "A01行": n, "数据组":name, "项目项":label, "项目表位置":f"{PROJECT_SHEET}!F{n}:W{n}",
                "编目位置": f"数据编目V2.0!G{group['catalogRow']}" if group["catalogRow"] else "",
                "对象类型":a01[start].get("E",""),"编目编码":group["code"], "项目模型映射":row.get("K",""),
                "项目表标准码":row["L"],"标准中文对应":row.get("G",""),
                "原表场景模型":a01[start].get("M",""),"原表场景中文项":row.get("N",""),
                "原表场景字段":row.get("O",""), "项目类型":row["P"],
                "项目长度":row.get("Q",""), "项目小数位":row.get("R",""), "项目单位":row.get("S",""),
                "原表示例位置":f"T{n}" if "T" in row else "",
                "项目必填性":row.get("U",""),"项目坐标声明":row.get("V",""),"项目表备注":row.get("W",""),
                "A02字段位置":" / ".join(f"{name}!C{i}" for i in model_rows),
                "文件类型":cell_values(columns.get("数据类型")),"文件小数位":cell_values(columns.get("小数位数")),
                "文件单位":cell_values(columns.get("单位")),"文件约束":cell_values(required),
                "下载":group["download"],"场景推送":group["scene"],"上传":group["upload"],
                "A03交付条款":protocol_references(sample), "处理规则":RULES.get(n,""),
                "交换范围":scope,"待确认":" ".join(notes),
                "样本载体":carrier, "样本值":json.dumps(sample["value"],ensure_ascii=False,separators=(",",":")),
                "验证范围":run[n]["验证范围"] if run else "独立合成样本；未指定工区验收记录",
            })
    for args in EXTRA_PENDING:
        unresolved(*args)
    return audit, pending, definitions


def export_review(project_path, standard_path, output, acceptance=None):
    from verify_workbooks import Workbook
    from zipfile import ZipFile
    samples, run = compare_run(acceptance)
    with ZipFile(project_path) as zp, ZipFile(standard_path) as zs:
        audit, pending, definitions = collect(Workbook(zp), Workbook(zs), samples, run)
    if len(audit) != 178 or len(Counter(r["数据组"] for r in audit)) != 25:
        raise ValueError("Expected 178 project items in 25 groups")
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "逐项原表规则核查.csv", audit)
    write_csv(output / "规则与方向待确认.csv", pending)
    write_csv(output / "相关模型字段原表位置.csv", definitions)
    return {"auditedItems":len(audit), "pendingDecisions":len(pending),
            "reviewedModelRows":len(definitions), "nativeRunLinked":acceptance is not None}
