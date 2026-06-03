# -*- coding: utf-8 -*-
"""candidate_feedback 服务单元测试。

reconcile_from_rows 是纯函数,无 DB 依赖,主要测它。
record_feedback / list_feedback 涉及 DB,放集成测试或这里用 in-memory sqlite。
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sqlite3
import pytest

from services.feedback_service import (
    reconcile_from_rows, _calibration_suggestions, attribute_profit_deviation,
)


def _overestimate(purchase_drift=False, return_drift=False, sell_drift=False):
    """造一条利润被高估的反馈（err=-0.10），可选叠加采购/退货/售价输入漂移。"""
    row = {"predicted_profit_rate": 0.40, "actual_profit_rate": 0.30, "outcome": "success"}
    if purchase_drift:
        row["predicted_purchase_cny"] = 25.0
        row["actual_purchase_cny"] = 30.0     # +20% 涨价 → 压利润，能解释高估
    if return_drift:
        row["predicted_return_rate"] = 0.10
        row["actual_return_rate"] = 0.18       # +8pp 退货升高 → 压利润
    if sell_drift:
        row["predicted_sell_rub"] = 1290.0
        row["actual_sell_rub"] = 1050.0        # 被平台压价 ~19% → 压利润
    return row


def test_rub_to_cny_falls_back_when_fx_unavailable(monkeypatch):
    """汇率服务异常时，_rub_to_cny 回退兜底值，不让录入崩。"""
    import services.exchange_rate as EX
    from services.feedback_service import _rub_to_cny, _FX_FALLBACK

    def _boom(force_refresh=False):
        raise RuntimeError("fx down")
    monkeypatch.setattr(EX, "get_rate", _boom)
    assert _rub_to_cny() == _FX_FALLBACK


# ──────────────────────────────────────────────
# 利润偏差归因（防止"修错地方"）
# ──────────────────────────────────────────────
class TestAttributeProfitDeviation:
    def test_pure_input_drift(self):
        attr = attribute_profit_deviation([_overestimate(purchase_drift=True) for _ in range(5)])
        assert attr["deviating"] == 5
        assert attr["purchase_drift"] == 5
        assert attr["model_residual"] == 0
        assert attr["model_residual_share"] == 0.0
        assert attr["dominant"] == "input_drift"

    def test_pure_model_residual(self):
        # 利润高估但输入没漂移 → 无法解释 → 全算模型残差
        attr = attribute_profit_deviation([_overestimate() for _ in range(5)])
        assert attr["model_residual"] == 5
        assert attr["model_residual_share"] == 1.0
        assert attr["dominant"] == "model_residual"

    def test_return_drift_explains(self):
        attr = attribute_profit_deviation([_overestimate(return_drift=True) for _ in range(4)])
        assert attr["return_drift"] == 4
        assert attr["dominant"] == "input_drift"

    def test_sell_drift_explains(self):
        """平台压价 → 利润高估由售价漂移解释，不是模型（补上 #3 之前缺的一环）。"""
        attr = attribute_profit_deviation([_overestimate(sell_drift=True) for _ in range(4)])
        assert attr["sell_drift"] == 4
        assert attr["model_residual"] == 0
        assert attr["dominant"] == "input_drift"

    def test_accurate_when_small_error(self):
        rows = [{"predicted_profit_rate": 0.30, "actual_profit_rate": 0.29} for _ in range(5)]
        attr = attribute_profit_deviation(rows)
        assert attr["deviating"] == 0 and attr["accurate"] == 5
        assert attr["dominant"] == "accurate"

    def test_mixed(self):
        rows = [_overestimate(purchase_drift=True) for _ in range(2)] + \
               [_overestimate() for _ in range(2)]
        attr = attribute_profit_deviation(rows)
        assert attr["model_residual_share"] == 0.5
        assert attr["dominant"] == "mixed"


