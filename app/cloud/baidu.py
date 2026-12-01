"""百度网盘适配器。

和其它网盘适配器一样：列目录、拿直链、上传，下载交给本地引擎。

**为什么百度必须自己注册应用**：百度网盘没有公开的、内置的第三方凭据。
官方接口（xpan）要求传 access_token，而 access_token 由 AppKey/SecretKey 换出来，
这对凭据必须来自你在百度网盘开放平台注册的应用。没有它只剩 cookie 逆向一条路，
既不合规也随时会废。

百度直链还有两个坑，代码里都处理了：
1. dlink 必须带 `User-Agent: pan.baidu.com`，否则 403
2. dlink 有效期很短（通常几小时），大文件靠引擎的 refresh_url 续命
"""

import hashlib
import json
import re
import time
from urllib.parse import urlencode, urlparse

import requests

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
    """缓存键 = app_key + 账号标识，**不要**带上 refresh_token。

    为什么要账号标识：两个账号可以共用同一个开放平台应用（一家人共用一个
    注册应用很常见）。只按 app_key 做键，两账号会命中同一份缓存 —— A 刷新后
    缓存里是 A 的 access_token，B 的凭据过期时走缓存，就会以 A 的身份
    列目录/下载/上传，读到别人的网盘。

    为什么不能带 refresh_token：百度每次换 token 都会返回一个新的，
    把它算进键会导致"键每次都变 → 缓存永远命不中 → 每个请求都换一次 token"，
    很快就会触发百度的风控（实测报 "Trigger security policy"）。
    账号标识不随 token 轮换，两个要求都满足。
    """
    raw = "%s|%s" % (cred.get("app_key", ""), cred.get("account_marker", ""))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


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
    """取 access_token。

    优先用凭据里存着的那个（百度给的有效期是 30 天），其次用进程内缓存，
    最后才去换。**尽量少换**：换一次就消耗一个一次性 refresh_token，
    换太频繁会触发百度风控（实测 "Trigger security policy"）。
    """
    _require(cred)

    if not force:
        stored = str(cred.get("access_token") or "")
        expires_at = int(cred.get("access_expires_at") or 0)
        # 留 10 分钟余量，避免卡在过期边缘
        if stored and expires_at > time.time() + 600:
            return stored

        key = _cache_key(cred)
        cached = _tokens.get(key)
        if cached:
            return cached
    else:
        key = _cache_key(cred)

    params = {
        "grant_type": "refresh_token",
        "refresh_token": cred["refresh_token"],
        "client_id": cred["app_key"],
        "client_secret": cred["secret_key"],
    }
    try:
        payload = http_json("GET", TOKEN_URL, params=params)
    except CloudError as exc:
        text = str(exc)
        # 百度的 refresh_token 只能用一次。用过了就再也换不出来，
        # 只能让用户重新授权 —— 这个必须说清楚，不然会以为是凭据填错了。
        if "has been used" in text or "expired_token" in text:
            raise CloudError(
                "百度的 refresh_token 已经用过了（它是一次性的）。"
                "请到「网盘下载」页重新走一次授权，换一个新的 refresh_token。")
        if "security policy" in text.lower() or "风控" in text:
            raise CloudError(
                "百度触发了风控，暂时拒绝了请求（通常是换 token 太频繁）。"
                "等 10~30 分钟再试；这次修复后正常使用不会反复触发。")
        raise

    token = payload.get("access_token")
    if not token:
        raise CloudError("百度网盘没有返回 access_token：%s" % payload)

    expires_in = int(payload.get("expires_in") or 2592000)
    _tokens.put(key, token, expires_in)

    # 把 access_token 一起存进凭据：重启后直接用，不用再换一次
    cred["access_token"] = token
    cred["access_expires_at"] = int(time.time()) + expires_in

    # 百度每次换 token 都会给一个新的 refresh_token，旧的立刻作废。
    # 这里必须把新的写回 cred，调用方再负责落库（见 app/cloud/__init__.call_with）。
    if payload.get("refresh_token"):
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
            # 下载要用 fs_id（filemetas 接口只认它）
            "file_id": str(raw.get("fs_id", "")),
            # 但列目录要的是**绝对路径**，两者不能混用。
            # 前端进文件夹时用 nav_id，下载/建任务时用 file_id。
            "nav_id": raw.get("path", ""),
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

    # dlink 有时给的是 http，补成 https。
    # 只对百度自己的域名做这件事 —— 无差别升级会把本地/自建地址也改成 https。
    if dlink.startswith("http://"):
        host = urlparse(dlink).hostname or ""
        if "baidu" in host:
            dlink = "https://" + dlink[len("http://"):]

    # 直链本身还要过一层身份校验：只带 UA 会返回
    # {"error_code":31045,"error_msg":"user not exists"}。
    # 正确做法是把 access_token 拼到直链上（官方 SDK 就是这么干的）：
    #   dlink + "&access_token=<token>" + UA  →  206
    # 实测不需要网页 Cookie。
    token = access_token(cred)
    sep = "&" if "?" in dlink else "?"
    signed = "%s%saccess_token=%s" % (dlink, sep, token)

    return {
        "url": signed,
        # 少了这个 UA 百度会直接 403
        "headers": {"User-Agent": "pan.baidu.com"},
        "filename": "",
        "size": int(info.get("size") or 0),
        "expires_at": int(time.time()) + 21600,
    }


