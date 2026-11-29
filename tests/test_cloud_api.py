"""网盘接口的测试：服务商列表、账号绑定、脱敏、列文件、建任务。

全部打本地假 115，不联网、不需要真账号。
重点验证：
1. 凭据不会以明文返回给前端
2. 绑定时真的去校验了（校验不过不落库）
"""

import pytest

from app.cloud import p115
from fake_p115 import GOOD_COOKIE

PASSWORD = "password123"


@pytest.fixture
def fake115(monkeypatch):
    srv, base = fake_p115_server()
    monkeypatch.setattr(p115, "BASE_URL", base)
    try:
        yield srv
    finally:
        srv.shutdown()


def fake_p115_server():
    from fake_p115 import start
    return start()


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def bind(client, **overrides):
    body = {"provider": "p115", "name": "我的 115", "credential": {"cookie": GOOD_COOKIE}}
    body.update(overrides)
    return client.post("/api/cloud/accounts", json=body)


# ---------------------------------------------------------------- 服务商

def test_providers_catalog(client):
    login(client)
    items = client.get("/api/cloud/providers").json()["items"]

    ids = [i["provider"] for i in items]
    assert ids == ["baidu", "p115"]

    # 115 只要一个 cookie，不需要注册应用 —— 这是它最大的优势
    p115_item = items[1]
    assert p115_item["label"] == "115 网盘"
    assert [f["key"] for f in p115_item["fields"]] == ["cookie"]
    assert p115_item["fields"][0]["secret"] is True


def test_providers_requires_login(client):
    assert client.get("/api/cloud/providers").status_code == 401


# ---------------------------------------------------------------- 绑定账号

def test_bind_account_masks_secrets(client, fake115):
    login(client)
    r = bind(client)
    assert r.status_code == 201

    data = r.json()
    assert data["provider"] == "p115"
    assert data["provider_label"] == "115 网盘"
    assert data["status"] == "ok"
    # cookie 绝不能以明文回到前端
    assert data["credential"]["cookie"] == "********"


def test_bind_rejects_bad_cookie(client, fake115):
    login(client)
    r = bind(client, credential={
        "cookie": "UID=x; CID=y; SEID=z; KID=w"})
    assert r.status_code == 400
    assert client.get("/api/cloud/accounts").json()["items"] == []


def test_bind_requires_fields(client, fake115):
    login(client)
    r = bind(client, credential={})
    assert r.status_code == 400
    assert "缺少" in r.json()["detail"]


def test_unknown_provider(client):
    login(client)
    r = bind(client, provider="unknown")
    assert r.status_code == 400


# ---------------------------------------------------------------- 列表与校验

def test_list_accounts_masks(client, fake115):
    login(client)
    bind(client)

    items = client.get("/api/cloud/accounts").json()["items"]
    assert len(items) == 1
    assert items[0]["credential"]["cookie"] == "********"


def test_recheck_account(client, fake115):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/accounts/%d/check" % account_id)
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_delete_account(client, fake115):
    login(client)
    account_id = bind(client).json()["id"]

    assert client.delete("/api/cloud/accounts/%d" % account_id).status_code == 200
    assert client.get("/api/cloud/accounts").json()["items"] == []


# ---------------------------------------------------------------- 列文件

def test_list_files(client, fake115):
    login(client)
    account_id = bind(client).json()["id"]

    data = client.get("/api/cloud/accounts/%d/files" % account_id).json()
    assert [i["name"] for i in data["items"]] == ["电影", "a.mkv"]
    assert data["items"][0]["is_dir"] is True
    assert data["provider"] == "p115"


# ---------------------------------------------------------------- 建任务

def test_create_cloud_task(client, fake115):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/tasks", json={
        "account_id": account_id,
        "file_id": "pick1",
        "name": "a.mkv",
        "path": "/电影/a.mkv",
        "size": 1024,
    })
    assert r.status_code == 201
    task_id = r.json()["id"]

    # 网盘任务并发必须比普通 HTTP 低（风控）
    assert r.json()["threads"] == 2

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["protocol"] == "p115"
    assert detail["cloud_file_id"] == "pick1"
    assert detail["cloud_account_id"] == account_id
    # 存的是 pickcode 和路径，绝不该是直链
    assert "http" not in (detail["source_url"] or "")


def test_create_cloud_task_requires_file_id(client, fake115):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/tasks", json={"account_id": account_id, "file_id": ""})
    assert r.status_code == 400


def test_create_cloud_task_unknown_account(client):
    login(client)
    r = client.post("/api/cloud/tasks", json={"account_id": 999, "file_id": "x"})
    assert r.status_code == 404


def test_cannot_delete_account_with_tasks(client, fake115):
    login(client)
    account_id = bind(client).json()["id"]
    client.post("/api/cloud/tasks", json={"account_id": account_id,
                                          "file_id": "pick1", "name": "a.mkv"})

    r = client.delete("/api/cloud/accounts/%d" % account_id)
    assert r.status_code == 409
    assert "任务" in r.json()["detail"]


# ---------------------------------------------------------------- 百度授权

def test_baidu_authorize(client):
    login(client)
    r = client.post("/api/cloud/baidu/authorize", json={"app_key": "k"})
    assert r.status_code == 200
    assert "redirect_uri=oob" in r.json()["url"]


def test_baidu_authorize_requires_key(client):
    login(client)
    r = client.post("/api/cloud/baidu/authorize", json={"app_key": ""})
    assert r.status_code == 400
