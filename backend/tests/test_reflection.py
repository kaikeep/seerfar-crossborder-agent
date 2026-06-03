# -*- coding: utf-8 -*-
"""反思引擎 + 记忆时间衰减测试（闭环"反思"层 + 记忆动力学）。"""
import sqlite3
from pathlib import Path

import pytest

from services import memory_service as MEM
from services import reflection as R

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "refl.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(p)


def _seed_decisions(db, cat, reason_category, n_reject, n_accept=1):
    """直接往 decision_event 灌样本（绕过 record_decision，专测反思）。"""
    conn = sqlite3.connect(db)
    for i in range(n_reject):
        conn.execute(
            "INSERT INTO decision_event (candidate_id, action, reason_category, category_id, "
            "features_json, created_at) VALUES (?,?,?,?,?,datetime('now'))",
            (f"r{cat}{i}", "reject", reason_category, cat, '{"weight_g": 1800}'),
        )
    for i in range(n_accept):
        conn.execute(
            "INSERT INTO decision_event (candidate_id, action, reason_category, category_id, "
            "features_json, created_at) VALUES (?,?,?,?,?,datetime('now'))",
            (f"a{cat}{i}", "accept", None, cat, '{"weight_g": 200}'),
        )
    conn.commit()
    conn.close()


# ── 记忆时间衰减 ──
def test_decay_ages_down_old_memory(db):
    """同 importance，旧的（updated_at 久远）有效分更低 → recall 排在后面。"""
    MEM.write_memory(db, scope="g", content="新经验", importance=0.6)
    MEM.write_memory(db, scope="g", content="旧经验", importance=0.6)
    # 把"旧经验"的 updated_at 改到 60 天前（≈2 个半衰期 → 衰减到 ~0.25 倍）
    conn = sqlite3.connect(db)
    conn.execute("UPDATE agent_memory SET updated_at=datetime('now','-60 days') WHERE content='旧经验'")
    conn.commit(); conn.close()
    out = MEM.recall(db, scope="g", include_global=False, bump_usage=False)
    assert out[0]["content"] == "新经验"          # 新的有效分高，排前
    assert [m["content"] for m in out].index("旧经验") == 1


def test_effective_importance_halves_at_half_life(db):
    # age = 半衰期 → 有效 ≈ 0.5 倍
    eff = MEM._effective_importance(0.8, None)   # None → age 0 → 不衰减
    assert eff == 0.8
    import datetime as _dt
    ts = (_dt.datetime.now() - _dt.timedelta(days=MEM.DECAY_HALF_LIFE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    assert abs(MEM._effective_importance(0.8, ts) - 0.4) < 0.02


def test_recall_strips_internal_key(db):
    MEM.write_memory(db, scope="g", content="x", importance=0.5)
    out = MEM.recall(db, scope="g", include_global=False)
    assert "_effective" not in out[0]


# ── 反思：归因 → 经验条目 ──
def test_reflect_writes_experience(db):
    _seed_decisions(db, "77", "TOO_HEAVY", n_reject=5, n_accept=3)
    r = R.reflect(db)
    assert r["ok"] and r["scanned"] == 8 and r["experiences_new"] >= 1
    exps = MEM.list_memories(db, scope="category:77", mem_type="experience")
    contents = " ".join(m["content"] for m in exps)
    assert "高频否决原因" in contents and "太重" in contents
    # 重量隐性阈值也该被挖出来
    assert "重量是隐性扣分项" in contents


def test_reflect_below_min_evidence_skips(db):
    _seed_decisions(db, "88", "BRAND_RISK", n_reject=2)   # < min_evidence(3)
    r = R.reflect(db)
    assert MEM.list_memories(db, scope="category:88", mem_type="experience") == []


def test_reflect_reinforces_on_rerun(db):
    """复跑：经验句稳定 → dedup 命中 → reinforced 计数增长，不重复新建。"""
    _seed_decisions(db, "77", "TOO_HEAVY", n_reject=5)
    R.reflect(db)
    n_after_first = len(MEM.list_memories(db, scope="category:77", mem_type="experience"))
    r2 = R.reflect(db)
    n_after_second = len(MEM.list_memories(db, scope="category:77", mem_type="experience"))
    assert n_after_second == n_after_first       # 没新增
    assert r2["experiences_reinforced"] >= 1      # 是强化


def test_reflect_overturns_when_evidence_flips(db):
    """否决主因从 太重 翻成 品牌风险 → 旧'太重'经验被降权。"""
    _seed_decisions(db, "77", "TOO_HEAVY", n_reject=5)
    R.reflect(db)
    old = [m for m in MEM.list_memories(db, scope="category:77", mem_type="experience")
           if "太重" in m["content"]][0]
    old_imp = old["importance"]
    # 新窗口：清掉旧 decision，灌品牌风险
    conn = sqlite3.connect(db); conn.execute("DELETE FROM decision_event"); conn.commit(); conn.close()
    _seed_decisions(db, "77", "BRAND_RISK", n_reject=5)
    r = R.reflect(db)
    assert r["overturned"] >= 1
    heavy = [m for m in MEM.list_memories(db, scope="category:77", mem_type="experience")
             if "太重" in m["content"]][0]
    assert heavy["importance"] < old_imp          # 被降权
