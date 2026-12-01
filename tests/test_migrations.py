"""数据库迁移的测试。

最关键的一条：迁移建出来的库，必须和 models.py 声明的结构完全一致。
这条能防止「改了模型忘了生成迁移」，那种问题上线后才发现，而且很难补。
"""

import pytest
from sqlalchemy import create_engine, inspect, text

from app.db import migrate
from app.db.models import Base


def _url(path):
    return "sqlite:///" + str(path).replace("\\", "/")


def test_creates_schema_from_scratch(tmp_path):
    url = _url(tmp_path / "fresh.db")

    state = migrate.ensure_schema(url)
    assert state == "created"

    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    engine.dispose()

    for name in ("tasks", "task_files", "task_segments", "task_events",
                 "settings", "sessions", "alembic_version"):
        assert name in tables, name


def test_second_run_is_idempotent(tmp_path):
    url = _url(tmp_path / "again.db")

    assert migrate.ensure_schema(url) == "created"
    assert migrate.ensure_schema(url) == "upgraded"


def test_legacy_db_is_stamped_not_rebuilt(tmp_path):
    """create_all 时代的老库里有真实数据，只能 stamp，不能重建。"""
    path = tmp_path / "legacy.db"
    url = _url(path)

    # 造一个"老库"：只有表，没有 alembic_version
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO settings (key, value) VALUES ('password_hash', '\"x\"')"))
    engine.dispose()

    state = migrate.ensure_schema(url)
    assert state == "stamped"

    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT value FROM settings WHERE key='password_hash'")).fetchone()
    engine.dispose()

    assert "alembic_version" in tables
    assert row is not None, "老库的数据被冲掉了"
    assert row[0] == '"x"'


def test_migrations_match_models(tmp_path):
    """迁移建出来的结构必须和 models.py 完全一致。"""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    url = _url(tmp_path / "compare.db")
    migrate.ensure_schema(url)

    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn)
            diff = compare_metadata(ctx, Base.metadata)
    finally:
        engine.dispose()

    assert diff == [], "模型和迁移不一致，请重新生成迁移：\n%s" % diff


def test_old_database_missing_bt_columns_gets_them(tmp_path):
    """create_all 时代的老库：有表、没版本表、缺 BT 字段。

    这种库必须「钉在基线版本 + 补跑后续迁移」，不能直接 stamp head
    —— 那会把加字段的迁移整体跳过。
    """
    from alembic import command

    url = _url(tmp_path / "old.db")
    cfg = migrate.alembic_config(url)

    base = migrate._base_revision(cfg)
    command.upgrade(cfg, base)          # 只到基线，没有 info_hash 等字段

    # 去掉版本表，模拟 create_all 建出来、没走过 alembic 的库
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE alembic_version"))
    engine.dispose()

    assert "info_hash" not in migrate._column_names(url, "tasks")

    state = migrate.ensure_schema(url)
    assert state == "stamped+upgraded"
    assert "info_hash" in migrate._column_names(url, "tasks")
    assert "resume_blob" in migrate._column_names(url, "tasks")


def test_fresh_database_has_all_bt_columns(tmp_path):
    url = _url(tmp_path / "bt.db")
    migrate.ensure_schema(url)

    columns = migrate._column_names(url, "tasks")
    for name in ("info_hash", "magnet", "torrent_blob", "resume_blob",
                 "file_count", "peers", "seeds", "uploaded"):
        assert name in columns, name


def test_blob_columns_are_deferred():
    """torrent_blob / resume_blob 必须是 deferred 列。

    它们是几 MB 的字节串，只在恢复任务时才用。不 defer 的话，
    每次 select(Task)（WS 快照每 0.3s 一次、调度器每 2s 一次）都会
    把它们搬进内存再丢掉。
    """
    from sqlalchemy import inspect

    from app.db.models import Task

    mapper = inspect(Task)
    assert mapper.attrs["torrent_blob"].deferred is True
    assert mapper.attrs["resume_blob"].deferred is True
    # 对照：普通列不能被误标
    assert mapper.attrs["magnet"].deferred is False


def test_get_blobs_still_reads_deferred_values(client):
    """defer 之后 get_blobs 照样能读到值（它在 session 内访问，无需改）。"""
    from app.db import repository as repo

    task_id = repo.create_task(source_url="http://example.invalid/x.bin",
                               name="x.bin", protocol="http")
    repo.update_task(task_id, torrent_blob=b"\x00torrent-bytes")

    blob, resume = repo.get_blobs(task_id)
    assert blob == b"\x00torrent-bytes"
    assert resume is None

def _insert_minimal_row(engine, table_name="tasks"):
    """往表里塞一行最小的数据（只填 NOT NULL 且无 server_default 的列）。

    用来复现"老库里已经有数据"的场景 —— 这是迁移最容易炸的地方：
    SQLite batch 模式会搬旧行，新加的 NOT NULL 列在旧行上是 NULL。
    """
    from sqlalchemy import MetaData, Table

    metadata = MetaData()
    table = Table(table_name, metadata, autoload_with=engine)

    values = {}
    for column in table.columns:
        if column.primary_key:
            continue
        if column.nullable:
            continue
        if column.server_default is not None:
            continue
        try:
            python_type = column.type.python_type
        except NotImplementedError:
            python_type = str
        values[column.name] = {
            int: 0, float: 0.0, bytes: b"", bool: False,
        }.get(python_type, "")

    with engine.begin() as conn:
        conn.execute(table.insert().values(**values))


def test_bt_era_db_with_rows_upgrades_cleanly(tmp_path):
    """停在 BT 时代的老库（而且**有数据**）也要能升到 head。

    两个坑一起钉住：
    1. b9b9 加 NOT NULL 列没有 server_default → 搬旧行时 NOT NULL 失败；
    2. stamp 判据只看 info_hash → 会把 cloud / remote 两个迁移整段跳过，
       之后一 INSERT 就 no such column。
    """
    from alembic import command

    url = _url(tmp_path / "bt_era.db")

    # 造一个停在 BT 版本的库
    migrate.ensure_schema(url)                      # 先建到最新
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "b9b9d9859f3c")          # 退回 BT 时代

    engine = create_engine(url)
    # 删掉版本表，伪装成 create_all 时代的老库
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE alembic_version"))
    _insert_minimal_row(engine)                     # 塞一行已有数据
    engine.dispose()

    state = migrate.ensure_schema(url)
    assert state == "stamped+upgraded", "老库应该按实际结构补迁移，实际: %s" % state

    engine = create_engine(url)
    columns = {c["name"] for c in inspect(engine).get_columns("tasks")}
    tables = set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM tasks")).scalar()
    engine.dispose()

    # 缺的两段迁移都补上了
    assert "remote_server_id" in columns
    assert "cloud_account_id" in columns
    assert "remote_servers" in tables
    # 老数据没被冲掉
    assert count == 1, "升级过程中丢了老数据"


def test_head_db_without_version_table_is_only_stamped(tmp_path):
    """结构已经是 head 的库不要重复升级（免得白跑一遍迁移）。"""
    url = _url(tmp_path / "head_but_no_version.db")

    engine = create_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()

    assert migrate.ensure_schema(url) == "stamped"

