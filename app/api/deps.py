"""认证与访问控制的公共部分。

- 认证：cookie 里的会话 token（或 X-API-Token 头）
- 访问控制：按网段白名单判断，三档模式 private / any / custom
- 登录失败：按 IP 限速，防止脚本暴力试密码
"""

import ipaddress
import os
import threading
import time

from app.core import settings_store as store
from app.security import sessions

PRIVATE_NETS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
]

MAX_FAILS = 5
LOCK_BASE = 30          # 秒，超过阈值后翻倍
LOCK_MAX = 900


# ------------------------------------------------------------------ 环境变量逃生口

def access_mode():
    """环境变量优先于数据库。

    这是给「网段填错把自己锁在外面」准备的：设 NEXLOAD_ACCESS_MODE=any
    重启容器就能进来，进来以后再改回去。数据库里的值不动。
    """
    override = (os.environ.get("NEXLOAD_ACCESS_MODE") or "").strip().lower()
    if override in ("private", "any", "custom"):
        return override
    return store.get("access_mode", "private")


def trust_proxy():
    """是否信任 X-Forwarded-For。

    Docker + nginx 部署时用 NEXLOAD_TRUST_PROXY=1 打开；
    直接对外时必须关掉，否则谁都能伪造来源 IP 绕过网段白名单。
    """
    raw = os.environ.get("NEXLOAD_TRUST_PROXY")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(store.get("trust_proxy", False))


# ------------------------------------------------------------------ 客户端 IP

def client_ip(request):
    """取真实客户端 IP。

    只有 trust_proxy 打开时才看 X-Forwarded-For —— Docker 里 uvicorn 只绑
    127.0.0.1、由 nginx 转发，这时 XFF 是可信的。

    **取链尾而不是链首**：nginx 的 `$proxy_add_x_forwarded_for` 是"追加"语义，
    客户端自带 `X-Forwarded-For: 10.1.2.3` 时会变成 `10.1.2.3, <真实IP>`。
    取链首就等于取客户端可控的值 —— private 模式下伪造这个头就能通过网段白名单，
    登录限速也能靠轮换伪造值绕过。取链尾才是"自己这层代理写进去的真实来源"。
    （docker/nginx.conf 已改成覆盖式 `$remote_addr`，两处互为保险。）
    """
    if trust_proxy():
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    client = getattr(request, "client", None)
    if client and client.host:
        return client.host
    return ""


# ------------------------------------------------------------------ 网段判断

def ip_allowed(ip_text):
    mode = access_mode()

    if mode == "any":
        return True

    try:
        ip = ipaddress.ip_address(ip_text)
    except (ValueError, TypeError):
        # 拿不到合法 IP（比如 TestClient 的占位值）时按拒绝处理，
        # 测试里显式把 access_mode 设成 any。
        return False

    if mode == "custom":
        for cidr in store.get_list("access_cidrs"):
            try:
                net = ipaddress.ip_network(cidr, strict=False)
            except ValueError:
                continue
            if net.version == ip.version and ip in net:
                return True
        return False

    for net in PRIVATE_NETS:
        if net.version == ip.version and ip in net:
            return True
    return False


# ------------------------------------------------------------------ 认证

def request_token(request):
    token = request.cookies.get(sessions.COOKIE_NAME)
    if token:
        return token
    return request.headers.get("x-api-token", "")


def is_authenticated(request):
    return sessions.lookup(request_token(request)) is not None


# ------------------------------------------------------------------ 登录限速

_fails = {}          # ip -> {"count": int, "until": float}
_lock = threading.Lock()


def login_blocked(ip):
    with _lock:
        state = _fails.get(ip)
        if state and state["until"] > time.time():
            return round(state["until"] - time.time())
        return 0


def note_failure(ip):
    with _lock:
        state = _fails.setdefault(ip, {"count": 0, "until": 0.0})
        state["count"] += 1
        if state["count"] >= MAX_FAILS:
            over = state["count"] - MAX_FAILS
            wait = min(LOCK_MAX, LOCK_BASE * (2 ** over))
            state["until"] = time.time() + wait
        return state["count"]


def clear_failures(ip):
    with _lock:
        _fails.pop(ip, None)


def reset_rate_limit():
    with _lock:
        _fails.clear()
