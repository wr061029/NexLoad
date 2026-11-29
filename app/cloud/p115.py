"""115 网盘适配器。

为什么选 115：它是目前唯一**不需要开发者身份、不需要应用审核**就能访问
整个网盘的大厂网盘 —— 用网页登录后拿到的 cookie 就能开工。
阿里云盘的个人开发者申请已经关闭，百度要实名认证，115 什么审核都不要。

和别的适配器一样：只负责列目录和拿直链，下载交给 app/engines/http.py。

凭据是网页登录后的 cookie，四个字段：
    UID / CID / SEID / KID
用户从浏览器开发者工具里整段复制即可，这里接受完整的 cookie 字符串。

注意（下面这些常量是按 115 网页版的公开接口写的）：
- 接口在 webapi.115.com，需要带 Referer: https://115.com/
- 直链有时效（通常几小时），大文件靠引擎的 refresh_url 续命
- 风控较严：并发要低（默认 2），别用异常 UA
"""

import re

import requests

from app.cloud.base import (
    CloudError,
    http_json,
    load_credential,
)

PROVIDER = "p115"
LABEL = "115 网盘"

BASE_URL = "https://webapi.115.com"

CREDENTIAL_FIELDS = [
    {
        "key": "cookie",
        "label": "Cookie",
        "placeholder": ("整段 Cookie：F12 → Network → 刷新 → 点 115.com 请求 "
                        "→ Request Headers → 复制 Cookie 那一行"),
        "required": True,
        "secret": True,
    },
]

NOTES = ("不是复制单个字段，要整段 Cookie（含 UID/CID/SEID/KID 四个）。"
         "在 Network 面板的 Request Headers 里右键 Cookie 行选 Copy value，"
         "带不带 'Cookie:' 前缀都可以。")

# 这几个字段缺一个都调不通，提前检查比等 401 友好
REQUIRED_COOKIE_KEYS = ("UID", "CID", "SEID", "KID")

# 名单里出现这些时，说明 cookie 已经失效
_LOGIN_HINTS = ("登录", "验证", "token", "401", "405")


def _normalize_cookie(raw):
    """把用户粘进来的东西整理成标准 Cookie 串。

    浏览器里复制出来的形态很杂，这里都兜住：
    - 带着 "Cookie:" 前缀（从 Request Headers 整行复制）
    - 换行分隔（多行复制）
    - 前后多余空格、结尾分号
    """
    text = (raw or "").strip()
    if not text:
        raise CloudError("缺少 Cookie")

    # 去掉 "Cookie:" 前缀（大小写都认）
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):]

    # 换行 / 制表符统一变成分号分隔
    text = text.replace("\r", ";").replace("\n", ";").replace("\t", ";")

    # 去掉多余空白和空项
    chunks = [chunk.strip() for chunk in text.split(";")]
    chunks = [chunk for chunk in chunks if chunk]
    return "; ".join(chunks)


def _cookie_dict(raw):
    """把 "UID=x; CID=y; ..." 解析成字典。"""
    text = _normalize_cookie(raw)

    pairs = {}
    for chunk in text.split(";"):
        if "=" not in chunk:
            continue
        key, _, value = chunk.partition("=")
        pairs[key.strip()] = value.strip()
    return pairs


# 115 的接口对 UA 敏感：用自造的 UA 有时会被风控拦。
# 统一伪装成普通 Chrome，接口和 CDN 都用它。
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _headers(cred):
    cookie = _normalize_cookie(cred.get("cookie"))
    return {
        "Cookie": cookie,
        # 少了 Referer 115 会直接拒绝
        "Referer": "https://115.com/",
        "User-Agent": _BROWSER_UA,
    }


def _require(cred):
    raw = cred.get("cookie") or ""
    if not raw:
        raise CloudError("缺少必填项：Cookie")

    pairs = _cookie_dict(raw)
    missing = [key for key in REQUIRED_COOKIE_KEYS if not pairs.get(key)]
    if missing:
        raise CloudError("Cookie 里缺少 %s —— 需要整段 Cookie，"
                         "不是只复制其中一两个字段" % "、".join(missing))


def _get(cred, path, params, _retried=False):
    data = http_json("GET", BASE_URL + path, headers=_headers(cred), params=params)

    # 115 的接口几乎总是 HTTP 200，错误放在 body 里，必须自己判
    if data.get("state") is True:
        return data

    message = str(data.get("error") or data.get("errno") or "")
    if not _retried and any(hint in message for hint in _LOGIN_HINTS):
        # 一次重试没有意义（cookie 不会自己变好），但要把话说清楚
        raise CloudError("115 拒绝访问（%s）：Cookie 可能已过期，请重新复制" % message)
    raise CloudError("115 返回错误：%s" % (message or data))


def check(cred):
    """用最小的列目录请求试探 cookie 是否可用。"""
    cred = load_credential(cred)
    _require(cred)

    data = _get(cred, "/files", {
        "aid": 1, "cid": 0, "offset": 0, "limit": 1,
        "show_dir": 1, "format": "json",
    })
    count = data.get("count")
    return {
        "ok": True,
        "name": "115 网盘",
        "credential": cred,
        "files": int(count) if count else 0,
    }


