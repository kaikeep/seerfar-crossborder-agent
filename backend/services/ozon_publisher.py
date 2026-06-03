# -*- coding: utf-8 -*-
"""Ozon 上架编排（Step 8）。

把候选已生成的 listing（extra_json.listing）映射成 Ozon 商品导入 item，
调 ozon_client 提交，落 ozon_publish_task 跟踪，联动 product_candidate.status。

real 模式硬性要求（缺则拒绝并明确告知，因为 LLM listing 给不了这些）：
  - description_category_id + type_id（Ozon 类目，需从 Ozon 类目树查/映射）
  - 至少 1 张真实图片 URL（listing 只有文字 image_brief，没有真图）
  - price（有 pricing_advice 兜底）
mock 模式：全部可缺，模拟成功，用于无凭证联调。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from services.common import connect, now_str
from services.ozon_client import OzonClient, OzonError, get_ozon_client

# 候选状态（上架相关）
ST_PUBLISHING = "PUBLISHING"
ST_PUBLISHED = "PUBLISHED"
ST_FAILED = "PUBLISH_FAILED"


def build_ozon_item(
    candidate: Dict[str, Any],
    listing: Dict[str, Any],
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """候选 + listing + 覆盖项 → Ozon /v3/product/import 的单个 item。"""
    ov = overrides or {}
    pricing = (listing or {}).get("pricing_advice") or {}
    price = ov.get("price_rub") or pricing.get("anchor_price_rub") or pricing.get("promo_price_rub")
    name = ov.get("name") or (listing or {}).get("title_ru") \
        or candidate.get("name_ru") or candidate.get("name_cn") or candidate["candidate_id"]

    item: Dict[str, Any] = {
        "offer_id": ov.get("offer_id") or candidate["candidate_id"],
        "name": name[:500],
        "currency_code": "RUB",
    }
    if price is not None:
        item["price"] = str(int(round(float(price))))
    if ov.get("old_price"):
        item["old_price"] = str(int(round(float(ov["old_price"]))))
    if ov.get("description_category_id"):
        item["description_category_id"] = int(ov["description_category_id"])
    if ov.get("type_id"):
        item["type_id"] = int(ov["type_id"])

    images = ov.get("images") or []
    if images:
        item["images"] = list(images)
        item["primary_image"] = images[0]

    # 重量/尺寸（候选 extra_json 里可能有；Ozon 跨境必填）
    extra = candidate.get("_extra") or {}
    weight_g = ov.get("weight_g") or extra.get("weight_g")
    if weight_g:
        item["weight"] = int(weight_g)
        item["weight_unit"] = "g"
    for k_ov, k_oz in (("depth", "depth"), ("width", "width"), ("height", "height")):
        if ov.get(k_ov):
            item[k_oz] = int(ov[k_ov])
            item["dimension_unit"] = "mm"

    # 属性：调用方可直接给 Ozon 属性数组；否则留空（real 时 Ozon 会校验必填项）
    if ov.get("attributes"):
        item["attributes"] = ov["attributes"]
    return item


def _missing_for_real(item: Dict[str, Any]) -> List[str]:
    """real 模式上架前的本地预校验（省一次注定失败的远程调用）。"""
    missing = []
    if "price" not in item:
        missing.append("price（无 pricing_advice，需 overrides.price_rub）")
    if not item.get("description_category_id"):
        missing.append("description_category_id（Ozon 类目 ID）")
    if not item.get("type_id"):
        missing.append("type_id（Ozon 商品类型 ID）")
    if not item.get("images"):
        missing.append("images（至少 1 张真实图片 URL，listing 只有文字 brief）")
    return missing


def publish_candidate(
    db_path: str,
    candidate_id: str,
    overrides: Optional[Dict[str, Any]] = None,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """发起一次上架。返回 {ok, task_id, mode, offer_id, status} 或 {ok:False, error, missing?}。"""
    client = client or get_ozon_client()
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT candidate_id, name_cn, name_ru, status, extra_json "
            "FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}
        cand = dict(row)
        extra = {}
        if cand.get("extra_json"):
            try:
                extra = json.loads(cand["extra_json"])
            except json.JSONDecodeError:
                extra = {}
        cand["_extra"] = extra
        listing = extra.get("listing")
        if not listing:
            return {"ok": False, "error": "该候选还没有 listing（先调 /api/agents/listing 生成）"}

        item = build_ozon_item(cand, listing, overrides)

        # real 模式预校验
        if client.mode == "real":
            missing = _missing_for_real(item)
            if missing:
                return {"ok": False, "error": "real 上架缺必填项", "missing": missing}

        # 提交
        try:
            res = client.import_products([item])
        except OzonError as e:
            offer_id = item["offer_id"]
            _insert_task(conn, candidate_id, offer_id, None, ST_FAILED,
                         client.mode, str(e), item, None)
            return {"ok": False, "error": str(e), "offer_id": offer_id}

        task_id = res["task_id"]
        offer_id = item["offer_id"]
        _insert_task(conn, candidate_id, offer_id, task_id, "IMPORTING",
                     client.mode, None, item, None)
        _set_candidate_status(conn, candidate_id, ST_PUBLISHING)
        conn.commit()
        return {"ok": True, "task_id": task_id, "mode": client.mode,
                "offer_id": offer_id, "status": "IMPORTING"}
    finally:
        conn.close()


def refresh_publish_status(
    db_path: str,
    candidate_id: str,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """轮询最近一次上架任务的结果，更新 task + 候选状态。"""
    client = client or get_ozon_client()
    conn = connect(db_path)
    try:
        task = conn.execute(
            "SELECT * FROM ozon_publish_task WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        if not task:
            return {"ok": False, "error": "没有上架任务"}
        task = dict(task)
        if task["status"] in (ST_PUBLISHED, ST_FAILED) or not task["task_id"]:
            return {"ok": True, "status": task["status"],
                    "ozon_product_id": task["ozon_product_id"], "cached": True}

        try:
            info = client.get_import_info(task["task_id"], offer_id=task["offer_id"])
        except OzonError as e:
            return {"ok": False, "error": str(e)}

        st = info["status"]
        if st == "imported":
            new_status, cand_status = ST_PUBLISHED, ST_PUBLISHED
        elif st == "failed":
            new_status, cand_status = ST_FAILED, ST_FAILED
        else:
            new_status, cand_status = "IMPORTING", None

        conn.execute(
            "UPDATE ozon_publish_task SET status=?, ozon_product_id=?, error=?, "
            "result_json=?, updated_at=? WHERE id=?",
            (new_status, info.get("product_id"),
             "; ".join(info.get("errors") or []) or None,
             json.dumps(info.get("raw"), ensure_ascii=False) if info.get("raw") else None,
             now_str(), task["id"]),
        )
        if cand_status:
            _set_candidate_status(conn, candidate_id, cand_status)
        conn.commit()
        return {"ok": True, "status": new_status,
                "ozon_product_id": info.get("product_id"), "errors": info.get("errors")}
    finally:
        conn.close()


def list_publish_tasks(db_path: str, candidate_id: str) -> List[Dict[str, Any]]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, candidate_id, offer_id, task_id, status, ozon_product_id, "
            "mode, error, created_at, updated_at "
            "FROM ozon_publish_task WHERE candidate_id=? ORDER BY id DESC",
            (candidate_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ──────────────────────────────────────────────
# 内部
# ──────────────────────────────────────────────
def _insert_task(conn, candidate_id, offer_id, task_id, status, mode, error, payload, result):
    conn.execute(
        "INSERT INTO ozon_publish_task "
        "(candidate_id, offer_id, task_id, status, mode, error, payload_json, "
        " result_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (candidate_id, offer_id, task_id, status, mode, error,
         json.dumps(payload, ensure_ascii=False) if payload else None,
         json.dumps(result, ensure_ascii=False) if result else None,
         now_str(), now_str()),
    )


def _set_candidate_status(conn, candidate_id: str, status: str):
    conn.execute(
        "UPDATE product_candidate SET status=?, updated_at=? WHERE candidate_id=?",
        (status, now_str(), candidate_id),
    )
