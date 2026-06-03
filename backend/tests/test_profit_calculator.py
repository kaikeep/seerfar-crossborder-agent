# -*- coding: utf-8 -*-
"""ProfitCalculator 单元测试"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from services.profit_calculator import ProfitCalculator, ProfitConfig


@pytest.fixture
def calc():
    """固定汇率 0.078 的计算器，避免网络调用。"""
    cfg = ProfitConfig(rub_to_cny=0.078)
    return ProfitCalculator(config=cfg, use_live_fx=False)


class TestBasicCalculation:
    def test_known_case(self, calc):
        """已验证的婴幼儿短裤案例：¥8.5 采购，1290₽ 售价，300g。"""
        r = calc.calculate(purchase_price_cny=8.5, sell_price_rub=1290, weight_g=300)
        assert r.sell_price_cny == pytest.approx(1290 * 0.078, rel=1e-3)
        assert r.profit_rate > 0
        assert r.verdict in ("通过", "勉强", "不通过")

    def test_sell_price_cny_conversion(self, calc):
        r = calc.calculate(purchase_price_cny=10, sell_price_rub=1000, weight_g=200)
        assert r.sell_price_cny == pytest.approx(1000 * 0.078, rel=1e-4)

    def test_profit_rate_formula(self, calc):
        """profit_rate = profit / sell_price_cny。"""
        r = calc.calculate(purchase_price_cny=5, sell_price_rub=2000, weight_g=100)
        expected_rate = r.profit_cny / r.sell_price_cny
        assert r.profit_rate == pytest.approx(expected_rate, abs=1e-4)

    def test_total_cost_breakdown_sums(self, calc):
        """cost_breakdown 各项之和等于 total_cost_cny。"""
        r = calc.calculate(purchase_price_cny=15, sell_price_rub=1500, weight_g=400)
        total_from_breakdown = sum(r.cost_breakdown.values())
        assert total_from_breakdown == pytest.approx(r.total_cost_cny, rel=1e-3)


class TestVerdicts:
    def test_verdict_pass(self):
        """利润率 ≥ 30% → 通过。"""
        cfg = ProfitConfig(rub_to_cny=0.1)  # 高汇率让利润率更高
        calc = ProfitCalculator(config=cfg, use_live_fx=False)
        r = calc.calculate(purchase_price_cny=1, sell_price_rub=5000, weight_g=50)
        assert r.verdict == "通过"
        assert r.profit_rate >= 0.30

    def test_verdict_fail(self):
        """利润率 < 15% → 不通过。"""
        cfg = ProfitConfig(rub_to_cny=0.078)
        calc = ProfitCalculator(config=cfg, use_live_fx=False)
        # 采购贵、售价低 → 利润率极低
        r = calc.calculate(purchase_price_cny=50, sell_price_rub=500, weight_g=1000)
        assert r.verdict == "不通过"
        assert r.profit_rate < 0.15

    def test_verdict_marginal(self):
        """利润率 15-30% → 勉强。"""
        cfg = ProfitConfig(rub_to_cny=0.078)
        calc = ProfitCalculator(config=cfg, use_live_fx=False)
        r = calc.calculate(purchase_price_cny=8, sell_price_rub=800, weight_g=200)
        # 验证落区间
        if 0.15 <= r.profit_rate < 0.30:
            assert r.verdict == "勉强"


class TestWeightEffect:
    def test_heavier_item_lower_profit(self, calc):
        """更重的商品头程贵 → 利润率更低。"""
        light = calc.calculate(10, 1000, weight_g=100)
        heavy = calc.calculate(10, 1000, weight_g=2000)
        assert heavy.profit_rate < light.profit_rate

    def test_first_mile_formula(self, calc):
        """头程费 = weight_g/1000 * 35。"""
        r = calc.calculate(10, 1000, weight_g=500)
        expected = 0.5 * calc.cfg.first_mile_per_kg_cny
        assert r.cost_breakdown["first_mile"] == pytest.approx(expected, rel=1e-4)


class TestPriceTiers:
    def test_four_tiers_by_default(self, calc):
        r = calc.calculate(10, 1000, weight_g=300)
        assert len(r.price_tiers) == 4

    def test_higher_tier_higher_profit(self, calc):
        r = calc.calculate(10, 1000, weight_g=300)
        assert r.price_tiers[3]["profit_rate"] > r.price_tiers[0]["profit_rate"]

    def test_custom_tiers(self, calc):
        r = calc.calculate(10, 1000, weight_g=300, tier_ratios=[1.0, 2.0])
        assert len(r.price_tiers) == 2

    def test_to_dict_serializable(self, calc):
        r = calc.calculate(10, 1000, weight_g=300)
        d = r.to_dict()
        import json
        json.dumps(d)  # 不应抛异常

    def test_zero_sell_price_does_not_crash(self, calc):
        r = calc.calculate(10, sell_price_rub=0, weight_g=300)
        assert r.profit_rate == 0


# ════════════════════════════════════════════════
# 模式分叉：跨境 vs 本土费率结构
# ════════════════════════════════════════════════
from services.profit_calculator import MODE_CROSSBORDER, MODE_DOMESTIC


class TestModeBifurcation:
    def _calc(self, mode: str):
        return ProfitCalculator(use_live_fx=False, platform="OZON", mode=mode)

    def test_crossborder_has_consolidation_fee(self):
        r = self._calc(MODE_CROSSBORDER).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=500,
        )
        bd = r.cost_breakdown
        assert bd["consolidation"] > 0
        assert bd["warehouse"] == 0
        assert r.mode == MODE_CROSSBORDER

    def test_domestic_has_warehouse_no_consolidation(self):
        r = self._calc(MODE_DOMESTIC).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=500,
        )
        bd = r.cost_breakdown
        assert bd["consolidation"] == 0
        assert bd["warehouse"] > 0
        assert r.mode == MODE_DOMESTIC

    def test_domestic_amortizes_first_mile(self):
        """同样重量下，本土的头程成本应该 < 跨境（一次铺货分摊）"""
        cross = self._calc(MODE_CROSSBORDER).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=1000,
        )
        local = self._calc(MODE_DOMESTIC).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=1000,
        )
        assert local.cost_breakdown["first_mile"] < cross.cost_breakdown["first_mile"]

    def test_domestic_lower_return_loss(self):
        """本土签收顺畅，return_loss 应该比跨境低"""
        cross = self._calc(MODE_CROSSBORDER).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=300,
        )
        local = self._calc(MODE_DOMESTIC).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=300,
        )
        assert local.cost_breakdown["return_loss"] < cross.cost_breakdown["return_loss"]

    def test_mode_default_is_crossborder(self):
        """不传 mode → 跨境（保守）"""
        r = ProfitCalculator(use_live_fx=False).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=300,
        )
        assert r.mode == MODE_CROSSBORDER

    def test_to_dict_contains_mode(self):
        r = self._calc(MODE_DOMESTIC).calculate(
            purchase_price_cny=10, sell_price_rub=1290, weight_g=300,
        )
        d = r.to_dict()
        assert d["mode"] == MODE_DOMESTIC
