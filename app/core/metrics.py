"""速度历史采样。

前端那张「下载速度趋势」图要有真数据，就得把速度记下来 ——
registry 里只有"此刻"的瞬时值，没有过去。

设计取舍：
- 只在内存里存，不落库。24 小时 × 每 10 秒一个点 = 8640 个点，
  约 200KB，重启丢掉可以接受（界面上会说明"本次运行"）。
  为一张图加一张表 + 一次迁移，收益不值。
- 采样交给一个守护线程，全部读操作加锁，写只追加。
"""

import threading
import time

SAMPLE_INTERVAL = 10.0        # 秒
MAX_AGE = 24 * 3600           # 只保留 24 小时

_lock = threading.Lock()
_points = []                  # [{"t": epoch 秒, "down": B/s, "up": B/s}]

_running = threading.Event()
_thread = None
_provider = None


def record(down, up):
    """追加一个采样点。"""
    now = time.time()
    with _lock:
        _points.append({"t": now, "down": int(down), "up": int(up)})
        cutoff = now - MAX_AGE
        # 点按时间有序，从头部裁掉过期的就行
        drop = 0
        while drop < len(_points) and _points[drop]["t"] < cutoff:
            drop += 1
        if drop:
            del _points[:drop]


def current():
    """最近一次采样的速度，没有就返回 0。"""
    with _lock:
        if not _points:
            return {"down": 0, "up": 0}
        last = _points[-1]
        return {"down": last["down"], "up": last["up"]}


def history(window_seconds, buckets=120):
    """取某段时间的速度历史，按桶降采样。

    返回的每个点是该桶内的峰值，比平均值更能反映"那会儿确实跑起来了"。

    点数不超过桶数时直接原样返回 —— 否则刚启动的十几秒里，
    几个采样点会被合并成 1 个点，图表看着像坏了。
    """
    now = time.time()
    start = now - window_seconds
    with _lock:
        raw = [p for p in _points if p["t"] >= start]

    if not raw:
        return []
    if len(raw) <= buckets:
        return [dict(p) for p in raw]

    span = max(1.0, now - start)
    bucket = span / buckets
    out = {}

    for point in raw:
        index = int((point["t"] - start) // bucket)
        slot = out.get(index)
        if slot is None:
            out[index] = {"t": point["t"], "down": point["down"], "up": point["up"]}
        else:
            slot["down"] = max(slot["down"], point["down"])
            slot["up"] = max(slot["up"], point["up"])
            slot["t"] = point["t"]

    return [out[i] for i in sorted(out)]


def reset():
    with _lock:
        _points.clear()


def start(provider, interval=SAMPLE_INTERVAL):
    """启动采样线程。provider() 返回 (下载 B/s, 上传 B/s)。"""
    global _thread, _provider
    if _thread is not None and _thread.is_alive():
        return

    _provider = provider
    _running.set()

    def loop():
        while _running.is_set():
            try:
                down, up = _provider() if _provider else (0, 0)
                record(down or 0, up or 0)
            except Exception:
                # 采样失败不能影响主流程
                pass
            _running.wait(interval)

    _thread = threading.Thread(target=loop, name="speed-sampler", daemon=True)
    _thread.start()


def stop():
    _running.clear()
    global _thread
    if _thread is not None:
        _thread.join(timeout=2)
        _thread = None
