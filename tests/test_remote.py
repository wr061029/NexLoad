"""FTP / SFTP 的接口 + 传输测试。

FTP 和 SFTP 都起真实的本地服务器（pyftpdlib / paramiko 当服务端），
不是 mock —— 这类"握手 + 数据连接 + 状态机"的东西 mock 掉等于没测。
"""

import io
import time

import paramiko
import pytest

from app.remote import get as get_remote
from app.remote.base import RemoteError, safe_name
from fake_ftp import FakeFTP, PASSWORD, USER
from fake_sftp import FakeSFTP
from fake_sftp import USER as SFTP_USER

PASSWORD_AUTH = "password123"


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def ftp_root(tmp_path):
    root = tmp_path / "ftproot"
    root.mkdir()
    (root / "hello.bin").write_bytes(b"hello over ftp\n" * 100)
    (root / "sub").mkdir()
    (root / "sub" / "nested.txt").write_bytes(b"nested")
    return root


@pytest.fixture
def sftp_root(tmp_path):
    root = tmp_path / "sftproot"
    root.mkdir()
    (root / "hello.bin").write_bytes(b"hello over sftp\n" * 100)
    return root


@pytest.fixture
def ftp_server(ftp_root):
    server = FakeFTP(ftp_root).start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def sftp_server(sftp_root):
    server = FakeSFTP(sftp_root).start()
    try:
        yield server
    finally:
        server.stop()


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD_AUTH})


def bind_ftp(client, ftp_server, **overrides):
    body = {
        "protocol": "ftp",
        "name": "测试 FTP",
        "host": "127.0.0.1",
        "port": ftp_server.port,
        "username": USER,
        "credential": {"password": PASSWORD},
        "base_path": "/",
    }
    body.update(overrides)
    return client.post("/api/remote/servers", json=body)


def bind_sftp(client, sftp_server, **overrides):
    body = {
        "protocol": "sftp",
        "name": "测试 SFTP",
        "host": "127.0.0.1",
        "port": sftp_server.port,
        "username": SFTP_USER,
        "credential": {"password": "secret123"},
        "base_path": "/",
    }
    body.update(overrides)
    return client.post("/api/remote/servers", json=body)


def wait_done(client, task_id, timeout=40):
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = client.get("/api/tasks/%d" % task_id).json()
        if detail["status"] in ("completed", "failed"):
            return detail
        time.sleep(0.15)
    raise AssertionError("任务超时未结束")


# ---------------------------------------------------------------- 协议

def test_protocols_catalog(client):
    login(client)
    items = client.get("/api/remote/protocols").json()["items"]
    assert [i["protocol"] for i in items] == ["ftp", "sftp"]
    assert [i["default_port"] for i in items] == [21, 22]


def test_unknown_protocol_raises():
    with pytest.raises(RemoteError) as exc:
        get_remote("ftps")
    assert "不支持" in str(exc.value)


# ---------------------------------------------------------------- 服务器 CRUD

def test_bind_ftp_masks_password(client, ftp_server):
    login(client)
    r = bind_ftp(client, ftp_server)
    assert r.status_code == 201, r.text

    data = r.json()
    assert data["protocol"] == "ftp"
    assert data["status"] == "ok"
    assert data["credential"]["password"] == "********"
    assert data["has_password"] is True
    assert data["last_latency"] >= 0


def test_bind_sftp_with_password(client, sftp_server):
    login(client)
    r = bind_sftp(client, sftp_server)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "ok"


def test_bind_rejects_wrong_password(client, ftp_server):
    login(client)
    r = bind_ftp(client, ftp_server, credential={"password": "wrong"})
    # 建得出来，但状态必须是 failed 并把原因写清楚
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "failed"
    assert data["last_error"]


def test_bind_requires_password(client, ftp_server):
    login(client)
    r = bind_ftp(client, ftp_server, credential={})
    assert r.status_code == 400
    assert "密码" in r.json()["detail"]


def test_sftp_requires_password_or_key(client, sftp_server):
    login(client)
    r = bind_sftp(client, sftp_server, credential={})
    assert r.status_code == 400


def test_mask_is_kept_when_updating(client, ftp_server):
    """前端把掩码原样提交回来时，不能把真密码改成 ********。"""
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    r = client.put("/api/remote/servers/%d" % server_id, json={
        "protocol": "ftp", "host": "127.0.0.1", "port": ftp_server.port,
        "username": USER, "credential": {"password": "********"}, "base_path": "/",
    })
    assert r.status_code == 200
    assert r.json()["status"] == "ok"      # 用旧密码仍能连上


