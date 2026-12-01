"""FTP / SFTP 接口：服务器管理、列目录、建下载任务、上传。

和网盘接口一样的三条规矩：
1. 密码/私钥永不原样返回，列表里一律打码，只告诉前端"填过没有"。
2. 新增/修改时立刻连一次做校验，别等到下载时才发现密码错了。
3. 删服务器前检查还有没有任务，避免留下永远失败的任务。
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core import settings_store as store
from app.db import repository as repo
from app.remote import RemoteError
from app.remote import catalog as remote_catalog
from app.remote import get as get_remote
from app.remote.base import as_server, dump_credential, load_credential, safe_name
from app.remote import uploads as remote_uploads

router = APIRouter(prefix="/api/remote", tags=["remote"])

# FTP/SFTP 一个连接就是一次会话，开太多会被服务器踢。
# 和网盘一样给 2 个槽，稳稳当当比跑满强。
DEFAULT_REMOTE_THREADS = 2

SECRET = "********"


def _server_or_404(server_id):
    server = repo.get_remote_server(server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="服务器不存在")
    return server


def _payload(row):
    """给前端的服务器信息。密码/私钥换成掩码。"""
    cred = load_credential(row.credential)
    masked = {}
    for key in cred:
        if key in ("password", "private_key", "key_passphrase"):
            masked[key] = SECRET if cred[key] else ""
        else:
            masked[key] = cred[key]

    return {
        "id": row.id,
        "protocol": row.protocol,
        "name": row.name,
        "host": row.host,
        "port": int(row.port or 0),
        "username": row.username,
        "base_path": row.base_path or "/",
        "tls": bool(row.tls),
        "passive": bool(row.passive),
        "status": row.status or "unknown",
        "last_error": row.last_error or "",
        "last_latency": int(row.last_latency or 0),
        "checked_at": row.checked_at.isoformat() if row.checked_at else None,
        # 前端用它决定"留空 = 不修改"还是"必须重填"
        "credential": masked,
        "has_password": bool(cred.get("password")),
        "has_private_key": bool(cred.get("private_key")),
    }


def _merge_credential(existing, incoming):
    """合并凭据：前端把掩码原样提交回来时，保留数据库里的真值。"""
    old = load_credential(existing)
    new = dict(incoming or {})
    merged = dict(old)

    for key in ("password", "private_key", "key_passphrase"):
        if key in new:
            value = new.get(key)
            if value == SECRET:
                continue                    # 没改，保留旧值
            if value == "":
                merged.pop(key, None)       # 明确清空
            else:
                merged[key] = value

    for key, value in new.items():
        if key not in ("password", "private_key", "key_passphrase"):
            merged[key] = value

    return merged


class ServerIn(BaseModel):
    protocol: str = "ftp"
    name: str = ""
    host: str
    port: int = 0
    username: str = ""
    credential: dict = Field(default_factory=dict)
    base_path: str = "/"
    tls: bool = False
    passive: bool = True


class DownloadIn(BaseModel):
    path: str
    name: str = ""
    size: int = 0


class UploadIn(BaseModel):
    # 相对下载目录的文件路径（文件管理里已经存在的那个文件）
    path: str
    remote_dir: str = ""


def _normalize(body):
    protocol = (body.protocol or "ftp").strip().lower()
    if protocol not in ("ftp", "sftp"):
        raise HTTPException(status_code=400, detail="协议只能是 ftp 或 sftp")

    host = (body.host or "").strip()
    if not host:
        raise HTTPException(status_code=400, detail="没有填写主机地址")

    default_port = 22 if protocol == "sftp" else 21
    port = int(body.port or default_port)
    if not 1 <= port <= 65535:
        raise HTTPException(status_code=400, detail="端口必须在 1-65535 之间")

    base_path = (body.base_path or "/").strip() or "/"
    if not base_path.startswith("/"):
        base_path = "/" + base_path

    return {
        "protocol": protocol,
        "host": host,
        "port": port,
        "username": (body.username or "").strip(),
        "base_path": base_path,
        "tls": bool(body.tls) and protocol == "ftp",
        "passive": bool(body.passive),
        "name": (body.name or "").strip() or "%s:%d" % (host, port),
    }


# ------------------------------------------------------------------ 服务器

@router.get("/protocols")
def protocols():
    return {"items": remote_catalog()}


@router.get("/servers")
def list_servers():
    return {"items": [_payload(row) for row in repo.list_remote_servers()]}


@router.post("/servers", status_code=201)
def create_server(body: ServerIn):
    fields = _normalize(body)
    credential = _merge_credential("{}", body.credential)

    if fields["protocol"] == "sftp":
        if not credential.get("password") and not credential.get("private_key"):
            raise HTTPException(status_code=400, detail="SFTP 需要密码或私钥")
    elif not credential.get("password"):
        raise HTTPException(status_code=400, detail="FTP 需要密码")

    server_id = repo.create_remote_server(
        protocol=fields["protocol"],
        name=fields["name"],
        host=fields["host"],
        port=fields["port"],
        username=fields["username"],
        credential=dump_credential(credential),
        base_path=fields["base_path"],
        tls=fields["tls"],
        passive=fields["passive"],
    )

    # 建完立刻连一次：密码错了当场告诉用户，别等下载时才发现
    row = repo.get_remote_server(server_id)
    _check_and_save(row)

    return _payload(repo.get_remote_server(server_id))


@router.put("/servers/{server_id}")
def update_server(server_id: int, body: ServerIn):
    row = _server_or_404(server_id)
    fields = _normalize(body)
    merged = _merge_credential(row.credential, body.credential)

    repo.update_remote_server(
        server_id,
        protocol=fields["protocol"],
        name=fields["name"],
        host=fields["host"],
        port=fields["port"],
        username=fields["username"],
        credential=dump_credential(merged),
        base_path=fields["base_path"],
        tls=fields["tls"],
        passive=fields["passive"],
        status="unknown",
        last_error="",
    )

    _check_and_save(repo.get_remote_server(server_id))
    return _payload(repo.get_remote_server(server_id))


@router.delete("/servers/{server_id}")
def delete_server(server_id: int):
    _server_or_404(server_id)

    used = repo.tasks_of_remote_server(server_id)
    if used:
        raise HTTPException(
            status_code=409,
            detail="这台服务器上还有 %d 个任务，先删掉任务再删服务器" % used)

    repo.delete_remote_server(server_id)
    return {"ok": True}


def _check_and_save(row):
    """连一次并记录状态。失败也落库（状态=失败+原因），方便卡片显示。"""
    module = get_remote(row.protocol)
    server = as_server(row)

    try:
        info = module.check(server)
    except RemoteError as exc:
        repo.update_remote_server(
            row.id, status="failed", last_error=str(exc)[:300],
            last_latency=0, checked_at=_now())
        return {"ok": False, "error": str(exc)}

    repo.update_remote_server(
        row.id, status="ok", last_error="", last_latency=int(info.get("latency_ms") or 0),
        checked_at=_now())
    return {"ok": True, "latency_ms": int(info.get("latency_ms") or 0)}


def _now():
    """数据库里的时间统一用"naive UTC"，和任务系统保持一致。"""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.post("/servers/{server_id}/check")
def check_server(server_id: int):
    row = _server_or_404(server_id)
    result = _check_and_save(row)
    return {**result, "server": _payload(repo.get_remote_server(server_id))}


# ------------------------------------------------------------------ 浏览

@router.get("/servers/{server_id}/files")
def list_files(server_id: int, path: str = ""):
    row = _server_or_404(server_id)
    module = get_remote(row.protocol)
    server = as_server(row)

    target = (path or "").strip() or server["base_path"] or "/"
    if not target.startswith("/"):
        target = "/" + target

    try:
        items = module.list_dir(server, target)
    except RemoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "protocol": row.protocol,
        "path": target,
        "items": items,
    }


# ------------------------------------------------------------------ 下载

@router.post("/servers/{server_id}/download", status_code=201)
def create_download(server_id: int, body: DownloadIn):
    row = _server_or_404(server_id)

    remote_path = (body.path or "").strip()
    if not remote_path:
        raise HTTPException(status_code=400, detail="没有指定远程文件")

    name = safe_name(body.name or remote_path.rsplit("/", 1)[-1])

    from app.core.task_manager import manager

    # 和网盘任务一个套路：直接落库 + 唤醒调度器。
    # 存的是"哪台服务器 + 哪个路径"，不存密码也不存临时凭据。
    task_id = repo.create_task(
        source_url="%s://%s:%d%s" % (row.protocol, row.host, int(row.port or 0),
                                      remote_path),
        name=name,
        status="queued",
        protocol=row.protocol,
        threads=DEFAULT_REMOTE_THREADS,
        remote_server_id=row.id,
        remote_path=remote_path,
    )
    if body.size:
        repo.update_task(task_id, total_size=int(body.size))

    repo.log_event(task_id, "已加入 %s 下载队列（%s）"
                   % (row.protocol.upper(), row.name or row.host))
    manager.kick()

    return {"id": task_id, "name": name, "protocol": row.protocol,
            "remote_path": remote_path}


# ------------------------------------------------------------------ 上传

@router.get("/uploads")
def list_uploads():
    return {"items": remote_uploads.list_jobs()}


@router.post("/servers/{server_id}/uploads", status_code=201)
def create_upload(server_id: int, body: UploadIn):
    row = _server_or_404(server_id)

    from app.config import settings as cfg
    from pathlib import Path

    root = Path(cfg.download_dir).resolve()
    target = (root / (body.path or "")).resolve()

    # 只允许传下载目录里的文件：这是"把已下载的东西推回服务器"，
    # 不是任意文件浏览器
    if root not in target.parents and target != root:
        raise HTTPException(status_code=400, detail="路径不在下载目录里")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    remote_dir = (body.remote_dir or row.base_path or "/").strip() or "/"

    try:
        return remote_uploads.start(row.id, str(target), remote_dir)
    except RemoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/uploads/{job_id}")
def get_upload(job_id: str):
    job = remote_uploads.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="上传任务不存在")
    return job


@router.post("/uploads/{job_id}/cancel")
def cancel_upload(job_id: str):
    if not remote_uploads.cancel(job_id):
        raise HTTPException(status_code=404, detail="上传任务不存在")
    return {"ok": True}
