# -*- coding: utf-8 -*-
"""restock_advisor.py — 补货 / 淘汰决策（Step 11）。

吃 Step 9 履约层的数据 + 评分 + 反馈信号，对每个本土库存项给出动作建议：
  RESTOCK     — 该补货，给建议补货量
  HOLD        — 库存健康，按兵不动
  DISCONTINUE — 该淘汰（试销失败 / 长期零动销且评分弱）

决策核心是确定性规则（便于测试与追溯），不依赖 LLM。
可选 record_decisions() 把淘汰/补货判断沉淀进 agent_memory（与记忆层打通）。

数据来源:
  - inventory_item   : on_hand / reserved / reorder_point / reorder_qty
  - sales_order      : 近 N 天实际销量 → 日均动销速度
  - product_candidate: final_score（评分弱 + 零动销才敢判淘汰）
  - candidate_feedback: outcome=fail 是淘汰的强信号
"""
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from services.common import connect as _conn

# ── 阈值（集中放，便于调参）──
LEAD_TIME_DAYS = 25          # 1688 采购 + 备货到俄仓的周期
SAFETY_DAYS = 14             # 安全库存天数
DEFAULT_LOOKBACK_DAYS = 30   # 动销速度的统计窗口
DISCONTINUE_MIN_HISTORY_DAYS = 21  # 库存建立满这么久才有资格判"长期零动销"
WEAK_SCORE = 50.0            # final_score 低于此视为弱品
# 实际销量只认这些状态（已发货/已签收才算真卖出）
SOLD_STATUSES = ("SHIPPED", "DELIVERED")


def _now() -> datetime:
    return datetime.now()


