"""百度的 refresh_token 是一次性的：换一次就作废，必须立刻落库。

这是真实踩到的 bug：绑定后第一次能列目录，第二次就报
"refresh token has been used"，而且从此再也进不去。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.cloud import baidu
from app.cloud.base import dump_credential, load_credential

PASSWORD = "password123"


class _BaiduHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        srv = self.server
        path, _, query = self.path.partition("?")

        if path.endswith("/oauth/2.0/token"):
            if getattr(srv, "policy", False):
                body = (b'{"error":"invalid_request",'
                        b'"error_description":"Trigger security policy"}')
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if getattr(srv, "reject", False):
                body = b'{"error":"expired_token","error_description":"refresh token has been used"}'
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            # 每次换 token 都给一个新的 refresh_token，旧的立刻作废
            incoming = query.split("refresh_token=")[-1].split("&")[0]
            with srv.lock:
                srv.used_tokens.append(incoming)
                fresh = "rt-%d" % srv.counter
                srv.counter += 1
            return self._json({
                "access_token": "at-%s" % fresh,
                "refresh_token": fresh,
                "expires_in": 2592000,
            })

        if "/xpan/nas" in path:
            return self._json({"errno": 0, "baidu_name": "测试用户"})

        if "/xpan/file" in path:
            return self._json({
                "errno": 0,
                "list": [
                    {"fs_id": 111, "server_filename": "电影", "isdir": 1, "size": 0},
                    {"fs_id": 222, "server_filename": "a.mkv", "isdir": 0, "size": 1024},
                ],
            })

        return self._json({"errno": -1, "errmsg": path})


@pytest.fixture
def fake_baidu(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _BaiduHandler)
    # 从 2 开始：绑定时换出来的新令牌是 rt-2，和初始的 rt-1 不同，
    # 这样才看得出"轮换后落库了"
    srv.counter = 2
    srv.used_tokens = []
    srv.reject = False
    srv.policy = False
    srv.lock = threading.Lock()
    base = "http://127.0.0.1:%d" % srv.server_address[1]

    monkeypatch.setattr(baidu, "BASE_URL", base)
    monkeypatch.setattr(baidu, "TOKEN_URL", base + "/oauth/2.0/token")
    baidu._tokens.clear()
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        yield srv
    finally:
        srv.shutdown()
        baidu._tokens.clear()


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def test_refresh_token_rotates_and_is_saved(client, fake_baidu):
    """绑定后库里必须是**新**的 refresh_token，否则下次就进不去。"""
    from app.db import repository as repo

    login(client)
    r = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    })
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]

    stored = load_credential(repo.get_cloud_account(account_id).credential)
    assert stored["refresh_token"] == "rt-2", "新令牌没有落库，下次会报 has been used"
    assert fake_baidu.used_tokens == ["rt-1"]


def _strip_access_token(account_id):
    """把凭据里的 access_token 去掉，模拟"还没换过 / 已经过期"。"""
    from app.cloud.base import dump_credential
    from app.db import repository as repo

    cred = load_credential(repo.get_cloud_account(account_id).credential)
    cred.pop("access_token", None)
    cred.pop("access_expires_at", None)
    repo.update_cloud_account(account_id, credential=dump_credential(cred))


def test_repeated_calls_do_not_hammer_token_endpoint(client, fake_baidu):
    """连续用多次只换一次 token。

    这条是踩过坑的：之前缓存键带着 refresh_token，而百度每次换 token 都会
    给新的，导致缓存永远命不中 —— 每个请求都去换一次，直接被风控：
    "Trigger security policy"。
    """
    login(client)
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    }).json()["id"]

    for _ in range(3):
        baidu._tokens.clear()          # 连进程内缓存都清掉，只能靠凭据里的 access_token
        r = client.get("/api/cloud/accounts/%d/files" % account_id)
        assert r.status_code == 200, r.text
        assert [i["name"] for i in r.json()["items"]] == ["电影", "a.mkv"]

    # 绑定那次换了 1 次，之后 3 次都复用存下来的 access_token
    assert fake_baidu.used_tokens == ["rt-1"], fake_baidu.used_tokens


def test_expired_access_token_rotates_and_saves(client, fake_baidu):
    """access_token 没了才去换，换来的 refresh_token 要落库。"""
    from app.db import repository as repo

    login(client)
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    }).json()["id"]

    _strip_access_token(account_id)
    baidu._tokens.clear()

    r = client.get("/api/cloud/accounts/%d/files" % account_id)
    assert r.status_code == 200, r.text

    assert fake_baidu.used_tokens == ["rt-1", "rt-2"]
    stored = load_credential(repo.get_cloud_account(account_id).credential)
    assert stored["refresh_token"] == "rt-3"
    assert stored["access_token"], "access_token 也该存起来，重启后不用再换"


def test_used_token_gives_actionable_error(client, fake_baidu):
    """令牌已经被用掉时，提示必须告诉用户重新授权，而不是含糊的 401。"""
    login(client)
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    }).json()["id"]

    _strip_access_token(account_id)     # 没有可用的 access_token，只能去换
    fake_baidu.reject = True
    baidu._tokens.clear()

    r = client.get("/api/cloud/accounts/%d/files" % account_id)
    assert r.status_code == 400
    assert "重新走一次授权" in r.json()["detail"]


def test_security_policy_gives_retry_hint(client, fake_baidu):
    """风控要提示"等一会儿再试"，而不是让用户以为凭据填错了。"""
    login(client)
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    }).json()["id"]

    _strip_access_token(account_id)
    fake_baidu.policy = True
    baidu._tokens.clear()

    r = client.get("/api/cloud/accounts/%d/files" % account_id)
    assert r.status_code == 400
    assert "风控" in r.json()["detail"]


def test_dump_load_roundtrip():
    raw = dump_credential({"a": 1, "b": "中文"})
    assert load_credential(raw) == {"a": 1, "b": "中文"}
