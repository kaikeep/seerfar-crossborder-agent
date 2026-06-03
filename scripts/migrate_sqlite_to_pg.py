# -*- coding: utf-8 -*-
"""SQLite → PostgreSQL (或任意 SQLAlchemy 目标) 一次性数据迁移。

用法:
  # 默认源 = backend/data/seerfar.db, 目标 = $DATABASE_URL
  python scripts/migrate_sqlite_to_pg.py

  # 显式指定
  python scripts/migrate_sqlite_to_pg.py \
      --source sqlite:///backend/data/seerfar.db \
      --target postgresql+psycopg://seerfar:pw@localhost:5432/seerfar \
      --chunk-size 1000

  # 自测 (sqlite → 另一个空 sqlite)
  python scripts/migrate_sqlite_to_pg.py --target sqlite:///backend/data/_migrated.db

流程:
  1. 在目标库用 db.models.metadata 建全部表 (幂等)
  2. 按 ALL_TABLES 顺序, 分块读源表 → 批量 insert 目标
  3. PG: 重置每张表的自增序列到 max(id)+1
  4. 校验: 逐表对比行数; 不一致则非零退出

注意:
  - 本脚本只迁数据, 不迁 alembic_version (目标库迁完后单独 alembic stamp head)
  - 默认 --truncate-target 会先清空目标表 (可重跑); 加 --no-truncate 关闭
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 让 backend 包可被 import
_ROOT = Path(__file__).resolve().parent.parent
_BACKEND = _ROOT / "backend"
sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine, func, select, text  # noqa: E402

from db.models import ALL_TABLES, metadata  # noqa: E402


def _default_source() -> str:
    db = _BACKEND / "data" / "seerfar.db"
    return f"sqlite:///{db.as_posix()}"


def _reset_pg_sequences(target_engine, table) -> None:
    """PG: 显式插入 id 后, 序列指针不会前进, 需要手动 setval。"""
    if target_engine.dialect.name != "postgresql":
        return
    with target_engine.begin() as conn:
        # 默认序列名 <table>_<pk>_seq
        pk_cols = [c.name for c in table.primary_key.columns]
        if not pk_cols:
            return
        pk = pk_cols[0]
        conn.execute(text(
            f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk}'), "
            f"COALESCE((SELECT MAX({pk}) FROM {table.name}), 1))"
        ))


def migrate(source_url: str, target_url: str, chunk_size: int,
            truncate: bool) -> int:
    src = create_engine(source_url, future=True)
    dst = create_engine(target_url, future=True)

    print(f"[migrate] source = {source_url}")
    print(f"[migrate] target = {target_url}")
    print(f"[migrate] 建目标 schema (17 表)...")
    metadata.create_all(dst)

    total_rows = 0
    mismatches = []

    for table in ALL_TABLES:
        with src.connect() as sconn:
            src_count = sconn.execute(
                select(func.count()).select_from(table)
            ).scalar_one()

        if truncate:
            with dst.begin() as dconn:
                # PG 用 TRUNCATE ... RESTART IDENTITY; sqlite 用 DELETE
                if dst.dialect.name == "postgresql":
                    dconn.execute(text(
                        f'TRUNCATE TABLE "{table.name}" RESTART IDENTITY CASCADE'
                    ))
                else:
                    dconn.execute(table.delete())

        moved = 0
        if src_count:
            with src.connect() as sconn:
                result = sconn.execution_options(stream_results=True).execute(
                    select(table)
                )
                cols = list(table.columns.keys())
                while True:
                    batch = result.fetchmany(chunk_size)
                    if not batch:
                        break
                    rows = [dict(zip(cols, row)) for row in batch]
                    with dst.begin() as dconn:
                        dconn.execute(table.insert(), rows)
                    moved += len(rows)

        _reset_pg_sequences(dst, table)

        with dst.connect() as dconn:
            dst_count = dconn.execute(
                select(func.count()).select_from(table)
            ).scalar_one()

        ok = src_count == dst_count
        flag = "OK " if ok else "!! "
        print(f"  [{flag}] {table.name:28s} src={src_count:>7} -> dst={dst_count:>7}")
        if not ok:
            mismatches.append((table.name, src_count, dst_count))
        total_rows += moved

    src.dispose()
    dst.dispose()

    print(f"[migrate] 共迁移 {total_rows} 行")
    if mismatches:
        print(f"[migrate] ✗ {len(mismatches)} 张表行数不一致: {mismatches}")
        return 1
    print("[migrate] ✓ 全部表行数一致")
    print("[migrate] 下一步: 在目标库执行  cd backend && alembic stamp head")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="SQLite → PostgreSQL 数据迁移")
    ap.add_argument("--source", default=_default_source(),
                    help="源 SQLAlchemy URL (默认 backend/data/seerfar.db)")
    ap.add_argument("--target", default=None,
                    help="目标 URL (默认读环境变量 DATABASE_URL)")
    ap.add_argument("--chunk-size", type=int, default=1000)
    ap.add_argument("--no-truncate", action="store_true",
                    help="迁前不清空目标表 (默认会清空以便重跑)")
    args = ap.parse_args()

    import os
    target = args.target or os.environ.get("DATABASE_URL")
    if not target:
        print("错误: 未指定 --target 且 DATABASE_URL 为空", file=sys.stderr)
        return 2
    if target == args.source:
        print("错误: 源和目标相同", file=sys.stderr)
        return 2

    return migrate(args.source, target, args.chunk_size,
                   truncate=not args.no_truncate)


if __name__ == "__main__":
    raise SystemExit(main())
