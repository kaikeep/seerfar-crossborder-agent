# -*- coding: utf-8 -*-
"""Ozon Seller API 客户端（Step 8 上架接入层）。

两种模式，由是否配置凭证自动决定：
  - real : 配了 OZON_CLIENT_ID + OZON_API_KEY → 真实调 https://api-seller.ozon.ru
  - mock : 缺凭证 或 OZON_MOCK=1 → 模拟全流程（不发网络请求），用于无凭证时端到端联调

真实接口（官方 Seller API）:
  - 创建/更新商品: POST /v3/product/import        → {"result": {"task_id": N}}
  - 查导入结果:    POST /v1/product/import/info    → {"result": {"items": [...], "status": ...}}
  - 更新库存:      POST /v2/products/stocks
所有方法返回**归一化**结构，屏蔽 real/mock 差异，供 ozon_publisher 使用。

凭证从 env 读（.env 已 gitignore）：
  OZON_CLIENT_ID / OZON_API_KEY / OZON_BASE_URL（默认官方）/ OZON_MOCK=1 强制 mock
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from typing import Any, Dict, List, Optional

import requests

DEFAULT_BASE_URL = "https://api-seller.ozon.ru"
DEFAULT_TIMEOUT = 30


class OzonError(RuntimeError):
    """Ozon API 调用失败（网络/HTTP/业务错误）。"""


class OzonClient:
    def __init__(
        self,
        client_id: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        mock: bool = False,
        timeout: int = DEFAULT_TIMEOUT,
    ):
        self.client_id = client_id
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        # 缺凭证强制 mock，避免真发请求 401
        self.mock = bool(mock or not (client_id and api_key))

    @property
    def mode(self) -> str:
        return "mock" if self.mock else "real"

    # ──────────────────────────────────────────────
    # 真实请求底座
    # ──────────────────────────────────────────────
    # 瞬时错误重试：Ozon api-seller 偶发 SSL EOF / 连接重置 / 5xx，
    # 单次失败就放弃会让上架/评分链路无谓中断。只重试【瞬时】错误：
    #   - 网络异常（SSLError/ConnectionError/Timeout）
    #   - 5xx（服务端临时问题）
    # 4xx 不重试（请求本身问题，重试也一样错）。指数退避 0.5s/1s/2s。
    _RETRY_ATTEMPTS = 3
    _RETRY_BACKOFF = 0.5

    def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {
            "Client-Id": str(self.client_id or ""),
            "Api-Key": str(self.api_key or ""),
            "Content-Type": "application/json",
        }
        last_exc: Optional[Exception] = None
        for attempt in range(self._RETRY_ATTEMPTS):
            try:
                resp = requests.post(url, json=body, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:
                last_exc = OzonError(f"Ozon 请求失败（网络）: {e}")
            else:
                if resp.status_code >= 500:
                    last_exc = OzonError(f"Ozon HTTP {resp.status_code}: {resp.text[:400]}")
                elif resp.status_code >= 400:
                    # 4xx：请求本身的问题，重试无意义，立即抛
                    raise OzonError(f"Ozon HTTP {resp.status_code}: {resp.text[:400]}")
                else:
                    try:
                        return resp.json()
                    except ValueError as e:
                        raise OzonError(f"Ozon 返回非 JSON: {resp.text[:200]}") from e
            # 走到这里 = 瞬时错误，退避后重试（最后一次不再 sleep）
            if attempt < self._RETRY_ATTEMPTS - 1:
                time.sleep(self._RETRY_BACKOFF * (2 ** attempt))
        raise last_exc  # 重试用尽

    @staticmethod
    def _mock_product_id(seed: str) -> str:
        return "mock_" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:10]

    # ──────────────────────────────────────────────
    # 商品导入（创建/更新）
    # ──────────────────────────────────────────────
    def import_products(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """提交一批商品。返回归一化 {"task_id": str, "mode": ...}。"""
        if not items:
            raise OzonError("items 不能为空")
        if self.mock:
            seed = ",".join(str(it.get("offer_id", "")) for it in items)
            return {"task_id": f"mock_task_{uuid.uuid4().hex[:8]}", "mode": "mock", "_seed": seed}
        raw = self._post("/v3/product/import", {"items": items})
        task_id = (raw.get("result") or {}).get("task_id")
        if task_id is None:
            raise OzonError(f"Ozon 未返回 task_id: {raw}")
        return {"task_id": str(task_id), "mode": "real", "raw": raw}

    def get_import_info(self, task_id: str, offer_id: Optional[str] = None) -> Dict[str, Any]:
        """查导入结果。归一化为单品视角：
        {"status": "imported"|"pending"|"failed", "product_id": str|None, "errors": [str], "raw": {...}}
        """
        if self.mock or str(task_id).startswith("mock_task_"):
            return {
                "status": "imported",
                "product_id": self._mock_product_id(offer_id or task_id),
                "errors": [],
                "mode": "mock",
            }
        raw = self._post("/v1/product/import/info", {"task_id": int(task_id)})
        result = raw.get("result") or {}
        items = result.get("items") or []
        item = items[0] if items else {}
        if offer_id:  # 多品时按 offer_id 精确匹配
            item = next((i for i in items if i.get("offer_id") == offer_id), item)
        # Ozon item.status: imported / pending / failed
        status = (item.get("status") or result.get("status") or "pending").lower()
        errors = [
            e.get("message") or e.get("code") or str(e)
            for e in (item.get("errors") or [])
        ]
        if errors and status not in ("imported",):
            status = "failed"
        return {
            "status": status,
            "product_id": (str(item["product_id"]) if item.get("product_id") else None),
            "errors": errors,
            "raw": raw,
        }

    def update_stocks(self, stocks: List[Dict[str, Any]]) -> Dict[str, Any]:
        """更新库存。stocks=[{offer_id, stock, warehouse_id}]。"""
        if self.mock:
            return {"mode": "mock", "updated": len(stocks)}
        return self._post("/v2/products/stocks", {"stocks": stocks})

    # ──────────────────────────────────────────────
    # 类目 / 属性发现（上架前查必填字段；real 真查 Ozon，mock 给样例）
    # ──────────────────────────────────────────────
    def get_category_tree(self, language: str = "ZH_HANS") -> List[Dict[str, Any]]:
        """类目+类型树。POST /v1/description-category/tree。返回 result 列表（嵌套）。"""
        if self.mock:
            return [{
                "description_category_id": 17027949, "category_name": "儿童玩具(mock)",
                "children": [{
                    "description_category_id": 17028619, "category_name": "玩具车与方向盘(mock)",
                    "children": [
                        {"type_id": 91565, "type_name": "方向盘玩具(mock)", "children": []},
                        {"type_id": 91566, "type_name": "儿童方向盘(mock)", "children": []},
                    ],
                }],
            }]
        raw = self._post("/v1/description-category/tree", {"language": language})
        return raw.get("result") or []

    def get_category_attributes(self, description_category_id: int, type_id: int,
                                language: str = "ZH_HANS") -> List[Dict[str, Any]]:
        """某 (类目, 类型) 的属性表。POST /v1/description-category/attribute。
        每项含 id/name/is_required/is_collection/dictionary_id/type 等。"""
        if self.mock:
            return [
                {"id": 85, "name": "品牌(mock)", "is_required": True, "is_collection": False, "dictionary_id": 28732849, "type": "String"},
                {"id": 9048, "name": "商品名称(mock)", "is_required": True, "is_collection": False, "dictionary_id": 0, "type": "String"},
                {"id": 10096, "name": "颜色(mock)", "is_required": True, "is_collection": True, "dictionary_id": 10000, "type": "String"},
                {"id": 4191, "name": "卖点描述(mock)", "is_required": False, "is_collection": False, "dictionary_id": 0, "type": "String"},
            ]
        raw = self._post("/v1/description-category/attribute", {
            "description_category_id": int(description_category_id),
            "type_id": int(type_id), "language": language,
        })
        return raw.get("result") or []

    def get_attribute_values(self, description_category_id: int, type_id: int, attribute_id: int,
                             limit: int = 100, last_value_id: int = 0,
                             language: str = "ZH_HANS") -> Dict[str, Any]:
        """字典属性的合法取值。POST /v1/description-category/attribute/values。
        返回 {"values": [{id, value}], "has_next": bool}。"""
        if self.mock:
            return {"values": [{"id": 1, "value": "示例值A(mock)"},
                               {"id": 2, "value": "示例值B(mock)"}], "has_next": False}
        raw = self._post("/v1/description-category/attribute/values", {
            "description_category_id": int(description_category_id),
            "type_id": int(type_id), "attribute_id": int(attribute_id),
            "limit": limit, "last_value_id": last_value_id, "language": language,
        })
        return {"values": raw.get("result") or [], "has_next": bool(raw.get("has_next"))}

    def get_sku_by_product_id(self, product_id: int) -> Optional[int]:
        """product_id → SKU（rating-by-sku 等接口要的是 sku 不是 product_id）。
        mock 模式直接返回 product_id 当 sku；real 走 v3/product/info/list。"""
        if self.mock:
            return product_id          # mock 直接拿 product_id 当 sku（可能是 "mock_xxx"）
        try:
            raw = self._post("/v3/product/info/list", {
                "product_id": [int(product_id)], "offer_id": [], "sku": []
            })
        except OzonError:
            return None
        items = (raw.get("result") or {}).get("items") or raw.get("items") or []
        if not items:
            return None
        it = items[0]
        for k in ("fbo_sku", "fbs_sku"):
            if it.get(k):
                return int(it[k])
        for s in (it.get("sources") or []):
            if s.get("sku"):
                return int(s["sku"])
        return None

    def get_content_rating(self, sku: int) -> Dict[str, Any]:
        """商品内容评分 + 各 group 详细情况 + 改进建议属性。
        归一化结构：
          {"overall": 100, "groups": [{
              "name": "...", "weight": 30, "rating": 50,
              "conditions": [{"key":"...","fulfilled":bool,"cost":int}],
              "improve_attributes": [{"id": int, "name": str, "cost": int}]
          }]}
        mock 返回固定 85（仿真"还能优化"）。"""
        if self.mock:
            return {"overall": 85, "groups": [{
                "name": "Заполненность атрибутов (mock)", "weight": 30, "rating": 50,
                "conditions": [],
                "improve_attributes": [{"id": 4503, "name": "Коллекция", "cost": 0}],
            }]}
        try:
            raw = self._post("/v1/product/rating-by-sku", {"skus": [int(sku)]})
        except OzonError:
            return {"overall": None, "groups": [], "error": "rating api failed"}
        products = raw.get("products") or (raw.get("result") or {}).get("products") or []
        if not products:
            return {"overall": None, "groups": []}
        p = products[0]
        return {
            "overall": p.get("rating"),
            "groups": [{
                "name": g.get("name"),
                "weight": g.get("weight"),
                "rating": g.get("rating"),
                "conditions": g.get("conditions") or [],
                "improve_attributes": g.get("improve_attributes") or [],
            } for g in (p.get("groups") or [])],
        }

    def ping(self) -> bool:
        """轻量连通性检查。mock 恒 True；real 用 product/list 探一下。"""
        if self.mock:
            return True
        try:
            self._post("/v3/product/list", {"filter": {}, "limit": 1})
            return True
        except OzonError:
            return False


# ──────────────────────────────────────────────
# 工厂：从 env 读配置
# ──────────────────────────────────────────────
def get_ozon_client() -> OzonClient:
    force_mock = os.environ.get("OZON_MOCK", "").strip() in ("1", "true", "True")
    return OzonClient(
        client_id=os.environ.get("OZON_CLIENT_ID"),
        api_key=os.environ.get("OZON_API_KEY"),
        base_url=os.environ.get("OZON_BASE_URL", DEFAULT_BASE_URL),
        mock=force_mock,
    )
