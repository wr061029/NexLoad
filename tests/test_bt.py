"""BT 端到端测试：本地起做种端，走真实 HTTP 接口下载。

不依赖公网、不依赖 tracker / DHT —— 下载端把做种端直接当成一个 peer 连上，
所以结果确定、可以离线跑。

这条链路是 BT 集成里最容易"看着通其实没通"的地方：
种子上传、元数据解析、文件列表入库、状态流转、落盘校验，缺一环都下不出来。
"""

import hashlib
import os
import time
from pathlib import Path

import libtorrent as lt
import pytest

PASSWORD = "password123"
SEED_PORT = 16881


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


# ------------------------------------------------------------------ 做种端

@pytest.fixture(scope="module")
def seeder(tmp_path_factory):
    """起一个只做种的 libtorrent session，返回种子字节、info_hash 和校验值。"""
    work = tmp_path_factory.mktemp("seed")
    content = work / "share"
    content.mkdir(parents=True)

    payload = os.urandom(1024 * 1024)
    (content / "payload.bin").write_bytes(payload)

    files = lt.file_storage()
    lt.add_files(files, str(content))
    creator = lt.create_torrent(files)
    lt.set_piece_hashes(creator, str(content.parent))
    torrent_bytes = lt.bencode(creator.generate())

    info = lt.torrent_info(lt.bdecode(torrent_bytes))

    session = lt.session({
        "listen_interfaces": "127.0.0.1:%d" % SEED_PORT,
        "enable_dht": False,
        "enable_lsd": False,
        "enable_upnp": False,
        "enable_natpmp": False,
    })
    params = lt.add_torrent_params()
    params.ti = info
    params.save_path = str(work)
    handle = session.add_torrent(params)
    handle.set_flags(lt.torrent_flags.seed_mode)

    deadline = time.time() + 30
    while time.time() < deadline and not handle.status().is_seeding:
        time.sleep(0.2)
    assert handle.status().is_seeding, "做种端没起来"

    yield {
        "bytes": torrent_bytes,
        # 注意：libtorrent 2.x 的 .to_string() 返回的不是十六进制，用 str() 才是
        "info_hash": str(info.info_hash()),
        "name": info.name(),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "payload_size": len(payload),
    }

    try:
        session.remove_torrent(handle)
    except Exception:
        pass


def wait_task(client, task_id, wanted, timeout=90.0):
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = client.get("/api/tasks/%d" % task_id).json()
        if last.get("status") in wanted:
            return last
        time.sleep(0.2)
    raise AssertionError("等待 %s 超时，最后状态=%s 错误=%s"
                         % (wanted, last.get("status"), last.get("error")))


# ------------------------------------------------------------------ 用例

def test_upload_torrent_and_download(client, seeder, tmp_path):
    login(client)

    r = client.post("/api/tasks/torrent",
                    files={"file": ("test.torrent", seeder["bytes"],
                                    "application/x-bittorrent")})
    assert r.status_code == 201, r.text
    task = r.json()
    task_id = task["id"]

    assert task["protocol"] == "bt"
    assert task["file_count"] == 1
    assert task["total_size"] == seeder["payload_size"]

    # 让下载端连上做种端（测试专用钩子，线上靠 tracker / DHT）
    from app.core.task_manager import manager
    manager.bt().connect_peer(task_id, ("127.0.0.1", SEED_PORT))

    done = wait_task(client, task_id, {"completed", "failed"})
    assert done["status"] == "completed", done.get("error")

    # 种子里的路径是 share/payload.bin，落盘要按这个层级
    target = Path(tmp_path) / "downloads" / seeder["name"] / "payload.bin"
    assert target.exists(), "文件没落盘：%s" % target
    assert hashlib.sha256(target.read_bytes()).hexdigest() == seeder["sha256"]


def test_magnet_metadata_timeout_fails(client):
    """magnet 一直拿不到元数据要判失败，不能让用户对着 0% 干等。

    真实超时是 10 分钟，这里把它设成 0 秒来验证这条路径。
    """
    from app.core import settings_store as store
    from app.core.task_manager import manager

    # 超时是建 session 时读的，所以要先把旧 session 停掉让新配置生效
    manager.stop_bt()
    store.put("bt_metadata_timeout", 0)

    login(client)
    # 一个没人做种的 info_hash：永远拿不到元数据
    magnet = "magnet:?xt=urn:btih:%s&dn=nobody" % ("d" * 40)
    r = client.post("/api/tasks", json={"url": magnet})
    assert r.status_code == 201
    task_id = r.json()["id"]

    done = wait_task(client, task_id, {"failed", "cancelled"}, timeout=40)
    assert done["status"] == "failed"
    assert "元数据" in done["error"]


def test_magnet_timeout_removes_torrent_from_session(client):
    """元数据超时后必须把种子从 libtorrent 里摘掉，不能留僵尸。

    只 pop 簿记（改动前的写法）有三层后果：
      1. 种子留在 session 里，永久占 connections_limit、一直 announce；
      2. 上层超时回调再调 remove() 时已经查不到 handle，摘不掉；
      3. 用户点重试 → 同一 info_hash 重复添加 → 报错，
         等于这个磁力链在本进程内被判死刑。
    """
    from app.core import settings_store as store
    from app.core.task_manager import manager

    manager.stop_bt()
    store.put("bt_metadata_timeout", 0)

    login(client)
    info_hash = "e" * 40
    r = client.post("/api/tasks", json={
        "url": "magnet:?xt=urn:btih:%s&dn=zombie" % info_hash})
    assert r.status_code == 201
    task_id = r.json()["id"]

    done = wait_task(client, task_id, {"failed", "cancelled"}, timeout=40)
    assert done["status"] == "failed"

    engine = manager.bt()
    assert engine.is_known(task_id) is False, "超时后任务仍然挂在 libtorrent 上"
    assert engine.session.get_torrents() == [], "超时后种子留在了 session 里（僵尸）"
