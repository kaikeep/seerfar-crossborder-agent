# -*- coding: utf-8 -*-
import json
import sqlite3
from pathlib import Path

from services import ope

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _make_db(tmp_path: Path) -> str:
    db = tmp_path / "ope.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(db)


def _insert_decision(conn, cid: str, action: str, propensity: float, final_score: float):
    feat = {"final_score": final_score, "opportunity_score": final_score}
    conn.execute(
        "INSERT INTO decision_event "
        "(candidate_id, action, features_json, propensity, is_exploration, created_at) "
        "VALUES (?,?,?,?,?,datetime('now'))",
        (cid, action, json.dumps(feat), propensity, 1 if propensity < 1 else 0),
    )


def test_ope_empty_report_is_safe(tmp_path):
    db = _make_db(tmp_path)
    r = ope.report(db)
    assert r["ok"] is True
    assert r["dataset"]["n_rows"] == 0
    assert r["evaluation"]["evaluable"] is False


def test_evaluate_logged_policy_matches_average_reward(tmp_path):
    db = _make_db(tmp_path)
    conn = sqlite3.connect(db)
    _insert_decision(conn, "a", "accept", 1.0, 90)
    _insert_decision(conn, "r", "reject", 1.0, 30)
    _insert_decision(conn, "d", "defer", 1.0, 60)
    conn.commit()
    conn.close()

    r = ope.report(db, target_policy="logged")
    assert r["dataset"]["n_rows"] == 3
    # logged target has weight 1 for every row; value = (1 + 0 + 0.3)/3
    assert abs(r["evaluation"]["ips"] - 0.433333) < 0.001
    assert abs(r["evaluation"]["snips"] - 0.433333) < 0.001


def test_score_rule_reweights_exploration_rows(tmp_path):
    db = _make_db(tmp_path)
    conn = sqlite3.connect(db)
    _insert_decision(conn, "hi", "accept", 1.0, 90)
    _insert_decision(conn, "lo", "reject", 0.1, 30)
    conn.commit()
    conn.close()

    r = ope.report(db, target_policy="score_rule", clip_weight=20)
    assert r["dataset"]["n_rows"] == 2
    assert r["evaluation"]["max_weight"] >= 0.5
    assert r["evaluation"]["effective_sample_size"] > 0


def test_feedback_reward_joins_candidate_feedback(tmp_path):
    db = _make_db(tmp_path)
    conn = sqlite3.connect(db)
    _insert_decision(conn, "c1", "accept", 1.0, 90)
    conn.execute(
        "INSERT INTO candidate_feedback (candidate_id, predicted_grade, outcome, actual_profit_rate) "
        "VALUES ('c1','A','success',0.2)"
    )
    conn.commit()
    conn.close()

    r = ope.report(db, reward_source="feedback", target_policy="logged")
    assert r["dataset"]["n_rows"] == 1
    assert r["evaluation"]["logged_value"] == 1.0

