"""Local specimen values for A01 rows without a transferable registered field.

Keep this data on the workstation side. An unregistered group or property never
acquires an exchange encoding, project permission or coordinate mapping here.
"""
import hashlib
from decimal import Decimal
import math


EVIDENCE_TYPES = frozenset(("岩心", "井壁取心", "岩屑录井", "测井相", "气测", "成像测井", "地震"))


def validate_local_evidence(values):
    """A01 rows 167–173 describe an observation in the project, without a wire model."""
    for key in ("167", "170", "172"):
        if not isinstance(values.get(key), str) or not values[key].strip():
            raise ValueError(f"A01 row {key} requires a nonempty text value")
    for key in ("168", "169"):
        value = values.get(key)
        if type(value) not in (int, float):
            raise ValueError(f"A01 row {key} requires a measured depth")
        depth = Decimal(str(value))
        if not depth.is_finite() or depth.as_tuple().exponent < -2:
            raise ValueError(f"A01 row {key} requires a finite depth with at most two decimal places")
    if values["168"] > values["169"]:
        raise ValueError("Evidence bottom is above its top")
    if values["170"] not in EVIDENCE_TYPES:
        raise ValueError("A01 row 170: unknown evidence type")
    for key, maximum in (("170", 64), ("171", 64), ("172", 1000), ("173", 128)):
        value = values.get(key, "")
        if not isinstance(value, str) or len(value) > maximum:
            raise ValueError(f"A01 row {key} requires text of at most {maximum} characters")
    if values["170"] == "测井相" and not values.get("173", "").strip():
        raise ValueError("A01 row 173: a log facies observation requires a log facies tag")


def validate_local_fields(values):
    """Check documented project types; unregistered enum dictionaries and geometries stay local."""
    validate_local_evidence(values)
    for key in ("22", "89", "150"):
        if not isinstance(values.get(key), str) or not values[key].strip():
            raise ValueError(f"A01 row {key} requires nonempty text")
    for key in ("90","161","163"):
        if key in values and values[key] is not None and not isinstance(values[key],str):
            raise ValueError(f"A01 row {key} requires text")
    for key in ("86","153"):
        if key in values and not isinstance(values[key],dict):
            raise ValueError(f"A01 row {key} requires a structured local value")
    if "23" in values and values["23"] is not None:
        v=values["23"]
        if type(v) not in (int,float) or not math.isfinite(v) or Decimal(str(v)).as_tuple().exponent < -2:
            raise ValueError("A01 row 23 requires a measured depth with at most two decimal places")
    if "97" in values and (not isinstance(values["97"],list) or any(
            n is not None and (type(n) not in (int,float) or not math.isfinite(n)) for n in values["97"])):
        raise ValueError("A01 row 97 requires numeric curve samples or a missing sample")
    if "162" in values and (not isinstance(values["162"],list) or not all(isinstance(x,str) for x in values["162"])):
        raise ValueError("A01 row 162 requires a list of stratum names")
    if "165" in values and type(values["165"]) not in (str,int):
        raise ValueError("A01 row 165 requires a textual or integer group label")


def local_field_samples():
    return {
        "22": "SYN-01", "23": 657.25,
        "35": False, "41": "grid north",
        "86": {"depthType": "MD", "unit": "m", "datum": "KB"},
        "87": "ms", "88": "TWT", "89": "SYN-MSL", "90": "positive downward",
        "97": [None, -998.5, 46.0],
        "150": "SYN-3D", "153": {"timeType": "TWT", "timeZero": "synthetic datum"},
        "161": "SYN-SCHEME-01",
        "162": ["SYN-B"], "163": "分流河道",
        "164": [[117.0, 30.0], [117.02, 30.0], [117.02, 30.02], [117.0, 30.0]],
        "165": "SYN-POLY-01",
        "166": {name: hashlib.sha256(data).hexdigest() for name, data in local_map_files().items()},
        "167": "SYN-01", "168": 140.5, "169": 155.0, "170": "测井相",
        "171": "LOCAL-01", "172": "synthetic test observation", "173": "SYN-GR",
    }


def local_map_files():
    # A two-pixel synthetic image. Its world file supplies a local test affine
    # frame only. A01 leaves its transferable map/registration member list open.
    return {
        "local-synthetic-facies.ppm": b"P3\n2 1\n255\n12 85 105  208 140 82\n",
        "local-synthetic-facies.wld": b"25.0\n0.0\n0.0\n-25.0\n501450.0\n3320410.0\n",
    }
