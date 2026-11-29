"""FTP / SFTP 的公共部分。

和 app/cloud 的适配器不同，这里不需要"每家一套接口"：
FTP 和 SFTP 的差别只在连接方式和读取原语，**列目录 / 下载 / 上传的语义是一样的**。

所以约定一个最小接口，两个实现都提供：

    check(server)                     -> {"ok": bool, "latency_ms": int, "message": str}
    list_dir(server, path)            -> [{"name", "path", "is_dir", "size", "mtime"}]
    size(server, path)                -> int
    download(server, remote, local, on_progress, cancel_event)
    upload(server, local, remote_dir, on_progress, cancel_event)

server 是一个普通 dict（从数据库行拷出来的），不要直接传 ORM 对象：
传输过程可能持续几十分钟，抓着 ORM 对象会拖着 session 不放。
"""

import json


class RemoteError(Exception):
    """连接/传输失败。消息直接给用户看。"""


def load_credential(raw):
    """凭据可能是 JSON 字符串，也可能已经是 dict。对 dict 不拷贝。"""
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def dump_credential(cred):
    return json.dumps(cred or {}, ensure_ascii=False)


def as_server(row):
    """把数据库行整理成传输层要的 dict。"""
    return {
        "id": row.id,
        "protocol": (row.protocol or "ftp").lower(),
        "host": row.host or "",
        "port": int(row.port or (22 if row.protocol == "sftp" else 21)),
        "username": row.username or "",
        "credential": load_credential(row.credential),
        "base_path": row.base_path or "/",
        "tls": bool(row.tls),
        "passive": bool(row.passive),
    }


def join_path(parent, name):
    """拼远程路径。FTP 用 / 分隔，别用 os.path.join（Windows 会给你反斜杠）。"""
    parent = (parent or "/").replace("\\", "/")
    name = str(name or "").replace("\\", "/").strip("/")
    if not parent.endswith("/"):
        parent += "/"
    return parent + name


def safe_name(name):
    """从远程文件名里取出安全的本地文件名。

    远程服务器是别人管的，文件名里出现 "../" 或盘符完全可能 ——
    这里必须挡住，否则一个恶意服务器就能往下载目录外面写文件。
    """
    text = str(name or "").replace("\\", "/").split("/")[-1].strip()
    text = text.strip(" .")
    for bad in ('<', '>', ':', '"', '|', '?', '*'):
        text = text.replace(bad, "_")
    text = "".join(ch for ch in text if ord(ch) >= 32)
    if not text or text in (".", ".."):
        raise RemoteError("远程文件名不合法：%r" % name)
    return text[:200]
