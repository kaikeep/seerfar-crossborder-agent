# -*- coding: utf-8 -*-
"""幸存者偏差体检 + ML 就绪度门闸测试。"""
import sqlite3
from pathlib import Path

import pytest

from services.selection_coverage import (
    _coverage_from_rows, coverage_report, MIN_FEEDBACK_FOR_ML,
)

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _fb(grade, outcome):
    return {"predicted_grade": grade, "outcome": outcome, "actual_profit_rate": 0.2}


def _dec(action, is_exploration=0):
    return {"action": action, "is_exploration": is_exploration, "propensity": 1.0}


# ── 纯函数 ──
def test_empty_is_not_ready():
    r = _coverage_from_rows([], [])
    assert r["ml_readiness"]["ready"] is False
    assert len(r["ml_readiness"]["blocking"]) == 4   # 四条腿全不达标


def test_all_a_grade_flags_survivor_bias():
    """只录 A 级 + 只成功 → 等级/成败两条腿都该红。"""
    feedback = [_fb("A", "success") for _ in range(MIN_FEEDBACK_FOR_ML)]
    decisions = [_dec("accept") for _ in range(MIN_FEEDBACK_FOR_ML)]
    r = _coverage_from_rows(decisions, feedback)
    sb = r["survivor_bias"]
    assert sb["top_grade_share"] == 1.0
    assert sb["has_non_top_grade"] is False
    assert sb["success_only"] is True
    legs = {c["leg"]: c["ok"] for c in r["ml_readiness"]["checks"]}
    assert legs["grade_diversity"] is False
    assert legs["outcome_diversity"] is False
    assert r["ml_readiness"]["ready"] is False


def test_unused_reject_negatives_counted():
    """decision_event 里的 reject 是已有但没进反馈端的负信号，应被点出来。"""
    decisions = [_dec("accept"), _dec("reject"), _dec("reject"), _dec("defer")]
    r = _coverage_from_rows(decisions, [])
    assert r["by_action"]["reject"] == 2
    assert r["survivor_bias"]["unused_reject_negatives"] == 2


def test_exploration_overlap_leg():
    no_exp = _coverage_from_rows([_dec("accept") for _ in range(3)], [])
    assert no_exp["exploration"]["has_overlap"] is False
    with_exp = _coverage_from_rows(
        [_dec("accept", is_exploration=1), _dec("accept")], [])
    assert with_exp["exploration"]["has_overlap"] is True
    assert with_exp["exploration"]["n_exploration"] == 1


def test_coverage_vs_accept_ratio():
    decisions = [_dec("accept") for _ in range(10)]
    feedback = [_fb("A", "success") for _ in range(4)]
    r = _coverage_from_rows(decisions, feedback)
    assert r["feedback"]["coverage_vs_accept"] == 0.4


def test_all_four_legs_green_is_ready():
    """样本够 + 有非A级 + 有成败 + 有探索 → 四条腿全绿。"""
    feedback = (
        [_fb("A", "success") for _ in range(MIN_FEEDBACK_FOR_ML)]
        + [_fb("B", "fail"), _fb("C", "success")]
    )
    decisions = [_dec("accept", is_exploration=1)] + [_dec("accept") for _ in range(5)]
    r = _coverage_from_rows(decisions, feedback)
    legs = {c["leg"]: c["ok"] for c in r["ml_readiness"]["checks"]}
    assert all(legs.values())
    assert r["ml_readiness"]["ready"] is True
    assert "全绿" in r["verdict"]


# ── DB 端到端 ──
@pytest.fixture
def db(tmp_path):
    p = tmp_path / "cov.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    # 决策端：1 accept + 1 reject（reject 即未利用的负信号）
    conn.execute("INSERT INTO product_candidate (candidate_id,platform,name_cn) "
                 "VALUES ('c1','OZON','x')")
    conn.execute(
        "INSERT INTO decision_event (candidate_id,action,is_exploration,propensity,created_at) "
        "VALUES ('c1','accept',1,1.0,datetime('now'))")
    conn.execute(
        "INSERT INTO decision_event (candidate_id,action,created_at) "
        "VALUES ('c1','reject',datetime('now'))")
    # 反馈端：一条 A 级成功
    conn.execute(
        "INSERT INTO candidate_feedback (candidate_id,predicted_grade,outcome,actual_profit_rate) "
        "VALUES ('c1','A','success',0.2)")
    conn.commit()
    conn.close()
    return str(p)


def test_coverage_report_reads_db(db):
    r = coverage_report(db)
    assert r["total_decisions"] == 2
    assert r["by_action"]["reject"] == 1
    assert r["feedback"]["total"] == 1
    assert r["exploration"]["has_overlap"] is True
    assert r["survivor_bias"]["unused_reject_negatives"] == 1
    assert r["ml_readiness"]["ready"] is False   # 样本远不够
