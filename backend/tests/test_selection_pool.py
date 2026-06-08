# -*- coding: utf-8 -*-
"""选品"未入选观测池"测试（破幸存者偏差执行面 + 给探索制造 overlap）。

之前 selection 只存 top picks(~5) → 探索池 ≤ k 无 overlap、低分品永远拿不到展示/反馈。
现在 pool_size>0 时把未入选的打分候选存为 DISCOVERED，ε-greedy 才有 >k 的池子可探索。
"""
import sqlite3
from pathlib import Path

import pytest

from agents.product_selection import ProductSelectionAgent
from services import exploration as EXP

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "pool.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(p)


def _agent(db):
    return ProductSelectionAgent(db, client=object())  # 占位 client，_save_pool 不用它


def _pool_candidates(n, start_score=50):
    return [
        {"category_id": f"cat_{i}", "cn_title": f"未入选品{i}",
         "opportunity_score": float(start_score - i), "revenue": 1000 * i}
        for i in range(n)
    ]


def test_save_pool_dedups_existing_categories(db):
    """同类目已有候选 → 不重复入池(防每日无限堆积)。"""
    agent = _agent(db)
    first = agent._save_pool("OZON", _pool_candidates(3))   # cat_0..cat_2
    assert len(first) == 3
    second = agent._save_pool("OZON", _pool_candidates(3))  # 同样 cat_0..cat_2
    assert second == []                                     # 全跳过
    import sqlite3 as _s
    conn = _s.connect(db)
    n = conn.execute("SELECT COUNT(*) FROM product_candidate WHERE source_type='selection_pool'").fetchone()[0]
    conn.close()
    assert n == 3                                           # 没翻倍


def test_save_pool_writes_discovered_rows(db):
    ids = _agent(db)._save_pool("OZON", _pool_candidates(3), criteria={"level": 3})
    assert len(ids) == 3 and all(i.startswith("pool_") for i in ids)

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT status, source_type, opportunity_score, current_stage "
        "FROM product_candidate WHERE candidate_id=?", (ids[0],)
    ).fetchone()
    conn.close()
    assert rows["status"] == "DISCOVERED"          # 不是 SELECTED → orchestrate 不会自动跑它
    assert rows["source_type"] == "selection_pool"
    assert rows["current_stage"] == "pool"
    assert rows["opportunity_score"] == 50.0


def test_pool_gives_exploration_overlap(db):
    """入选高分品(SELECTED) + 未入选池(DISCOVERED) 一起组 slate → 真正发生探索。"""
    conn = sqlite3.connect(db)
    for i, sc in enumerate([90.0, 85.0, 80.0]):
        conn.execute(
            "INSERT INTO product_candidate (candidate_id,platform,name_cn,opportunity_score,status) "
            "VALUES (?,?,?,?, 'SELECTED')", (f"pick_{i}", "OZON", f"入选{i}", sc))
    conn.commit()
    conn.close()
    # 未入选池：5 个低分 DISCOVERED
    _agent(db)._save_pool("OZON", _pool_candidates(5, start_score=50))

    # 只覆盖 SELECTED → 池=3≤k，无探索
    only_sel = EXP.form_and_stamp(db, k=3, epsilon=0.4, status="SELECTED", seed=1)
    assert only_sel["n_exploration"] == 0

    # 覆盖 SELECTED+DISCOVERED → 池=8>k=3，发生探索，且探索项来自低分池
    both = EXP.form_and_stamp(db, k=3, epsilon=0.4, status=("SELECTED", "DISCOVERED"), seed=1)
    assert both["n_exploration"] >= 1
    explored = [it["candidate_id"] for it in both["items"] if it["is_exploration"]]
    assert all(cid.startswith("pool_") for cid in explored)   # 探索的是未入选低分品


def test_pool_from_db_status_list(db):
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO product_candidate (candidate_id,platform,name_cn,opportunity_score,status) "
                 "VALUES ('s1','OZON','a',90,'SELECTED')")
    conn.execute("INSERT INTO product_candidate (candidate_id,platform,name_cn,opportunity_score,status) "
                 "VALUES ('d1','OZON','b',40,'DISCOVERED')")
    conn.execute("INSERT INTO product_candidate (candidate_id,platform,name_cn,opportunity_score,status) "
                 "VALUES ('r1','OZON','c',30,'REJECTED')")
    conn.commit()
    conn.close()
    pool = EXP._pool_from_db(db, ("SELECTED", "DISCOVERED"), limit=100)
    ids = {p["candidate_id"] for p in pool}
    assert ids == {"s1", "d1"}        # REJECTED 不进池
