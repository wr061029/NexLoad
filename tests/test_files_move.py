"""文件移动接口（POST /api/files/move）。

移动是唯一一个"同时依赖源和目标"的写操作，所以边界比别的接口多：
越界、同名覆盖、把目录搬进它自己。这些都必须 4xx 拒绝而不是"尽力而为"。
"""

import os

PASSWORD = "password123"


def login(client):
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def root():
    from app.core import settings_store as store

    return store.get("download_dir")


def touch(path, payload=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(payload)


def test_move_file_into_folder(client):
    base = root()
    os.makedirs(os.path.join(base, "sub"), exist_ok=True)
    touch(os.path.join(base, "a.bin"))

    login(client)
    resp = client.post("/api/files/move", params={"path": "a.bin", "to": "sub"})

    assert resp.status_code == 200
    assert resp.json()["path"] == "sub/a.bin"
    assert os.path.isfile(os.path.join(base, "sub", "a.bin"))
    assert not os.path.exists(os.path.join(base, "a.bin"))


def test_move_folder_with_contents(client):
    base = root()
    touch(os.path.join(base, "pack", "inside.txt"))
    os.makedirs(os.path.join(base, "target"), exist_ok=True)

    login(client)
    resp = client.post("/api/files/move", params={"path": "pack", "to": "target"})

    assert resp.status_code == 200
    assert resp.json()["path"] == "target/pack"
    assert os.path.isfile(os.path.join(base, "target", "pack", "inside.txt"))


def test_refuses_to_move_folder_into_itself(client):
    base = root()
    os.makedirs(os.path.join(base, "pack", "sub"), exist_ok=True)

    login(client)
    resp = client.post("/api/files/move", params={"path": "pack", "to": "pack/sub"})

    assert resp.status_code == 400
    assert "自己" in resp.json()["detail"]
    # 目录还在原地，没有被搬走
    assert os.path.isdir(os.path.join(base, "pack", "sub"))


def test_refuses_overwriting_same_name(client):
    base = root()
    touch(os.path.join(base, "same.txt"), b"root")
    touch(os.path.join(base, "sub", "same.txt"), b"sub")

    login(client)
    resp = client.post("/api/files/move", params={"path": "same.txt", "to": "sub"})

    assert resp.status_code == 409
    # 两边的文件都还在，没有被覆盖
    with open(os.path.join(base, "same.txt"), "rb") as handle:
        assert handle.read() == b"root"
    with open(os.path.join(base, "sub", "same.txt"), "rb") as handle:
        assert handle.read() == b"sub"


def test_refuses_path_outside_root(client):
    base = root()
    touch(os.path.join(base, "a.bin"))
    os.makedirs(os.path.join(os.path.dirname(base), "outside"), exist_ok=True)

    login(client)
    resp = client.post("/api/files/move", params={"path": "a.bin", "to": "../outside"})

    assert resp.status_code == 400
    assert os.path.isfile(os.path.join(base, "a.bin"))


def test_refuses_moving_root_or_staying_put(client):
    base = root()
    os.makedirs(base, exist_ok=True)
    touch(os.path.join(base, "a.bin"))

    login(client)
    assert client.post("/api/files/move", params={"path": "", "to": ""}).status_code == 400
    # 已经在根目录，再"移动"到根目录没有意义
    assert client.post("/api/files/move", params={"path": "a.bin", "to": ""}).status_code == 400


def test_refuses_missing_source_or_destination(client):
    base = root()
    touch(os.path.join(base, "a.bin"))
    os.makedirs(base, exist_ok=True)

    login(client)
    assert client.post("/api/files/move", params={"path": "nope.bin", "to": ""}).status_code == 404
    assert client.post("/api/files/move", params={"path": "a.bin", "to": "nope"}).status_code == 400