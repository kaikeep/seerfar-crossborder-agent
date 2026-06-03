# -*- coding: utf-8 -*-
"""决策数据资产 + 偏好洞察测试（ML Phase 0/1）。"""
import json
import sqlite3
from pathlib import Path

import pytest

from services import decision_insights as DI
from services import decision_service as D

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "di.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    # 一个特征齐全的候选
    extra = {"profit_result": {"profit_rate": 0.42, "weight_g": 1800,
                               "purchase_price_cny": 35, "sell_price_rub": 1500},
             "listing": {"pricing_advice": {"anchor_price_rub": 1490}}}
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, category_id, "
        "opportunity_score, final_score, sourcing_mode, status, extra_json) VALUES "
        "('c_heavy','ozon','大件玩具','77', 72, 68, 'CROSSBORDER_FBP', 'SELECTED', ?)",
        (json.dumps(extra),),
    )
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, category_id, "
        "opportunity_score, final_score, status, extra_json) VALUES "
        "('c_light','ozon','轻小件','77', 80, 79, 'SELECTED', ?)",
        (json.dumps({"profit_result": {"profit_rate": 0.5, "weight_g": 200}}),),
    )
    conn.commit()
    conn.close()
    return str(p)


# ── Phase 1 理由归类（规则）──
@pytest.mark.parametrize("reason,expected", [
    ("太重了物流贵", "TOO_HEAVY"),
    ("有品牌侵权风险", "BRAND_RISK"),
    ("退货率太高", "HIGH_RETURN"),
    ("这个类目太卷了", "TOO_COMPETITIVE"),
    ("需要EAC认证", "CERT_RISK"),
    ("主图不对版", "BAD_IMAGES"),
    ("", "OTHER"),
    ("说不上来", "OTHER"),
])
def test_categorize_reason_rules(reason, expected):
    assert DI.categorize_reason(reason) == expected


def test_categorize_llm_fallback_when_rules_miss():
    """规则没命中且有 LLM client → 用 LLM；这里打桩返回一个类别。"""
    class FakeLLM:
        def chat(self, **kw): return {"content": "BRAND_RISK"}
    assert DI.categorize_reason("难以名状的顾虑", llm_client=FakeLLM()) == "BRAND_RISK"


# ── Phase 0 特征快照 ──
def test_snapshot_features(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    feat = DI.snapshot_features(conn, "c_heavy")
    conn.close()
    assert feat["opportunity_score"] == 72
    assert feat["weight_g"] == 1800
    assert feat["profit_rate"] == 0.42
    assert feat["price_rub"] == 1490
    assert feat["sourcing_mode"] == "CROSSBORDER_FBP"


def test_snapshot_unknown_candidate(db):
    conn = sqlite3.connect(db); conn.row_factory = sqlite3.Row
    assert DI.snapshot_features(conn, "nope") == {}
    conn.close()


# ── record_decision 落 decision_event（集成）──
def test_record_decision_writes_event_with_snapshot(db):
    r = D.record_decision(db, "c_heavy", "reject", "太重，跨境物流不划算", decided_by="op1")
    assert r["ok"] and r["reason_category"] == "TOO_HEAVY"
    conn = sqlite3.connect(db); conn.row_factory = sqlite3.Row
    ev = conn.execute("SELECT * FROM decision_event WHERE candidate_id='c_heavy'").fetchone()
    conn.close()
    assert ev["action"] == "reject"
    assert ev["reason_category"] == "TOO_HEAVY"
    assert ev["decided_by"] == "op1"
    feat = json.loads(ev["features_json"])
    assert feat["weight_g"] == 1800 and feat["opportunity_score"] == 72


def test_snapshot_is_decision_time_not_post_update(db):
    """快照的 status 应是决策前的（SELECTED），而非被改后的 REJECTED。"""
    D.record_decision(db, "c_heavy", "reject", "太重")
    conn = sqlite3.connect(db); conn.row_factory = sqlite3.Row
    ev = conn.execute("SELECT features_json FROM decision_event WHERE candidate_id='c_heavy'").fetchone()
    conn.close()
    assert json.loads(ev["features_json"])["status_at_decision"] == "SELECTED"


# ── 洞察 ──
def test_insights_distribution_and_comparison(db):
    D.record_decision(db, "c_heavy", "reject", "太重物流贵")
    D.record_decision(db, "c_light", "accept", "轻小件合适")
    ins = DI.insights(db)
    assert ins["total_decisions"] == 2
    assert ins["by_action"]["reject"] == 1 and ins["by_action"]["accept"] == 1
    assert ins["reject_reason_distribution"]["TOO_HEAVY"]["count"] == 1
    assert ins["sample_warning"] is not None  # 2 < 20
    # weight_g 对比：拒绝(1800) 远高于 接受(200)
    wf = next(f for f in ins["feature_comparison"] if f["feature"] == "weight_g")
    assert wf["rejected_mean"] == 1800 and wf["accepted_mean"] == 200
    assert wf["hint"] and "更高" in wf["hint"]


def test_insights_empty(db):
    ins = DI.insights(db)
    assert ins["total_decisions"] == 0 and ins["by_action"] == {}
