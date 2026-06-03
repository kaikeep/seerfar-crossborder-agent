# -*- coding: utf-8 -*-
"""只读端点冒烟测试：确保关键 GET 端点不抛 500（NameError/import 级回归的安全网）。

背景：重构精简 import 时漏掉 `date`，导致 /api/dashboard/daily-ops 运行时 NameError
（HTTP 500），但因为没有任何测试打这些端点，285 个单测仍全绿、线上才发现。
本测试用 TestClient + 临时空库打一遍主要只读端点，断言 status < 500。
不校验业务数据（空库即可），只兜住"端点一调就崩"这类回归。
"""
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """指向临时空库（按 init_schema 建表），repoint 所有持有 DB_PATH 的模块。"""
    db = tmp_path_factory.mktemp("smoke") / "smoke.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()

    import core
    import main
    core.DB_PATH = db                      # get_db() 经 core 全局解析
    main.DB_PATH = db                      # main 内 str(DB_PATH) 直接引用
    for mod in ("routers.agents", "routers.fulfillment", "routers.memory", "routers.ozon"):
        m = __import__(mod, fromlist=["DB_PATH"])
        if hasattr(m, "DB_PATH"):
            m.DB_PATH = db
    return TestClient(main.app, raise_server_exceptions=False)


# 只读 GET 端点（不需要鉴权 / 不写库）
READONLY_GETS = [
    "/health",
    "/api/dashboard/daily-ops?platform=OZON",
    "/api/dashboard/overview?platform=OZON",
    "/api/dashboard/trends?platform=OZON",
    "/api/dashboard/state-flow?platform=OZON",
    "/api/dashboard/llm-usage?platform=OZON",
    "/api/candidates",
    "/api/orchestrator/jobs?limit=5",
    "/api/ops/pipeline-runs?limit=5",
    "/api/analysis/opportunity-ranking?limit=5",
    "/api/agents/health",
    "/api/agents/reports?limit=5",
    "/api/ozon/health",
    "/api/fulfillment/summary",
    "/api/inventory/low-stock",
    "/api/memory?limit=5",
    "/api/preferences",
    "/api/analysis/decision-insights",
]


@pytest.mark.parametrize("path", READONLY_GETS)
def test_readonly_get_not_500(client, path):
    r = client.get(path)
    assert r.status_code < 500, f"{path} → {r.status_code}: {r.text[:200]}"


def test_daily_ops_returns_envelope(client):
    """专项守住踩过的坑：daily-ops 必须正常返回信封（曾因缺 date import 而 500）。"""
    r = client.get("/api/dashboard/daily-ops?platform=OZON")
    assert r.status_code == 200
    body = r.json()
    assert body.get("success") is True and "data" in body
