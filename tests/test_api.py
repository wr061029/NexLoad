"""API 测试：认证、任务生命周期、配置、WebSocket。

全程用本地假服务器，不联网。
"""

import os
import time

import pytest

PASSWORD = "password123"


def login(client, pw=PASSWORD):
    return client.post("/api/auth/login", json={"password": pw})


def wait_status(client, task_id, wanted, timeout=15.0):
    """轮询到任务进入指定状态。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get("/api/tasks/%d" % task_id).json()
        if last["status"] in wanted:
            return last
        time.sleep(0.05)
    raise AssertionError("等待超时，最后状态=%s" % (last or {}).get("status"))


# ------------------------------------------------------------------ 认证

def test_health_is_public(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_tasks_require_auth(client):
    assert client.get("/api/tasks").status_code == 401


def test_wrong_password_rejected(client):
    assert login(client, "wrong-password").status_code == 401


def test_login_then_access(client):
    assert login(client).status_code == 200
    assert client.get("/api/tasks").status_code == 200


def test_logout_revokes(client):
    login(client)
    client.post("/api/auth/logout")
    assert client.get("/api/tasks").status_code == 401


def test_change_password(client):
    login(client)
    r = client.post("/api/auth/password",
                    json={"old": PASSWORD, "new": "newpassword1"})
    assert r.status_code == 200
    # 改密码后所有会话失效
    assert client.get("/api/tasks").status_code == 401
    # 新密码能登进来
    assert login(client, "newpassword1").status_code == 200


def test_weak_password_rejected(client):
    login(client)
    r = client.post("/api/auth/password", json={"old": PASSWORD, "new": "短"})
    assert r.status_code == 400


# ------------------------------------------------------------------ 任务

def test_download_end_to_end(client, server_factory, tmp_path):
    login(client)
    data = os.urandom(300_000)
    srv = server_factory(data, "range")

    r = client.post("/api/tasks", json={"url": srv.url, "threads": 4})
    assert r.status_code == 201
    task_id = r.json()["id"]

    task = wait_status(client, task_id, {"completed", "failed"})
    assert task["status"] == "completed", task["error"]
    assert task["total_size"] == len(data)

    target = tmp_path / "downloads" / "file.bin"
    assert target.exists()
    assert target.read_bytes() == data


def test_rejects_bad_url(client):
    login(client)
    assert client.post("/api/tasks", json={"url": "ftp://x/y"}).status_code == 400


def test_task_detail_has_events(client, server_factory):
    login(client)
    srv = server_factory(os.urandom(1000), "range")
    task_id = client.post("/api/tasks", json={"url": srv.url}).json()["id"]

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert "events" in detail
    assert len(detail["events"]) >= 1


def test_pause_running_task(client, server_factory):
    login(client)
    # 8MB + 每 64KB 睡 0.1 秒，足够慢，能稳定暂停
    srv = server_factory(os.urandom(8 * 1024 * 1024), "range", delay=0.1)

    task_id = client.post(
        "/api/tasks", json={"url": srv.url, "threads": 2}).json()["id"]

    wait_status(client, task_id, {"downloading"})
    paused = client.post("/api/tasks/%d/pause" % task_id)

    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    # 暂停后可以继续
    client.post("/api/tasks/%d/cancel" % task_id)


def test_cancel_queued_task(client, server_factory):
    login(client)
    # max_tasks=2，造 3 个任务，第 3 个会排队
    payload = os.urandom(3 * 1024 * 1024)
    srv = server_factory(payload, "range", delay=0.05)

    ids = [client.post("/api/tasks", json={"url": srv.url}).json()["id"]
           for _ in range(3)]

    queued = [i for i in ids
              if client.get("/api/tasks/%d" % i).json()["status"] == "queued"]
    if not queued:
        pytest.skip("调度太快，没排到队，跳过")

    target = queued[0]
    r = client.post("/api/tasks/%d/cancel" % target)
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"

    for i in ids:
        client.post("/api/tasks/%d/cancel" % i)


def test_invalid_transition_returns_409(client, server_factory):
    login(client)
    srv = server_factory(os.urandom(1000), "range")
    task_id = client.post("/api/tasks", json={"url": srv.url}).json()["id"]
    wait_status(client, task_id, {"completed"})

    assert client.post("/api/tasks/%d/pause" % task_id).status_code == 409
    assert client.post("/api/tasks/%d/resume" % task_id).status_code == 409


def test_delete_task(client, server_factory):
    login(client)
    srv = server_factory(os.urandom(1000), "range")
    task_id = client.post("/api/tasks", json={"url": srv.url}).json()["id"]
    wait_status(client, task_id, {"completed"})

    assert client.delete("/api/tasks/%d" % task_id).status_code == 200
    assert client.get("/api/tasks/%d" % task_id).status_code == 404


# ------------------------------------------------------------------ 配置

def test_get_settings_hides_secrets(client):
    login(client)
    data = client.get("/api/settings").json()
    assert "password_hash" not in data
    assert data["password_set"] is True
    assert data["access_mode"] == "any"


def test_update_settings(client):
    login(client)
    r = client.put("/api/settings", json={"values": {"threads": 16}})
    assert r.status_code == 200
    assert r.json()["threads"] == 16


def test_rejects_readonly_setting(client):
    login(client)
    r = client.put("/api/settings", json={"values": {"password_hash": "x"}})
    assert r.status_code == 400


def test_rejects_bad_access_mode(client):
    login(client)
    r = client.put("/api/settings", json={"values": {"access_mode": "everyone"}})
    assert r.status_code == 400


def test_rejects_bad_cidr(client):
    login(client)
    r = client.put("/api/settings",
                   json={"values": {"access_cidrs": "192.168.1.0/24,坏网段"}})
    assert r.status_code == 400


def test_mirror_list_is_normalized(client):
    login(client)
    r = client.put("/api/settings",
                   json={"values": {"mirrors": ["https://a.example", "https://b.example/"]}})
    assert r.status_code == 200
    assert r.json()["mirrors"] == ["https://a.example/", "https://b.example/"]


# ------------------------------------------------------------------ WebSocket

def test_websocket_streams_tasks(client):
    login(client)
    with client.websocket_connect("/ws") as ws:
        message = ws.receive_json()
        assert message["type"] == "tasks"
        assert isinstance(message["items"], list)


def test_websocket_requires_auth(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()


# ---------------------------------------------------------------- 配色


def test_theme_color_default(client):
    login(client)
    data = client.get("/api/settings").json()
    assert data["theme_color"] == "default"


def test_theme_color_can_be_set(client):
    login(client)
    r = client.put("/api/settings", json={"values": {"theme_color": "sakura"}})
    assert r.status_code == 200
    assert r.json()["theme_color"] == "sakura"
    assert client.get("/api/settings").json()["theme_color"] == "sakura"


def test_theme_color_rejects_bad_id(client):
    login(client)
    r = client.put("/api/settings", json={"values": {"theme_color": "Not A Color!"}})
    assert r.status_code == 400


def test_zero_means_unlimited_for_flagged_keys(client):
    """这几个键的 0 有语义：不能被 max(1) 抬成 1。

    bt_upload_limit_kb = 0 表示不限速。被抬成 1 的后果是上行几乎为零，
    BT 换不到下载 —— 用户只会看到"网速正常但 BT 永远下不动"。
    """
    login(client)

    for key in ("bt_upload_limit_kb", "retries", "mail_batch_window"):
        r = client.put("/api/settings", json={"values": {key: 0}})
        assert r.status_code == 200, r.text
        assert r.json()[key] == 0, "%s 的 0 被吞掉了" % key


def test_positive_only_keys_still_clamped(client):
    """并发/线程数这类没有 0 语义，仍然至少 1。"""
    login(client)

    r = client.put("/api/settings", json={"values": {"threads": 0}})
    assert r.json()["threads"] == 1

    r = client.put("/api/settings", json={"values": {"bt_upload_limit_kb": -5}})
    assert r.json()["bt_upload_limit_kb"] == 0

