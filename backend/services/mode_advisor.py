# -*- coding: utf-8 -*-
"""
mode_advisor.py — 跨境 / 本土模式建议规则引擎

业务背景：
  - 跨境模式 (CROSSBORDER_FBP): 货在中国/集运仓，每单跟单发货。
    适合新品测试、轻小件、低评论数、需要快速验证市场的产品。
    优点：库存压力小，试错便宜。缺点：物流时效慢（7-14 天）。

  - 本土模式 (DOMESTIC_FBS): 提前备货到俄罗斯本土仓，本土仓直发买家。
    适合已验证爆品、稳定复购、高毛利、退货率低的产品。
    优点：3 天到货，转化高。缺点：压货资金风险，滞销风险。

  - UNDECIDED: 信号矛盾或数据不足，留人工判断。

规则不依赖 DB，纯函数；可以从 selection CSV / SQLite candidate 两种数据源调用。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


# ─────────────────────────────────────────────
# 常量阈值（集中放，便于调参）
# ─────────────────────────────────────────────

# 跨境上限（超过这些就别走跨境了，物流不划算）
CROSSBORDER_MAX_WEIGHT_G = 1500      # 1.5 kg 是跨境物流性价比的拐点
CROSSBORDER_MAX_VOLUME_L = 8.0       # 8 L 以上跨境运费会吃掉利润

# 本土"已验证"门槛（要么已经卖过，要么市场信号非常强）
DOMESTIC_MIN_DAYS_ON_SHELF = 30      # 上架满 30 天才有"稳定"判断的数据
DOMESTIC_MAX_RETURN_RATE = 25.0      # 退货率高于这个不适合压货
DOMESTIC_MIN_REVIEWS = 1500          # 市场已有大量评论 = 需求被验证
DOMESTIC_MIN_DAILY_SALES = 5         # 日销 < 5 不值得压货

# 必须 UNDECIDED 的硬条件
HARD_UNDECIDED_RETURN_RATE = 45.0    # 退货率太高，哪种模式都危险
HARD_UNDECIDED_WEIGHT_G = 5000       # 5 kg 以上单独评估，两种模式都有挑战


# ─────────────────────────────────────────────
# 输入 / 输出
# ─────────────────────────────────────────────

@dataclass
class ModeInput:
    """
    模式判定的输入。所有字段可选（None 表示不知道，规则会容错）。

    Numeric percent fields (return_rate / revenue_growth / gross_margin) 都用
    "百分点"表示：35.0 表示 35%，不是 0.35。
    """
    # 基础物理属性
    weight_g: Optional[float] = None
    volume_l: Optional[float] = None

    # 市场信号（来自 Seerfar 同类目数据）
    reviews: Optional[float] = None              # 评论数（市场成熟度信号）
    revenue_growth: Optional[float] = None       # 销售额增长率（百分点）
    return_rate: Optional[float] = None          # 退货率（百分点）
    monthly_sales: Optional[float] = None        # 同类目月销量
    grade: Optional[str] = None                  # A+/A/B/C/D (与 category_scorer.score_level 对齐)

    # 候选自身信号（已上架后才有）
    days_on_shelf: Optional[float] = None
    daily_sales: Optional[float] = None
    gross_margin: Optional[float] = None         # 毛利率（百分点）

    # 类目背景
    is_seasonal: bool = False
    is_brand_dominated: bool = False             # 头部品牌集中


@dataclass
class ModeAdvice:
    mode: str                                     # CROSSBORDER_FBP / DOMESTIC_FBS / UNDECIDED
    confidence: float                             # 0 ~ 1
    reason: str                                   # 一句话给运营看
    signals: dict = field(default_factory=dict)   # 命中的规则名 → 详情，便于追溯

    @property
    def emoji(self) -> str:
        return {"CROSSBORDER_FBP": "🌐", "DOMESTIC_FBS": "🏠"}.get(self.mode, "❓")

    @property
    def display_name(self) -> str:
        return {"CROSSBORDER_FBP": "跨境测试", "DOMESTIC_FBS": "本土备货", "UNDECIDED": "待定"}.get(self.mode, "未知")

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "emoji": self.emoji,
            "display_name": self.display_name,
            "confidence": round(self.confidence, 2),
            "reason": self.reason,
            "signals": self.signals,
        }


# ─────────────────────────────────────────────
# 主函数
# ─────────────────────────────────────────────

def advise(input: ModeInput) -> ModeAdvice:
    """
    打分制：每条规则给两个模式 +/- 分，最后比较得分。

    硬规则（直接 UNDECIDED）：
      - 退货率 > 45%
      - 重量 > 5 kg
      - 头部品牌垄断（既不适合新品测试也不适合放量）
    """
    signals = {}

    # ── 硬条件检查 ──
    if input.return_rate is not None and input.return_rate > HARD_UNDECIDED_RETURN_RATE:
        return ModeAdvice(
            mode="UNDECIDED",
            confidence=0.9,
            reason=f"退货率 {input.return_rate:.0f}% 太高，跨境本土都危险，建议人工评估",
            signals={"hard_return_rate": input.return_rate},
        )

    if input.weight_g is not None and input.weight_g > HARD_UNDECIDED_WEIGHT_G:
        return ModeAdvice(
            mode="UNDECIDED",
            confidence=0.85,
            reason=f"单件 {input.weight_g/1000:.1f} kg 太重，跨境运费贵 / 本土仓储贵，需算单独账",
            signals={"hard_weight": input.weight_g},
        )

    if input.is_brand_dominated:
        return ModeAdvice(
            mode="UNDECIDED",
            confidence=0.7,
            reason="头部品牌集中度高，新进入者两种模式都难破局",
            signals={"hard_brand_dominated": True},
        )

    # ── 软规则打分 ──
    cross_score = 0.0
    local_score = 0.0

    # 重量轻 → 跨境友好
    if input.weight_g is not None:
        if input.weight_g <= 500:
            cross_score += 2
            signals["light_weight"] = f"{input.weight_g:.0f}g ≤ 500g"
        elif input.weight_g <= CROSSBORDER_MAX_WEIGHT_G:
            cross_score += 1
            signals["medium_weight"] = f"{input.weight_g:.0f}g ≤ {CROSSBORDER_MAX_WEIGHT_G}g"
        else:
            local_score += 1
            signals["heavy_better_local"] = f"{input.weight_g:.0f}g 跨境不划算"

    # 体积小 → 跨境友好
    if input.volume_l is not None:
        if input.volume_l <= 3:
            cross_score += 1
            signals["small_volume"] = f"{input.volume_l:.1f}L ≤ 3L"
        elif input.volume_l > CROSSBORDER_MAX_VOLUME_L:
            local_score += 1
            signals["large_volume"] = f"{input.volume_l:.1f}L > {CROSSBORDER_MAX_VOLUME_L}L"

    # 评论数：少 = 新机会（跨境测） / 多 = 市场成熟（本土备货）
    if input.reviews is not None:
        if input.reviews < 500:
            cross_score += 2
            signals["fresh_market"] = f"评论 {int(input.reviews)} < 500，新机会"
        elif input.reviews < DOMESTIC_MIN_REVIEWS:
            cross_score += 1
            signals["growing_market"] = f"评论 {int(input.reviews)}，市场还在成长"
        else:
            local_score += 2
            signals["mature_market"] = f"评论 {int(input.reviews)} ≥ {DOMESTIC_MIN_REVIEWS}，市场已验证"

    # 增长率：高增长 → 跨境抢窗口
    if input.revenue_growth is not None:
        if input.revenue_growth >= 50:
            cross_score += 2
            signals["high_growth"] = f"销售额增长 +{input.revenue_growth:.0f}%，窗口期"
        elif input.revenue_growth >= 15:
            cross_score += 1
            signals["positive_growth"] = f"销售额增长 +{input.revenue_growth:.0f}%"
        elif input.revenue_growth < 0:
            local_score += 1
            signals["negative_growth"] = f"销售额下滑 {input.revenue_growth:.0f}%，谨慎"

    # 退货率低 → 本土放量友好
    if input.return_rate is not None:
        if input.return_rate < 15:
            local_score += 2
            signals["low_return"] = f"退货 {input.return_rate:.0f}% < 15%，本土放量安全"
        elif input.return_rate < DOMESTIC_MAX_RETURN_RATE:
            local_score += 1
            signals["moderate_return"] = f"退货 {input.return_rate:.0f}%，可接受"
        else:
            cross_score += 1
            signals["high_return_avoid_local"] = f"退货 {input.return_rate:.0f}%，不要压本土仓"

    # 高毛利 → 跨境也吃得下物流成本
    if input.gross_margin is not None:
        if input.gross_margin >= 40:
            cross_score += 1
            local_score += 1
            signals["high_margin"] = f"毛利 {input.gross_margin:.0f}%，两种模式都行"
        elif input.gross_margin < 20:
            local_score += 1  # 低毛利下跨境运费吃利润，更适合本土走量
            signals["thin_margin"] = f"毛利 {input.gross_margin:.0f}%，跨境运费会吃掉利润"

    # 候选自身已验证 → 强烈推 DOMESTIC
    if input.days_on_shelf is not None and input.days_on_shelf >= DOMESTIC_MIN_DAYS_ON_SHELF:
        local_score += 2
        signals["validated_shelf_time"] = f"上架 {input.days_on_shelf:.0f} 天 ≥ {DOMESTIC_MIN_DAYS_ON_SHELF} 天"

    if input.daily_sales is not None and input.daily_sales >= DOMESTIC_MIN_DAILY_SALES:
        local_score += 2
        signals["stable_daily_sales"] = f"日销 {input.daily_sales:.1f} ≥ {DOMESTIC_MIN_DAILY_SALES}"

    # 季节性 → 跨境更灵活，本土容易压库存
    if input.is_seasonal:
        cross_score += 1
        signals["seasonal_avoid_local"] = "季节性强，跨境更灵活"

    # 评分 A/A+ 但还没上架 → 多半是新品 → 跨境优先
    if input.grade in ("A", "A+") and input.days_on_shelf is None:
        cross_score += 1
        signals["a_grade_new"] = "A 级新品，先跨境验证"

    # ── 决策 ──
    spread = abs(cross_score - local_score)
    if spread < 1.5:
        return ModeAdvice(
            mode="UNDECIDED",
            confidence=0.5,
            reason=f"信号不明确（跨境 {cross_score:.1f} vs 本土 {local_score:.1f}），建议人工评估",
            signals=signals,
        )

    if cross_score > local_score:
        mode = "CROSSBORDER_FBP"
        # 信心 = 分差 / 最大可能分差（约 8）
        confidence = min(1.0, 0.55 + spread / 12)
        # 找最关键的一条理由
        key = _pick_top_reason(signals, prefer=["light_weight", "fresh_market", "high_growth", "a_grade_new"])
        reason = signals.get(key, f"跨境信号占优 ({cross_score:.1f} vs {local_score:.1f})")
        return ModeAdvice(mode=mode, confidence=confidence, reason=reason, signals=signals)
    else:
        mode = "DOMESTIC_FBS"
        confidence = min(1.0, 0.55 + spread / 12)
        key = _pick_top_reason(signals, prefer=[
            "validated_shelf_time", "stable_daily_sales",
            "mature_market", "low_return",
        ])
        reason = signals.get(key, f"本土信号占优 ({local_score:.1f} vs {cross_score:.1f})")
        return ModeAdvice(mode=mode, confidence=confidence, reason=reason, signals=signals)


def _pick_top_reason(signals: dict, prefer: list) -> Optional[str]:
    for key in prefer:
        if key in signals:
            return key
    # 退而求其次：取第一个
    return next(iter(signals), None) if signals else None


# ─────────────────────────────────────────────
# 便捷适配器：从字典直接调
# ─────────────────────────────────────────────

def advise_from_dict(d: dict) -> ModeAdvice:
    """
    适配 build_selection_data 那种 dict 数据源。
    自动从可能存在的字段名映射到 ModeInput。
    """
    return advise(ModeInput(
        weight_g=d.get("weight_g") or d.get("avg_weight_g"),
        volume_l=d.get("volume_l") or d.get("avg_volume_l"),
        reviews=d.get("reviews") or d.get("review_count") or d.get("avg_reviews"),
        revenue_growth=d.get("revenue_growth") or d.get("sales_growth"),
        return_rate=d.get("return_rate"),
        monthly_sales=d.get("sales") or d.get("monthly_sales"),
        grade=d.get("grade"),
        days_on_shelf=d.get("days_on_shelf"),
        daily_sales=d.get("daily_sales"),
        gross_margin=d.get("gross_margin"),
        is_seasonal=bool(d.get("is_seasonal", False)),
        is_brand_dominated=bool(d.get("is_brand_dominated", False)),
    ))
