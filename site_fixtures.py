"""Producer conformance example. All names, depths and identifiers are generated locally."""
import hashlib
import json

from conversion import ConversionFailure, STANDARD, _json_records


SITE_RESOURCE = "sim-tops-review"
GEOSCOPE_SOFTWARE = "GeoScope"
GEOSCOPE_VERSION = "4.0.1"

# The two §4.3 directories in the handbook have the same code/name pairs.
# Synthetic IDs belong only to this profile and never identify on-site resources.
GEOSCOPE_CATALOG = (
    ("VDB_1", "井头信息"), ("VDB_3", "井分层"), ("VDB_4", "井斜数据"),
    ("VDB_5", "测井曲线"), ("VDB_16", "时深关系"), ("VDB_301", "断层_时间域_3D"),
    ("VDB_302", "断层_深度域_3D"), ("VDB_303", "断层_时间域_2D"),
    ("VDB_304", "断层_深度域_2D"), ("VDB_305", "层位网格_时间域"),
    ("VDB_306", "层位网格_深度域"), ("VDB_308", "断层多边形"),
    ("VDB_313", "解释层位_时间域_3D"), ("VDB_314", "解释层位_深度域_3D"),
    ("VDB_315", "解释层位_时间域_2D"), ("VDB_316", "解释层位_深度域_2D"),
    ("VDB_2201", "地震数据"), ("VDB_2205", "岩性"), ("VDB_2206", "油水解释"),
    ("VDB_2208", "断层多边形-地震解释体"), ("VDB_2216", "原油性质"),
    ("VDB_2217", "地震子波"), ("VDB_2268", "地震子波1026"),
)


def geoscope_catalog():
    rows = []
    for code, name in GEOSCOPE_CATALOG:
        tops = code == "VDB_3"
        # Only the well-top model's owner and metadata were verified on site.
        # Other entries support discovery, without a fabricated owner or resource.
        rows.append({
            "typeId": "sim-strata" if tops else f"sim-geoscope-{code.lower()}",
            "typeCode": code, "typeName": name, "typePath": f"/sim/geoscope/{code}",
            "isTable": int(tops or code in STANDARD), "botPts": {"井筒": [name]} if tops else {},
            "metaFeilds": [{"bot": "井筒", "ptCode": None, "metaDataDtos": []}] if tops else [],
        })
    return rows


def site_sample():
    rows = []
    for index in range(8):
        rows.append({
            "Well_Name": "SYN-TOPS-REVIEW", "Strata_Name": f"SYN-LAYER-{index + 1:02}",
            "MD": 305.25 + index * 11.5, "TOP_TVD": 300.5 + index * 10.25,
            "Lith_probabilith": None, "Oilness": None, "Strata_Type": None,
        })
    content = json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {"resourceId": SITE_RESOURCE, "resourceName": "SYN-TOPS-REVIEW.json",
            "typeId": "sim-strata", "typeCode": "VDB_3", "dataType": "json", "bo": "",
            "bot": "井筒", "crs": "", "packageId": "sim-package-1",
            "fileName": "SYN-TOPS-REVIEW.json", "content": content,
            "sha256": hashlib.sha256(content).hexdigest(), "download": True, "scene": False, "upload": True}


def validate_producer_file(path):
    # This model is scoped only to the site-sample producer download. The consumer
    # and every submitted result still undergo the configured project validation.
    from decimal import Decimal
    with path.open(encoding="utf-8") as source:
        for record in _json_records(source):
            if not {"Well_Name", "Strata_Name", "MD"}.issubset(record):
                raise ConversionFailure("ItemValueNUllError", "Producer top marker is incomplete")
            if not record.keys() <= STANDARD["VDB_3"].keys():
                raise ConversionFailure("SoftDataFormatError", "Producer field outside registered model")
            if not all(isinstance(record[key], str) and record[key].strip() for key in ("Well_Name", "Strata_Name")):
                raise ConversionFailure("SoftDataFormatError", "Producer top marker has no well or layer name")
            for value in [record["MD"]] + ([record["TOP_TVD"]] if record.get("TOP_TVD") is not None else []):
                if type(value) not in (int, Decimal) or Decimal(value).normalize().as_tuple().exponent < -2:
                    raise ConversionFailure("SoftDataFormatError", "Producer depth must be metres to two decimal places")
