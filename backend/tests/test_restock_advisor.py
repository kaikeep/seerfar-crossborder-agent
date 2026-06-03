# -*- coding: utf-8 -*-
"""补货 / 淘汰决策测试（Step 11）。"""
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from services import restock_advisor as R

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _ts(days_ago: int) -> str:
    return (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "restock.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(p)


def _add_candidate(db, cid, score=70.0):
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO product_candidate (candidate_id,platform,name_cn,final_score) VALUES (?,?,?,?)",
        (cid, "ozon", cid, score),
    )
    conn.commit()
    conn.close()


def _add_inventory(db, cid, on_hand, reorder_point=10, reorder_qty=100, sku="S1",
                   wh="RU", age_days=30):
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO inventory_item (candidate_id,sku,warehouse,on_hand,reserved,"
        "reorder_point,reorder_qty,created_at) VALUES (?,?,?,?,?,?,?,?)",
        (cid, sku, wh, on_hand, 0, reorder_point, reorder_qty, _ts(age_days)),
    )
    conn.commit()
    conn.close()


def _add_sales(db, cid, qty, days_ago=5, sku="S1", status="DELIVERED"):
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO sales_order (order_id,candidate_id,sku,qty,status,ordered_at) "
        "VALUES (?,?,?,?,?,?)",
        (f"o_{cid}_{days_ago}_{qty}", cid, sku, qty, status, _ts(days_ago)),
    )
    conn.commit()
    conn.close()


# ── RESTOCK ──
def test_restock_when_below_reorder_point(db):
    _add_candidate(db, "c1")
    _add_inventory(db, "c1", on_hand=5, reorder_point=10, reorder_qty=80)
    rec = R.advise(db, candidate_id="c1")["recommendations"][0]
    assert rec["action"] == "RESTOCK"
    assert rec["suggest_qty"] >= 80  # 至少 reorder_qty


def test_restock_qty_scales_with_velocity(db):
    _add_candidate(db, "c2")
    _add_inventory(db, "c2", on_hand=20, reorder_point=5, reorder_qty=0)
    # 近 30 天卖了 150 件 → 日均 5 件，覆盖期 39 天 → 目标 ~195，减可用 20
    _add_sales(db, "c2", 150, days_ago=10)
    rec = R.advise(db, candidate_id="c2")["recommendations"][0]
    assert rec["action"] == "RESTOCK"
    assert rec["suggest_qty"] > 100  # 动销驱动出大于水位的量


# ── HOLD ──
def test_hold_when_healthy(db):
    _add_candidate(db, "c3")
    _add_inventory(db, "c3", on_hand=500, reorder_point=10)
    _add_sales(db, "c3", 30, days_ago=10)  # 日均 1 件，500 件够很久
    rec = R.advise(db, candidate_id="c3")["recommendations"][0]
    assert rec["action"] == "HOLD"


# ── DISCONTINUE ──
def test_discontinue_on_feedback_fail(db):
    _add_candidate(db, "c4")
    _add_inventory(db, "c4", on_hand=5, reorder_point=10)  # 本会触发补货
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO candidate_feedback (candidate_id,outcome) VALUES ('c4','fail')"
    )
    conn.commit()
    conn.close()
    rec = R.advise(db, candidate_id="c4")["recommendations"][0]
    assert rec["action"] == "DISCONTINUE"  # fail 压过补货信号
    assert rec["suggest_qty"] == 0


def test_discontinue_dead_weak_stock(db):
    _add_candidate(db, "c5", score=40.0)  # 弱品
    _add_inventory(db, "c5", on_hand=200, reorder_point=10, age_days=40)  # 老库存
    # 无任何销量 → 零动销 + 老 + 弱 → 淘汰
    rec = R.advise(db, candidate_id="c5")["recommendations"][0]
    assert rec["action"] == "DISCONTINUE"


def test_weak_but_too_new_not_discontinued(db):
    _add_candidate(db, "c6", score=40.0)
    _add_inventory(db, "c6", on_hand=200, reorder_point=10, age_days=5)  # 太新
    rec = R.advise(db, candidate_id="c6")["recommendations"][0]
    assert rec["action"] != "DISCONTINUE"  # 建库才 5 天，不够判滞销


# ── 汇总 & 记忆打通 ──
def test_summary_counts(db):
    _add_candidate(db, "a")
    _add_inventory(db, "a", on_hand=5, reorder_point=10)       # RESTOCK
    _add_candidate(db, "b")
    _add_inventory(db, "b", on_hand=999, reorder_point=10, sku="S2")  # HOLD
    res = R.advise(db)
    assert res["total"] == 2
    assert res["summary"]["RESTOCK"] == 1
    assert res["summary"]["HOLD"] == 1


def test_record_decisions_writes_memory(db):
    from services import memory_service as MEM
    _add_candidate(db, "c7")
    _add_inventory(db, "c7", on_hand=2, reorder_point=10)  # RESTOCK
    res = R.advise(db, candidate_id="c7")
    rec = R.record_decisions(db, res)
    assert rec["written"] == 1
    mems = MEM.list_memories(db, scope="candidate:c7")
    assert any("补货决策" in m["content"] for m in mems)
    # HOLD 不写记忆
    _add_candidate(db, "c8")
    _add_inventory(db, "c8", on_hand=999, reorder_point=10, sku="S9")
    R.record_decisions(db, R.advise(db, candidate_id="c8"))
    assert MEM.list_memories(db, scope="candidate:c8") == []
