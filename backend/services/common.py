# -*- coding: utf-8 -*-
"""服务层共用小工具：raw sqlite3 连接 + 时间戳 + 业务 ID。

抽出来消除 fulfillment / memory / restock / decision 各自重复定义的
_conn / _now / _gen_id（DRY）。与 db/engine.py 的 SQLAlchemy 引擎不同，
这里是给纯 sqlite3 服务用的轻量 helper。
"""
import sqlite3
import uuid
from datetime import datetime


def connect(db_path, timeout: int = 10) -> sqlite3.Connection:
    """统一 sqlite 连接：Row 工厂 + busy_timeout（有锁时等 5s 而非立即报错）。"""
    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def now_str() -> str:
    """统一时间戳格式 'YYYY-MM-DD HH:MM:SS'。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def gen_id(prefix: str) -> str:
    """业务 ID：<prefix>_<12 位 hex>。"""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
