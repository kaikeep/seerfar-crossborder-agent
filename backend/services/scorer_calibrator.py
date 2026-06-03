# -*- coding: utf-8 -*-
"""scorer 权重校准提案器

输入: feedback_service.reconcile() 的输出
输出: {"current": {...}, "proposed": {...}, "deltas": {...}, "reasons": [...], "applicable": bool}

设计:
  - 只推荐, 不直接改 CategoryScorer 类常量
  - 调整步长保守 (单次最多 ±0.03), 防止小样本过拟合
  - 最少 10 条反馈才认为"可应用"; 否则 applicable=False (只显示)
  - 校准信号:
      profit bias 正  → 实际比预测乐观  → 增加 profit 权重 (倾向更看重利润)
      profit bias 负  → 系统性高估利润  → 减少 profit 权重 + 增加 risk 权重
      return bias 正  → 实际退货高于类目均值 → 增加 risk 权重
      A 级成功率倒挂  → 整体权重失调  → 触发"重大调整"提示但不动数字
"""
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


# 当前 CategoryScorer 的默认权重 (与 category_scorer.py 保持一致)
DEFAULT_WEIGHTS = {
    "growth": 0.30,
    "competition": 0.25,
    "profit": 0.20,
    "logistics": 0.15,
    "risk": 0.10,
}

MIN_SAMPLES = 10           # 最少多少条反馈才认为可应用
MAX_STEP = 0.03            # 单次最多调整幅度
WEIGHT_FLOOR = 0.05        # 单项权重下限
WEIGHT_CEIL = 0.40         # 单项权重上限


