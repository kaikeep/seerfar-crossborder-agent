# -*- coding: utf-8 -*-
"""OpenClaw 交互入口 Gateway：today / card / command（人在回路 accept-reject / 唤醒）。

离线：temp DB + 假候选，不联网、不调 LLM。锁住"方向盘"三条核心能力的行为。
"""
import json
import sqlite3
from datetime import date
from pathlib import Path

from services import gateway_service as G

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _setup(tmp_path: Path) -> Path:
    db = tmp_path / "gw.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    today = date.today().isoformat()
    # 今日有一条 category_daily → data_fresh
    conn.execute(
        "INSERT INTO category_daily (platform, snapshot_date, category_id, category_name) "
        "VALUES ('OZON', ?, 'c1', '太阳帽')", (today,))
    listing = {"listing": {"title_ru": "Шляпа"}, "profit_result": {"profit_rate": 0.28}}
    conn.executemany(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, status, current_stage, extra_json) "
        "VALUES (?,?,?,?,?,?)",
        [
            ("c_sel", "OZON", "选中品", "SELECTED", "selection", None),
            ("c_disc", "OZON", "发现品", "DISCOVERED", "selection", None),
            ("c_rev", "OZON", "待审品", "READY_FOR_REVIEW", "listing", json.dumps(listing, ensure_ascii=False)),
            ("c_rej", "OZON", "废品", "REJECTED", "selection", None),
        ])
    conn.commit()
    conn.close()
    return db


def test_today_report(tmp_path):
    db = _setup(tmp_path)
    rep = G.today_report(str(db))
    assert rep["data_fresh"] is True                      # 今日有数据
    assert rep["candidates"]["new"] == 2                  # SELECTED + DISCOVERED
    assert rep["candidates"]["waiting_review"] == 1
    assert rep["candidates"]["failed"] == 1
    assert len(rep["next_actions"]) == 1                  # 只 READY_FOR_REVIEW 进待办
    assert rep["next_actions"][0]["candidate_id"] == "c_rev"


def test_candidate_card_actions(tmp_path):
    db = _setup(tmp_path)
    card = G.candidate_card(str(db), "c_rev")
    assert card["ok"] is True
    assert card["status"] == "READY_FOR_REVIEW"
    assert card["bucket"] == "waiting_review"
    assert abs(card["profit_rate"] - 0.28) < 1e-6
    # 待审候选可 accept/reject/上架
    assert "publish_to_ozon" in card["actions"]
    assert "accept_candidate" in card["actions"]


def test_command_reject_is_human_in_loop(tmp_path):
    """reject_candidate → record_decision → 候选转 REJECTED（人在回路落库）。"""
    db = _setup(tmp_path)
    r = G.dispatch_command(str(db), "reject_candidate", candidate_id="c_sel",
                           params={"reason": "退货率太高"}, actor="operator")
    assert r["ok"] is True
    conn = sqlite3.connect(db)
    try:
        st = conn.execute("SELECT status FROM product_candidate WHERE candidate_id='c_sel'").fetchone()[0]
        ev = conn.execute("SELECT COUNT(*) FROM decision_event WHERE candidate_id='c_sel'").fetchone()[0]
    finally:
        conn.close()
    assert st == "REJECTED"
    assert ev == 1, "决策应落 decision_event（ML 样本）"


def test_command_accept_promotes_discovered(tmp_path):
    db = _setup(tmp_path)
    r = G.dispatch_command(str(db), "accept_candidate", candidate_id="c_disc", actor="operator")
    assert r["ok"] is True
    conn = sqlite3.connect(db)
    try:
        st = conn.execute("SELECT status FROM product_candidate WHERE candidate_id='c_disc'").fetchone()[0]
    finally:
        conn.close()
    assert st == "SELECTED", "DISCOVERED accept → SELECTED"


def test_command_get_today_and_unknown(tmp_path):
    db = _setup(tmp_path)
    r = G.dispatch_command(str(db), "get_today")
    assert r["ok"] is True and "candidates" in r["result"]
    bad = G.dispatch_command(str(db), "no_such_cmd")
    assert bad["ok"] is False
    assert "supported" in bad
