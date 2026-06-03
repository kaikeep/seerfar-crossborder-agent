# -*- coding: utf-8 -*-
"""选品 scope 断点修复测试。

修复前：ProductSelectionAgent._memory_scope 写死 "global"，recall('global') 永远
拉不到写在 'category:xxx' 的反馈/反思经验 → 类目「前车之鉴」影响不到批量选品。
修复后：_recall_block 把 global + 当前候选类目一起多 scope 召回。
"""
import sqlite3
from pathlib import Path

import pytest

from agents.product_selection import ProductSelectionAgent
from services import memory_service as MEM

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "sel.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(p)


def _agent(db):
    # 传 client 占位符，避免 __init__ 走 get_client 连 Ollama；_recall_block 不用 client
    return ProductSelectionAgent(db, client=object())


def test_recall_block_pulls_global_and_candidate_categories(db):
    MEM.write_memory(db, scope="global", content="偏好：优先轻小件，不做品牌货",
                     mem_type="preference", importance=0.7)
    MEM.write_memory(db, scope="category:101", content="类目101退货率高，已踩坑",
                     mem_type="outcome", importance=0.8)
    MEM.write_memory(db, scope="category:999", content="无关类目经验",
                     mem_type="outcome", importance=0.9)

    ctx = {"candidates": [
        {"category_id": "101", "opportunity_score": 90},
        {"category_id": "102", "opportunity_score": 80},
    ]}
    block = _agent(db)._recall_block(ctx)

    assert "优先轻小件" in block          # 全局偏好仍在
    assert "类目101退货率高" in block      # 修复点：类目经验现在能召回
    assert "无关类目经验" not in block      # 不在候选里的类目不召回


def test_recall_block_empty_when_no_memory(db):
    ctx = {"candidates": [{"category_id": "101", "opportunity_score": 90}]}
    assert _agent(db)._recall_block(ctx) == ""


def test_recall_block_handles_no_candidates(db):
    MEM.write_memory(db, scope="global", content="全局偏好", importance=0.6)
    # 没有候选时退化为只召回 global，不报错
    block = _agent(db)._recall_block({"candidates": []})
    assert "全局偏好" in block


def test_recall_block_caps_categories(db):
    # 候选类目数超过 RECALL_TOP_CATEGORIES 时只取头部
    agent = _agent(db)
    n = agent.RECALL_TOP_CATEGORIES
    cands = [{"category_id": str(i), "opportunity_score": 100 - i} for i in range(n + 5)]
    # 给超额的尾部类目写经验，应不会被召回
    MEM.write_memory(db, scope=f"category:{n + 3}", content="尾部类目经验", importance=0.9)
    block = agent._recall_block({"candidates": cands})
    assert "尾部类目经验" not in block
