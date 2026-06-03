# -*- coding: utf-8 -*-
"""
Unit tests for services/mode_advisor.

Covers:
  - Hard UNDECIDED triggers (return rate / weight / brand)
  - Cross-border path (new + light)
  - Domestic path (validated + low return)
  - Boundary cases at thresholds
  - advise_from_dict adapter
"""
import pytest

from services.mode_advisor import (
    ModeInput, advise, advise_from_dict,
    CROSSBORDER_MAX_WEIGHT_G,
    DOMESTIC_MAX_RETURN_RATE,
    DOMESTIC_MIN_REVIEWS,
    HARD_UNDECIDED_RETURN_RATE,
    HARD_UNDECIDED_WEIGHT_G,
)


# ════════════════════════════════════════════════
# 硬条件：直接返回 UNDECIDED
# ════════════════════════════════════════════════
class TestHardUndecided:
    def test_extreme_return_rate(self):
        result = advise(ModeInput(return_rate=60))
        assert result.mode == "UNDECIDED"
        assert "退货率" in result.reason

    def test_extreme_weight(self):
        result = advise(ModeInput(weight_g=6000))
        assert result.mode == "UNDECIDED"
        assert "kg" in result.reason

    def test_brand_dominated(self):
        result = advise(ModeInput(is_brand_dominated=True))
        assert result.mode == "UNDECIDED"
        assert "品牌" in result.reason

    def test_return_rate_just_under_hard(self):
        """边界：刚好不到 HARD_UNDECIDED 阈值时不应该是 UNDECIDED"""
        result = advise(ModeInput(
            return_rate=HARD_UNDECIDED_RETURN_RATE - 0.1,
            weight_g=500, reviews=200, revenue_growth=30,
        ))
        assert result.mode != "UNDECIDED"


# ════════════════════════════════════════════════
# 跨境优先路径
# ════════════════════════════════════════════════
class TestCrossBorder:
    def test_light_new_growing_product(self):
        """轻 + 新 + 高增长 → 跨境"""
        result = advise(ModeInput(
            weight_g=300,
            volume_l=2,
            reviews=100,
            revenue_growth=60,
            return_rate=15,
            grade="A",
        ))
        assert result.mode == "CROSSBORDER_FBP"
        assert result.confidence >= 0.6

    def test_a_grade_new_unlisted(self):
        """A 级、没上架 → 跨境测水温"""
        result = advise(ModeInput(grade="A", weight_g=600, reviews=200))
        assert result.mode == "CROSSBORDER_FBP"

    def test_seasonal_prefers_cross(self):
        """季节性强 → 跨境更灵活"""
        result = advise(ModeInput(
            weight_g=500, reviews=300, is_seasonal=True,
        ))
        assert result.mode == "CROSSBORDER_FBP"


# ════════════════════════════════════════════════
# 本土备货路径
# ════════════════════════════════════════════════
class TestDomestic:
    def test_validated_stable_product(self):
        """已上架 + 日销稳定 + 退货低 → 本土"""
        result = advise(ModeInput(
            weight_g=800,
            reviews=3000,
            return_rate=12,
            days_on_shelf=45,
            daily_sales=12,
            gross_margin=35,
        ))
        assert result.mode == "DOMESTIC_FBS"
        assert result.confidence >= 0.65

    def test_mature_market_low_return(self):
        """市场成熟（评论 ≥ 1500）+ 低退货 → 本土"""
        result = advise(ModeInput(
            weight_g=900,
            reviews=DOMESTIC_MIN_REVIEWS + 100,
            return_rate=10,
        ))
        assert result.mode == "DOMESTIC_FBS"

    def test_heavy_product_prefers_local(self):
        """重 + 评论多 → 本土（跨境运费吃利润）"""
        result = advise(ModeInput(
            weight_g=2500,
            reviews=4000,
            return_rate=18,
        ))
        assert result.mode == "DOMESTIC_FBS"


# ════════════════════════════════════════════════
# UNDECIDED：信号不明显
# ════════════════════════════════════════════════
class TestUndecided:
    def test_no_data(self):
        """什么都没有 → UNDECIDED"""
        result = advise(ModeInput())
        assert result.mode == "UNDECIDED"

    def test_mixed_signals(self):
        """轻（→跨境）+ 评论多（→本土）+ 退货中等：信号互抵"""
        result = advise(ModeInput(
            weight_g=400,        # cross +2
            reviews=2000,        # local +2
            return_rate=22,      # local +1
            volume_l=2,          # cross +1
        ))
        # 期望差距 < 1.5 → UNDECIDED  (cross=3, local=3 → spread=0)
        assert result.mode == "UNDECIDED"


# ════════════════════════════════════════════════
# advise_from_dict 适配器
# ════════════════════════════════════════════════
class TestAdviseFromDict:
    def test_seerfar_product_shape(self):
        """模拟 Seerfar Product CSV 一行的字段名"""
        result = advise_from_dict({
            "weight_g": 300,
            "volume_l": 2,
            "reviews": 150,
            "revenue_growth": 70,
            "return_rate": 12,
            "grade": "A",
        })
        assert result.mode == "CROSSBORDER_FBP"

    def test_brand_shape_uses_avg(self):
        """品牌表的字段名是 avg_weight_g / avg_reviews"""
        result = advise_from_dict({
            "avg_weight_g": 800,
            "avg_reviews": 5000,
            "return_rate": 10,
        })
        assert result.mode == "DOMESTIC_FBS"

    def test_unknown_fields_safely_ignored(self):
        """传一堆没用的字段不应该报错"""
        result = advise_from_dict({
            "foo": "bar",
            "weight_g": 500,
            "reviews": 100,
            "revenue_growth": 50,
        })
        assert result.mode in ("CROSSBORDER_FBP", "DOMESTIC_FBS", "UNDECIDED")


# ════════════════════════════════════════════════
# Advice 结构本身
# ════════════════════════════════════════════════
class TestAdviceShape:
    def test_emoji_mapping(self):
        cross = advise(ModeInput(weight_g=300, reviews=100, revenue_growth=60))
        local = advise(ModeInput(reviews=5000, return_rate=10, weight_g=800))
        assert cross.emoji == "🌐"
        assert local.emoji == "🏠"

    def test_to_dict_serializable(self):
        result = advise(ModeInput(weight_g=400, reviews=200))
        d = result.to_dict()
        assert "mode" in d and "reason" in d and "signals" in d
        # 必须可 JSON 化
        import json
        json.dumps(d, ensure_ascii=False)

    def test_signals_provenance(self):
        """signals 字段记录命中规则，方便审计"""
        result = advise(ModeInput(
            weight_g=300, reviews=100, revenue_growth=50, return_rate=10,
        ))
        assert result.signals  # 至少命中一条
        assert any("weight" in k.lower() or "fresh" in k.lower() or "growth" in k.lower()
                   for k in result.signals)
