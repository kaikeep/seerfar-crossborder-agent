# -*- coding: utf-8 -*-
"""OpenClaw gateway workflow tests."""
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def client(tmp_path):
    db = tmp_path / "openclaw.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.execute(
        """
        INSERT INTO product_candidate
          (candidate_id, platform, category_id, name_cn, name_ru,
           source_type, status, current_stage)
        VALUES ('cand_oc_1', 'OZON', 'cat_1', '硅胶手机壳', 'чехол',
                'manual', 'SELECTED', 'selection')
        """
    )
    conn.commit()
    conn.close()

    import core
    import main
    import routers.openclaw as openclaw_router

    core.DB_PATH = db
    main.DB_PATH = db
    openclaw_router.DB_PATH = db
    return TestClient(main.app, raise_server_exceptions=False)


def test_openclaw_task_claim_callback_updates_candidate(client):
    created = client.post(
        "/api/openclaw/tasks",
        json={
            "candidate_id": "cand_oc_1",
            "target_price_rub": 1290,
            "notes": "test run",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["success"] is True
    task_id = body["data"]["task_id"]
    assert body["data"]["status"] == "queued"

    pending = client.get("/api/openclaw/tasks/pending?worker_id=oc-local-1&limit=1")
    assert pending.status_code == 200, pending.text
    tasks = pending.json()["data"]["tasks"]
    assert len(tasks) == 1
    assert tasks[0]["task_id"] == task_id
    assert tasks[0]["product_name_cn"] == "硅胶手机壳"

    empty = client.get("/api/openclaw/tasks/pending?worker_id=oc-local-2&limit=1")
    assert empty.status_code == 200
    assert empty.json()["data"]["count"] == 0

    callback = client.post(
        "/api/openclaw/callback",
        json={
            "task_id": task_id,
            "status": "success",
            "decision": "找到一个适合小批量测品的供应商",
            "suppliers": [
                {
                    "supplier_name": "义乌测试工厂",
                    "product_title": "硅胶手机壳 透明款",
                    "product_url": "https://detail.1688.com/offer/test.html",
                    "purchase_price_cny": 8.6,
                    "moq": 2,
                    "location": "浙江义乌",
                    "supplier_years": 5,
                    "is_factory": True,
                    "similarity_score": 0.88,
                    "supplier_score": 86,
                    "profit_rate": 0.42,
                    "rank": 1,
                    "recommendation": "价格和 MOQ 适合首批测品",
                    "risk_points": ["需确认包装尺寸"],
                }
            ],
        },
    )
    assert callback.status_code == 200, callback.text
    assert callback.json()["data"]["status"] == "success"
    assert callback.json()["data"]["supplier_count"] == 1

    detail = client.get(f"/api/openclaw/tasks/{task_id}")
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["task"]["status"] == "success"
    assert data["suppliers"][0]["supplier_name"] == "义乌测试工厂"

    cand = client.get("/api/candidates/cand_oc_1")
    assert cand.status_code == 200, cand.text
    cand_data = cand.json()["data"]
    assert cand_data["candidate"]["status"] == "SOURCE_FOUND"
    assert cand_data["suppliers"][0]["task_id"] == task_id
