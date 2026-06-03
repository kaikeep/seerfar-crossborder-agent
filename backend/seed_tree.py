# -*- coding: utf-8 -*-
"""
把 data/mapping/seerfar_category_mapping.json 中的 17,073 个类目
一次性写入 SQLite category_tree 表。

用法：
    python backend/seed_tree.py
"""
import json
import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent
DB_PATH = BASE_DIR / "data" / "seerfar.db"
SCHEMA_PATH = BASE_DIR / "init_schema.sql"
MAPPING_JSON = PROJECT_DIR / "data" / "mapping" / "seerfar_category_mapping.json"


def to_int(v):
    if v is True: return 1
    if v is False or v is None or v == "": return 0
    if isinstance(v, str) and v.lower() == "true": return 1
    if isinstance(v, str) and v.lower() == "false": return 0
    try: return int(v)
    except Exception: return 0


def main():
    if not MAPPING_JSON.exists():
        print(f"[ERROR] 找不到类目映射文件: {MAPPING_JSON}")
        print("请先在项目目录运行 extract_content.py 生成该文件。")
        return 1

    # 初始化 schema
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.commit()

    print(f"[seed] 读取 {MAPPING_JSON} ...")
    rows = json.loads(MAPPING_JSON.read_text(encoding="utf-8"))
    print(f"[seed] 共 {len(rows)} 条记录")

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM category_tree")  # 清空重建
        cur = conn.cursor()

        ok_count = 0
        for r in rows:
            cur.execute("""
                INSERT INTO category_tree (
                    platform, category_id, parent_id, level,
                    cn_title, ru_title, en_title,
                    path_id, path_cn, path_ru,
                    children_count, cross_border_sellable, disabled,
                    fbo_fee, fbs_fee, cb_fbp_fee_range, cb_rfbs_fee_range
                ) VALUES (?,?,?,?, ?,?,?, ?,?,?, ?,?,?, ?,?,?,?)
            """, (
                r.get("platform"),
                str(r.get("category_id", "")),
                str(r.get("parent_id", "")) or None,
                int(r.get("level", 1)),
                r.get("cn_title"),
                r.get("ru_title"),
                r.get("en_title"),
                r.get("path_id"),
                r.get("path_cn"),
                r.get("path_ru"),
                int(r.get("children_count") or 0),
                to_int(r.get("cross_border_sellable")),
                to_int(r.get("disabled")),
                str(r.get("fbo_fee", "")),
                str(r.get("fbs_fee", "")),
                r.get("cb_fbp_fee_range"),
                r.get("cb_rfbs_fee_range"),
            ))
            ok_count += 1
        conn.commit()

        # 验证
        l1 = cur.execute("SELECT COUNT(*) FROM category_tree WHERE platform='OZON' AND level=1").fetchone()[0]
        l2 = cur.execute("SELECT COUNT(*) FROM category_tree WHERE platform='OZON' AND level=2").fetchone()[0]
        l3 = cur.execute("SELECT COUNT(*) FROM category_tree WHERE platform='OZON' AND level=3").fetchone()[0]
        wb_total = cur.execute("SELECT COUNT(*) FROM category_tree WHERE platform='WB'").fetchone()[0]

    print(f"\n[OK] 写入 {ok_count} 条")
    print(f"  OZON: L1={l1}  L2={l2}  L3={l3}")
    print(f"  WB:   {wb_total} 条")
    print(f"\n数据库位置: {DB_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
