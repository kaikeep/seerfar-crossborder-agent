# -*- coding: utf-8 -*-
"""CategoryScorer 规则层单元测试"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from services.category_scorer import (
    calc_growth_score,
    calc_competition_score,
    calc_profit_score,
    _clamp,
)


class TestClamp:
    def test_within_range(self):
        assert _clamp(50) == 50.0

    def test_below_zero(self):
        assert _clamp(-10) == 0.0

    def test_above_100(self):
        assert _clamp(120) == 100.0

    def test_boundary_values(self):
        assert _clamp(0) == 0.0
        assert _clamp(100) == 100.0


class TestGrowthScore:
    def test_high_growth_max(self):
        """增长率 ≥ 100% → 应接近 100 分。"""
        s = calc_growth_score(revenue_growth_rate=1.0, sales_growth_rate=None)
        assert s >= 95

    def test_zero_growth_baseline(self):
        """增长率 0 → 约 30 分基线。"""
        s = calc_growth_score(0.0, None)
        assert 25 <= s <= 40

    def test_negative_growth_low(self):
        """-50% 增长 → 接近 0 分。"""
        s = calc_growth_score(-0.5, None)
        assert s <= 5

    def test_moderate_growth(self):
        """增长率 50% → 约 80 分。"""
        s = calc_growth_score(0.5, None)
        assert 70 <= s <= 95

    def test_sales_bonus_when_sales_faster(self):
        """销量增长比销售额快 → 加分。"""
        s1 = calc_growth_score(0.3, 0.3)
        s2 = calc_growth_score(0.3, 0.5)  # 销量更快，+5
        assert s2 >= s1

    def test_none_inputs_default_to_zero(self):
        s = calc_growth_score(None, None)
        assert 25 <= s <= 40  # None → 按 0% 处理

    def test_score_always_in_range(self):
        for rate in [-2.0, -0.5, 0, 0.1, 0.5, 1.0, 5.0]:
            s = calc_growth_score(rate, None)
            assert 0 <= s <= 100, f"rate={rate} out of [0,100]: {s}"


class TestCompetitionScore:
    def test_low_rival_count_high_score(self):
        """竞对数 < 100 → 蓝海，高分。"""
        s = calc_competition_score(rival_count=50, brand_count=10, conversion_concentration=0.2)
        assert s >= 70

    def test_very_high_rival_low_score(self):
        """竞对数 > 5000 → 红海，低分。"""
        s = calc_competition_score(rival_count=10000, brand_count=500, conversion_concentration=0.7)
        assert s <= 20

    def test_high_concentration_penalty(self):
        """转化集中度 ≥ 0.6 → 扣 20 分。"""
        s_low = calc_competition_score(500, 50, conversion_concentration=0.1)
        s_high = calc_competition_score(500, 50, conversion_concentration=0.7)
        assert s_low > s_high

    def test_none_inputs_handled(self):
        s = calc_competition_score(None, None, None)
        assert 0 <= s <= 100

    def test_score_always_in_range(self):
        for rc in [0, 100, 500, 2000, 5000, 20000]:
            s = calc_competition_score(rc, None, None)
            assert 0 <= s <= 100, f"rival_count={rc} out of range: {s}"


class TestProfitScore:
    def test_sweet_spot_price_high_score(self):
        """黄金客单价区间（300-1500₽）比极低/极高价分数高。"""
        s_sweet = calc_profit_score(avg_price_rub=1000)
        s_too_low = calc_profit_score(avg_price_rub=50)
        s_too_high = calc_profit_score(avg_price_rub=15000)
        assert s_sweet > s_too_low
        assert s_sweet > s_too_high

    def test_none_price_low_score(self):
        s = calc_profit_score(avg_price_rub=None)
        assert 0 <= s <= 100

    def test_score_always_in_range(self):
        for price in [0, 100, 500, 1000, 5000, 20000]:
            s = calc_profit_score(avg_price_rub=price)
            assert 0 <= s <= 100, f"price={price} out of range: {s}"
