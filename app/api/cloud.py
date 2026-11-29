"""网盘接口：服务商列表、账号绑定、列文件、建任务。

三条规矩：
1. **凭据永不原样返回**。列表里 AppSecret / refresh_token 一律打码，
   只告诉前端"填过没有"。前端不需要明文，泄露面越小越好。
2. 绑定时立刻校验一次（真的去问网盘），不要等到下载时才发现 token 是坏的。
3. 删账号前检查还有没有任务引用，否则那些任务会变成永远失败的孤儿。
"""

import json

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.cloud import CloudError
from app.cloud import call_with as cloud_call
from app.cloud import catalog as provider_catalog
from app.cloud import dump_credential, get as get_provider, load_credential
from app.core import settings_store as store
from app.db import repository as repo

router = APIRouter(prefix="/api/cloud", tags=["cloud"])

# 网盘任务默认并发。刻意比普通 HTTP（8）低：并发拉满是封号的高危动作，
# 而离线下载本来就慢，稳比快重要。
DEFAULT_CLOUD_THREADS = 2


class AccountIn(BaseModel):
    provider: str
    name: str = ""
    credential: dict = Field(default_factory=dict)


class CloudTaskIn(BaseModel):
    account_id: int
    file_id: str
    name: str = ""
    path: str = ""
    size: int = 0
    threads: int | None = None


class AuthorizeIn(BaseModel):
    app_key: str


class UploadIn(BaseModel):
    account_id: int
    path: str
    remote_dir: str = "/"


class ExchangeIn(BaseModel):
    app_key: str
    secret_key: str
    code: str


def _mask(module, credential):
    """把凭据里标注为 secret 的字段打码后再给前端。"""
    data = load_credential(credential)
    secret_keys = {f["key"] for f in module.CREDENTIAL_FIELDS if f.get("secret")}
    out = {}
    for key, value in data.items():
        if key in secret_keys:
            out[key] = "********" if value else ""
        else:
            out[key] = value
    return out


def _account_payload(account):
    # 适配器可能已经被下线（比如某个网盘支持被移除），而库里还留着记录。
    # 这种情况下要能正常显示，不能让整个列表接口 500。
    try:
        module = get_provider(account.provider)
        label = module.LABEL
        credential = _mask(module, account.credential)
    except CloudError:
        label = "%s（已下线）" % account.provider
        credential = {}

    return {
        "id": account.id,
        "provider": account.provider,
        "provider_label": label,
        "name": account.name,
        "status": account.status or "",
        "checked_at": account.checked_at.isoformat() if account.checked_at else "",
        "credential": credential,
    }


def _load_account(account_id):
    account = repo.get_cloud_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    return account


@router.get("/providers")
def list_providers():
    """给前端渲染"选哪家网盘"的卡片和绑定表单。"""
    return {"items": provider_catalog()}


@router.post("/baidu/authorize")
def baidu_authorize(body: AuthorizeIn):
    """生成百度授权链接。

    用 redirect_uri=oob：用户授权后百度会把 code 直接显示在页面上，
    复制回来就行，不需要公网回调地址 —— 自建服务最省事的做法。
    """
    from app.cloud import baidu as baidu_adapter

    try:
        return {"url": baidu_adapter.build_authorize_url(body.app_key)}
    except CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/baidu/exchange")
def baidu_exchange(body: ExchangeIn):
    """用授权码换 refresh_token，省得用户自己去拼 HTTP 请求。"""
    from app.cloud import baidu as baidu_adapter

    try:
        return baidu_adapter.exchange_code(body.app_key, body.secret_key, body.code)
    except CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/accounts")
def list_accounts():
    return {"items": [_account_payload(a) for a in repo.list_cloud_accounts()]}


@router.post("/accounts", status_code=201)
def create_account(body: AccountIn):
    """绑定一个网盘账号。会真的去校验一次，校验不过不落库。"""
    try:
        module = get_provider(body.provider)
    except CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    credential = dict(body.credential or {})
    missing = [f["label"] for f in module.CREDENTIAL_FIELDS
               if f.get("required") and not credential.get(f["key"])]
    if missing:
        raise HTTPException(status_code=400, detail="缺少必填项：%s" % "、".join(missing))

    try:
        info = module.check(credential)
    except CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # check() 可能回写 drive_id 之类的东西
    merged = info.get("credential") or credential
    account_id = repo.create_cloud_account(
        provider=body.provider,
        name=body.name or info.get("name") or module.LABEL,
        credential=dump_credential(merged),
    )
    repo.update_cloud_account(account_id, status="ok")
    return _account_payload(_load_account(account_id))


