# -*- coding: utf-8 -*-
"""守护 SQLAlchemy metadata 与 init_schema.sql 不漂移。

两边都建一个临时库, 对比 表集合 / 每表列集合。
任何一边改了 schema 没同步另一边, 这个测试就会红。
"""
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from db.models import ALL_TABLES, metadata

_BACKEND = Path(__file__).resolve().parent.parent
_SCHEMA_SQL = _BACKEND / "init_schema.sql"

# init_schema.sql 通过 main.py 的 _migrate_add_column 后才补上的列;
# 这些列在 models.py 里直接写进了表定义, 所以对比时要算进 init 侧
_MIGRATED_COLUMNS = {
    "product_candidate": {"sourcing_mode", "mode_reason", "mode_confidence"},
    "daily_pipeline_run": {"orchestrate_status", "orchestrate_summary"},
}


def _tables_columns_from_sqlite(conn) -> dict[str, set[str]]:
    tables = [
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
        )
    ]
    return {t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in tables}


@pytest.fixture
def init_schema_db(tmp_path):
    """用 init_schema.sql 建库 + 模拟 main.py 的迁移列。"""
    db = tmp_path / "init.db"
    conn = sqlite3.connect(db)
    # init_schema.sql 现已把 5-28 迁移列直接写进 CREATE TABLE (迁移函数仅为老库),
    # 所以这里 executescript 一次即得全部列
    conn.executescript(_SCHEMA_SQL.read_text(encoding="utf-8"))
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def metadata_db(tmp_path):
    """用 SQLAlchemy metadata 建库。"""
    db = tmp_path / "meta.db"
    eng = create_engine(f"sqlite:///{db.as_posix()}")
    metadata.create_all(eng)
    conn = sqlite3.connect(db)
    yield conn
    conn.close()
    eng.dispose()


def test_table_sets_match(init_schema_db, metadata_db):
    init_tc = _tables_columns_from_sqlite(init_schema_db)
    meta_tc = _tables_columns_from_sqlite(metadata_db)
    assert set(init_tc) == set(meta_tc), (
        f"表集合不一致: init-only={set(init_tc)-set(meta_tc)} "
        f"meta-only={set(meta_tc)-set(init_tc)}"
    )


def test_all_tables_present(metadata_db):
    # 17 业务/数据 + 4 RBAC + 3 履约 + 1 记忆 + 1 Ozon + 1 ML 决策事件 (decision_event)
    tc = _tables_columns_from_sqlite(metadata_db)
    assert len(tc) == 27, f"应有 27 张表, 实际 {len(tc)}"
    assert len(ALL_TABLES) == 27


def test_columns_match_per_table(init_schema_db, metadata_db):
    init_tc = _tables_columns_from_sqlite(init_schema_db)
    meta_tc = _tables_columns_from_sqlite(metadata_db)
    diffs = {}
    for t in set(init_tc) & set(meta_tc):
        if init_tc[t] != meta_tc[t]:
            diffs[t] = {
                "init_only": sorted(init_tc[t] - meta_tc[t]),
                "meta_only": sorted(meta_tc[t] - init_tc[t]),
            }
    assert not diffs, f"列不一致: {diffs}"


def test_migrated_columns_in_metadata(metadata_db):
    """确认 5-28 迁移列在 metadata 建的库里直接存在 (新库一次建全)。"""
    tc = _tables_columns_from_sqlite(metadata_db)
    for table, cols in _MIGRATED_COLUMNS.items():
        assert cols <= tc[table], f"{table} 缺迁移列: {cols - tc[table]}"
