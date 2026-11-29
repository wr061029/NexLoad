"""假 115 服务器：给测试用，实现列目录、拿直链、带 Range 的下载。

三个测试文件（适配器、接口、端到端）共用这一份，避免各写一遍。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAYLOAD = bytes(range(256)) * 4096        # 1 MB

GOOD_COOKIE = "UID=1000_A1_2000; CID=abcd; SEID=efgh; KID=ijkl"


class P115Handler(BaseHTTPRequestHandler):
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

    def _cookie_ok(self):
        return (self.headers.get("Cookie") or "").strip() == GOOD_COOKIE

    def do_GET(self):
        srv = self.server
        path, _, query = self.path.partition("?")

        # 真实 115 给的是 302 跳转地址，这里也走一次跳转，
        # 确保引擎（和测试）真的处理了重定向
        if path == "/dl302":
            self.send_response(302)
            self.send_header("Location", "/dl/a.mkv")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path.startswith("/dl/"):
            return self._serve_file()

        if not self._cookie_ok():
            # 115 的失败也是 HTTP 200，错误放在 body 里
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
            base = "http://127.0.0.1:%d" % srv.server_address[1]
            # 字段名和真实响应一致：file_url_302，且是一条跳转地址
            return self._json({
                "state": True,
                "file_name": "a.mkv",
                "file_size": str(len(srv.payload)),
                "pickcode": "pick1",
                "file_url_302": base + "/dl302?pickcode=pick1",
            })

        return self._json({"state": False, "error": "未知接口 %s" % path})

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
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]
