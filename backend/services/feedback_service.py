# -*- coding: utf-8 -*-
"""运营反馈闭环服务

职责:
  1. 录入一条 candidate_feedback(自动从 product_candidate + supplier_candidate 拷预测快照)
  2. 查询某候选的反馈历史
  3. 对账分析(reconcile): 对比预测 vs 实际,输出统计 + 校准建议

设计考量:
  - 服务层不直接持有 connection,接收 db_path 或 conn 作为参数 → 易测试
  - reconcile 用纯 Python 算,不调 LLM
  - "校准建议"目前是启发式(MAE/bias 阈值触发),后续可接 ML
"""
import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

# 兜底汇率（与 exchange_rate / ProfitCalculator 的硬编码兜底一致）
_FX_FALLBACK = 0.078


def _rub_to_cny() -> float:
    """取 RUB→CNY 汇率，与 ProfitCalculator 同源（exchange_rate 服务，带缓存）。
    导入/取数失败回退到硬编码兜底，保证录入不因汇率服务异常而崩。"""
    try:
        from services.exchange_rate import get_rate
        r = get_rate()
        return r if r and r > 0 else _FX_FALLBACK
    except Exception:
        return _FX_FALLBACK


# ──────────────────────────────────────────────
# 录入
# ──────────────────────────────────────────────
def record_feedback(
    db_path: str,
    candidate_id: str,
    actual: Dict[str, Any],
    outcome: str = "pending",
    notes: Optional[str] = None,
    trial_period_days: Optional[int] = None,
) -> Dict[str, Any]:
    """录入一条反馈。
    预测值快照从 product_candidate + 关联的 supplier_candidate(rank=1) 自动取。

    actual: dict,可包含 actual_purchase_cny / actual_sell_rub / actual_units_sold /
            actual_revenue_rub / actual_return_rate / actual_profit_cny / actual_profit_rate

    返回: {"id": int, "snapshot": {...}}
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cand = conn.execute(
            "SELECT candidate_id, opportunity_score, final_score, extra_json "
            "FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not cand:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}

        # 预测快照
        snapshot = _snapshot_predictions(conn, candidate_id, cand)

        # 计算 actual_profit_rate(若未传但 purchase + sell 都有)
        ap = actual.get("actual_purchase_cny")
        as_ = actual.get("actual_sell_rub")
        apr = actual.get("actual_profit_rate")
        if apr is None and ap and as_:
            # 简易估算: actual sell 折成元后扣采购,得毛利率,不算物流/佣金(细则由调用方决定)
            # 汇率与 ProfitCalculator 同源(exchange_rate 服务)，避免口径不一致污染对账/归因
            sell_cny = as_ * _rub_to_cny()
            if sell_cny > 0:
                apr = (sell_cny - ap) / sell_cny

        cur = conn.execute(
            """
            INSERT INTO candidate_feedback
              (candidate_id,
               predicted_score, predicted_grade, predicted_purchase_cny,
               predicted_sell_rub, predicted_profit_rate, predicted_return_rate,
               actual_purchase_cny, actual_sell_rub, actual_units_sold,
               actual_revenue_rub, actual_return_rate, actual_profit_cny,
               actual_profit_rate,
               trial_started_at, trial_period_days, outcome, notes,
               created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                candidate_id,
                snapshot.get("predicted_score"),
                snapshot.get("predicted_grade"),
                snapshot.get("predicted_purchase_cny"),
                snapshot.get("predicted_sell_rub"),
                snapshot.get("predicted_profit_rate"),
                snapshot.get("predicted_return_rate"),
                ap,
                as_,
                actual.get("actual_units_sold"),
                actual.get("actual_revenue_rub"),
                actual.get("actual_return_rate"),
                actual.get("actual_profit_cny"),
                apr,
                actual.get("trial_started_at") or datetime.now().isoformat(timespec="seconds"),
                trial_period_days,
                outcome,
                notes,
                datetime.now().isoformat(timespec="seconds"),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        return {
            "ok": True,
            "id": cur.lastrowid,
            "candidate_id": candidate_id,
            "snapshot": snapshot,
            "actual_profit_rate": apr,
        }
    finally:
        conn.close()


def _snapshot_predictions(
    conn: sqlite3.Connection,
    candidate_id: str,
    cand_row: sqlite3.Row,
) -> Dict[str, Any]:
    """从 candidate + 关联表抽取预测快照。"""
    # grade + 预估售价（orchestrator 利润校验阶段把通过的售价写进 extra_json）
    grade = None
    predicted_sell_rub = None
    if cand_row["extra_json"]:
        try:
            extra = json.loads(cand_row["extra_json"])
            grade = extra.get("opportunity_level") or extra.get("grade")
            predicted_sell_rub = (
                extra.get("profit_final_price_rub")
                or (extra.get("profit_result") or {}).get("sell_price_rub")
            )
        except json.JSONDecodeError:
            pass

    # 首选供应商(rank=1)
    sup = conn.execute(
        "SELECT purchase_price_cny, estimated_profit_rate "
        "FROM supplier_candidate "
        "WHERE candidate_id=? OR task_id IN "
        "  (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
        "ORDER BY rank_no, final_score DESC LIMIT 1",
        (candidate_id, candidate_id),
    ).fetchone()

    # 类目均值退货率(从 category_daily 最新一行)
    return_rate = None
    cat = conn.execute(
        "SELECT category_id FROM product_candidate WHERE candidate_id=?",
        (candidate_id,),
    ).fetchone()
    if cat and cat["category_id"]:
        rr = conn.execute(
            "SELECT return_rate FROM category_daily "
            "WHERE category_id=? ORDER BY snapshot_date DESC LIMIT 1",
            (cat["category_id"],),
        ).fetchone()
        if rr:
            return_rate = rr["return_rate"]

    return {
        "predicted_score": cand_row["opportunity_score"],
        "predicted_grade": grade,
        "predicted_purchase_cny": sup["purchase_price_cny"] if sup else None,
        "predicted_sell_rub": predicted_sell_rub,   # 来自 extra_json（利润校验通过的售价）
        "predicted_profit_rate": sup["estimated_profit_rate"] if sup else None,
        "predicted_return_rate": return_rate,
    }


# ──────────────────────────────────────────────
# 查询
# ──────────────────────────────────────────────
def list_feedback(db_path: str, candidate_id: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        if candidate_id:
            rows = conn.execute(
                "SELECT * FROM candidate_feedback WHERE candidate_id=? "
                "ORDER BY id DESC",
                (candidate_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM candidate_feedback ORDER BY id DESC LIMIT 200"
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ──────────────────────────────────────────────
# 利润偏差归因（防止"修错地方"：输入漂移 vs 模型残差）
# ──────────────────────────────────────────────
# 定性归因阈值（与项目反思引擎一致，不强行做精确方差分解，避免小样本过拟合）
_PROFIT_DEV_FLOOR = 0.03       # |实际-预测利润率| < 3pp 视为"准了"，不归因
_PURCHASE_DRIFT_FLOOR = 0.05   # 采购价相对漂移 ≥5% 才算显著输入漂移
_RETURN_DRIFT_FLOOR = 0.03     # 退货率绝对漂移 ≥3pp 才算显著输入漂移
_SELL_DRIFT_FLOOR = 0.05       # 售价相对漂移 ≥5% 才算显著（平台改价/被压价）


def attribute_profit_deviation(feedback: List[Dict[str, Any]]) -> Dict[str, Any]:
    """把利润率预测偏差归因到【输入漂移】vs【模型残差】。

    为什么需要：reconcile 原本把 profit bias 一股脑当"利润模型高估"，会把
    『采购涨价 / 退货升高 / 平台改价』这类**输入漂移**误判成模型错，进而错误地
    下调 profit 权重或动费率。这里按样本检查利润偏差的方向能否被同向的输入漂移解释：
      - 实际采购价比预测高（且利润被高估）→ 偏差由采购漂移解释，不是模型
      - 实际退货比预测高（且利润被高估）  → 偏差由退货漂移解释
      - 实际售价比预测低（且利润被高估）  → 偏差由平台改价/被压价解释
      - 都解释不了的【残差】              → 才真正归因给利润模型
    只有残差占比高时，调权/调费率才站得住脚。

    返回 {samples, deviating, accurate, purchase_drift, return_drift, sell_drift,
          model_residual, model_residual_share, dominant}
    dominant ∈ {accurate, model_residual, input_drift, mixed}
    """
    samples = accurate = n_purchase = n_return = n_sell = n_model = 0
    for f in feedback:
        p, a = f.get("predicted_profit_rate"), f.get("actual_profit_rate")
        if p is None or a is None:
            continue
        samples += 1
        err = a - p                       # <0 高估（实际不如预期），>0 低估
        if abs(err) < _PROFIT_DEV_FLOOR:
            accurate += 1
            continue
        explained = False
        # 采购价漂移：涨价压利润 → rel 与 err 反号时，漂移方向能解释偏差
        pp, ap = f.get("predicted_purchase_cny"), f.get("actual_purchase_cny")
        if pp and ap and pp > 0:
            rel = (ap - pp) / pp
            if abs(rel) >= _PURCHASE_DRIFT_FLOOR and rel * err < 0:
                n_purchase += 1
                explained = True
        # 退货漂移：退货升高压利润
        prr, arr = f.get("predicted_return_rate"), f.get("actual_return_rate")
        if prr is not None and arr is not None:
            dr = arr - prr
            if abs(dr) >= _RETURN_DRIFT_FLOOR and dr * err < 0:
                n_return += 1
                explained = True
        # 售价漂移（平台改价/被压价）：售价高→利润高 → rel 与 err 同号时能解释
        ps, as_ = f.get("predicted_sell_rub"), f.get("actual_sell_rub")
        if ps and as_ and ps > 0:
            rel = (as_ - ps) / ps
            if abs(rel) >= _SELL_DRIFT_FLOOR and rel * err > 0:
                n_sell += 1
                explained = True
        if not explained:
            n_model += 1

    deviating = samples - accurate
    residual_share = (n_model / deviating) if deviating > 0 else 0.0
    if deviating == 0:
        dominant = "accurate"
    elif residual_share >= 0.6:
        dominant = "model_residual"
    elif residual_share <= 0.4:
        dominant = "input_drift"
    else:
        dominant = "mixed"
    return {
        "samples": samples,
        "deviating": deviating,
        "accurate": accurate,
        "purchase_drift": n_purchase,
        "return_drift": n_return,
        "sell_drift": n_sell,
        "model_residual": n_model,
        "model_residual_share": round(residual_share, 3),
        "dominant": dominant,
    }


# ──────────────────────────────────────────────
# 对账分析
# ──────────────────────────────────────────────
def reconcile(db_path: str) -> Dict[str, Any]:
    """对账分析: 预测 vs 实际。
    返回结构化统计 + 启发式校准建议。
    """
    feedback = list_feedback(db_path)
    return reconcile_from_rows(feedback)


def reconcile_from_rows(feedback: List[Dict[str, Any]]) -> Dict[str, Any]:
    """纯函数版本,便于单测。"""
    if not feedback:
        return {
            "total_feedback": 0,
            "message": "尚无反馈数据。A 级候选打样后调 POST /api/candidates/{id}/feedback 录入实际值",
        }

    # 按 outcome 分桶
    by_outcome: Dict[str, int] = {}
    for f in feedback:
        oc = f.get("outcome") or "pending"
        by_outcome[oc] = by_outcome.get(oc, 0) + 1

    # 数值字段对比 (MAE / bias)
    pred_vs_actual = {}
    for pred_key, act_key, label in [
        ("predicted_profit_rate", "actual_profit_rate", "profit_rate"),
        ("predicted_return_rate", "actual_return_rate", "return_rate"),
        ("predicted_purchase_cny", "actual_purchase_cny", "purchase_cny"),
        ("predicted_sell_rub", "actual_sell_rub", "sell_rub"),
    ]:
        pairs = [(f[pred_key], f[act_key]) for f in feedback
                 if f.get(pred_key) is not None and f.get(act_key) is not None]
        if pairs:
            errors = [a - p for p, a in pairs]
            abs_errors = [abs(e) for e in errors]
            pred_vs_actual[label] = {
                "samples": len(pairs),
                "mean_predicted": round(sum(p for p, _ in pairs) / len(pairs), 4),
                "mean_actual": round(sum(a for _, a in pairs) / len(pairs), 4),
                "mae": round(sum(abs_errors) / len(abs_errors), 4),
                "bias": round(sum(errors) / len(errors), 4),
            }

    # 按等级分组,看 A 级是否真比 B 级好
    by_grade: Dict[str, List[Dict[str, Any]]] = {}
    for f in feedback:
        g = (f.get("predicted_grade") or "?").upper()
        by_grade.setdefault(g, []).append(f)

    grade_stats = []
    for g, rows in sorted(by_grade.items()):
        n = len(rows)
        success = sum(1 for r in rows if r.get("outcome") == "success")
        with_actual = [r for r in rows if r.get("actual_profit_rate") is not None]
        mean_actual_profit = (
            sum(r["actual_profit_rate"] for r in with_actual) / len(with_actual)
            if with_actual else None
        )
        grade_stats.append({
            "grade": g,
            "count": n,
            "success_count": success,
            "success_rate": round(success / n, 3) if n else 0,
            "mean_actual_profit_rate":
                round(mean_actual_profit, 4) if mean_actual_profit is not None else None,
        })

    # 利润偏差归因（输入漂移 vs 模型残差）——喂给建议器，防止"修错地方"
    attribution = attribute_profit_deviation(feedback)

    # 启发式校准建议（归因感知）
    suggestions = _calibration_suggestions(pred_vs_actual, grade_stats, attribution)

    return {
        "total_feedback": len(feedback),
        "by_outcome": by_outcome,
        "predicted_vs_actual": pred_vs_actual,
        "by_grade": grade_stats,
        "attribution": attribution,
        "calibration_suggestions": suggestions,
    }


def _calibration_suggestions(
    pred_vs_actual: Dict[str, Dict[str, Any]],
    grade_stats: List[Dict[str, Any]],
    attribution: Optional[Dict[str, Any]] = None,
) -> List[str]:
    sugg: List[str] = []
    attribution = attribution or {}
    # 缺省 residual_share=1.0 / dominant=model_residual → 无归因数据时退回原行为
    residual_share = attribution.get("model_residual_share", 1.0)
    dominant = attribution.get("dominant", "model_residual")

    # 利润率系统性高估 / 低估
    pr = pred_vs_actual.get("profit_rate")
    if pr and pr["samples"] >= 5:
        if pr["bias"] < -0.05:
            if dominant == "input_drift":
                # 偏差主因是输入漂移 → 不要动评分权重/费率，否则就是修错地方
                npur = attribution.get("purchase_drift", 0)
                nret = attribution.get("return_drift", 0)
                nsell = attribution.get("sell_drift", 0)
                sugg.append(
                    f"利润率系统性高估 {abs(pr['bias']):.1%}，但归因显示主因是【输入漂移】"
                    f"(采购涨价 {npur} 例 / 退货升高 {nret} 例 / 平台改价 {nsell} 例)，非利润模型 — "
                    f"不要下调 profit 权重或动费率;应更新采购价取数源 / 重新议价 / 复核售价策略"
                )
            else:
                tail = "" if residual_share >= 0.99 else f"(其中约 {residual_share:.0%} 为模型残差)"
                sugg.append(
                    f"利润率系统性高估 {abs(pr['bias']):.1%}(预测 {pr['mean_predicted']:.1%} vs 实际 "
                    f"{pr['mean_actual']:.1%}){tail}。考虑下调评分公式里 profit 子分的权重,或在 "
                    f"ProfitCalculator 加 5% 安全系数"
                )
        elif pr["bias"] > 0.05:
            sugg.append(
                f"利润率系统性低估 {pr['bias']:.1%}(预测过保守),实际更乐观,公式可适度放宽"
            )
        if pr["mae"] > 0.1:
            sugg.append(
                f"利润率 MAE={pr['mae']:.1%} 偏高(>10%),预测精度不足,建议复核 ProfitCalculator "
                f"费率参数或采购价取数源"
            )

    # 退货率
    rr = pred_vs_actual.get("return_rate")
    if rr and rr["samples"] >= 5 and rr["bias"] > 0.05:
        sugg.append(
            f"实际退货率比类目均值高 {rr['bias']:.1%},说明类目均值不能代表 SKU 实际表现 — "
            f"评分公式建议加入退货率二级修正(如标题含'尺码'词加权)"
        )

    # 等级倒挂(A 级成功率低于 B 级)
    grade_order = ["A+", "A", "B", "C", "D"]
    indexed = {g["grade"]: g for g in grade_stats}
    for i in range(len(grade_order) - 1):
        higher, lower = grade_order[i], grade_order[i + 1]
        h, l = indexed.get(higher), indexed.get(lower)
        if h and l and h["count"] >= 3 and l["count"] >= 3:
            if h["success_rate"] < l["success_rate"] - 0.1:
                sugg.append(
                    f"等级倒挂: {higher} 级成功率 {h['success_rate']:.0%} 低于 "
                    f"{lower} 级 {l['success_rate']:.0%}(各 {h['count']}/{l['count']} 样本)— "
                    f"评分公式权重需重大调整"
                )

    if not sugg:
        sugg.append("当前样本范围内未发现显著系统性偏差。继续积累样本。")
    return sugg
