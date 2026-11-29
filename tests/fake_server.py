"""本地假 HTTP 服务器：让测试不依赖外网，还能故意模拟坏服务器。

为什么不用 `python -m http.server`：
    它不支持 Range。用它测分块，会永远走"服务器不支持"的分支，
    你会误判成自己代码错了。

模式：
    range     正常支持 Range（206 + Content-Range）
    no-range  忽略 Range，回 200 + 整个文件（真实世界里很常见）
    404       回 404
    short     Content-Length 报完整长度，实际只发一半（模拟断流）

用法：
    srv = FakeServer(os.urandom(1000), "range").start()
    srv.url        # http://127.0.0.1:随机端口/file.bin
    srv.requests   # 收到过的 Range 头列表，用来断言"哪些块真的被请求了"
    srv.stop()
"""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Handler(BaseHTTPRequestHandler):
    payload = b""
    mode = "range"
    etag = '"v1"'
    disposition = ""
    delay = 0.0          # 每 64KB 睡多少秒，用来模拟慢速服务器

    def log_message(self, fmt, *args):
        pass          # 关掉 stderr 的访问日志

    def _write_body(self, data):
        if self.delay <= 0:
            self.wfile.write(data)
            return
        step = 64 * 1024
        for offset in range(0, len(data), step):
            self.wfile.write(data[offset:offset + step])
            self.wfile.flush()
            time.sleep(self.delay)

    def _common_headers(self):
        self.send_header("ETag", self.etag)
        self.send_header("Accept-Ranges", "bytes")
        if self.disposition:
            self.send_header("Content-Disposition", self.disposition)

    def do_GET(self):
        self.server.requests.append(self.headers.get("Range"))

        if self.mode == "404":
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        total = len(self.payload)
        rng = self.headers.get("Range")

        # 没有 Range 头，或故意忽略 Range -> 整个文件 200
        if self.mode == "no-range" or not rng:
            self.send_response(200)
            self.send_header("Content-Length", str(total))
            self._common_headers()
            self.end_headers()
            self._write_body(self.payload)
            return

        _, _, spec = rng.partition("=")
        left, _, right = spec.partition("-")
        start = int(left) if left else 0
        end = int(right) if right else total - 1

        if start >= total:
            self.send_response(416)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        end = min(end, total - 1)
        piece = self.payload[start:end + 1]
        declared = len(piece)

        if self.mode == "short":
            piece = piece[: max(1, len(piece) // 2)]

        self.send_response(206)
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.send_header("Content-Length", str(declared))
        self._common_headers()
        self.end_headers()
        self._write_body(piece)


class FakeServer:
    def __init__(self, payload, mode="range", etag='"v1"', disposition="", delay=0.0):
        handler = type("BoundHandler", (_Handler,), {
            "payload": payload,
            "mode": mode,
            "etag": etag,
            "disposition": disposition,
            "delay": delay,
        })
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.requests = []
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self):
        return "http://127.0.0.1:%d/file.bin" % self.port

    @property
    def requests(self):
        return self.httpd.requests

    def data_requests(self):
        """排除探测用的 bytes=0-0，只留下真正拉数据的请求。"""
        return [r for r in self.requests if r and r != "bytes=0-0"]

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
