"""B 站引擎的测试。

全部离线：API 用 monkeypatch 的假 JSON，流用本地临时 HTTP 服务器。
真接口验证是手动跑过的（见提交说明），不放进来 —— 单元测试不该依赖
"B 站今天没改接口"。
"""

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import app.engines.bili as bili


# --------------------------------------------------------------------- 测试设施

class _StreamServer:
    """提供一条流的假 CDN，记录收到的请求头（用来验证没把 Cookie 发出去）。"""

    def __init__(self, payload):
        records = self.records = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                records.append((self.path, dict(self.headers)))
                total = len(payload)
                rng = self.headers.get("Range")
                if not rng:
                    self.send_response(200)
                    self.send_header("Content-Length", str(total))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                _, _, spec = rng.partition("=")
                left, _, right = spec.partition("-")
                start = int(left or 0)
                end = min(int(right) if right else total - 1, total - 1)
                if start >= total:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                piece = payload[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Range",
                                 "bytes %d-%d/%d" % (start, end, total))
                self.send_header("Content-Length", str(len(piece)))
                self.end_headers()
                self.wfile.write(piece)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/stream.m4s" % self.port

    def stop(self):
        self.httpd.shutdown()


@pytest.fixture
def streams():
    servers = []

    def make(payload):
        server = _StreamServer(payload)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.stop()


def _media(video_url, audio_url, **overrides):
    media = {
        "bvid": "BV1GJ411x7h7",
        "aid": 80433022,
        "cid": 137649199,
        "title": "测试视频",
        "page": 1,
        "page_count": 1,
        "duration": 213,
        "quality": 32,
        "quality_name": "480P",
        "video": {"url": video_url, "backups": [], "width": 852, "height": 480},
        "audio": {"url": audio_url, "quality": 30280, "bandwidth": 203000},
    }
    media.update(overrides)
    return media


# --------------------------------------------------------------------- 输入解析

@pytest.mark.parametrize("text, bvid, aid, page", [
    ("BV1GJ411x7h7", "BV1GJ411x7h7", None, 1),
    ("https://www.bilibili.com/video/BV1GJ411x7h7", "BV1GJ411x7h7", None, 1),
    ("https://www.bilibili.com/video/BV1GJ411x7h7/?p=3&t=10", "BV1GJ411x7h7", None, 3),
    ("av80433022", None, 80433022, 1),
    ("https://www.bilibili.com/video/av80433022", None, 80433022, 1),
])
def test_parse_input(text, bvid, aid, page):
    parsed = bili.parse_input(text)
    assert parsed["bvid"] == bvid
    assert parsed["aid"] == aid
    assert parsed["page"] == page


def test_parse_input_rejects_bangumi():
    with pytest.raises(bili.BiliError) as excinfo:
        bili.parse_input("https://www.bilibili.com/bangumi/play/ep123456")
    assert "番剧" in str(excinfo.value)


def test_parse_input_rejects_garbage():
    with pytest.raises(bili.BiliError):
        bili.parse_input("随便写点什么")


# --------------------------------------------------------------------- WBI 签名

def test_mixin_key_follows_the_reorder_table(monkeypatch):
    """mixinKey = (img_key + sub_key) 按表重排后取前 32 位。"""
    img_key = "7cd084941338484aae1ad9425b84077c"
    sub_key = "4932caff0ff746eab6f01bf08b70ac45"

    monkeypatch.setattr(bili, "_api_json", lambda *a, **k: {
        "code": 0,
        "data": {"wbi_img": {
            "img_url": "https://i0.hdslb.com/bfs/wbi/%s.png" % img_key,
            "sub_url": "https://i0.hdslb.com/bfs/wbi/%s.png" % sub_key,
        }},
    })

    expected = "".join((img_key + sub_key)[i] for i in bili.MIXIN_TAB)[:32]
    signer = bili.WbiSigner()
    assert signer.key() == expected
    assert len(expected) == 32


