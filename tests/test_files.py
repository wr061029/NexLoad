"""文件管理接口的测试。

重点是**路径安全**：这个接口直接接文件系统，校验写松一点就是
任意文件读取/删除。所以越界、符号链接、父目录跳转都要测。
"""

import os
from pathlib import Path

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

def test_clean_cache(client, tmp_path):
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
