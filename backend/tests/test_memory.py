# -*- coding: utf-8 -*-
"""Agent 长期记忆服务测试（记忆层第 1 层）。"""
import sqlite3
from pathlib import Path

import pytest

from services import memory_service as MEM

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "mem.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(p)


# ── 写入 ──
def test_write_and_list(db):
    r = MEM.write_memory(db, scope="category:1", content="该类目退货率高", importance=0.7)
    assert r["ok"] and r["memory_id"].startswith("mem_")
    items = MEM.list_memories(db, scope="category:1")
    assert len(items) == 1 and items[0]["content"] == "该类目退货率高"


def test_write_rejects_bad_type(db):
    r = MEM.write_memory(db, scope="global", content="x", mem_type="wat")
    assert not r["ok"]


def test_dedup_bumps_importance_not_duplicates(db):
    MEM.write_memory(db, scope="global", content="同一条", importance=0.3)
    r = MEM.write_memory(db, scope="global", content="同一条", importance=0.9)
    assert r["deduped"]
    items = MEM.list_memories(db, scope="global")
    assert len(items) == 1
    assert items[0]["importance"] == 0.9  # 取更高的


def test_importance_clamped(db):
    MEM.write_memory(db, scope="global", content="c", importance=5.0)
    assert MEM.list_memories(db, scope="global")[0]["importance"] == 1.0


# ── 检索 ──
def test_recall_orders_by_importance(db):
    MEM.write_memory(db, scope="category:9", content="低", importance=0.2)
    MEM.write_memory(db, scope="category:9", content="高", importance=0.9)
    out = MEM.recall(db, scope="category:9", k=5)
    assert out[0]["content"] == "高"


def test_recall_includes_global(db):
    MEM.write_memory(db, scope="global", content="全局规则")
    MEM.write_memory(db, scope="category:5", content="类目事实")
    out = MEM.recall(db, scope="category:5", k=10)
    contents = {m["content"] for m in out}
    assert "全局规则" in contents and "类目事实" in contents


def test_recall_prefix_match(db):
    MEM.write_memory(db, scope="category:5:sub", content="子scope")
    out = MEM.recall(db, scope="category:5", include_global=False)
    assert any(m["content"] == "子scope" for m in out)


def test_recall_bumps_usage(db):
    MEM.write_memory(db, scope="g1", content="x")
    MEM.recall(db, scope="g1", include_global=False)
    item = MEM.list_memories(db, scope="g1")[0]
    assert item["use_count"] == 1
    assert item["last_used_at"] is not None


def test_recall_as_prompt_empty_when_none(db):
    assert MEM.recall_as_prompt(db, scope="nothing", include_global=False) == ""


def test_recall_as_prompt_renders(db):
    MEM.write_memory(db, scope="cat:1", content="经验一", mem_type="outcome")
    block = MEM.recall_as_prompt(db, scope="cat:1", include_global=False)
    assert "经验一" in block and "outcome" in block


# ── 多 scope 检索（修 selection scope 断点） ──
def test_recall_multi_merges_scopes_and_global(db):
    MEM.write_memory(db, scope="global", content="全局偏好", importance=0.7)
    MEM.write_memory(db, scope="category:1", content="类目1经验", importance=0.8)
    MEM.write_memory(db, scope="category:2", content="类目2经验", importance=0.8)
    MEM.write_memory(db, scope="category:999", content="无关类目", importance=0.9)

    out = MEM.recall_multi(db, scopes=["category:1", "category:2"], k=10)
    contents = {m["content"] for m in out}
    assert "全局偏好" in contents          # 自动带 global
    assert "类目1经验" in contents
    assert "类目2经验" in contents
    assert "无关类目" not in contents       # 不在请求 scope 列表里 → 不召回


def test_recall_multi_dedups_and_skips_empty(db):
    MEM.write_memory(db, scope="category:1", content="只有一条", importance=0.5)
    # 重复 scope + 空串都应被清理，结果不重复
    out = MEM.recall_multi(db, scopes=["category:1", "category:1", ""], k=10, include_global=False)
    assert len(out) == 1 and out[0]["content"] == "只有一条"


def test_recall_multi_empty_scopes_returns_empty(db):
    MEM.write_memory(db, scope="global", content="x")
    assert MEM.recall_multi(db, scopes=[], k=5) == []


def test_recall_multi_bumps_usage_once(db):
    MEM.write_memory(db, scope="category:1", content="c", importance=0.6)
    MEM.recall_multi(db, scopes=["category:1"], include_global=False)
    item = MEM.list_memories(db, scope="category:1")[0]
    assert item["use_count"] == 1


def test_recall_as_prompt_multi_renders(db):
    MEM.write_memory(db, scope="category:1", content="类目经验", mem_type="outcome")
    block = MEM.recall_as_prompt_multi(db, scopes=["category:1"], include_global=False)
    assert "类目经验" in block and "outcome" in block


# ── 遗忘 ──
def test_forget(db):
    mid = MEM.write_memory(db, scope="g", content="待删")["memory_id"]
    assert MEM.forget(db, mid)["ok"]
    assert MEM.list_memories(db, scope="g") == []


# ── 从反馈反思 ──
def test_reflect_from_feedback(db):
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO product_candidate (candidate_id,platform,name_cn,category_id) "
        "VALUES ('cand_1','ozon','测试品','77')"
    )
    conn.execute(
        "INSERT INTO candidate_feedback (candidate_id,outcome,predicted_grade,"
        "actual_profit_rate,actual_units_sold) VALUES ('cand_1','success','A',0.25,120)"
    )
    conn.commit()
    conn.close()

    r = MEM.reflect_from_feedback(db)
    assert r["ok"] and r["scanned"] == 1
    # 候选维度 + 类目维度各一条
    cand_mem = MEM.list_memories(db, scope="candidate:cand_1")
    cat_mem = MEM.list_memories(db, scope="category:77")
    assert len(cand_mem) == 1 and len(cat_mem) == 1
    assert "success" in cand_mem[0]["content"]
    assert cand_mem[0]["mem_type"] == "outcome"
    # 幂等：再跑一次不新增
    MEM.reflect_from_feedback(db)
    assert len(MEM.list_memories(db, scope="candidate:cand_1")) == 1


def test_reflect_skips_pending(db):
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO product_candidate (candidate_id,platform,name_cn) VALUES ('c2','ozon','x')"
    )
    conn.execute(
        "INSERT INTO candidate_feedback (candidate_id,outcome) VALUES ('c2','pending')"
    )
    conn.commit()
    conn.close()
    assert MEM.reflect_from_feedback(db)["scanned"] == 0
