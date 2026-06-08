# -*- coding: utf-8 -*-
"""Ozon 内容评分（Контент-рейтинг）反馈驱动补值器。

主入口：boost_to_100(db_path, candidate_id, ...)

工作流：
  1) 拿 product_id（候选已上架过）→ get_sku_by_product_id 拿 SKU
  2) 调 client.get_content_rating(sku) 拿当前评分 + 短板 group + improve_attributes[]
  3) 解析 improve_attributes 字段：每个 attribute_id 用规则 (PreferredFiller) 给一个合规值
     - 字典属性：拉一页字典，挑"最通用"的（如 Универсальный / 1 год / 当年系列）
     - 自由文本：用 listing 数据或通用兜底（"30 дней"）
  4) prepare_publish + publish_candidate 重提（带新 overrides）
  5) 等 N 秒（写后读延迟），再查评分 → 直到 100 或达到 max_iter

设计原则：
  - 不动 Rich Content（11254）—— 文字 group 通常已满，富内容是黑盒，不在评分瓶颈
  - 不动 Media（图/视频）—— 图源是上游 OpenClaw 给的，booster 不重做
  - 只动 Group3「属性填充率」—— 这是绝大多数商品的真实瓶颈，且 Ozon 自己点名建议

边界：
  - rating API 返回 None / 无 SKU → 直接返回，不重提
  - 已经 100 → 直接返回
  - LLM 找不到合规字典值 → 跳过那个属性，继续下一个

跨类目通用：API 自己告诉缺哪个 attribute_id，不依赖类目硬编码。
"""
from __future__ import annotations

import time
import sqlite3
from typing import Any, Dict, List, Optional

from services.common import connect
from services.ozon_client import OzonClient, get_ozon_client


# ── 通用字面值兜底（map_attributes 内部会自动按字典模糊查 id）──
# 这些是"按属性 id 给一个合理字面默认值"；可被 listing 实际值覆盖。
GENERIC_FILLERS: Dict[int, str] = {
    4503: None,        # Коллекция → 留给 _current_season（动态算）
    4655: "30 дней",   # Срок за вещами（自由文本）
    10400: "1 год",    # Гарантия
    9437: "Без рисунка",
    9661: "1",
    4300: "Пакет",
}


def _current_season() -> str:
    """复用 publisher 里的算法（避免循环导入手写一份）。"""
    from datetime import datetime
    n = datetime.now()
    if 3 <= n.month <= 8:
        return f"Весна-лето {n.year}"
    year = n.year if n.month >= 9 else n.year - 1
    return f"Осень-зима {year}"


def _pick_fallback_for_attribute(client: OzonClient, dci: int, tid: int,
                                  attr_id: int, listing: Dict[str, Any]) -> Optional[str]:
    """给某个 attribute_id 挑一个合适的"字面值"。返回 None 表示没法补。

    优先级（从可靠到兜底）：
      1) listing.ozon_attributes 里已经有值（按 attribute_id 或俄名）
      2) GENERIC_FILLERS 里对该 id 有兜底
      3) attr_id == 4503 → 当前季节系列
      4) 字典属性 → 拉一页字典挑第一个合法值（确保 dictionary_value_id 一定能匹配）
      5) None
    """
    # listing 里有吗（按 id）
    oa = listing.get("ozon_attributes") or {}
    if attr_id in oa and oa[attr_id]:
        return str(oa[attr_id])
    # 按俄名匹配
    try:
        attrs_meta = client.get_category_attributes(dci, tid, language="RU")
    except Exception:
        attrs_meta = []
    name = next((a.get("name") for a in attrs_meta if a.get("id") == attr_id), None)
    if name and name in oa and oa[name]:
        return str(oa[name])

    # 通用 fallback
    if attr_id == 4503:
        return _current_season()
    if attr_id in GENERIC_FILLERS and GENERIC_FILLERS[attr_id]:
        return GENERIC_FILLERS[attr_id]

    # 字典属性 → 挑中性通用值（strict=False：Ozon 点名要补，找不到通用值可退第一个）
    attr_meta = next((a for a in attrs_meta if a.get("id") == attr_id), None)
    if attr_meta and attr_meta.get("dictionary_id"):
        from services.category_attr_spec import pick_neutral_dict_value
        return pick_neutral_dict_value(client, dci, tid, attr_id, strict=False)
    return None


