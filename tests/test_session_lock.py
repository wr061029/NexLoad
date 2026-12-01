"""数据库会话封装的边界行为。

这里测的不是业务，是"出错时不会把全局资源锁死"——
写锁一旦泄漏，之后所有写操作（进度落库、状态迁移、登录建会话）全部卡死，
而且表面上什么都看不出来。
"""

import threading

import pytest

from app.db import session as dbsession


def test_session_scope_releases_write_lock_when_new_session_fails(monkeypatch):
    """new_session() 抛异常时，全局写锁必须释放。

    改动前 acquire() 和 new_session() 都在 try 外面：
    建会话失败 → finally 不执行 → 锁永久被持有 → 整个服务写路径死锁。
    """

    def boom():
        raise RuntimeError("连接池炸了")

    monkeypatch.setattr(dbsession, "new_session", boom)

    with pytest.raises(RuntimeError):
        with dbsession.session_scope(write=True):
            pass  # pragma: no cover - 根本进不来

    # RLock 同线程可重入，必须换一个线程才能证明"锁真的被释放了"
    got = []

    def try_acquire():
        got.append(dbsession.write_lock.acquire(timeout=2))
        if got[-1]:
            dbsession.write_lock.release()

    thread = threading.Thread(target=try_acquire)
    thread.start()
    thread.join(timeout=5)

    assert got == [True], "写锁泄漏了：new_session 抛异常后锁没有被释放"


def test_session_scope_normal_use_still_works(client):
    """正常路径别被改动弄坏：读写各来一次。"""
    from app.db import repository as repo

    assert repo.all_settings() is not None
    with dbsession.session_scope(write=True) as s:
        assert s is not None