def parse_share_link(url):
    """从分享链接里抠出 share_id / 提取码。

    百度分享页要过一层验证（有时还有验证码），真正解析成文件 id 需要模拟
    一整套请求。这里只做识别：没把握的事不做假实现。
    """
    text = (url or "").strip()
    if not text:
        return None

    match = re.search(r"pan\.baidu\.com/s/([0-9A-Za-z_\-]+)", text)
    if not match:
        return None
    code = ""
    code_match = re.search(r"[?&]pwd=([0-9A-Za-z]{4})", text)
    if code_match:
        code = code_match.group(1)
    return {"share_id": match.group(1), "code": code}


# ------------------------------------------------------------------ 上传
#
# 百度官方的分片上传是三步（文档写明）：
#   1. precreate  告诉它要传什么：路径、大小、每个 4MB 块的 md5
#   2. superfile2 逐个分片上传
#   3. create     通知它拼起来
# 秒传：precreate 返回 return_type=2 时说明服务器已有同内容文件，直接跳过上传。

UPLOAD_BLOCK = 4 * 1024 * 1024

# 百度的 xpan 接口要认这个 UA；不带的话有些接口会返回残缺响应
API_HEADERS = {"User-Agent": "pan.baidu.com"}


def _normalize_remote_dir(remote_dir):
    """把用户填的目标目录规整成百度的绝对路径。

    前端的目录选择器给的是绝对路径，但用户也可能手填 "apps/NexLoad"。
    百度只认以 / 开头的路径，所以这里统一补上；顺手挡掉 ".."。
    """
    folder = str(remote_dir or "").replace("\\", "/").strip()
    if not folder:
        return ""

    # 前端的目录接口用不带斜杠的 "root" 表示根；但 "/root" 是真实存在的目录名，
    # 不能一起当成根（否则用户在 /root 里上传会跑到根目录去）
    if folder.lower() == "root":
        return ""

    if not folder.startswith("/"):
        folder = "/" + folder

    parts = [part for part in folder.split("/") if part]
    if any(part == ".." for part in parts):
        raise CloudError("目标目录不能包含 ..")

    return "/" + "/".join(parts) if parts else ""
SUPERFILE_URL = "https://d.pcs.baidu.com/rest/2.0/pcs/superfile2"


def _block_md5(text_path):
    """先算每块的 md5（上传前要一起提交）。"""
    digests = []
    with open(text_path, "rb") as handle:
        while True:
            chunk = handle.read(UPLOAD_BLOCK)
            if not chunk:
                break
            digests.append(hashlib.md5(chunk).hexdigest())
    return digests


