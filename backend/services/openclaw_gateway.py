# -*- coding: utf-8 -*-
"""OpenClaw gateway service.

FastAPI is the system of record. OpenClaw is treated as a movable executor:
it polls queued sourcing tasks, performs 1688 browser work, and posts results
back. The service reuses sourcing_task/supplier_candidate so the existing
dashboard and orchestrator can keep reading the same business tables.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _task_id() -> str:
    return f"oc_{datetime.now().strftime('%Y%m%d')}_{uuid.uuid4().hex[:8]}"


def _connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _as_dict(row: sqlite3.Row | None) -> Optional[Dict[str, Any]]:
    return dict(row) if row else None


def _load_json(raw: str | None) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _merge_candidate_extra(
    conn: sqlite3.Connection,
    candidate_id: str,
    patch: Dict[str, Any],
) -> None:
    row = conn.execute(
        "SELECT extra_json FROM product_candidate WHERE candidate_id=?",
        (candidate_id,),
    ).fetchone()
    if not row:
        return
    extra = _load_json(row["extra_json"])
    extra.update(patch)
    conn.execute(
        "UPDATE product_candidate SET extra_json=?, updated_at=CURRENT_TIMESTAMP WHERE candidate_id=?",
        (json.dumps(extra, ensure_ascii=False, default=str), candidate_id),
    )


def create_task(
    db_path: str | Path,
    *,
    candidate_id: Optional[str] = None,
    platform: str = "OZON",
    product_name_cn: str = "",
    product_name_ru: str = "",
    target_category: str = "",
    target_price_rub: float = 1290.0,
    notes: Optional[str] = None,
    priority: int = 5,
) -> Dict[str, Any]:
    """Create an OpenClaw sourcing task in sourcing_task."""
    conn = _connect(db_path)
    try:
        cand = None
        if candidate_id:
            cand = conn.execute(
                "SELECT * FROM product_candidate WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            if not cand:
                return {"ok": False, "error": f"candidate_not_found:{candidate_id}"}
            platform = platform or cand["platform"] or "OZON"
            product_name_cn = product_name_cn or cand["name_cn"] or ""
            product_name_ru = product_name_ru or cand["name_ru"] or ""

        if not product_name_cn.strip():
            return {"ok": False, "error": "product_name_cn_required"}

        task_id = _task_id()
        payload = {
            "source": "openclaw",
            "notes": notes or "",
            "priority": priority,
            "created_at": _now(),
        }
        conn.execute(
            """
            INSERT INTO sourcing_task
              (task_id, candidate_id, platform, product_name_cn, product_name_ru,
               target_category, target_price_rub, status, current_step,
               final_output_json, model_name)
            VALUES (?,?,?,?,?,?,?, 'queued', 0, ?, 'openclaw')
            """,
            (
                task_id,
                candidate_id,
                platform,
                product_name_cn,
                product_name_ru or "",
                target_category or "",
                target_price_rub,
                json.dumps(payload, ensure_ascii=False),
            ),
        )

        if candidate_id:
            conn.execute(
                """
                UPDATE product_candidate
                SET status='SOURCING', current_stage='sourcing',
                    reason=?, updated_at=CURRENT_TIMESTAMP
                WHERE candidate_id=?
                """,
                (f"OpenClaw 找货源任务已排队 task={task_id}", candidate_id),
            )
            _merge_candidate_extra(conn, candidate_id, {
                "openclaw": {
                    "task_id": task_id,
                    "status": "queued",
                    "updated_at": _now(),
                }
            })

        conn.commit()
        return {"ok": True, "task": get_task(db_path, task_id)["task"]}
    finally:
        conn.close()


def _task_payload(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "task_id": row["task_id"],
        "candidate_id": row["candidate_id"],
        "platform": row["platform"],
        "product_name_cn": row["product_name_cn"],
        "product_name_ru": row["product_name_ru"],
        "target_category": row["target_category"],
        "target_price_rub": row["target_price_rub"],
        "callback_path": "/api/openclaw/callback",
        "detail": {
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        },
    }


def claim_pending(
    db_path: str | Path,
    *,
    worker_id: str,
    limit: int = 1,
) -> Dict[str, Any]:
    """Claim queued OpenClaw tasks.

    SQLite has no SELECT FOR UPDATE. We select a small batch, then update each
    row with a status guard so two workers cannot claim the same task.
    """
    conn = _connect(db_path)
    try:
        limit = max(1, min(int(limit), 20))
        rows = conn.execute(
            """
            SELECT * FROM sourcing_task
            WHERE status='queued' AND model_name='openclaw'
            ORDER BY id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        claimed: List[Dict[str, Any]] = []
        for row in rows:
            cur = conn.execute(
                """
                UPDATE sourcing_task
                SET status='running', current_step=1,
                    model_name=?, updated_at=CURRENT_TIMESTAMP
                WHERE task_id=? AND status='queued'
                """,
                (f"openclaw:{worker_id}", row["task_id"]),
            )
            if cur.rowcount != 1:
                continue
            fresh = conn.execute(
                "SELECT * FROM sourcing_task WHERE task_id=?",
                (row["task_id"],),
            ).fetchone()
            claimed.append(_task_payload(fresh))

            if fresh["candidate_id"]:
                _merge_candidate_extra(conn, fresh["candidate_id"], {
                    "openclaw": {
                        "task_id": fresh["task_id"],
                        "status": "running",
                        "worker_id": worker_id,
                        "updated_at": _now(),
                    }
                })

        conn.commit()
        return {"ok": True, "tasks": claimed, "count": len(claimed)}
    finally:
        conn.close()