class TestAttributionAwareSuggestions:
    def test_input_drift_blocks_model_advice(self):
        """输入漂移主导 → 建议指向采购/退货，绝不建议动费率/profit 权重。"""
        rows = [_overestimate(purchase_drift=True) for _ in range(5)]
        r = reconcile_from_rows(rows)
        assert r["attribution"]["dominant"] == "input_drift"
        sugg = " ".join(r["calibration_suggestions"])
        assert "输入漂移" in sugg and "采购" in sugg
        assert "安全系数" not in sugg          # 不再误导去动利润模型

    def test_model_residual_keeps_model_advice(self):
        """无输入漂移可解释 → 维持原有"动利润模型"的建议。"""
        rows = [_overestimate() for _ in range(5)]
        r = reconcile_from_rows(rows)
        assert r["attribution"]["dominant"] == "model_residual"
        sugg = " ".join(r["calibration_suggestions"])
        assert "高估" in sugg and "安全系数" in sugg


# ──────────────────────────────────────────────
# reconcile_from_rows 纯函数测试
# ──────────────────────────────────────────────
class TestReconcileFromRows:
    def test_empty_feedback(self):
        r = reconcile_from_rows([])
        assert r["total_feedback"] == 0
        assert "尚无反馈数据" in r["message"]

    def test_single_complete_feedback(self):
        rows = [{
            "candidate_id": "c1",
            "predicted_grade": "A",
            "predicted_profit_rate": 0.35,
            "actual_profit_rate": 0.30,
            "predicted_return_rate": 0.10,
            "actual_return_rate": 0.12,
            "predicted_purchase_cny": 25.0,
            "actual_purchase_cny": 28.0,
            "outcome": "success",
        }]
        r = reconcile_from_rows(rows)
        assert r["total_feedback"] == 1
        assert r["by_outcome"]["success"] == 1
        # 单点不出 MAE 报警,但应有数据
        pr = r["predicted_vs_actual"]["profit_rate"]
        assert pr["samples"] == 1
        assert pr["mean_predicted"] == 0.35
        assert pr["mean_actual"] == 0.30
        assert pr["bias"] == pytest.approx(-0.05, abs=1e-6)
        assert pr["mae"] == pytest.approx(0.05, abs=1e-6)

    def test_systematic_overestimate_triggers_suggestion(self):
        """5 条样本,利润率系统性高估 8% → 应触发建议"""
        rows = [
            {
                "predicted_grade": "A",
                "predicted_profit_rate": 0.40,
                "actual_profit_rate": 0.32,   # diff -0.08
                "outcome": "success",
            } for _ in range(5)
        ]
        r = reconcile_from_rows(rows)
        sugg = " ".join(r["calibration_suggestions"])
        assert "高估" in sugg
        assert "profit" in sugg.lower() or "利润率" in sugg

    def test_grade_inversion_detected(self):
        """A 级成功率 < B 级 → 等级倒挂建议"""
        rows = [
            {"predicted_grade": "A", "outcome": "fail"} for _ in range(3)
        ] + [
            {"predicted_grade": "B", "outcome": "success"} for _ in range(3)
        ]
        r = reconcile_from_rows(rows)
        sugg = " ".join(r["calibration_suggestions"])
        assert "倒挂" in sugg

    def test_outcome_distribution(self):
        rows = [
            {"outcome": "success"}, {"outcome": "success"},
            {"outcome": "fail"}, {"outcome": "pending"},
        ]
        r = reconcile_from_rows(rows)
        assert r["by_outcome"] == {"success": 2, "fail": 1, "pending": 1}

    def test_no_obvious_issues_returns_neutral_suggestion(self):
        """单点 + 偏差小 → 不报警"""
        rows = [{
            "predicted_grade": "A",
            "predicted_profit_rate": 0.30,
            "actual_profit_rate": 0.29,    # diff -0.01,小
            "outcome": "success",
        }]
        r = reconcile_from_rows(rows)
        sugg = " ".join(r["calibration_suggestions"])
        assert "未发现显著" in sugg or "继续积累" in sugg

    def test_by_grade_groups(self):
        rows = [
            {"predicted_grade": "A+", "outcome": "success", "actual_profit_rate": 0.40},
            {"predicted_grade": "A+", "outcome": "fail",    "actual_profit_rate": 0.15},
            {"predicted_grade": "A",  "outcome": "success", "actual_profit_rate": 0.28},
        ]
        r = reconcile_from_rows(rows)
        by = {g["grade"]: g for g in r["by_grade"]}
        assert by["A+"]["count"] == 2
        assert by["A+"]["success_count"] == 1
        assert by["A+"]["success_rate"] == 0.5
        assert by["A+"]["mean_actual_profit_rate"] == pytest.approx(0.275, abs=1e-4)
        assert by["A"]["count"] == 1

    def test_missing_fields_dont_crash(self):
        """字段缺失不应崩溃,统计跳过该样本"""
        rows = [
            {"outcome": "success"},  # 啥都没
            {"predicted_grade": "A", "outcome": "success"},
            {"predicted_profit_rate": 0.30, "actual_profit_rate": 0.28, "outcome": "success"},
        ]
        r = reconcile_from_rows(rows)
        assert r["total_feedback"] == 3
        # profit_rate 只有 1 个完整 pair
        assert r["predicted_vs_actual"]["profit_rate"]["samples"] == 1


