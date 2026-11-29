"""WebDAV 适配器的测试。

用假 WebDAV 服务器复现真实实现的三个细节：
1. PROPFIND 回 **207**（不是 200）
2. href 是百分号编码的，中文名必须 unquote
3. 清单第一项是目录自己，要跳过

另外验证 Range：WebDAV 支持 206，引擎的多线程续传才能用上。
"""

import base64
import io
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import pytest

from app.cloud import CloudError, webdav
from app.cloud.base import dump_credential

PAYLOAD = bytes(range(256)) * 512      # 128 KB

BASE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<D:multistatus xmlns:D="DAV:">
  <D:response>
    <D:href>/dav/test/</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype><D:collection/></D:resourcetype>
        <D:displayname>test</D:displayname>
      </D:prop>
      <D:status>HTTP/1.1 200 OK</D:status>
    </D:propstat>
  </D:response>
  <D:response>
    <D:href>/dav/test/file.bin</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype/>
        <D:displayname>file.bin</D:displayname>
        <D:getcontentlength>131072</D:getcontentlength>
        <D:getlastmodified>Mon, 01 Jan 2026 00:00:00 GMT</D:getlastmodified>
      </D:prop>
      <D:status>HTTP/1.1 200 OK</D:status>
    </D:propstat>
  </D:response>
  <D:response>
    <D:href>/dav/test/%E4%B8%AD%E6%96%87%20%E6%96%87%E4%BB%B6.txt</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype/>
        <D:displayname>中文 文件.txt</D:displayname>
        <D:getcontentlength>12</D:getcontentlength>
      </D:prop>
      <D:status>HTTP/1.1 200 OK</D:status>
    </D:propstat>
  </D:response>
</D:multistatus>
"""

ROOT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<D:multistatus xmlns:D="DAV:">
  <D:response>
    <D:href>/dav/</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype><D:collection/></D:resourcetype>
        <D:displayname>root</D:displayname>
      </D:prop>
    </D:propstat>
  </D:response>
  <D:response>
    <D:href>/dav/test/</D:href>
    <D:propstat>
      <D:prop>
        <D:resourcetype><D:collection/></D:resourcetype>
        <D:displayname>test</D:displayname>
      </D:prop>
    </D:propstat>
  </D:response>
</D:multistatus>
"""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _authorized(self):
        want = "Basic " + base64.b64encode(b"user:pass").decode()
        return self.headers.get("Authorization") == want

    def do_PROPFIND(self):
        if not self._authorized():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="dav"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        path = unquote(self.path.split("?")[0])
        if path in ("/dav", "/dav/"):
            body = ROOT_XML.encode()
            code = 207
        elif path.rstrip("/") == "/dav/test":
            body = BASE_XML.encode()
            code = 207
        else:
            body = b""
            code = 404

        self.send_response(code)
        self.send_header("Content-Type", "text/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._authorized():
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        path = unquote(self.path.split("?")[0])
        if not path.startswith("/dav/test/"):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        total = len(PAYLOAD)
        header = self.headers.get("Range")
        start, end = 0, total - 1
        status = 200
        if header and header.startswith("bytes="):
            first, _, last = header[6:].partition("-")
            start = int(first or 0)
            end = int(last) if last else total - 1
            status = 206

        chunk = PAYLOAD[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.end_headers()
        self.wfile.write(chunk)


@pytest.fixture
def dav_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.base = "http://127.0.0.1:%d/dav" % srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv
    finally:
        srv.shutdown()


def cred(srv, password="pass"):
    return {
        "base_url": srv.base,
        "username": "user",
        "password": password,
    }


# ---------------------------------------------------------------- 基础

def test_check_ok(dav_server):
    assert webdav.check(cred(dav_server))["ok"] is True


def test_check_bad_password(dav_server):
    with pytest.raises(CloudError) as exc:
        webdav.check(cred(dav_server, password="wrong"))
    assert "认证失败" in str(exc.value)


def test_check_bad_url(dav_server):
    bad = dict(cred(dav_server))
    bad["base_url"] = dav_server.base + "/nope"
    with pytest.raises(CloudError):
        webdav.check(bad)


def test_requires_base_url():
    with pytest.raises(CloudError) as exc:
        webdav.check({"base_url": ""})
    assert "缺少 WebDAV 地址" in str(exc.value)


def test_rejects_non_http_url():
    with pytest.raises(CloudError) as exc:
        webdav.check({"base_url": "ftp://x/y"})
    assert "http" in str(exc.value)


# ---------------------------------------------------------------- 列目录

def test_list_skips_self_entry(dav_server):
    items, _ = webdav.list_files(cred(dav_server), "/test")
    names = [i["name"] for i in items]
    # 第一项是目录自己（displayname=test），必须被跳过
    assert names == ["file.bin", "中文 文件.txt"]


def test_list_parses_size_and_dirs(dav_server):
    items, _ = webdav.list_files(cred(dav_server), "/test")
    file_item = next(i for i in items if i["name"] == "file.bin")
    assert file_item["is_dir"] is False
    assert file_item["size"] == 131072
    assert file_item["file_id"] == "/test/file.bin"


def test_list_unquotes_chinese_names(dav_server):
    """href 里是百分号编码，name 必须是解码后的原文。"""
    items, _ = webdav.list_files(cred(dav_server), "/test")
    chinese = next(i for i in items if i["name"].startswith("中文"))
    assert chinese["name"] == "中文 文件.txt"
    assert chinese["file_id"] == "/test/中文 文件.txt"


def test_list_root(dav_server):
    items, _ = webdav.list_files(cred(dav_server), "/")
    assert [i["name"] for i in items] == ["test"]
    assert items[0]["is_dir"] is True


def test_list_missing_path(dav_server):
    with pytest.raises(CloudError) as exc:
        webdav.list_files(cred(dav_server), "/nope")
    assert "路径不存在" in str(exc.value)


# ---------------------------------------------------------------- 直链

def test_resolve_builds_url_and_auth(dav_server):
    info = webdav.resolve(cred(dav_server), "/test/file.bin")
    assert info["url"] == dav_server.base + "/test/file.bin"
    assert info["headers"]["Authorization"].startswith("Basic ")
    assert info["filename"] == "file.bin"
    # WebDAV 的链接不会过期，不需要刷新
    assert info["expires_at"] == 0


def test_resolve_quotes_chinese_path(dav_server):
    info = webdav.resolve(cred(dav_server), "/test/中文 文件.txt")
    assert "%E4%B8%AD%E6%96%87" in info["url"]
    assert " " not in info["url"]


# ---------------------------------------------------------------- 端到端

def test_download_through_engine(dav_server, tmp_path):
    """WebDAV 直链交给引擎，多线程分片 + Range 都要能跑。"""
    from app.engines import http

    info = webdav.resolve(cred(dav_server), "/test/file.bin")
    result = http.download_file(
        info["url"],
        dest_dir=str(tmp_path),
        threads=4,
        block_mb=1,
        headers=info["headers"],
    )
    assert (tmp_path / "file.bin").read_bytes() == PAYLOAD
    assert result["bytes"] == len(PAYLOAD)
