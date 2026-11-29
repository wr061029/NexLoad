"""登录会话。

数据库里只存 token 的 sha256，即使库被读走也无法直接冒用。
token 本身放在 cookie 里。

为什么不用 JWT：单进程单用户，session 表一样简单，而且能真正注销、
能看"当前登录了几台设备"。JWT 那种"登出了但 token 还能用到过期"在这里是纯缺点。

内存里有一层 30 秒缓存：每个请求都查库并更新 last_seen 会把写锁占满，
而界面每秒会打几十个请求。
"""

import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from app.db.models import Session as SessionRow
from app.db.session import session_scope

COOKIE_NAME = "nexload_session"
SESSION_DAYS = 30
CACHE_TTL = 30.0

_cache = {}
_cache_lock = threading.Lock()


def _hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _cache_put(key, info):
    with _cache_lock:
        _cache[key] = (time.monotonic() + CACHE_TTL, info)


def _cache_drop(key=None):
    with _cache_lock:
        if key is None:
            _cache.clear()
        else:
            _cache.pop(key, None)


def create(ip="", user_agent=""):
    """新建会话，返回原始 token（只在这里出现一次）。"""
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    with session_scope(write=True) as s:
        s.add(SessionRow(
            token_hash=_hash(token),
            created_at=now,
            last_seen=now,
            expires_at=now + timedelta(days=SESSION_DAYS),
            ip=(ip or "")[:64],
            user_agent=(user_agent or "")[:255],
        ))
    return token


def lookup(token):
    """校验 token。有效则返回会话信息，否则 None。"""
    if not token:
        return None

    key = _hash(token)
    now_mono = time.monotonic()

    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now_mono:
            return hit[1]

    now = _utcnow()
    with session_scope(write=True) as s:
        row = s.scalar(select(SessionRow).where(SessionRow.token_hash == key))
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at < now:
            s.delete(row)
            return None
        row.last_seen = now
        row.expires_at = now + timedelta(days=SESSION_DAYS)
        info = {"id": row.id, "ip": row.ip}

    _cache_put(key, info)
    return info


def revoke(token):
    if not token:
        return
    key = _hash(token)
    _cache_drop(key)
    with session_scope(write=True) as s:
        s.execute(delete(SessionRow).where(SessionRow.token_hash == key))


def revoke_all():
    _cache_drop()
    with session_scope(write=True) as s:
        s.execute(delete(SessionRow))


def purge_expired():
    now = _utcnow()
    with session_scope(write=True) as s:
        s.execute(delete(SessionRow).where(SessionRow.expires_at < now))


def reset_cache():
    _cache_drop()
