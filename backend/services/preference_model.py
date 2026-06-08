# -*- coding: utf-8 -*-
"""Lightweight preference model for operator accept/reject behavior.

This is intentionally small and dependency-free.  It turns `decision_event`
rows into a first-pass logistic regression model:

    P(accept | decision-time candidate features)

The model is advisory only.  It should be used for diagnostics/reranking after
enough decision data exists, never as an automatic rejection gate.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from services.decision_insights import NUMERIC_FEATURES

MODEL_VERSION = "preference_logreg_v1"
DEFAULT_MIN_SAMPLES = 50
DEFAULT_MIN_PER_CLASS = 10
MODEL_PATH = Path(__file__).resolve().parent.parent / "data" / "preference_model.json"


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        f = float(value)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _sigmoid(z: float) -> float:
    if z >= 0:
        ez = math.exp(-z)
        return 1.0 / (1.0 + ez)
    ez = math.exp(z)
    return ez / (1.0 + ez)


def _load_features(raw: str | None) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def build_dataset(
    db_path: str,
    *,
    feature_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Build a supervised dataset from decision_event.

    Labels:
      accept -> 1
      reject -> 0

    `defer` is deliberately ignored in v1 because it is neither a clean
    positive nor a clean negative label.
    """
    features = feature_names or list(NUMERIC_FEATURES)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT candidate_id, action, features_json FROM decision_event "
            "WHERE action IN ('accept','reject')"
        ).fetchall()
    finally:
        conn.close()

    samples: List[Dict[str, Any]] = []
    positives = negatives = 0
    for row in rows:
        label = 1 if row["action"] == "accept" else 0
        positives += label
        negatives += 1 - label
        feat = _load_features(row["features_json"])
        values = {name: _safe_float(feat.get(name)) for name in features}
        samples.append({
            "candidate_id": row["candidate_id"],
            "label": label,
            "features": values,
        })

    return {
        "ok": True,
        "feature_names": features,
        "samples": samples,
        "n_samples": len(samples),
        "n_positive": positives,
        "n_negative": negatives,
        "ignored_actions": "defer",
    }


def _fit_preprocessor(samples: List[Dict[str, Any]], feature_names: List[str]) -> Dict[str, Any]:
    means: Dict[str, float] = {}
    stds: Dict[str, float] = {}
    for name in feature_names:
        vals = [
            v for s in samples
            for v in [_safe_float((s.get("features") or {}).get(name))]
            if v is not None
        ]
        if not vals:
            means[name] = 0.0
            stds[name] = 1.0
            continue
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / max(1, len(vals) - 1)
        std = math.sqrt(var) if var > 1e-12 else 1.0
        means[name] = mean
        stds[name] = std
    return {"means": means, "stds": stds}


def _vectorize(
    features: Dict[str, Any],
    feature_names: List[str],
    preprocessor: Dict[str, Any],
) -> List[float]:
    means = preprocessor["means"]
    stds = preprocessor["stds"]
    vec = []
    for name in feature_names:
        val = _safe_float(features.get(name))
        if val is None:
            val = means.get(name, 0.0)
        vec.append((val - means.get(name, 0.0)) / (stds.get(name, 1.0) or 1.0))
    return vec


def _train_logreg(
    xs: List[List[float]],
    ys: List[int],
    *,
    epochs: int,
    lr: float,
    l2: float,
) -> Tuple[float, List[float], List[float]]:
    n = len(xs)
    d = len(xs[0]) if xs else 0
    bias = 0.0
    weights = [0.0] * d
    losses: List[float] = []

    for epoch in range(max(1, epochs)):
        grad_b = 0.0
        grad_w = [0.0] * d
        loss = 0.0
        for x, y in zip(xs, ys):
            z = bias + sum(w * xv for w, xv in zip(weights, x))
            p = min(max(_sigmoid(z), 1e-9), 1.0 - 1e-9)
            err = p - y
            grad_b += err
            for i, xv in enumerate(x):
                grad_w[i] += err * xv
            loss += -(y * math.log(p) + (1 - y) * math.log(1 - p))

        bias -= lr * grad_b / n
        for i in range(d):
            grad = grad_w[i] / n + l2 * weights[i]
            weights[i] -= lr * grad
        if epoch in (0, epochs - 1) or (epoch + 1) % 100 == 0:
            reg = 0.5 * l2 * sum(w * w for w in weights)
            losses.append(round(loss / n + reg, 6))
    return bias, weights, losses


