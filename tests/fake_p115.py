"""假 115 服务器：复现真实的三步下载流程。

实测得到的真实流程：
1. GET /files/download?pickcode=X&dl=1  → {"file_url_302": ".../dl302?t=..."}
2. GET 那个 dl302 地址                  → Set-Cookie（路径限定的临时 cookie）
                                         + JSON {"file_url": "<CDN 直链>"}
3. GET CDN 直链，**只带**步骤 2 的 cookie → 206 / Range

第 3 步的关键：如果同时带上登录 cookie（UID/CID/...），CDN 会回
403 {"message":"no cookie value"}。这个假服务器也照这个规则拒，
这样测试才能真正守住"只带那个临时 cookie"这个反直觉的细节。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAYLOAD = bytes(range(256)) * 4096        # 1 MB

GOOD_COOKIE = "UID=1000_A1_2000; CID=abcd; SEID=efgh; KID=ijkl"

# 第二步种下的临时 cookie（真实里是一串哈希，这里是固定值）
CDN_COOKIE_NAME = "tok_ae66de9e"
CDN_COOKIE_VALUE = "2d5062376b2df32986291d588aa84b26"
CDN_COOKIE = "%s=%s" % (CDN_COOKIE_NAME, CDN_COOKIE_VALUE)


class P115Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, payload, code=200, extra_headers=None):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _cookie_ok(self):
        return (self.headers.get("Cookie") or "").strip() == GOOD_COOKIE

    def do_GET(self):
        srv = self.server
        path, _, query = self.path.partition("?")
        base = "http://127.0.0.1:%d" % srv.server_address[1]

        # ---- 第三步：CDN ----
        if path.startswith("/cdn/"):
            incoming = (self.headers.get("Cookie") or "").strip()
            # 只允许那一个临时 cookie；混入登录 cookie 就拒（和真实行为一致）
            if incoming != CDN_COOKIE:
                return self._json(
                    {"message": "no cookie value", "status": 403}, code=403)
            return self._serve_file()

        # ---- 第二步：dl302 页面 ----
        if path == "/dl302":
            if not self._cookie_ok():
                return self._json({"state": False, "error": "登录失败"})
            return self._json(
                {"state": True, "file_url": base + "/cdn/a.mkv"},
                extra_headers={
                    "Set-Cookie": "%s; path=/6b0c/; domain=127.0.0.1; Max-Age=901"
                                  % CDN_COOKIE,
                })

        # ---- 第一步：登录后的接口 ----
        if not self._cookie_ok():
            return self._json({"state": False, "error": "登录失败，请重新登录"})

        if path == "/files":
            return self._json({
                "state": True,
                "count": 2,
                "data": [
                    {"n": "电影", "cid": "111", "ico": "folder"},
                    {"n": "a.mkv", "cid": "222", "pc": "pick1", "s": len(PAYLOAD)},
                ],
            })

        if path == "/files/download":
            if "pickcode=pick1" not in query:
                return self._json({"state": False, "error": "文件不存在"})
            return self._json({
                "state": True,
                "file_name": "a.mkv",
                "file_size": str(len(srv.payload)),
                "pickcode": "pick1",
                "file_url_302": base + "/dl302?t=abc123",
            })

        return self._json({"state": False, "error": "未知接口 %s" % path})

    def do_POST(self):
        """上传：初始化拿 OSS 表单参数，然后 OSS 那条直接收整个 multipart。"""
        srv = self.server
        path = self.path.partition("?")[0]
        base = "http://127.0.0.1:%d" % srv.server_address[1]

        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""

        if path == "/upload_init":
            # 真实 115：下载能用的 cookie，上传接口可能已经过期
            if not self._cookie_ok():
                return self._json({"state": False, "errmsg": "账号未登录，上传失败"})
            srv.upload_inits += 1
            return self._json({
                "object": "obj-abc123",
                "accessid": "LTAI-abc",
                "host": base + "/oss",
                "policy": "cG9saWN5",
                "signature": "c2ln",
                "expire": 1795964377,
                "callback": "Y2FsbGJhY2s=",
            })

        if path == "/oss":
            # 不解析 multipart，只记下收到了多大的 body
            srv.upload_bodies.append({"size": length,
                                      "type": self.headers.get("Content-Type", ""),
                                      "body": body})
            return self._json({
                "state": True, "message": "", "code": 0,
                "data": {"file_name": "uploaded", "file_id": "3573113988726130375"},
            })

        return self._json({"state": False, "error": "未知 POST 接口"}, code=404)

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
    """起一个假 115，返回 (server, base_url)。用完记得 server.shutdown()。"""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), P115Handler)
    srv.payload = payload or PAYLOAD
    srv.upload_inits = 0
    srv.upload_bodies = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]
