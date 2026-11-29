"""GitHub 镜像源池。

一个 URL -> 若干候选地址。记住每个源"能不能用、多快"，失败后冷却一段时间
不再尝试，避免每次下载都在坏源上白等超时。

设计要点：
- 只有 github.com 才走镜像；别的域名一律直连，不做多余尝试。
- 直连排在最后：实测直连 GitHub 常常直接连接重置，先试它会白等十几秒。
- 健康状态放内存，进程重启后重测（可接受，因为本来就该重测）。
"""

import time
from urllib.parse import urlparse

from app.config import settings

OK_TTL = 120          # 探测成功的结果保留多久（秒）
FAIL_COOLDOWN = 300   # 失败后多久内不再尝试（秒）

_health = {}


def _key(name, host):
    """健康状态按「源 + 目标域名」分别记。

    为什么不能只按源名：直连下载 huaweicloud 成功，不代表直连 github.com
    也能用（实测 GitHub 直连经常连接重置）。混在一起记会让排序做出
    完全错误的判断。
    """
    return "%s|%s" % (name, (host or "").lower())


def _entry(key):
    return _health.setdefault(key, {"ok": None, "ms": 999999, "at": 0.0})


def mark_ok(name, host, ms):
    _health[_key(name, host)] = {"ok": True, "ms": int(ms), "at": time.time()}


def mark_fail(name, host):
    _health[_key(name, host)] = {"ok": False, "ms": 999999, "at": time.time()}


def is_usable(name, host, now=None):
    """这个源现在值不值得试。"""
    now = now or time.time()
    e = _entry(_key(name, host))
    if e["ok"] is None:
        return True                      # 没测过，试一次
    age = now - e["at"]
    if e["ok"]:
        return age < OK_TTL
    return age > FAIL_COOLDOWN


def rank(name, host):
    """用于排序：越小越优先。没测过的排在最后。"""
    return _entry(_key(name, host))["ms"]


def reset_health():
    _health.clear()


def _mirror_name(prefix):
    host = urlparse(prefix).hostname
    return host or prefix


def candidates(url, mirrors=None):
    """返回 [(name, full_url)]，按尝试顺序。

    非 GitHub：只有 [('direct', url)]
    GitHub：    [镜像1, 镜像2, ..., direct]
    """
    host = (urlparse(url).hostname or "").lower()
    if host != "github.com":
        return [("direct", url)]

    pool = settings.mirrors if mirrors is None else mirrors
    out = []
    for prefix in pool:
        prefix = (prefix or "").strip()
        if not prefix:
            continue
        if not prefix.endswith("/"):
            prefix += "/"
        out.append((_mirror_name(prefix), prefix + url))

    out.append(("direct", url))
    return out
