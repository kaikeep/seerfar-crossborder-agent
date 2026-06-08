# -*- coding: utf-8 -*-
"""Off-policy evaluation helpers for the selection pipeline.

The v1 implementation is intentionally conservative:
  - it reports whether usable logged data exists;
  - it computes IPS/SNIPS only for rows with a valid logged propensity;
  - it warns loudly when effective sample size is low or weights explode.

This is an evaluation scaffold, not an automatic rollout decision engine.
"""
from __future__ import annotations

import json
import math
import sqlite3
from typing import Any, Dict, Iterable, List, Optional

from services import preference_model

DEFAULT_MIN_SAMPLES = 30
DEFAULT_CLIP_WEIGHT = 20.0


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        f = float(value)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _decision_reward(action: str) -> Optional[float]:
    return {"accept": 1.0, "defer": 0.3, "reject": 0.0}.get(action)


def _feedback_reward(row: sqlite3.Row) -> Optional[float]:
    # Prefer normalized business outcome. Fall back to clipped profit rate.
    outcome = row["outcome"]
    if outcome == "success":
        return 1.0
    if outcome == "fail":
        return 0.0
    apr = _safe_float(row["actual_profit_rate"])
    if apr is not None:
        return max(0.0, min(1.0, 0.5 + apr))
    return None


def _target_prob_logged(propensity: float, features: Dict[str, Any]) -> float:
    return propensity


def _target_prob_score_rule(propensity: float, features: Dict[str, Any]) -> float:
    """A deterministic proxy target policy based on final_score.

    This is only a simple comparison baseline.  It is not a production ranking
    policy; it lets OPE report whether propensity-weighted evaluation is
    mechanically possible before a trained preference model exists.
    """
    score = _safe_float(features.get("final_score") or features.get("opportunity_score"))
    if score is None:
        return 0.0
    if score >= 80:
        return 1.0
    if score >= 65:
        return 0.6
    if score >= 50:
        return 0.25
    return 0.05


def _target_prob_preference_model(
    model: Optional[Dict[str, Any]],
    features: Dict[str, Any],
) -> Optional[float]:
    if not model:
        return None
    pred = preference_model.predict_accept_proba(features, model)
    if not pred.get("ok"):
        return None
    return float(pred["p_accept"])


