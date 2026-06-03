# -*- coding: utf-8 -*-
"""ε-greedy 选品探索 + propensity 记录测试（OPE 数据地基）。"""
import json
import sqlite3
from pathlib import Path

import pytest

from services import decision_service as D
from services import exploration as EXP

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _scored(n):
    return [{"candidate_id": f"c{i}", "score": float(100 - i)} for i in range(n)]


# ── 纯函数 form_slate ──
def test_pure_exploit_when_epsilon_zero():
    s = EXP.form_slate(_scored(20), k=5, epsilon=0.0, seed=1)
    assert len(s["items"]) == 5
    assert all(it["is_exploration"] == 0 for it in s["items"])
    assert all(it["propensity"] == 1.0 for it in s["items"])
    # 纯利用 → 取分数最高的 5 个
    assert {it["candidate_id"] for it in s["items"]} == {"c0", "c1", "c2", "c3", "c4"}


def test_epsilon_reserves_exploration_slots():
    s = EXP.form_slate(_scored(20), k=10, epsilon=0.2, seed=1)
    n_exp = sum(it["is_exploration"] for it in s["items"])
    assert n_exp == 2                      # round(0.2*10)
    assert len(s["items"]) == 10
    # 利用项 propensity=1，探索项 propensity=n_explore/可探索池=2/(20-8)=0.1667
    exploit = [it for it in s["items"] if not it["is_exploration"]]
    explore = [it for it in s["items"] if it["is_exploration"]]
    assert all(it["propensity"] == 1.0 for it in exploit)
    assert all(abs(it["propensity"] - 2 / 12) < 1e-6 for it in explore)


def test_explore_picks_from_low_scored_pool():
    """探索项必须来自 top-n_exploit 之外（低分池），不能是高分利用项。"""
    s = EXP.form_slate(_scored(20), k=10, epsilon=0.2, seed=7)
    explore_ids = {it["candidate_id"] for it in s["items"] if it["is_exploration"]}
    # 利用项是 c0..c7（top 8）；探索项应在 c8..c19
    assert all(int(cid[1:]) >= 8 for cid in explore_ids)


def test_pool_smaller_than_k_surfaces_all():
    s = EXP.form_slate(_scored(3), k=10, epsilon=0.5, seed=1)
    assert len(s["items"]) == 3
    assert all(it["propensity"] == 1.0 and it["is_exploration"] == 0 for it in s["items"])


def test_seed_reproducible():
    a = EXP.form_slate(_scored(30), k=10, epsilon=0.3, seed=42)
    b = EXP.form_slate(_scored(30), k=10, epsilon=0.3, seed=42)
    assert [i["candidate_id"] for i in a["items"]] == [i["candidate_id"] for i in b["items"]]


def test_propensity_enables_ips_weight():
    """探索项 propensity<1 → IPS 权重 1/p >1（罕见展示代表更多未见样本），利用项=1。"""
    s = EXP.form_slate(_scored(20), k=10, epsilon=0.2, seed=3)
    for it in s["items"]:
        assert 0 < it["propensity"] <= 1.0
        ips_w = 1.0 / it["propensity"]
        assert ips_w >= 1.0


# ── 落库 + record_decision 回读（集成）──
@pytest.fixture
def db(tmp_path):
    p = tmp_path / "exp.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    for i in range(12):
        conn.execute(
            "INSERT INTO product_candidate (candidate_id, platform, name_cn, category_id, "
            "final_score, status) VALUES (?,?,?,?,?,?)",
            (f"c{i}", "ozon", f"品{i}", "77", float(100 - i), "SELECTED"),
        )
    conn.commit()
    conn.close()
    return str(p)


def test_form_and_stamp_writes_selection(db):
    r = EXP.form_and_stamp(db, k=8, epsilon=0.25, seed=5)
    assert r["ok"] and r["stamped"] == 8
    assert r["n_exploration"] == 2
    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT extra_json FROM product_candidate WHERE candidate_id='c0'"
    ).fetchone()
    conn.close()
    sel = json.loads(row[0])["selection"]
    assert sel["slate_id"].startswith("slate_") and sel["propensity"] == 1.0


def test_decision_captures_propensity_from_stamp(db):
    """组 slate → 盖章 → 运营决策 → decision_event 应带回 slate/propensity/exploration。"""
    EXP.form_and_stamp(db, k=8, epsilon=0.25, seed=5)
    # 找一个探索项来决策（propensity<1）
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    explored = None
    for r in conn.execute("SELECT candidate_id, extra_json FROM product_candidate").fetchall():
        if r["extra_json"] and (json.loads(r["extra_json"]).get("selection") or {}).get("is_exploration"):
            explored = r["candidate_id"]; break
    conn.close()
    assert explored, "应有探索项"

    D.record_decision(db, explored, "reject", "太重", decided_by="op1")
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    ev = conn.execute(
        "SELECT * FROM decision_event WHERE candidate_id=?", (explored,)
    ).fetchone()
    conn.close()
    assert ev["slate_id"] and ev["slate_id"].startswith("slate_")
    assert ev["is_exploration"] == 1
    assert 0 < ev["propensity"] < 1.0
    assert ev["policy_version"] == "egreedy_v1"


def test_decision_without_slate_has_null_ope_fields(db):
    """没经过 slate 的直接决策，OPE 字段为空（不污染）。"""
    D.record_decision(db, "c0", "accept", decided_by="op1")
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    ev = conn.execute("SELECT * FROM decision_event WHERE candidate_id='c0'").fetchone()
    conn.close()
    assert ev["slate_id"] is None and ev["propensity"] is None
    assert ev["is_exploration"] == 0
