# -*- coding: utf-8 -*-
"""
平台配置 + ProfitCalculator 跨平台费率测试。
"""
import pytest

from services.platform_config import (
    OZON,
    WB,
    get_profile,
    is_supported,
    all_profiles,
    platform_display,
    SUPPORTED_PLATFORMS,
)
from services.profit_calculator import ProfitCalculator, ProfitConfig, calculate_profit


class TestPlatformConfig:
    def test_supported_platforms(self):
        assert "OZON" in SUPPORTED_PLATFORMS
        assert "WB" in SUPPORTED_PLATFORMS

    def test_get_profile_ozon(self):
        prof = get_profile("OZON")
        assert prof.code == "OZON"
        assert prof.display_name == "Ozon"
        assert 0.10 <= prof.commission_rate <= 0.20

    def test_get_profile_wb(self):
        prof = get_profile("WB")
        assert prof.code == "WB"
        assert prof.display_name == "Wildberries"

    def test_wb_commission_higher_than_ozon(self):
        # WB 佣金普遍高于 Ozon
        assert WB.commission_rate > OZON.commission_rate

    def test_wb_return_rate_higher_than_ozon(self):
        # WB 退货率显著高于 Ozon（消费者免费试穿模式）
        assert WB.return_loss_rate > OZON.return_loss_rate

    def test_wb_title_chars_stricter(self):
        # WB 标题硬限制 60 字符（Ozon 200）
        assert WB.title_max_chars < OZON.title_max_chars
        assert WB.title_max_chars == 60

    def test_unknown_platform_fallback(self):
        # 未知平台回退到 OZON
        prof = get_profile("UNKNOWN")
        assert prof.code == "OZON"

    def test_empty_platform_fallback(self):
        prof = get_profile("")
        assert prof.code == "OZON"
        prof2 = get_profile(None)
        assert prof2.code == "OZON"

    def test_case_insensitive(self):
        assert get_profile("ozon").code == "OZON"
        assert get_profile("wb").code == "WB"
        assert get_profile(" Wb ").code == "WB"

    def test_is_supported(self):
        assert is_supported("OZON")
        assert is_supported("WB")
        assert is_supported("ozon")  # 大小写
        assert not is_supported("AMAZON")
        assert not is_supported("")

    def test_all_profiles(self):
        profs = all_profiles()
        assert len(profs) >= 2
        codes = [p.code for p in profs]
        assert "OZON" in codes and "WB" in codes

    def test_display_helper(self):
        assert platform_display("OZON") == "Ozon"
        assert platform_display("WB") == "Wildberries"

    def test_listing_rules_present(self):
        # 每个平台都该有 listing 规则
        assert len(OZON.listing_rules) >= 3
        assert len(WB.listing_rules) >= 3

    def test_prompt_traits_present(self):
        assert len(OZON.prompt_traits) > 50
        assert len(WB.prompt_traits) > 50


class TestProfitConfigForPlatform:
    def test_for_platform_ozon(self):
        cfg = ProfitConfig.for_platform("OZON")
        assert cfg.platform == "OZON"
        assert cfg.commission_rate == OZON.commission_rate
        assert cfg.return_loss_rate == OZON.return_loss_rate

    def test_for_platform_wb(self):
        cfg = ProfitConfig.for_platform("WB")
        assert cfg.platform == "WB"
        assert cfg.commission_rate == WB.commission_rate
        assert cfg.return_loss_rate == WB.return_loss_rate

    def test_for_platform_custom_fx(self):
        cfg = ProfitConfig.for_platform("WB", rub_to_cny=0.10)
        assert cfg.rub_to_cny == 0.10

    def test_default_config_is_ozon(self):
        cfg = ProfitConfig()
        assert cfg.platform == "OZON"
        assert cfg.commission_rate == 0.15


class TestProfitCalculatorPlatform:
    """同一商品在 OZON / WB 上利润必须不同（WB 佣金 + 退货高，所以利润率低）。"""

    def _calc(self, platform):
        calc = ProfitCalculator(
            config=ProfitConfig.for_platform(platform).__class__(
                **{**ProfitConfig.for_platform(platform).__dict__, "rub_to_cny": 0.10}
            ),
        )
        return calc.calculate(
            purchase_price_cny=25,
            sell_price_rub=1290,
            weight_g=300,
        )

    def test_wb_profit_rate_lower_than_ozon(self):
        """同价格下，WB 利润率应当低于 OZON（佣金+退货+广告费率更高）。"""
        ozon_res = self._calc("OZON")
        wb_res = self._calc("WB")
        assert wb_res.profit_rate < ozon_res.profit_rate, (
            f"WB profit_rate={wb_res.profit_rate} should be < "
            f"OZON profit_rate={ozon_res.profit_rate}"
        )

    def test_result_carries_platform(self):
        calc = ProfitCalculator(platform="WB")
        result = calc.calculate(25, 1290, 300)
        d = result.to_dict()
        assert d["platform"] == "WB"

    def test_platform_param_in_init(self):
        calc_oz = ProfitCalculator(platform="OZON")
        calc_wb = ProfitCalculator(platform="WB")
        assert calc_oz.cfg.platform == "OZON"
        assert calc_wb.cfg.platform == "WB"
        assert calc_wb.cfg.commission_rate > calc_oz.cfg.commission_rate

    def test_backward_compat_no_platform(self):
        """不传 platform 时保持 OZON 默认（向后兼容）。"""
        calc = ProfitCalculator()
        result = calc.calculate(25, 1290, 300)
        assert result.platform == "OZON"

    def test_module_level_calculate_profit_with_platform(self):
        oz = calculate_profit(25, 1290, 300, platform="OZON")
        wb = calculate_profit(25, 1290, 300, platform="WB")
        assert oz["platform"] == "OZON"
        assert wb["platform"] == "WB"
        # WB 净利更低
        assert wb["profit_cny"] < oz["profit_cny"]

    def test_unknown_platform_falls_back_to_ozon(self):
        """未知平台用 OZON 默认。"""
        calc = ProfitCalculator(platform="AMAZON")
        assert calc.cfg.platform == "OZON"
