"""假百度网盘：给测试用，实现换 token、列目录、拿直链、带 Range 的下载。

关键点：直链必须带 access_token 查询参数，否则回 403 user not exists
—— 这是实测出来的真实行为，假服务器也照这个规则来。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAYLOAD = bytes(range(256)) * 4096        # 1 MB

GOOD_CRED = {"app_key": "test-app-key", "secret_key": "test-secret",
             "refresh_token": "rt-1"}


class BaiduHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, payload, code=200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        srv = self.server
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        # ---- 换 token ----
        if path.endswith("/oauth/2.0/token"):
            if getattr(srv, "reject", False):
                return self._json({"error": "expired_token",
                                   "error_description": "refresh token has been used"}, 400)
            with srv.lock:
                srv.used_tokens.append(query.get("refresh_token", ""))
                fresh = "rt-%d" % srv.counter
                srv.counter += 1
            return self._json({
                "access_token": "at-%s" % fresh,
                "refresh_token": fresh,
                "expires_in": 2592000,
            })

        # ---- 用户信息 ----
        if path.endswith("/xpan/nas"):
            return self._json({"errno": 0, "baidu_name": "测试用户"})

        # ---- 列目录 ----
        if path.endswith("/xpan/file"):
            method = query.get("method")
            if method == "list":
                directory = query.get("dir", "/")
                return self._json({
                    "errno": 0,
                    "list": [
                        {"fs_id": 11, "server_filename": "电影", "isdir": 1,
                         "size": 0, "path": "/电影"},
                        {"fs_id": 22, "server_filename": "a.mkv", "isdir": 0,
                         "size": len(srv.payload), "path": "/电影/a.mkv"},
                    ],
                    "dir": directory,
                })
            return self._json({"errno": 0})

        # ---- 拿直链 ----
        if path.endswith("/xpan/multimedia"):
            base = "http://127.0.0.1:%d" % srv.server_address[1]
            return self._json({
                "errno": 0,
                "list": [{"fs_id": 22, "dlink": base + "/dl/a.mkv?fid=22",
                          "size": len(srv.payload),
                          "filename": "a.mkv"}],
            })

        # ---- 真正的下载 ----
        if path.startswith("/dl/"):
            # 没有 access_token 就是 403 user not exists（真实行为）
            if not query.get("access_token"):
                return self._json({"error_code": 31045,
                                   "error_msg": "user not exists"}, 403)
            return self._serve_file()

        return self._json({"errno": -1, "errmsg": path}, 404)

    def do_POST(self):
        srv = self.server
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""

        # ---- 上传第一步：precreate ----
        if path.endswith("/xpan/file"):
            form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
            method = query.get("method")

            if method == "precreate":
                srv.precreate_forms.append(form)
                blocks = json.loads(form.get("block_list") or "[]")

                # 真实行为：不带 autoinit 就**不返回 uploadid**
                if "autoinit" not in form:
                    return self._json({"path": form.get("path"), "return_type": 1,
                                       "block_list": blocks, "errno": 0})

                srv.uploadid = "up-1"
                srv.parts = []
                srv.pending = {"path": form.get("path"),
                               "size": int(form.get("size") or 0)}
                return self._json({"path": form.get("path"), "uploadid": "up-1",
                                   "return_type": 1, "block_list": [0], "errno": 0})

            if method == "create":
                if form.get("uploadid") != (srv.uploadid or ""):
                    return self._json({"errno": -10, "path": ""})
                srv.files.append({"path": form.get("path"),
                                  "size": int(form.get("size") or 0),
                                  "parts": len(srv.parts)})
                return self._json({"errno": 0, "path": form.get("path")})

            return self._json({"errno": 2})

        # ---- 上传第二步：分片 ----
        if path.endswith("/superfile2"):
            srv.parts.append({"seq": query.get("partseq"), "size": length})
            return self._json({"md5": "part-%s" % query.get("partseq"),
                               "request_id": len(srv.parts)})

        return self._json({"errno": -1, "errmsg": path}, 404)

    def _serve_file(self):
        payload = self.server.payload
        total = len(payload)
        header = self.headers.get("Range")
        start, end, status = 0, total - 1, 200
        if header and header.startswith("bytes="):
            first, _, last = header[6:].partition("-")
            start = int(first or 0)
            end = int(last) if last else total - 1
            status = 206

        chunk = payload[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", 'attachment; filename="a.mkv"')
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.end_headers()
        self.wfile.write(chunk)


def start(payload=None):
    """起一个假百度，返回 (server, base_url)。"""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), BaiduHandler)
    srv.payload = payload or PAYLOAD
    srv.counter = 2           # 第一次换出来的新令牌是 rt-2
    srv.used_tokens = []
    srv.reject = False
    srv.lock = threading.Lock()
    # 上传状态
    srv.uploadid = None
    srv.parts = []
    srv.files = []
    srv.pending = {}
    srv.precreate_forms = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def patch(monkeypatch, base):
    """把适配器里的两个地址指向假服务器。"""
    from app.cloud import baidu

    monkeypatch.setattr(baidu, "BASE_URL", base)
    monkeypatch.setattr(baidu, "TOKEN_URL", base + "/oauth/2.0/token")
    monkeypatch.setattr(baidu, "SUPERFILE_URL", base + "/superfile2")
    baidu._tokens.clear()
