# -*- coding: utf-8 -*-
"""履约层服务（Step 9）：销售订单 / 物流跟踪 / 本土仓库存。

职责:
  1. 销售订单 CRUD（手工录入，将来 Ozon API 自动回填）
  2. 物流跟踪：建包裹 / 改状态，签收时联动回写订单状态
  3. 本土仓库存：upsert / 调整数量 / 低库存清单（喂 Step 11 补货 Agent）
  4. 跟单看板汇总（在途订单 / 在途包裹 / 低库存）

设计考量（沿用 feedback_service 约定）:
  - 服务层不长期持有 connection，接收 db_path → 易测试
  - 纯 Python，不调 LLM
  - 订单/包裹状态机宽松校验：只拦明显非法值，不强约束流转顺序（手工运营容错）
"""
import json
import sqlite3
from typing import Any, Dict, List, Optional

from services.common import connect as _conn, gen_id as _gen_id, now_str as _now

# ── 状态枚举（宽松校验用）──
ORDER_STATUSES = {"NEW", "PROCURING", "SHIPPED", "DELIVERED", "RETURNED", "CANCELLED"}
SHIPMENT_STATUSES = {"PENDING", "IN_TRANSIT", "DELIVERED", "EXCEPTION"}
FULFILLMENT_MODES = {"CROSSBORDER_FBP", "DOMESTIC_FBS"}


# ════════════════════════════════════════════════════════════════
# 销售订单
# ════════════════════════════════════════════════════════════════
def create_order(db_path: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """建一条销售订单。candidate_id 给了就校验存在性；revenue 没给就用 qty*price 算。

    返回 {"ok": True, "order": {...}} 或 {"ok": False, "error": "..."}
    """
    status = (data.get("status") or "NEW").upper()
    if status not in ORDER_STATUSES:
        return {"ok": False, "error": f"非法订单状态: {status}"}
    mode = data.get("fulfillment_mode")
    if mode and mode not in FULFILLMENT_MODES:
        return {"ok": False, "error": f"非法履约模式: {mode}"}

    qty = int(data.get("qty") or 1)
    price = data.get("sell_price_rub")
    revenue = data.get("revenue_rub")
    if revenue is None and price is not None:
        revenue = round(float(price) * qty, 2)

    conn = _conn(db_path)
    try:
        cand_id = data.get("candidate_id")
        if cand_id:
            hit = conn.execute(
                "SELECT 1 FROM product_candidate WHERE candidate_id=?", (cand_id,)
            ).fetchone()
            if not hit:
                return {"ok": False, "error": f"候选不存在: {cand_id}"}

        order_id = data.get("order_id") or _gen_id("ord")
        if conn.execute("SELECT 1 FROM sales_order WHERE order_id=?", (order_id,)).fetchone():
            return {"ok": False, "error": f"订单已存在: {order_id}"}

        now = _now()
        conn.execute(
            "INSERT INTO sales_order "
            "(order_id, candidate_id, platform, sku, qty, sell_price_rub, revenue_rub, "
            " fulfillment_mode, status, warehouse, customer_region, ordered_at, note, "
            " extra_json, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                order_id, cand_id, data.get("platform") or "ozon", data.get("sku"),
                qty, price, revenue, mode, status, data.get("warehouse"),
                data.get("customer_region"), data.get("ordered_at") or now,
                data.get("note"),
                json.dumps(data["extra"], ensure_ascii=False) if data.get("extra") else None,
                now, now,
            ),
        )
        # 本土单且已出库：从库存扣减（占用 reserved → on_hand）
        if mode == "DOMESTIC_FBS" and cand_id and status in ("SHIPPED", "DELIVERED"):
            _deduct_inventory(conn, cand_id, data.get("warehouse"), data.get("sku"), qty)
        conn.commit()
        return {"ok": True, "order": _get_order_row(conn, order_id)}
    finally:
        conn.close()