def test_sign_is_stable_within_the_same_second(monkeypatch):
    monkeypatch.setattr(bili.time, "time", lambda: 1_700_000_000.5)

    signer = bili.WbiSigner()
    signer._key = "k" * 32
    signer._stamp = 1_700_000_000.0

    first = signer.sign({"aid": 80433022, "cid": 137649199})
    second = signer.sign({"aid": 80433022, "cid": 137649199})

    assert "wts=1700000000" in first
    assert "w_rid=" in first
    assert first == second, "同参数同一秒必须得到同一个签名"


def test_sign_strips_characters_that_break_the_encoding(monkeypatch):
    """! ' ( ) * 这几个字符 urlencode 后与 B 站口径不一致，必须先剔掉。"""
    monkeypatch.setattr(bili.time, "time", lambda: 1_700_000_000.5)

    signer = bili.WbiSigner()
    signer._key = "k" * 32
    signer._stamp = 1_700_000_000.0

    query = signer.sign({"keyword": "a!b'c(d)e*f"})
    assert "keyword=abcdef" in query


def test_nav_without_wbi_img_raises(monkeypatch):
    monkeypatch.setattr(bili, "_api_json",
                        lambda *a, **k: {"code": -101, "message": "账号未登录", "data": {}})
    with pytest.raises(bili.BiliError) as excinfo:
        bili.WbiSigner().key()
    assert "wbi_img" in str(excinfo.value)


# --------------------------------------------------------------------- 选流

def _dash(videos, audios=()):
    return {"video": list(videos), "audio": list(audios)}


def test_pick_streams_takes_highest_quality():
    dash = _dash([
        {"id": 32, "codecid": 7, "baseUrl": "http://x/480.mp4"},
        {"id": 80, "codecid": 12, "baseUrl": "http://x/1080-hevc.mp4"},
        {"id": 64, "codecid": 7, "baseUrl": "http://x/720.mp4"},
    ])
    video, audio = bili.pick_streams(dash)
    assert video["id"] == 80
    assert audio is None


def test_pick_streams_prefers_avc_at_the_same_quality():
    """同画质优先 AVC：播放器兼容性最好。"""
    dash = _dash([
        {"id": 80, "codecid": 12, "baseUrl": "http://x/a.mp4"},
        {"id": 80, "codecid": 7, "baseUrl": "http://x/b.mp4"},
    ])
    video, _ = bili.pick_streams(dash)
    assert video["codecid"] == 7


def test_pick_streams_takes_best_audio():
    dash = _dash(
        [{"id": 32, "codecid": 7, "baseUrl": "http://x/v.mp4"}],
        [
            {"id": 30216, "baseUrl": "http://x/64k.m4s"},
            {"id": 30280, "baseUrl": "http://x/192k.m4s"},
            {"id": 30232, "baseUrl": "http://x/132k.m4s"},
        ],
    )
    _, audio = bili.pick_streams(dash)
    assert audio["id"] == 30280


def test_pick_streams_ignores_entries_without_url():
    dash = _dash([
        {"id": 80, "codecid": 7, "baseUrl": ""},
        {"id": 32, "codecid": 7, "baseUrl": "http://x/480.mp4"},
    ])
    video, _ = bili.pick_streams(dash)
    assert video["id"] == 32


def test_pick_streams_raises_when_no_video():
    with pytest.raises(bili.BiliError) as excinfo:
        bili.pick_streams(_dash([]))
    assert "没有视频流" in str(excinfo.value)


# --------------------------------------------------------------------- 解析页面

