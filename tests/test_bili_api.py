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
    }
    data.update(overrides)
    return data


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