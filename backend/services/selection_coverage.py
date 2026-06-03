# -*- coding: utf-8 -*-
"""选品数据"幸存者偏差"体检 + ML 就绪度门闸（描述统计，不训模型）。

为什么需要：学习闭环两端各自有人看，却没人把它们连起来——
  - decision_insights.insights() 只看 decision_event（全部决策，含拒绝负样本）
  - feedback_service.reconcile() 只看 candidate_feedback（只有上架/A级的市场结果）
缺了最关键的一问：**"我做了这么多决策，真正拿到市场反馈的占多少？反馈是不是全偏在
A级/成功？探索数据有没有 overlap？"** —— 这正是上 ML 前必须先量化的【幸存者偏差】。

客观前提（见项目讨论）：偏差是"偏"不是"少"，多攒不解决，合成数据也不解决；只能
（a）测量它，（b）榨干已有负信号(reject)，（c）靠探索持续采集 overlap。本模块做 (a)，
并把"四条腿"就绪度判给你看：样本量 / 等级多样性 / 成败多样性 / 探索 overlap。
四条腿全绿才谈得上从启发式换成学出来的模型，否则任何模型都在自欺欺人。
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional

from services.common import connect as _conn

# 上 ML 的最低反馈样本量（与 decision_insights 的描述统计门槛 20 对齐）
MIN_FEEDBACK_FOR_ML = 20
TOP_GRADES = {"A+", "A"}


def coverage_report(db_path: str) -> Dict[str, Any]:
    """从 DB 拉决策端 + 反馈端，做幸存者偏差体检。"""
    conn = _conn(db_path)
    try:
        decisions = [dict(r) for r in conn.execute(
            "SELECT action, is_exploration, propensity FROM decision_event"
        ).fetchall()]
        feedback = [dict(r) for r in conn.execute(
            "SELECT predicted_grade, outcome, actual_profit_rate FROM candidate_feedback"
        ).fetchall()]
    finally:
        conn.close()
    return _coverage_from_rows(decisions, feedback)


def _coverage_from_rows(
    decisions: List[Dict[str, Any]],
    feedback: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """纯函数版，便于单测。decisions←decision_event，feedback←candidate_feedback。"""
    # ── 决策端 ──
    by_action = Counter((d.get("action") or "?") for d in decisions)
    n_accept = by_action.get("accept", 0)
    n_reject = by_action.get("reject", 0)
    n_exploration = sum(1 for d in decisions if d.get("is_exploration"))
    has_overlap = n_exploration > 0

    # ── 反馈端 ──
    total_feedback = len(feedback)
    by_grade = Counter((f.get("predicted_grade") or "?").upper() for f in feedback)
    by_outcome = Counter((f.get("outcome") or "pending") for f in feedback)
    n_success = by_outcome.get("success", 0)
    n_fail = by_outcome.get("fail", 0)

    graded = [g for g in ((f.get("predicted_grade") or "").upper() for f in feedback) if g]
    n_top = sum(1 for g in graded if g in TOP_GRADES)
    top_grade_share = round(n_top / len(graded), 3) if graded else None
    has_non_top = any(g not in TOP_GRADES for g in graded)

    # 上架候选拿到反馈的粗覆盖率（accept ≈ 进入上架/试销的候选）
    coverage_vs_accept = round(total_feedback / n_accept, 3) if n_accept else None

    # ── ML 就绪度四条腿 ──
    checks = [
        {
            "leg": "sample_size",
            "ok": total_feedback >= MIN_FEEDBACK_FOR_ML,
            "detail": f"反馈样本 {total_feedback}/{MIN_FEEDBACK_FOR_ML}",
            "fix": "继续积累反馈；样本不足时任何模型都会过拟合",
        },
        {
            "leg": "grade_diversity",
            "ok": has_non_top,
            "detail": (
                f"反馈仅覆盖 A 级（{top_grade_share:.0%} 为 A/A+）→ 典型幸存者偏差"
                if graded and not has_non_top
                else ("等级有分布" if has_non_top else "无带等级的反馈")
            ),
            "fix": "录入非 A 级（B/C 级）候选的真实结果，模型才知道'坏选品'长什么样",
        },
        {
            "leg": "outcome_diversity",
            "ok": n_success > 0 and n_fail > 0,
            "detail": f"成功 {n_success} / 失败 {n_fail}"
                      + ("（缺失败负样本）" if n_fail == 0 else ""),
            "fix": "失败案例也要录入；只喂成功 = 没有负 label，学不出判别边界",
        },
        {
            "leg": "exploration_overlap",
            "ok": has_overlap,
            "detail": f"探索样本 {n_exploration} 条"
                      + ("（无 overlap，OPE 反事实估计失效）" if not has_overlap else ""),
            "fix": "探索已接 daily_pipeline Stage3.5，持续跑即可；需候选池>k 才真探索",
        },
    ]
    ready = all(c["ok"] for c in checks)
    blocking = [{"leg": c["leg"], "detail": c["detail"], "fix": c["fix"]}
                for c in checks if not c["ok"]]

    if ready:
        verdict = "四条腿全绿：数据无偏且够量，可尝试从启发式换成学出来的模型。"
    else:
        verdict = (
            f"未就绪（{len(blocking)}/4 条腿不达标）。幸存者偏差/数据缺口未解前，"
            f"维持启发式更可靠——硬上模型只会自信地给错结论。"
        )

    return {
        "total_decisions": len(decisions),
        "by_action": dict(by_action),
        "feedback": {
            "total": total_feedback,
            "by_grade": dict(by_grade),
            "by_outcome": dict(by_outcome),
            "coverage_vs_accept": coverage_vs_accept,
        },
        "survivor_bias": {
            "top_grade_share": top_grade_share,
            "has_non_top_grade": has_non_top,
            "success_only": n_success > 0 and n_fail == 0,
            "unused_reject_negatives": n_reject,   # 已有但未进市场反馈端的负信号
        },
        "exploration": {"n_exploration": n_exploration, "has_overlap": has_overlap},
        "ml_readiness": {"ready": ready, "checks": checks, "blocking": blocking},
        "verdict": verdict,
    }
