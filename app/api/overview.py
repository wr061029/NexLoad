"""总览接口：给首页那张仪表盘供数。

这里只做聚合，不写业务逻辑。所有数字都必须是真的：
- 任务计数：查库
- 当前速度：registry 里各任务速度求和
- 速度历史：metrics 的采样环形缓冲
- 磁盘：shutil 直接问操作系统
- 内存/CPU/运行时长：psutil

宁可字段少一个，也不放假数 —— 界面上标着"68%"却查不到来源，
这种页面比没有页面更糟。
"""

import os
import platform
import shutil
import threading
import time

import psutil
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select

from app.core import metrics, registry
from app.db import session as dbsession
from app.db.models import Task

router = APIRouter(prefix="/api/overview", tags=["overview"])

# 总览接口结果的缓存时长。仪表盘上的数字不需要逐毫秒精确，
# 但每 5 秒被拉一次、每次要算 100ms 以上，稳住这点延迟很值。
OVERVIEW_TTL = 1.0
_overview_cache = {"at": 0.0, "window": None, "data": None}
_overview_lock = threading.Lock()

# psutil 的 cpu_percent(interval=None) 返回的是"上次调用以来"的占用，
# 第一次调用永远是 0。这里在导入时先打一次底，前端第一次拿到的才是真值。
psutil.cpu_percent(interval=None)

# 支持的窗口。用白名单而不是让前端随便传，避免有人传 100 年算出个空图。
WINDOWS = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
}

# 进程启动时刻，用来算运行时长
STARTED_AT = time.time()

# 哪些状态算"正在占着下载位"
ACTIVE_STATES = ("queued", "downloading", "verifying", "seeding", "paused")


def _counts():
    with dbsession.session_scope() as s:
        rows = s.execute(
            select(Task.status, func.count(Task.id)).group_by(Task.status)
        ).all()

    by_status = {status: count for status, count in rows}
    return {
        "total": sum(by_status.values()),
        "downloading": by_status.get("downloading", 0),
        "queued": by_status.get("queued", 0),
        "paused": by_status.get("paused", 0),
        "verifying": by_status.get("verifying", 0),
        "seeding": by_status.get("seeding", 0),
        "completed": by_status.get("completed", 0),
        "failed": by_status.get("failed", 0),
        "cancelled": by_status.get("cancelled", 0),
        "active": sum(by_status.get(s, 0) for s in ACTIVE_STATES),
    }


def _live_speed():
    """当前下载速度 = 各任务速度之和。

    只看 registry（内存），不查库。原因是这个函数会被采样线程每 10 秒调一次，
    而后台线程碰 SQLite 会跟主流程抢写锁 —— 测试环境里表现为整套用例
    越来越慢，最后卡死。速度这种高频数据就该从内存拿。

    过滤掉已完成的任务：registry 里的条目不会立刻消失，
    done 已经等于 total 的说明它结束了，不该继续算进"当前速度"。
    """
    snap = registry.snapshot()
    total = 0.0
    for item in snap.values():
        done = item.get("done", 0)
        size = item.get("total", 0)
        if size and done >= size:
            continue
        total += item.get("speed", 0) or 0
    return int(total)


def _disk(path):
    """下载目录所在磁盘的用量。

    下载目录可能还没建出来（首次启动、或者用户刚改过设置），
    这时沿着父目录往上找第一个存在的，量它所在的分区 ——
    总比返回 null 让界面空一块强。
    """
    target = os.path.abspath(path or ".")
    while target and not os.path.isdir(target):
        parent = os.path.dirname(target)
        if parent == target:
            break
        target = parent

    if not os.path.isdir(target):
        return None

    try:
        usage = shutil.disk_usage(target)
    except OSError:
        return None

    total = usage.total
    used = usage.used
    return {
        "path": target,
        "total": total,
        "used": used,
        "free": usage.free,
        "percent": round(used / total * 100, 1) if total else 0.0,
    }


