"""引擎自定义请求头的测试。

网盘直链离开特定 UA/Referer 就 403（阿里云盘要 Referer，百度要 pan.baidu.com）。
引擎以前不支持传头，这一步不补上，网盘下载根本连不上。
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.engines import http

PAYLOAD = b"nexload" * 4096


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        srv = self.server
        # 缺任何一个要求的头就 403，模拟真实网盘
        for key, value in srv.required.items():
            if self.headers.get(key, "") != value:
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

        payload = srv.payload
        total = len(payload)
        header = self.headers.get("Range")
        start, end = 0, total - 1
        status = 200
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
        self.send_header("Content-Disposition", 'attachment; filename="file.bin"')
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.end_headers()
        self.wfile.write(chunk)


@pytest.fixture
def guard_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.payload = PAYLOAD
    srv.required = {
        "Referer": "https://www.alipan.com/",
        "User-Agent": "NexLoad/0.1 test",
    }
    srv.base = "http://127.0.0.1:%d" % srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv
    finally:
        srv.shutdown()


def test_download_with_required_headers(guard_server, tmp_path):
    """带上要求的头就能下完，说明头确实传到了每一个分片请求。"""
    result = http.download_file(
        guard_server.base + "/dl/file.bin",
        dest_dir=str(tmp_path),
        threads=4,
        block_mb=1,
        headers={
            "Referer": "https://www.alipan.com/",
            "User-Agent": "NexLoad/0.1 test",
        },
    )
    assert (tmp_path / "file.bin").read_bytes() == PAYLOAD
    assert result["bytes"] == len(PAYLOAD)


def test_download_without_headers_fails(guard_server, tmp_path):
    """不带头就该被拒 —— 证明上面的测试不是"碰巧能过"。"""
    with pytest.raises(http.DownloadError):
        http.download_file(
            guard_server.base + "/dl/file.bin",
            dest_dir=str(tmp_path),
            threads=4,
            block_mb=1,
        )


def test_headers_skip_mirror_substitution(guard_server, tmp_path):
    """带 headers 时不能套镜像前缀：网盘直链换了域名就是废链。"""
    result = http.download_file(
        guard_server.base + "/dl/file.bin",
        dest_dir=str(tmp_path),
        threads=2,
        block_mb=1,
        headers={
            "Referer": "https://www.alipan.com/",
            "User-Agent": "NexLoad/0.1 test",
        },
        mirrors=["https://mirror.example.com/"],
    )
    # 名字是 direct，说明没走镜像
    assert result["source"] == "direct"
    assert (tmp_path / "file.bin").read_bytes() == PAYLOAD
