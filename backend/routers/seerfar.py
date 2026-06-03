# -*- coding: utf-8 -*-
"""Seerfar Open API 集成路由：额度查询 + SKU 关键词反查富集 + 读取。

注意：
  - /quota 与 /keywords/refresh 会真实调用 Seerfar API（烧付费额度），有额度守卫。
  - /keywords（读）只查本地 sku_keyword_daily，零额度。
  - 未配 SEERFAR_API_KEY 时，真实调用类接口返回友好错误，不崩。
"""
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from auth import require, AuthUser
from core import DB_PATH, ok, fail

router = APIRouter()


@router.get("/api/seerfar/quota")
def seerfar_quota(user: AuthUser = Depends(require("write:fulfillment"))):
    """查 Seerfar API Key 剩余额度（付费额度总量 / 已用 / 剩余）。"""
    from services.seerfar_client import get_client, SeerfarError
    client = get_client()
    if not client.configured():
        return fail("未配置 SEERFAR_API_KEY", error="not_configured")
    try:
        return ok(client.quota())
    except SeerfarError as e:
        return fail(f"额度查询失败: {e.msg}", error=str(e.code))


class KeywordRefreshInput(BaseModel):
    sku_ids: List[Any] = Field(..., description="要反查的 SKU 列表")
    platform: str = "ozon"
    max_age_days: int = Field(7, description="缓存有效期：该 SKU 这么多天内有数据就跳过不调 API")


@router.post("/api/seerfar/keywords/refresh")
def seerfar_keywords_refresh(body: KeywordRefreshInput,
                             user: AuthUser = Depends(require("write:fulfillment"))):
    """反查一批 SKU 的真实搜索词，落 sku_keyword_daily（缓存优先 + 额度守卫）。
    ⚠️ 会烧付费额度（命中缓存的 SKU 不烧）。"""
    from services.keyword_enrichment import refresh_sku_keywords
    if not body.sku_ids:
        return fail("sku_ids 不能为空", error="empty")
    r = refresh_sku_keywords(
        str(DB_PATH), body.sku_ids, platform=body.platform, max_age_days=body.max_age_days,
    )
    return ok(r)


@router.get("/api/seerfar/keywords")
def seerfar_keywords_read(category_id: str = Query(...), platform: str = Query("OZON"),
                          k: int = Query(20, le=100)):
    """读某类目下 SKU 级真实热搜词（零额度，仅查本地表）。空表示尚未富集。"""
    from services.keyword_enrichment import sku_keywords_for_category
    return ok(sku_keywords_for_category(str(DB_PATH), category_id, platform=platform, k=k))
