"""进度汇总：同步线程写，异步端点读。

这是"同步内核 + WebSocket"之间的桥。

为什么不用 asyncio.run_coroutine_threadsafe：
    引擎是同步线程，要跨到事件循环得管 loop 的生命周期，写错会静默丢数据。
    这里反过来：线程只往一个加锁的 dict 里写字，async 那边每 200ms 读一次。
    代价是 200ms 延迟，对进度条完全无感，换来的是零并发心智负担。
"""

import threading
import time

_lock = threading.Lock()
_data = {}


def update(task_id, done, total, speed=None):
    now = time.time()
    with _lock:
        item = _data.get(task_id)
        if item is None:
            item = {"done": 0, "total": 0, "speed": 0.0, "at": now, "_t": now, "_b": 0}
            _data[task_id] = item

        # 速度用两次采样估算，比引擎内部即时值平滑
        if now - item["_t"] >= 0.5:
            delta = done - item["_b"]
            if delta >= 0:
                item["speed"] = delta / (now - item["_t"])
            item["_t"] = now
            item["_b"] = done

        item["done"] = done
        item["total"] = total
        item["at"] = now
        if speed is not None:
            item["speed"] = speed


def get(task_id):
    with _lock:
        item = _data.get(task_id)
        return dict(item) if item else None


def snapshot():
    with _lock:
        return {tid: dict(item) for tid, item in _data.items()}


def drop(task_id):
    with _lock:
        _data.pop(task_id, None)


def clear():
    with _lock:
        _data.clear()
