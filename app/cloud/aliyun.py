"""阿里云盘适配器。

只做三件事：换 token、列目录、拿直链。下载交给 app/engines/http.py。

关于"官方开放平台"和"网页版接口"的区别，这里必须说清楚，因为它决定了
用户绑账号时要填什么：

**官方开放平台（本模块采用）**
    openapi.alipan.com，需要你在阿里云盘开放平台注册一个应用，
    拿到 client_id / client_secret，再走 OAuth 换出 refresh_token。
    合规、稳定，坏处是要注册。
**网页版接口（aligo 走的路线）**
    api.aliyundrive.com，用网页客户端内置的 client_id，refresh_token 从
    网页登录态取。不用注册，但属于非官方用法，随时可能被限速或改接口。
    本项目不内置这种方式——把人家客户端的凭据硬编码进来，既不透明也不稳。

所以：CREDENTIAL_FIELDS 里要求 client_id / client_secret / refresh_token。
"""

import hashlib
import time

from app.cloud.base import (
    CloudError,
    TokenCache,
    http_json,
    load_credential,
)

PROVIDER = "aliyun"
LABEL = "阿里云盘"

# 开放平台的地址。单独抽成常量，方便排查和测试时替换。
BASE_URL = "https://openapi.alipan.com"
AUTH_URL = "https://openapi.alipan.com/oauth/access_token"

CREDENTIAL_FIELDS = [
    {
        "key": "client_id",
        "label": "应用 AppId",
        "placeholder": "在阿里云盘开放平台创建应用后获得",
        "required": True,
        "secret": False,
    },
    {
        "key": "client_secret",
        "label": "应用 AppSecret",
        "placeholder": "创建应用时显示一次，注意保存",
        "required": True,
        "secret": True,
    },
    {
        "key": "refresh_token",
        "label": "refresh_token",
        "placeholder": "完成一次 OAuth 授权后拿到的 refresh_token",
        "required": True,
        "secret": True,
    },
]

_tokens = TokenCache()


def _cache_key(cred):
    # 同一个 client + 用户才有意义；不要拿 refresh_token 明文当键
    raw = (cred.get("client_id", "") + "|" + cred.get("refresh_token", "")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _require(cred):
    missing = [f["key"] for f in CREDENTIAL_FIELDS
               if f["required"] and not cred.get(f["key"])]
    if missing:
        raise CloudError("缺少必填项：%s（阿里云盘需要开放平台应用凭据）"
                         % "、".join(missing))


def access_token(cred, force=False):
    """换一个可用的 access_token。"""
    _require(cred)
    key = _cache_key(cred)
    if not force:
        cached = _tokens.get(key)
        if cached:
            return cached

    body = {
        "grant_type": "refresh_token",
        "client_id": cred["client_id"],
        "client_secret": cred["client_secret"],
        "refresh_token": cred["refresh_token"],
    }
    payload = http_json("POST", AUTH_URL, json_body=body)

    token = payload.get("access_token")
    if not token:
        raise CloudError("阿里云盘没有返回 access_token：%s" % payload)

    _tokens.put(key, token, payload.get("expires_in", 7200))

    # 有些流程会返回新的 refresh_token，得让上层存回去
    if payload.get("refresh_token") and payload["refresh_token"] != cred.get("refresh_token"):
        cred["refresh_token"] = payload["refresh_token"]
    return token


def _auth_headers(cred, force=False):
    return {"Authorization": "Bearer %s" % access_token(cred, force=force)}


def _post(cred, path, body, force=False, _retried=False):
    """带 token 的 POST。令牌过期（401/403）就强制刷新一次再试。"""
    url = BASE_URL + path
    try:
        return http_json("POST", url, headers=_auth_headers(cred, force), json_body=body)
    except CloudError as exc:
        text = str(exc)
        if not _retried and ("401" in text or "403" in text or "InvalidParameter" in text):
            _tokens.drop(_cache_key(cred))
            return _post(cred, path, body, force=True, _retried=True)
        raise


def check(cred):
    """校验凭据，顺便把 drive_id 取回来存进凭据里。"""
    cred = load_credential(cred)
    payload = _post(cred, "/adrive/v1.0/user/getDriveInfo", {})
    drive_id = payload.get("resource_drive_id") or payload.get("backup_drive_id") or ""
    if not drive_id:
        raise CloudError("阿里云盘没有返回 drive_id，凭据可能不完整")

    cred["drive_id"] = drive_id
    return {
        "ok": True,
        "name": payload.get("user_name") or payload.get("name") or "阿里云盘",
        "drive_id": drive_id,
        # 调用方负责把更新后的 credential 存回数据库
        "credential": cred,
    }


def list_files(cred, parent_id="root", limit=100, marker=""):
    """列目录。返回 (文件列表, 下一页 marker)。"""
    cred = load_credential(cred)
    drive_id = cred.get("drive_id")
    if not drive_id:
        info = check(cred)
        cred = info["credential"]
        drive_id = info["drive_id"]

    body = {
        "drive_id": drive_id,
        "parent_file_id": parent_id or "root",
        "limit": min(max(int(limit), 1), 200),
        "order_by": "name",
        "order_direction": "ASC",
    }
    if marker:
        body["marker"] = marker

    payload = _post(cred, "/adrive/v1.0/openFile/list", body)

    items = []
    for raw in payload.get("items") or []:
        items.append({
            "file_id": raw.get("file_id", ""),
            "name": raw.get("name", ""),
            "is_dir": raw.get("type") == "folder",
            "size": int(raw.get("size") or 0),
            "updated_at": raw.get("updated_at", ""),
            "path": raw.get("name", ""),
        })
    return items, payload.get("next_marker", "")


def resolve(cred, file_id):
    """拿直链。返回 {"url", "headers", "filename", "size"}。

    调用方拿到后交给下载引擎；引擎里的 refresh_url 钩子会在直链过期时
    再调一次本函数（所以这里每次都必须真的去问网盘，不能缓存旧链接）。
    """
    cred = load_credential(cred)
    drive_id = cred.get("drive_id")
    if not drive_id:
        info = check(cred)
        cred = info["credential"]
        drive_id = info["drive_id"]

    body = {
        "drive_id": drive_id,
        "file_id": file_id,
        # 默认 4 小时。离线下载可能跑很久，太短会频繁刷新，太长有风险
        "expire_sec": 14400,
    }
    payload = _post(cred, "/adrive/v1.0/openFile/getDownloadUrl", body)

    url = payload.get("url")
    if not url:
        raise CloudError("阿里云盘没有返回下载地址：%s" % payload)

    # 阿里云盘的直链需要这些头，少一个就 403
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://www.alipan.com/",
    }
    return {
        "url": url,
        "headers": headers,
        "filename": payload.get("name", ""),
        "size": int(payload.get("size") or 0),
        "expires_at": int(time.time()) + 14400,
    }