def list_files(cred, parent_id="0", limit=100, marker=""):
    """列目录。parent_id 是目录的 cid，根目录是 0。"""
    cred = load_credential(cred)
    _require(cred)

    cid = str(parent_id or "0").strip() or "0"
    offset = int(marker or 0)

    data = _get(cred, "/files", {
        "aid": 1,
        "cid": cid,
        "offset": offset,
        "limit": min(max(int(limit), 1), 200),
        "show_dir": 1,
        "format": "json",
        "order": "user_ptime",
        "asc": 0,
    })

    items = []
    for raw in data.get("data") or []:
        # 115 的字段都很短：n=名字 s=大小 pc=pickcode ico=folder 表示目录
        is_dir = str(raw.get("ico")) == "folder" or not raw.get("pc")
        name = raw.get("n") or raw.get("name") or ""
        size = raw.get("s")

        items.append({
            # 文件用 pickcode（下载要用它），目录用 cid
            "file_id": str(raw.get("pc") or raw.get("cid") or ""),
            "name": name,
            "is_dir": bool(is_dir),
            "size": int(size) if str(size or "").isdigit() else 0,
            "updated_at": str(raw.get("t") or raw.get("te") or ""),
            "path": name,
        })

    next_marker = ""
    total = data.get("count")
    if total and offset + len(items) < int(total):
        next_marker = str(offset + len(items))

    return items, next_marker


def _resolve_two_step(cred, pickcode):
    """115 的真实下载流程是**三步**，实测出来的。

    1. GET /files/download?pickcode=X&dl=1
       → 回 {"file_url_302": "https://dl.115cdn.net/files/dl302?t=..."}
    2. GET 那个 dl302 地址
       → 回一个 Set-Cookie（名字是一串哈希，path 限定到文件目录，
         domain=.115cdn.net）**和** JSON 正文里的真直链
         {"file_url": "https://cdnfhnfile.115cdn.net/...?t=&k="}
    3. GET 真直链，**只带步骤 2 那个 cookie**

    第 3 步有个反直觉的地方：如果同时带上 115 的登录 cookie（UID/CID/SEID/KID），
    CDN 会返回 403 {"message":"no cookie value"}。实测只有"只带那个临时 cookie"
    才能拿到 206。所以这里必须精确地只放一个 Cookie。
    """
    first = _get(cred, "/files/download", {"pickcode": pickcode, "dl": 1})
    url302 = first.get("file_url_302") or first.get("file_url") or ""
    if not url302:
        raise CloudError("115 没有返回下载地址：%s" % first)

    try:
        resp = requests.get(url302, headers=_headers(cred), timeout=30,
                            allow_redirects=False)
    except requests.RequestException as exc:
        raise CloudError("访问 115 下载页失败：%s" % exc)

    # 真直链可能在 JSON 正文里（实测如此），也可能是 302 的 Location
    real_url = ""
    text = resp.text.strip()
    if text.startswith("{"):
        try:
            body = resp.json()
            real_url = body.get("file_url") or ""
        except ValueError:
            real_url = ""
    if not real_url:
        real_url = resp.headers.get("Location") or ""

    if not real_url:
        raise CloudError("115 下载页没有给出直链（HTTP %d）：%s"
                         % (resp.status_code, text[:120]))

    # Set-Cookie 里那个临时 cookie，路径和域名都限定在 CDN 上
    cookie_pairs = resp.cookies.get_dict()
    if not cookie_pairs:
        raise CloudError("115 下载页没有给出 CDN cookie，无法下载")

    token_cookie = "; ".join("%s=%s" % (k, v) for k, v in cookie_pairs.items())

    return {
        "url": real_url,
        # 只带这一个 cookie，绝不能把登录 cookie 混进来
        "headers": {
            "Cookie": token_cookie,
            "User-Agent": _BROWSER_UA,
        },
        "filename": first.get("file_name", ""),
        "size": int(first.get("file_size") or 0),
    }


def resolve(cred, file_id):
    """用 pickcode 换可供引擎直接下载的地址。

    返回的 headers 里带着 CDN 要求的临时 cookie —— 引擎会把它带到每个分片
    请求上。直链/ cookie 都会过期（实测 cookie 15 分钟），过期时引擎的
    refresh_url 会回调这里重新走一遍完整流程。
    """
    cred = load_credential(cred)
    _require(cred)

    pickcode = (file_id or "").strip()
    if not pickcode:
        raise CloudError("缺少 pickcode（文件的下载标识）")

    return _resolve_two_step(cred, pickcode)


def parse_cookie(text):
    """从浏览器复制的整段 cookie 里抠出关键字段（调试用）。"""
    pairs = _cookie_dict(text)
    return {key: ("******" if key in ("SEID", "KID") else value)
            for key, value in pairs.items()
            if re.match(r"^[A-Za-z_]+$", key)}


def upload(cred, local_path, remote_dir="", on_progress=None, cancel_event=None):
    """115 上传：暂未实现，原因写清楚。

    下载是"取一个链接"，上传是"把字节推到阿里云 OSS"。115 的上传走的是
    STS 临时凭据 + OSS 直传 + 回站登记三段：

        1. GET uplb.115.com/3.0/getuploadinfo.php
           → {"endpoint": "https://oss-cn-shenzhen.aliyuncs.com", ...}
        2. GET uplb.115.com/3.0/gettoken.php
           → {"AccessKeyId", "AccessKeySecret", "SecurityToken"}
        3. 用这套 STS 凭据向 OSS 上传（要自己实现 OSS 的签名 / POST policy）
        4. 回 115 登记文件，拿到 pickcode

    第 3 步是整个工作量的大头，而且 OSS 的签名细节要靠抓包对齐。
    没实现的事情不假装实现 —— 与其给一个"点了没反应"的按钮，不如直说。
    """
    raise CloudError(
        "115 上传暂未实现（需要 OSS STS 直传 + 签名）。"
        "目前可以先下后传的只有百度网盘。")
