"""FTP / SFTP 上传任务。

任务表在 app/core/upload_jobs.py（和网盘共用）。
这里只把"服务器 + 协议模块"包成执行函数，并把 ValueError 翻成 RemoteError。
"""

from app.db import repository as repo
from app.core import upload_jobs
from app.remote import RemoteError
from app.remote import get as get_remote
from app.remote.base import as_server


def start(server_id, local_path, remote_dir):
    row = repo.get_remote_server(server_id)
    if row is None:
        raise RemoteError("服务器已被删除")

    module = get_remote(row.protocol)
    server = as_server(row)

    def execute(job, cancel_event, on_progress):
        module.upload(server, job["path"], job["remote_dir"],
                      on_progress=on_progress, cancel_event=cancel_event)

    try:
        return upload_jobs.start(
            "remote",
            "%s %s" % (row.protocol.upper(), row.name or row.host),
            local_path,
            execute,
            remote_dir=remote_dir,
            extra={"server_id": server_id, "protocol": row.protocol},
        )
    except ValueError as exc:
        raise RemoteError(str(exc))


def get(job_id):
    job = upload_jobs.get(job_id)
    if job is None or job.get("kind") != "remote":
        return None
    return job


def list_jobs():
    return upload_jobs.list_jobs("remote")


def cancel(job_id):
    job = upload_jobs.get(job_id)
    if job is None or job.get("kind") != "remote":
        return False
    return upload_jobs.cancel(job_id)


def clear_finished():
    upload_jobs.clear_finished("remote")