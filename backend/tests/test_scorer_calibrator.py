# -*- coding: utf-8 -*-
"""scorer_calibrator 单元测试"""
from services.scorer_calibrator import (
    DEFAULT_WEIGHTS, MIN_SAMPLES, propose_calibration,
)


def _rec(total=20, profit_bias=None, return_bias=None,
         by_grade=None, profit_samples=10, return_samples=10):
    pva = {}
    if profit_bias is not None:
        pva["profit_rate"] = {
            "samples": profit_samples, "bias": profit_bias,
            "mae": abs(profit_bias) + 0.02,
            "mean_predicted": 0.30, "mean_actual": 0.30 + profit_bias,
        }
    if return_bias is not None:
        pva["return_rate"] = {
            "samples": return_samples, "bias": return_bias,
            "mae": abs(return_bias) + 0.01,
            "mean_predicted": 0.20, "mean_actual": 0.20 + return_bias,
        }
    return {
        "total_feedback": total,
        "by_outcome": {"success": total // 2, "fail": total // 4, "pending": total // 4},
        "predicted_vs_actual": pva,
        "by_grade": by_grade or [],
    }


def test_no_signal_returns_current_weights():
    out = propose_calibration(_rec(total=20))
    assert out["current"] == out["proposed"]
    assert out["applicable"] is False
    assert all(abs(d) < 1e-6 for d in out["deltas"].values())


def test_profit_overestimate_shifts_to_risk():
    out = propose_calibration(_rec(profit_bias=-0.08))
    assert out["deltas"]["profit"] < 0
    assert out["deltas"]["risk"] > 0
    assert out["applicable"] is True
    assert any("利润率系统性高估" in r for r in out["reasons"])


def test_profit_underestimate_shifts_to_profit():
    out = propose_calibration(_rec(profit_bias=0.10))
    assert out["deltas"]["profit"] > 0
    assert out["proposed"]["profit"] > DEFAULT_WEIGHTS["profit"]


def test_return_rate_bias_pushes_risk():
    out = propose_calibration(_rec(return_bias=0.08))
    assert out["deltas"]["risk"] > 0
    assert out["deltas"]["growth"] < 0


def test_grade_inversion_blocks_apply():
    grades = [
        {"grade": "A", "count": 5, "success_rate": 0.2},
        {"grade": "B", "count": 5, "success_rate": 0.6},
    ]
    out = propose_calibration(_rec(profit_bias=-0.08, by_grade=grades))
    assert out["applicable"] is False
    assert any("⚠️" in r for r in out["reasons"])


def test_below_min_samples_not_applicable():
    out = propose_calibration(_rec(total=MIN_SAMPLES - 1, profit_bias=-0.08))
    assert out["applicable"] is False


def test_max_step_capped():
    out = propose_calibration(_rec(profit_bias=-0.50))
    # 即使 bias 极大, 单次调整也不超过 MAX_STEP (0.03)
    assert abs(out["deltas"]["profit"]) <= 0.04   # 加上归一化误差余量


def test_weights_stay_in_bounds():
    out = propose_calibration(_rec(profit_bias=-0.30, return_bias=0.20))
    for k, v in out["proposed"].items():
        assert 0.05 <= v <= 0.40, f"{k}={v} 越界"


# ── 归因门控（防止把输入漂移误当模型错去调权） ──
def _attr(dominant, share, npur=0, nret=0):
    return {"model_residual_share": share, "dominant": dominant,
            "purchase_drift": npur, "return_drift": nret,
            "deviating": 5, "model_residual": round(share * 5)}


def test_input_drift_suppresses_weight_change():
    """利润高估但归因主因是输入漂移 → 不调 profit/risk 权重，只给可执行建议。"""
    rec = _rec(profit_bias=-0.08)
    rec["attribution"] = _attr("input_drift", 0.0, npur=5)
    out = propose_calibration(rec)
    assert abs(out["deltas"]["profit"]) < 1e-6
    assert abs(out["deltas"]["risk"]) < 1e-6
    assert out["applicable"] is False
    assert any("输入漂移" in r for r in out["reasons"])


def test_model_residual_full_adjusts_as_before():
    """残差占比 1.0（或无归因）→ 行为与原来一致。"""
    rec = _rec(profit_bias=-0.08)
    rec["attribution"] = _attr("model_residual", 1.0)
    out = propose_calibration(rec)
    assert out["deltas"]["profit"] < 0 and out["deltas"]["risk"] > 0


def test_mixed_scales_adjustment_by_residual_share():
    """残差占比 0.5 → 调整幅度约为满额的一半（只把残差部分归因给模型）。"""
    full = propose_calibration(_rec(profit_bias=-0.08))   # 无归因 → 满额
    rec = _rec(profit_bias=-0.08)
    rec["attribution"] = _attr("mixed", 0.5)
    half = propose_calibration(rec)
    assert abs(half["deltas"]["profit"]) < abs(full["deltas"]["profit"])
    assert half["deltas"]["profit"] < 0   # 仍有调整，只是更小