@router.post("/accounts/{account_id}/check")
def check_account(account_id: int):
    """重新校验一次。换手机/掉登录状态时用得上。"""
    account = _load_account(account_id)
    module = get_provider(account.provider)

    try:
        # call_with 会把可能刷新过的 refresh_token 写回库
        info = cloud_call(account, lambda cred: module.check(cred))
    except CloudError as exc:
        repo.update_cloud_account(account_id, status=str(exc)[:32])
        return {"ok": False, "error": str(exc),
                "account": _account_payload(_load_account(account_id))}

    repo.update_cloud_account(account_id, status="ok")
    return {"ok": True, "account": _account_payload(_load_account(account_id))}


@router.delete("/accounts/{account_id}")
def delete_account(account_id: int):
    account = _load_account(account_id)

    used = repo.tasks_of_cloud_account(account_id)
    if used:
        raise HTTPException(
            status_code=409,
            detail="还有 %d 个任务在用这个账号，先删掉那些任务再解绑" % used)

    repo.delete_cloud_account(account_id)
    return {"ok": True, "provider": account.provider}


@router.get("/accounts/{account_id}/files")
def list_files(account_id: int, path: str = Query("root"), marker: str = Query("")):
    """列目录。path 的语义各网盘不同（115 是 cid，百度是绝对路径）。

    根目录统一用 "root" / 空值表示，由各适配器换成自己的写法：
    百度是 "/"，115 是 "0"。

    这里踩过坑：前端传 "root" 直接透给百度，百度不认识，返回 200 但列表为空
    —— 界面上就是"账号绑好了但看不到网盘"，而且没有任何报错。
    """
    account = _load_account(account_id)
    module = get_provider(account.provider)

    parent = (path or "").strip()
    if parent in ("", "root", "/"):
        parent = None          # 交给适配器用自己的根

    try:
        items, next_marker = cloud_call(
            account,
            lambda cred: module.list_files(cred, parent, marker=marker))
    except CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "provider": account.provider,
        "path": path or "root",
        "items": items,
        "next_marker": next_marker,
    }


@router.post("/tasks", status_code=201)
def create_cloud_task(body: CloudTaskIn):
    """从网盘文件建一个下载任务。

    注意存的是 file_id 而不是直链 —— 直链几小时就失效，
    存下来只会让任务在几小时后变成"永远失败"。
    """
    account = _load_account(body.account_id)
    module = get_provider(account.provider)

    if not body.file_id:
        raise HTTPException(status_code=400, detail="缺少文件 id")

    threads = body.threads or int(store.get("cloud_threads", DEFAULT_CLOUD_THREADS))
    threads = max(1, min(int(threads), 4))

    name = body.name or body.path.rsplit("/", 1)[-1] or module.LABEL

    task_id = repo.create_task(
        source_url=body.path or body.file_id,
        name=name,
        status="queued",
        protocol=account.provider,
        threads=threads,
        cloud_account_id=account.id,
        cloud_file_id=body.file_id,
        cloud_path=body.path,
    )
    repo.log_event(task_id, "已加入网盘下载队列（%s，%d 线程）"
                   % (module.LABEL, threads))

    # 立刻踢一次调度器：不然要等下一个 tick（最多 2 秒）任务才开始，
    # 而且测试里调度线程没启动，不踢就永远不动。
    from app.core.task_manager import manager
    manager.kick()

    return {"id": task_id, "threads": threads}


# ------------------------------------------------------------------ 上传
#
# 语义：把「文件管理」里已经下好的文件传回网盘。
# 上传在后台线程跑，接口立刻返回 job id，前端轮询进度。

@router.post("/upload", status_code=201)
def start_upload(body: UploadIn):
    from app.cloud import uploads
    from app.core import settings_store as store
    from pathlib import Path

    account = _load_account(body.account_id)
    module = get_provider(account.provider)

    if not hasattr(module, "upload"):
        raise HTTPException(status_code=400, detail="%s 暂不支持上传" % module.LABEL)

    # 路径必须落在下载目录内 —— 和文件管理接口同一套规矩，
    # 否则这个接口就成了"把服务器任意文件传上网盘"的通道。
    root = Path(store.get("download_dir")).resolve()
    try:
        target = (root / (body.path or "").lstrip("/")).resolve()
    except OSError:
        raise HTTPException(status_code=400, detail="路径无效")
    if target != root and root not in target.parents:
        raise HTTPException(status_code=400, detail="只能上传下载目录里的文件")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    try:
        return uploads.start(account.id, str(target), body.remote_dir)
    except CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/uploads")
def list_uploads():
    from app.cloud import uploads
    return {"items": uploads.list_jobs()}


@router.get("/upload/{job_id}")
def get_upload(job_id: str):
    from app.cloud import uploads
    job = uploads.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="上传任务不存在")
    return job


@router.post("/upload/{job_id}/cancel")
def cancel_upload(job_id: str):
    from app.cloud import uploads
    if not uploads.cancel(job_id):
        raise HTTPException(status_code=404, detail="上传任务不存在")
    return {"ok": True}
