"""上传任务表（网盘 / FTP-SFTP 共用）。

原来有两份几乎一样的实现（app/cloud/uploads.py、app/remote/uploads.py），
已经出现过不一致：状态字符串一个 "uploading" 一个 "running"、上限一个 32GB
一个 8GB、一个查过文件是否存在另一个没查、list_jobs 一个列全部一个只列运行中。
合并成一份，协议差异收缩成调用方传进来的一个执行函数。

为什么不复用 tasks 表：
- 下载任务有完整状态机（queued/downloading/paused/...），上传是即发即走的动作，
  塞进同一套状态机只会让两边都变复杂
- 上传进度只需要"跑了多少、成功没成功"，不需要断点续传
- 内存里存就够了：进程重启时上传中断，用户重新点一次即可，没什么可恢复的

几条规矩（都踩过坑）：
1. **终态只由工作线程写**。cancel() 只置事件，否则线程结束时会把 cancelled
   覆盖成 failed（旧 remote 版就是这样，取消后界面显示失败）。
2. **并发上限在这里**，不靠调用方自觉 —— 连点 20 个上传会把网盘/FTP 打爆，
   和"稳比快重要"的调度规矩不一致。
3. **入参校验抛 ValueError**，由各协议封装翻译成自己的异常类型（CloudError /
   RemoteError），API 层照旧映射成 400。
"""

import os
import threading
import time
import uuid

# 同时进行的上传数。上传是"用户主动点的动作"，但一次点 20 个仍然会把
# 网盘风控触发 / FTP 服务器踢连接，所以要有硬上限。
MAX_CONCURRENT = 2

# 单文件上限。上传没有断点续传，太大半路失败要从头来。
MAX_UPLOAD_BYTES = 32 * 1024 * 1024 * 1024

# 终态集合：进这里之后就不会再变了
FINISHED = ("done", "failed", "cancelled")

_jobs = {}
_lock = threading.Lock()
_slots = threading.Semaphore(MAX_CONCURRENT)


def start(kind, label, local_path, execute, remote_dir="",
          max_bytes=None, extra=None):
    """登记并启动一个上传任务，返回对外快照。

    execute(job, cancel_event, on_progress) 由调用方闭包提供：
    协议差异（网盘要 call_with 刷凭据、FTP 要先连服务器）全在里面。
    入参不合法时抛 ValueError。
    """
    absolute = os.path.abspath(local_path)
    if not os.path.isfile(absolute):
        raise ValueError("文件不存在：%s" % local_path)

    size = os.path.getsize(absolute)
    limit = max_bytes or MAX_UPLOAD_BYTES
    if size > limit:
        raise ValueError("文件超过上传上限（%.0f GB）" % (limit / 1024 ** 3))

    job = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        "label": label,
        "path": absolute,
        "name": os.path.basename(absolute),
        "size": size,
        "sent": 0,
        "remote_dir": remote_dir,
        "status": "uploading",
        "error": "",
        "started_at": time.time(),
        "finished_at": None,
        "cancel": threading.Event(),
        "extra": dict(extra or {}),
    }

    with _lock:
        _jobs[job["id"]] = job

    thread = threading.Thread(
        target=_run, args=(job, execute), name="upload-%s" % job["id"], daemon=True)
    thread.start()
    return _payload(job)


def _run(job, execute):
    def on_progress(sent, total=None):
        with _lock:
            job["sent"] = int(sent)
            if total:
                job["size"] = int(total)

    with _slots:
        try:
            execute(job, job["cancel"], on_progress)
        except Exception as exc:                     # noqa: BLE001
            cancelled = job["cancel"].is_set()
            with _lock:
                job["status"] = "cancelled" if cancelled else "failed"
                job["error"] = "已取消" if cancelled else str(exc)[:500]
                job["finished_at"] = time.time()
            if not cancelled:
                _log_warn("上传失败（%s）：%s" % (job["label"], exc))
            return

        with _lock:
            job["status"] = "done"
            job["sent"] = job["size"]
            job["finished_at"] = time.time()


def cancel(job_id):
    """请求取消。只置事件 —— 终态由工作线程写，避免被覆盖成 failed。"""
    with _lock:
        job = _jobs.get(job_id)
        if job is None or job["status"] in FINISHED:
            return False
        job["cancel"].set()
        return True


def get(job_id):
    with _lock:
        job = _jobs.get(job_id)
        return _payload(job) if job else None


def list_jobs(kind=None):
    with _lock:
        items = [_payload(job) for job in _jobs.values()
                 if kind is None or job["kind"] == kind]
    items.sort(key=lambda item: item["started_at"], reverse=True)
    return items


def clear_finished(kind=None):
    with _lock:
        for job_id in [k for k, v in _jobs.items()
                       if v["status"] in FINISHED
                       and (kind is None or v["kind"] == kind)]:
            _jobs.pop(job_id, None)


def _payload(job):
    data = {
        "id": job["id"],
        "kind": job["kind"],
        "label": job["label"],
        "path": job["path"],
        "name": job["name"],
        "size": job["size"],
        "sent": job["sent"],
        "remote_dir": job["remote_dir"],
        "status": job["status"],
        "error": job["error"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
    }
    data["percent"] = (round(min(100.0, job["sent"] * 100.0 / job["size"]), 1)
                       if job["size"] else 0.0)
    data.update(job["extra"])
    return data


def _log_warn(message):
    try:
        from app.db import repository as repo
        repo.log_event(0, message, "warn")
    except Exception:
        pass