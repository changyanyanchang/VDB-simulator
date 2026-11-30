"""Local administration through the workstation and collaborative-platform VDB APIs."""
import hashlib
import http.client
import io
import re
import tempfile
from contextlib import closing, contextmanager
from itertools import zip_longest
from pathlib import Path
from urllib.parse import quote, unquote, urlencode

from acceptance import LocalPeer
from conversion import ConversionFailure, VALIDATORS, _json_records
from fixtures import seed_resources
from group_expectations import FIELDS, GROUPS
from handshake_flow import helper_response
from protocol_io import filename
from server import LOCAL_PLATFORM_SESSION, PLATFORM_SOFTWARE
from store import PROJECT, SCENARIO, SCENE_BATCH, SOFTWARE, VERSION


class AdminError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def require(condition, status, message):
    if not condition:
        raise AdminError(status, message)


def pages(peer, path, **filters):
    # A completed upload can add packages while another user reads this listing.
    current = 1
    while True:
        query = urlencode(dict(filters, current=current, size=100))
        page = peer.call("GET", path + "?" + query)
        records = page["records"]
        require(page["current"] == current and len(records) <= 100, 502, "VDB 返回了无效的分页。")
        yield from records
        if current * 100 >= page["total"]:
            break
        require(len(records) == 100, 502, "VDB 分页不完整，请重新读取。")
        current += 1


def same_json_value(a, b):
    # JSON numbers include integral and decimal spellings. Boolean is a separate type.
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_json_value(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_json_value(x, y) for x, y in zip(a, b))
    return a == b and isinstance(a, bool) == isinstance(b, bool)


def matches_sample(sample, path, digest):
    if sample["dataType"] != "json":
        return digest == sample["sha256"]
    with path.open(encoding="utf-8-sig") as actual, io.TextIOWrapper(io.BytesIO(sample["content"]), encoding="utf-8-sig") as expected:
        return all(same_json_value(a, b) for a, b in zip_longest(_json_records(actual), _json_records(expected), fillvalue=object()))


@contextmanager
def file_response(peer, file_id):
    """Read §4.12 directly from the local peer. Never follow a redirect or use a proxy."""
    conn = (http.client.HTTPSConnection("127.0.0.1", peer.port, context=peer.trust, timeout=30)
            if peer.trust else http.client.HTTPConnection("127.0.0.1", peer.port, timeout=30))
    with closing(conn):
        conn.request("GET", peer.prefix + "/exchange/downloadFile/" + quote(file_id, safe=""),
                     headers={"Ticket": peer.ticket})
        with conn.getresponse() as response:
            disposition = response.getheader("Content-Disposition", "")
            match = re.fullmatch(r"attachment; filename\*=UTF-8''(.+)", disposition, re.IGNORECASE)
            length = response.getheader("Content-Length", "")
            require(response.status == 200 and match and re.fullmatch(r"[0-9]{1,20}", length)
                    and response.headers.get_content_type() == "application/octet-stream",
                    502, "接收端未取得完整的 VDB 文件响应。")
            name = filename(unquote(match[1], errors="strict"))
            yield response, name, int(length)


