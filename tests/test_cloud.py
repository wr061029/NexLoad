"""网盘适配器的测试。

全部打本地假服务器：不联网、不需要真账号，但走的是真实的请求路径
（包括 token 缓存、401 重刷新、直链响应头）。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.cloud import CloudError, catalog, get
from app.cloud import aliyun, baidu

CRED = {
    "client_id": "test-client",
    "client_secret": "test-secret",
    "refresh_token": "test-refresh",
    "drive_id": "drive-1",
}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}

        srv = self.server
        path = self.path.split("?")[0]
        with srv.lock:
            srv.calls.append((path, body, dict(self.headers)))

        if path == "/oauth/access_token":
            srv.token_calls += 1
            return self._send(200, {
                "access_token": "token-%d" % srv.token_calls,
                "refresh_token": "test-refresh",
                "expires_in": 7200,
            })

        if path == "/adrive/v1.0/user/getDriveInfo":
            return self._send(200, {"resource_drive_id": "drive-1", "user_name": "测试用户"})

        if path == "/adrive/v1.0/openFile/list":
            if getattr(srv, "fail_list_once", 0) > 0:
                srv.fail_list_once -= 1
                return self._send(401, {"code": "InvalidParameter",
                                        "message": "access_token 已过期"})
            return self._send(200, {
                "items": [
                    {"file_id": "f1", "name": "电影", "type": "folder", "size": 0},
                    {"file_id": "f2", "name": "a.mkv", "type": "file", "size": 4096},
                ],
                "next_marker": "",
            })

        if path == "/adrive/v1.0/openFile/getDownloadUrl":
            return self._send(200, {
                "url": "http://127.0.0.1:%d/dl/a.mkv" % srv.server_address[1],
                "name": "a.mkv",
                "size": 4096,
            })

        return self._send(404, {"code": "NotFound", "message": path})


@pytest.fixture
def fake_cloud(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.lock = threading.Lock()
    srv.calls = []
    srv.token_calls = 0
    base = "http://127.0.0.1:%d" % srv.server_address[1]

    threading.Thread(target=srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(aliyun, "BASE_URL", base)
    monkeypatch.setattr(aliyun, "AUTH_URL", base + "/oauth/access_token")
    aliyun._tokens.clear()

    try:
        yield srv
    finally:
        srv.shutdown()
        aliyun._tokens.clear()


def test_check_returns_drive_id(fake_cloud):
    info = aliyun.check(dict(CRED))
    assert info["ok"] is True
    assert info["drive_id"] == "drive-1"
    assert info["name"] == "测试用户"
    # drive_id 要回写到凭据里，否则后面每次调用都要再查一遍
    assert info["credential"]["drive_id"] == "drive-1"


def test_list_files(fake_cloud):
    items, marker = aliyun.list_files(dict(CRED), parent_id="root")
    assert marker == ""
    assert [i["name"] for i in items] == ["电影", "a.mkv"]
    assert items[0]["is_dir"] is True
    assert items[1]["size"] == 4096


def test_resolve_returns_url_and_headers(fake_cloud):
    info = aliyun.resolve(dict(CRED), "f2")
    assert info["url"].endswith("/dl/a.mkv")
    assert info["filename"] == "a.mkv"
    assert info["size"] == 4096
    # 阿里云盘的直链离开这两个头就 403
    assert "Referer" in info["headers"]
    assert "User-Agent" in info["headers"]


def test_token_is_cached(fake_cloud):
    aliyun.list_files(dict(CRED))
    aliyun.list_files(dict(CRED))
    aliyun.resolve(dict(CRED), "f2")
    assert fake_cloud.token_calls == 1, "access_token 应该复用，不该每次都换"


def test_expired_token_is_refreshed_once(fake_cloud):
    """接口回 401 时应该强制换 token 并重试一次，用户不该看到失败。"""
    fake_cloud.fail_list_once = 1

    items, _ = aliyun.list_files(dict(CRED))

    assert len(items) == 2, "401 之后应该自动刷新并重试成功"
    assert fake_cloud.token_calls == 2, "应该换了两次 token（首次 + 强制刷新）"


def test_missing_credentials_raise(fake_cloud):
    with pytest.raises(CloudError) as exc:
        aliyun.check({"client_id": "", "client_secret": "", "refresh_token": ""})
    assert "缺少必填项" in str(exc.value)


def test_http_error_becomes_cloud_error(fake_cloud):
    with pytest.raises(CloudError) as exc:
        aliyun._post(dict(CRED), "/adrive/v1.0/openFile/nope", {})
    assert "404" in str(exc.value)


# ---------------------------------------------------------------- 注册表

def test_catalog_lists_providers():
    items = catalog()
    ids = [item["provider"] for item in items]
    assert ids == ["aliyun", "baidu", "webdav"]
    for item in items:
        assert item["label"]
        assert item["fields"], "每个网盘都要声明绑定时需要哪些字段"
        for field in item["fields"]:
            assert field["key"] and field["label"]


def test_get_unknown_provider():
    with pytest.raises(CloudError) as exc:
        get("unknown")
    assert "不支持的网盘" in str(exc.value)


# ---------------------------------------------------------------- 百度

def test_baidu_requires_app_key():
    with pytest.raises(CloudError) as exc:
        baidu.check({"app_key": "", "secret_key": "", "refresh_token": ""})
    assert "缺少必填项" in str(exc.value)


def test_baidu_parse_share_link():
    parsed = baidu.parse_share_link("https://pan.baidu.com/s/1AbCdEf?pwd=1234")
    assert parsed == {"share_id": "1AbCdEf", "code": "1234"}
    assert baidu.parse_share_link("https://example.com/x") is None
