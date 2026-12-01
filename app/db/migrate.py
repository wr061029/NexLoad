"""数据库迁移入口。

启动时调用 ensure_schema()，它处理两种情况：

1. 全新库 —— 直接 alembic upgrade head，由迁移脚本建表。
2. 老库（阶段 2/3 用 create_all 建的）—— 有表但没有 alembic_version，
   这种库里有用户真实的下载记录，绝不能重建。做法是 stamp head：
   认可它就是最新结构，然后从这里开始记录版本。

只 stamp 不 upgrade 是关键：如果对老库跑 upgrade，它会从头 CREATE TABLE
然后因为「表已存在」直接报错，用户的数据库就卡住了。
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parents[2]


def database_url(path=None) -> str:
    if path is not None:
        return "sqlite:///" + str(path).replace("\\", "/")

    from app.config import settings

    return "sqlite:///" + str(Path(settings.data_dir) / "nexload.db").replace("\\", "/")


def alembic_config(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    # ConfigParser 会把 % 当插值语法；Windows 路径经 SQLAlchemy 编码后
    # 会变成 C%3A 这种形式，不转义会直接抛 ValueError。
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def _table_names(url: str):
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _column_names(url: str, table: str):
    engine = create_engine(url)
    try:
        return {c["name"] for c in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def _base_revision(cfg):
    try:
        return ScriptDirectory.from_config(cfg).get_base()
    except Exception:
        return None


def _known_revision_markers():
    """从最新往旧排的"结构特征 → 对应版本"清单。

    stamp 时不能一律 stamp head：老库可能停在中间某个版本，跳过的迁移
    就永远不会补上（比如停在 BT 时代的老库没有 cloud / remote 的列，
    stamp head 之后一 INSERT 就报 no such column，所有接口 500）。
    """
    return (
        # head：有 FTP/SFTP 的服务器表 + 任务上的 remote_server_id
        ("d7a1f2c93e10",
         lambda tables, cols: "remote_servers" in tables and "remote_server_id" in cols),
        # 网盘时代
        ("c3e5a71d4b28",
         lambda tables, cols: "cloud_accounts" in tables and "cloud_account_id" in cols),
        # BT 时代
        ("b9b9d9859f3c", lambda tables, cols: "info_hash" in cols),
    )


def ensure_schema(url=None) -> str:
    """把数据库升到最新结构。返回 created / upgraded / stamped(+upgraded)。

    三种情况：
    1. 空库 → 从头跑迁移
    2. 已经有 alembic_version → 正常 upgrade
    3. 有表但没有 alembic_version（create_all 时代的老库）→
       按**实际结构**判断它停在哪个版本：stamp 到那个版本，再把后面的迁移补上。
       只判断"有没有 info_hash"是不够的 —— 那只证明它到了 BT 时代，
       后面的 cloud / remote 迁移会被 stamp head 直接跳过。
    """
    url = url or database_url()
    cfg = alembic_config(url)

    tables = _table_names(url)

    if not tables:
        command.upgrade(cfg, "head")
        return "created"

    if "alembic_version" in tables:
        command.upgrade(cfg, "head")
        return "upgraded"

    # 老库（create_all 建的）：先认它停在哪个版本
    columns = _column_names(url, "tasks")
    for revision, matches in _known_revision_markers():
        if matches(tables, columns):
            if revision == _head_revision(cfg):
                command.stamp(cfg, "head")
                return "stamped"
            command.stamp(cfg, revision)
            command.upgrade(cfg, "head")
            return "stamped+upgraded"

    base = _base_revision(cfg)
    if base:
        command.stamp(cfg, base)
        command.upgrade(cfg, "head")
        return "stamped+upgraded"

    command.stamp(cfg, "head")
    return "stamped"


def _head_revision(cfg):
    """当前迁移链的 head 版本号。"""
    try:
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:
        return None