# ──────────────────────────────────────────────
# 启发式建议单独测
# ──────────────────────────────────────────────
class TestCalibrationSuggestions:
    def test_high_mae_triggers_warning(self):
        pr = {"profit_rate": {"samples": 10, "bias": 0.01, "mae": 0.15,
                              "mean_predicted": 0.30, "mean_actual": 0.31}}
        sugg = _calibration_suggestions(pr, [])
        assert any("MAE" in s and "10%" in s for s in sugg)

    def test_small_sample_no_warning(self):
        """样本 <5 不应触发偏差/MAE 警告"""
        pr = {"profit_rate": {"samples": 3, "bias": -0.10, "mae": 0.20,
                              "mean_predicted": 0.40, "mean_actual": 0.30}}
        sugg = _calibration_suggestions(pr, [])
        # 不应出现高估/MAE 报警
        joined = " ".join(sugg)
        assert "MAE" not in joined
        assert "高估" not in joined

    def test_no_data_neutral_message(self):
        sugg = _calibration_suggestions({}, [])
        assert any("未发现显著" in s or "继续积累" in s for s in sugg)


# ──────────────────────────────────────────────
# DB 集成测试: in-memory sqlite
# ──────────────────────────────────────────────
@pytest.fixture
def tmp_db(tmp_path):
    """建一个临时 SQLite 库,只装运营反馈相关表 + 必要依赖表。"""
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE product_candidate (
            candidate_id TEXT PRIMARY KEY,
            opportunity_score REAL,
            final_score REAL,
            category_id TEXT,
            extra_json TEXT
        );
        CREATE TABLE supplier_candidate (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            candidate_id TEXT,
            task_id TEXT,
            rank_no INTEGER,
            final_score REAL,
            purchase_price_cny REAL,
            estimated_profit_rate REAL
        );
        CREATE TABLE sourcing_task (
            task_id TEXT PRIMARY KEY,
            candidate_id TEXT
        );
        CREATE TABLE category_daily (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id TEXT,
            snapshot_date TEXT,
            return_rate REAL
        );
        CREATE TABLE candidate_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            candidate_id TEXT NOT NULL,
            predicted_score REAL,
            predicted_grade TEXT,
            predicted_purchase_cny REAL,
            predicted_sell_rub REAL,
            predicted_profit_rate REAL,
            predicted_return_rate REAL,
            actual_purchase_cny REAL,
            actual_sell_rub REAL,
            actual_units_sold INTEGER,
            actual_revenue_rub REAL,
            actual_return_rate REAL,
            actual_profit_cny REAL,
            actual_profit_rate REAL,
            trial_started_at TEXT,
            trial_period_days INTEGER,
            outcome TEXT DEFAULT 'pending',
            notes TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, opportunity_score, category_id, extra_json) "
        "VALUES (?, ?, ?, ?)",
        ("c_test_1", 88.0, "cat_001", '{"opportunity_level":"A+"}'),
    )
    conn.execute(
        "INSERT INTO supplier_candidate (candidate_id, rank_no, purchase_price_cny, estimated_profit_rate) "
        "VALUES (?, ?, ?, ?)",
        ("c_test_1", 1, 25.0, 0.35),
    )
    conn.execute(
        "INSERT INTO category_daily (category_id, snapshot_date, return_rate) VALUES (?, ?, ?)",
        ("cat_001", "2026-05-22", 0.12),
    )
    conn.commit()
    conn.close()
    return str(db_path)


