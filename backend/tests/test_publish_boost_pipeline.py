# -*- coding: utf-8 -*-
"""publish_and_boost_pipeline 串联 + boost API 端点（mock Ozon，离线）。

覆盖：
  - pipeline 全程跑通（mock：publish→imported→boost skip 因 mock 评分 85→无可补则停）
  - pipeline do_boost=False 跳过评分阶段
  - content-rating 端点：无 product_id 报错
  - boost-score / publish-and-boost 端点 200（AUTH 默认关）
"""
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.ozon_client import OzonClient
from services import ozon_publisher as P

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _seed(db: Path):
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    listing = {
        "title_ru": "Соломенная шляпа",
        "description_ru": "Стильная летняя шляпа с широкими полями." * 2,
        "ozon_attributes": {"Пол": "Женский", "Сезон": "Лето"},
        "image_assets": [{"image": {"hosted_url": "https://pub.example/a.jpg", "url": "x"}}],
    }
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, status, current_stage, extra_json) "
        "VALUES ('cand_pl', 'OZON', '太阳帽', 'READY_FOR_REVIEW', 'listing', ?)",
        (json.dumps({"listing": listing, "weight_g": 200}, ensure_ascii=False),))
    conn.execute(
        "INSERT INTO supplier_candidate (task_id, candidate_id, supplier_name, purchase_price_cny, raw_json, status, rank_no) "
        "VALUES ('t_pl', 'cand_pl', 'sup', 9.5, ?, 'shortlisted', 1)",
        (json.dumps({"weight_g": 200}),))
    conn.commit()
    conn.close()


def test_pipeline_full_mock(tmp_path):
    """mock 模式：prepare→publish→poll(imported)→boost。各 stage 都 ok。"""
    db = tmp_path / "pl.db"
    _seed(db)
    client = OzonClient(mock=True)
    r = P.publish_and_boost_pipeline(
        str(db), "cand_pl", description_category_id=41777465, type_id=93167,
        poll_attempts=2, poll_interval=0, boost_wait=0, client=client)
    assert r["ok"] is True, r
    assert r["stages"]["prepare"]["ok"] is True
    assert r["stages"]["publish"]["ok"] is True
    # mock get_import_info 立即 imported，product_id 应就绪
    assert r["product_id"] is not None
    assert "boost" in r["stages"]


def test_pipeline_skip_boost(tmp_path):
    """do_boost=False → boost stage 标记 skipped，不查评分。"""
    db = tmp_path / "pl2.db"
    _seed(db)
    client = OzonClient(mock=True)
    r = P.publish_and_boost_pipeline(
        str(db), "cand_pl", description_category_id=1, type_id=1,
        poll_attempts=2, poll_interval=0, do_boost=False, client=client)
    assert r["ok"] is True
    assert r["stages"]["boost"].get("skipped") == "do_boost=False"
    assert r["final_rating"] is None


def test_pipeline_prepare_fail_short_circuits(tmp_path):
    """候选不存在 → prepare 失败 → 短路，不进 publish。"""
    db = tmp_path / "pl3.db"
    _seed(db)
    client = OzonClient(mock=True)
    r = P.publish_and_boost_pipeline(
        str(db), "no_such_cand", description_category_id=1, type_id=1, client=client)
    assert r["ok"] is False
    assert r["stage"] == "prepare"
    assert "publish" not in r["stages"]


# ──────────────────────────── API 端点（AUTH 默认关）────────────────────────────
def _app_client(monkeypatch, db: Path):
    import importlib
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    monkeypatch.setenv("OZON_MOCK", "1")
    import main
    importlib.reload(main)
    # router 模块在 import 时已 `from core import DB_PATH` 绑定真路径——直接 patch 它
    import routers.ozon as ozon_router
    monkeypatch.setattr(ozon_router, "DB_PATH", str(db), raising=False)
    return TestClient(main.app)


def test_content_rating_endpoint_no_product(tmp_path, monkeypatch):
    """没上架过 → content-rating 报 no_product_id。"""
    db = tmp_path / "api.db"
    _seed(db)
    c = _app_client(monkeypatch, db)
    r = c.get("/api/candidates/cand_pl/content-rating")
    assert r.status_code == 200
    assert r.json()["success"] is False
    assert "product_id" in (r.json().get("error") or "")


def test_boost_score_endpoint(tmp_path, monkeypatch):
    """boost-score 端点：没 product_id 时 service 返回 ok=False，端点转 fail。"""
    db = tmp_path / "api2.db"
    _seed(db)
    c = _app_client(monkeypatch, db)
    r = c.post("/api/candidates/cand_pl/boost-score",
               json={"description_category_id": 1, "type_id": 1, "max_iter": 1, "wait_seconds": 0})
    assert r.status_code == 200
    # 没上架过 → success False
    assert r.json()["success"] is False