def test_magnet_uses_display_name_and_stores_info_hash(client):
    """磁力任务要存 info_hash（去重/诊断用），名字取 dn= 而不是整条链接。"""
    login(client)
    info_hash = "a" * 40
    magnet = "magnet:?xt=urn:btih:%s&dn=Some%%20Name" % info_hash

    r = client.post("/api/tasks", json={"url": magnet})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["info_hash"] == info_hash
    assert task["name"] == "Some Name"

    client.post("/api/tasks/%d/cancel" % task["id"])


def test_default_trackers_are_injected():
    """裸磁力（没有 tr=）要补上默认 tracker，否则只能靠 DHT。"""
    from app.engines.bt import apply_default_trackers

    params = lt.parse_magnet_uri("magnet:?xt=urn:btih:%s" % ("b" * 40))
    assert apply_default_trackers(params, ["udp://x:1/announce"]) is True
    assert params.trackers == ["udp://x:1/announce"]


def test_existing_trackers_are_not_overwritten():
    from app.engines.bt import apply_default_trackers

    params = lt.parse_magnet_uri(
        "magnet:?xt=urn:btih:%s&tr=udp%%3A%%2F%%2Forig.example%%3A1" % ("c" * 40))
    assert params.trackers, "构造的 magnet 应该自带 tracker"
    assert apply_default_trackers(params, ["udp://new.example:1/announce"]) is False
    assert all("orig.example" in t for t in params.trackers)


def test_bt_stats_are_persisted(client, seeder):
    """peer / 种子数要真的写进库。

    不在这里断言"观察到了真实 peer"—— 本地 1MB 瞬间下完，那种断言是跟
    时序赛跑，只会变成 flaky。落库逻辑用注入数据测，真实下载由
    test_upload_torrent_and_download 保证。
    """
    login(client)
    r = client.post("/api/tasks/torrent",
                    files={"file": ("t.torrent", seeder["bytes"],
                                    "application/x-bittorrent")})
    task_id = r.json()["id"]

    from app.core.task_manager import manager
    manager._bt_progress(task_id, {
        "phase": "downloading",
        "downloaded": 4096,
        "total": seeder["payload_size"],
        "peers": 3,
        "seeds": 2,
        "upload_rate": 0,
        "name": seeder["name"],
    })

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["peers"] == 3
    assert detail["seeds"] == 2
    assert detail["downloaded"] == 4096

    client.post("/api/tasks/%d/cancel" % task_id)


def test_magnet_gets_metadata(client, seeder):
    """磁力链接：没有元数据时先挂着，连上 peer 后拿到元数据并落库。"""
    login(client)
    magnet = "magnet:?xt=urn:btih:%s&dn=%s" % (
        seeder["info_hash"], seeder["name"])

    r = client.post("/api/tasks", json={"url": magnet})
    assert r.status_code == 201, r.text
    task_id = r.json()["id"]
    assert r.json()["protocol"] == "bt"

    from app.core.task_manager import manager
    manager.bt().connect_peer(task_id, ("127.0.0.1", SEED_PORT))

    # 元数据到达后 file_count 会从 0 变成 1
    deadline = time.time() + 30
    file_count = 0
    while time.time() < deadline:
        file_count = client.get("/api/tasks/%d" % task_id).json()["file_count"]
        if file_count:
            break
        time.sleep(0.3)

    assert file_count == 1, "磁力链接没拿到元数据"
    client.post("/api/tasks/%d/cancel" % task_id)


def test_pause_and_resume_bt(client, seeder):
    login(client)
    r = client.post("/api/tasks/torrent",
                    files={"file": ("p.torrent", seeder["bytes"],
                                    "application/x-bittorrent")})
    task_id = r.json()["id"]

    from app.core.task_manager import manager
    manager.bt().connect_peer(task_id, ("127.0.0.1", SEED_PORT))
    wait_task(client, task_id, {"downloading"})

    paused = client.post("/api/tasks/%d/pause" % task_id)
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    resumed = client.post("/api/tasks/%d/resume" % task_id)
    assert resumed.status_code == 200
    assert resumed.json()["status"] in ("queued", "downloading")

    client.post("/api/tasks/%d/cancel" % task_id)


def test_rejects_invalid_torrent(client):
    login(client)
    r = client.post("/api/tasks/torrent",
                    files={"file": ("bad.torrent", b"not a torrent",
                                    "application/x-bittorrent")})
    assert r.status_code == 400


def test_rejects_bad_magnet(client):
    login(client)
    r = client.post("/api/tasks", json={"url": "magnet:?xt=urn:btih:zzzz"})
    assert r.status_code == 400


def test_finished_task_leaves_session_when_not_seeding(client, seeder):
    """默认不做种：下完要把种子从 session 里摘掉，停止继续上传。"""
    login(client)
    r = client.post("/api/tasks/torrent",
                    files={"file": ("c.torrent", seeder["bytes"],
                                    "application/x-bittorrent")})
    task_id = r.json()["id"]

    from app.core.task_manager import manager
    manager.bt().connect_peer(task_id, ("127.0.0.1", SEED_PORT))
    done = wait_task(client, task_id, {"completed", "failed"})
    assert done["status"] == "completed"

    time.sleep(1.0)
    assert not manager.bt().is_known(task_id), "完成后种子还留在 session 里"
