"""上传任务：把本地文件传到网盘。

为什么单独一套，不复用 tasks 表：
- 下载任务有完整状态机（queued/downloading/paused/...），上传是即发即走的动作，
  塞进同一套状态机只会让两边都变复杂
- 上传进度只需要"跑了多少、成功没成功"，不需要断点续传
- 内存里存就够了：进程重启时上传中断，用户重新点一次即可，没什么可恢复的

真正干活的是各 provider 的 upload()，这里只负责任务登记和进度。
"""

import os
import threading
import time
import uuid

from app.cloud import call_with
from app.cloud import get as get_provider
from app.cloud.base import CloudError
from app.db import repository as repo

# 单次上传上限。网盘对大文件有各种限制，先卡一个保守值
MAX_UPLOAD_BYTES = 32 * 1024 * 1024 * 1024

_jobs = {}
_lock = threading.Lock()


def _payload(job):
    data = {
        "id": job["id"],
        "path": job["path"],
        "name": job["name"],
        "size": job["size"],
        "sent": job["sent"],
        "remote_dir": job["remote_dir"],
        "account_id": job["account_id"],
        "provider": job["provider"],
        "status": job["status"],
        "error": job["error"],
        "started_at": job["started_at"],
    }
    if data["size"]:
        data["percent"] = round(min(100.0, data["sent"] * 100.0 / data["size"]), 1)
    else:
        data["percent"] = 0.0
    return data


def start(account_id, local_path, remote_dir="", name=""):
    """登记并启动一个上传任务，返回任务快照。"""
    account = repo.get_cloud_account(account_id)
    if account is None:
        raise CloudError("网盘账号不存在")

    absolute = os.path.abspath(local_path)
    if not os.path.isfile(absolute):
        raise CloudError("文件不存在：%s" % local_path)

    size = os.path.getsize(absolute)
    if size > MAX_UPLOAD_BYTES:
        raise CloudError("文件超过上传上限（%.0f GB）" % (MAX_UPLOAD_BYTES / 1024 ** 3))

    module = get_provider(account.provider)
    if not hasattr(module, "upload"):
        raise CloudError("%s 暂不支持上传" % module.LABEL)

    job = {
        "id": uuid.uuid4().hex[:12],
        "account_id": account.id,
        "provider": account.provider,
        "path": absolute,
        "name": name or os.path.basename(absolute),
        "size": size,
        "sent": 0,
        "remote_dir": remote_dir,
        "status": "uploading",
        "error": "",
        "started_at": time.time(),
        "cancel": threading.Event(),
    }

    with _lock:
        _jobs[job["id"]] = job

    thread = threading.Thread(
        target=_run, args=(job, account, module), name="upload-%s" % job["id"],
        daemon=True)
    thread.start()
    return _payload(job)


def _run(job, account, module):
    def on_progress(sent):
        with _lock:
            job["sent"] = int(sent)

    try:
        # call_with：上传过程中 access_token 可能被换掉，凭据要落库
        call_with(account, lambda cred: module.upload(
            cred,
            job["path"],
            job["remote_dir"],
            on_progress=on_progress,
            cancel_event=job["cancel"],
        ))
    except CloudError as exc:
        with _lock:
            job["status"] = "failed"
            job["error"] = str(exc)
        repo.log_event(0, "上传失败（%s）：%s" % (module.LABEL, exc), "warn")
        return
    except Exception as exc:
        with _lock:
            job["status"] = "failed"
            job["error"] = "%s: %s" % (type(exc).__name__, exc)
        return

    with _lock:
        job["status"] = "done"
        job["sent"] = job["size"]


def get(job_id):
    with _lock:
        job = _jobs.get(job_id)
        return _payload(job) if job else None


def cancel(job_id):
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return False
        job["cancel"].set()
        job["status"] = "cancelled"
        return True


def list_jobs():
    with _lock:
        items = [_payload(job) for job in _jobs.values()]
    items.sort(key=lambda x: x["started_at"], reverse=True)
    return items


def clear_finished():
    """清掉已经结束的任务记录（只清内存，不影响文件）。"""
    with _lock:
        for job_id in [k for k, v in _jobs.items()
                       if v["status"] in ("done", "failed", "cancelled")]:
            _jobs.pop(job_id, None)
