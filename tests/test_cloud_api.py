"""网盘接口的测试：服务商列表、账号绑定、脱敏、列文件、建任务。

全部打本地假百度，不联网、不需要真账号。
重点验证：
1. 凭据不会以明文返回给前端
2. 绑定时真的去校验了（校验不过不落库）
3. root 路径映射正确（这是踩过的坑：传 "root" 给百度会返回空列表）
"""

import pytest

from app.cloud import baidu
from fake_baidu import GOOD_CRED, patch, start

PASSWORD = "password123"


@pytest.fixture
def fake(monkeypatch):
    srv, base = start()
    patch(monkeypatch, base)
    try:
        yield srv
    finally:
        srv.shutdown()
        baidu._tokens.clear()


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def bind(client, **overrides):
    body = {"provider": "baidu", "name": "我的百度", "credential": dict(GOOD_CRED)}
    body.update(overrides)
    return client.post("/api/cloud/accounts", json=body)


# ---------------------------------------------------------------- 服务商

def test_providers_catalog(client):
    login(client)
    items = client.get("/api/cloud/providers").json()["items"]

    assert [i["provider"] for i in items] == ["baidu"]
    assert items[0]["label"] == "百度网盘"
    # 只要 OAuth 三件套
    assert [f["key"] for f in items[0]["fields"]] == [
        "app_key", "secret_key", "refresh_token"]


def test_providers_requires_login(client):
    assert client.get("/api/cloud/providers").status_code == 401


# ---------------------------------------------------------------- 绑定

def test_bind_masks_secrets(client, fake):
    login(client)
    r = bind(client)
    assert r.status_code == 201, r.text

    data = r.json()
    assert data["provider"] == "baidu"
    assert data["provider_label"] == "百度网盘"
    assert data["status"] == "ok"
    # secret_key / refresh_token 绝不能明文回前端
    assert data["credential"]["secret_key"] == "********"
    assert data["credential"]["refresh_token"] == "********"
    assert data["credential"]["app_key"] == "test-app-key"


def test_bind_rejects_bad_credentials(client, fake):
    fake.reject = True
    baidu._tokens.clear()
    login(client)

    r = bind(client)
    assert r.status_code == 400
    # 校验失败不能落库
    assert client.get("/api/cloud/accounts").json()["items"] == []


def test_bind_requires_fields(client, fake):
    login(client)
    r = bind(client, credential={"app_key": "k"})
    assert r.status_code == 400
    assert "缺少必填项" in r.json()["detail"]


def test_unknown_provider(client):
    login(client)
    assert bind(client, provider="unknown").status_code == 400


# ---------------------------------------------------------------- 列表

def test_list_accounts_masks(client, fake):
    login(client)
    bind(client)
    items = client.get("/api/cloud/accounts").json()["items"]
    assert len(items) == 1
    assert items[0]["credential"]["refresh_token"] == "********"


def test_recheck_account(client, fake):
    login(client)
    account_id = bind(client).json()["id"]
    r = client.post("/api/cloud/accounts/%d/check" % account_id)
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_delete_account(client, fake):
    login(client)
    account_id = bind(client).json()["id"]
    assert client.delete("/api/cloud/accounts/%d" % account_id).status_code == 200
    assert client.get("/api/cloud/accounts").json()["items"] == []


# ---------------------------------------------------------------- 列文件

def test_list_files_root(client, fake):
    """path=root 是前端默认值，必须映射成百度认识的 "/"。"""
    login(client)
    account_id = bind(client).json()["id"]

    data = client.get("/api/cloud/accounts/%d/files" % account_id).json()
    assert [i["name"] for i in data["items"]] == ["电影", "a.mkv"]
    assert data["items"][0]["is_dir"] is True
    # 进目录要用 nav_id
    assert data["items"][0]["nav_id"] == "/电影"


def test_list_files_subdir(client, fake):
    login(client)
    account_id = bind(client).json()["id"]

    data = client.get("/api/cloud/accounts/%d/files" % account_id,
                      params={"path": "/电影"}).json()
    assert data["path"] == "/电影"
    assert len(data["items"]) == 2


# ---------------------------------------------------------------- 建任务

def test_create_cloud_task(client, fake):
    login(client)
    account_id = bind(client).json()["id"]

    r = client.post("/api/cloud/tasks", json={
        "account_id": account_id,
        "file_id": "22",
        "name": "a.mkv",
        "path": "/电影/a.mkv",
        "size": 1024,
    })
    assert r.status_code == 201, r.text
    task_id = r.json()["id"]
    # 网盘任务并发要比普通 HTTP 低（风控）
    assert r.json()["threads"] == 2

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["protocol"] == "baidu"
    assert detail["cloud_file_id"] == "22"
    assert detail["cloud_account_id"] == account_id
    # 存的是 file_id 和路径，绝不是直链
    assert "http" not in (detail["source_url"] or "")


def test_create_cloud_task_requires_file_id(client, fake):
    login(client)
    account_id = bind(client).json()["id"]
    r = client.post("/api/cloud/tasks", json={"account_id": account_id, "file_id": ""})
    assert r.status_code == 400


def test_create_cloud_task_unknown_account(client):
    login(client)
    r = client.post("/api/cloud/tasks", json={"account_id": 999, "file_id": "x"})
    assert r.status_code == 404


def test_cannot_delete_account_with_tasks(client, fake):
    login(client)
    account_id = bind(client).json()["id"]
    client.post("/api/cloud/tasks", json={"account_id": account_id,
                                          "file_id": "22", "name": "a.mkv"})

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
    assert client.post("/api/cloud/baidu/authorize",
                       json={"app_key": ""}).status_code == 400
