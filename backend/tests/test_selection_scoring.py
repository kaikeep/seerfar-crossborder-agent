# -*- coding: utf-8 -*-
"""
Unit tests for build_selection_data.py (lives at repo root).

Protects:
  - parse_number / parse_pct / parse_years   (CSV value normalization)
  - split_cn_ru                              (Chinese-Russian name splitter)
  - score_category / score_product           (5-/6-dim weighted scoring)
  - grade_of                                 (A/B/C/D thresholds)

Run:
  pytest backend/tests/test_selection_scoring.py -v
"""
import sys
from pathlib import Path

# build_selection_data.py is at repo root, not under backend/
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pytest

import build_selection_data as bsd


# ════════════════════════════════════════════════
# parse_number / parse_pct / parse_years
# ════════════════════════════════════════════════
class TestParseNumber:
    def test_currency_ruble_suffix(self):
        assert bsd.parse_number("484846500₽") == 484846500.0

    def test_scientific_notation(self):
        assert bsd.parse_number("4.87749626E8") == 487749626.0

    def test_grams(self):
        assert bsd.parse_number("177 g") == 177.0

    def test_kilograms_normalized_to_g(self):
        assert bsd.parse_number("1.2 kg") == 1200.0

    def test_liters(self):
        assert bsd.parse_number("1 L") == 1.0

    def test_milliliters_normalized_to_l(self):
        assert bsd.parse_number("500 mL") == 0.5

    def test_wan_chinese_suffix(self):
        assert bsd.parse_number("3万") == 30000.0

    def test_yi_chinese_suffix(self):
        assert bsd.parse_number("1.5亿") == 150000000.0

    def test_thousands_separator(self):
        assert bsd.parse_number("1,234,567") == 1234567.0

    @pytest.mark.parametrize("v", ["", "-", "—", "/", "N/A", "null", None])
    def test_empty_values(self, v):
        assert bsd.parse_number(v) is None

    def test_already_numeric(self):
        assert bsd.parse_number(42) == 42.0
        assert bsd.parse_number(3.14) == 3.14


class TestParsePct:
    def test_positive(self):
        assert bsd.parse_pct("84%") == 84.0

    def test_negative(self):
        assert bsd.parse_pct("-12%") == -12.0

    def test_empty(self):
        assert bsd.parse_pct("") is None


class TestParseYears:
    def test_years(self):
        assert bsd.parse_years("3 年") == 3.0

    def test_months_to_years(self):
        assert bsd.parse_years("6 个月") == 0.5

    def test_empty(self):
        assert bsd.parse_years(None) is None


# ════════════════════════════════════════════════
# split_cn_ru
# ════════════════════════════════════════════════
class TestSplitCnRu:
    def test_cn_then_ru(self):
        assert bsd.split_cn_ru("智能手机Смартфон") == ("智能手机", "Смартфон")

    def test_cn_with_latin_then_ru(self):
        assert bsd.split_cn_ru("T恤Футболка") == ("T恤", "Футболка")

    def test_no_cyrillic(self):
        assert bsd.split_cn_ru("智能手机") == ("智能手机", "")

    def test_empty(self):
        assert bsd.split_cn_ru("") == ("", "")
        assert bsd.split_cn_ru(None) == ("", "")


# ════════════════════════════════════════════════
# grade_of
# ════════════════════════════════════════════════
class TestGrade:
    @pytest.mark.parametrize("score,expected", [
        (95, "A"), (80, "A"),
        (79.9, "B"), (65, "B"),
        (64.9, "C"), (50, "C"),
        (49.9, "D"), (0, "D"),
    ])
    def test_boundaries(self, score, expected):
        assert bsd.grade_of(score) == expected


# ════════════════════════════════════════════════
# score_category
# ════════════════════════════════════════════════
class TestScoreCategory:
    def test_high_opportunity_category(self):
        """大销量 + 高增长 + 多品牌 + 合理价位 + 低退货 → A 级"""
        c = {
            "revenue": 1_000_000_000,
            "revenue_growth": 50,
            "sales_growth": 40,
            "competitors": 200,
            "brands": 30,
            "avg_price": 2000,
            "weight_g": 300,
            "volume_l": 2,
            "return_rate": 15,
            "conv_share": 30,
        }
        result = bsd.score_category(c)
        assert result["grade"] in ("A", "B")  # 至少 B+
        assert result["score"] >= 65
        assert "score_breakdown" in result
        bd = result["score_breakdown"]
        assert set(bd) == {"demand", "growth", "competition", "profit_logistics", "risk"}

    def test_low_opportunity_category(self):
        """小销量 + 负增长 + 品牌少 + 高退货 → D 级"""
        c = {
            "revenue": 1000,
            "revenue_growth": -20,
            "sales_growth": -10,
            "competitors": 10000,
            "brands": 2,
            "avg_price": 50,
            "weight_g": 5000,
            "volume_l": 20,
            "return_rate": 60,
            "conv_share": 80,
        }
        result = bsd.score_category(c)
        assert result["grade"] in ("C", "D")
        assert result["score"] < 65

    def test_missing_fields_dont_crash(self):
        """部分字段缺失（CSV 里常见）—— 应回退到 0 而不是 KeyError"""
        result = bsd.score_category({"revenue": 1e8, "revenue_growth": 30})
        assert isinstance(result["score"], float)
        assert result["grade"] in ("A", "B", "C", "D")


# ════════════════════════════════════════════════
# score_product
# ════════════════════════════════════════════════
class TestScoreProduct:
    def test_high_opportunity_product(self):
        """高销 + 高增长 + 高毛利 + 评论合理 + 高转化 → A 级"""
        p = {
            "sales": 5000,
            "sales_growth": 80,
            "revenue_growth": 80,
            "gross_margin": 45,
            "price": 1500,
            "reviews": 500,
            "cart_rate": 8,
            "conv_rate": 7,
            "return_rate": 15,
            "weight_g": 400,
            "volume_l": 2,
        }
        result = bsd.score_product(p)
        assert result["grade"] in ("A", "B")
        assert result["score"] >= 65

    def test_low_opportunity_product(self):
        """低销 + 负增长 + 低毛利 + 评论爆 + 高退货 → D 级"""
        p = {
            "sales": 30,
            "sales_growth": -10,
            "revenue_growth": -20,
            "gross_margin": 5,
            "price": 50,
            "reviews": 10000,
            "cart_rate": 1,
            "conv_rate": 0.5,
            "return_rate": 60,
            "weight_g": 5000,
            "volume_l": 20,
        }
        result = bsd.score_product(p)
        assert result["grade"] in ("C", "D")

    def test_review_band_sweet_spot(self):
        """评论 30-1500 是甜蜜区；评论 5 万的红海应该 comp_s 大幅降低"""
        base = {
            "sales": 1000, "sales_growth": 30, "revenue_growth": 30,
            "gross_margin": 30, "price": 2000, "cart_rate": 5,
            "conv_rate": 4, "return_rate": 20, "weight_g": 500, "volume_l": 3,
        }
        sweet = bsd.score_product({**base, "reviews": 500})
        red_ocean = bsd.score_product({**base, "reviews": 50000})
        assert sweet["score"] > red_ocean["score"]
