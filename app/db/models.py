"""数据库表定义。

任务 -> 文件 是一对多（为将来 BT 一个种子多个文件准备）。
HTTP 任务永远只有一行 task_files。

注意：tasks.downloaded 是缓存字段，用于界面显示和排序；
分块进度的真相在 task_segments（由引擎的文件状态决定，不双写）。
"""

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer,
    LargeBinary, String, Text,
)
from sqlalchemy.orm import DeclarativeBase, relationship
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass


def _now():
    return func.now()


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True)

    name = Column(String(255), nullable=False, default="")
    protocol = Column(String(16), nullable=False, default="http")

    source_url = Column(Text, nullable=False)          # 用户输入的原始地址
    fetch_url = Column(Text, nullable=False, default="")   # 实际使用的地址（可能是镜像）
    source_name = Column(String(64), nullable=False, default="direct")

    status = Column(String(16), nullable=False, default="queued", index=True)
    priority = Column(Integer, nullable=False, default=50)

    save_dir = Column(Text, nullable=False, default="")
    save_path = Column(Text, nullable=False, default="")

    total_size = Column(BigInteger, nullable=False, default=0)
    downloaded = Column(BigInteger, nullable=False, default=0)

    etag = Column(String(255), nullable=False, default="")
    last_modified = Column(String(255), nullable=False, default="")
    block_size = Column(BigInteger, nullable=False, default=0)

    threads = Column(Integer, nullable=False, default=8)
    insecure = Column(Boolean, nullable=False, default=False)

    retry_count = Column(Integer, nullable=False, default=0)
    max_retries = Column(Integer, nullable=False, default=3)

    error = Column(Text, nullable=False, default="")

    # ---- BT 专用字段 ----
    # info_hash：libtorrent 里定位一个种子的键，也是去重依据
    info_hash = Column(String(40), nullable=False, default="", index=True)
    # 磁力链接原文（用 .torrent 添加时为空）
    magnet = Column(Text, nullable=False, default="")
    # .torrent 原始字节。重启后靠它把种子重新挂回去
    torrent_blob = Column(LargeBinary, nullable=True)
    # libtorrent 的 resume data（续传元信息），暂停/退出时写入
    resume_blob = Column(LargeBinary, nullable=True)
    # 种子里的文件数，界面显示「共 N 个文件」
    file_count = Column(Integer, nullable=False, default=0)
    # 实时的 peer / 种子数，用来回答"为什么慢"
    peers = Column(Integer, nullable=False, default=0)
    seeds = Column(Integer, nullable=False, default=0)
    uploaded = Column(BigInteger, nullable=False, default=0)

    # ---- 网盘专用字段 ----
    # 用哪个网盘账号（cloud_accounts.id）。为空表示普通 HTTP/BT 任务。
    cloud_account_id = Column(Integer, nullable=True, index=True)
    # 网盘里的文件 id。下载时靠它重新解析直链，
    # 所以绝不能把直链存进 source_url —— 那个明天就失效了。
    cloud_file_id = Column(Text, nullable=False, default="")
    # 给人看的网盘路径，例如 /我的资源/电影/xxx.mkv
    cloud_path = Column(Text, nullable=False, default="")

    created_at = Column(DateTime, server_default=_now())
    updated_at = Column(DateTime, server_default=_now(), onupdate=_now())
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    files = relationship("TaskFile", back_populates="task",
                         cascade="all, delete-orphan")
    events = relationship("TaskEvent", back_populates="task",
                          cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_tasks_status_priority", "status", "priority"),
    )


class TaskFile(Base):
    """一个任务里包含的文件。HTTP 任务只有 idx=0 这一行。"""

    __tablename__ = "task_files"

    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    idx = Column(Integer, nullable=False, default=0)

    rel_path = Column(Text, nullable=False, default="")
    size = Column(BigInteger, nullable=False, default=0)
    downloaded = Column(BigInteger, nullable=False, default=0)
    status = Column(String(16), nullable=False, default="queued")

    task = relationship("Task", back_populates="files")


class TaskSegment(Base):
    """分块进度。HTTP 分块任务每块一行；服务器不支持 Range 时为空。"""

    __tablename__ = "task_segments"

    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    file_id = Column(Integer, ForeignKey("task_files.id", ondelete="CASCADE"),
                     nullable=True)

    idx = Column(Integer, nullable=False, default=0)
    start_offset = Column(BigInteger, nullable=False, default=0)
    end_offset = Column(BigInteger, nullable=False, default=0)
    downloaded = Column(BigInteger, nullable=False, default=0)
    state = Column(String(16), nullable=False, default="idle")


class TaskEvent(Base):
    """任务级日志，界面上可以看单个任务发生了什么。"""

    __tablename__ = "task_events"

    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    ts = Column(DateTime, server_default=_now())
    level = Column(String(8), nullable=False, default="info")
    message = Column(Text, nullable=False, default="")

    task = relationship("Task", back_populates="events")


class Setting(Base):
    """键值配置。值是 JSON 字符串，读出来再解析。"""

    __tablename__ = "settings"

    key = Column(String(64), primary_key=True)
    value = Column(Text, nullable=False, default="")


class Session(Base):
    """登录会话。数据库里只存 token 的 sha256，不存明文。"""

    __tablename__ = "sessions"

    id = Column(Integer, primary_key=True)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    created_at = Column(DateTime, server_default=_now())
    last_seen = Column(DateTime, server_default=_now())
    expires_at = Column(DateTime, nullable=True)
    ip = Column(String(64), nullable=False, default="")
    user_agent = Column(Text, nullable=False, default="")


class CloudAccount(Base):
    """一个网盘账号。

    凭据以 JSON 存（阿里云盘：refresh_token；百度：access/refresh token），
    **不存明文密码** —— 这些网盘都不需要密码，只要有 token 就能下载。
    """

    __tablename__ = "cloud_accounts"

    id = Column(Integer, primary_key=True)
    # aliyun / baidu
    provider = Column(String(16), nullable=False, index=True)
    # 用户自己起的名字，多账号时区分（"我的阿里云盘"）
    name = Column(String(64), nullable=False, default="")
    # 凭据 JSON，见 app/cloud/*.py 里各 provider 的字段说明
    credential = Column(Text, nullable=False, default="{}")
    # 最近一次校验是否可用（空字符串=没校验过，ok=正常，其它=错误原因）
    status = Column(String(32), nullable=False, default="")
    # 最近使用/校验时间，用于界面显示"上次同步：…"
    checked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=_now())
    updated_at = Column(DateTime, server_default=_now(), onupdate=_now())
    user_agent = Column(String(255), nullable=False, default="")