def propose_calibration(
    reconcile: Dict[str, Any],
    current: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """根据对账输出推荐新权重。
    返回结构:
      {
        "current": {growth, competition, profit, logistics, risk},
        "proposed": {...},
        "deltas":  {profit: -0.02, risk: +0.02, ...},
        "reasons": ["利润率系统性高估 6%, profit 权重 -0.02 / risk +0.02", ...],
        "applicable": True/False,
        "samples": N,
      }
    """
    cur = dict(current or DEFAULT_WEIGHTS)
    samples = reconcile.get("total_feedback", 0) or 0
    reasons: List[str] = []
    deltas: Dict[str, float] = {k: 0.0 for k in cur}

    pva = reconcile.get("predicted_vs_actual") or {}
    pr = pva.get("profit_rate") or {}
    rr = pva.get("return_rate") or {}

    # 信号 1: 利润率 bias（归因门控：只把"模型残差"那部分偏差转成调权，
    #         避免把采购涨价/退货升高这类输入漂移误当模型错而错调权重）
    attribution = reconcile.get("attribution") or {}
    # 缺省 1.0 / model_residual → 无归因数据时退回原行为（保持老调用方/测试不变）
    residual_share = attribution.get("model_residual_share", 1.0)
    dominant = attribution.get("dominant", "model_residual")
    if pr.get("samples", 0) >= 5:
        bias = pr.get("bias", 0.0) or 0.0
        if bias < -0.05:
            if dominant == "input_drift":
                # 偏差主因是输入漂移 → 不动评分权重，给出可执行的真实方向
                npur = attribution.get("purchase_drift", 0)
                nret = attribution.get("return_drift", 0)
                nsell = attribution.get("sell_drift", 0)
                reasons.append(
                    f"利润率高估 {abs(bias):.1%} 经归因主要由输入漂移解释"
                    f"(采购涨价 {npur} 例 / 退货升高 {nret} 例 / 平台改价 {nsell} 例)，非评分权重问题 → "
                    f"不自动调 profit/risk 权重，建议更新采购取数 / 重新议价 / 复核售价策略"
                )
            else:
                # 系统性高估 → profit 权重 -, risk 权重 +；只按残差占比缩放调整幅度
                step = min(MAX_STEP, abs(bias) * 0.3) * residual_share
                if step >= 0.005:
                    deltas["profit"] -= step
                    deltas["risk"] += step
                    note = "" if residual_share >= 0.99 else f"(残差占比 {residual_share:.0%})"
                    reasons.append(
                        f"利润率系统性高估 {abs(bias):.1%} (n={pr['samples']}){note} → "
                        f"profit 权重 -{step:.2f} / risk +{step:.2f}"
                    )
        elif bias > 0.05:
            step = min(MAX_STEP, bias * 0.3)
            deltas["profit"] += step
            deltas["growth"] -= step / 2
            deltas["competition"] -= step / 2
            reasons.append(
                f"利润率系统性低估 {bias:.1%} (n={pr['samples']}) → "
                f"profit +{step:.2f} (从 growth/competition 各让 {step/2:.2f})"
            )

    # 信号 2: 退货率 bias
    if rr.get("samples", 0) >= 5:
        bias = rr.get("bias", 0.0) or 0.0
        if bias > 0.05:
            step = min(MAX_STEP, bias * 0.3)
            deltas["risk"] += step
            deltas["growth"] -= step
            reasons.append(
                f"退货率比类目均值高 {bias:.1%} (n={rr['samples']}) → "
                f"risk +{step:.2f} (从 growth 抽)"
            )

    # 信号 3: 等级倒挂 → 不调权重, 给警告
    grade_warn = False
    by_grade = {g["grade"]: g for g in (reconcile.get("by_grade") or [])}
    for higher, lower in [("A+", "A"), ("A", "B"), ("B", "C")]:
        h, l = by_grade.get(higher), by_grade.get(lower)
        if (h and l and h.get("count", 0) >= 3 and l.get("count", 0) >= 3
                and h.get("success_rate", 0) < l.get("success_rate", 0) - 0.1):
            grade_warn = True
            reasons.append(
                f"⚠️ {higher} 级成功率 {h['success_rate']:.0%} 低于 "
                f"{lower} 级 {l['success_rate']:.0%} — 权重需人工复审, 自动调整暂停"
            )
            break

    # 算 proposed
    proposed = {k: cur[k] + deltas[k] for k in cur}

    # 强制非负 + 上下限
    for k in proposed:
        proposed[k] = max(WEIGHT_FLOOR, min(WEIGHT_CEIL, proposed[k]))

    # 归一化, 让 growth+competition+profit+logistics 总和保持 0.90 (留 0.10 给 risk 减项)
    pos_keys = ["growth", "competition", "profit", "logistics"]
    pos_sum = sum(proposed[k] for k in pos_keys)
    target = sum(cur[k] for k in pos_keys)   # 保持原总和
    if pos_sum > 0 and abs(pos_sum - target) > 1e-6:
        scale = target / pos_sum
        for k in pos_keys:
            proposed[k] = round(proposed[k] * scale, 4)

    # 四舍五入到 0.01
    proposed = {k: round(v, 3) for k, v in proposed.items()}
    deltas = {k: round(proposed[k] - cur[k], 3) for k in cur}

    applicable = (
        samples >= MIN_SAMPLES
        and any(abs(d) >= 0.005 for d in deltas.values())
        and not grade_warn
    )

    if not reasons:
        reasons.append("当前对账未发现需要调权的信号, 保持现状")

    return {
        "current": {k: round(v, 3) for k, v in cur.items()},
        "proposed": proposed,
        "deltas": deltas,
        "reasons": reasons,
        "applicable": applicable,
        "samples": samples,
        "min_samples_required": MIN_SAMPLES,
    }


# ════════════════════════════════════════════════════════════════
# 生效权重的读 / 应用 / 回滚（"最后一厘米"：让提案真正落地）
# ════════════════════════════════════════════════════════════════
# 存 data/scorer_weights.json（与 fx_cache.json 同目录，运行时生成）。
# 文件不存在 → CategoryScorer 用硬编码默认 → 评分行为与校准前完全一致。
WEIGHTS_PATH = Path(__file__).resolve().parent.parent / "data" / "scorer_weights.json"


def load_active_weights() -> Dict[str, float]:
    """读当前生效的评分权重。文件不存在/损坏 → 返回 DEFAULT_WEIGHTS（行为不变）。
    由 CategoryScorer.__init__ 调用以覆盖默认权重。"""
    try:
        if WEIGHTS_PATH.exists():
            data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
            w = data.get("weights") or {}
            return {k: float(w.get(k, DEFAULT_WEIGHTS[k])) for k in DEFAULT_WEIGHTS}
    except Exception:
        pass
    return dict(DEFAULT_WEIGHTS)


def apply_calibration(
    reconcile: Dict[str, Any],
    applied_by: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """把校准提案应用为生效权重（人工审核后调用，这就是"最后一厘米"）。

    - 默认仅当 proposal.applicable=True 才写（样本≥MIN_SAMPLES、有显著调整、无等级倒挂）；
      force=True 可越过给人工强制（明知样本有偏但仍要手动调的场景）。
    - 落 WEIGHTS_PATH，保留 history 便于审计/回滚。
    返回 {ok, applied, weights, deltas, proposal, reason}。
    """
    current = load_active_weights()
    proposal = propose_calibration(reconcile, current=current)

    if not proposal["applicable"] and not force:
        first = proposal["reasons"][0] if proposal["reasons"] else ""
        return {"ok": True, "applied": False, "proposal": proposal,
                "reason": f"提案不可自动应用（{first}；samples={proposal['samples']}/{MIN_SAMPLES}）。"
                          f"确认无误可 force 强制。"}

    new_weights = proposal["proposed"]
    now = datetime.now().isoformat(timespec="seconds")

    existing: Dict[str, Any] = {}
    try:
        if WEIGHTS_PATH.exists():
            existing = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
    except Exception:
        existing = {}
    history = existing.get("history") or []
    history.append({
        "applied_at": now, "from": current, "to": new_weights,
        "deltas": proposal["deltas"], "samples": proposal["samples"],
        "reasons": proposal["reasons"], "applied_by": applied_by or "system",
        "forced": bool(force and not proposal["applicable"]),
    })

    payload = {
        "weights": new_weights, "updated_at": now, "source": "calibration",
        "samples": proposal["samples"], "applied_by": applied_by or "system",
        "history": history[-50:],
    }
    WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEIGHTS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {"ok": True, "applied": True, "weights": new_weights,
            "deltas": proposal["deltas"], "proposal": proposal,
            "reason": "已应用并记录历史（下次 recalculate 生效）"}


def reset_weights() -> Dict[str, Any]:
    """回滚：删生效权重文件 → CategoryScorer 回到硬编码默认。"""
    try:
        if WEIGHTS_PATH.exists():
            WEIGHTS_PATH.unlink()
        return {"ok": True, "weights": dict(DEFAULT_WEIGHTS), "reason": "已重置为默认权重"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