def list_orders(
    db_path: str,
    status: Optional[str] = None,
    candidate_id: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """订单列表，可按状态 / 候选过滤，附带包裹数。"""
    conn = _conn(db_path)
    try:
        where, params = [], []
        if status:
            where.append("o.status=?")
            params.append(status.upper())
        if candidate_id:
            where.append("o.candidate_id=?")
            params.append(candidate_id)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        rows = conn.execute(
            "SELECT o.*, "
            "(SELECT COUNT(*) FROM shipment s WHERE s.order_id=o.order_id) AS shipment_count "
            f"FROM sales_order o {where_sql} ORDER BY o.created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_order(db_path: str, order_id: str) -> Optional[Dict[str, Any]]:
    """单个订单详情，含其所有包裹。"""
    conn = _conn(db_path)
    try:
        order = _get_order_row(conn, order_id)
        if not order:
            return None
        shipments = conn.execute(
            "SELECT * FROM shipment WHERE order_id=? ORDER BY created_at", (order_id,)
        ).fetchall()
        order["shipments"] = [dict(s) for s in shipments]
        return order
    finally:
        conn.close()


def update_order(db_path: str, order_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """改订单（部分字段）。改 status 时校验合法值。"""
    allowed = {
        "status", "qty", "sell_price_rub", "revenue_rub", "fulfillment_mode",
        "warehouse", "customer_region", "note", "sku",
    }
    fields = {k: v for k, v in patch.items() if k in allowed and v is not None}
    if not fields:
        return {"ok": False, "error": "无可更新字段"}
    if "status" in fields:
        fields["status"] = str(fields["status"]).upper()
        if fields["status"] not in ORDER_STATUSES:
            return {"ok": False, "error": f"非法订单状态: {fields['status']}"}

    conn = _conn(db_path)
    try:
        if not conn.execute("SELECT 1 FROM sales_order WHERE order_id=?", (order_id,)).fetchone():
            return {"ok": False, "error": f"订单不存在: {order_id}"}
        cols = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
        conn.execute(
            f"UPDATE sales_order SET {cols} WHERE order_id=?",
            (*fields.values(), _now(), order_id),
        )
        conn.commit()
        return {"ok": True, "order": _get_order_row(conn, order_id)}
    finally:
        conn.close()


def _get_order_row(conn: sqlite3.Connection, order_id: str) -> Optional[Dict[str, Any]]:
    r = conn.execute("SELECT * FROM sales_order WHERE order_id=?", (order_id,)).fetchone()
    return dict(r) if r else None


# ════════════════════════════════════════════════════════════════
# 物流跟踪
# ════════════════════════════════════════════════════════════════
def create_shipment(db_path: str, order_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """给订单建一个包裹。建包裹默认把订单推到 SHIPPED（除非订单已 DELIVERED/RETURNED）。"""
    status = (data.get("status") or "PENDING").upper()
    if status not in SHIPMENT_STATUSES:
        return {"ok": False, "error": f"非法物流状态: {status}"}

    conn = _conn(db_path)
    try:
        order = _get_order_row(conn, order_id)
        if not order:
            return {"ok": False, "error": f"订单不存在: {order_id}"}

        shipment_id = data.get("shipment_id") or _gen_id("shp")
        now = _now()
        conn.execute(
            "INSERT INTO shipment "
            "(shipment_id, order_id, carrier, tracking_no, status, shipped_at, eta, "
            " delivered_at, cost_rub, note, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                shipment_id, order_id, data.get("carrier"), data.get("tracking_no"),
                status, data.get("shipped_at") or (now if status != "PENDING" else None),
                data.get("eta"), data.get("delivered_at"), data.get("cost_rub"),
                data.get("note"), now, now,
            ),
        )
        # 联动订单状态
        if order["status"] in ("NEW", "PROCURING"):
            conn.execute(
                "UPDATE sales_order SET status='SHIPPED', updated_at=? WHERE order_id=?",
                (now, order_id),
            )
        conn.commit()
        return {"ok": True, "shipment": _get_shipment_row(conn, shipment_id)}
    finally:
        conn.close()


def update_shipment(db_path: str, shipment_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """改包裹。status=DELIVERED 时自动填 delivered_at 并把订单推到 DELIVERED。"""
    allowed = {"status", "carrier", "tracking_no", "eta", "delivered_at", "cost_rub", "note"}
    fields = {k: v for k, v in patch.items() if k in allowed and v is not None}
    if not fields:
        return {"ok": False, "error": "无可更新字段"}
    if "status" in fields:
        fields["status"] = str(fields["status"]).upper()
        if fields["status"] not in SHIPMENT_STATUSES:
            return {"ok": False, "error": f"非法物流状态: {fields['status']}"}

    conn = _conn(db_path)
    try:
        shp = _get_shipment_row(conn, shipment_id)
        if not shp:
            return {"ok": False, "error": f"包裹不存在: {shipment_id}"}
        now = _now()
        if fields.get("status") == "DELIVERED" and not fields.get("delivered_at"):
            fields["delivered_at"] = now

        cols = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
        conn.execute(
            f"UPDATE shipment SET {cols} WHERE shipment_id=?",
            (*fields.values(), now, shipment_id),
        )
        # 签收 → 订单 DELIVERED
        if fields.get("status") == "DELIVERED":
            conn.execute(
                "UPDATE sales_order SET status='DELIVERED', updated_at=? "
                "WHERE order_id=? AND status NOT IN ('RETURNED','CANCELLED')",
                (now, shp["order_id"]),
            )
        conn.commit()
        return {"ok": True, "shipment": _get_shipment_row(conn, shipment_id)}
    finally:
        conn.close()


def _get_shipment_row(conn: sqlite3.Connection, shipment_id: str) -> Optional[Dict[str, Any]]:
    r = conn.execute("SELECT * FROM shipment WHERE shipment_id=?", (shipment_id,)).fetchone()
    return dict(r) if r else None


# ════════════════════════════════════════════════════════════════
# 本土仓库存
# ════════════════════════════════════════════════════════════════
def upsert_inventory(db_path: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """按 (candidate_id, warehouse, sku) 建/更新库存项。"""
    cand_id = data.get("candidate_id")
    warehouse = data.get("warehouse")
    if not cand_id or not warehouse:
        return {"ok": False, "error": "candidate_id 和 warehouse 必填"}
    sku = data.get("sku")

    conn = _conn(db_path)
    try:
        if not conn.execute(
            "SELECT 1 FROM product_candidate WHERE candidate_id=?", (cand_id,)
        ).fetchone():
            return {"ok": False, "error": f"候选不存在: {cand_id}"}

        now = _now()
        existing = conn.execute(
            "SELECT id FROM inventory_item WHERE candidate_id=? AND warehouse=? "
            "AND IFNULL(sku,'')=IFNULL(?,'')",
            (cand_id, warehouse, sku),
        ).fetchone()
        cols = {
            "on_hand": data.get("on_hand"),
            "reserved": data.get("reserved"),
            "reorder_point": data.get("reorder_point"),
            "reorder_qty": data.get("reorder_qty"),
            "unit_cost_cny": data.get("unit_cost_cny"),
            "note": data.get("note"),
        }
        cols = {k: v for k, v in cols.items() if v is not None}
        if existing:
            if cols:
                set_sql = ", ".join(f"{k}=?" for k in cols) + ", updated_at=?"
                conn.execute(
                    f"UPDATE inventory_item SET {set_sql} WHERE id=?",
                    (*cols.values(), now, existing["id"]),
                )
            inv_id = existing["id"]
        else:
            conn.execute(
                "INSERT INTO inventory_item "
                "(candidate_id, sku, warehouse, on_hand, reserved, reorder_point, "
                " reorder_qty, unit_cost_cny, note, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cand_id, sku, warehouse, int(cols.get("on_hand", 0) or 0),
                    int(cols.get("reserved", 0) or 0), int(cols.get("reorder_point", 0) or 0),
                    int(cols.get("reorder_qty", 0) or 0), cols.get("unit_cost_cny"),
                    cols.get("note"), now, now,
                ),
            )
            inv_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
        r = conn.execute("SELECT * FROM inventory_item WHERE id=?", (inv_id,)).fetchone()
        return {"ok": True, "item": dict(r)}
    finally:
        conn.close()


def list_inventory(
    db_path: str, candidate_id: Optional[str] = None, warehouse: Optional[str] = None
) -> List[Dict[str, Any]]:
    conn = _conn(db_path)
    try:
        where, params = [], []
        if candidate_id:
            where.append("candidate_id=?")
            params.append(candidate_id)
        if warehouse:
            where.append("warehouse=?")
            params.append(warehouse)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        rows = conn.execute(
            f"SELECT * FROM inventory_item {where_sql} ORDER BY candidate_id, warehouse",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def low_stock(db_path: str) -> List[Dict[str, Any]]:
    """可用量（on_hand-reserved）≤ reorder_point 的项，附建议补货量。喂 Step 11。"""
    conn = _conn(db_path)
    try:
        rows = conn.execute(
            "SELECT *, (on_hand - reserved) AS available "
            "FROM inventory_item "
            "WHERE reorder_point > 0 AND (on_hand - reserved) <= reorder_point "
            "ORDER BY (on_hand - reserved) ASC"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["suggest_qty"] = d["reorder_qty"] or max(d["reorder_point"] - d["available"], 0)
            out.append(d)
        return out
    finally:
        conn.close()


def _deduct_inventory(
    conn: sqlite3.Connection, candidate_id: str, warehouse: Optional[str],
    sku: Optional[str], qty: int,
) -> None:
    """本土单出库：on_hand 扣减（不低于 0）。无匹配库存项则跳过（容错）。"""
    if not warehouse:
        return
    row = conn.execute(
        "SELECT id, on_hand FROM inventory_item "
        "WHERE candidate_id=? AND warehouse=? AND IFNULL(sku,'')=IFNULL(?,'')",
        (candidate_id, warehouse, sku),
    ).fetchone()
    if not row:
        return
    new_on_hand = max((row["on_hand"] or 0) - qty, 0)
    conn.execute(
        "UPDATE inventory_item SET on_hand=?, updated_at=? WHERE id=?",
        (new_on_hand, _now(), row["id"]),
    )


# ════════════════════════════════════════════════════════════════
# 跟单看板汇总
# ════════════════════════════════════════════════════════════════
def summary(db_path: str) -> Dict[str, Any]:
    """履约总览：各状态订单数、在途包裹、低库存项数、近 7 日营收。"""
    conn = _conn(db_path)
    try:
        by_status = {
            r["status"]: r["n"]
            for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM sales_order GROUP BY status"
            ).fetchall()
        }
        in_transit = conn.execute(
            "SELECT COUNT(*) FROM shipment WHERE status='IN_TRANSIT'"
        ).fetchone()[0]
        exceptions = conn.execute(
            "SELECT COUNT(*) FROM shipment WHERE status='EXCEPTION'"
        ).fetchone()[0]
        low = conn.execute(
            "SELECT COUNT(*) FROM inventory_item "
            "WHERE reorder_point > 0 AND (on_hand - reserved) <= reorder_point"
        ).fetchone()[0]
        revenue = conn.execute(
            "SELECT IFNULL(SUM(revenue_rub),0) FROM sales_order "
            "WHERE status NOT IN ('CANCELLED','RETURNED')"
        ).fetchone()[0]
        return {
            "orders_by_status": by_status,
            "orders_total": sum(by_status.values()),
            "shipments_in_transit": in_transit,
            "shipments_exception": exceptions,
            "low_stock_items": low,
            "revenue_rub": round(revenue or 0, 2),
        }
    finally:
        conn.close()
