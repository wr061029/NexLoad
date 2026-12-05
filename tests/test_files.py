"""文件管理接口的测试。

重点是**路径安全**：这个接口直接接文件系统，校验写松一点就是
任意文件读取/删除。所以越界、符号链接、父目录跳转都要测。
"""

import os
import subprocess
from pathlib import Path

import pytest

PASSWORD = "password123"


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def make_files(tmp_path, *names):
    root = Path(tmp_path) / "downloads"
    root.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 100)
    return root


# ---------------------------------------------------------------- 列表

def test_requires_login(client):
    assert client.get("/api/files").status_code == 401


def test_lists_files_and_dirs(client, tmp_path):
    root = make_files(tmp_path, "a.iso", "b.zip", "movie/c.mkv")
    login(client)

    data = client.get("/api/files").json()
    names = [item["name"] for item in data["items"]]

    assert "a.iso" in names and "b.zip" in names and "movie" in names
    # 目录排在前面
    assert names[0] == "movie"
    movie = next(i for i in data["items"] if i["name"] == "movie")
    assert movie["is_dir"] is True
    assert movie["size"] == 0

    file_item = next(i for i in data["items"] if i["name"] == "a.iso")
    assert file_item["size"] == 100
    assert file_item["mtime"] > 0


def test_temp_merge_files_are_hidden(client, tmp_path):
    """合并/上传中的 <目标>.merging、<目标>.uploading 不是用户文件，别列出来。

    它们是任务运行时的中间文件，合并成功后会被改名成正式文件；
    显示出来只会让人以为"下载的文件名多了个后缀"。
    """
    make_files(tmp_path, "a.iso", "a.iso.merging", "b.bin.uploading", "keep.txt")
    login(client)

    names = [item["name"] for item in client.get("/api/files").json()["items"]]

    assert "a.iso" in names
    assert "keep.txt" in names
    assert "a.iso.merging" not in names
    assert "b.bin.uploading" not in names


def test_root_path_is_empty_string(client, tmp_path):
    """根目录的 path 必须是空字符串：前端靠它判断"在不在根"，
    返回 "." 会让面包屑多出一级、上一级按钮也可用。"""
    make_files(tmp_path, "a.iso")
    login(client)

    data = client.get("/api/files").json()
    assert data["path"] == ""
    assert data["items"][0]["path"] == "a.iso"


def test_lists_subdir(client, tmp_path):
    make_files(tmp_path, "movie/c.mkv")
    login(client)

    data = client.get("/api/files", params={"path": "movie"}).json()
    assert [i["name"] for i in data["items"]] == ["c.mkv"]
    assert data["items"][0]["path"] == "movie/c.mkv"


def test_cache_dir_is_hidden_but_counted(client, tmp_path):
    root = make_files(tmp_path, "a.iso")
    cache = root / ".cache" / "a.iso-1234abcd"
    cache.mkdir(parents=True)
    (cache / "part0000").write_bytes(b"y" * 500)

    login(client)
    data = client.get("/api/files").json()

    assert ".cache" not in [i["name"] for i in data["items"]]
    assert data["cache"]["size"] == 500
    assert data["cache"]["files"] == 1


# ---------------------------------------------------------------- 路径安全

def test_rejects_parent_traversal(client, tmp_path):
    make_files(tmp_path, "a.iso")
    login(client)

    for bad in ("../secret.txt", "../../windows/win.ini", "movie/../../../etc/passwd"):
        r = client.get("/api/files", params={"path": bad})
        assert r.status_code == 400, bad


def test_rejects_absolute_path(client, tmp_path):
    make_files(tmp_path, "a.iso")
    login(client)

    for bad in ("C:/Windows/win.ini", "/etc/passwd"):
        r = client.get("/api/files", params={"path": bad})
        assert r.status_code == 400, bad


def test_rejects_delete_outside_root(client, tmp_path):
    make_files(tmp_path, "a.iso")
    outside = Path(tmp_path) / "keep.txt"
    outside.write_text("别删我", encoding="utf-8")

    login(client)
    r = client.delete("/api/files", params={"path": "../keep.txt"})
    assert r.status_code == 400
    assert outside.exists()


# ---------------------------------------------------------------- 删除

def test_delete_file(client, tmp_path):
    root = make_files(tmp_path, "a.iso", "b.iso")
    login(client)

    r = client.delete("/api/files", params={"path": "a.iso"})
    assert r.status_code == 200
    assert not (root / "a.iso").exists()
    assert (root / "b.iso").exists()


def test_delete_non_empty_dir_requires_recursive(client, tmp_path):
    root = make_files(tmp_path, "movie/c.mkv")
    login(client)

    r = client.delete("/api/files", params={"path": "movie"})
    assert r.status_code == 400
    assert (root / "movie" / "c.mkv").exists()

    r = client.delete("/api/files", params={"path": "movie", "recursive": True})
    assert r.status_code == 200
    assert not (root / "movie").exists()


def test_cannot_delete_root(client, tmp_path):
    make_files(tmp_path, "a.iso")
    login(client)
    assert client.delete("/api/files", params={"path": ""}).status_code == 400


