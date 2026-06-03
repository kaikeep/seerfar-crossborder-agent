# -*- coding: utf-8 -*-
"""Alembic 运行环境。

target_metadata 指向 db.models.metadata (schema 单一真源)。
DATABASE_URL 从环境变量读, 默认走现有 sqlite 文件。
"""
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# 让 "db" 包可被 import (backend 目录加入 sys.path)
_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from db.engine import get_database_url  # noqa: E402
from db.models import metadata  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 注入运行期 URL (优先 env 的 DATABASE_URL)
config.set_main_option("sqlalchemy.url", get_database_url())

target_metadata = metadata


def run_migrations_offline() -> None:
    """生成 SQL 脚本而不连库 (alembic upgrade --sql)。"""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=url.startswith("sqlite"),  # SQLite ALTER 受限, 用 batch 模式
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        is_sqlite = connection.dialect.name == "sqlite"
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=is_sqlite,
            compare_type=False,  # SQLite 弱类型 REAL↔Float 会误报; PG 上类型严格不需要
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
