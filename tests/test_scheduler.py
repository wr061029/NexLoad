"""调度器的测试：并发上限、按协议分组、优先级、没有空位时不启动。

用假 manager，不碰网络，也不起真线程。
"""

import pytest

from app.core import settings_store as store
from app.core.scheduler import Scheduler
from app.db import repository as repo
from app.db import session as dbsession


class FakeManager:
    def __init__(self, running=0, running_bt=0):
        self.running = running
        self.running_bt = running_bt
        self.started = []

    def running_counts(self):
        return {"pull": self.running, "push": self.running_bt}

    def start(self, task_id):
        self.started.append(task_id)
        self.running += 1
        return True


@pytest.fixture
def db(tmp_path):
    dbsession.init_engine(str(tmp_path / "sched.db"))
    store.reset()
    store.put("max_tasks_http", 2)
    store.put("max_tasks_bt", 1)
    yield store
    store.reset()


def test_respects_http_cap(db):
    for i in range(5):
        repo.create_task("http://x/%d" % i)

    manager = FakeManager()
    started = Scheduler(manager).kick()

    assert started == 2
    assert len(manager.started) == 2


def test_no_slots_left(db):
    for i in range(3):
        repo.create_task("http://x/%d" % i)

    manager = FakeManager(running=2)      # HTTP 槽已满
    assert Scheduler(manager).kick() == 0
    assert manager.started == []


def test_priority_high_first(db):
    low = repo.create_task("http://x/low", priority=10)
    high = repo.create_task("http://x/high", priority=90)
    mid = repo.create_task("http://x/mid", priority=50)

    db.put("max_tasks_http", 2)
    manager = FakeManager()
    Scheduler(manager).kick()

    assert manager.started == [high, mid]
    assert low not in manager.started


def test_same_priority_fifo(db):
    first = repo.create_task("http://x/1", priority=50)
    second = repo.create_task("http://x/2", priority=50)

    db.put("max_tasks_http", 1)
    manager = FakeManager()
    Scheduler(manager).kick()

    assert manager.started == [first]
    assert second not in manager.started


def test_only_queued_are_picked(db):
    repo.create_task("http://x/a", status="paused")
    repo.create_task("http://x/b", status="completed")
    queued = repo.create_task("http://x/c", status="queued")

    manager = FakeManager()
    Scheduler(manager).kick()

    assert manager.started == [queued]


def test_bt_and_http_use_separate_slots(db):
    """BT 占满自己的槽时，HTTP 任务仍然能开始 —— 这是分组的意义。"""
    db.put("max_tasks_bt", 1)
    db.put("max_tasks_http", 2)

    repo.create_task("magnet:?xt=urn:btih:" + "a" * 40, protocol="bt")
    http_one = repo.create_task("http://x/1")
    http_two = repo.create_task("http://x/2")

    manager = FakeManager(running_bt=1)     # BT 槽已满
    Scheduler(manager).kick()

    assert manager.started == [http_one, http_two]


def test_bt_tasks_are_not_started_when_bt_cap_reached(db):
    db.put("max_tasks_bt", 1)

    repo.create_task("magnet:?xt=urn:btih:" + "b" * 40, protocol="bt")
    repo.create_task("magnet:?xt=urn:btih:" + "c" * 40, protocol="bt")

    manager = FakeManager(running_bt=1)
    Scheduler(manager).kick()

    assert manager.started == []
