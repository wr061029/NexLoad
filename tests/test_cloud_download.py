"""网盘任务的端到端测试：建任务 → 解析直链 → 引擎下载 → 完成。

网盘接口和下载服务都在同一个本地假服务器上，不联网。
这个测试证明"适配器 → 现有引擎"这条链路真的通了，
而不是只有接口层能返回数据。
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.cloud import aliyun

PAYLOAD = bytes(range(256)) * (8 * 4096)      # 8 MB
PASSWORD = "password123"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, start, end):
        payload = self.server.payload
        total = len(payload)
        chunk = payload[start:end + 1]
        self.send_response(206 if (start or end != total - 1) else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", 'attachment; filename="cloud-file.bin"')
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.end_headers()
        self.wfile.write(chunk)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)

        path = self.path.split("?")[0]
        base = "http://127.0.0.1:%d" % self.server.server_address[1]

        if path == "/oauth/access_token":
            return self._json(200, {"access_token": "tk", "expires_in": 7200})
        if path == "/adrive/v1.0/user/getDriveInfo":
            return self._json(200, {"resource_drive_id": "drive-1", "user_name": "测试"})
        if path == "/adrive/v1.0/openFile/getDownloadUrl":
            return self._json(200, {
                "url": base + "/dl/cloud-file.bin",
                "name": "cloud-file.bin",
                "size": len(self.server.payload),
            })
        return self._json(404, {"code": "NotFound"})

    def do_GET(self):
        if not self.path.startswith("/dl/"):
            return self._json(404, {"code": "NotFound"})

        total = len(self.server.payload)
        header = self.headers.get("Range")
        start, end = 0, total - 1
        if header and header.startswith("bytes="):
            first, _, last = header[6:].partition("-")
            start = int(first or 0)
            end = int(last) if last else total - 1
        self._bytes(start, end)


@pytest.fixture
def cloud_everything(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.payload = PAYLOAD
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(aliyun, "BASE_URL", base)
    monkeypatch.setattr(aliyun, "AUTH_URL", base + "/oauth/access_token")
    aliyun._tokens.clear()

    try:
        yield srv
    finally:
        srv.shutdown()
        aliyun._tokens.clear()


def wait_until(predicate, timeout=40.0, interval=0.15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_cloud_task_downloads_end_to_end(client, cloud_everything, tmp_path):
    client.post("/api/auth/login", json={"password": PASSWORD})

    account = client.post("/api/cloud/accounts", json={
        "provider": "aliyun",
        "name": "测试账号",
        "credential": {
            "client_id": "c", "client_secret": "s", "refresh_token": "r",
        },
    })
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]

    created = client.post("/api/cloud/tasks", json={
        "account_id": account_id,
        "file_id": "file-1",
        "name": "cloud-file.bin",
        "path": "/电影/cloud-file.bin",
    })
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    def finished():
        detail = client.get("/api/tasks/%d" % task_id).json()
        return detail["status"] in ("completed", "failed")

    assert wait_until(finished), "任务没有在超时内结束"

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["status"] == "completed", detail.get("error")

    # 真的下完了，内容一致
    path = tmp_path / "downloads" / "cloud-file.bin"
    assert path.exists(), "文件没落盘"
    assert path.read_bytes() == PAYLOAD

    # 库里不该留下直链
    assert "http" not in (detail["source_url"] or "")
    assert detail["cloud_file_id"] == "file-1"

    # 事件日志里能看到"解析直链"
    events = [e["message"] for e in detail.get("events", [])]
    assert any("解析直链" in m for m in events), events


def test_cloud_task_fails_cleanly_when_account_deleted(client, cloud_everything, tmp_path):
    """账号被删掉时，任务要给出明确错误，而不是抛栈或静默失败。"""
    from app.db import repository as repo

    client.post("/api/auth/login", json={"password": PASSWORD})
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "aliyun",
        "name": "临时",
        "credential": {"client_id": "c", "client_secret": "s", "refresh_token": "r"},
    }).json()["id"]

    # 直接建任务再删账号，绕开接口的 409 保护，测管理器的健壮性
    task_id = repo.create_task(
        source_url="/x", name="x.bin", protocol="aliyun", threads=2,
        cloud_account_id=account_id, cloud_file_id="file-1", status="queued")
    repo.delete_cloud_account(account_id)

    from app.core.task_manager import manager
    manager.kick()

    def failed():
        detail = client.get("/api/tasks/%d" % task_id).json()
        return detail["status"] == "failed"

    assert wait_until(failed), "账号没了，任务应该失败而不是卡住"
    detail = client.get("/api/tasks/%d" % task_id).json()
    assert "账号" in detail["error"]
