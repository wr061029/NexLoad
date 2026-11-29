"""网盘任务的端到端测试：建任务 → 拿直链 → 引擎下载 → 完成。

网盘接口和下载服务都在同一个本地假百度上，不联网。
这个测试证明"适配器 → 现有引擎"这条链路真的通了，
而不是只有接口层能返回数据。
"""

import time

import pytest

from app.cloud import baidu
from fake_baidu import GOOD_CRED, PAYLOAD, patch, start

PASSWORD = "password123"


@pytest.fixture
def fake(monkeypatch):
    srv, base = start()
    patch(monkeypatch, base)
    try:
        yield srv
    finally:
        srv.shutdown()
        baidu._tokens.clear()


def wait_until(predicate, timeout=40.0, interval=0.15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_cloud_task_downloads_end_to_end(client, fake, tmp_path):
    client.post("/api/auth/login", json={"password": PASSWORD})

    account = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "测试百度",
        "credential": dict(GOOD_CRED),
    })
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]

    created = client.post("/api/cloud/tasks", json={
        "account_id": account_id,
        "file_id": "22",
        "name": "a.mkv",
        "path": "/电影/a.mkv",
    })
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]

    def finished():
        detail = client.get("/api/tasks/%d" % task_id).json()
        return detail["status"] in ("completed", "failed")

    assert wait_until(finished), "任务没有在超时内结束"

    detail = client.get("/api/tasks/%d" % task_id).json()
    assert detail["status"] == "completed", detail.get("error")

    path = tmp_path / "downloads" / "a.mkv"
    assert path.exists(), "文件没落盘"
    assert path.read_bytes() == PAYLOAD

    # 库里不该留下直链，只留 fs_id
    assert "http" not in (detail["source_url"] or "")
    assert detail["cloud_file_id"] == "22"

    events = [e["message"] for e in detail.get("events", [])]
    assert any("解析直链" in m for m in events), events


def test_cloud_task_fails_cleanly_when_account_deleted(client, fake):
    """账号被删掉时，任务要给出明确错误，而不是卡住。"""
    from app.core.task_manager import manager
    from app.db import repository as repo

    client.post("/api/auth/login", json={"password": PASSWORD})
    account_id = client.post("/api/cloud/accounts", json={
        "provider": "baidu",
        "name": "临时",
        "credential": dict(GOOD_CRED),
    }).json()["id"]

    task_id = repo.create_task(
        source_url="/x", name="x.bin", protocol="baidu", threads=2,
        cloud_account_id=account_id, cloud_file_id="22", status="queued")
    repo.delete_cloud_account(account_id)
    manager.kick()

    def failed():
        detail = client.get("/api/tasks/%d" % task_id).json()
        return detail["status"] == "failed"

    assert wait_until(failed), "账号没了，任务应该失败而不是卡住"
    assert "账号" in client.get("/api/tasks/%d" % task_id).json()["error"]
