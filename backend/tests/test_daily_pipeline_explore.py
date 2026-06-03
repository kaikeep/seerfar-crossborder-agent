# -*- coding: utf-8 -*-
"""daily_pipeline 探索 Stage 接入测试。

修复前：exploration.form_and_stamp 只有 HTTP 端点，没接进主流程 →
candidate 从不被盖 propensity 戳 → decision_event 的 slate_id/propensity 永远 NULL，
OPE(off-policy 评估)地基是空的。
修复后：DailyPipeline Stage 3.5 自动 form_and_stamp；运营拍板时 decision_event 拿到这些字段。
"""
import sqlite3
from pathlib import Path

import pytest

from services import decision_service as D
from services.daily_pipeline import DailyPipeline

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "pipe_explore.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    # 6 个有评分的 SELECTED 候选（池 > k，才会真正发生探索）
    for i in range(6):
        conn.execute(
            "INSERT INTO product_candidate "
            "(candidate_id, platform, category_id, name_cn, opportunity_score, status) "
            "VALUES (?,?,?,?,?, 'SELECTED')",
            (f"cand_{i}", "OZON", "77", f"品{i}", float(100 - i * 5)),
        )
    conn.commit()
    conn.close()
    return str(p)


def _run_explore_only(db, **explore_opts):
    pipe = DailyPipeline(db_path=db, platform="OZON")
    return pipe.run(
        do_import=False, do_score=False, do_selection=False,
        do_orchestrate=False, do_reflect=False,
        do_explore=True, explore_opts=explore_opts, triggered_by="test",
    )


def test_pipeline_explore_stamps_candidates(db):
    r = _run_explore_only(db, k=3, epsilon=0.3, seed=42)
    ex = r["stages"]["explore"]
    assert ex["status"] == "success"
    assert ex["slate_id"].startswith("slate_")
    assert ex["stamped"] == 3                 # slate 大小 = k
    assert ex["n_exploration"] >= 1           # ε=0.3, k=3 → round=1 个探索位
    assert ex["policy_version"] == "egreedy_v1"


def test_explore_feeds_propensity_into_decision_event(db):
    """端到端：探索盖戳 → record_decision 回读 → decision_event 拿到 slate_id/propensity。"""
    r = _run_explore_only(db, k=3, epsilon=0.3, seed=42)
    slate_id = r["stages"]["explore"]["slate_id"]

    # cand_0 是最高分 → 必是利用项、必在 slate 里（propensity=1.0）
    D.record_decision(db, candidate_id="cand_0", action="reject", reason="太重")

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT slate_id, propensity, is_exploration, policy_version "
        "FROM decision_event WHERE candidate_id='cand_0'"
    ).fetchone()
    conn.close()

    assert row is not None
    assert row["slate_id"] == slate_id        # 修复点：不再是 NULL
    assert row["propensity"] == 1.0           # 利用项被展示概率为 1
    assert row["policy_version"] == "egreedy_v1"
    assert row["is_exploration"] == 0


def test_explore_can_be_disabled(db):
    pipe = DailyPipeline(db_path=db, platform="OZON")
    r = pipe.run(do_import=False, do_score=False, do_selection=False,
                 do_orchestrate=False, do_reflect=False, do_explore=False,
                 triggered_by="test")
    assert r["stages"]["explore"]["status"] == "skipped"


def test_explore_on_by_default(db):
    """不传 do_explore → 默认开。"""
    pipe = DailyPipeline(db_path=db, platform="OZON")
    r = pipe.run(do_import=False, do_score=False, do_selection=False,
                 do_orchestrate=False, do_reflect=False, triggered_by="test")
    assert r["stages"]["explore"]["status"] == "success"


def test_explore_skips_when_no_scored_candidates(tmp_path):
    p = tmp_path / "empty.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    r = _run_explore_only(str(p), k=3, epsilon=0.3)
    assert r["stages"]["explore"]["status"] == "skipped"
