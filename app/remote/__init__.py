"""FTP / SFTP 传输层的注册表。

加一种协议 = 在 app/remote 下加一个模块（提供 check/list_dir/size/download/upload），
然后在这里登记一行。
"""

from app.remote import ftp, sftp
from app.remote.base import RemoteError

PROTOCOLS = {
    ftp.PROTOCOL: ftp,
    sftp.PROTOCOL: sftp,
}

# 给前端渲染"选哪种协议"用
CATALOG = [
    {"protocol": ftp.PROTOCOL, "label": "FTP", "default_port": 21},
    {"protocol": sftp.PROTOCOL, "label": "SFTP", "default_port": 22},
]


def get(protocol):
    module = PROTOCOLS.get((protocol or "").strip().lower())
    if module is None:
        raise RemoteError("不支持的协议：%s（支持 %s）"
                          % (protocol, "、".join(PROTOCOLS)))
    return module


def catalog():
    return [dict(item) for item in CATALOG]


__all__ = [
    "PROTOCOLS",
    "RemoteError",
    "catalog",
    "get",
]