# ---------------------------------------------------------------- 下载到本机

def test_raw_download(client, tmp_path):
    root = make_files(tmp_path, "a.iso")
    (root / "a.iso").write_bytes(b"hello")

    login(client)
    r = client.get("/api/files/raw", params={"path": "a.iso"})
    assert r.status_code == 200
    assert r.content == b"hello"


def test_raw_download_missing(client, tmp_path):
    make_files(tmp_path, "a.iso")
    login(client)
    assert client.get("/api/files/raw", params={"path": "nope.bin"}).status_code == 404


# ---------------------------------------------------------------- 清理缓存

def _work_dir(root: Path, filename: str):
    """按引擎的规则算出某个下载目标的工作目录。"""
    from app.engines.http import work_dir_for

    return Path(work_dir_for(str(root / ".cache"), filename))


def test_clean_cache_removes_orphans(client, tmp_path):
    root = make_files(tmp_path, "a.iso")
    cache = root / ".cache" / "x-11112222"
    cache.mkdir(parents=True)
    (cache / "part0000").write_bytes(b"z" * 256)

    login(client)
    r = client.post("/api/files/cache/clean")
    assert r.status_code == 200
    assert r.json()["removed"]["files"] == 1
    assert not (root / ".cache").exists()
    assert (root / "a.iso").exists()


def test_clean_cache_never_touches_inflight_archive(client, tmp_path):
    """正在传输的临时 ZIP 不能被清掉 —— 那会让打包下载中途断掉。"""
    root = make_files(tmp_path, "a.iso")
    archive = root / ".cache" / "archive"
    archive.mkdir(parents=True)
    inflight = archive / "inflight.zip"
    inflight.write_bytes(b"PK" + b"\x00" * 128)

    login(client)
    r = client.post("/api/files/cache/clean")
    assert r.status_code == 200
    assert inflight.exists(), "正在传输的压缩包被删了"
    assert inflight.read_bytes().startswith(b"PK")


def test_clean_cache_keeps_paused_task_parts(client, tmp_path):
    """暂停中的任务分片必须保留，否则续传进度白丢。"""
    from app.db import repository as repo

    root = make_files(tmp_path, "a.iso")
    work = _work_dir(root, "paused.iso")
    work.mkdir(parents=True)
    (work / "part0000").write_bytes(b"x" * 512)

    login(client)
    task_id = repo.create_task("http://example.invalid/paused.iso", status="paused")
    repo.update_task(task_id, save_path=str(root / "paused.iso"))

    r = client.post("/api/files/cache/clean")
    assert r.status_code == 200
    assert work.exists(), "暂停任务的缓存被删了"
    assert r.json()["kept"] == 1


def test_clean_cache_keeps_running_task_parts(client, tmp_path):
    from app.db import repository as repo

    root = make_files(tmp_path, "a.iso")
    work = _work_dir(root, "running.iso")
    work.mkdir(parents=True)
    (work / "part0000").write_bytes(b"y" * 300)

    login(client)
    task_id = repo.create_task("http://example.invalid/running.iso", status="downloading")
    repo.update_task(task_id, save_path=str(root / "running.iso"))

    client.post("/api/files/cache/clean")
    assert work.exists()


def test_clean_cache_drops_parts_of_deleted_tasks(client, tmp_path):
    """任务已经删了的分片属于孤儿，应该清掉。"""
    root = make_files(tmp_path, "a.iso")
    work = _work_dir(root, "gone.iso")
    work.mkdir(parents=True)
    (work / "part0001").write_bytes(b"z" * 100)

    login(client)
    r = client.post("/api/files/cache/clean")
    assert r.json()["removed"]["files"] == 1
    assert not work.exists()


def test_clean_cache_force_clears_kept(client, tmp_path):
    """force 才允许把还有任务的缓存一起清掉，但归档目录仍然不动。"""
    from app.db import repository as repo

    root = make_files(tmp_path, "a.iso")
    work = _work_dir(root, "paused.iso")
    work.mkdir(parents=True)
    (work / "part0000").write_bytes(b"x" * 64)
    archive = root / ".cache" / "archive"
    archive.mkdir(parents=True)
    (archive / "inflight.zip").write_bytes(b"PK")

    login(client)
    task_id = repo.create_task("http://example.invalid/paused.iso", status="paused")
    repo.update_task(task_id, save_path=str(root / "paused.iso"))

    r = client.post("/api/files/cache/clean", params={"force": True})
    assert r.json()["forced"] is True
    assert not work.exists()
    assert (archive / "inflight.zip").exists(), "force 也不该删正在传输的 ZIP"


# ---------------------------------------------------------------- 批量打包

def read_zip(content):
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_archive_multiple_files(client, tmp_path):
    root = make_files(tmp_path, "a.iso", "b.zip")
    (root / "a.iso").write_bytes(b"AAA")
    (root / "b.zip").write_bytes(b"BBB")
    login(client)

    r = client.get("/api/files/archive", params=[("path", "a.iso"), ("path", "b.zip")])
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"

    files = read_zip(r.content)
    assert files["a.iso"] == b"AAA"
    assert files["b.zip"] == b"BBB"


