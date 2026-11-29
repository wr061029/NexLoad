"""总览接口的测试。

重点是「不能有假数」：每个字段要么来自库、要么来自操作系统，
所以这里断言的是"数值形状合理"和"确实是算出来的"，而不是抄个常量。
"""

import time

PASSWORD = "password123"


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def test_requires_login(client):
    assert client.get("/api/overview").status_code == 401


def test_shape(client):
    login(client)
    data = client.get("/api/overview").json()

    for key in ("counts", "speed", "history", "disk", "system", "timestamp"):
        assert key in data, key

    assert set(data["counts"]) >= {
        "total", "downloading", "queued", "completed", "failed", "active"}


def test_counts_follow_tasks(client):
    login(client)
    before = client.get("/api/overview").json()["counts"]["total"]

    for i in range(3):
        client.post("/api/tasks", json={"url": "http://example.invalid/%d" % i})

    after = client.get("/api/overview").json()["counts"]["total"]
    assert after == before + 3


def test_disk_is_real(client):
    login(client)
    disk = client.get("/api/overview").json()["disk"]

    assert disk is not None
    assert disk["total"] > 0
    assert 0 <= disk["percent"] <= 100
    # used + free 应该基本等于 total（文件系统会有少量保留块，留点余量）
    assert abs(disk["used"] + disk["free"] - disk["total"]) <= disk["total"] * 0.05


def test_system_is_real(client):
    login(client)
    system = client.get("/api/overview").json()["system"]

    assert system["memory_total"] > 0
    assert 0 <= system["memory_percent"] <= 100
    assert system["uptime_seconds"] >= 0
    assert system["cpu_count"] >= 1


def test_history_window_validation(client):
    login(client)
    assert client.get("/api/overview?window=99y").status_code == 400
    for window in ("1h", "6h", "24h"):
        assert client.get("/api/overview?window=%s" % window).status_code == 200


def test_history_accumulates():
    """采样器写入后，history 能读到点，按时间升序，峰值不丢。"""
    from app.core import metrics

    metrics.reset()
    for i in range(5):
        metrics.record(1000 * (i + 1), 100 * i)

    points = metrics.history(3600)
    # 同一瞬间写入的多个点会被降采样合并成少量桶，这里不断言个数，
    # 只断言语义：有数据、升序、峰值保留
    assert points
    assert [p["t"] for p in points] == sorted(p["t"] for p in points)
    assert max(p["down"] for p in points) == 5000


def test_history_keeps_peak_per_bucket():
    from app.core import metrics

    metrics.reset()
    metrics.record(10, 0)
    metrics.record(9000, 0)      # 同一桶里的峰值
    metrics.record(20, 0)

    points = metrics.history(3600)
    assert max(p["down"] for p in points) == 9000


def test_history_downsamples():
    """点数超过桶数时才降采样（峰值取最高的那个）。"""
    from app.core import metrics

    metrics.reset()
    for i in range(500):
        metrics.record(100 * i, 1)

    points = metrics.history(24 * 3600, buckets=50)
    assert 1 <= len(points) <= 50
    assert max(p["down"] for p in points) == 100 * 499


def test_history_keeps_all_points_when_few():
    """刚启动时点很少，不能被合并成 1 个 —— 否则图表看着像坏了。"""
    from app.core import metrics

    metrics.reset()
    for i in range(4):
        metrics.record(1000 * (i + 1), 0)

    assert len(metrics.history(3600)) == 4


def test_history_drops_old_points():
    from app.core import metrics

    metrics.reset()
    metrics.record(1, 1)
    # 手动把点推到 25 小时前，再写一个点触发裁剪
    with metrics._lock:
        metrics._points[0]["t"] = time.time() - 25 * 3600
    metrics.record(2, 2)

    assert len(metrics._points) == 1
    assert metrics._points[0]["down"] == 2
