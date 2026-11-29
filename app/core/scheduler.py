"""调度器：决定哪些 queued 任务可以开始。

规则（都是刻意的，不是随意的）：
- 并发槽是全局的，上限 max_tasks。
- 暂停的任务不占槽：一暂停立刻释放，后面的任务马上能上。
- 只补空位，永不抢占：不会为了塞高优先级任务去杀掉正在下载的。
- 同优先级按创建时间 FIFO，老任务不会饿死。
"""

import logging
import threading

from app.core import states
from app.core.settings_store import get_int
from app.db import repository as repo

log = logging.getLogger("nexload.scheduler")


class Scheduler:
    def __init__(self, manager):
        self.manager = manager
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    def kick(self):
        """跑一轮调度。多次调用是安全的，重叠的调用会直接返回。"""
        if not self._lock.acquire(blocking=False):
            return 0
        try:
            return self._schedule_once()
        finally:
            self._lock.release()

    def _schedule_once(self):
        counts = self.manager.running_counts()

        started = 0
        # 按协议分组算并发槽：BT 任务动辄跑几小时，和 HTTP 共用槽会把
        # 一个小文件任务饿死。
        # 网盘单独一组：并发拉满是封号的高危动作，而且离线下载本来就慢，
        # 稳比快重要。默认只给 2 个槽。
        #
        # 网盘协议列表直接从适配器注册表取 —— 以前是手工写死的，
        # 加 WebDAV 时忘了同步，任务就永远停在 queued。
        try:
            from app.cloud import PROVIDERS as CLOUD_PROVIDERS
            cloud_protocols = tuple(CLOUD_PROVIDERS)
        except Exception:
            cloud_protocols = ("aliyun", "baidu", "webdav")

        groups = (
            ("pull", ("http", "https", "ftp", "sftp"), get_int("max_tasks_http", 2)),
            ("push", ("bt", "magnet"), get_int("max_tasks_bt", 2)),
            ("cloud", cloud_protocols, get_int("max_tasks_cloud", 2)),
        )
        for kind, protocols, cap in groups:
            free = max(1, cap) - int(counts.get(kind, 0))
            if free <= 0:
                continue
            for task in repo.list_queued(free, protocols):
                if self.manager.start(task.id):
                    started += 1

        if started:
            log.debug("调度启动了 %d 个任务", started)
        return started

    # ------------------------------------------------------------ 后台心跳

    def start(self, interval=2.0):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, args=(interval,), name="scheduler", daemon=True)
        self._thread.start()

    def _loop(self, interval):
        while not self._stop.wait(interval):
            try:
                self.kick()
            except Exception:
                log.exception("调度轮询出错")

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    # ------------------------------------------------------------ 状态汇总

    def status_counts(self):
        counts = {}
        for status in states.ALL_STATUSES:
            counts[status] = repo.count_by_status([status])
        return counts
