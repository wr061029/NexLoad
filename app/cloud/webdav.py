"""WebDAV 适配器（ALIST / CloudDrive2 / 群晖 / Nextcloud 通用）。

为什么要有这个而不是给每家网盘写一个适配器：
ALIST 这类服务已经把几十种网盘的适配维护好了，对外统一暴露 WebDAV。
我们只要会说 WebDAV，就一次接入阿里云盘、百度、115、夸克、群晖、Nextcloud……
而且**代码里不出现任何逆向凭据**，开源出去也干净。

和别的适配器一样，这里只负责"列目录 + 给出可下载的 URL + 认证头"，
下载仍然交给 app/engines/http.py（WebDAV 支持 Range，多线程续传照常工作）。

三个实测踩过的坑，都写在代码里了：
1. PROPFIND 的响应是 207，不是 200
2. href 是**百分号编码**的，中文名必须 unquote 才能显示
3. 清单第一项是目录自己，要跳过，否则会无限套娃
"""

import base64
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree

import requests

from app.cloud.base import CloudError, load_credential

PROVIDER = "webdav"
LABEL = "WebDAV / ALIST"

CREDENTIAL_FIELDS = [
    {
        "key": "base_url",
        "label": "WebDAV 地址",
        "placeholder": "http://127.0.0.1:5244/dav/（ALIST 默认路径是 /dav）",
        "required": True,
        "secret": False,
    },
    {
        "key": "username",
        "label": "用户名",
        "placeholder": "ALIST 的登录用户名，默认 admin",
        "required": False,
        "secret": False,
    },
    {
        "key": "password",
        "label": "密码",
        "placeholder": "ALIST 的登录密码",
        "required": False,
        "secret": True,
    },
]

NOTES = ("先在 ALIST 里挂好网盘，再把它的 WebDAV 地址填到上面。"
         "这样 NexLoad 不需要内置任何网盘的逆向接口。")

DAV_NS = {"d": "DAV:"}
TIMEOUT = 20


def _base(cred):
    url = (cred.get("base_url") or "").strip()
    if not url:
        raise CloudError("缺少 WebDAV 地址")
    if not url.lower().startswith(("http://", "https://")):
        raise CloudError("WebDAV 地址必须以 http:// 或 https:// 开头")
    return url.rstrip("/")


def _headers(cred):
    headers = {}
    username = cred.get("username") or ""
    password = cred.get("password") or ""
    if username:
        raw = ("%s:%s" % (username, password)).encode("utf-8")
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
    return headers


def _url(cred, rel_path):
    """把相对路径拼成完整 URL。中文名要百分号编码，否则 404。"""
    base = _base(cred)
    path = rel_path or "/"
    if not path.startswith("/"):
        path = "/" + path
    if path != "/":
        path = path.rstrip("/")
    return base + quote(path, safe="/")


def _request(cred, method, rel_path, headers=None, timeout=TIMEOUT):
    merged = dict(_headers(cred))
    merged.update(headers or {})
    url = _url(cred, rel_path)
    try:
        resp = requests.request(method, url, headers=merged, timeout=timeout)
    except requests.RequestException as exc:
        raise CloudError("连接 WebDAV 失败：%s" % exc)
    return resp


def _base_path(cred):
    """base_url 的路径部分，用来把 href 转成相对路径。"""
    return urlparse(_base(cred)).path.rstrip("/")


def _rel_from_href(cred, href):
    """href（可能带百分号编码）→ 相对 base 的路径。"""
    path = unquote(href)
    prefix = _base_path(cred)
    if prefix and path.startswith(prefix):
        path = path[len(prefix):]
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


def _text(node, tag):
    found = node.find(tag, DAV_NS) if node is not None else None
    return found.text if found is not None and found.text else ""


def _is_dir(node):
    restype = node.find("d:resourcetype", DAV_NS)
    if restype is None:
        return False
    return restype.find("d:collection", DAV_NS) is not None


def check(cred):
    """用 PROPFIND Depth 0 探一下根目录。207 才算通。"""
    cred = load_credential(cred)
    resp = _request(cred, "PROPFIND", "/", {"Depth": "0"})

    if resp.status_code == 401:
        raise CloudError("WebDAV 认证失败：用户名或密码不对")
    if resp.status_code == 404:
        raise CloudError("WebDAV 地址不对：%s 返回 404（ALIST 默认路径是 /dav）"
                         % _url(cred, "/"))
    if resp.status_code not in (200, 207):
        raise CloudError("WebDAV 返回 %d：%s" % (resp.status_code, resp.text[:120]))

    return {
        "ok": True,
        "name": "WebDAV",
        "credential": cred,
    }


def list_files(cred, parent_id="/", limit=0, marker=""):
    """列目录。parent_id 是相对 WebDAV 根目录的路径，例如 /阿里云盘/电影。"""
    cred = load_credential(cred)
    path = parent_id or "/"

    resp = _request(cred, "PROPFIND", path, {"Depth": "1"})

    if resp.status_code == 401:
        raise CloudError("WebDAV 认证失败：用户名或密码不对")
    if resp.status_code == 404:
        raise CloudError("路径不存在：%s" % path)
    if resp.status_code not in (200, 207):
        raise CloudError("WebDAV 返回 %d：%s" % (resp.status_code, resp.text[:120]))

    try:
        root = ElementTree.fromstring(resp.content)
    except ElementTree.ParseError as exc:
        raise CloudError("WebDAV 返回的不是合法 XML：%s" % exc)

    self_path = path.rstrip("/") or "/"
    items = []
    for node in root.findall("d:response", DAV_NS):
        href = _text(node, "d:href")
        if not href:
            continue

        rel = _rel_from_href(cred, href)
        # 第一项是目录自己，跳过 —— 不跳的话界面上会出现一个指向自己的条目
        if rel.rstrip("/") == self_path.rstrip("/"):
            continue

        propstat = node.find("d:propstat", DAV_NS)
        prop = propstat.find("d:prop", DAV_NS) if propstat is not None else None
        name = _text(prop, "d:displayname") or rel.rstrip("/").rsplit("/", 1)[-1]
        size_text = _text(prop, "d:getcontentlength")

        items.append({
            "file_id": rel,
            "name": name,
            "is_dir": _is_dir(prop),
            "size": int(size_text) if size_text.isdigit() else 0,
            "updated_at": _text(prop, "d:getlastmodified"),
            "path": rel,
        })

    items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    return items, ""


def resolve(cred, file_id):
    """给出下载地址和认证头。

    WebDAV 的 GET 天然支持 Range，所以引擎的多线程分片、断点续传、
    取消清理全都能照常工作，不需要任何特殊处理。
    """
    cred = load_credential(cred)
    if not file_id:
        raise CloudError("缺少文件路径")

    url = _url(cred, file_id)
    return {
        "url": url,
        "headers": _headers(cred),
        "filename": file_id.rstrip("/").rsplit("/", 1)[-1],
        "size": 0,
        "expires_at": 0,      # WebDAV 的链接不过期，不需要刷新
    }
