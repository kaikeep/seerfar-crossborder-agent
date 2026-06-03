# -*- coding: utf-8 -*-
"""SQLAlchemy engine 工厂 — 方言无关入口。

DATABASE_URL 解析优先级:
  1. 环境变量 DATABASE_URL (生产: postgresql+psycopg://user:pw@host/db)
  2. 默认 sqlite:///<backend>/data/seerfar.db (与现有 raw sqlite3 同一文件)

SQLite 专属优化 (WAL / busy_timeout) 通过 connect event 注入,
PG 等其他方言自动跳过。
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_DB = _BACKEND_DIR / "data" / "seerfar.db"

_engine: Engine | None = None


def get_database_url() -> str:
    """返回当前 DATABASE_URL。默认指向现有 sqlite 文件。"""
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    # SQLite 绝对路径 (Windows 下用 as_posix 避免反斜杠转义)
    return f"sqlite:///{_DEFAULT_DB.as_posix()}"


def is_sqlite(url: str | None = None) -> bool:
    return (url or get_database_url()).startswith("sqlite")


def _apply_sqlite_pragmas(dbapi_conn, _record):
    """每个 SQLite 连接建立时设 WAL + busy_timeout (与 main.py init_db 一致)。"""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


def get_engine(echo: bool = False) -> Engine:
    """进程级单例 engine。"""
    global _engine
    if _engine is not None:
        return _engine

    url = get_database_url()
    kwargs: dict = {"echo": echo, "future": True}

    if is_sqlite(url):
        # sqlite 多线程 (FastAPI / Celery) 需要关 same_thread 检查
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 10}
    else:
        # PG 等: 连接池配置
        kwargs.update(pool_pre_ping=True, pool_size=10, max_overflow=20)

    engine = create_engine(url, **kwargs)

    if is_sqlite(url):
        event.listen(engine, "connect", _apply_sqlite_pragmas)

    _engine = engine
    return engine


def reset_engine() -> None:
    """测试用: 丢弃单例 (改了 DATABASE_URL 后需要)。"""
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = None