def upload(cred, local_path, remote_dir="", on_progress=None, cancel_event=None):
    """把本地文件传到百度网盘。remote_dir 是网盘里的目录（默认 /）。"""
    import os

    cred = load_credential(cred)
    _require(cred)

    if not os.path.isfile(local_path):
        raise CloudError("文件不存在：%s" % local_path)

    name = os.path.basename(local_path)
    size = os.path.getsize(local_path)
    folder = _normalize_remote_dir(remote_dir)
    remote_path = "%s/%s" % (folder, name) if folder else "/%s" % name

    blocks = _block_md5(local_path)
    if not blocks:
        raise CloudError("空文件不支持上传")

    token = access_token(cred)
    common = {"access_token": token}

    # 1) precreate
    #
    # autoinit=1 是关键：不加它，百度只回 block_list 和 return_type，
    # **不返回 uploadid**，后面分片上传必然 400 param error。
    # 这个字段文档里不显眼，是实测出来才发现的。
    payload = http_json("POST", BASE_URL + "/rest/2.0/xpan/file", params={
        **common, "method": "precreate",
    }, headers=API_HEADERS, data={
        "path": remote_path,
        "size": str(size),
        "isdir": "0",
        "block_list": json.dumps(blocks),
        "rtype": "3",
        "autoinit": "1",
    })
    if payload.get("errno") not in (0, None):
        raise CloudError("预上传失败（errno=%s）：%s"
                         % (payload.get("errno"), payload))

    uploadid = payload.get("uploadid", "")
    # return_type=2 表示秒传：服务器已有同内容文件，不需要真的传
    if payload.get("return_type") == 2:
        _create_file(cred, remote_path, size, uploadid, blocks)
        if on_progress:
            on_progress(size)
        return {"path": remote_path, "seconds": True}

    if not uploadid:
        raise CloudError("百度没有返回 uploadid，无法继续上传：%s" % payload)

    # 2) 逐个分片上传
    sent = 0
    with open(local_path, "rb") as handle:
        for seq in range(len(blocks)):
            if cancel_event is not None and cancel_event.is_set():
                raise CloudError("上传已取消")
            chunk = handle.read(UPLOAD_BLOCK)
            if not chunk:
                break
            files = {"file": ("blob", chunk, "application/octet-stream")}
            params = {
                **common, "method": "upload", "type": "tmpfile",
                "path": remote_path, "uploadid": uploadid, "partseq": str(seq),
            }
            try:
                resp = requests.post(SUPERFILE_URL, params=params, files=files,
                                     headers=API_HEADERS, timeout=120)
            except requests.RequestException as exc:
                raise CloudError("分片上传失败：%s" % exc)
            if resp.status_code != 200:
                raise CloudError("分片 %d 上传失败（HTTP %d）" % (seq, resp.status_code))
            sent += len(chunk)
            if on_progress:
                on_progress(sent)

    # 3) create
    _create_file(cred, remote_path, size, uploadid, blocks)
    return {"path": remote_path, "seconds": False}


def _create_file(cred, remote_path, size, uploadid, blocks):
    payload = http_json("POST", BASE_URL + "/rest/2.0/xpan/file", params={
        "access_token": access_token(cred), "method": "create",
    }, headers=API_HEADERS, data={
        "path": remote_path,
        "size": str(size),
        "isdir": "0",
        "uploadid": uploadid,
        "block_list": json.dumps(blocks),
        "rtype": "3",
    })
    errno = payload.get("errno")
    if errno in (0, None):
        return

    # 百度这几个码很常见，翻译成人话，别让用户对着数字查文档
    hints = {
        -6: "身份验证失败，建议重新绑定账号",
        -7: "文件或目录名错误，或者无权访问",
        -8: "同名文件已存在",
        -9: "目标目录不存在",
        -10: ("百度拒绝了创建文件（errno=-10）。常见原因是短时间上传/重试太频繁"
              "被临时限流 —— 等几分钟再试通常就好了；"
              "如果一直失败，再去开放平台确认应用状态和上传配额。"),
    }
    hint = hints.get(errno, "创建文件失败（errno=%s）" % errno)
    raise CloudError("%s（文件：%s）" % (hint, remote_path))
