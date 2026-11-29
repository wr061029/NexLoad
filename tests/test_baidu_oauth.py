"""百度网盘 OAuth 取 token 的测试。

这一层的关键是：用户不需要公网回调地址也能拿到 refresh_token
（授权码模式 + redirect_uri=oob）。
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from app.cloud import CloudError
from app.cloud import baidu


class _TokenHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self.server.last_query = query

        if query.get("grant_type") == "authorization_code":
            if query.get("code") == "good-code":
                body = b'{"access_token":"at-1","refresh_token":"rt-1",' \
                       b'"expires_in":2592000,"scope":"basic netdisk"}'
                self.send_response(200)
            else:
                body = b'{"error":"invalid_grant","error_description":"code \\u65e0\\u6548"}'
                self.send_response(400)
        elif query.get("grant_type") == "refresh_token":
            body = b'{"access_token":"at-2","refresh_token":"rt-1","expires_in":2592000}'
            self.send_response(200)
        else:
            body = b'{"error":"unsupported"}'
            self.send_response(400)

        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def token_server(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _TokenHandler)
    srv.last_query = {}
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(baidu, "TOKEN_URL", base + "/oauth/2.0/token")
    baidu._tokens.clear()

    try:
        yield srv
    finally:
        srv.shutdown()
        baidu._tokens.clear()


# ---------------------------------------------------------------- 授权链接

def test_build_authorize_url():
    url = baidu.build_authorize_url("my-key")
    assert url.startswith("https://openapi.baidu.com/oauth/2.0/authorize?")
    assert "response_type=code" in url
    assert "client_id=my-key" in url
    # oob = 由百度把 code 显示在页面上，不需要回调服务器
    assert "redirect_uri=oob" in url
    assert "scope=basic%2Cnetdisk" in url or "scope=basic,netdisk" in url


def test_build_authorize_url_requires_app_key():
    with pytest.raises(CloudError) as exc:
        baidu.build_authorize_url("")
    assert "AppKey" in str(exc.value)


# ---------------------------------------------------------------- 换 token

def test_exchange_code(token_server):
    result = baidu.exchange_code("my-key", "my-secret", "good-code")
    assert result["refresh_token"] == "rt-1"
    assert result["access_token"] == "at-1"
    assert result["expires_in"] == 2592000

    query = token_server.last_query
    assert query["grant_type"] == "authorization_code"
    assert query["code"] == "good-code"
    assert query["client_id"] == "my-key"
    assert query["client_secret"] == "my-secret"
    assert query["redirect_uri"] == "oob"


def test_exchange_code_rejects_bad_code(token_server):
    with pytest.raises(CloudError) as exc:
        baidu.exchange_code("my-key", "my-secret", "bad-code")
    assert "refresh_token" in str(exc.value) or "invalid_grant" in str(exc.value)


def test_exchange_code_requires_fields(token_server):
    with pytest.raises(CloudError):
        baidu.exchange_code("", "s", "code")
    with pytest.raises(CloudError):
        baidu.exchange_code("k", "", "code")
    with pytest.raises(CloudError):
        baidu.exchange_code("k", "s", "  ")


# ---------------------------------------------------------------- refresh

def test_refresh_token_flow(token_server):
    """换出来的 refresh_token 可以用来换 access_token，这是下载时唯一的凭据。"""
    cred = {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"}
    assert baidu.access_token(cred) == "at-2"
    assert token_server.last_query["grant_type"] == "refresh_token"


def test_access_token_cached(token_server):
    cred = {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"}
    baidu.access_token(cred)
    first = token_server.last_query
    baidu.access_token(cred)
    assert token_server.last_query is first, "第二次不该再请求，应该走缓存"
