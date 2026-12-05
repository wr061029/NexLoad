"""B 站预览接口（/api/bili/probe）。

下载本身仍走 /api/tasks（见 test_bili_task.py），这里只测"下载前看一眼"：
能不能从整段分享文案里认出视频、返回的字段够不够界面画卡片、引擎报错时
是不是原样透传给用户。
"""

import pytest

PASSWORD = "password123"


def login(client):
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def preview_payload(**overrides):
    data = {
        "bvid": "BV1xx411c7mD",
        "aid": 80433022,
        "title": "【测试】一个视频",
        "author": "某个 UP",
        "cover": "https://i0.hdslb.com/bfs/archive/cover.jpg",
        "part_title": "",
        "page": 1,
        "page_count": 1,
        "duration": 212,
        "duration_text": "3:32",
        "quality": 80,
        "quality_name": "1080P",
        "codec": "AVC/H.264",
        "quality_capped": True,
        "video_size": 19_900_000,
        "audio_size": 5_200_000,
        "total_size": 25_100_000,
        "ffmpeg_ready": True,
        "collection": None,
    }
    data.update(overrides)
    return data


def sample_collection():
    return {
        "id": 7634437,
        "title": "某合集",
        "count": 2,
        "episodes": [
            {"bvid": "BV1xx411c7mD", "title": "第一集", "duration": 212},
            {"bvid": "BV1yy411c7mE", "title": "第二集", "duration": 65},
        ],
    }


def test_probe_returns_card_fields(client, monkeypatch):
    from app.engines import bili as bili_engine

    seen = {}

    def fake_preview(text, page=1, qn=None, cookie="", session=None):
        seen["text"] = text
        seen["page"] = page
        return preview_payload()

    monkeypatch.setattr(bili_engine, "preview", fake_preview)
    login(client)

    # 整段分享文案：标题 + 链接 + 中文文案，中间没有空格
    resp = client.post(
        "/api/bili/probe",
        json={"url": "【测试】一个视频 https://www.bilibili.com/video/BV1xx411c7mD 复制打开"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "【测试】一个视频"
    assert body["duration_text"] == "3:32"
    assert body["total_size"] == 25_100_000
    assert body["quality_capped"] is True
    # 临时直链不能回给界面：两小时就过期，存进页面只会误事
    assert "video" not in body and "audio" not in body
    # 文案里的链接被抠出来交给引擎，而不是把整段中文丢过去
    assert seen["text"] == "https://www.bilibili.com/video/BV1xx411c7mD"


def test_probe_rejects_non_bili_url(client):
    login(client)
    resp = client.post("/api/bili/probe", json={"url": "https://example.com/x.zip"})
    assert resp.status_code == 400
    assert "B 站" in resp.json()["detail"]


def test_probe_rejects_empty_input(client):
    login(client)
    assert client.post("/api/bili/probe", json={"url": "   "}).status_code == 400


def test_probe_passes_engine_error_through(client, monkeypatch):
    """引擎的报错是给人看的（番剧不支持 / 视频没了），不要换成"内部错误"。"""
    from app.engines import bili as bili_engine

    def boom(text, page=1, qn=None, cookie="", session=None):
        raise bili_engine.BiliError("这是番剧链接。番剧走 PGC 接口，本引擎没实现。")

    monkeypatch.setattr(bili_engine, "preview", boom)
    login(client)

    resp = client.post(
        "/api/bili/probe",
        json={"url": "https://www.bilibili.com/bangumi/play/ep123456"},
    )
    assert resp.status_code == 400
    assert "番剧" in resp.json()["detail"]


def test_probe_requires_login(client):
    resp = client.post("/api/bili/probe", json={"url": "BV1xx411c7mD"})
    assert resp.status_code == 401


@pytest.mark.parametrize(
    "text, expected",
    [
        ("BV1xx411c7mD", "BV1xx411c7mD"),
        ("【标题】 https://b23.tv/abcd 复制打开", "https://b23.tv/abcd"),
        ("看这个 av170001 笑死", "av170001"),
        ("https://www.bilibili.com/video/BV1xx411c7mD?p=2", "https://www.bilibili.com/video/BV1xx411c7mD?p=2"),
    ],
)
def test_extract_handles_share_text(text, expected):
    from app.engines import bili

    assert bili.extract(text) == expected


# ------------------------------------------------------------------ 合集

def test_probe_returns_collection_with_episode_durations(client, monkeypatch):
    from app.engines import bili as bili_engine

    monkeypatch.setattr(
        bili_engine, "preview",
        lambda *args, **kwargs: preview_payload(collection=sample_collection()),
    )
    login(client)

    body = client.post("/api/bili/probe", json={"url": "BV1xx411c7mD"}).json()

    assert body["collection"]["count"] == 2
    assert body["collection"]["episodes"][0]["title"] == "第一集"
    # 时长要变成人能读的 3:32，而不是把秒数丢给前端自己算
    assert body["collection"]["episodes"][0]["duration_text"] == "3:32"
    assert body["collection"]["episodes"][1]["duration_text"] == "1:05"


def test_batch_creates_one_task_per_episode(client):
    """一集一个任务：这样每集都能单独暂停/取消/重试。"""
    from app.core.task_manager import manager
    from app.db import repository as repo

    # 调度器摘掉：这里只验建任务，不要让工作线程真的去联网
    manager.attach_scheduler(None)
    login(client)

    resp = client.post("/api/bili/tasks", json={"items": [
        {"url": "BV1xx411c7mD", "title": "第一集"},
        {"url": "https://www.bilibili.com/video/BV1yy411c7mE", "title": "第二集"},
    ]})

    assert resp.status_code == 201
    body = resp.json()
    assert body["created"] == 2 and body["skipped"] == 0

    tasks = {t.name: t for t in repo.list_tasks()}
    assert set(tasks) == {"第一集", "第二集"}
    assert all(t.protocol == "bili" for t in tasks.values())
    assert all(t.status == "queued" for t in tasks.values())


def test_batch_skips_episodes_already_in_queue(client):
    from app.core.task_manager import manager

    manager.attach_scheduler(None)
    login(client)

    payload = {"items": [{"url": "BV1xx411c7mD", "title": "第一集"}]}
    assert client.post("/api/bili/tasks", json=payload).json()["created"] == 1

    again = client.post("/api/bili/tasks", json=payload).json()
    assert again["created"] == 0
    assert again["skipped"] == 1


def test_batch_skips_garbage_and_rejects_all_garbage(client):
    from app.core.task_manager import manager

    manager.attach_scheduler(None)
    login(client)

    mixed = client.post("/api/bili/tasks", json={"items": [
        {"url": "ftp://example.com/x.zip"},
        {"url": "BV1xx411c7mD", "title": "有效"},
    ]})
    assert mixed.status_code == 201
    assert mixed.json()["created"] == 1

    nothing = client.post("/api/bili/tasks", json={"items": [
        {"url": "ftp://example.com/x.zip"},
    ]})
    assert nothing.status_code == 400


def test_batch_has_an_upper_bound(client):
    login(client)
    items = [{"url": "BV%010d" % index} for index in range(201)]

    resp = client.post("/api/bili/tasks", json={"items": items})

    assert resp.status_code == 400
    assert "最多" in resp.json()["detail"]