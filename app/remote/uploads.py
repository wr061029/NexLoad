"""FTP/SFTP 上传任务。

和网盘的 uploads 一样是内存里的任务表 + 后台线程：
上传可能持续几分钟，不能让 HTTP 请求一直挂着。

和网盘那份的区别：
- 这里没有 provider 抽象，直接按 protocol 取 module
- 目标路径是"服务器上的目录"，不是网盘的 cid/path
"""

import threading
import time
import uuid

from app.db import repository as repo
from app.remote import RemoteError
from app.remote import get as get_remote
from app.remote.base import as_server

_lock = threading.Lock()
_jobs = {}

# 单个文件上限。FTP 上传没有分片协议，太大容易半路断
MAX_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024


def start(server_id, local_path, remote_dir):
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "server_id": server_id,
        "path": local_path,
        "name": local_path.replace("\\", "/").rsplit("/", 1)[-1],
        "remote_dir": remote_dir,
        "size": 0,
        "sent": 0,
        "status": "running",
        "error": "",
        "started_at": time.time(),
        "finished_at": None,
        "cancel": threading.Event(),
    }

    import os
    try:
        job["size"] = os.path.getsize(local_path)
    except OSError:
        job["size"] = 0

    if job["size"] > MAX_UPLOAD_BYTES:
        raise RemoteError("文件超过上限 %.0f GB" % (MAX_UPLOAD_BYTES / 1024 ** 3))

    with _lock:
        _jobs[job_id] = job

    thread = threading.Thread(target=_run, args=(job_id,), daemon=True)
    thread.start()

    return _public(job)


def _public(job):
    return {
        "id": job["id"],
        "server_id": job["server_id"],
        "name": job["name"],
        "path": job["path"],
        "remote_dir": job["remote_dir"],
        "size": job["size"],
        "sent": job["sent"],
        "status": job["status"],
        "error": job["error"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
    }


def get(job_id):
    with _lock:
        job = _jobs.get(job_id)
        return _public(job) if job else None


def list_jobs():
    with _lock:
        return [_public(job) for job in _jobs.values() if job["status"] == "running"]


def cancel(job_id):
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return False
        job["cancel"].set()
        return True


def clear_finished():
    with _lock:
        for job_id in [k for k, v in _jobs.items() if v["status"] != "running"]:
            _jobs.pop(job_id, None)


def _run(job_id):
    with _lock:
        job = _jobs.get(job_id)
    if job is None:
        return

    row = repo.get_remote_server(job["server_id"])
    if row is None:
        with _lock:
            job["status"] = "failed"
            job["error"] = "服务器已被删除"
            job["finished_at"] = time.time()
        return

    def on_progress(sent, total):
        with _lock:
            job["sent"] = int(sent)
            if total:
                job["size"] = int(total)

    try:
        module = get_remote(row.protocol)
        module.upload(as_server(row), job["path"], job["remote_dir"],
                      on_progress=on_progress, cancel_event=job["cancel"])
    except RemoteError as exc:
        with _lock:
            job["status"] = "failed"
            job["error"] = str(exc)
            job["finished_at"] = time.time()
        repo.log_event(0, "FTP 上传失败（%s）：%s" % (job["name"], exc), "warn")
        return
    except Exception as exc:                         # noqa: BLE001
        with _lock:
            job["status"] = "failed"
            job["error"] = "%s: %s" % (type(exc).__name__, exc)
            job["finished_at"] = time.time()
        return

    with _lock:
        job["status"] = "done"
        job["sent"] = job["size"]
        job["finished_at"] = time.time()
