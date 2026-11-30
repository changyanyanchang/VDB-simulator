"""Lookup and scene mapping operations, §§4.4–4.6 and §§4.19–4.22."""
import hashlib

from coordinate_models import CRS
from scene_mapping import registered_fields
from protocol_io import integer, require, shape, string, strings
from store import PROJECT, SCENARIO


def lookup_page(rows, query):
    def number(key, default):
        value = query.get(key, default)
        if isinstance(value, str):
            require(value.isascii() and value.isdigit() and len(value) <= 9, "invalid page number")
            value = int(value)
        return integer(value)
    size, current = number("size", 2000), number("current", 1)
    require(size <= 2000, "lookup page exceeds 2000")
    start = (current - 1) * size
    return {"records": rows[start:start + size], "total": len(rows), "current": current,
            "size": size, "pages": (len(rows) + size - 1) // size}


def object_id(name):
    return "obj-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def dropdown(platform, path, query, login_name):
    if path == "/projectBoRelInfo/getProjectList":
        shape(query, (), ("projectName", "current", "size", "userName"))
        project = {"projectId": PROJECT, "projectName": "Synthetic project", "createBy": "sim-user"}
        rows = [project] if (query.get("projectName", "").casefold() in project["projectName"].casefold() and
                             query.get("userName", login_name) in ("sim-user",login_name)) else []
    elif path == "/resource/pageBosByArea":
        shape(query, (), ("bo", "current", "size"))
        name = "Synthetic work area"
        rows = [{"id": "sim-area", "code": "SYN-AREA", "name": name}] if query.get("bo", "").casefold() in name.casefold() else []
    else:
        shape(query, ("bot",), ("bo", "current", "size", "projectId"))
        owner_type = string(query["bot"])
        owners = {s["bo"] for s in platform.seeds if s["bot"] == owner_type and s["bo"]}
        rows = [{"id": object_id(name), "name": name, "code": name} for name in sorted(owners)
                if query.get("bo", "").casefold() in name.casefold() and query.get("projectId", PROJECT) == PROJECT]
    return lookup_page(rows, query)


def crs_lookup(params, json_body):
    shape(params, ("isCodeSearch",), ("current", "size", "keyword"))
    mode = params["isCodeSearch"]
    if json_body:
        require(isinstance(mode, bool), "expected boolean isCodeSearch")
    else:
        require(mode in ("true", "false"), "expected boolean isCodeSearch")
        mode = mode == "true"
    keyword = params.get("keyword", "")
    require(isinstance(keyword, str), "invalid CRS search")
    candidates = [item for item in CRS if not keyword or
                  (item["code"] == keyword if mode else keyword.casefold() in item["description"].casefold())]
    return lookup_page(candidates, params)["records"]


def dataset_mappings(platform, query, software, version):
    shape(query, ("scenarioId", "software", "version"))
    if (query["scenarioId"], query["software"], query["version"]) != (SCENARIO, software, version):
        return []
    seeds = {s["typeId"]: s for s in platform.seeds if s["scene"]}
    return [{"id": "map-" + tid, "scenarioId": SCENARIO, "scenarioName": "Synthetic scene",
             "platformDatasetId": "src-" + tid, "platformDatasetCode": "src-" + tid,
             "platformDatasetName": item["typeCode"], "vdbDatasetId": tid, "vdbDatasetCode": item["typeCode"],
             "vdbDatasetName": item["typeCode"], "datasetType": "1" if item["dataType"] == "json" else "0",
             "datasetMappingName": item["typeCode"], "desc": None} for tid, item in seeds.items()]


def item_mappings(platform, body, layout):
    if layout == "object":
        shape(body, ("mappingIds",))
        body = body["mappingIds"]
    ids = strings(body)
    known = {"map-" + s["typeId"]: s for s in platform.seeds if s["scene"]}
    require(set(ids) <= known.keys(), "unknown scene dataset mapping")
    result = []
    for key in ids:
        code = known[key]["typeCode"]
        # Binary families are exchanged as whole source files. Do not assign
        # fabricated scene field identifiers to LAS mnemonics or SEG-Y offsets.
        for field,(source,label) in registered_fields(code).items():
            result.append({"id": object_id(key + "/" + field), "datasetMappingId": key,
                           "platformDataitemCode": source, "platformDataitemName": label or source,
                           "vdbDataitemCode": field, "vdbDataitemName": field, "desc": None})
    return result