def _patch_api(monkeypatch, playurl_payload, seen=None):
    view = {
        "bvid": "BV1GJ411x7h7", "aid": 80433022, "title": " 标题 ",
        "duration": 213,
        "pages": [{"cid": 111, "part": "P1"}, {"cid": 222, "part": "P2"}],
    }
    nav = {"code": 0, "data": {"wbi_img": {
        "img_url": "https://i0.hdslb.com/bfs/wbi/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.png",
        "sub_url": "https://i0.hdslb.com/bfs/wbi/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.png",
    }}}

    def fake(url, params=None, cookie="", session=None):
        if "web-interface/nav" in url:
            if seen is not None:
                seen["nav"] = cookie
            return nav
        if "web-interface/view" in url:
            if seen is not None:
                seen["view"] = cookie
            return {"code": 0, "data": view}
        if "playurl" in url:
            if seen is not None:
                seen["playurl"] = cookie
            return playurl_payload
        raise AssertionError("意外的请求：%s" % url)

    monkeypatch.setattr(bili, "_api_json", fake)


def _playurl_ok():
    return {"code": 0, "data": {"dash": _dash(
        [{"id": 32, "codecid": 7, "baseUrl": "http://cdn/v.m4s",
          "width": 852, "height": 480, "bandwidth": 800000}],
        [{"id": 30280, "baseUrl": "http://cdn/a.m4s", "bandwidth": 203000}],
    )}}


def test_probe_maps_fields(monkeypatch):
    _patch_api(monkeypatch, _playurl_ok())

    info = bili.probe("https://www.bilibili.com/video/BV1GJ411x7h7/?p=2")
    assert info["title"] == "标题"
    assert info["aid"] == 80433022
    assert info["cid"] == 222            # 取第 2 个分P
    assert info["page"] == 2
    assert info["page_count"] == 2
    assert info["quality"] == 32
    assert info["quality_name"] == "480P"
    assert info["video"]["url"] == "http://cdn/v.m4s"
    assert info["audio"]["url"] == "http://cdn/a.m4s"
    assert info["audio"]["quality"] == 30280


def test_probe_marks_quality_capped(monkeypatch):
    """请求 8K 只给 480P 时要标出来，别让人以为代码选错了档。"""
    _patch_api(monkeypatch, _playurl_ok())

    info = bili.probe("BV1GJ411x7h7", qn=127)
    assert info["quality"] == 32
    assert info["quality_capped"] is True


def test_probe_sends_cookie_to_playurl(monkeypatch):
    """playurl 是按 Cookie 判身份的，签名（w_rid）只防篡改、不代表你是谁。

    这条回归盯的是「明明登录了，解析出来还是 480P」：请求没带 Cookie 时
    B 站就按匿名发 480P，qn 写多少都没用。
    """
    seen = {}
    _patch_api(monkeypatch, _playurl_ok(), seen=seen)

    bili.probe("BV1GJ411x7h7", qn=80, cookie="SESSDATA=secret; bili_jct=token")

    assert seen["view"] == "SESSDATA=secret; bili_jct=token"
    assert seen["playurl"] == "SESSDATA=secret; bili_jct=token"


def test_probe_surfaces_login_hint(monkeypatch):
    _patch_api(monkeypatch, {"code": -101, "message": "账号未登录"})

    with pytest.raises(bili.BiliError) as excinfo:
        bili.probe("BV1GJ411x7h7", qn=120)
    message = str(excinfo.value)
    assert "-101" in message and "登录" in message


def test_probe_rejects_flv_only_video(monkeypatch):
    _patch_api(monkeypatch, {"code": 0, "data": {"durl": [{"url": "http://x"}]}})

    with pytest.raises(bili.BiliError) as excinfo:
        bili.probe("BV1GJ411x7h7")
    assert "DASH" in str(excinfo.value)


def test_probe_rejects_page_out_of_range(monkeypatch):
    _patch_api(monkeypatch, _playurl_ok())

    with pytest.raises(bili.BiliError) as excinfo:
        bili.probe("BV1GJ411x7h7", page=9)
    assert "分P" in str(excinfo.value)


# --------------------------------------------------------------------- 下载

