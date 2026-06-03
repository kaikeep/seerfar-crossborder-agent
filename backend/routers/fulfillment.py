# -*- coding: utf-8 -*-
"""履约层（Step 9）+ 补货/淘汰决策（Step 11）路由。

订单 / 物流 / 库存 + 跟单看板汇总 + 补货建议。从 main.py 抽出。
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from auth import require, AuthUser
from core import DB_PATH, ok, fail

router = APIRouter()


# ════════════════════════════════════════════════════════════════
# 6.6.6 履约层：销售订单 / 物流 / 本土仓库存
# ════════════════════════════════════════════════════════════════
class OrderInput(BaseModel):
    """建销售订单。order_id 不填后端生成 ord_xxxx。"""
    candidate_id: Optional[str] = None
    order_id: Optional[str] = None
    platform: str = "ozon"
    sku: Optional[str] = None
    qty: int = 1
    sell_price_rub: Optional[float] = None
    revenue_rub: Optional[float] = None
    fulfillment_mode: Optional[str] = Field(None, description="CROSSBORDER_FBP / DOMESTIC_FBS")
    status: str = "NEW"
    warehouse: Optional[str] = None
    customer_region: Optional[str] = None
    ordered_at: Optional[str] = None
    note: Optional[str] = None


class OrderPatch(BaseModel):
    status: Optional[str] = None
    qty: Optional[int] = None
    sell_price_rub: Optional[float] = None
    revenue_rub: Optional[float] = None
    fulfillment_mode: Optional[str] = None
    warehouse: Optional[str] = None
    customer_region: Optional[str] = None
    sku: Optional[str] = None
    note: Optional[str] = None


class ShipmentInput(BaseModel):
    shipment_id: Optional[str] = None
    carrier: Optional[str] = None
    tracking_no: Optional[str] = None
    status: str = "PENDING"
    shipped_at: Optional[str] = None
    eta: Optional[str] = None
    delivered_at: Optional[str] = None
    cost_rub: Optional[float] = None
    note: Optional[str] = None


class ShipmentPatch(BaseModel):
    status: Optional[str] = None
    carrier: Optional[str] = None
    tracking_no: Optional[str] = None
    eta: Optional[str] = None
    delivered_at: Optional[str] = None
    cost_rub: Optional[float] = None
    note: Optional[str] = None


class InventoryInput(BaseModel):
    candidate_id: str
    warehouse: str
    sku: Optional[str] = None
    on_hand: Optional[int] = None
    reserved: Optional[int] = None
    reorder_point: Optional[int] = None
    reorder_qty: Optional[int] = None
    unit_cost_cny: Optional[float] = None
    note: Optional[str] = None


@router.post("/api/orders")
def order_create(body: OrderInput,
                 user: AuthUser = Depends(require("write:fulfillment"))):
    """建销售订单。本土模式且已出库会自动扣库存。"""
    from services import fulfillment_service as F
    r = F.create_order(str(DB_PATH), body.model_dump())
    if not r.get("ok"):
        return fail(r.get("error", "建单失败"), error=r.get("error", ""))
    return ok(r["order"])


@router.get("/api/orders")
def order_list(status: Optional[str] = Query(None), candidate_id: Optional[str] = Query(None),
               limit: int = Query(200, le=1000)):
    """订单列表，可按 status / candidate_id 过滤。"""
    from services import fulfillment_service as F
    return ok(F.list_orders(str(DB_PATH), status=status, candidate_id=candidate_id, limit=limit))


@router.get("/api/orders/{order_id}")
def order_get(order_id: str):
    """订单详情（含所有包裹）。"""
    from services import fulfillment_service as F
    o = F.get_order(str(DB_PATH), order_id)
    if not o:
        return fail(f"订单不存在: {order_id}", error="not_found")
    return ok(o)


@router.patch("/api/orders/{order_id}")
def order_update(order_id: str, body: OrderPatch,
                 user: AuthUser = Depends(require("write:fulfillment"))):
    from services import fulfillment_service as F
    r = F.update_order(str(DB_PATH), order_id, body.model_dump(exclude_none=True))
    if not r.get("ok"):
        return fail(r.get("error", "更新失败"), error=r.get("error", ""))
    return ok(r["order"])


@router.post("/api/orders/{order_id}/shipments")
def shipment_create(order_id: str, body: ShipmentInput,
                    user: AuthUser = Depends(require("write:fulfillment"))):
    """给订单建包裹，自动把订单推到 SHIPPED。"""
    from services import fulfillment_service as F
    r = F.create_shipment(str(DB_PATH), order_id, body.model_dump())
    if not r.get("ok"):
        return fail(r.get("error", "建包裹失败"), error=r.get("error", ""))
    return ok(r["shipment"])


@router.patch("/api/shipments/{shipment_id}")
def shipment_update(shipment_id: str, body: ShipmentPatch,
                    user: AuthUser = Depends(require("write:fulfillment"))):
    """改包裹状态。DELIVERED 时联动订单签收。"""
    from services import fulfillment_service as F
    r = F.update_shipment(str(DB_PATH), shipment_id, body.model_dump(exclude_none=True))
    if not r.get("ok"):
        return fail(r.get("error", "更新失败"), error=r.get("error", ""))
    return ok(r["shipment"])


@router.post("/api/inventory")
def inventory_upsert(body: InventoryInput,
                     user: AuthUser = Depends(require("write:fulfillment"))):
    """按 (candidate_id, warehouse, sku) 建/更新库存。"""
    from services import fulfillment_service as F
    r = F.upsert_inventory(str(DB_PATH), body.model_dump())
    if not r.get("ok"):
        return fail(r.get("error", "库存写入失败"), error=r.get("error", ""))
    return ok(r["item"])


@router.get("/api/inventory")
def inventory_list(candidate_id: Optional[str] = Query(None),
                   warehouse: Optional[str] = Query(None)):
    from services import fulfillment_service as F
    return ok(F.list_inventory(str(DB_PATH), candidate_id=candidate_id, warehouse=warehouse))


@router.get("/api/inventory/low-stock")
def inventory_low_stock():
    """可用量 ≤ 补货水位的库存项 + 建议补货量（喂 Step 11 补货 Agent）。"""
    from services import fulfillment_service as F
    return ok(F.low_stock(str(DB_PATH)))


# ════════════════════════════════════════════════════════════════
# 6.6.6.1 补货 / 淘汰决策（Step 11）
# ════════════════════════════════════════════════════════════════
@router.get("/api/restock/advice")
def restock_advice(candidate_id: Optional[str] = Query(None),
                   warehouse: Optional[str] = Query(None),
                   lookback_days: int = Query(30, ge=7, le=180)):
    """对本土库存项给出 RESTOCK/HOLD/DISCONTINUE 建议（基于动销速度+评分+反馈）。"""
    from services import restock_advisor as R
    return ok(R.advise(str(DB_PATH), candidate_id=candidate_id,
                       warehouse=warehouse, lookback_days=lookback_days))


@router.post("/api/restock/advice/record")
def restock_advice_record(candidate_id: Optional[str] = Query(None),
                          warehouse: Optional[str] = Query(None),
                          user: AuthUser = Depends(require("write:fulfillment"))):
    """生成补货/淘汰建议并把非 HOLD 决策沉淀进长期记忆。"""
    from services import restock_advisor as R
    result = R.advise(str(DB_PATH), candidate_id=candidate_id, warehouse=warehouse)
    rec = R.record_decisions(str(DB_PATH), result)
    return ok({"advice": result, "recorded": rec})


@router.get("/api/fulfillment/summary")
def fulfillment_summary():
    """履约总览：各状态订单数 / 在途包裹 / 异常 / 低库存 / 营收。"""
    from services import fulfillment_service as F
    return ok(F.summary(str(DB_PATH)))