def _velocity_per_day(
    conn: sqlite3.Connection, candidate_id: str, sku: Optional[str], lookback_days: int
) -> float:
    """近 lookback_days 天的日均动销（件/天）。"""
    cutoff = (_now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d %H:%M:%S")
    qm = ",".join("?" * len(SOLD_STATUSES))
    sql = (
        f"SELECT IFNULL(SUM(qty),0) FROM sales_order "
        f"WHERE candidate_id=? AND status IN ({qm}) AND IFNULL(ordered_at,'') >= ?"
    )
    params: List[Any] = [candidate_id, *SOLD_STATUSES, cutoff]
    if sku:
        sql += " AND IFNULL(sku,'')=IFNULL(?,'')"
        params.append(sku)
    units = conn.execute(sql, params).fetchone()[0] or 0
    return units / lookback_days if lookback_days > 0 else 0.0


def _latest_outcome(conn: sqlite3.Connection, candidate_id: str) -> Optional[str]:
    row = conn.execute(
        "SELECT outcome FROM candidate_feedback WHERE candidate_id=? "
        "AND outcome IS NOT NULL AND outcome != 'pending' "
        "ORDER BY id DESC LIMIT 1",
        (candidate_id,),
    ).fetchone()
    return row["outcome"] if row else None


def _candidate_score(conn: sqlite3.Connection, candidate_id: str) -> Optional[float]:
    row = conn.execute(
        "SELECT final_score FROM product_candidate WHERE candidate_id=?", (candidate_id,)
    ).fetchone()
    return row["final_score"] if row else None


def _age_days(created_at: Optional[str]) -> Optional[float]:
    if not created_at:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return (_now() - datetime.strptime(created_at[: len(fmt) + 2], fmt)).days
        except ValueError:
            continue
    return None


def _decide(item: Dict[str, Any], velocity: float, outcome: Optional[str],
            score: Optional[float], age_days: Optional[float]) -> Dict[str, Any]:
    """对单个库存项做决策。返回 action/suggest_qty/confidence/reason + 诊断信号。"""
    available = (item["on_hand"] or 0) - (item["reserved"] or 0)
    reorder_point = item["reorder_point"] or 0
    days_cover = (available / velocity) if velocity > 0 else float("inf")
    signals = {
        "available": available,
        "velocity_per_day": round(velocity, 3),
        "days_of_cover": None if days_cover == float("inf") else round(days_cover, 1),
        "reorder_point": reorder_point,
        "feedback_outcome": outcome,
        "final_score": score,
    }

    # ── 1) 淘汰：试销已判失败，最强信号 ──
    if outcome == "fail":
        return {"action": "DISCONTINUE", "suggest_qty": 0, "confidence": 0.9,
                "reason": "试销反馈为 fail，建议清库淘汰，不再补货。", "signals": signals}

    # ── 2) 淘汰：建库够久 + 长期零动销 + 评分弱 ──
    weak = score is not None and score < WEAK_SCORE
    old_enough = age_days is not None and age_days >= DISCONTINUE_MIN_HISTORY_DAYS
    if velocity <= 0 and old_enough and weak:
        return {"action": "DISCONTINUE", "suggest_qty": 0, "confidence": 0.7,
                "reason": (f"建库 {int(age_days)} 天零动销且评分 {score:.0f}<{WEAK_SCORE:.0f}，"
                           "判定滞销弱品，建议淘汰。"), "signals": signals}

    # ── 3) 补货：可用量见底 或 覆盖天数撑不到下一批到货 ──
    cover_threshold = LEAD_TIME_DAYS + SAFETY_DAYS
    need_restock = available <= reorder_point or days_cover < cover_threshold
    if need_restock:
        # 目标库存 = 覆盖 (前置期+安全期) 的量；零动销但水位线要求时用 reorder_qty 兜底
        target = velocity * cover_threshold
        suggest = max(int(round(target - available)), item["reorder_qty"] or 0)
        suggest = max(suggest, 0)
        if suggest == 0:
            # 水位线触发但算不出量（velocity=0 且无 reorder_qty）→ 给个保守默认
            suggest = max(reorder_point, 1)
        conf = 0.8 if velocity > 0 else 0.5
        reason = (f"可用 {available} ≤ 水位 {reorder_point}" if available <= reorder_point
                  else f"按日销 {velocity:.1f} 仅够 {days_cover:.0f} 天 < {cover_threshold} 天")
        return {"action": "RESTOCK", "suggest_qty": suggest, "confidence": conf,
                "reason": f"{reason}，建议补货 {suggest} 件。", "signals": signals}

    # ── 4) 健康，持有 ──
    return {"action": "HOLD", "suggest_qty": 0, "confidence": 0.6,
            "reason": (f"库存健康（可用 {available}，"
                       f"够卖 {'∞' if days_cover==float('inf') else int(days_cover)} 天）。"),
            "signals": signals}


def advise(
    db_path: str,
    candidate_id: Optional[str] = None,
    warehouse: Optional[str] = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> Dict[str, Any]:
    """对（过滤后的）本土库存项给出补货/淘汰建议 + 汇总。"""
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
        items = conn.execute(
            f"SELECT * FROM inventory_item {where_sql} ORDER BY candidate_id, warehouse", params
        ).fetchall()

        recs: List[Dict[str, Any]] = []
        for it in items:
            d = dict(it)
            velocity = _velocity_per_day(conn, d["candidate_id"], d["sku"], lookback_days)
            outcome = _latest_outcome(conn, d["candidate_id"])
            score = _candidate_score(conn, d["candidate_id"])
            age = _age_days(d.get("created_at"))
            decision = _decide(d, velocity, outcome, score, age)
            recs.append({
                "candidate_id": d["candidate_id"], "sku": d["sku"],
                "warehouse": d["warehouse"], **decision,
            })

        summary: Dict[str, int] = {"RESTOCK": 0, "HOLD": 0, "DISCONTINUE": 0}
        for r in recs:
            summary[r["action"]] = summary.get(r["action"], 0) + 1
        return {"recommendations": recs, "summary": summary, "total": len(recs),
                "lookback_days": lookback_days}
    finally:
        conn.close()


def record_decisions(db_path: str, advice_result: Dict[str, Any]) -> Dict[str, Any]:
    """把 RESTOCK/DISCONTINUE 决策沉淀进 agent_memory（与记忆层打通，供后续复用）。"""
    from services.memory_service import write_memory
    written = 0
    for r in advice_result.get("recommendations", []):
        if r["action"] == "HOLD":
            continue
        imp = 0.75 if r["action"] == "DISCONTINUE" else 0.6
        res = write_memory(
            db_path, scope=f"candidate:{r['candidate_id']}",
            content=f"[补货决策] {r['action']}: {r['reason']}",
            mem_type="decision", importance=imp, source_run="restock_advisor",
        )
        if res.get("ok") and not res.get("deduped"):
            written += 1
    return {"ok": True, "written": written}
