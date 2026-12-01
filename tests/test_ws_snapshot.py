"""WebSocket 进度快照的缓存行为。

为什么值得单独测：
    每个连接都自己查一次库的话，N 个标签页 = N 倍数据库压力。
    实测量几个关掉页面的僵死连接就把 /api/overview 拖到了 1.2 秒。
"""

PASSWORD = "password123"


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def test_snapshot_is_cached_within_ttl(client, monkeypatch):
    from app.api import ws

    login(client)
    calls = {"n": 0}
    original = ws.repo.list_tasks

    def counting():
        calls["n"] += 1
        return original()

    monkeypatch.setattr(ws.repo, "list_tasks", counting)

    # 清掉可能残留的缓存
    ws._snapshot["data"] = None
    ws._snapshot["at"] = 0.0

    ws._build_snapshot()
    ws._build_snapshot()
    ws._build_snapshot()

    assert calls["n"] == 1, "同一 TTL 内应该只查一次库"


def test_snapshot_refreshes_after_ttl(client, monkeypatch):
    from app.api import ws

    login(client)
    calls = {"n": 0}
    original = ws.repo.list_tasks

    def counting():
        calls["n"] += 1
        return original()

    monkeypatch.setattr(ws.repo, "list_tasks", counting)

    ws._snapshot["data"] = None
    ws._snapshot["at"] = 0.0
    ws._build_snapshot()

    # 把时间戳推到 TTL 之前，下一次必须重新查
    ws._snapshot["at"] = 0.0
    ws._build_snapshot()

    assert calls["n"] == 2


def test_snapshot_contains_new_task(client):
    """缓存不能让新任务迟到（TTL 只有 250ms，测试里手动失效一次）。"""
    from app.api import ws

    login(client)
    task_id = client.post(
        "/api/tasks", json={"url": "http://example.invalid/cached.bin"}).json()["id"]

    ws._snapshot["data"] = None
    ws._snapshot["at"] = 0.0
    ids = [item["id"] for item in ws._build_snapshot()["items"]]
    assert task_id in ids


def test_ws_handshake_checks_ip_whitelist(client):
    """WebSocket 握手也要过网段白名单。

    @app.middleware("http") 只拦 HTTP 请求，管不到 WebSocket。改动前 private
    模式下公网来源（HTTP 会被 403）只要拿到有效 token 就能建 WebSocket。
    """
    import pytest
    from starlette.websockets import WebSocketDisconnect

    from app.core import settings_store as store

    login(client)

    # TestClient 的 client.host 是占位字符串、不是合法 IP，
    # private 模式下会按"外网"处理 —— 正好用来验证闸门确实存在
    store.put("access_mode", "private")
    try:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws") as ws:
                ws.receive_text()
        assert exc.value.code == 4403, "应该以 4403（网段不允许）关闭"
    finally:
        store.put("access_mode", "any")


def test_ws_still_connects_when_allowed(client):
    """别把正常路径拒掉。"""
    from app.core import settings_store as store

    login(client)
    store.put("access_mode", "any")
    with client.websocket_connect("/ws") as ws:
        ws.send_text("ping")      # 服务端忽略内容，只要不炸就算通
