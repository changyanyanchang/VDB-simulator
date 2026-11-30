"""Local specimen values for A01 rows without a transferable registered field.

Keep this data on the workstation side. An unregistered group or property never
acquires an exchange encoding, project permission or coordinate mapping here.
"""
import hashlib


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
        "167": "SYN-01", "168": 140.5, "169": 155.0, "170": "local synthetic interpretation",
        "171": "LOCAL-01", "172": "synthetic test observation", "173": "SYN-GR",
    }


def local_map_files():
    # A two-pixel synthetic image. Its world file supplies a local test affine
    # frame only. A01 leaves its transferable map/registration member list open.
    return {
        "local-synthetic-facies.ppm": b"P3\n2 1\n255\n12 85 105  208 140 82\n",
        "local-synthetic-facies.wld": b"25.0\n0.0\n0.0\n-25.0\n501450.0\n3320410.0\n",
    }