def _read_system():
    memory = psutil.virtual_memory()
    try:
        # 只在采样线程里调用，每 10 秒一次。interval=None 的语义是
        # "距上次调用之间"，在单一调用方下正好等于最近 10 秒的占用。
        # 放进请求路径里反而会退化（实测一直返回 0.0），而且需要阻塞。
        cpu = psutil.cpu_percent(interval=None)
    except Exception:
        cpu = 0.0

    return {
        "uptime_seconds": int(time.time() - STARTED_AT),
        "cpu_percent": round(cpu, 1),
        "memory_percent": round(memory.percent, 1),
        "memory_used": int(memory.used),
        "memory_total": int(memory.total),
        "cpu_count": psutil.cpu_count(logical=True) or 0,
        "platform": platform.system(),
        "python": platform.python_version(),
    }


# 系统信息快照，由采样线程刷新；请求只读缓存，不阻塞、不抢锁
_system_cache = {}

# BT 统计快照，同样由采样线程刷新（stats() 实测要 80~90ms）
_bt_cache = {"stats": None}


def _system():
    return dict(_system_cache)


def _refresh_system():
    try:
        _system_cache.update(_read_system())
    except Exception:
        pass


def _bt_stats():
    """BT 侧的可选信息。没启用 BT 时返回 None，前端就不显示这一块。

    这里只读缓存：`manager.bt().stats()` 实测要 80~90ms，而这个接口
    每 5 秒被总览页拉一次，放在请求路径上等于每次都在等它。
    真正的刷新由采样线程做（见 _refresh_bt）。
    """
    return _bt_cache["stats"]


def _refresh_bt():
    """把 BT 统计挪到采样线程里算，请求时直接读。"""
    try:
        from app.core.task_manager import manager

        _bt_cache["stats"] = None if manager._bt is None else manager.bt().stats()
    except Exception:
        _bt_cache["stats"] = None


def sample_speed():
    """给 metrics 采样线程用：返回 (下载 B/s, 上传 B/s)。"""
    from app.core.task_manager import manager

    # 顺手刷新系统信息与 BT 统计，请求时就只剩读字典了
    _refresh_system()
    _refresh_bt()

    try:
        upload = manager.upload_rate()
    except Exception:
        upload = 0
    return _live_speed(), upload


# 导入时先算一次，避免接口在第一次采样前返回空
_refresh_system()

_sampler_started = False


def ensure_sampler():
    """惰性启动速度采样线程。重复调用无副作用。"""
    global _sampler_started
    if _sampler_started:
        return
    _sampler_started = True
    metrics.start(sample_speed)


def reset_sampler_state():
    """测试用：让下一次请求重新拉起采样线程。"""
    global _sampler_started
    _sampler_started = False


def reset_overview_cache():
    """任务状态一变就调一下，保证计数不会因为缓存而滞后。

    缓存只用来合并"同一秒内的重复轮询"，不该让用户看到过期的任务数。
    """
    with _overview_lock:
        _overview_cache.update(at=0.0, window=None, data=None)


@router.get("")
def overview(window: str = Query("1h")):
    if window not in WINDOWS:
        raise HTTPException(status_code=400, detail="window 只能是 %s"
                            % "、".join(WINDOWS))

    # 采样线程延迟到"真的有人看仪表盘"时才启动。
    # 以前放在 lifespan 里，结果是每个 TestClient 都会拉起一个后台线程，
    # 测试套件里几十次启停把它拖成了几分钟。
    ensure_sampler()

    # 总览页每 5 秒拉一次，但仪表盘上的数字本来就不是逐毫秒变化的。
    # 缓存 1 秒：多开几个标签页、或者连着点页面时，不会每次都重算一遍。
    now = time.time()
    with _overview_lock:
        cached = _overview_cache["data"]
        if (cached is not None and _overview_cache["window"] == window
                and now - _overview_cache["at"] < OVERVIEW_TTL):
            return cached

    from app.core.settings_store import get as get_setting

    download_dir = get_setting("download_dir")
    live = _live_speed()

    data = {
        "counts": _counts(),
        "speed": {
            # 采样间隔内算出来的，跟 WebSocket 推的瞬时值会有出入，属于正常
            "download": live,
            "history_latest": metrics.current()["down"],
        },
        "history": {
            "window": window,
            "step": metrics.SAMPLE_INTERVAL,
            "points": metrics.history(WINDOWS[window]),
        },
        "disk": _disk(download_dir),
        "system": _system(),
        "bt": _bt_stats(),
        "timestamp": int(time.time()),
        "pid": os.getpid(),
    }

    with _overview_lock:
        _overview_cache.update(at=time.time(), window=window, data=data)
    return data
