"""WebSocket 进度推送。

关键约束：uvicorn 必须 --workers 1。
多 worker 时客户端可能连到 A，而任务跑在 B 上，进度永远收不到 ——
这是这个架构唯一的硬性限制，写在 Dockerfile 和 README 里。

为什么是"一个广播器 + 多个接收者"，而不是每个连接各自轮询：

之前每个连接跑一个 `while True: await asyncio.to_thread(_build_snapshot)`。
实测发现只要挂上一个连接，普通接口的中位延迟就从 1.9ms 涨到 90ms，
而且客户端不再读数据（标签页切到后台被节流）之后，
`send_json` 会一直等着，这个协程永远不退出 —— 关掉的页面还在后台
每 300ms 查一次库，几个僵死连接就能把整个服务拖慢。

现在：只有一个后台任务负责构建快照（带缓存）并广播，
连接本身只做两件事：注册自己、等断开。发送带超时，发不出去就踢掉。
"""

import asyncio
import threading
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api import deps
from app.core import registry
from app.db import repository as repo
from app.security import sessions

router = APIRouter()

# 快照缓存：同一时刻所有连接看到的内容本来就该一样
SNAPSHOT_TTL = 0.25
_snapshot = {"at": 0.0, "data": None}
_snapshot_lock = threading.Lock()

# 广播间隔与单次发送超时
TICK = 0.3
SEND_TIMEOUT = 2.0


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


class _Hub:
    """所有连接的集合 + 唯一的广播任务。"""

    def __init__(self):
        self.clients = set()
        self.task = None
        self.lock = threading.Lock()

    async def broadcast_loop(self):
        last = None
        while True:
            try:
                if self.clients:
                    payload = await asyncio.to_thread(_build_snapshot)
                    if payload != last:
                        await self._send_all(payload)
                        last = payload
                else:
                    # 没人连着就把缓存作废，下次有人连上时立刻拿到新数据
                    last = None
                await asyncio.sleep(TICK)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(TICK)

    async def _send_all(self, payload):
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_json(payload), timeout=SEND_TIMEOUT)
            except Exception:
                # 发送失败/超时：这个连接已经坏了（页面关了、标签页睡着了），
                # 直接踢掉，别让它继续占着广播时间
                self.clients.discard(ws)
                try:
                    await ws.close(code=1011)
                except Exception:
                    pass

    def add(self, ws):
        self.clients.add(ws)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.broadcast_loop())


_hub = _Hub()


@router.websocket("/ws")
async def ws_progress(websocket: WebSocket):
    # 网段白名单必须在这里再查一次：
    # @app.middleware("http") 只拦 HTTP 请求，WebSocket 握手根本不经过它。
    # 不补这一段的话，private 模式下公网来源（HTTP 会被 403）只要拿到有效
    # token 就能建 WebSocket —— 白名单等于只挡住了一半入口。
    if not deps.ip_allowed(deps.client_ip(websocket)):
        await websocket.close(code=4403)
        return

    token = websocket.cookies.get(sessions.COOKIE_NAME) or \
        websocket.headers.get("x-api-token", "")

    if sessions.lookup(token) is None:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    _hub.add(websocket)

    try:
        # 这里只等断开。收到的消息一律忽略（当前没有客户端指令）
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        _hub.clients.discard(websocket)
