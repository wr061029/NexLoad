"""Alembic 运行环境。

两个刻意的选择：
1. URL 从 app.config.settings 推算，配置只有一处；测试可以用
   cfg.set_main_option("sqlalchemy.url", ...) 覆盖。
2. render_as_batch=True —— SQLite 不支持 ALTER COLUMN / DROP COLUMN，
   Alembic 用「建新表-搬数据-改名」的方式模拟，不开这个以后改表必炸。
"""

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context

# 让 alembic 能 import app
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    try:
        fileConfig(config.config_file_name, disable_existing_loggers=False)
    except Exception:
        pass

target_metadata = Base.metadata


def get_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url:
        return url

    from app.config import settings

    path = os.path.join(settings.data_dir, "nexload.db")
    return "sqlite:///" + path.replace("\\", "/")


def run_migrations_offline() -> None:
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    from sqlalchemy import create_engine

    engine = create_engine(get_url(), connect_args={"check_same_thread": False})
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