def _collect_gap_attr_ids(rating: Dict[str, Any]) -> List[int]:
    """从 rating 响应里抽出所有 improve_attributes 的 id（去重）。"""
    seen, ids = set(), []
    for g in rating.get("groups") or []:
        if g.get("rating", 0) >= 100:
            continue   # 已满分的 group 不动
        for ia in g.get("improve_attributes") or []:
            aid = ia.get("id")
            if aid and aid not in seen:
                seen.add(aid)
                ids.append(int(aid))
    return ids


def _get_published_product_id(db_path: str, candidate_id: str) -> Optional[int]:
    """从最近一次成功的 publish task 拿 product_id（rating 用 sku，需要先转）。"""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT ozon_product_id FROM ozon_publish_task "
            "WHERE candidate_id=? AND ozon_product_id IS NOT NULL "
            "ORDER BY id DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        # 不强转 int：real 是数字串，mock 是 "mock_xxx"。原样返回给 client 处理。
        return row["ozon_product_id"] if row and row["ozon_product_id"] else None
    finally:
        conn.close()


def boost_to_100(
    db_path: str,
    candidate_id: str,
    *,
    description_category_id: int,
    type_id: int,
    max_iter: int = 2,
    wait_seconds: int = 60,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """评分驱动反馈环：上架后调用，按 Ozon 提示自动补属性 → 重发，最多 N 轮。

    前置：候选已通过 publish_candidate 上架一次（DB 有 product_id）。
    返回 {ok, initial_rating, final_rating, iterations: [...]}.
    """
    from services.ozon_publisher import prepare_publish, publish_candidate

    client = client or get_ozon_client()
    log: List[Dict[str, Any]] = []

    product_id = _get_published_product_id(db_path, candidate_id)
    if not product_id:
        return {"ok": False, "error": "候选还没有 product_id（先 publish_candidate 一次）"}

    sku = client.get_sku_by_product_id(product_id)
    if not sku:
        return {"ok": False, "error": f"product_id={product_id} 拿不到 SKU"}

    initial = client.get_content_rating(sku)
    log.append({"step": "initial", "rating": initial.get("overall"),
                "groups": [(g["name"], g["rating"]) for g in initial.get("groups") or []]})
    if initial.get("overall") == 100:
        return {"ok": True, "skipped": "already 100", "initial_rating": initial, "iterations": log}

    # 拿 listing（给 _pick_fallback_for_attribute 用）
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT extra_json FROM product_candidate WHERE candidate_id=?",
                           (candidate_id,)).fetchone()
        import json
        extra = json.loads(row["extra_json"]) if row and row["extra_json"] else {}
        listing = (extra or {}).get("listing") or {}
    finally:
        conn.close()

    last_rating = initial
    for it in range(max_iter):
        gaps = _collect_gap_attr_ids(last_rating)
        if not gaps:
            log.append({"step": f"iter_{it}", "skip": "no improve_attributes left"})
            break
        # 给每个 gap 挑一个合规值
        attr_values: Dict[int, str] = {}
        for aid in gaps:
            v = _pick_fallback_for_attribute(client, description_category_id, type_id, aid, listing)
            if v is not None:
                attr_values[aid] = v
        if not attr_values:
            log.append({"step": f"iter_{it}", "skip": "no fillable values", "gaps": gaps})
            break

        # 重 prepare + publish（attr_values 透传，prepare_publish 会塞进 provided）
        prep = prepare_publish(db_path, candidate_id,
                                description_category_id=description_category_id,
                                type_id=type_id, attr_values=attr_values, client=client)
        res = publish_candidate(db_path, candidate_id,
                                 overrides=prep.get("overrides"), client=client)
        log.append({"step": f"iter_{it}_publish", "filled": attr_values,
                    "task_id": res.get("task_id"), "ok": res.get("ok")})
        if not res.get("ok"):
            break

        # 等 Ozon 写后读
        time.sleep(wait_seconds)
        last_rating = client.get_content_rating(sku)
        log.append({"step": f"iter_{it}_rating", "rating": last_rating.get("overall"),
                    "groups": [(g["name"], g["rating"]) for g in last_rating.get("groups") or []]})
        if last_rating.get("overall") == 100:
            break

    return {
        "ok": True,
        "initial_rating": initial,
        "final_rating": last_rating,
        "iterations": log,
        "delta": (last_rating.get("overall") or 0) - (initial.get("overall") or 0),
    }
