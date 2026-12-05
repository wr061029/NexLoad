"""所有 SQL 都写在这里。业务代码只调函数，不碰 session.query。

这样以后换表结构、加索引、迁 PostgreSQL，都只改这一个文件。
"""

import json

from sqlalchemy import func, select

from app.db.models import (
    CloudAccount,
    RemoteServer,
    Setting,
    Task,
    TaskEvent,
    TaskFile,
)
from app.db.session import session_scope


# ------------------------------------------------------------------ 任务

def create_task(source_url, fetch_url="", source_name="direct", name="",
                save_dir="", priority=50, threads=8, insecure=False,
                max_retries=3, status="queued", protocol="http",
                magnet="", torrent_blob=None, info_hash="",
                cloud_account_id=None, cloud_file_id="", cloud_path="",
                remote_server_id=None, remote_path=""):
    with session_scope(write=True) as s:
        task = Task(
            source_url=source_url,
            fetch_url=fetch_url,
            source_name=source_name,
            name=name or source_url.rsplit("/", 1)[-1] or "download",
            save_dir=save_dir,
            priority=priority,
            threads=threads,
            insecure=insecure,
            max_retries=max_retries,
            status=status,
            protocol=protocol,
            magnet=magnet,
            torrent_blob=torrent_blob,
            info_hash=info_hash,
            cloud_account_id=cloud_account_id,
            cloud_file_id=cloud_file_id,
            cloud_path=cloud_path,
            remote_server_id=remote_server_id,
            remote_path=remote_path,
        )
        s.add(task)
        s.flush()
        s.add(TaskFile(task_id=task.id, idx=0, rel_path=task.name))
        task_id = task.id
    return task_id


def get_task(task_id):
    with session_scope() as s:
        return s.get(Task, task_id)


def list_tasks(status=None, limit=None):
    with session_scope() as s:
        # id 作为次序兜底：created_at 在 SQLite 里只到秒，
        # 同一秒创建的两个任务光按时间排是不确定的。
        stmt = select(Task).order_by(Task.priority.desc(), Task.id.asc())
        if status:
            if isinstance(status, (list, tuple, set)):
                stmt = stmt.where(Task.status.in_(list(status)))
            else:
                stmt = stmt.where(Task.status == status)
        if limit:
            stmt = stmt.limit(limit)
        return list(s.scalars(stmt))


def list_queued(limit, protocols=None):
    with session_scope() as s:
        stmt = select(Task).where(Task.status == "queued")
        if protocols:
            stmt = stmt.where(Task.protocol.in_(list(protocols)))
        stmt = stmt.order_by(Task.priority.desc(), Task.id.asc()).limit(limit)
        return list(s.scalars(stmt))


def count_by_status(statuses):
    with session_scope() as s:
        stmt = select(func.count()).select_from(Task).where(Task.status.in_(list(statuses)))
        return int(s.scalar(stmt) or 0)


def update_task(task_id, **fields):
    if not fields:
        return
    with session_scope(write=True) as s:
        task = s.get(Task, task_id)
        if task is None:
            return
        for key, value in fields.items():
            if hasattr(task, key):
                setattr(task, key, value)


def delete_task(task_id):
    with session_scope(write=True) as s:
        task = s.get(Task, task_id)
        if task is not None:
            s.delete(task)


def log_event(task_id, message, level="info"):
    with session_scope(write=True) as s:
        s.add(TaskEvent(task_id=task_id, level=level, message=str(message)[:2000]))


# ------------------------------------------------------------------ BT 专用

def replace_task_files(task_id, name, total_size, rel_paths):
    """用种子里的文件列表替换任务的 task_files。

    HTTP 任务只有一行（idx=0）；BT 一个种子可能有几百个文件。
    """
    with session_scope(write=True) as s:
        task = s.get(Task, task_id)
        if task is None:
            return 0

        for row in s.scalars(select(TaskFile).where(TaskFile.task_id == task_id)):
            s.delete(row)

        for index, path in enumerate(rel_paths):
            s.add(TaskFile(task_id=task_id, idx=index, rel_path=str(path)))

        task.name = (name or task.name)[:255]
        task.file_count = len(rel_paths)
        if total_size:
            task.total_size = int(total_size)
        return len(rel_paths)


def set_bt_stats(task_id, peers=None, seeds=None, uploaded=None, info_hash=None):
    fields = {}
    if peers is not None:
        fields["peers"] = int(peers)
    if seeds is not None:
        fields["seeds"] = int(seeds)
    if uploaded is not None:
        fields["uploaded"] = int(uploaded)
    if info_hash:
        fields["info_hash"] = info_hash[:40]
    if fields:
        update_task(task_id, **fields)


def save_resume_blob(task_id, blob):
    with session_scope(write=True) as s:
        task = s.get(Task, task_id)
        if task is not None:
            task.resume_blob = blob


def get_blobs(task_id):
    """取回种子原始字节和 resume data（重启恢复用）。"""
    with session_scope() as s:
        task = s.get(Task, task_id)
        if task is None:
            return None, None
        return task.torrent_blob, task.resume_blob


def find_bt_task(info_hash):
    with session_scope() as s:
        return s.scalar(select(Task).where(Task.info_hash == info_hash))


def list_events(task_id, limit=100):
    with session_scope() as s:
        stmt = (select(TaskEvent)
                .where(TaskEvent.task_id == task_id)
                .order_by(TaskEvent.id.desc())
                .limit(limit))
        return list(reversed(list(s.scalars(stmt))))


# ------------------------------------------------------------------ 序列化

