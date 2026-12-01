"""数据库连接。

单进程 + 单写入者：所有写操作先拿 write_lock。
SQLite 用了 WAL，读不会被写阻塞。

测试里调用 init_engine(临时路径) 就能换成独立的库。
"""

import os
import threading
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.models import Base

_engine = None
_SessionLocal = None

# 一把全局写锁。SQLite 只有一个写者，串行化最简单也最稳。
write_lock = threading.RLock()


def db_path():
    return os.path.join(settings.data_dir, "nexload.db")


def database_url(path=None):
    if path is None:
        path = db_path()
    return "sqlite:///" + os.path.abspath(path).replace("\\", "/")


def init_engine(path=None, create_schema=True):
    """建连接（可选建表）。可重复调用；已经初始化过又没指定新路径时直接返回。

    create_schema=False 时只建连接，表结构交给 alembic（生产启动走这条路）。
    测试里用默认的 True，省掉每个用例跑一次迁移的时间。
    """
    global _engine, _SessionLocal

    if path is None and _engine is not None:
        return _engine

    if path is None:
        path = db_path()

    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)

    _engine = create_engine(
        database_url(path),
        connect_args={"check_same_thread": False, "timeout": 15},
        pool_pre_ping=True,
        future=True,
    )

    @event.listens_for(_engine, "connect")
    def _set_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=15000")
        cur.close()

    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True)

    if create_schema:
        Base.metadata.create_all(_engine)

    return _engine


def get_engine():
    if _engine is None:
        init_engine()
    return _engine


def get_url():
    """当前真正连着的库的 URL。

    不要用 database_url() —— 那个是从 settings 现算的。初始化过后两者可能
    不一致（测试会把库指到临时路径），迁移必须对着实际连接的那个库跑。
    """
    return str(get_engine().url)


def new_session():
    if _SessionLocal is None:
        init_engine()
    return _SessionLocal()


@contextmanager
def session_scope(write=False):
    """一次数据库操作。

    write=True 时会拿全局写锁，避免并发写撞在一起。

    **new_session() 必须在 try 里面**：它可能抛异常（连接池 checkout 失败、
    pre-ping 失败、磁盘掉线）。如果它在 try 之外抛，下面的 finally 不会执行，
    全局写锁就被永久持有 —— 之后所有写操作（进度落库、状态迁移、登录建会话）
    全部死锁，而且看不出是谁拿着锁。
    """
    if write:
        write_lock.acquire()
    try:
        session = new_session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
    finally:
        if write:
            write_lock.release()
