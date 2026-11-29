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
