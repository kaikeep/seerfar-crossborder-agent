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
