# -*- coding: utf-8 -*-
"""决策捕获 + 偏好服务测试（激活记忆/决策层）。"""
import sqlite3
from pathlib import Path

import pytest

from services import decision_service as D
from services import memory_service as MEM

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "dec.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO product_candidate (candidate_id,platform,name_cn,category_id,status) "
        "VALUES ('c1','OZON','蓝牙耳机','77','DISCOVERED')"
    )
    conn.commit()
    conn.close()
    return str(p)


# ── 决策捕获 ──
def test_reject_writes_memory_and_status(db):
    r = D.record_decision(db, "c1", "reject", reason="太重不适合跨境")
    assert r["ok"] and r["status"] == "REJECTED"
    assert r["memories_written"] == 2  # 候选维度 + 类目维度
    # 候选维度
    cand_mem = MEM.list_memories(db, scope="candidate:c1", mem_type="decision")
    assert any("否决" in m["content"] for m in cand_mem)
    # 类目维度（避坑）
    cat_mem = MEM.list_memories(db, scope="category:77", mem_type="decision")
    assert any("避坑" in m["content"] and "太重" in m["content"] for m in cat_mem)
    # 状态联动
    conn = sqlite3.connect(db)
    st = conn.execute("SELECT status,reason FROM product_candidate WHERE candidate_id='c1'").fetchone()
    conn.close()
    assert st[0] == "REJECTED" and "太重" in st[1]


def test_accept_promotes_discovered_to_selected(db):
    r = D.record_decision(db, "c1", "accept", reason="轻小件好测")
    assert r["ok"] and r["status"] == "SELECTED"
    assert r["memories_written"] == 1  # 仅候选维度，不写类目避坑


def test_defer_writes_memory_only(db):
    r = D.record_decision(db, "c1", "defer", reason="等季节")
    assert r["ok"]
    conn = sqlite3.connect(db)
    st = conn.execute("SELECT status FROM product_candidate WHERE candidate_id='c1'").fetchone()[0]
    conn.close()
    assert st == "DISCOVERED"  # 搁置不改状态


def test_reject_bad_action(db):
    assert not D.record_decision(db, "c1", "nuke")["ok"]


def test_decision_missing_candidate(db):
    assert not D.record_decision(db, "nope", "reject")["ok"]


def test_list_decisions(db):
    D.record_decision(db, "c1", "defer", reason="一")
    D.record_decision(db, "c1", "reject", reason="二")
    decs = D.list_decisions(db, "c1")
    assert len(decs) == 2


# ── 偏好 ──
def test_record_and_list_preference(db):
    D.record_preference(db, "不做品牌货")
    D.record_preference(db, "优先轻小件")
    prefs = D.list_preferences(db)
    assert len(prefs) == 2
    assert all(p["mem_type"] == "preference" and p["scope"] == "global" for p in prefs)
    assert prefs[0]["importance"] == 0.9


def test_preference_empty_rejected(db):
    assert not D.record_preference(db, "  ")["ok"]


def test_preference_recalled_globally(db):
    """偏好应能被任意 scope 的 recall 命中（global 默认带入）。"""
    D.record_preference(db, "不喜欢 AI 科技感图")
    block = MEM.recall_as_prompt(db, scope="candidate:anything", k=5)
    assert "AI 科技感图" in block


def test_remove_preference(db):
    mid = D.record_preference(db, "临时偏好")["memory_id"]
    assert D.remove_preference(db, mid)["ok"]
    assert D.list_preferences(db) == []


# ── 与选品 Agent 的接线（_memory_scope=global）──
def test_selection_agent_recalls_global_prefs(db):
    from agents.product_selection import ProductSelectionAgent
    D.record_preference(db, "优先轻小件")
    agent = ProductSelectionAgent(db_path=db)
    assert agent.USE_MEMORY is True
    assert agent._memory_scope({"candidates": []}) == "global"
    block = agent._recall_block({"candidates": []})
    assert "优先轻小件" in block