def build_ope_dataset(
    db_path: str,
    *,
    reward_source: str = "decision",
    target_policy: str = "logged",
) -> Dict[str, Any]:
    """Build item-level OPE rows.

    reward_source:
      decision -> reward from decision_event.action
      feedback -> reward from candidate_feedback joined by candidate_id

    target_policy:
      logged -> sanity check policy, target_prob == logged propensity
      score_rule -> simple final_score based proxy policy
      preference_model -> saved preference model p_accept proxy
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        if reward_source == "feedback":
            rows = conn.execute(
                """
                SELECT d.candidate_id, d.action, d.propensity, d.features_json,
                       f.outcome, f.actual_profit_rate
                FROM decision_event d
                JOIN candidate_feedback f ON f.candidate_id=d.candidate_id
                WHERE d.propensity IS NOT NULL
                """
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT candidate_id, action, propensity, features_json "
                "FROM decision_event WHERE propensity IS NOT NULL"
            ).fetchall()
    finally:
        conn.close()

    model = preference_model.load_model() if target_policy == "preference_model" else None
    out_rows: List[Dict[str, Any]] = []
    skipped = {"missing_reward": 0, "bad_propensity": 0, "missing_target_prob": 0}
    for row in rows:
        p0 = _safe_float(row["propensity"])
        if p0 is None or p0 <= 0:
            skipped["bad_propensity"] += 1
            continue
        features = {}
        if row["features_json"]:
            try:
                loaded = json.loads(row["features_json"])
                features = loaded if isinstance(loaded, dict) else {}
            except (json.JSONDecodeError, TypeError):
                features = {}

        reward = _feedback_reward(row) if reward_source == "feedback" else _decision_reward(row["action"])
        if reward is None:
            skipped["missing_reward"] += 1
            continue

        if target_policy == "logged":
            p1 = _target_prob_logged(p0, features)
        elif target_policy == "score_rule":
            p1 = _target_prob_score_rule(p0, features)
        elif target_policy == "preference_model":
            p1 = _target_prob_preference_model(model, features)
        else:
            return {"ok": False, "error": f"unknown_target_policy:{target_policy}"}
        if p1 is None:
            skipped["missing_target_prob"] += 1
            continue
        p1 = max(0.0, min(1.0, float(p1)))
        out_rows.append({
            "candidate_id": row["candidate_id"],
            "reward": reward,
            "logged_propensity": p0,
            "target_probability": p1,
            "action": row["action"],
        })

    return {
        "ok": True,
        "reward_source": reward_source,
        "target_policy": target_policy,
        "rows": out_rows,
        "n_rows": len(out_rows),
        "skipped": skipped,
        "preference_model_loaded": model is not None if target_policy == "preference_model" else None,
    }


def evaluate_rows(
    rows: List[Dict[str, Any]],
    *,
    clip_weight: float = DEFAULT_CLIP_WEIGHT,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> Dict[str, Any]:
    """Compute IPS/SNIPS and reliability diagnostics."""
    if not rows:
        return {
            "ok": True,
            "evaluable": False,
            "reason": "没有带 propensity 和 reward 的日志样本",
            "n": 0,
            "warnings": ["no_ope_rows"],
        }

    weighted_reward = 0.0
    sum_weight = 0.0
    sum_weight_sq = 0.0
    rewards = []
    weights = []
    clipped = 0
    for row in rows:
        p0 = max(float(row["logged_propensity"]), 1e-9)
        p1 = max(0.0, min(1.0, float(row["target_probability"])))
        w_raw = p1 / p0
        w = min(w_raw, clip_weight)
        if w < w_raw:
            clipped += 1
        r = float(row["reward"])
        weighted_reward += w * r
        sum_weight += w
        sum_weight_sq += w * w
        rewards.append(r)
        weights.append(w)

    n = len(rows)
    ips = weighted_reward / n
    snips = weighted_reward / sum_weight if sum_weight > 0 else None
    ess = (sum_weight * sum_weight / sum_weight_sq) if sum_weight_sq > 0 else 0.0
    logged_value = sum(rewards) / n

    warnings = []
    if n < min_samples:
        warnings.append(f"sample_size_low:{n}/{min_samples}")
    if ess < max(5, 0.3 * n):
        warnings.append(f"effective_sample_size_low:{ess:.2f}/{n}")
    if max(weights) >= clip_weight:
        warnings.append(f"weight_clipped_at:{clip_weight}")
    if max(weights) > 10:
        warnings.append("high_variance_weights")

    return {
        "ok": True,
        "evaluable": not warnings or n >= 1,
        "n": n,
        "logged_value": round(logged_value, 6),
        "ips": round(ips, 6),
        "snips": round(snips, 6) if snips is not None else None,
        "effective_sample_size": round(ess, 3),
        "sum_weight": round(sum_weight, 6),
        "max_weight": round(max(weights), 6),
        "mean_weight": round(sum_weight / n, 6),
        "clipped_rows": clipped,
        "warnings": warnings,
        "interpretation": (
            "仅作离线诊断；样本量、overlap、reward 质量达标前不要据此上线策略"
            if warnings else "OPE 诊断可读，但仍建议人工复核后再放量"
        ),
    }


def report(
    db_path: str,
    *,
    reward_source: str = "decision",
    target_policy: str = "logged",
    clip_weight: float = DEFAULT_CLIP_WEIGHT,
) -> Dict[str, Any]:
    ds = build_ope_dataset(db_path, reward_source=reward_source, target_policy=target_policy)
    if not ds.get("ok"):
        return ds
    ev = evaluate_rows(ds["rows"], clip_weight=clip_weight)
    return {
        "ok": True,
        "reward_source": reward_source,
        "target_policy": target_policy,
        "dataset": {
            "n_rows": ds["n_rows"],
            "skipped": ds["skipped"],
            "preference_model_loaded": ds.get("preference_model_loaded"),
        },
        "evaluation": ev,
        "next_step": (
            "先让 /api/selection/slate + /api/candidates/{id}/decision 形成带 propensity 的日志"
            if ds["n_rows"] == 0 else
            "继续增加 exploration overlap 和真实 feedback，再比较新策略"
        ),
    }