def test_download_without_ffmpeg_keeps_both_streams(tmp_path, streams, monkeypatch):
    """没有 ffmpeg 不算失败：两条流下好、给出可粘贴的合并命令。"""
    video = streams(b"V" * (256 * 1024))
    audio = streams(b"A" * (64 * 1024))

    # 不能靠"这台机器刚好没装 ffmpeg"：开发机 .tools/ 里放一个，
    # 这个用例就会自己坏掉。显式钉死找不到。
    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: None)

    result = bili.download(_media(video.url, audio.url), str(tmp_path),
                           ffmpeg=None)

    assert result["ok"] is False
    assert result["merged"] is False
    assert result["reason"] == "ffmpeg-missing"
    assert result["path"] is None
    assert os_size(result["video"]) == 256 * 1024
    assert os_size(result["audio"]) == 64 * 1024
    assert result["command"].startswith("ffmpeg -i ")
    assert result["bytes"] == 320 * 1024


def test_download_merges_and_cleans_up(tmp_path, streams, monkeypatch):
    video = streams(b"V" * (128 * 1024))
    audio = streams(b"A" * (32 * 1024))

    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = args
        # 假装合并：把第一个输入复制成输出
        with open(args[-1], "wb") as out:
            with open(args[args.index("-i") + 1], "rb") as src:
                out.write(src.read())

        class Done:
            returncode = 0
            stderr = ""
        return Done()

    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: "ffmpeg")
    monkeypatch.setattr(bili.subprocess, "run", fake_run)

    result = bili.download(_media(video.url, audio.url), str(tmp_path))

    assert result["ok"] is True
    assert result["merged"] is True
    assert result["path"].endswith(".mp4")
    assert os_size(result["path"]) == 128 * 1024

    # -c copy + faststart，且两个输入都进去了
    joined = " ".join(calls["args"])
    assert "-c copy" in joined
    assert "+faststart" in joined
    assert joined.count("-i ") == 2

    # 分轨清掉，工作目录也不留
    assert not os.path.exists(result["video"] or "")
    assert not (tmp_path / bili.WORK_DIRNAME).exists()


def test_download_never_sends_cookie_to_cdn(tmp_path, streams, monkeypatch):
    """Cookie 只发给 API，不发给 CDN —— SESSDATA 没必要暴露给边缘节点。"""
    video = streams(b"V" * (40 * 1024))
    audio = streams(b"A" * (16 * 1024))

    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: None)
    bili.download(_media(video.url, audio.url), str(tmp_path),
                  cookie="SESSDATA=secret")

    for server in (video, audio):
        for _path, headers in server.records:
            assert "Cookie" not in headers, "Cookie 被发到 CDN 了"


def test_download_progress_reaches_the_total(tmp_path, streams, monkeypatch):
    video = streams(b"V" * (200 * 1024))
    audio = streams(b"A" * (48 * 1024))

    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: None)

    points = []
    stages = []
    bili.download(_media(video.url, audio.url), str(tmp_path),
                  on_progress=lambda done, total: points.append((done, total)),
                  on_stage=stages.append)

    assert stages[:2] == ["视频", "音频"]
    assert all(total == 248 * 1024 for _done, total in points)
    dones = [done for done, _total in points]
    assert dones == sorted(dones), "进度不能倒退"
    assert dones[-1] == 248 * 1024


def test_download_keeps_parts_when_asked(tmp_path, streams, monkeypatch):
    video = streams(b"V" * (32 * 1024))
    audio = streams(b"A" * (8 * 1024))

    def fake_run(args, **kwargs):
        open(args[-1], "wb").write(b"merged")

        class Done:
            returncode = 0
            stderr = ""
        return Done()

    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: "ffmpeg")
    monkeypatch.setattr(bili.subprocess, "run", fake_run)

    result = bili.download(_media(video.url, audio.url), str(tmp_path),
                           keep_parts=True)

    assert result["video"] and os_size(result["video"]) == 32 * 1024
    assert result["audio"] and os_size(result["audio"]) == 8 * 1024


