"""百度网盘适配器。

和其它网盘适配器一样：只换 token、列目录、拿直链，下载交给本地引擎。

**为什么百度必须自己注册应用**：百度网盘没有公开的、内置的第三方凭据。
官方接口（xpan）要求传 access_token，而 access_token 由 AppKey/SecretKey 换出来，
这对凭据必须来自你在百度网盘开放平台注册的应用。没有它只剩 cookie 逆向一条路，
既不合规也随时会废。

百度直链还有两个坑，代码里都处理了：
1. dlink 必须带 `User-Agent: pan.baidu.com`，否则 403
2. dlink 有效期很短（通常几小时），大文件靠引擎的 refresh_url 续命
"""

import hashlib
import re
import time
from urllib.parse import urlencode

from app.cloud.base import (
    CloudError,
    TokenCache,
    http_json,
    load_credential,
)

PROVIDER = "baidu"
LABEL = "百度网盘"

BASE_URL = "https://pan.baidu.com"
TOKEN_URL = "https://openapi.baidu.com/oauth/2.0/token"

CREDENTIAL_FIELDS = [
    {
        "key": "app_key",
        "label": "AppKey",
        "placeholder": "在百度网盘开放平台创建应用后获得",
        "required": True,
        "secret": False,
    },
    {
        "key": "secret_key",
        "label": "SecretKey",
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
    raw = (cred.get("app_key", "") + "|" + cred.get("refresh_token", "")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _require(cred):
    missing = [f["key"] for f in CREDENTIAL_FIELDS
               if f["required"] and not cred.get(f["key"])]
    if missing:
        raise CloudError("缺少必填项：%s（百度网盘需要开放平台应用凭据）"
                         % "、".join(missing))


# ------------------------------------------------------------------ OAuth 取 token
#
# 百度支持好几种授权模式，其中**授权码模式 + redirect_uri=oob** 最适合自建：
# 用户在浏览器里授权后，百度直接把 code 显示在页面上，复制回来就行 ——
# 不需要公网 IP、不需要回调服务器。设备码模式也好，但多一层轮询。

AUTHORIZE_URL = "https://openapi.baidu.com/oauth/2.0/authorize"
DEFAULT_SCOPE = "basic,netdisk"


def build_authorize_url(app_key, redirect_uri="oob", scope=DEFAULT_SCOPE):
    """生成授权链接。用户打开它完成授权后，页面上会显示一串 code。"""
    if not app_key:
        raise CloudError("缺少 AppKey")

    params = urlencode({
        "response_type": "code",
        "client_id": app_key,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "display": "page",
    })
    return AUTHORIZE_URL + "?" + params


def exchange_code(app_key, secret_key, code, redirect_uri="oob"):
    """用授权码换 refresh_token。

    这一步只在绑定时做一次；之后所有接口都用 refresh_token 换 access_token。
    """
    if not app_key or not secret_key:
        raise CloudError("缺少 AppKey / SecretKey")
    code = (code or "").strip()
    if not code:
        raise CloudError("缺少授权码（授权页面上显示的那串）")

    params = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": app_key,
        "client_secret": secret_key,
        "redirect_uri": redirect_uri,
    }
    payload = http_json("GET", TOKEN_URL, params=params)

    refresh_token = payload.get("refresh_token")
    if not refresh_token:
        raise CloudError("百度没有返回 refresh_token：%s" % payload)

    return {
        "refresh_token": refresh_token,
        "access_token": payload.get("access_token", ""),
        "expires_in": int(payload.get("expires_in") or 0),
        "scope": payload.get("scope", ""),
    }


def access_token(cred, force=False):
    _require(cred)
    key = _cache_key(cred)
    if not force:
        cached = _tokens.get(key)
        if cached:
            return cached

    params = {
        "grant_type": "refresh_token",
        "refresh_token": cred["refresh_token"],
        "client_id": cred["app_key"],
        "client_secret": cred["secret_key"],
    }
    payload = http_json("GET", TOKEN_URL, params=params)

    token = payload.get("access_token")
    if not token:
        raise CloudError("百度网盘没有返回 access_token：%s" % payload)

    _tokens.put(key, token, payload.get("expires_in", 2592000))

    if payload.get("refresh_token") and payload["refresh_token"] != cred.get("refresh_token"):
        cred["refresh_token"] = payload["refresh_token"]
    return token


def _get(cred, path, params, force=False, _retried=False):
    merged = dict(params)
    merged["access_token"] = access_token(cred, force=force)
    try:
        return http_json("GET", BASE_URL + path, params=merged)
    except CloudError as exc:
        text = str(exc)
        # -6 = 身份验证失败，token 过期
        if not _retried and ("401" in text or "-6" in text or "110" in text):
            _tokens.drop(_cache_key(cred))
            return _get(cred, path, params, force=True, _retried=True)
        raise


def check(cred):
    cred = load_credential(cred)
    payload = _get(cred, "/rest/2.0/xpan/nas", {"method": "uinfo"})
    return {
        "ok": True,
        "name": payload.get("baidu_name") or payload.get("netdisk_name") or "百度网盘",
        "credential": cred,
    }


def list_files(cred, parent_id="/", limit=100, marker=""):
    """列目录。百度的 parent_id 就是绝对路径，例如 /我的资源/电影。"""
    cred = load_credential(cred)
    start = int(marker or 0)

    payload = _get(cred, "/rest/2.0/xpan/file", {
        "method": "list",
        "dir": parent_id or "/",
        "start": start,
        "limit": min(max(int(limit), 1), 1000),
        "order": "name",
    })

    items = []
    for raw in payload.get("list") or []:
        items.append({
            "file_id": str(raw.get("fs_id", "")),
            "name": raw.get("server_filename", ""),
            "is_dir": int(raw.get("isdir") or 0) == 1,
            "size": int(raw.get("size") or 0),
            "updated_at": str(raw.get("server_mtime") or ""),
            "path": raw.get("path", ""),
        })

    next_marker = ""
    if len(items) >= int(limit) and items:
        next_marker = str(start + len(items))
    return items, next_marker


def resolve(cred, file_id):
    cred = load_credential(cred)

    payload = _get(cred, "/rest/2.0/xpan/multimedia", {
        "method": "filemetas",
        "fsids": "[%s]" % str(file_id).strip("[]"),
        "dlink": 1,
        "thumb": 0,
    })

    info = (payload.get("list") or [{}])[0]
    dlink = info.get("dlink")
    if not dlink:
        raise CloudError("百度网盘没有返回下载地址（可能是会员/权限限制）：%s" % payload)

    # dlink 有时带不对的域名，补上 https
    if dlink.startswith("http://"):
        dlink = "https://" + dlink[len("http://"):]

    return {
        "url": dlink,
        # 少了这个 UA 百度会直接 403 —— 这是最常见的踩坑点
        "headers": {"User-Agent": "pan.baidu.com"},
        "filename": "",
        "size": int(info.get("size") or 0),
        "expires_at": int(time.time()) + 21600,
    }


def parse_share_link(url):
    """从分享链接里抠出 share_id / 提取码。

    百度分享页本身要过一层验证（有时还有验证码），真正解析成文件 id
    需要模拟一整套请求。这里只做识别，把能不能支持说清楚：
    没把握的事不做假实现。
    """
    text = (url or "").strip()
    match = re.search(r"pan\.baidu\.com/s/([0-9A-Za-z_\-]+)", text)
    if not match:
        return None
    code = ""
    code_match = re.search(r"[?&]pwd=([0-9A-Za-z]{4})", text)
    if code_match:
        code = code_match.group(1)
    return {"share_id": match.group(1), "code": code}
