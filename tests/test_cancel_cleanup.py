"""取消任务时要把它下到一半的临时文件一起删掉。

规则：
- 只删这个任务的 `<目标>.partNNNN` 和 `<目标>.meta.json`
- 最终文件、别的任务的分片、备份文件都不能碰
- 失败/超时重试仍然保留数据（可以续传），只有"取消"才删
"""

import time
from pathlib import Path

PASSWORD = "password123"


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def wait_until(predicate, timeout=25.0, interval=0.1):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# ---------------------------------------------------------------- 单元测试

def test_partial_paths_only_matches_target(tmp_path):
    from app.engines import http as engine

    target = str(tmp_path / "movie.iso")
    (tmp_path / "movie.iso.part0000").write_bytes(b"a")
    (tmp_path / "movie.iso.part0001").write_bytes(b"a")
    (tmp_path / "movie.iso.meta.json").write_text("{}", encoding="utf-8")
    # 合并阶段的临时文件，没有编号
    (tmp_path / "movie.iso.part").write_bytes(b"a")

    # 下面这些都不该被识别成这个任务的临时文件
    (tmp_path / "movie.iso").write_bytes(b"final")
    (tmp_path / "movie.iso.part0000.bak").write_bytes(b"b")
    (tmp_path / "movie.iso.bak").write_bytes(b"b")
    (tmp_path / "other.iso.part0000").write_bytes(b"b")
    (tmp_path / "movie.iso.partXXXX").write_bytes(b"b")

    found = sorted(Path(p).name for p in engine.partial_paths(target))
    assert found == [
        "movie.iso.meta.json",
        "movie.iso.part",
        "movie.iso.part0000",
        "movie.iso.part0001",
    ]

    removed = engine.cleanup_partials(target)
    assert removed == 4
    assert not (tmp_path / "movie.iso.part0000").exists()
    assert not (tmp_path / "movie.iso.part").exists()
    assert not (tmp_path / "movie.iso.meta.json").exists()
    # 其余文件必须原样保留
    assert (tmp_path / "movie.iso").read_bytes() == b"final"
    assert (tmp_path / "movie.iso.part0000.bak").exists()
    assert (tmp_path / "other.iso.part0000").exists()
    assert (tmp_path / "movie.iso.partXXXX").exists()


def test_cleanup_on_missing_dir_is_safe(tmp_path):
    from app.engines import http as engine

    assert engine.partial_paths(str(tmp_path / "nope" / "x.bin")) == []
    assert engine.cleanup_partials(str(tmp_path / "nope" / "x.bin")) == 0


def test_cleanup_on_finished_target_removes_nothing(tmp_path):
    from app.engines import http as engine

    target = str(tmp_path / "done.iso")
    (tmp_path / "done.iso").write_bytes(b"complete")
    assert engine.cleanup_partials(target) == 0
    assert (tmp_path / "done.iso").exists()


# ---------------------------------------------------------------- 端到端

def cache_dirs(download_dir):
    """downloads/.cache 下的分片工作目录。"""
    cache = Path(download_dir) / ".cache"
    if not cache.is_dir():
        return []
    return [p for p in cache.iterdir() if p.is_dir()]


def test_cancel_deletes_partial_files(client, server_factory, tmp_path):
    """真正下载到一半时取消，分片工作目录要整个消失。"""
    login(client)

    payload = b"\0" * (8 * 1024 * 1024)
    srv = server_factory(payload, delay=0.06)     # 慢到足够在中途取消

    task = client.post("/api/tasks", json={"url": srv.url, "threads": 1}).json()
    task_id = task["id"]

    download_dir = Path(tmp_path) / "downloads"
    assert wait_until(lambda: cache_dirs(download_dir)), "没有产生缓存工作目录"
    # 分片必须在缓存目录里，而不是跟成品混在 downloads 根下
    assert not list(download_dir.glob("*.part*")), "分片不该出现在下载根目录"

    # save_path 在下载过程中就该有值（取消时靠它定位分片）
    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["save_path"], "下载过程中 save_path 必须已经有值"

    resp = client.post("/api/tasks/%d/cancel" % task_id)
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"

    # 取消是同步的：接口返回时缓存目录就该没了
    assert cache_dirs(download_dir) == [], "取消后缓存工作目录还在"
    assert not list(download_dir.glob("*.part*")), "取消后下载根目录仍有分片"


def test_cancel_does_not_touch_other_files(client, server_factory, tmp_path):
    """取消时只能删这个任务的东西，别的文件一个都不能动。"""
    login(client)

    download_dir = Path(tmp_path) / "downloads"
    download_dir.mkdir(parents=True, exist_ok=True)
    keep = download_dir / "important.txt"
    keep.write_text("别动我", encoding="utf-8")

    payload = b"\0" * (8 * 1024 * 1024)
    srv = server_factory(payload, delay=0.06)
    task_id = client.post("/api/tasks", json={"url": srv.url, "threads": 1}).json()["id"]

    assert wait_until(lambda: cache_dirs(download_dir))
    client.post("/api/tasks/%d/cancel" % task_id)

    assert keep.exists(), "无关文件被误删了"
    assert keep.read_text(encoding="utf-8") == "别动我"


def test_cancel_queued_task_is_harmless(client):
    """还没开始下的任务，取消时没有文件可删，也不能报错。"""
    login(client)

    task_id = client.post(
        "/api/tasks", json={"url": "http://example.invalid/none.bin"}).json()["id"]

    resp = client.post("/api/tasks/%d/cancel" % task_id)
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