def test_archive_single_file_has_no_directory_noise(client, tmp_path):
    root = make_files(tmp_path, "sub/deep/a.iso")
    (root / "sub" / "deep" / "a.iso").write_bytes(b"X")
    login(client)

    r = client.get("/api/files/archive", params={"path": "sub/deep/a.iso"})
    assert r.status_code == 200
    assert list(read_zip(r.content)) == ["a.iso"]


def test_archive_directory_keeps_structure(client, tmp_path):
    root = make_files(tmp_path, "movie/c.mkv", "movie/sub/d.srt")
    (root / "movie" / "c.mkv").write_bytes(b"C")
    (root / "movie" / "sub" / "d.srt").write_bytes(b"D")
    login(client)

    r = client.get("/api/files/archive", params={"path": "movie"})
    assert r.status_code == 200
    files = read_zip(r.content)
    assert set(files) == {"movie/c.mkv", "movie/sub/d.srt"}


def test_archive_requires_selection(client, tmp_path):
    make_files(tmp_path, "a.iso")
    login(client)
    assert client.get("/api/files/archive").status_code == 400


def test_archive_missing_file(client, tmp_path):
    make_files(tmp_path, "a.iso")
    login(client)
    assert client.get("/api/files/archive", params={"path": "nope.bin"}).status_code == 404


def test_archive_rejects_escaping_path(client, tmp_path):
    make_files(tmp_path, "a.iso")
    outside = Path(tmp_path) / "secret.txt"
    outside.write_text("机密", encoding="utf-8")

    login(client)
    for bad in ("../secret.txt", "C:/Windows/win.ini", "/etc/passwd"):
        r = client.get("/api/files/archive", params={"path": bad})
        assert r.status_code == 400, bad


def test_archive_temp_file_is_cleaned_up(client, tmp_path):
    root = make_files(tmp_path, "a.iso")
    (root / "a.iso").write_bytes(b"A")
    login(client)

    r = client.get("/api/files/archive", params={"path": "a.iso"})
    assert r.status_code == 200

    archive_dir = root / ".cache" / "archive"
    leftovers = list(archive_dir.glob("*.zip")) if archive_dir.is_dir() else []
    assert leftovers == [], "临时压缩包没有被清理：%s" % leftovers


def test_archive_skips_symlinks_inside_directories(client, tmp_path):
    """目录里藏着指向外部的符号链接时，绝不能把外部文件打进包。

    这是一个真实的逃逸路径：`_resolve` 只校验了用户选中的那一层，
    递归展开时如果不复查，就能从下载目录里读出服务器上的任意文件。
    """
    root = make_files(tmp_path, "sub/a.txt")
    outside = Path(tmp_path) / "secret.txt"
    outside.write_text("机密内容", encoding="utf-8")

    link = root / "sub" / "leak.txt"
    try:
        os.symlink(str(outside), str(link))
    except (OSError, NotImplementedError):
        pytest.skip("这台机器不允许创建符号链接（需要管理员或开发者模式）")

    login(client)
    r = client.get("/api/files/archive", params={"path": "sub"})
    assert r.status_code == 200

    files = read_zip(r.content)
    assert "sub/leak.txt" not in files, "外部文件被打进了压缩包"
    assert "sub/a.txt" in files


def _make_junction(link: Path, target: Path):
    """建 Windows 目录联接。不需要管理员权限，所以能真的测出来。"""
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True, text=True)
    return result.returncode == 0


def test_archive_skips_junction_escape(client, tmp_path):
    """junction 指向下载目录外面时，外部文件不能被打进压缩包。

    比符号链接更现实：普通用户（无需管理员）就能创建 junction。
    """
    root = make_files(tmp_path, "sub/a.txt")
    outside_dir = Path(tmp_path) / "outside"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("机密内容", encoding="utf-8")

    junction = root / "sub" / "leak"
    if not _make_junction(junction, outside_dir):
        pytest.skip("这台机器建不了目录联接")

    login(client)
    r = client.get("/api/files/archive", params={"path": "sub"})
    assert r.status_code == 200

    files = read_zip(r.content)
    assert not any("secret" in name for name in files), \
        "外部文件被打进了压缩包：%s" % list(files)
    assert "sub/a.txt" in files


def test_archive_rejects_linked_directory_selection(client, tmp_path):
    """直接选中一个指向外部的目录联接到，也要被拒（解析后已越界）。

    注意 junction 只能指向目录，所以这里用的是目录而不是文件。
    """
    root = make_files(tmp_path, "sub/a.txt")
    outside_dir = Path(tmp_path) / "outside"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("机密", encoding="utf-8")

    junction = root / "leakdir"
    if not _make_junction(junction, outside_dir):
        pytest.skip("这台机器建不了目录联接")

    login(client)
    r = client.get("/api/files/archive", params={"path": "leakdir"})
    assert r.status_code == 400
    assert "secret" not in r.text
