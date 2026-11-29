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


def test_second_call_uses_rotated_token(client, fake_baidu):
    """连列两次目录：第二次必须用 rt-2，而不是又拿 rt-1 去换。"""
    from app.db import repository as repo

    login(client)
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    }).json()["id"]

    # 清掉内存里的 token 缓存，强制重新换一次
    baidu._tokens.clear()

    first = client.get("/api/cloud/accounts/%d/files" % account_id)
    assert first.status_code == 200, first.text
    assert [i["name"] for i in first.json()["items"]] == ["电影", "a.mkv"]

    baidu._tokens.clear()
    second = client.get("/api/cloud/accounts/%d/files" % account_id)
    assert second.status_code == 200, second.text

    # 每次都用上一个的新令牌，说明链路是连续的
    assert fake_baidu.used_tokens == ["rt-1", "rt-2", "rt-3"]

    # 绑定一次 + 列两次目录 = 换了三次，所以库里是 rt-4
    stored = load_credential(repo.get_cloud_account(account_id).credential)
    assert stored["refresh_token"] == "rt-4"


def test_used_token_gives_actionable_error(client, fake_baidu):
    """令牌已经被用掉时，提示必须告诉用户重新授权，而不是含糊的 401。"""
    login(client)
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "百度测试",
        "credential": {"app_key": "k", "secret_key": "s", "refresh_token": "rt-1"},
    }).json()["id"]

    # 让服务器直接回"已经用过了"，走真实的错误翻译路径
    fake_baidu.reject = True
    baidu._tokens.clear()

    r = client.get("/api/cloud/accounts/%d/files" % account_id)
    assert r.status_code == 400
    assert "重新走一次授权" in r.json()["detail"]


def test_dump_load_roundtrip():
    raw = dump_credential({"a": 1, "b": "中文"})
    assert load_credential(raw) == {"a": 1, "b": "中文"}