class AdminProtocol:
    def __init__(self, ready, trust_anchor, mapping_body="array"):
        self.ready = dict(ready)
        self.anchor = trust_anchor
        self.software = ready.get("software", SOFTWARE)
        self.version = ready.get("softwareVersion", VERSION)
        self.batch_id = ready.get("sceneBatchId", SCENE_BATCH)
        self.mapping_body = mapping_body
        if mapping_body not in ("array", "object"):
            raise ValueError("Unsupported §4.22 mapping layout")
        LocalPeer.from_endpoint(ready, trust_anchor)
        self.samples = {s["resourceId"]: s for s in seed_resources()}

    def platform(self):
        peer = LocalPeer.from_endpoint(self.ready, self.anchor)
        peer.ticket = peer.call("GET", "/user/generateVDBTicket?" + urlencode(
            {"software": PLATFORM_SOFTWARE, "softwareVersion": self.version}),
            headers={"Authorization": "Bearer " + LOCAL_PLATFORM_SESSION})
        return peer

    def software_peer(self):
        identity = {"software": self.software, "softwareVersion": self.version}
        status, reply = helper_response(self.ready, "/getTicket", identity)
        data = reply.get("data")
        require(status == 200 and reply.get("code") == 0 and isinstance(data, dict)
                and data.get("domain") == self.ready["base"] and all(data.get(k) == v for k, v in identity.items())
                and isinstance(data.get("ticket"), str) and data["ticket"], 503,
                "工作站未取得本次会话的 VDB 票据，请检查本地模拟 CEC 登录和隧道。")
        peer = LocalPeer.from_endpoint(self.ready, self.anchor)
        peer.ticket = data["ticket"]
        return peer

    def mappings(self, peer):
        query = urlencode({"scenarioId": SCENARIO, "software": self.software, "version": self.version})
        return {(m["vdbDatasetId"], m["vdbDatasetCode"]): m["id"]
                for m in peer.call("GET", "/softScenarioMapping/queryDatasetMapping?" + query)}

    def catalog(self):
        client = self.software_peer()
        grants = {}
        for direction, upload in (("upload", "true"), ("download", "false")):
            models = client.call("GET", "/resource/modelResources?upload=" + upload)
            grants[direction] = {(m["typeId"], m["typeCode"]) for m in models}
        scene = self.mappings(client)
        groups = []
        for g in GROUPS:
            code = g["code"]
            seeds = [s for s in self.samples.values() if s["typeCode"] == code]
            type_id = seeds[0]["typeId"] if seeds else ""
            pair = (type_id, code)
            formats = {"download": g["download"], "push": g["scene"], "upload": g["upload"]}
            permissions = {k: pair in grants[k] and formats[k] != "待确认" for k in grants}
            permissions["push"] = pair in scene and permissions["download"] and formats["push"] != "待确认"
            samples = [{"id": s["resourceId"], "name": s["resourceName"], "fileName": s["fileName"],
                        "format": s["dataType"], "bo": s["bo"], "bot": s["bot"], "bytes": len(s["content"]),
                        "sha256": s["sha256"]} for s in seeds if permissions["download"]]
            fields = [{"row": f["row"], "code": f["codeA01"], "name": f["label"], "type": f["shape"],
                       "unit": f["unit"], "requirement": f["requirement"]} for f in FIELDS if f["group"] == g["sourceRow"]]
            if g["kind"] == "metadata":
                reason = "交换对象与资源绑定随业务资源传递。"
            elif g["kind"] == "unregistered":
                reason = "附件未给出独立的数据集登记编码。"
            elif any(value == "待确认" for value in formats.values()):
                reason = "标为待确认的方向尚无附件约定的交换格式。"
            elif not all(permissions.values()):
                reason = "当前软件登记或场景映射未开放全部方向。"
            else:
                reason = ""
            groups.append({"id": str(g["sourceRow"]), "name": g["name"], "code": code, "kind": g["kind"],
                           "typeId": type_id, "formats": formats, "permissions": permissions, "reason": reason,
                           "fields": fields, "samples": samples})
        return {"groups": groups, "software": self.software, "version": self.version, "projectId": PROJECT}

    def batch(self, platform):
        query = urlencode({"pushDataBachId": self.batch_id})
        rows = platform.call("POST", "/pushDataMsg/resourceList?" + query)
        members = []
        for r in rows:
            s = self.samples.get(r["resourceId"], {})
            members.append({"resourceId": r["resourceId"], "name": s.get("resourceName", r["resourceId"]),
                            "code": r["typeName"], "status": r["status"], "errorDetail": r["errorDetail"],
                            "bo": r["bo"], "bot": r["bot"]})
        return {"batchId": self.batch_id, "members": members}

    def push(self, sample_ids):
        require(isinstance(sample_ids, list) and 0 < len(sample_ids) <= len(self.samples)
                and all(isinstance(i, str) and i in self.samples for i in sample_ids)
                and len(set(sample_ids)) == len(sample_ids), 400, "请选择有效且不重复的样本。")
        catalog = self.catalog()
        allowed = {s["id"] for group in catalog["groups"] if group["permissions"]["push"] for s in group["samples"]}
        require(set(sample_ids) <= allowed, 403, "所选数据组未开放场景推送。")
        platform = self.platform()
        mappings = self.mappings(platform)
        selected = [self.samples[i] for i in sample_ids]
        ids = []
        for s in selected:
            mid = mappings.get((s["typeId"], s["typeCode"]))
            require(mid, 403, "场景登记中缺少所选数据集的映射。")
            if mid not in ids:
                ids.append(mid)
        items = platform.call("POST", "/softScenarioMapping/queryDataItems",
                              ids if self.mapping_body == "array" else {"mappingIds": ids})
        mapped = {r["datasetMappingId"] for r in items}
        require(all(s["dataType"] != "json" or mappings[(s["typeId"], s["typeCode"])] in mapped for s in selected),
                409, "所选 JSON 数据集缺少场景数据项映射。")
        dto = [{"id": s["resourceId"], "typeId": s["typeId"], "inputFormat": s["dataType"]} for s in selected]
        ok = platform.call("POST", "/exchangeResource/oioToSoftware", {"dataSource": "sim-source", "scenarioId": SCENARIO,
                           "projectId": PROJECT, "software": self.software, "dtoList": dto})
        require(ok is True, 502, "VDB 未接受此次场景推送。")
        batch = self.batch(platform)
        batch["members"] = [r for r in batch["members"] if r["resourceId"] in sample_ids]
        require(len(batch["members"]) == len(sample_ids), 502, "VDB 已受理推送，但批次回执不完整，请刷新推送记录。")
        return batch

    def results(self, peer, package_id=None):
        results = {}
        for package in pages(peer, "/exchange/searchAllPackageList", software=self.software):
            if package_id is not None and package["id"] != package_id:
                continue
            for item in pages(peer, "/exchange/getResourceListBySynergistic", packageId=package["id"]):
                key = package["id"], item["id"]
                result = results.setdefault(key, {"packageId": key[0], "packageName": package["packageName"], "id": key[1],
                    "name": item["resourceName"], "code": item["typeCode"], "bo": item["bo"], "bot": item["bot"], "files": []})
                # §4.18 carries the member ID. Only a §4.12 download exposes its filename.
                result["files"].append({"id": item["vdbFileId"], "name": ""})
        return list(results.values())

    def member(self, package_id, resource_id, file_id):
        require(all(isinstance(v, str) and 0 < len(v) <= 300 for v in (package_id, resource_id, file_id)),
                400, "成果包、资源和文件标识均为必填。")
        peer = self.platform()
        for result in self.results(peer, package_id):
            if result["id"] == resource_id and any(f["id"] == file_id for f in result["files"]):
                return peer, result
        raise AdminError(404, "此成果包中没有接收端可读取的对应资源文件。")

    def verify(self, package_id, resource_id, file_id, sample_id=None, expected_sha=None):
        require(expected_sha is None or isinstance(expected_sha, str) and re.fullmatch(r"[A-Fa-f0-9]{64}", expected_sha),
                400, "参考文件的 SHA-256 应为 64 位十六进制数。")
        require(sample_id is None or isinstance(sample_id, str) and sample_id in self.samples, 400, "参考样本不存在。")
        require(sample_id is None or expected_sha is None, 400, "请一次选择一种核对依据。")
        peer, result = self.member(package_id, resource_id, file_id)
        code = result["code"]
        sample = self.samples.get(sample_id)
        require(not sample or sample["typeCode"] == code, 400, "参考样本与回传资源的数据组不一致。")
        form = next((s["dataType"] for s in self.samples.values() if s["typeCode"] == code), "")
        hash_value = hashlib.sha256()
        read = 0
        with tempfile.TemporaryDirectory(prefix="vdb-web-check-") as tmp:
            path = Path(tmp) / "result"
            with file_response(peer, file_id) as (response, name, size), path.open("wb") as out:
                while block := response.read(256 * 1024):
                    out.write(block)
                    hash_value.update(block)
                    read += len(block)
            require(read == size, 502, "接收端读回的文件长度与 VDB 声明不符。")
            digest = hash_value.hexdigest()
            validator = VALIDATORS.get(code)
            valid = False
            diagnostic = "当前数据集缺少已登记的格式校验器。"
            if validator:
                try:
                    validator(path)
                    valid = True
                    diagnostic = "已按数据组登记格式校验完整文件。"
                except ConversionFailure as exc:
                    diagnostic = f"{exc.code} · {exc}"
                except UnicodeError:
                    diagnostic = "文本编码不符合所登记的格式。"
            comparison = "not-compared"
            if expected_sha:
                comparison = "match" if expected_sha.lower() == digest else "different"
            elif sample:
                try:
                    comparison = "match" if matches_sample(sample, path, digest) else "different"
                except (ConversionFailure, UnicodeError):
                    comparison = "different"
            with path.open("rb") as stream:
                first = stream.read(2048 if form != "sgy" else 128)
            preview = first.hex(" ") if form == "sgy" else first.decode("utf-8-sig", errors="replace")
        url = "/api/download?" + urlencode({"packageId": package_id, "resourceId": resource_id, "fileId": file_id})
        return {"fileId": file_id, "name": name, "bytes": read, "sha256": digest, "format": form, "valid": valid,
                "diagnostic": diagnostic, "comparison": comparison, "preview": preview, "downloadUrl": url}
