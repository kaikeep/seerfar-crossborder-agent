# -*- coding: utf-8 -*-
"""SQLAlchemy 数据层。

- models.py  : Core Table 定义 (schema 真源, 替代 init_schema.sql 的地位)
- engine.py  : engine 工厂, 从 DATABASE_URL 读, 方言无关

迁移现状 (2026-05-28):
  - 应用代码 (main.py / services) 仍走 raw sqlite3, 本层暂不接管查询
  - 本层负责: ① schema 单一真源 ② Alembic 迁移 ③ 未来切 PostgreSQL 的桥
"""
from db.engine import get_engine, get_database_url, is_sqlite  # noqa: F401
from db.models import metadata, ALL_TABLES  # noqa: F401
