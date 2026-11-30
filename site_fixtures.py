"""Producer conformance example. All names, depths and identifiers are generated locally."""
import hashlib
import json

from conversion import ConversionFailure, STANDARD, _json_records


SITE_RESOURCE = "sim-tops-review"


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
