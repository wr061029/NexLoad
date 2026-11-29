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
