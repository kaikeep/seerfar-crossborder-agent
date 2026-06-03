# -*- coding: utf-8 -*-
"""履约层服务测试（Step 9）：销售订单 / 物流 / 库存。"""
import sqlite3
from pathlib import Path

import pytest

from services import fulfillment_service as F

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    """临时库 + 一个候选，方便建单/库存。"""
    p = tmp_path / "fulfil.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn) "
        "VALUES ('cand_test', 'ozon', '测试品')"
    )
    conn.commit()
    conn.close()
    return str(p)


# ── 订单 ──
def test_create_order_autoid_and_revenue(db):
    r = F.create_order(db, {"candidate_id": "cand_test", "qty": 3, "sell_price_rub": 100})
    assert r["ok"]
    o = r["order"]
    assert o["order_id"].startswith("ord_")
    assert o["revenue_rub"] == 300.0  # qty*price 自动算
    assert o["status"] == "NEW"


def test_create_order_rejects_bad_status(db):
    r = F.create_order(db, {"candidate_id": "cand_test", "status": "WAT"})
    assert not r["ok"] and "状态" in r["error"]


def test_create_order_rejects_unknown_candidate(db):
    r = F.create_order(db, {"candidate_id": "nope"})
    assert not r["ok"] and "候选不存在" in r["error"]


def test_duplicate_order_id_rejected(db):
    F.create_order(db, {"order_id": "ord_x", "candidate_id": "cand_test"})
    r = F.create_order(db, {"order_id": "ord_x", "candidate_id": "cand_test"})
    assert not r["ok"] and "已存在" in r["error"]


def test_list_and_filter_orders(db):
    F.create_order(db, {"order_id": "ord_a", "candidate_id": "cand_test", "status": "NEW"})
    F.create_order(db, {"order_id": "ord_b", "candidate_id": "cand_test", "status": "DELIVERED"})
    assert len(F.list_orders(db)) == 2
    assert len(F.list_orders(db, status="NEW")) == 1
    assert F.list_orders(db, status="NEW")[0]["shipment_count"] == 0


def test_update_order(db):
    F.create_order(db, {"order_id": "ord_u", "candidate_id": "cand_test"})
    r = F.update_order(db, "ord_u", {"status": "cancelled", "note": "客户取消"})
    assert r["ok"]
    assert r["order"]["status"] == "CANCELLED"
    assert r["order"]["note"] == "客户取消"


# ── 物流 ──
def test_shipment_bumps_order_to_shipped(db):
    F.create_order(db, {"order_id": "ord_s", "candidate_id": "cand_test"})
    r = F.create_shipment(db, "ord_s", {"carrier": "CDEK", "tracking_no": "TN1"})
    assert r["ok"]
    assert r["shipment"]["shipment_id"].startswith("shp_")
    assert F.get_order(db, "ord_s")["status"] == "SHIPPED"


def test_shipment_delivered_marks_order_delivered(db):
    F.create_order(db, {"order_id": "ord_d", "candidate_id": "cand_test"})
    sr = F.create_shipment(db, "ord_d", {"status": "IN_TRANSIT"})
    shp = sr["shipment"]["shipment_id"]
    ur = F.update_shipment(db, shp, {"status": "delivered"})
    assert ur["ok"]
    assert ur["shipment"]["delivered_at"]  # 自动填
    assert F.get_order(db, "ord_d")["status"] == "DELIVERED"


def test_shipment_on_missing_order(db):
    r = F.create_shipment(db, "nope", {})
    assert not r["ok"] and "订单不存在" in r["error"]


def test_get_order_includes_shipments(db):
    F.create_order(db, {"order_id": "ord_g", "candidate_id": "cand_test"})
    F.create_shipment(db, "ord_g", {"carrier": "X"})
    o = F.get_order(db, "ord_g")
    assert len(o["shipments"]) == 1


# ── 库存 ──
def test_inventory_upsert_then_update(db):
    r1 = F.upsert_inventory(db, {
        "candidate_id": "cand_test", "warehouse": "RU_MOSCOW", "sku": "S1",
        "on_hand": 50, "reorder_point": 10, "reorder_qty": 100,
    })
    assert r1["ok"] and r1["item"]["on_hand"] == 50
    r2 = F.upsert_inventory(db, {
        "candidate_id": "cand_test", "warehouse": "RU_MOSCOW", "sku": "S1", "on_hand": 20,
    })
    assert r2["ok"] and r2["item"]["on_hand"] == 20  # 更新非新建
    assert len(F.list_inventory(db, candidate_id="cand_test")) == 1


def test_inventory_requires_keys(db):
    assert not F.upsert_inventory(db, {"candidate_id": "cand_test"})["ok"]


def test_low_stock_detection(db):
    F.upsert_inventory(db, {
        "candidate_id": "cand_test", "warehouse": "RU", "sku": "A",
        "on_hand": 5, "reserved": 0, "reorder_point": 10, "reorder_qty": 80,
    })
    F.upsert_inventory(db, {
        "candidate_id": "cand_test", "warehouse": "RU", "sku": "B",
        "on_hand": 100, "reserved": 0, "reorder_point": 10,
    })
    low = F.low_stock(db)
    assert len(low) == 1
    assert low[0]["sku"] == "A"
    assert low[0]["suggest_qty"] == 80


def test_domestic_order_deducts_inventory(db):
    F.upsert_inventory(db, {
        "candidate_id": "cand_test", "warehouse": "RU", "sku": "K", "on_hand": 30,
    })
    F.create_order(db, {
        "candidate_id": "cand_test", "fulfillment_mode": "DOMESTIC_FBS",
        "status": "SHIPPED", "warehouse": "RU", "sku": "K", "qty": 12,
    })
    inv = F.list_inventory(db, candidate_id="cand_test")[0]
    assert inv["on_hand"] == 18  # 30 - 12


# ── 汇总 ──
def test_summary(db):
    F.create_order(db, {"order_id": "o1", "candidate_id": "cand_test",
                        "status": "NEW", "sell_price_rub": 200, "qty": 1})
    F.create_order(db, {"order_id": "o2", "candidate_id": "cand_test",
                        "status": "CANCELLED", "sell_price_rub": 999, "qty": 1})
    s = F.summary(db)
    assert s["orders_total"] == 2
    assert s["orders_by_status"]["NEW"] == 1
    assert s["revenue_rub"] == 200.0  # CANCELLED 不计
