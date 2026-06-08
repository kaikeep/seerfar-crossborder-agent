# -*- coding: utf-8 -*-
"""导入幂等：重导【同一文件】不累积脏数据（含未匹配类目的 NULL/空串行）。

复现 #10：category_daily 用 INSERT OR REPLACE 但 category_id=NULL 时唯一约束不去重；
top100/keyword 表无唯一约束，未匹配类目用空串 → 重跑同文件每次都新增。
修复后 _purge_prior_imports 按 file_hash+data_type 先删本文件上次导入的行。
"""
import sqlite3
from pathlib import Path

from services.seerfar_importer import SeerfarImporter

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "idem.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return db


def _count(db: Path, table: str) -> int:
    conn = sqlite3.connect(db)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def _write_csv(path: Path, header: str, rows: list[str]) -> Path:
    path.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8-sig")
    return path


def test_category_daily_reimport_idempotent(tmp_path):
    """category_daily：未匹配类目(category_id NULL) 重导同文件不累积。"""
    db = _make_db(tmp_path)
    csv = _write_csv(
        tmp_path / "Seerfar-CategoryReport-20260601.csv",
        "类目,销售额,销售额增长率,竞对数",
        ["不存在类目XYZ,1000,5%,10", "不存在类目ABC,2000,3%,20"],
    )
    imp = SeerfarImporter(db_path=str(db), platform="OZON")
    r1 = imp.import_csv(csv)
    r2 = imp.import_csv(csv)            # 重导同一文件
    assert r1["inserted"] == 2
    assert r2["inserted"] == 2
    assert _count(db, "category_daily") == 2, "重导后应仍是 2 行（幂等）"


def test_seller_top100_reimport_idempotent(tmp_path):
    """seller_top100_daily：无唯一约束 + 未匹配类目空串，重导同文件不累积。"""
    db = _make_db(tmp_path)
    csv = _write_csv(
        tmp_path / "Seerfar-Product-20260601.csv",
        "类目,排名,标题,SKU,售价",
        ["不存在类目XYZ,1,商品A,SKU001,9.9", "不存在类目XYZ,2,商品B,SKU002,19.9"],
    )
    imp = SeerfarImporter(db_path=str(db), platform="OZON")
    imp.import_csv(csv)
    imp.import_csv(csv)                 # 重导同一文件
    assert _count(db, "seller_top100_daily") == 2, "重导后应仍是 2 行（幂等）"
