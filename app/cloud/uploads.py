"""网盘上传任务：把本地文件传到网盘。

真正的任务表在 app/core/upload_jobs.py（和 FTP/SFTP 共用）。
这里只做两件事：把"网盘账号 + provider 模块"包成执行函数，
以及把通用层的 ValueError 翻译成 CloudError（API 层照旧映射成 400）。
"""

from app.cloud import call_with
from app.cloud import get as get_provider
from app.cloud.base import CloudError
from app.core import upload_jobs
from app.db import repository as repo


def start(account_id, local_path, remote_dir="", name=""):
    """登记并启动一个上传任务，返回任务快照。"""
    account = repo.get_cloud_account(account_id)
    if account is None:
        raise CloudError("网盘账号不存在")

    module = get_provider(account.provider)
    if not hasattr(module, "upload"):
        raise CloudError("%s 暂不支持上传" % module.LABEL)

    def execute(job, cancel_event, on_progress):
        # call_with：上传过程中 access_token 可能被换掉，凭据要落库
        call_with(account, lambda cred: module.upload(
            cred,
            job["path"],
            job["remote_dir"],
            on_progress=on_progress,
            cancel_event=cancel_event,
        ))

    try:
        return upload_jobs.start(
            "cloud", module.LABEL, local_path, execute,
            remote_dir=remote_dir,
            extra={"account_id": account.id, "provider": account.provider},
        )
    except ValueError as exc:
        raise CloudError(str(exc))


def get(job_id):
    job = upload_jobs.get(job_id)
    if job is None or job.get("kind") != "cloud":
        return None
    return job


def list_jobs():
    return upload_jobs.list_jobs("cloud")


def cancel(job_id):
    job = upload_jobs.get(job_id)
    if job is None or job.get("kind") != "cloud":
        return False
    return upload_jobs.cancel(job_id)


def clear_finished():
    upload_jobs.clear_finished("cloud")