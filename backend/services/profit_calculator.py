# -*- coding: utf-8 -*-
"""
利润计算器 — 确定性服务（不走 LLM）

成本构成（针对俄罗斯 Ozon / Wildberries 跨境 FBP/FBS 模型）：
    采购价（CNY）
  + 国内运费（CNY，集货到深圳/义乌仓）
  + 头程物流（CNY，按 kg 计费到俄罗斯，按平台 fbp 仓位置略有差异）
  + 汇兑损耗（购汇/结汇）
  + 平台佣金（按售价百分比，Ozon~15% / WB~19%）
  + 广告预留（按售价百分比，新品测试需要投流）
  + 退货取消损耗（按售价百分比；WB 退货率显著高于 Ozon）
  = 总成本（CNY）

毛利 = 售价（折 CNY）- 总成本
毛利率 = 毛利 / 售价

支持按 platform=OZON|WB 自动套用平台默认费率（见 platform_config.py）。
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# 汇率：优先从 exchange_rate 服务取真实值，失败回退到硬编码
# 模块加载时只取一次，避免高频网络调用；每次 calculate 也会再尝试取最新
try:
    from .exchange_rate import get_rate as _get_fx_rate
    RUB_TO_CNY = _get_fx_rate()
except Exception:
    RUB_TO_CNY = 0.078
    _get_fx_rate = None

# 平台配置（按 OZON/WB 区分费率）
try:
    from .platform_config import get_profile as _get_platform_profile
except Exception:
    _get_platform_profile = None

# 默认成本参数（OZON 模型，向后兼容）
DEFAULT_DOMESTIC_SHIPPING_CNY = 3.0
DEFAULT_FIRST_MILE_PER_KG_CNY = 35.0
DEFAULT_FX_LOSS_RATE = 0.02
DEFAULT_COMMISSION_RATE = 0.15
DEFAULT_AD_RESERVE_RATE = 0.08
DEFAULT_RETURN_LOSS_RATE = 0.05

# ── 跨境 vs 本土模式费率差异 ──
# 模式建议来自 services/mode_advisor.py。这里只负责把建议落到成本结构上。
#
# CROSSBORDER_FBP（货在中国 / 集运仓 → 跨境物流到俄罗斯）：
#   - 每单包含头程物流（按 kg 计费），即 first_mile_per_kg_cny
#   - 集运费按每单加（不按 kg），代表打包 + 中转 + 出口报关
#   - 退货损耗按平台同行均值（Ozon ~5%）
#
# DOMESTIC_FBS（货已在俄罗斯本土仓）：
#   - 头程只发生一次（首次铺货），日常每单只承担仓储分摊
#   - 仓储费按单件每月折算（~3 CNY/单件月）
#   - 本土发货退货率更低（顾客签收快、退货流程更明确）
#   - 平台佣金率有微差（Ozon FBS 比 FBP 略低一点，本系统简化为相同）
MODE_CROSSBORDER = "CROSSBORDER_FBP"
MODE_DOMESTIC = "DOMESTIC_FBS"

CROSSBORDER_CONSOLIDATION_CNY = 8.0       # 跨境每单集运 / 出口 / 国际段服务费
DOMESTIC_WAREHOUSE_PER_UNIT_CNY = 3.0     # 本土仓单件月仓储分摊（折一次出货）
DOMESTIC_RETURN_LOSS_MULTIPLIER = 0.6     # 本土退货损耗是跨境同类的 60%（签收更顺畅）
DOMESTIC_FIRST_MILE_AMORTIZE = 0.3        # 本土头程只算 30%（一次铺货分摊到很多单）


@dataclass
class ProfitConfig:
    """利润计算的参数集合，便于按类目/平台/模式调整。"""
    rub_to_cny: float = RUB_TO_CNY
    domestic_shipping_cny: float = DEFAULT_DOMESTIC_SHIPPING_CNY
    first_mile_per_kg_cny: float = DEFAULT_FIRST_MILE_PER_KG_CNY
    fx_loss_rate: float = DEFAULT_FX_LOSS_RATE
    commission_rate: float = DEFAULT_COMMISSION_RATE
    ad_reserve_rate: float = DEFAULT_AD_RESERVE_RATE
    return_loss_rate: float = DEFAULT_RETURN_LOSS_RATE
    platform: str = "OZON"
    mode: str = MODE_CROSSBORDER          # CROSSBORDER_FBP / DOMESTIC_FBS

    # 模式特定参数（在 for_mode 工厂里按模式重写）
    consolidation_cny: float = 0.0
    warehouse_cny: float = 0.0
    first_mile_factor: float = 1.0        # 跨境=1.0；本土=0.3（一次铺货分摊）

    @classmethod
    def for_mode(cls, mode: str, base: Optional["ProfitConfig"] = None) -> "ProfitConfig":
        """在已有配置基础上套用模式差异。base=None 则用 OZON 默认。"""
        base = base or cls()
        if mode == MODE_CROSSBORDER:
            return cls(
                rub_to_cny=base.rub_to_cny,
                domestic_shipping_cny=base.domestic_shipping_cny,
                first_mile_per_kg_cny=base.first_mile_per_kg_cny,
                fx_loss_rate=base.fx_loss_rate,
                commission_rate=base.commission_rate,
                ad_reserve_rate=base.ad_reserve_rate,
                return_loss_rate=base.return_loss_rate,
                platform=base.platform,
                mode=MODE_CROSSBORDER,
                consolidation_cny=CROSSBORDER_CONSOLIDATION_CNY,
                warehouse_cny=0.0,
                first_mile_factor=1.0,
            )
        elif mode == MODE_DOMESTIC:
            return cls(
                rub_to_cny=base.rub_to_cny,
                domestic_shipping_cny=base.domestic_shipping_cny,
                first_mile_per_kg_cny=base.first_mile_per_kg_cny,
                fx_loss_rate=base.fx_loss_rate,
                commission_rate=base.commission_rate,
                ad_reserve_rate=base.ad_reserve_rate,
                return_loss_rate=base.return_loss_rate * DOMESTIC_RETURN_LOSS_MULTIPLIER,
                platform=base.platform,
                mode=MODE_DOMESTIC,
                consolidation_cny=0.0,
                warehouse_cny=DOMESTIC_WAREHOUSE_PER_UNIT_CNY,
                first_mile_factor=DOMESTIC_FIRST_MILE_AMORTIZE,
            )
        else:
            # UNDECIDED 或未知 → 走跨境（更保守，有头程成本）
            return cls.for_mode(MODE_CROSSBORDER, base)

    @classmethod
    def for_platform(cls, platform: str, rub_to_cny: Optional[float] = None,
                     mode: str = MODE_CROSSBORDER) -> "ProfitConfig":
        """根据平台代码 + 模式生成对应费率配置。

        OZON: 佣金 15% / 退货 5% / 广告 8% / 头程 35 CNY/kg
        WB:   佣金 19% / 退货 12% / 广告 10% / 头程 32 CNY/kg
        """
        if _get_platform_profile is None:
            base = cls(platform=platform)
        else:
            prof = _get_platform_profile(platform)
            base = cls(
                rub_to_cny=rub_to_cny if rub_to_cny else RUB_TO_CNY,
                domestic_shipping_cny=DEFAULT_DOMESTIC_SHIPPING_CNY,
                first_mile_per_kg_cny=prof.first_mile_per_kg_cny,
                fx_loss_rate=prof.fx_loss_rate,
                commission_rate=prof.commission_rate,
                ad_reserve_rate=prof.ad_reserve_rate,
                return_loss_rate=prof.return_loss_rate,
                platform=prof.code,
            )
        return cls.for_mode(mode, base)


@dataclass
class ProfitResult:
    sell_price_rub: float
    sell_price_cny: float
    total_cost_cny: float
    profit_cny: float
    profit_rate: float
    verdict: str                          # 通过 / 勉强 / 不通过
    cost_breakdown: Dict[str, float] = field(default_factory=dict)
    price_tiers: List[Dict[str, float]] = field(default_factory=list)
    fx_rate_used: float = RUB_TO_CNY
    platform: str = "OZON"
    mode: str = MODE_CROSSBORDER

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sell_price_rub": round(self.sell_price_rub, 2),
            "sell_price_cny": round(self.sell_price_cny, 2),
            "total_cost_cny": round(self.total_cost_cny, 2),
            "profit_cny": round(self.profit_cny, 2),
            "profit_rate": round(self.profit_rate, 3),
            "mode": self.mode,
            "verdict": self.verdict,
            "cost_breakdown": {k: round(v, 2) for k, v in self.cost_breakdown.items()},
            "price_tiers": self.price_tiers,
            "fx_rate_used": self.fx_rate_used,
            "platform": self.platform,
        }


class ProfitCalculator:
    """利润计算服务。

    用法 1（向后兼容，OZON 默认）：
        ProfitCalculator().calculate(purchase_price_cny=25, sell_price_rub=1290, weight_g=300)

    用法 2（按平台）：
        ProfitCalculator(platform="WB").calculate(...)
        # 等价于 ProfitCalculator(config=ProfitConfig.for_platform("WB")).calculate(...)
    """

    def __init__(
        self,
        config: Optional[ProfitConfig] = None,
        use_live_fx: bool = True,
        platform: Optional[str] = None,
        mode: str = MODE_CROSSBORDER,
    ):
        """
        参数三选一（优先级递减）：
          - config: 完全自定义配置（最高优先级）
          - platform + mode: 用平台默认配置 + 模式叠加（OZON/WB × 跨境/本土）
          - 都不传: 用 OZON 跨境默认（向后兼容）

        mode: CROSSBORDER_FBP / DOMESTIC_FBS
        use_live_fx: True 时每次实例化都尝试取最新汇率（有 24h 缓存所以不会慢）
        """
        if config is not None:
            self.cfg = config
        elif platform is not None:
            self.cfg = ProfitConfig.for_platform(platform, mode=mode)
        else:
            # 即使没传 platform 也按模式应用差异
            self.cfg = ProfitConfig.for_mode(mode)

        if use_live_fx and _get_fx_rate is not None and config is None:
            try:
                fresh = _get_fx_rate()
                if fresh and fresh > 0:
                    self.cfg.rub_to_cny = fresh
            except Exception:
                pass  # 失败就用 cfg 默认值

    # ──────────────────────────────────────────────
    # 主计算
    # ──────────────────────────────────────────────
    def calculate(
        self,
        purchase_price_cny: float,
        sell_price_rub: float,
        weight_g: float,
        commission_rate: Optional[float] = None,
        tier_ratios: Optional[List[float]] = None,
    ) -> ProfitResult:
        cfg = self.cfg
        commission = commission_rate if commission_rate is not None else cfg.commission_rate

        # 固定成本（与售价无关）—— 按模式调整头程占比 + 集运费 / 仓储分摊
        first_mile_full = (weight_g / 1000.0) * cfg.first_mile_per_kg_cny
        first_mile_cny = first_mile_full * cfg.first_mile_factor
        fx_loss_cny = purchase_price_cny * cfg.fx_loss_rate
        fixed_cost = (
            purchase_price_cny
            + cfg.domestic_shipping_cny
            + first_mile_cny
            + fx_loss_cny
            + cfg.consolidation_cny     # 跨境集运（本土=0）
            + cfg.warehouse_cny         # 本土仓储（跨境=0）
        )

        # 售价相关成本
        sell_price_cny = sell_price_rub * cfg.rub_to_cny
        commission_cny = sell_price_cny * commission
        ad_reserve_cny = sell_price_cny * cfg.ad_reserve_rate
        return_loss_cny = sell_price_cny * cfg.return_loss_rate
        variable_cost = commission_cny + ad_reserve_cny + return_loss_cny

        total_cost = fixed_cost + variable_cost
        profit = sell_price_cny - total_cost
        profit_rate = profit / sell_price_cny if sell_price_cny > 0 else 0

        verdict = (
            "通过" if profit_rate >= 0.30
            else ("勉强" if profit_rate >= 0.15 else "不通过")
        )

        # 多档售价的利润对比
        ratios = tier_ratios or [0.8, 1.0, 1.2, 1.5]
        tiers = []
        for r in ratios:
            tier_rub = sell_price_rub * r
            tier_cny = tier_rub * cfg.rub_to_cny
            tier_total = fixed_cost + tier_cny * (commission + cfg.ad_reserve_rate + cfg.return_loss_rate)
            tier_profit = tier_cny - tier_total
            tier_rate = tier_profit / tier_cny if tier_cny > 0 else 0
            tiers.append({
                "sell_price_rub": round(tier_rub, 0),
                "profit_cny": round(tier_profit, 2),
                "profit_rate": round(tier_rate, 3),
            })

        return ProfitResult(
            sell_price_rub=sell_price_rub,
            sell_price_cny=sell_price_cny,
            total_cost_cny=total_cost,
            profit_cny=profit,
            profit_rate=profit_rate,
            verdict=verdict,
            mode=cfg.mode,
            cost_breakdown={
                "purchase": purchase_price_cny,
                "domestic_shipping": cfg.domestic_shipping_cny,
                "first_mile": first_mile_cny,
                "consolidation": cfg.consolidation_cny,
                "warehouse": cfg.warehouse_cny,
                "fx_loss": fx_loss_cny,
                "commission": commission_cny,
                "ad_reserve": ad_reserve_cny,
                "return_loss": return_loss_cny,
            },
            price_tiers=tiers,
            fx_rate_used=cfg.rub_to_cny,
            platform=cfg.platform,
        )


    # ──────────────────────────────────────────────
    # 反推：给定采购成本 + 目标毛利 → 该在 Ozon 设的 CNY 售价
    # （跨境账户按 CNY 结算，卖家直接设 CNY 价；买家看到的卢布由 Ozon 汇率换算）
    # ──────────────────────────────────────────────
    def price_for_margin(
        self,
        purchase_price_cny: float,
        weight_g: float,
        target_margin: float = 0.30,
        commission_rate: Optional[float] = None,
        round_to: int = 1,
    ) -> Dict[str, Any]:
        """求达到 target_margin 所需的 CNY 售价（账户结算币）。

        毛利率 = (S − 固定成本 − S×变动费率) / S = target
          → S = 固定成本 / (1 − 变动费率 − target)
        固定成本/变动费率口径与 calculate() 完全一致（同费率、同模式）。
        返回 {sell_price_cny, target_margin, fixed_cost_cny, variable_rate,
              implied_buyer_rub（买家约付卢布）, breakdown, feasible}。
        """
        cfg = self.cfg
        commission = commission_rate if commission_rate is not None else cfg.commission_rate

        first_mile_cny = (weight_g / 1000.0) * cfg.first_mile_per_kg_cny * cfg.first_mile_factor
        fx_loss_cny = purchase_price_cny * cfg.fx_loss_rate
        fixed_cost = (purchase_price_cny + cfg.domestic_shipping_cny + first_mile_cny
                      + fx_loss_cny + cfg.consolidation_cny + cfg.warehouse_cny)
        var_rate = commission + cfg.ad_reserve_rate + cfg.return_loss_rate

        denom = 1.0 - var_rate - target_margin
        if denom <= 0:
            return {"feasible": False,
                    "reason": f"变动费率{var_rate:.0%}+目标毛利{target_margin:.0%}≥100%，无解",
                    "fixed_cost_cny": round(fixed_cost, 2), "variable_rate": round(var_rate, 4)}

        sell_cny = fixed_cost / denom
        if round_to and round_to > 1:
            import math
            sell_cny = math.ceil(sell_cny / round_to) * round_to
        implied_rub = (sell_cny / cfg.rub_to_cny) if cfg.rub_to_cny > 0 else None

        return {
            "feasible": True,
            "sell_price_cny": round(sell_cny, 2),
            "target_margin": target_margin,
            "fixed_cost_cny": round(fixed_cost, 2),
            "variable_rate": round(var_rate, 4),
            "implied_buyer_rub": round(implied_rub, 0) if implied_rub else None,
            "fx_rate_used": cfg.rub_to_cny,
            "mode": cfg.mode,
            "platform": cfg.platform,
            "breakdown": {
                "purchase": round(purchase_price_cny, 2),
                "domestic_shipping": cfg.domestic_shipping_cny,
                "first_mile": round(first_mile_cny, 2),
                "consolidation": cfg.consolidation_cny,
                "warehouse": cfg.warehouse_cny,
                "fx_loss": round(fx_loss_cny, 2),
            },
        }


# 模块级便捷函数（保留旧调用约定）
_default_calculator = ProfitCalculator()
_platform_calculators: Dict[str, "ProfitCalculator"] = {}


def calculate_profit(
    purchase_price_cny: float,
    sell_price_rub: float,
    weight_g: float,
    commission_rate: float = DEFAULT_COMMISSION_RATE,
    platform: Optional[str] = None,
) -> Dict[str, Any]:
    """快捷调用，返回 dict（旧 API 兼容）。

    platform 传了就用平台默认费率；不传保留 OZON 兼容。
    每个平台用单例 calculator 避免重复实例化。
    """
    if platform:
        p = platform.upper().strip()
        if p not in _platform_calculators:
            _platform_calculators[p] = ProfitCalculator(platform=p)
        calc = _platform_calculators[p]
        # 平台模式下用平台默认佣金（除非显式覆盖）
        commission_to_use = (
            commission_rate if commission_rate != DEFAULT_COMMISSION_RATE else None
        )
        result = calc.calculate(
            purchase_price_cny=purchase_price_cny,
            sell_price_rub=sell_price_rub,
            weight_g=weight_g,
            commission_rate=commission_to_use,
        )
    else:
        result = _default_calculator.calculate(
            purchase_price_cny=purchase_price_cny,
            sell_price_rub=sell_price_rub,
            weight_g=weight_g,
            commission_rate=commission_rate,
        )
    return result.to_dict()
