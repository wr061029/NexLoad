"""任务管理器、进度桥、访问控制的补充测试。

这些是"验证时才发现"的回归点，每个都对应一个真实踩过的坑。
"""

import os
import time

import pytest

PASSWORD = "password123"


def login(client, pw=PASSWORD):
    return client.post("/api/auth/login", json={"password": pw})


def wait_status(client, task_id, wanted, timeout=15.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get("/api/tasks/%d" % task_id).json()
        if last["status"] in wanted:
            return last
        time.sleep(0.05)
    raise AssertionError("等待超时，最后状态=%s" % (last or {}).get("status"))


# ------------------------------------------------------------------ 进度桥

def test_registry_roundtrip():
    from app.core import registry

    registry.clear()
    registry.update(1, 1000, 4000)
    item = registry.get(1)
    assert item["done"] == 1000
    assert item["total"] == 4000

    registry.drop(1)
    assert registry.get(1) is None


def test_registry_snapshot_is_copy():
    from app.core import registry

    registry.clear()
    registry.update(7, 5, 10)
    snap = registry.snapshot()
    snap[7]["done"] = 999
    assert registry.get(7)["done"] == 5
    registry.clear()


# ------------------------------------------------------------------ 启动恢复

def test_recover_requeues_busy_tasks(client):
    """被杀时停在 downloading 的任务，重启后必须回到 queued。"""
    from app.core import states
    from app.core.task_manager import manager
    from app.db import repository as repo

    # 先断开调度器，避免恢复后真的去联网下载
    manager.attach_scheduler(None)

    busy = repo.create_task("http://example.invalid/x", status="downloading")
    verifying = repo.create_task("http://example.invalid/y", status="verifying")

    recovered = manager.recover()

    assert recovered >= 2
    assert repo.get_task(busy).status == states.Status.QUEUED.value
    assert repo.get_task(verifying).status == states.Status.QUEUED.value


def test_recover_ignores_finished_tasks(client):
    from app.core.task_manager import manager
    from app.db import repository as repo

    manager.attach_scheduler(None)
    done = repo.create_task("http://example.invalid/z", status="completed")

    manager.recover()

    assert repo.get_task(done).status == "completed"


# ------------------------------------------------------------------ 访问控制

def test_private_mode_blocks_unrecognized_client(client):
    """private 模式下，认不出 IP 的来源一律拒绝。"""
    from app.core import settings_store as store

    store.put("access_mode", "private")
    assert client.get("/api/health").status_code == 403

    store.put("access_mode", "any")
    assert client.get("/api/health").status_code == 200


def test_custom_cidr_mode(client):
    from app.core import settings_store as store

    store.put("access_cidrs", "10.0.0.0/8")
    store.put("access_mode", "custom")
    # TestClient 的 host 是 "testclient"，不是合法 IP，必须被拒
    assert client.get("/api/health").status_code == 403

    store.put("access_mode", "any")


def test_ip_allowed_helper():
    from app.api import deps
    from app.core import settings_store as store

    store.put("access_mode", "private")
    assert deps.ip_allowed("192.168.1.5") is True
    assert deps.ip_allowed("10.1.2.3") is True
    assert deps.ip_allowed("8.8.8.8") is False
    assert deps.ip_allowed("not-an-ip") is False

    store.put("access_mode", "custom")
    store.put("access_cidrs", "203.0.113.0/24, 198.51.100.7")
    assert deps.ip_allowed("203.0.113.9") is True
    assert deps.ip_allowed("198.51.100.7") is True
    assert deps.ip_allowed("192.168.1.5") is False

    store.put("access_mode", "any")


# ------------------------------------------------------------------ 登录限速

def test_login_is_rate_limited(client):
    for _ in range(5):
        client.post("/api/auth/login", json={"password": "wrong"})

    blocked = client.post("/api/auth/login", json={"password": PASSWORD})
    assert blocked.status_code == 429

    # 正确密码也被拦住，说明锁生效了
    assert "尝试过多" in blocked.json()["detail"]


# ------------------------------------------------------------------ 环境变量逃生口

def test_env_access_mode_overrides_database(client, monkeypatch):
    """网段填错把自己锁在外面时，靠环境变量救回来。"""
    from app.api import deps
    from app.core import settings_store as store

    store.put("access_mode", "private")
    # private 模式下 TestClient 的来源认不出来，会被拒
    assert client.get("/api/health").status_code == 403

    monkeypatch.setenv("NEXLOAD_ACCESS_MODE", "any")
    assert deps.access_mode() == "any"
    assert client.get("/api/health").status_code == 200


def test_env_trust_proxy_controls_xff(client, monkeypatch):
    from app.api import deps
    from app.core import settings_store as store

    login(client)

    store.put("access_cidrs", "10.0.0.0/8")
    store.put("access_mode", "custom")

    # 默认不信任 XFF：伪造这个头没用
    r = client.get("/api/tasks", headers={"X-Forwarded-For": "10.1.2.3"})
    assert r.status_code == 403

    # 打开信任后（Docker + nginx 的场景），XFF 才是真实来源
    monkeypatch.setenv("NEXLOAD_TRUST_PROXY", "1")
    assert deps.trust_proxy() is True

    assert client.get(
        "/api/tasks", headers={"X-Forwarded-For": "10.1.2.3"}).status_code == 200
    assert client.get(
        "/api/tasks", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403

    store.put("access_mode", "any")


def test_xff_spoofing_cannot_bypass_whitelist(client, monkeypatch):
    """客户端自带 XFF 不能顶替真实来源。

    nginx 的 $proxy_add_x_forwarded_for 是"追加"语义，所以真实来源在链尾。
    如果后端读链首，公网来的请求只要自己写一个 `X-Forwarded-For: 10.1.2.3`
    就能通过 private/custom 网段白名单，登录限速也能靠轮换伪造值绕过。
    """
    from app.core import settings_store as store

    login(client)
    store.put("access_cidrs", "10.0.0.0/8")
    store.put("access_mode", "custom")
    monkeypatch.setenv("NEXLOAD_TRUST_PROXY", "1")

    # 伪造内网地址顶在最前，真实来源（公网）在最后 → 必须拒
    r = client.get("/api/tasks",
                   headers={"X-Forwarded-For": "10.1.2.3, 8.8.8.8"})
    assert r.status_code == 403, "伪造链首的内网 IP 不该通过白名单"

    # 反过来：真实来源是内网、前面是多级代理 → 放行
    r = client.get("/api/tasks",
                   headers={"X-Forwarded-For": "8.8.8.8, 10.1.2.3"})
    assert r.status_code == 200

    store.put("access_mode", "any")


# ------------------------------------------------------------------ 选源落库

def test_source_name_is_persisted(client, server_factory):
    """选源结果必须写回任务表 —— 之前这里一直显示 direct，是个真 bug。"""
    login(client)
    data = os.urandom(200_000)
    srv = server_factory(data, "range")

    task_id = client.post("/api/tasks", json={"url": srv.url}).json()["id"]
    task = wait_status(client, task_id, {"completed", "failed"})

    assert task["status"] == "completed"
    assert task["source_name"] == "direct"
    assert task["total_size"] == len(data)


def test_save_dir_outside_root_rejected(client):
    login(client)
    outside = "C:\\Windows\\Temp" if os.name == "nt" else "/tmp"
    r = client.post("/api/tasks",
                    json={"url": "http://127.0.0.1:1/x", "save_dir": outside})
    assert r.status_code == 400


def test_delete_while_downloading_does_not_crash(client, server_factory):
    """下载中删任务：线程还在跑，不能让状态机抛异常把线程搞死。"""
    login(client)
    srv = server_factory(os.urandom(8 * 1024 * 1024), "range", delay=0.1)

    task_id = client.post("/api/tasks", json={"url": srv.url, "threads": 2}).json()["id"]
    wait_status(client, task_id, {"downloading"})

    assert client.delete("/api/tasks/%d" % task_id).status_code == 200
    time.sleep(0.6)
    assert client.get("/api/tasks/%d" % task_id).status_code == 404


def test_delete_missing_task(client):
    login(client)
    assert client.delete("/api/tasks/99999").status_code == 404


def test_action_on_missing_task(client):
    login(client)
    assert client.post("/api/tasks/99999/pause").status_code == 404


def wait_phase(client, task_id, wanted, timeout=15.0):
    """等任务进入某个 phase。

    status 变成 downloading 只代表线程起来了，此时可能还在探测；
    真正开始传字节（total_size 有值）要等 phase 从 probing 变成 downloading。
    """
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get("/api/tasks/%d" % task_id).json()
        if last.get("phase") == wanted:
            return last
        time.sleep(0.05)
    raise AssertionError("等待 phase=%s 超时，最后 phase=%s"
                         % (wanted, (last or {}).get("phase")))


def test_websocket_carries_live_task(client, server_factory):
    """WS 不只是"能连上"，还要真的带上正在下载的任务。"""
    login(client)
    srv = server_factory(os.urandom(8 * 1024 * 1024), "range", delay=0.1)
    task_id = client.post("/api/tasks",
                          json={"url": srv.url, "threads": 2}).json()["id"]
    # 等探测结束：这时 total_size 才有值，也才是真正的"下载中"
    wait_phase(client, task_id, "downloading")

    with client.websocket_connect("/ws") as ws:
        message = ws.receive_json()
        items = {item["id"]: item for item in message["items"]}
        assert task_id in items
        assert items[task_id]["status"] == "downloading"
        assert items[task_id]["total_size"] == 8 * 1024 * 1024

    client.post("/api/tasks/%d/cancel" % task_id)


def test_pause_stops_progress(client, server_factory):
    """暂停之后进度不能继续涨 —— 否则只是改了个状态字段。"""
    login(client)
    srv = server_factory(os.urandom(8 * 1024 * 1024), "range", delay=0.1)
    task_id = client.post("/api/tasks",
                          json={"url": srv.url, "threads": 2}).json()["id"]

    wait_status(client, task_id, {"downloading"})
    # 等真的有字节在走，否则 0 -> 0 的断言没有意义
    deadline = time.time() + 10
    while time.time() < deadline:
        if client.get("/api/tasks/%d" % task_id).json()["downloaded"] > 0:
            break
        time.sleep(0.05)

    client.post("/api/tasks/%d/pause" % task_id)

    time.sleep(1.5)
    first = client.get("/api/tasks/%d" % task_id).json()["downloaded"]
    time.sleep(1.5)
    second = client.get("/api/tasks/%d" % task_id).json()["downloaded"]

    assert first > 0, "暂停时应该已经下了一些字节"
    assert first == second, "暂停后进度还在涨：%d -> %d" % (first, second)
    client.post("/api/tasks/%d/cancel" % task_id)

def test_fail_now_does_not_fake_start(client):
    """排队阶段直接判失败时，不能先伪造一次 start。

    伪造出来的 queued→downloading 事件和 started_at 会让人误以为任务真的跑过。
    """
    from app.core.task_manager import manager
    from app.db import repository as repo

    login(client)
    task_id = repo.create_task(source_url="http://example.invalid/bad.bin",
                               name="bad.bin", protocol="bt", status="queued")

    manager._fail_now(task_id, "种子内容损坏")

    task = repo.get_task(task_id)
    assert task.status == "failed"
    assert "种子内容损坏" in (task.error or "")
    assert task.started_at is None, "失败的任务不该有 started_at"

    messages = [e.message for e in repo.list_events(task_id)]
    assert not any("-> downloading" in m for m in messages), \
        "产生了假的 downloading 事件: %s" % messages

