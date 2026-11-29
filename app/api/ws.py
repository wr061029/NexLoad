"""WebSocket 进度推送。

方案 B：引擎线程往 registry 里写，这里的 async 循环每 300ms 读一次，
有变化就推。不用 asyncio.run_coroutine_threadsafe，也就不需要跨线程调度。

关键约束：uvicorn 必须 --workers 1。
多 worker 时客户端可能连到 A，而任务跑在 B 上，进度永远收不到 ——
这是这个架构唯一的硬性限制，写在 Dockerfile 和 README 里。
"""

import asyncio
import threading
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core import registry
from app.db import repository as repo
from app.security import sessions

router = APIRouter()

# 快照缓存。
#
# 每个 WebSocket 连接都自己 build 一次快照，就是每个连接每 300ms 查一次库。
# 开三个标签页 = 3 倍查询；关掉页面时 TCP 半开，连接还会存活一阵 —— 实测
# 几个僵死连接就能把 /api/overview 拖到 1.2 秒。
# 同一时刻所有连接看到的内容本来就该一样，缓存 250ms 把它们合并成一次查询。
SNAPSHOT_TTL = 0.25
_snapshot = {"at": 0.0, "data": None}
_snapshot_lock = threading.Lock()


def _build_snapshot():
    """带短缓存的快照。调用方线程不固定，所以加锁。"""
    now = time.time()
    with _snapshot_lock:
        cached = _snapshot["data"]
        if cached is not None and now - _snapshot["at"] < SNAPSHOT_TTL:
            return cached
        data = _collect_snapshot()
        _snapshot["at"] = now
        _snapshot["data"] = data
        return data


def _collect_snapshot():
    """同步函数，丢到线程池里跑，避免阻塞事件循环。"""
    items = []
    for task in repo.list_tasks():
        live = registry.get(task.id)
        downloaded = task.downloaded or 0
        total = task.total_size or 0
        speed = 0.0
        if live:
            downloaded = max(downloaded, live["done"])
            total = live["total"] or total
            speed = live.get("speed", 0.0)
        items.append({
            "id": task.id,
            "name": task.name,
            "status": task.status,
            # 探测阶段也在 downloading，但没有字节在动；前端据此显示"探测中"。
            # 只对 HTTP/FTP 这类"先探再下"的协议成立 —— BT 任务根本没有
            # fetch_url（它是交给 libtorrent 的），不加协议判断的话
            # 正在飞速下载的 BT 任务会一直被标成"探测中"。
            "phase": ("probing" if task.protocol in ("http", "https", "ftp", "sftp")
                      and task.status == "downloading"
                      and not task.fetch_url else task.status),
            "downloaded": downloaded,
            "total_size": total,
            "speed": round(speed, 1),
            "error": task.error or "",
        })
    return {"type": "tasks", "ts": int(time.time()), "items": items}


@router.websocket("/ws")
async def ws_progress(websocket: WebSocket):
    token = websocket.cookies.get(sessions.COOKIE_NAME) or \
        websocket.headers.get("x-api-token", "")

    if sessions.lookup(token) is None:
        await websocket.close(code=4401)
        return

    await websocket.accept()

    last = None
    try:
        while True:
            payload = await asyncio.to_thread(_build_snapshot)
            if payload != last:
                await websocket.send_json(payload)
                last = payload
            await asyncio.sleep(0.3)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
