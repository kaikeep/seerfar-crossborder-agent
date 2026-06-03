# -*- coding: utf-8 -*-
"""daily_pipeline 反思 Stage 接入测试：每日流水线自动转反思泵。"""
import sqlite3
from pathlib import Path

import pytest

from services import memory_service as MEM
from services.daily_pipeline import DailyPipeline

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "pipe.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    # 灌一批"太重"否决决策
    for i in range(5):
        conn.execute(
            "INSERT INTO decision_event (candidate_id, action, reason_category, category_id, "
            "features_json, created_at) VALUES (?,?,?,?,?,datetime('now'))",
            (f"r{i}", "reject", "TOO_HEAVY", "77", '{"weight_g": 1800}'),
        )
    conn.commit()
    conn.close()
    return str(p)


def test_pipeline_runs_reflect_stage(db):
    """只跑反思阶段（其余关掉）→ stages.reflect 成功 + 写出经验。"""
    pipe = DailyPipeline(db_path=db, platform="OZON")
    r = pipe.run(do_import=False, do_score=False, do_selection=False,
                 do_orchestrate=False, do_reflect=True, triggered_by="test")
    assert "reflect" in r["stages"]
    rf = r["stages"]["reflect"]
    assert rf["status"] == "success"
    # experience 子步：decision_event → 经验条目
    assert rf["experience"]["status"] == "success"
    assert rf["experience"]["scanned"] == 5 and rf["experience"]["experiences_new"] >= 1
    # feedback 子步存在（本 fixture 无反馈数据 → 写 0 条但不报错）
    assert rf["feedback"]["status"] == "success"
    # 经验真写进了记忆，选品 recall 能取到
    exps = MEM.list_memories(db, scope="category:77", mem_type="experience")
    assert any("太重" in m["content"] for m in exps)


def test_pipeline_reflects_feedback_into_memory(db):
    """新接线：candidate_feedback 真实结果 → 经流水线自动转成 candidate/category outcome 记忆。"""
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO product_candidate (candidate_id,platform,name_cn,category_id) "
        "VALUES ('cand_fb','OZON','试销品','77')"
    )
    conn.execute(
        "INSERT INTO candidate_feedback (candidate_id,outcome,predicted_grade,"
        "actual_profit_rate,actual_units_sold) VALUES ('cand_fb','fail','A',0.02,3)"
    )
    conn.commit()
    conn.close()

    pipe = DailyPipeline(db_path=db, platform="OZON")
    r = pipe.run(do_import=False, do_score=False, do_selection=False,
                 do_orchestrate=False, do_reflect=True, triggered_by="test")
    fb = r["stages"]["reflect"]["feedback"]
    assert fb["status"] == "success"
    assert fb["scanned"] == 1 and fb["memories_written"] >= 1
    # 类目维度 outcome 记忆已落库 → 修好的选品 recall 下次就能看到这条「前车之鉴」
    cat_mem = MEM.list_memories(db, scope="category:77", mem_type="outcome")
    assert any("fail" in m["content"] for m in cat_mem)


def test_pipeline_reflect_can_be_disabled(db):
    pipe = DailyPipeline(db_path=db, platform="OZON")
    r = pipe.run(do_import=False, do_score=False, do_selection=False,
                 do_orchestrate=False, do_reflect=False, triggered_by="test")
    assert r["stages"]["reflect"]["status"] == "skipped"
    assert MEM.list_memories(db, scope="category:77", mem_type="experience") == []


def test_pipeline_reflect_on_by_default(db):
    """不传 do_reflect → 默认开（每日自动转泵）。"""
    pipe = DailyPipeline(db_path=db, platform="OZON")
    r = pipe.run(do_import=False, do_score=False, do_selection=False, triggered_by="test")
    assert r["stages"]["reflect"]["status"] == "success"
