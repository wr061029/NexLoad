"""B 站任务接进任务系统之后的回归测试。

引擎本身（WBI 签名、选流、ffmpeg 命令）在 test_bili_engine.py 里，
这里只测"接进任务系统"这一层：

- 入口识别：bilibili.com / b23.tv / 裸 BV 号 都进 bili 协议
- 运行：解析 → 两条流 → 合并，任务名改成视频标题，进度落库
- 失败：没有 ffmpeg 时在动手前就说清楚（不能下完 20MB 才报）
- 清理：取消/删除要删掉 .bili/<标题>/ 里的临时流
- 展示：phase 能报出 probing / merging，文件管理里看不到 .bili

全部离线：引擎的 probe/download 都被替身接管。
"""

import os
import time

import pytest

PASSWORD = "password123"


def login(client):
    resp = client.post("/api/auth/login", json={"password": PASSWORD})
    assert resp.status_code == 200


def wait_status(client, task_id, wanted, timeout=10.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get("/api/tasks/%d" % task_id).json()
        if last["status"] in wanted:
            return last
        time.sleep(0.05)
    raise AssertionError("等待超时，最后状态=%s" % (last or {}).get("status"))


def fake_media():
    return {
        "title": "测试视频",
        "bvid": "BV1xx411c7mD",
        "page": 1,
        "page_count": 1,
        "quality": 80,
        "quality_name": "1080P",
        "codec": "AVC/H.264",
        "quality_capped": False,
        "video": {"url": "https://cdn.example/v.m4s"},
        "audio": {"url": "https://cdn.example/a.m4s"},
    }


@pytest.fixture
def bili_stub(monkeypatch, tmp_path):
    """把引擎换成离线替身，记录调用参数供断言。"""
    from app.engines import bili as bili_engine

    calls = {"probe": [], "download": []}

    def probe(text, page=1, qn=None, cookie="", session=None):
        calls["probe"].append({"text": text, "cookie": cookie})
        return fake_media()

    def download(media, dest_dir, on_progress=None, on_stage=None, log=None,
                 cancel_event=None, cookie="", ffmpeg=None, keep_parts=False,
                 retries=None, threads=1, on_workdir=None, on_target=None):
        calls["download"].append({
            "dest_dir": dest_dir, "ffmpeg": ffmpeg, "threads": threads,
        })

        work = os.path.join(dest_dir, ".bili", "测试视频")
        os.makedirs(work, exist_ok=True)
        if on_workdir:
            on_workdir(work)
        if on_stage:
            on_stage("视频")
        if on_progress:
            on_progress(600, 1000)
        if on_stage:
            on_stage("音频")
        if on_progress:
            on_progress(1000, 1000)
        if on_stage:
            on_stage("合并")

        out = os.path.join(dest_dir, "测试视频.mp4")
        if on_target:
            on_target(out)
        with open(out, "wb") as handle:
            handle.write(b"x" * 1000)
        return {"ok": True, "merged": True, "path": out, "bytes": 1000}

    monkeypatch.setattr(bili_engine, "probe", probe)
    monkeypatch.setattr(bili_engine, "download", download)
    monkeypatch.setattr(bili_engine, "find_ffmpeg", lambda explicit=None: "ffmpeg")

    return calls


def test_bili_url_creates_bili_task(client, bili_stub):
    login(client)
    resp = client.post(
        "/api/tasks",
        json={"url": "https://www.bilibili.com/video/BV1xx411c7mD"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["protocol"] == "bili"

    done = wait_status(client, body["id"], {"completed"})

    # 任务名从 BV 号换成视频标题，大小取合并后的产物
    assert done["name"] == "测试视频"
    assert done["downloaded"] == 1000
    assert done["save_path"].endswith("测试视频.mp4")
    assert os.path.exists(done["save_path"])
    # 引擎拿到的合并依赖是 find_ffmpeg 的结果，不是 None
    assert bili_stub["download"][0]["ffmpeg"] == "ffmpeg"


def test_bare_bv_number_is_accepted(client, bili_stub):
    login(client)
    resp = client.post("/api/tasks", json={"url": "BV1xx411c7mD"})
    assert resp.status_code == 201
    assert resp.json()["protocol"] == "bili"


def test_unknown_link_is_still_rejected(client):
    login(client)
    resp = client.post("/api/tasks", json={"url": "ftp://example.com/x.zip"})
    assert resp.status_code == 400
    assert "B 站" in resp.json()["detail"]


def test_lookalike_hosts_are_not_bili():
    """按主机名判断，不能"字符串里出现 bilibili.com 就算"。"""
    from app.engines import bili

    assert bili.looks_like("https://www.bilibili.com/video/BV1xx411c7mD")
    assert bili.looks_like("b23.tv/abcdef")
    assert bili.looks_like("BV1xx411c7mD")

    # 这两种以前会被误判成 B 站，报出来的错和用户想下的事完全无关
    assert not bili.looks_like("https://notbilibili.com/video/BV1xx411c7mD")
    assert not bili.looks_like("https://example.com/?ref=bilibili.com")


def test_missing_ffmpeg_fails_before_downloading(client, monkeypatch):
    """没有 ffmpeg 时不许先下 20MB —— 失败原因要在动手前给出来。"""
    from app.core import settings_store as store
    from app.engines import bili as bili_engine

    # 不自动重试：这条测的是"动手前就拒绝"，不是重试逻辑。
    # 测试里的调度器没有心跳线程，重试要靠 kick 链，容易和线程赛跑。
    store.put("retries", 0)

    probed = {"called": False}

    def probe(*args, **kwargs):
        probed["called"] = True
        return fake_media()

    monkeypatch.setattr(bili_engine, "find_ffmpeg", lambda explicit=None: None)
    monkeypatch.setattr(bili_engine, "probe", probe)

    login(client)
    body = client.post(
        "/api/tasks",
        json={"url": "https://www.bilibili.com/video/BV1xx411c7mD"},
    ).json()

    done = wait_status(client, body["id"], {"failed"})
    assert "ffmpeg" in done["error"]
    assert probed["called"] is False


def test_cleanup_removes_bili_workdir(client):
    """取消/删除时，临时流目录必须清掉（save_path 可能还是空的）。"""
    from app.core import settings_store as store
    from app.core.task_manager import manager
    from app.db import repository as repo

    root = store.get("download_dir")
    work = os.path.join(root, ".bili", "测试视频")
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "测试视频.video.m4s"), "wb") as handle:
        handle.write(b"v" * 64)

    task_id = repo.create_task("BV1xx411c7mD", protocol="bili", name="测试视频")
    manager._bili_work[task_id] = work

    task = repo.get_task(task_id)
    removed = manager._cleanup_artifacts(task_id, task)

    assert removed >= 1
    assert not os.path.exists(work)
    assert not os.path.exists(os.path.dirname(work))


def test_bili_workdir_is_hidden_from_file_manager(client):
    from app.core import settings_store as store

    root = store.get("download_dir")
    os.makedirs(os.path.join(root, ".bili", "x"), exist_ok=True)
    with open(os.path.join(root, "visible.mp4"), "wb") as handle:
        handle.write(b"x")

    login(client)
    listing = client.get("/api/files").json()
    names = [item["name"] for item in listing["items"]]

    assert "visible.mp4" in names
    assert ".bili" not in names