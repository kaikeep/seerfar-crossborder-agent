# -*- coding: utf-8 -*-
"""Seerfar Open API 客户端（骨架）。

13 个接口共用同一套：Bearer 认证 + {code,msg,data} 信封 + 401/403/429/8000 错误码。
本客户端封装认证 / 错误处理 / 429 退避 / 额度守卫，业务方法按需逐个加。

⚠️ 成本：每次调用烧付费额度（creditLimit/creditUsed，耗尽返回 code 8000）。
   → 调用方务必走缓存（services/keyword_enrichment.py），别在循环/测试里裸调。
   → 测试一律 mock，不打真实网络。

环境变量：
  SEERFAR_API_KEY   必填（无则 quota()/业务方法抛 SeerfarError）
  SEERFAR_API_BASE  默认 http://api.seerfar.cn/open-api
  SEERFAR_TIMEOUT   默认 30
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

try:
    import requests
except ImportError:  # 容错：未装 requests 时给出清晰报错而非 import 崩
    requests = None

DEFAULT_BASE = "http://api.seerfar.cn/open-api"


class SeerfarError(Exception):
    """Seerfar API 调用失败。code 见文档：401/403/429/500/8000。"""

    def __init__(self, code: int, msg: str):
        self.code = code
        self.msg = msg
        super().__init__(f"[Seerfar {code}] {msg}")

    @property
    def is_quota_exhausted(self) -> bool:
        return self.code == 8000

    @property
    def is_rate_limited(self) -> bool:
        return self.code == 429


class SeerfarClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[int] = None,
    ):
        self.api_key = api_key or os.environ.get("SEERFAR_API_KEY", "").strip()
        self.base_url = (base_url or os.environ.get("SEERFAR_API_BASE") or DEFAULT_BASE).rstrip("/")
        self.timeout = int(timeout or os.environ.get("SEERFAR_TIMEOUT", 30))

    def configured(self) -> bool:
        return bool(self.api_key)

    # ──────────────────────────────────────────────
    # 底层请求（统一认证 / 错误码 / 429 退避）
    # ──────────────────────────────────────────────
    def _request(
        self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
        max_retries: int = 3,
    ) -> Any:
        if requests is None:
            raise SeerfarError(0, "缺少 requests 依赖")
        if not self.api_key:
            raise SeerfarError(401, "未配置 SEERFAR_API_KEY")

        url = f"{self.base_url}{path}"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            try:
                resp = requests.request(
                    method, url, headers=headers, json=body, timeout=self.timeout,
                )
            except Exception as e:  # 网络层异常
                last_err = e
                time.sleep(min(2 ** attempt, 8))
                continue

            # HTTP 层错误码
            if resp.status_code == 429:
                time.sleep(min(2 ** attempt, 8))  # 退避后重试
                last_err = SeerfarError(429, "Too Many Requests")
                continue
            if resp.status_code == 401:
                raise SeerfarError(401, "Unauthorized（API Key 无效）")
            if resp.status_code == 403:
                raise SeerfarError(403, "Forbidden")

            try:
                payload = resp.json()
            except ValueError:
                raise SeerfarError(resp.status_code, f"非 JSON 响应: {resp.text[:200]}")

            code = payload.get("code")
            if code == 200:
                return payload.get("data")
            if code == 8000:
                raise SeerfarError(8000, "Api Key limit exhausted（付费额度耗尽）")
            if code == 429:
                time.sleep(min(2 ** attempt, 8))
                last_err = SeerfarError(429, payload.get("msg", "Too Many Requests"))
                continue
            # 其余业务错误码直接抛
            raise SeerfarError(code or resp.status_code, payload.get("msg", "未知错误"))

        # 重试用尽
        if isinstance(last_err, SeerfarError):
            raise last_err
        raise SeerfarError(0, f"网络请求失败: {last_err}")

    # ──────────────────────────────────────────────
    # 额度
    # ──────────────────────────────────────────────
    def quota(self) -> Dict[str, Any]:
        """查 API Key 额度。返回 {creditLimit, creditUsed, remaining}。"""
        data = self._request("GET", "/quota")
        limit = data.get("creditLimit", 0) or 0
        used = data.get("creditUsed", 0) or 0
        return {"creditLimit": limit, "creditUsed": used, "remaining": max(limit - used, 0)}

    def ensure_quota(self, min_remaining: int = 1) -> int:
        """额度守卫：剩余低于阈值则抛错，避免触发 8000。返回剩余额度。"""
        remaining = self.quota()["remaining"]
        if remaining < min_remaining:
            raise SeerfarError(8000, f"额度不足（剩余 {remaining} < {min_remaining}），已拦截")
        return remaining

    # ──────────────────────────────────────────────
    # 关键词反查（传 SKU → 该 SKU 真实带量的搜索词）
    # ──────────────────────────────────────────────
    def keyword_backsearch(
        self,
        sku_ids: List[Any],
        platform: str = "ozon",
        page_size: int = 20,
        order_field: str = "exposure",
        match_type: int = 0,
        has_variant: int = 0,
    ) -> List[Dict[str, Any]]:
        """反查一批 SKU 的真实搜索词（按曝光贡献度降序）。

        platform: 'ozon' | 'wb'。返回 records 列表（原始字段，归一化交给 enrichment）。
        """
        if platform not in ("ozon", "wb"):
            raise ValueError(f"platform 必须是 ozon/wb，收到 {platform}")
        body = {
            "skuIds": list(sku_ids),
            "matchType": match_type,
            "hasVariant": has_variant,
            "includeKeywords": [], "excludeKeywords": [], "type": [],
            "page": {
                "pageNumber": 1, "pageSize": page_size,
                "orders": [{"field": order_field, "direction": "DESC"}],
            },
        }
        data = self._request("POST", f"/keyword/backSearch/{platform}", body)
        return (data or {}).get("records", []) if isinstance(data, dict) else []


# 模块级单例（懒加载），方便调用方 from ... import get_client
_client: Optional[SeerfarClient] = None


def get_client() -> SeerfarClient:
    global _client
    if _client is None:
        _client = SeerfarClient()
    return _client
