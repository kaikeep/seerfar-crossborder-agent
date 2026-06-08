# -*- coding: utf-8 -*-
import json
import sqlite3
from pathlib import Path

from services import preference_model as PM

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _make_db(tmp_path: Path) -> str:
    db = tmp_path / "pm.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(db)


def _insert_event(conn, cid: str, action: str, final_score: float, profit_rate: float, weight_g: float):
    feat = {
        "final_score": final_score,
        "opportunity_score": final_score,
        "profit_rate": profit_rate,
        "weight_g": weight_g,
    }
    conn.execute(
        "INSERT INTO decision_event "
        "(candidate_id, action, features_json, propensity, is_exploration, created_at) "
        "VALUES (?,?,?,?,?,datetime('now'))",
        (cid, action, json.dumps(feat), 1.0, 0),
    )


def test_preference_status_empty_is_not_ready(tmp_path):
    db = _make_db(tmp_path)
    st = PM.status(db)
    assert st["ready_to_train"] is False
    assert st["dataset"]["n_samples"] == 0


def test_train_model_safely_disabled_when_samples_low(tmp_path):
    db = _make_db(tmp_path)
    conn = sqlite3.connect(db)
    _insert_event(conn, "c1", "accept", 90, 0.45, 200)
    _insert_event(conn, "c2", "reject", 40, 0.10, 2500)
    conn.commit()
    conn.close()

    r = PM.train_model(db, min_samples=10)
    assert r["ok"] is True
    assert r["enabled"] is False
    assert "样本不足" in r["reason"]


def test_train_and_predict_synthetic_preference(tmp_path):
    db = _make_db(tmp_path)
    conn = sqlite3.connect(db)
    for i in range(20):
        _insert_event(conn, f"a{i}", "accept", 82 + i % 8, 0.35 + i * 0.002, 150 + i)
        _insert_event(conn, f"r{i}", "reject", 35 + i % 8, 0.05 + i * 0.001, 1800 + i * 10)
    conn.commit()
    conn.close()

    trained = PM.train_model(db, min_samples=20, min_per_class=5, epochs=300)
    assert trained["enabled"] is True
    model = trained["model"]

    good = PM.predict_accept_proba(
        {"final_score": 92, "opportunity_score": 92, "profit_rate": 0.5, "weight_g": 120},
        model,
    )
    bad = PM.predict_accept_proba(
        {"final_score": 30, "opportunity_score": 30, "profit_rate": 0.02, "weight_g": 3000},
        model,
    )
    assert good["ok"] and bad["ok"]
    assert good["p_accept"] > bad["p_accept"]
    assert good["top_contributions"]


def test_build_dataset_ignores_defer(tmp_path):
    db = _make_db(tmp_path)
    conn = sqlite3.connect(db)
    _insert_event(conn, "a", "accept", 80, 0.3, 200)
    _insert_event(conn, "r", "reject", 30, 0.1, 2000)
    _insert_event(conn, "d", "defer", 50, 0.2, 800)
    conn.commit()
    conn.close()

    ds = PM.build_dataset(db)
    assert ds["n_samples"] == 2
    assert ds["n_positive"] == 1
    assert ds["n_negative"] == 1

