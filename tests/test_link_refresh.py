"""直链失效后自动换链接的测试。

网盘（115 / 百度）的下载直链有有效期。离线下载一个大文件可能跑几小时，
中途链接过期是常态。没有这个能力，"离线下载大文件"在真网盘上必然失败。

测试用一个会"下到一半开始返回 403"的假服务器复现。
"""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.engines import http

PAYLOAD = bytes(range(256)) * (6 * 4096)      # 6 MB


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        srv = self.server

        # /stale 在若干次成功之后一律 403，模拟直链过期
        if path == "/stale":
            with srv.lock:
                srv.hits += 1
                expired = srv.hits > srv.fail_after
            if expired:
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

        if path not in ("/stale", "/fresh"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        payload = srv.payload
        total = len(payload)
        header = self.headers.get("Range")
        start, end = 0, total - 1
        status = 200

        if header and header.startswith("bytes="):
            text = header[6:]
            first, _, last = text.partition("-")
            start = int(first or 0)
            end = int(last) if last else total - 1
            end = min(end, total - 1)
            status = 206

        chunk = payload[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", '"v1"')
        # 真网盘也是靠响应头给文件名；不加的话引擎会从 URL 推名字，
        # 刷新前后换个 URL 就变成另一个文件名了
        self.send_header("Content-Disposition", 'attachment; filename="file.bin"')
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.end_headers()
        self.wfile.write(chunk)


@pytest.fixture
def expiry_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.payload = PAYLOAD
    srv.lock = threading.Lock()
    srv.hits = 0
    srv.fail_after = 2
    srv.base = "http://127.0.0.1:%d" % srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()


def test_link_expiry_recovers_with_refresh(expiry_server, tmp_path):
    """直链中途过期 → 调用 refresh_url 拿到新链接 → 继续下完。"""
    calls = []

    def refresh():
        calls.append(time.time())
        return expiry_server.base + "/fresh"

    result = http.download_file(
        expiry_server.base + "/stale",
        dest_dir=str(tmp_path),
        threads=4,
        block_mb=1,
        retries=2,
        refresh_url=refresh,
    )

    assert (tmp_path / "file.bin").read_bytes() == PAYLOAD
    assert result["path"].endswith("file.bin")
    assert len(calls) >= 1, "过期后应该调用刷新回调"


def test_link_expiry_without_refresh_fails(expiry_server, tmp_path):
    """没有刷新能力时，同样的场景必须明确失败，而不是悄悄下出坏文件。"""
    with pytest.raises(http.DownloadError):
        http.download_file(
            expiry_server.base + "/stale",
            dest_dir=str(tmp_path),
            threads=4,
            block_mb=1,
            retries=2,
        )

    # 失败后不能留下内容错误的成品文件
    final = tmp_path / "file.bin"
    assert not final.exists() or final.stat().st_size != len(PAYLOAD)


def test_refresh_only_called_once_per_expiry(expiry_server, tmp_path):
    """多个线程同时撞 403 时，刷新只该发生一次（用代数合并）。

    否则 8 个线程会同时去请求网盘的解析接口，很容易被判成异常流量。
    """
    calls = []
    lock = threading.Lock()

    def refresh():
        with lock:
            calls.append(1)
        time.sleep(0.05)          # 放大并发窗口
        return expiry_server.base + "/fresh"

    http.download_file(
        expiry_server.base + "/stale",
        dest_dir=str(tmp_path),
        threads=4,
        block_mb=1,
        retries=3,
        refresh_url=refresh,
    )

    assert (tmp_path / "file.bin").read_bytes() == PAYLOAD
    assert len(calls) == 1, "刷新被调用了 %d 次，应该只有 1 次" % len(calls)


def test_no_refresh_hook_keeps_old_behavior(tmp_path, server_factory):
    """普通 HTTP 下载不传 refresh_url 时，行为和以前完全一致。"""
    srv = server_factory(PAYLOAD)
    result = http.download_file(srv.url, dest_dir=str(tmp_path), threads=4)
    assert result["path"].endswith("file.bin")
    assert (tmp_path / "file.bin").read_bytes() == PAYLOAD

# ---------------------------------------------------------------- 双检锁
#
# 改动前：refresh() 在 self._lock 里调 self._refresh()（网络调用）。
# 一次刷新 15~30 秒，期间所有 worker 的 get()/generation() 全堵死，
# 整个下载停摆，而且堵在锁上的线程不响应取消。


def test_get_does_not_block_during_slow_refresh():
    """刷新进行中，get() 必须立刻返回旧链接（不能陪等网络）。"""
    import threading
    import time

    from app.engines.http import LinkSource

    started = threading.Event()
    release = threading.Event()

    def slow_refresh():
        started.set()
        release.wait(5)                 # 模拟慢速的网盘解析
        return "http://new/fresh.bin"

    source = LinkSource("http://old/expired.bin", refresh=slow_refresh)
    generation = source.generation()

    worker = threading.Thread(target=lambda: source.refresh(generation))
    worker.start()
    assert started.wait(2), "刷新没有开始"

    began = time.monotonic()
    assert source.get() == "http://old/expired.bin"
    spent = time.monotonic() - began
    assert spent < 0.5, "get() 被网络调用堵住了 %.2f 秒" % spent

    release.set()
    worker.join(5)
    assert source.get() == "http://new/fresh.bin"
    assert source.refreshes == 1


def test_only_one_thread_really_refreshes():
    """多个线程同时撞过期，只有第一个真的去刷新。"""
    import threading
    import time

    from app.engines.http import LinkSource

    calls = []

    def slow_refresh():
        calls.append(1)
        time.sleep(0.2)
        return "http://new/%d.bin" % len(calls)

    source = LinkSource("http://old.bin", refresh=slow_refresh)
    generation = source.generation()

    threads = [threading.Thread(target=lambda: source.refresh(generation))
               for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert len(calls) == 1, "刷新被调用了 %d 次，应该只有 1 次" % len(calls)
    assert source.refreshes == 1


def test_refresh_callback_exception_is_not_fatal():
    """刷新回调抛异常 = 刷新失败，不能让整个下载非正常崩掉。"""
    from app.engines.http import LinkSource

    def boom():
        raise RuntimeError("网盘接口挂了")

    source = LinkSource("http://old.bin", refresh=boom)

    url, refreshed = source.refresh(0)
    assert url == "http://old.bin"
    assert refreshed is False
    assert source.get() == "http://old.bin"

