# -*- coding: utf-8 -*-
"""Ozon 上架路由（Step 8）：发起上架 / 查状态 / 健康检查。

publish 走 publish:ozon 权限（之前只定义未启用，现接上）。
无凭证时 client 自动 mock，端到端可联调；填 .env 凭证即转真实 API。
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from auth import require, AuthUser
from core import DB_PATH, ok, fail

router = APIRouter()


class PublishOverrides(BaseModel):
    """上架覆盖项。mock 模式可全空；real 模式需补 Ozon 类目/图片（listing 给不了）。"""
    price_rub: Optional[float] = None
    old_price: Optional[float] = None
    description_category_id: Optional[int] = Field(None, description="Ozon 类目 ID（real 必填）")
    type_id: Optional[int] = Field(None, description="Ozon 商品类型 ID（real 必填）")
    images: Optional[List[str]] = Field(None, description="真实图片 URL 列表（real 必填）")
    attributes: Optional[List[Dict[str, Any]]] = Field(None, description="Ozon 属性数组")
    weight_g: Optional[int] = None


@router.get("/api/ozon/health")
def ozon_health():
    """Ozon 客户端模式（mock/real）+ 连通性。"""
    from services.ozon_client import get_ozon_client
    client = get_ozon_client()
    return ok({
        "mode": client.mode,
        "base_url": client.base_url,
        "reachable": client.ping(),
        "hint": ("配 OZON_CLIENT_ID + OZON_API_KEY 切真实 API"
                 if client.mode == "mock" else "已连真实 Ozon Seller API"),
    })


@router.post("/api/candidates/{candidate_id}/publish")
def publish_to_ozon(candidate_id: str, body: Optional[PublishOverrides] = None,
                    user: AuthUser = Depends(require("publish:ozon"))):
    """把候选的 listing 上架到 Ozon。异步导入，返回 task_id；用 publish-status 轮询结果。"""
    from services import ozon_publisher as P
    overrides = body.model_dump(exclude_none=True) if body else {}
    r = P.publish_candidate(str(DB_PATH), candidate_id, overrides=overrides)
    if not r.get("ok"):
        return fail(r.get("error", "上架失败"), error=r.get("error", "")) | {"data": r}
    return ok(r)


@router.get("/api/candidates/{candidate_id}/publish-status")
def publish_status(candidate_id: str):
    """轮询最近一次上架结果（imported→PUBLISHED 并回填 ozon_product_id）。"""
    from services import ozon_publisher as P
    r = P.refresh_publish_status(str(DB_PATH), candidate_id)
    if not r.get("ok"):
        return fail(r.get("error", "查询失败"), error=r.get("error", ""))
    return ok(r)


@router.get("/api/candidates/{candidate_id}/publish-tasks")
def publish_tasks(candidate_id: str):
    """某候选的上架任务历史。"""
    from services import ozon_publisher as P
    return ok(P.list_publish_tasks(str(DB_PATH), candidate_id))


@router.get("/api/candidates/{candidate_id}/content-rating")
def content_rating(candidate_id: str):
    """查候选已上架商品的 Ozon 内容评分（含各 group 短板 + 改进建议属性）。"""
    from services import ozon_publisher as P
    from services.ozon_client import get_ozon_client
    from services.ozon_score_booster import _get_published_product_id
    client = get_ozon_client()
    pid = _get_published_product_id(str(DB_PATH), candidate_id)
    if not pid:
        return fail("该候选还没有已上架的 product_id", error="no_product_id")
    sku = client.get_sku_by_product_id(pid)
    if not sku:
        return fail(f"product_id={pid} 拿不到 SKU", error="no_sku")
    return ok({"product_id": pid, "sku": sku, "rating": client.get_content_rating(sku)})


class BoostBody(BaseModel):
    """评分反馈环参数。"""
    description_category_id: int = Field(..., description="Ozon 类目 ID")
    type_id: int = Field(..., description="Ozon 商品类型 ID")
    max_iter: int = Field(2, ge=1, le=5, description="最多补值轮数")
    wait_seconds: int = Field(60, ge=0, le=600, description="每轮等 Ozon 写后读刷新的秒数")


@router.post("/api/candidates/{candidate_id}/boost-score")
def boost_score(candidate_id: str, body: BoostBody,
                user: AuthUser = Depends(require("publish:ozon"))):
    """对已上架候选跑内容评分反馈环：查评分→按 Ozon 提示补属性→重发，最多 N 轮。"""
    from services.ozon_score_booster import boost_to_100
    r = boost_to_100(str(DB_PATH), candidate_id,
                     description_category_id=body.description_category_id,
                     type_id=body.type_id, max_iter=body.max_iter,
                     wait_seconds=body.wait_seconds)
    if not r.get("ok"):
        return fail(r.get("error", "boost 失败"), error=r.get("error", ""))
    return ok(r)


class PublishBoostBody(BaseModel):
    """一键上架+追评分参数。"""
    description_category_id: int = Field(..., description="Ozon 类目 ID（real 必填）")
    type_id: int = Field(..., description="Ozon 商品类型 ID（real 必填）")
    price_cny: Optional[float] = Field(None, description="不填则按采购成本+目标毛利反推")
    target_margin: float = Field(0.30, ge=0, lt=0.9)
    do_boost: bool = Field(True, description="False 则只上架不追评分")
    boost_max_iter: int = Field(2, ge=1, le=5)
    boost_wait: int = Field(60, ge=0, le=600)


@router.post("/api/candidates/{candidate_id}/publish-and-boost")
def publish_and_boost(candidate_id: str, body: PublishBoostBody,
                      user: AuthUser = Depends(require("publish:ozon"))):
    """一键全链：备料→上架→轮询 imported→评分反馈环。real 模式可能耗时数分钟。"""
    from services import ozon_publisher as P
    r = P.publish_and_boost_pipeline(
        str(DB_PATH), candidate_id,
        description_category_id=body.description_category_id, type_id=body.type_id,
        price_cny=body.price_cny, target_margin=body.target_margin,
        do_boost=body.do_boost, boost_max_iter=body.boost_max_iter, boost_wait=body.boost_wait)
    if not r.get("ok"):
        return fail(r.get("error", "pipeline 失败"), error=r.get("error", "")) | {"data": r}
    return ok(r)
