"""文件管理里的上传与新建文件夹。

重点还是**路径安全**：上传接口直接写磁盘，一个 "../" 就能写到下载目录外面。
"""

from pathlib import Path

PASSWORD = "password123"


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def root_of(tmp_path):
    root = Path(tmp_path) / "downloads"
    root.mkdir(parents=True, exist_ok=True)
    return root


# ---------------------------------------------------------------- 上传文件

def test_upload_file(client, tmp_path):
    root = root_of(tmp_path)
    login(client)

    r = client.post("/api/files/upload", files={
        "file": ("hello.txt", b"hello nexload", "text/plain"),
    })
    assert r.status_code == 200, r.text

    data = r.json()
    assert data["name"] == "hello.txt"
    assert data["size"] == len(b"hello nexload")
    assert (root / "hello.txt").read_bytes() == b"hello nexload"

    # 列表里也应该能看到
    names = [i["name"] for i in client.get("/api/files").json()["items"]]
    assert "hello.txt" in names


def test_upload_into_subdirectory(client, tmp_path):
    root = root_of(tmp_path)
    (root / "movie").mkdir()
    login(client)

    r = client.post("/api/files/upload", params={"path": "movie"}, files={
        "file": ("a.mkv", b"x" * 100, "application/octet-stream"),
    })
    assert r.status_code == 200
    assert (root / "movie" / "a.mkv").exists()
    assert r.json()["path"] == "movie/a.mkv"


def test_upload_folder_keeps_structure(client, tmp_path):
    """文件夹上传：前端把 webkitRelativePath 放进 relative，后端逐级建目录。"""
    root = root_of(tmp_path)
    login(client)

    r = client.post("/api/files/upload", params={"relative": "相册/2026"}, files={
        "file": ("a.jpg", b"jpegdata", "image/jpeg"),
    })
    assert r.status_code == 200
    assert (root / "相册" / "2026" / "a.jpg").read_bytes() == b"jpegdata"
    assert r.json()["path"] == "相册/2026/a.jpg"


def test_upload_rejects_duplicate(client, tmp_path):
    root = root_of(tmp_path)
    (root / "dup.txt").write_bytes(b"old")
    login(client)

    r = client.post("/api/files/upload", files={
        "file": ("dup.txt", b"new", "text/plain"),
    })
    assert r.status_code == 409
    # 原文件不能被覆盖
    assert (root / "dup.txt").read_bytes() == b"old"


def test_upload_sanitizes_dangerous_filename(client, tmp_path):
    """文件名里的目录成分必须被剥掉，不能借它跳出下载目录。"""
    root = root_of(tmp_path)
    outside = Path(tmp_path) / "evil.txt"
    login(client)

    r = client.post("/api/files/upload", files={
        "file": ("../../evil.txt", b"pwned", "text/plain"),
    })

    # 要么被拒，要么落在下载目录里；绝不能出现在 downloads 外面
    assert not outside.exists(), "文件被写到下载目录外面了"
    if r.status_code == 200:
        assert (root / "evil.txt").exists()
        assert r.json()["name"] == "evil.txt"


def test_upload_rejects_traversal_target_dir(client, tmp_path):
    root_of(tmp_path)
    login(client)

    r = client.post("/api/files/upload", params={"path": "../.."}, files={
        "file": ("x.txt", b"x", "text/plain"),
    })
    assert r.status_code == 400


def test_upload_rejects_traversal_in_relative(client, tmp_path):
    root = root_of(tmp_path)
    login(client)

    r = client.post("/api/files/upload", params={"relative": "../../.."}, files={
        "file": ("x.txt", b"x", "text/plain"),
    })
    # 目录成分不能被接受
    assert r.status_code == 400
    assert not (Path(tmp_path) / "x.txt").exists()
    assert not (root.parent.parent / "x.txt").exists()


def test_upload_requires_login(client, tmp_path):
    root_of(tmp_path)
    r = client.post("/api/files/upload", files={
        "file": ("x.txt", b"x", "text/plain"),
    })
    assert r.status_code == 401


# ---------------------------------------------------------------- 新建文件夹

def test_mkdir(client, tmp_path):
    root = root_of(tmp_path)
    login(client)

    r = client.post("/api/files/mkdir", params={"name": "新文件夹"})
    assert r.status_code == 201
    assert (root / "新文件夹").is_dir()
    assert r.json()["path"] == "新文件夹"


def test_mkdir_inside_subdir(client, tmp_path):
    root = root_of(tmp_path)
    (root / "movie").mkdir()
    login(client)

    r = client.post("/api/files/mkdir", params={"path": "movie", "name": "2026"})
    assert r.status_code == 201
    assert (root / "movie" / "2026").is_dir()


def test_mkdir_rejects_duplicate(client, tmp_path):
    root = root_of(tmp_path)
    (root / "dup").mkdir()
    login(client)

    assert client.post("/api/files/mkdir",
                       params={"name": "dup"}).status_code == 409


def test_mkdir_sanitizes_name(client, tmp_path):
    root = root_of(tmp_path)
    outside = Path(tmp_path) / "escape"
    login(client)

    r = client.post("/api/files/mkdir", params={"name": "../escape"})
    assert not outside.exists(), "目录被建到下载目录外面了"
    if r.status_code == 201:
        assert (root / "escape").is_dir()


def test_mkdir_rejects_empty_name(client, tmp_path):
    root_of(tmp_path)
    login(client)

    assert client.post("/api/files/mkdir", params={"name": " "}).status_code == 400
