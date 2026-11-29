"""BT 引擎自检：本地起一个做种端，用我们的 BTSession 去下。

不依赖公网、不依赖 tracker / DHT —— 下载端直接 connect_peer 到做种端，
所以这个脚本可以离线跑，结果也是确定的。

用法：
    python scripts/bt_selftest.py
"""

import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import libtorrent as lt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engines.bt import BTSession, TorrentPathError, check_file_paths  # noqa: E402

SEED_PORT = 16881
LEECH_PORT = 16882


def make_payload(directory: Path, size=2 * 1024 * 1024):
    """造一个待分享的文件。"""
    data = os.urandom(size)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "payload.bin").write_bytes(data)
    return data


def build_torrent(content_dir: Path) -> bytes:
    files = lt.file_storage()
    lt.add_files(files, str(content_dir))
    creator = lt.create_torrent(files)
    lt.set_piece_hashes(creator, str(content_dir.parent))
    return lt.bencode(creator.generate())


def start_seeder(torrent_bytes: bytes, save_path: Path):
    """独立进程内的做种端（就是另一个 lt.session）。"""
    session = lt.session({
        "listen_interfaces": "127.0.0.1:%d" % SEED_PORT,
        "enable_dht": False,
        "enable_lsd": False,
        "enable_upnp": False,
        "enable_natpmp": False,
    })

    info = lt.torrent_info(lt.bdecode(torrent_bytes))
    params = lt.add_torrent_params()
    params.ti = info
    params.save_path = str(save_path)

    handle = session.add_torrent(params)
    handle.set_flags(lt.torrent_flags.seed_mode)

    # 等它校验完进入做种
    deadline = time.time() + 30
    while time.time() < deadline:
        if handle.status().is_seeding:
            return session, handle
        time.sleep(0.2)

    raise RuntimeError("做种端没有进入 seeding 状态")


def main():
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        print("%-40s %s %s" % (label, "OK" if cond else "FAIL", extra))
        if not cond:
            ok = False

    work = Path(tempfile.mkdtemp(prefix="nexload-bt-"))
    try:
        content = work / "share"
        data = make_payload(content)
        expected = hashlib.sha256(data).hexdigest()

        torrent_bytes = build_torrent(content)
        check("生成种子", len(torrent_bytes) > 50, "%d 字节" % len(torrent_bytes))

        seed_session, seed_handle = start_seeder(torrent_bytes, work)
        check("做种端就绪", seed_handle.status().is_seeding,
              "port %d" % SEED_PORT)

        # ---------------- 下载端：用我们自己的 BTSession ----------------
        download_dir = work / "out"
        download_dir.mkdir(parents=True, exist_ok=True)

        events = {"finished": False, "error": "", "progress": [], "meta": []}

        def on_progress(task_id, info):
            events["progress"].append(info)

        def on_finished(task_id, name):
            events["finished"] = True

        def on_error(task_id, message):
            events["error"] = message

        def on_meta(task_id, kind, payload):
            events["meta"].append((kind, payload))

        client = BTSession(
            on_progress=on_progress,
            on_finished=on_finished,
            on_error=on_error,
            on_meta=on_meta,
            port=LEECH_PORT,
            dht=False,
        )
        client.start(download_dir)

        try:
            client.add_torrent_file(1, torrent_bytes, str(download_dir))
            client.connect_peer(1, ("127.0.0.1", SEED_PORT))

            deadline = time.time() + 60
            got = None
            while time.time() < deadline:
                if events["finished"]:
                    break
                if events["error"]:
                    break
                time.sleep(0.2)

            check("没有报错", not events["error"], events["error"])
            check("收到完成事件", events["finished"])

            check("上报过进度", len(events["progress"]) > 0,
                  "%d 次" % len(events["progress"]))

            files_meta = [p for k, p in events["meta"] if k == "files"]
            check("上报过元数据", len(files_meta) > 0)
            check("文件列表已上报",
                  bool(files_meta) and files_meta[0]["files"],
                  str(files_meta[0]["files"]) if files_meta else "")

            # 种子里的路径是相对种子根目录的（这里是 share/payload.bin），
            # 所以不能假设文件就在下载目录顶层。
            if files_meta:
                rel = files_meta[0]["files"][0]
                target = download_dir / rel
            else:
                found = list(download_dir.rglob("payload.bin"))
                target = found[0] if found else download_dir / "payload.bin"

            check("文件下下来了", target.exists(),
                  "%d 字节" % (target.stat().st_size if target.exists() else 0))

            got = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
            check("内容校验一致", got == expected)
        finally:
            client.stop()
            try:
                seed_session.remove_torrent(seed_handle)
            except Exception:
                pass

        # ---------------- 路径安全 ----------------
        for bad in ("../evil.sh", "C:/Windows/system32/x.dll",
                    "/etc/passwd", "ok/../../evil"):
            try:
                check_file_paths([bad])
                check("拒绝危险路径 %r" % bad, False, "居然通过了")
            except TorrentPathError:
                check("拒绝危险路径 %r" % bad, True)

        check("正常多级路径放行",
              check_file_paths(["ubuntu/file.iso", "ubuntu/readme.txt"]) is True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    print("BT 自检通过" if ok else "BT 自检失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