def test_update_rechecks_status(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    r = client.put("/api/remote/servers/%d" % server_id, json={
        "protocol": "ftp", "host": "127.0.0.1", "port": ftp_server.port,
        "username": USER, "credential": {"password": "wrong"}, "base_path": "/",
    })
    assert r.json()["status"] == "failed"


def test_check_endpoint(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]
    r = client.post("/api/remote/servers/%d/check" % server_id)
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_delete_requires_no_tasks(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    client.post("/api/remote/servers/%d/download" % server_id,
                json={"path": "/hello.bin"})

    r = client.delete("/api/remote/servers/%d" % server_id)
    assert r.status_code == 409
    assert "任务" in r.json()["detail"]


def test_delete_server(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]
    assert client.delete("/api/remote/servers/%d" % server_id).status_code == 200
    assert client.get("/api/remote/servers").json()["items"] == []


# ---------------------------------------------------------------- 浏览

def test_list_files(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    data = client.get("/api/remote/servers/%d/files" % server_id).json()
    names = [i["name"] for i in data["items"]]
    assert names == ["sub", "hello.bin"]        # 目录在前
    assert data["path"] == "/"

    hello = next(i for i in data["items"] if i["name"] == "hello.bin")
    assert hello["is_dir"] is False
    assert hello["size"] == len(b"hello over ftp\n" * 100)


def test_list_subdir(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    data = client.get("/api/remote/servers/%d/files" % server_id,
                      params={"path": "/sub"}).json()
    assert [i["name"] for i in data["items"]] == ["nested.txt"]


# ---------------------------------------------------------------- 下载

def test_download_via_task(client, ftp_server, tmp_path):
    """双击文件 → 建任务 → 引擎真的把文件传下来。"""
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    created = client.post("/api/remote/servers/%d/download" % server_id,
                          json={"path": "/hello.bin"})
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    detail = wait_done(client, task_id)
    assert detail["status"] == "completed", detail.get("error")

    saved = tmp_path / "downloads" / "hello.bin"
    assert saved.read_bytes() == b"hello over ftp\n" * 100
    # 库里存的是服务器 id + 远程路径，不是密码
    assert detail["protocol"] == "ftp"

    events = [e["message"] for e in detail.get("events", [])]
    assert any("已加入 FTP 下载队列" in m for m in events)


def test_download_sftp(client, sftp_server, tmp_path):
    login(client)
    server_id = bind_sftp(client, sftp_server).json()["id"]

    created = client.post("/api/remote/servers/%d/download" % server_id,
                          json={"path": "/hello.bin"})
    task_id = created.json()["id"]

    detail = wait_done(client, task_id)
    assert detail["status"] == "completed", detail.get("error")
    assert (tmp_path / "downloads" / "hello.bin").read_bytes() == b"hello over sftp\n" * 100


def test_download_requires_path(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]
    r = client.post("/api/remote/servers/%d/download" % server_id, json={"path": ""})
    assert r.status_code == 400


def test_download_fails_cleanly_when_server_deleted(client, ftp_server):
    """服务器被删了，任务要明确失败而不是卡住。"""
    from app.core.task_manager import manager
    from app.db import repository as repo

    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    task_id = repo.create_task(source_url="/x", name="x.bin", protocol="ftp",
                               max_retries=0)
    repo.update_task(task_id, remote_server_id=server_id, remote_path="/hello.bin")
    repo.delete_remote_server(server_id)
    manager.kick()

    detail = wait_done(client, task_id)
    assert detail["status"] == "failed"
    assert "服务器" in detail["error"]


# ---------------------------------------------------------------- 上传

def test_upload_file_to_ftp(client, ftp_server, ftp_root, tmp_path):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    # 下载目录里放一个文件（模拟已经下载好的东西）
    payload = b"upload me please\n" * 200
    (tmp_path / "downloads").mkdir(exist_ok=True)
    (tmp_path / "downloads" / "push.txt").write_bytes(payload)

    r = client.post("/api/remote/servers/%d/uploads" % server_id,
                    json={"path": "push.txt", "remote_dir": "/"})
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]

    deadline = time.time() + 30
    while time.time() < deadline:
        job = client.get("/api/remote/uploads/%s" % job_id).json()
        if job["status"] != "uploading":
            break
        time.sleep(0.1)

    assert job["status"] == "done", job.get("error")
    assert (ftp_root / "push.txt").read_bytes() == payload


def test_upload_rejects_outside_downloads(client, ftp_server):
    login(client)
    server_id = bind_ftp(client, ftp_server).json()["id"]

    r = client.post("/api/remote/servers/%d/uploads" % server_id,
                    json={"path": "../../secret.txt", "remote_dir": "/"})
    assert r.status_code == 400


def test_upload_private_key_auth(client, sftp_root, tmp_path):
    """私钥登录：生成一把 RSA 私钥，服务器只认这把。"""
    key = paramiko.RSAKey.generate(2048)
    server = FakeSFTP(sftp_root, password="unused", authorized_key=key).start()

    try:
        login(client)
        buffer = io.StringIO()
        key.write_private_key(buffer)

        created = client.post("/api/remote/servers", json={
            "protocol": "sftp",
            "name": "私钥服务器",
            "host": "127.0.0.1",
            "port": server.port,
            "username": SFTP_USER,
            "credential": {"private_key": buffer.getvalue()},
            "base_path": "/",
        })
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "ok"
        assert created.json()["has_private_key"] is True

        server_id = created.json()["id"]
        files = client.get("/api/remote/servers/%d/files" % server_id).json()
        assert "hello.bin" in [i["name"] for i in files["items"]]
    finally:
        server.stop()


# ---------------------------------------------------------------- 文件名安全

def test_safe_name_strips_paths():
    """远程文件名不可信：一个 ../ 就能往下载目录外面写。"""
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("C:\\windows\\evil.exe") == "evil.exe"
    assert safe_name("normal.txt") == "normal.txt"
    assert safe_name("a:b?.txt") == "a_b_.txt"


def test_safe_name_rejects_empty():
    with pytest.raises(RemoteError):
        safe_name("..")
    with pytest.raises(RemoteError):
        safe_name("")
