# -*- coding: utf-8 -*-
"""商品相似度工具单元测试（LLM 调用通过 mock 隔离）"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from unittest.mock import patch
from tools.sourcing_tools import _ngram_similarity, compare_product_similarity, _sim_cache


# ──────────────────────────────────────────────
# n-gram 文本相似度（无外部依赖）
# ──────────────────────────────────────────────
class TestNgramSimilarity:
    def test_identical_strings(self):
        assert _ngram_similarity("婴幼儿短裤", "婴幼儿短裤") == pytest.approx(1.0)

    def test_completely_different(self):
        s = _ngram_similarity("婴幼儿短裤", "儿童车载方向盘玩具")
        assert s < 0.15

    def test_partial_overlap(self):
        s = _ngram_similarity("婴幼儿短裤 纯棉", "纯棉宝宝短裤")
        assert 0.1 < s < 0.8  # 有一定重叠但不完全匹配

    def test_empty_string(self):
        s = _ngram_similarity("", "婴幼儿短裤")
        assert s == 0.0

    def test_both_empty(self):
        assert _ngram_similarity("", "") == 0.0

    def test_trigram_mode(self):
        s = _ngram_similarity("宽袜圈 松口", "宽松口袜圈 老年", n=3)
        assert 0 <= s <= 1.0

    def test_symmetry(self):
        a, b = "婴幼儿长裤", "宝宝长裤夏季"
        assert _ngram_similarity(a, b) == pytest.approx(_ngram_similarity(b, a))


# ──────────────────────────────────────────────
# compare_product_similarity 工具（mock LLM）
# ──────────────────────────────────────────────
class TestCompareProductSimilarity:
    def setup_method(self):
        # 每次测试前清空缓存，防止串扰
        _sim_cache.clear()

    def test_llm_high_similarity(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=0.92):
            r = compare_product_similarity("婴幼儿短裤", "纯棉宝宝短裤")
        assert r["similarity_score"] == pytest.approx(0.92)
        assert r["match_level"] == "high"
        assert "llm_semantic" in r["method"]

    def test_llm_low_similarity(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=0.05):
            r = compare_product_similarity("婴幼儿短裤", "儿童车载方向盘玩具")
        assert r["similarity_score"] == pytest.approx(0.05)
        assert r["match_level"] == "low"

    def test_llm_medium_similarity(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=0.55):
            r = compare_product_similarity("婴幼儿短裤", "小童裤子")
        assert r["match_level"] == "medium"

    def test_fallback_to_ngram_when_llm_fails(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=None):
            r = compare_product_similarity("婴幼儿短裤", "宝宝短裤")
        assert "ngram_text" in r["method"]
        assert 0 <= r["similarity_score"] <= 1.0

    def test_result_schema(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=0.7):
            r = compare_product_similarity("X", "Y")
        assert "similarity_score" in r
        assert "match_level" in r
        assert "method" in r
        assert "note" in r

    def test_score_clamped_to_0_1(self):
        # LLM 偶尔返回 0-100 scale 或超出范围，代码应 clamp 到 [0, 1]
        with patch("tools.sourcing_tools._llm_similarity", return_value=1.5):
            _sim_cache.clear()
            r = compare_product_similarity("A_clamp_test", "B")
        assert r["similarity_score"] <= 1.0

    def test_score_clamped_negative(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=-0.3):
            _sim_cache.clear()
            r = compare_product_similarity("A_neg_test", "B")
        assert r["similarity_score"] >= 0.0

    def test_empty_titles_do_not_crash(self):
        with patch("tools.sourcing_tools._llm_similarity", return_value=None):
            r = compare_product_similarity("", "")
        assert r["similarity_score"] == 0.0

    def test_match_level_boundaries(self):
        boundaries = [(0.7, "high"), (0.69, "medium"), (0.4, "medium"), (0.39, "low")]
        for score, expected_level in boundaries:
            with patch("tools.sourcing_tools._llm_similarity", return_value=score):
                _sim_cache.clear()
                r = compare_product_similarity(f"A{score}", "B")
            assert r["match_level"] == expected_level, f"score={score} expected {expected_level}"