def train_model(
    db_path: str,
    *,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    min_per_class: int = DEFAULT_MIN_PER_CLASS,
    epochs: int = 600,
    lr: float = 0.08,
    l2: float = 0.02,
    save: bool = False,
) -> Dict[str, Any]:
    """Train the v1 preference model, or return a safe disabled status."""
    ds = build_dataset(db_path)
    n, pos, neg = ds["n_samples"], ds["n_positive"], ds["n_negative"]
    if n < min_samples:
        return {
            "ok": True,
            "enabled": False,
            "reason": f"样本不足: {n}/{min_samples}",
            "dataset": {k: ds[k] for k in ("n_samples", "n_positive", "n_negative")},
            "next_step": "继续把 accept/reject 写入 decision_event",
        }
    if pos < min_per_class or neg < min_per_class:
        return {
            "ok": True,
            "enabled": False,
            "reason": f"正负样本不均衡: accept={pos}, reject={neg}, 每类至少 {min_per_class}",
            "dataset": {k: ds[k] for k in ("n_samples", "n_positive", "n_negative")},
            "next_step": "确保 accept 和 reject 都被稳定记录",
        }

    feature_names = ds["feature_names"]
    pre = _fit_preprocessor(ds["samples"], feature_names)
    xs = [_vectorize(s["features"], feature_names, pre) for s in ds["samples"]]
    ys = [int(s["label"]) for s in ds["samples"]]
    bias, weights, losses = _train_logreg(xs, ys, epochs=epochs, lr=lr, l2=l2)

    model = {
        "version": MODEL_VERSION,
        "enabled": True,
        "feature_names": feature_names,
        "preprocessor": pre,
        "bias": bias,
        "weights": weights,
        "training": {
            "n_samples": n,
            "n_positive": pos,
            "n_negative": neg,
            "epochs": epochs,
            "lr": lr,
            "l2": l2,
            "loss_trace": losses,
        },
    }
    out = {"ok": True, "enabled": True, "model": model, "top_weights": explain_model(model)}
    if save:
        save_model(model)
        out["saved_to"] = str(MODEL_PATH)
    return out


def save_model(model: Dict[str, Any], path: Path = MODEL_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")


def load_model(path: Path = MODEL_PATH) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def predict_accept_proba(features: Dict[str, Any], model: Dict[str, Any]) -> Dict[str, Any]:
    """Predict accept probability for one feature dict using a trained model."""
    if not model or not model.get("enabled"):
        return {"ok": False, "error": "preference_model_disabled"}
    names = model["feature_names"]
    x = _vectorize(features, names, model["preprocessor"])
    weights = model["weights"]
    z = model["bias"] + sum(w * xv for w, xv in zip(weights, x))
    p = _sigmoid(z)
    contrib = [
        {"feature": name, "value": _safe_float(features.get(name)),
         "weight": round(weights[i], 6), "contribution": round(weights[i] * x[i], 6)}
        for i, name in enumerate(names)
    ]
    contrib.sort(key=lambda r: abs(r["contribution"]), reverse=True)
    return {
        "ok": True,
        "p_accept": round(p, 6),
        "logit": round(z, 6),
        "top_contributions": contrib[:8],
    }


def explain_model(model: Dict[str, Any], limit: int = 10) -> Dict[str, Any]:
    if not model or not model.get("enabled"):
        return {"positive": [], "negative": []}
    rows = [
        {"feature": f, "weight": round(w, 6)}
        for f, w in zip(model["feature_names"], model["weights"])
    ]
    pos = sorted([r for r in rows if r["weight"] > 0], key=lambda r: -r["weight"])[:limit]
    neg = sorted([r for r in rows if r["weight"] < 0], key=lambda r: r["weight"])[:limit]
    return {"positive": pos, "negative": neg}


def status(db_path: str) -> Dict[str, Any]:
    ds = build_dataset(db_path)
    saved = load_model()
    ready = (
        ds["n_samples"] >= DEFAULT_MIN_SAMPLES
        and ds["n_positive"] >= DEFAULT_MIN_PER_CLASS
        and ds["n_negative"] >= DEFAULT_MIN_PER_CLASS
    )
    return {
        "ok": True,
        "ready_to_train": ready,
        "dataset": {k: ds[k] for k in ("n_samples", "n_positive", "n_negative")},
        "requirements": {
            "min_samples": DEFAULT_MIN_SAMPLES,
            "min_per_class": DEFAULT_MIN_PER_CLASS,
        },
        "saved_model": {
            "exists": saved is not None,
            "enabled": bool(saved and saved.get("enabled")),
            "version": saved.get("version") if saved else None,
            "training": saved.get("training") if saved else None,
        },
        "next_step": (
            "可以训练偏好模型" if ready else
            "继续积累 accept/reject 决策样本；模型会保持禁用"
        ),
    }


def predict_candidate(db_path: str, candidate_id: str) -> Dict[str, Any]:
    """Predict one candidate using the latest saved model."""
    model = load_model()
    if not model:
        return {"ok": False, "error": "preference_model_not_trained"}
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        from services.decision_insights import snapshot_features
        feat = snapshot_features(conn, candidate_id)
    finally:
        conn.close()
    if not feat:
        return {"ok": False, "error": f"候选不存在或无特征: {candidate_id}"}
    pred = predict_accept_proba(feat, model)
    pred["candidate_id"] = candidate_id
    pred["model_version"] = model.get("version")
    return pred