def test_download_reports_ffmpeg_failure(tmp_path, streams, monkeypatch):
    video = streams(b"V" * (16 * 1024))
    audio = streams(b"A" * (4 * 1024))

    def fake_run(args, **kwargs):
        class Failed:
            returncode = 1
            stderr = "Unknown encoder 'copy'"
        return Failed()

    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: "ffmpeg")
    monkeypatch.setattr(bili.subprocess, "run", fake_run)

    with pytest.raises(bili.BiliError) as excinfo:
        bili.download(_media(video.url, audio.url), str(tmp_path))
    assert "ffmpeg 合并失败" in str(excinfo.value)


def test_download_names_parts_with_page_suffix(tmp_path, streams, monkeypatch):
    video = streams(b"V" * (8 * 1024))
    audio = streams(b"A" * (4 * 1024))
    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: None)

    media = _media(video.url, audio.url, page=2, page_count=3)
    first = bili.download(media, str(tmp_path))
    second = bili.download(media, str(tmp_path))

    # 多分P的视频要把 P 号带进文件名，否则 P1/P2 的分轨会互相覆盖
    assert first["video"].endswith("-P2.video.m4s")
    # 同一个分P重下时复用同一份工作目录（续传语义），不会多出第三份
    assert second["video"].endswith("-P2.video.m4s")


def test_cancel_before_merge_is_reported(tmp_path, streams, monkeypatch):
    video = streams(b"V" * (8 * 1024))
    audio = streams(b"A" * (4 * 1024))
    monkeypatch.setattr(bili, "find_ffmpeg", lambda explicit=None: "ffmpeg")

    cancel = threading.Event()
    cancel.set()

    with pytest.raises(Exception):
        bili.download(_media(video.url, audio.url), str(tmp_path),
                      cancel_event=cancel)


# --------------------------------------------------------------------- 杂项

def test_safe_name_strips_dangerous_characters():
    assert bili.safe_name('a/b\\c:d*e?f"g<h>i|j') == "a_b_c_d_e_f_g_h_i_j"
    assert bili.safe_name("   ") == "video"
    assert len(bili.safe_name("x" * 500)) == 120


def test_unique_path_appends_counter(tmp_path):
    target = tmp_path / "片子.mp4"
    target.write_bytes(b"x")
    second = bili._unique_path(str(target))
    assert second.endswith("片子 (2).mp4")


def test_cdn_headers_carry_referer_but_no_cookie():
    headers = bili.cdn_headers()
    assert headers["Referer"] == "https://www.bilibili.com/"
    assert "Cookie" not in headers


def os_size(path):
    return os.path.getsize(path) if path else 0


# --------------------------------------------------------------------- 合集

def test_collection_parsed_from_ugc_season():
    """合集信息在 view 的 ugc_season 里，一集一条，时长在 arc 里。"""
    view = {
        "ugc_season": {
            "id": 7634437,
            "title": "某合集",
            "sections": [
                {
                    "episodes": [
                        {"bvid": "BV1xx411c7mD", "title": "第一集",
                         "arc": {"duration": 212}},
                        # 没有 title、时长在 page 里，也要能取到
                        {"bvid": "BV1yy411c7mE",
                         "arc": {"title": "第二集"},
                         "page": {"duration": 65}},
                        # 没有 bvid 的条目直接跳过，别塞进空任务
                        {"title": "坏数据"},
                    ]
                }
            ],
        }
    }

    collection = bili._collection_of(view)

    assert collection["id"] == 7634437
    assert collection["title"] == "某合集"
    assert collection["count"] == 2
    assert collection["episodes"][0] == {
        "bvid": "BV1xx411c7mD", "title": "第一集", "duration": 212,
    }
    assert collection["episodes"][1]["title"] == "第二集"
    assert collection["episodes"][1]["duration"] == 65


def test_solo_video_has_no_collection():
    assert bili._collection_of({}) is None
    assert bili._collection_of({"ugc_season": None}) is None
    assert bili._collection_of({"ugc_season": {"id": 1, "sections": []}}) is None