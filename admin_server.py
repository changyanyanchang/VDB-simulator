"""Loopback-only browser management for the standard VDB simulator."""
import hmac
import http.client
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from admin_protocol import AdminError, AdminProtocol, file_response, require


ASSETS = {"/": ("admin.html", "text/html"), "/admin.css": ("admin.css", "text/css"),
          "/admin.js": ("admin.js", "text/javascript")}


class AdminHandler(BaseHTTPRequestHandler):
    server_version = "VDB-Local-Admin"

    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def log_message(self, format, *args):
        pass

    def headers_for(self, status, kind, size, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'")
        if attachment:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(attachment, safe=""))
        self.end_headers()
        self.started_response = True

    def json(self, status, value):
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def check_request(self):
        authority = f"127.0.0.1:{self.server.server_port}"
        require(self.headers.get_all("Host") == [authority], 403, "请使用本机管理窗口的原始地址。")
        navigation = self.command == "GET" and self.path == "/" and self.headers.get("Sec-Fetch-Mode") == "navigate"
        require(navigation or self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site"),
                403, "该操作仅限本机管理窗口。")
        if self.command == "POST":
            require(self.headers.get_all("Origin") == ["http://" + authority], 403, "请求来源与管理窗口不一致。")
            values = self.headers.get_all("X-CSRF-Token", [])
            require(len(values) == 1 and hmac.compare_digest(values[0].encode(), self.server.csrf.encode()),
                    403, "操作校验已过期，请刷新管理窗口。")

    def read_body(self):
        require(not self.headers.get_all("Transfer-Encoding") and self.headers.get_content_type() == "application/json",
                415, "管理请求需要 JSON 格式。")
        lengths = self.headers.get_all("Content-Length", [])
        require(len(lengths) == 1 and re.fullmatch(r"[0-9]{1,10}", lengths[0]), 400, "无效的请求长度。")
        size = int(lengths[0])
        require(0 < size <= 32768, 413, "管理请求超过大小限制。")
        try:
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeError, RecursionError):
            raise AdminError(400, "请求正文不是有效的 JSON 对象。")
        require(isinstance(data, dict), 400, "请求正文需要 JSON 对象。")
        return data

    def route(self):
        self.check_request()
        target = urlsplit(self.path)
        require(self.path.startswith("/") and not self.path.startswith("//") and not target.netloc
                and not target.scheme and not target.fragment, 400, "无效的管理地址。")
        path = target.path
        api = self.server.vdb
        if self.command == "GET" and path == "/api/download":
            try:
                identifiers = parse_qs(target.query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
            except ValueError:
                raise AdminError(400, "文件标识参数无效。")
            require(identifiers.keys() == {"packageId", "resourceId", "fileId"} and all(len(v) == 1 for v in identifiers.values()),
                    400, "请提供唯一的成果包、资源和文件标识。")
            fid = identifiers["fileId"][0]
            peer, _ = api.member(identifiers["packageId"][0], identifiers["resourceId"][0], fid)
            with file_response(peer, fid) as (response, name, size):
                self.headers_for(200, "application/octet-stream", size, attachment=name)
                while block := response.read(256 * 1024):
                    self.wfile.write(block)
            return
        require(not target.query, 400, "此操作不接受查询参数。")
        if self.command == "GET":
            if path in ASSETS:
                file, kind = ASSETS[path]
                body = Path(__file__).with_name(file).read_bytes()
                self.headers_for(200, kind + "; charset=utf-8", len(body))
                self.wfile.write(body)
                return
            if path == "/api/instance":
                value = {"instanceId": api.ready["instanceId"]}
            elif path == "/api/catalog":
                value = dict(api.catalog(), csrf=self.server.csrf, instanceId=api.ready["instanceId"])
            elif path == "/api/batches":
                batch = api.batch(api.platform())
                value = {"batches": [batch] if batch["members"] else []}
            elif path == "/api/results":
                value = {"results": api.results(api.platform())}
            else:
                raise AdminError(404, "管理页面中没有此功能。")
        elif path == "/api/push":
            body = self.read_body()
            require(body.keys() == {"sampleIds"}, 400, "推送请求需要样本列表。")
            value = api.push(body["sampleIds"])
        elif path == "/api/verify":
            body = self.read_body()
            keys = {"packageId", "resourceId", "fileId"}
            require(keys <= body.keys() <= keys | {"sampleId", "expectedSha256"}, 400, "文件核对参数不完整或未受支持。")
            value = api.verify(body["packageId"], body["resourceId"], body["fileId"],
                               body.get("sampleId"), body.get("expectedSha256"))
        else:
            raise AdminError(404, "管理页面中没有此功能。")
        self.json(200, value)

    def dispatch(self):
        self.started_response = False
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except AdminError as exc:
            if not self.started_response:
                self.json(exc.status, {"error": str(exc)})
        except (RuntimeError, OSError, ValueError, KeyError, http.client.HTTPException):
            if self.started_response:
                self.close_connection = True
            else:
                self.json(502, {"error": "本地 VDB 未能完成此操作，请检查模拟服务和工作站会话后重试。"})

    do_GET = dispatch
    do_POST = dispatch


def create_admin_server(ready, trust_anchor, port=0, *, mapping_body="array"):
    protocol = AdminProtocol(ready, trust_anchor, mapping_body)
    server = ThreadingHTTPServer(("127.0.0.1", port), AdminHandler)
    server.vdb = protocol
    server.csrf = secrets.token_urlsafe(32)
    return server
