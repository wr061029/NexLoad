"""网盘接口的测试：服务商列表、账号绑定、脱敏、列文件、建任务。

全部打本地假服务器，不联网、不需要真账号。
重点验证两件事：
1. 凭据不会以明文返回给前端
2. 绑定时真的去校验了（校验不过不落库）
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.cloud import aliyun

PASSWORD = "password123"

CREDENTIAL = {
    "client_id": "test-client",
    "client_secret": "super-secret",
    "refresh_token": "super-refresh",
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
            json.loads(raw) if raw else {}
        except ValueError:
            pass

        srv = self.server
        path = self.path.split("?")[0]

        if path == "/oauth/access_token":
            if getattr(srv, "reject_token", False):
                return self._send(400, {"code": "InvalidParameter",
                                        "message": "refresh_token 无效"})
            srv.token_calls += 1
            return self._send(200, {"access_token": "token-1",
                                    "refresh_token": "super-refresh",
                                    "expires_in": 7200})

        if path == "/adrive/v1.0/user/getDriveInfo":
            return self._send(200, {"resource_drive_id": "drive-1",
                                    "user_name": "测试用户"})

        if path == "/adrive/v1.0/openFile/list":
            return self._send(200, {
                "items": [
                    {"file_id": "folder-1", "name": "电影", "type": "folder", "size": 0},
                    {"file_id": "file-1", "name": "a.mkv", "type": "file", "size": 1024},
                ],
                "next_marker": "",
            })

        return self._send(404, {"code": "NotFound", "message": path})


@pytest.fixture
def fake_cloud(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.token_calls = 0
    srv.reject_token = False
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


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def bind(client, **overrides):
    body = {"provider": "aliyun", "name": "我的阿里云盘", "credential": dict(CREDENTIAL)}
    body.update(overrides)
    return client.post("/api/cloud/accounts", json=body)


# ---------------------------------------------------------------- 服务商

def test_providers_catalog(client):
    login(client)
    items = client.get("/api/cloud/providers").json()["items"]

    ids = [i["provider"] for i in items]
    assert ids == ["aliyun", "baidu"]

    aliyun_item = items[0]
    keys = [f["key"] for f in aliyun_item["fields"]]
    assert keys == ["client_id", "client_secret", "refresh_token"]
    # 前端要靠这个决定输入框是不是密码类型
    assert [f["secret"] for f in aliyun_item["fields"]] == [False, True, True]


def test_providers_requires_login(client):
    assert client.get("/api/cloud/providers").status_code == 401


# ---------------------------------------------------------------- 绑定账号

def test_bind_account_masks_secrets(client, fake_cloud):
    login(client)
    r = bind(client)
    assert r.status_code == 201

    data = r.json()
    assert data["provider"] == "aliyun"
    assert data["provider_label"] == "阿里云盘"
    assert data["name"] == "我的阿里云盘"
    assert data["status"] == "ok"

    # 这两个字段绝不能以明文回到前端
    assert data["credential"]["client_secret"] == "********"
    assert data["credential"]["refresh_token"] == "********"
    # 非敏感字段照常显示，方便用户确认绑的是哪个应用
    assert data["credential"]["client_id"] == "test-client"
    # drive_id 是校验时回写的
    assert data["credential"]["drive_id"] == "drive-1"


def test_bind_calls_provider_check(client, fake_cloud):
    """绑定必须真的去问一次网盘，而不是先存下来再说。"""
    login(client)
    bind(client)
    assert fake_cloud.token_calls == 1


def test_bind_rejects_bad_credentials(client, fake_cloud):
    fake_cloud.reject_token = True
    login(client)

    r = bind(client)
    assert r.status_code == 400
    assert "refresh_token 无效" in r.json()["detail"]

    # 校验失败不能落库
    assert client.get("/api/cloud/accounts").json()["items"] == []


def test_bind_requires_fields(client, fake_cloud):
    login(client)
    r = bind(client, credential={"client_id": "x"})
    assert r.status_code == 400
    assert "缺少必填项" in r.json()["detail"]


def test_unknown_provider(client):
    login(client)
    r = bind(client, provider="unknown")
    assert r.status_code == 400


# ---------------------------------------------------------------- 账号列表与校验

def test_list_accounts_masks(client, fake_cloud):
    login(client)
    bind(client)

    items = client.get("/api/cloud/accounts").json()["items"]
    assert len(items) == 1
    assert items[0]["credential"]["client_secret"] == "********"


def test_recheck_account(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/accounts/%d/check" % account_id)
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_recheck_reports_failure(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]

    fake_cloud.reject_token = True
    aliyun._tokens.clear()

    r = client.post("/api/cloud/accounts/%d/check" % account_id)
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert r.json()["account"]["status"]


def test_delete_account(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]

    assert client.delete("/api/cloud/accounts/%d" % account_id).status_code == 200
    assert client.get("/api/cloud/accounts").json()["items"] == []


# ---------------------------------------------------------------- 列文件

def test_list_files(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]

    data = client.get("/api/cloud/accounts/%d/files" % account_id).json()
    assert [i["name"] for i in data["items"]] == ["电影", "a.mkv"]
    assert data["items"][0]["is_dir"] is True
    assert data["provider"] == "aliyun"


# ---------------------------------------------------------------- 建任务

def test_create_cloud_task(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/tasks", json={
        "account_id": account_id,
        "file_id": "file-1",
        "name": "a.mkv",
        "path": "/电影/a.mkv",
        "size": 1024,
    })
    assert r.status_code == 201
    task_id = r.json()["id"]

    # 网盘任务并发必须比普通 HTTP 低
    assert r.json()["threads"] == 2

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["protocol"] == "aliyun"
    assert detail["cloud_file_id"] == "file-1"
    assert detail["cloud_account_id"] == account_id
    # 这里不断言 status：建任务后调度器会立刻把它拉起来，
    # 而这个测试的假服务器不提供下载地址，任务会很快变成 failed。
    # 真正"能下完"的验证在 tests/test_cloud_download.py 里。
    # 存的是文件 id 和路径，绝不该是直链
    assert "http" not in (detail["source_url"] or "")


def test_create_cloud_task_requires_file_id(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/tasks", json={"account_id": account_id, "file_id": ""})
    assert r.status_code == 400


def test_create_cloud_task_unknown_account(client):
    login(client)
    r = client.post("/api/cloud/tasks", json={"account_id": 999, "file_id": "x"})
    assert r.status_code == 404


def test_cannot_delete_account_with_tasks(client, fake_cloud):
    login(client)
    account_id = bind(client).json()["id"]
    client.post("/api/cloud/tasks", json={"account_id": account_id,
                                          "file_id": "file-1", "name": "a.mkv"})

    r = client.delete("/api/cloud/accounts/%d" % account_id)
    assert r.status_code == 409
    assert "任务" in r.json()["detail"]


def test_unknown_provider_account_does_not_break_list(client):
    """适配器下线后，库里遗留的账号不能让整个列表接口挂掉。

    这是真实发生过的：回退 WebDAV 支持后，那几个测试账号还在库里，
    而 PROVIDERS 里已经没有 webdav 了。
    """
    from app.db import repository as repo

    login(client)
    repo.create_cloud_account("gone_provider", "已下线的账号", "{}")

    r = client.get("/api/cloud/accounts")
    assert r.status_code == 200

    items = r.json()["items"]
    assert len(items) == 1
    assert "已下线" in items[0]["provider_label"]
    # 解析失败时绝不该把凭据原文吐出来
    assert items[0]["credential"] == {}