class TestRecordFeedback:
    def test_record_creates_row_and_captures_snapshot(self, tmp_db):
        from services.feedback_service import record_feedback, list_feedback
        r = record_feedback(
            db_path=tmp_db,
            candidate_id="c_test_1",
            actual={"actual_purchase_cny": 27.0, "actual_units_sold": 50,
                    "actual_profit_rate": 0.30},
            outcome="success",
            notes="第一次打样",
        )
        assert r["ok"] is True
        assert r["snapshot"]["predicted_score"] == 88.0
        assert r["snapshot"]["predicted_grade"] == "A+"
        assert r["snapshot"]["predicted_purchase_cny"] == 25.0
        assert r["snapshot"]["predicted_profit_rate"] == 0.35
        assert r["snapshot"]["predicted_return_rate"] == 0.12

        rows = list_feedback(tmp_db, candidate_id="c_test_1")
        assert len(rows) == 1
        assert rows[0]["actual_purchase_cny"] == 27.0
        assert rows[0]["outcome"] == "success"

    def test_snapshot_reads_predicted_sell_rub_from_extra(self, tmp_db):
        """orchestrator 写进 extra_json 的预估售价，反馈快照要能读出来（喂售价漂移归因）。"""
        from services.feedback_service import record_feedback
        conn = sqlite3.connect(tmp_db)
        conn.execute(
            "INSERT INTO product_candidate (candidate_id, opportunity_score, category_id, extra_json) "
            "VALUES (?,?,?,?)",
            ("c_sell", 80.0, "cat_001",
             '{"opportunity_level":"A","profit_final_price_rub":1290}'),
        )
        conn.commit()
        conn.close()
        r = record_feedback(tmp_db, "c_sell",
                            actual={"actual_sell_rub": 1050.0}, outcome="pending")
        assert r["ok"] is True
        assert r["snapshot"]["predicted_sell_rub"] == 1290

    def test_estimates_apr_with_shared_fx_rate(self, tmp_db, monkeypatch):
        """未传 actual_profit_rate 时，用 exchange_rate 同源汇率估算（不再写死 0.0957）。"""
        from services import feedback_service as FB
        monkeypatch.setattr(FB, "_rub_to_cny", lambda: 0.08)
        r = FB.record_feedback(
            tmp_db, "c_test_1",
            actual={"actual_purchase_cny": 50.0, "actual_sell_rub": 1000.0},
            outcome="success",
        )
        # sell_cny = 1000 * 0.08 = 80；apr = (80-50)/80 = 0.375
        assert r["actual_profit_rate"] == pytest.approx(0.375, abs=1e-6)

    def test_record_fails_for_missing_candidate(self, tmp_db):
        from services.feedback_service import record_feedback
        r = record_feedback(tmp_db, "does_not_exist", actual={}, outcome="pending")
        assert r["ok"] is False
        assert "不存在" in r["error"]

    def test_multiple_records_for_same_candidate(self, tmp_db):
        from services.feedback_service import record_feedback, list_feedback
        record_feedback(tmp_db, "c_test_1", actual={"actual_units_sold": 10}, outcome="pending")
        record_feedback(tmp_db, "c_test_1", actual={"actual_units_sold": 50}, outcome="success")
        rows = list_feedback(tmp_db, candidate_id="c_test_1")
        assert len(rows) == 2