def to_dict(task, events=None):
    """给 API / WebSocket 用的扁平结构。"""
    if task is None:
        return None

    data = {
        "id": task.id,
        "name": task.name,
        "protocol": task.protocol,
        "source_url": task.source_url,
        "source_name": task.source_name,
        "status": task.status,
        "priority": task.priority,
        "save_path": task.save_path,
        "total_size": task.total_size or 0,
        "downloaded": task.downloaded or 0,
        "threads": task.threads,
        "retry_count": task.retry_count,
        "max_retries": task.max_retries,
        "error": task.error or "",
        "info_hash": task.info_hash or "",
        "file_count": task.file_count or 0,
        "peers": task.peers or 0,
        "seeds": task.seeds or 0,
        "uploaded": task.uploaded or 0,
        # 网盘任务：界面上要显示"来自哪个网盘、哪个账号"
        "cloud_account_id": task.cloud_account_id,
        "cloud_file_id": task.cloud_file_id or "",
        "cloud_path": task.cloud_path or "",
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
        "completed_at": _iso(task.completed_at),
    }
    if events is not None:
        data["events"] = [
            {"ts": _iso(e.ts), "level": e.level, "message": e.message}
            for e in events
        ]
    return data


def _iso(value):
    return value.isoformat(sep=" ", timespec="seconds") if value else None


# ------------------------------------------------------------------ 配置

def all_settings():
    with session_scope() as s:
        return {row.key: row.value for row in s.scalars(select(Setting))}


def get_setting(key, default=None):
    with session_scope() as s:
        row = s.get(Setting, key)
        return row.value if row is not None else default


def set_setting(key, value):
    """value 会被 JSON 序列化后存进去。"""
    payload = json.dumps(value, ensure_ascii=False)
    with session_scope(write=True) as s:
        row = s.get(Setting, key)
        if row is None:
            s.add(Setting(key=key, value=payload))
        else:
            row.value = payload


def set_settings(mapping):
    for key, value in mapping.items():
        set_setting(key, value)


# ------------------------------------------------------------------ 网盘账号

def create_cloud_account(provider, name, credential):
    """新增一个网盘账号。credential 是已经序列化好的 JSON 字符串。"""
    with session_scope(write=True) as s:
        account = CloudAccount(
            provider=provider,
            name=name or provider,
            credential=credential,
        )
        s.add(account)
        s.flush()
        account_id = account.id
    return account_id


def get_cloud_account(account_id):
    with session_scope() as s:
        return s.get(CloudAccount, account_id)


def list_cloud_accounts(provider=None):
    with session_scope() as s:
        stmt = select(CloudAccount).order_by(CloudAccount.id)
        if provider:
            stmt = stmt.where(CloudAccount.provider == provider)
        return list(s.scalars(stmt))


def update_cloud_account(account_id, **fields):
    with session_scope(write=True) as s:
        account = s.get(CloudAccount, account_id)
        if account is None:
            return False
        for key, value in fields.items():
            if hasattr(account, key):
                setattr(account, key, value)
        return True


def delete_cloud_account(account_id):
    with session_scope(write=True) as s:
        account = s.get(CloudAccount, account_id)
        if account is None:
            return False
        s.delete(account)
        return True


def tasks_of_cloud_account(account_id):
    """这个账号下还有多少任务。删账号前要看一眼，别把任务变成孤儿。"""
    with session_scope() as s:
        rows = s.scalars(
            select(Task).where(Task.cloud_account_id == account_id)
        ).all()
        return len(rows)

# ------------------------------------------------------------------ FTP / SFTP 服务器

def create_remote_server(protocol, name, host, port, username, credential,
                         base_path="/", tls=False, passive=True):
    with session_scope(write=True) as s:
        server = RemoteServer(
            protocol=protocol,
            name=name or "%s:%s" % (host, port),
            host=host,
            port=port,
            username=username,
            credential=credential,
            base_path=base_path or "/",
            tls=bool(tls),
            passive=bool(passive),
        )
        s.add(server)
        s.flush()
        server_id = server.id
    return server_id


def get_remote_server(server_id):
    with session_scope() as s:
        return s.get(RemoteServer, server_id)


def list_remote_servers():
    with session_scope() as s:
        return list(s.scalars(select(RemoteServer).order_by(RemoteServer.id)))


def update_remote_server(server_id, **fields):
    with session_scope(write=True) as s:
        server = s.get(RemoteServer, server_id)
        if server is None:
            return False
        for key, value in fields.items():
            if hasattr(server, key):
                setattr(server, key, value)
        return True


def delete_remote_server(server_id):
    with session_scope(write=True) as s:
        server = s.get(RemoteServer, server_id)
        if server is None:
            return False
        s.delete(server)
        return True


def tasks_of_remote_server(server_id):
    """这台服务器下还有多少任务。删服务器前要看一眼，别留孤儿任务。"""
    with session_scope() as s:
        rows = s.scalars(
            select(Task).where(Task.remote_server_id == server_id)
        ).all()
        return len(rows)


def active_sources(sources):
    """这批地址里，哪些已经有"还在队列/在跑"的任务了。

    批量下载合集时用来去重：同一个合集连点两次不该塞进两倍的任务。
    只算活跃状态 —— 失败/取消过的允许重新加。
    """
    values = [value for value in (sources or []) if value]
    if not values:
        return set()

    with session_scope() as s:
        rows = s.scalars(
            select(Task.source_url).where(
                Task.source_url.in_(values),
                Task.status.in_(("queued", "downloading", "paused")),
            )
        ).all()
        return set(rows)