def heartbeat(
    db_path: str | Path,
    *,
    task_id: str,
    worker_id: str = "",
    current_step: Optional[int] = None,
    message: str = "",
) -> Dict[str, Any]:
    conn = _connect(db_path)
    try:
        task = conn.execute(
            "SELECT * FROM sourcing_task WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if not task:
            return {"ok": False, "error": f"task_not_found:{task_id}"}
        step = current_step if current_step is not None else task["current_step"]
        conn.execute(
            """
            UPDATE sourcing_task
            SET current_step=?, error_message=?, updated_at=CURRENT_TIMESTAMP
            WHERE task_id=?
            """,
            (step, message or task["error_message"], task_id),
        )
        conn.commit()
        return {"ok": True, "task": get_task(db_path, task_id)["task"], "worker_id": worker_id}
    finally:
        conn.close()


def _pick(d: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        val = d.get(key)
        if val is not None and val != "":
            return val
    return default


def _float_or_none(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _normalize_supplier(
    raw: Dict[str, Any],
    *,
    task_id: str,
    candidate_id: Optional[str],
    index: int,
) -> Dict[str, Any]:
    profit_rate = _float_or_none(_pick(raw, "estimated_profit_rate", "profit_rate", "gross_margin"))
    similarity = _float_or_none(_pick(raw, "similarity_score", "similarity"))
    supplier_score = _float_or_none(_pick(raw, "supplier_score"))
    final_score = _float_or_none(_pick(raw, "final_score", "score"))
    if final_score is None:
        sim = similarity or 0.0
        sup = (supplier_score or 0.0) / 100.0
        prof = profit_rate or 0.0
        final_score = round(sim * 0.3 + sup * 0.3 + prof * 0.4, 4)

    return {
        "task_id": task_id,
        "candidate_id": _pick(raw, "candidate_id", default=candidate_id),
        "supplier_name": _pick(raw, "supplier_name", "shop_name", "company_name"),
        "product_title": _pick(raw, "product_title", "title", "name"),
        "product_url": _pick(raw, "product_url", "detail_url", "url"),
        "product_image": _pick(raw, "product_image", "image_url", "main_image"),
        "purchase_price_cny": _float_or_none(_pick(raw, "purchase_price_cny", "price_cny", "price")),
        "moq": _int_or_none(_pick(raw, "moq", "min_order_quantity")),
        "location": _pick(raw, "location", "ship_from"),
        "supplier_years": _int_or_none(_pick(raw, "supplier_years", "years")),
        "is_factory": 1 if bool(_pick(raw, "is_factory", default=False)) else 0,
        "similarity_score": similarity,
        "supplier_score": supplier_score,
        "profit_score": _float_or_none(_pick(raw, "profit_score")),
        "final_score": final_score,
        "estimated_profit_rate": profit_rate,
        "estimated_profit_cny": _float_or_none(_pick(raw, "estimated_profit_cny", "profit_cny")),
        "rank_no": _int_or_none(_pick(raw, "rank_no", "rank", default=index + 1)),
        "recommendation": _pick(raw, "recommendation", "reason", default=""),
        "risk_points": _pick(raw, "risk_points", "risks", default=[]),
        "raw_json": raw,
    }


def _supplier_rows(payload: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    rows = payload.get("suppliers")
    if rows is None:
        rows = payload.get("candidates")
    if rows is None:
        rows = payload.get("products")
    return rows if isinstance(rows, list) else []


def complete_task(
    db_path: str | Path,
    *,
    task_id: str,
    status: str,
    suppliers_payload: Dict[str, Any],
    decision: str = "",
    error_message: str = "",
    raw_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    conn = _connect(db_path)
    try:
        task = conn.execute(
            "SELECT * FROM sourcing_task WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if not task:
            return {"ok": False, "error": f"task_not_found:{task_id}"}

        candidate_id = task["candidate_id"]
        rows = [
            _normalize_supplier(raw, task_id=task_id, candidate_id=candidate_id, index=i)
            for i, raw in enumerate(_supplier_rows(suppliers_payload))
            if isinstance(raw, dict)
        ]
        final_status = "success" if status == "success" and rows else "failed"
        final_error = error_message
        if status == "success" and not rows:
            final_error = final_error or "OpenClaw 回调成功但没有供应商结果"

        conn.execute("DELETE FROM supplier_candidate WHERE task_id=?", (task_id,))
        for row in rows:
            conn.execute(
                """
                INSERT INTO supplier_candidate
                  (task_id, candidate_id, supplier_name, product_title, product_url,
                   product_image, purchase_price_cny, moq, location, supplier_years,
                   is_factory, similarity_score, supplier_score, profit_score, final_score,
                   estimated_profit_rate, estimated_profit_cny, rank_no, recommendation,
                   risk_points, raw_json, status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'shortlisted')
                """,
                (
                    row["task_id"],
                    row["candidate_id"],
                    row["supplier_name"],
                    row["product_title"],
                    row["product_url"],
                    row["product_image"],
                    row["purchase_price_cny"],
                    row["moq"],
                    row["location"],
                    row["supplier_years"],
                    row["is_factory"],
                    row["similarity_score"],
                    row["supplier_score"],
                    row["profit_score"],
                    row["final_score"],
                    row["estimated_profit_rate"],
                    row["estimated_profit_cny"],
                    row["rank_no"],
                    row["recommendation"],
                    json.dumps(row["risk_points"], ensure_ascii=False, default=str),
                    json.dumps(row["raw_json"], ensure_ascii=False, default=str),
                ),
            )

        final_output = raw_result or suppliers_payload
        conn.execute(
            """
            UPDATE sourcing_task
            SET status=?, total_steps=?, final_decision=?, final_output_json=?,
                error_message=?, updated_at=CURRENT_TIMESTAMP
            WHERE task_id=?
            """,
            (
                final_status,
                len(rows),
                decision or suppliers_payload.get("decision", ""),
                json.dumps(final_output, ensure_ascii=False, default=str),
                final_error,
                task_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO sourcing_tool_call
              (task_id, step_index, thought, action_name, action_input,
               observation, status, duration_ms, error_message)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                task_id,
                1,
                "OpenClaw browser executor callback",
                "openclaw_callback",
                json.dumps({"status": status}, ensure_ascii=False),
                json.dumps({"supplier_count": len(rows), "decision": decision}, ensure_ascii=False),
                final_status,
                None,
                final_error,
            ),
        )

        if candidate_id:
            if final_status == "success":
                conn.execute(
                    """
                    UPDATE product_candidate
                    SET status='SOURCE_FOUND', current_stage='sourcing',
                        reason=?, updated_at=CURRENT_TIMESTAMP
                    WHERE candidate_id=?
                    """,
                    (f"OpenClaw 找到 {len(rows)} 个候选供应商 task={task_id}", candidate_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE product_candidate
                    SET status='REJECTED', current_stage='sourcing',
                        reason=?, updated_at=CURRENT_TIMESTAMP
                    WHERE candidate_id=?
                    """,
                    (f"OpenClaw 找货源失败: {final_error or status}", candidate_id),
                )
            _merge_candidate_extra(conn, candidate_id, {
                "openclaw": {
                    "task_id": task_id,
                    "status": final_status,
                    "supplier_count": len(rows),
                    "updated_at": _now(),
                }
            })

        conn.commit()
        return {
            "ok": True,
            "task_id": task_id,
            "status": final_status,
            "supplier_count": len(rows),
            "candidate_id": candidate_id,
        }
    finally:
        conn.close()


def get_task(db_path: str | Path, task_id: str) -> Dict[str, Any]:
    conn = _connect(db_path)
    try:
        task = conn.execute(
            "SELECT * FROM sourcing_task WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if not task:
            return {"ok": False, "error": f"task_not_found:{task_id}"}
        suppliers = conn.execute(
            "SELECT * FROM supplier_candidate WHERE task_id=? ORDER BY rank_no, final_score DESC",
            (task_id,),
        ).fetchall()
        steps = conn.execute(
            "SELECT * FROM sourcing_tool_call WHERE task_id=? ORDER BY step_index, id",
            (task_id,),
        ).fetchall()
        return {
            "ok": True,
            "task": _as_dict(task),
            "suppliers": [dict(r) for r in suppliers],
            "steps": [dict(r) for r in steps],
        }
    finally:
        conn.close()
