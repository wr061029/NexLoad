"""probe() 的测试：三种响应都要能正确解读。"""

import os

from app.engines import http


def test_probe_reports_range(server_factory):
    data = os.urandom(10_000)
    srv = server_factory(data, "range", etag='"abc"')

    info = http.probe(srv.url)

    assert info["ok"] is True
    assert info["status"] == 206
    assert info["range"] is True
    assert info["total"] == len(data)
    assert info["etag"] == '"abc"'
    assert info["filename"] == "file.bin"


def test_probe_detects_no_range(server_factory):
    """服务器忽略 Range 时必须报 range=False，并把整个文件大小从 Content-Length 拿到。"""
    data = os.urandom(5000)
    srv = server_factory(data, "no-range")

    info = http.probe(srv.url)

    assert info["ok"] is True
    assert info["status"] == 200
    assert info["range"] is False
    assert info["total"] == len(data)


def test_probe_404(server_factory):
    srv = server_factory(b"", "404")

    info = http.probe(srv.url)

    assert info["ok"] is False
    assert info["status"] == 404
    assert info["error"]


def test_probe_does_not_download_body(server_factory):
    """探测只发 bytes=0-0，服务器只会回 1 个字节，不能把整个文件拉下来。"""
    data = os.urandom(2_000_000)
    srv = server_factory(data, "range")

    http.probe(srv.url)

    assert srv.requests == ["bytes=0-0"]
    assert srv.data_requests() == []


def test_probe_reads_filename_from_disposition(server_factory):
    data = os.urandom(1000)
    srv = server_factory(data, "range",
                         disposition='attachment; filename="real-name.zip"')

    info = http.probe(srv.url)

    assert info["filename"] == "real-name.zip"
