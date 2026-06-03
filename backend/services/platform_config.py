# -*- coding: utf-8 -*-
"""
平台配置 — 统一管理 OZON / Wildberries 平台差异。

设计目的：把平台特性集中到一处，避免硬编码散落在 ProfitCalculator / Agent prompt / 文档里。

包含：
  - 平台显示名（中英文）
  - 默认佣金率（按主类目可覆盖）
  - 退货损耗率（俄罗斯电商退货率较高，WB 通常高于 Ozon）
  - 头程物流单价（按 kg）
  - 平台特性描述（注入到 Agent prompt）
  - 标题字符数限制（Ozon 200 / WB 60）
"""
from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class PlatformProfile:
    """单个平台的运营配置。"""
    code: str                    # OZON / WB
    display_name: str            # Ozon / Wildberries
    display_name_zh: str         # 平台中文名
    commission_rate: float       # 默认佣金率
    return_loss_rate: float      # 退货损耗率（影响利润）
    ad_reserve_rate: float       # 广告预留率
    first_mile_per_kg_cny: float # 头程物流单价（CNY/kg）
    fx_loss_rate: float          # 汇兑损耗率
    title_max_chars: int         # 商品标题字符上限
    title_recommend_chars: int   # 推荐标题长度
    bullet_count: int            # 卖点数
    image_count: int             # 主图数（含详情）
    prompt_traits: str           # 注入到 Agent prompt 的平台特性描述
    listing_rules: List[str]     # listing 强制规则


# ────────────────────────────────────────────────────────────────
# Ozon（俄罗斯第二大电商，仓配 + 跨境 FBP/FBS）
# ────────────────────────────────────────────────────────────────
OZON = PlatformProfile(
    code="OZON",
    display_name="Ozon",
    display_name_zh="奥宗",
    commission_rate=0.15,
    return_loss_rate=0.05,
    ad_reserve_rate=0.08,
    first_mile_per_kg_cny=35.0,
    fx_loss_rate=0.02,
    title_max_chars=200,
    title_recommend_chars=180,
    bullet_count=5,
    image_count=5,
    prompt_traits=(
        "Ozon 是俄罗斯最大跨境电商平台之一，仓配模式分 FBO / FBS / FBP，"
        "客单价中等偏高（300-3000₽ 主力区间），SEO 关注标题前 60 字符权重，"
        "卖点要求结构化，详情页支持图文混排。"
    ),
    listing_rules=[
        "标题 150-200 字符（含核心词 / 类目 / 关键属性 / 规格 / 适用人群）",
        "前 60 字符必须包含 1 个核心搜索词（曝光权重最高）",
        "卖点 5 条，结构 `关键词:解释` 强制",
        "详情 3 段（场景→信任→CTA）",
        "5 张图（主图/规格/场景/对比/背书）",
    ],
)

# ────────────────────────────────────────────────────────────────
# Wildberries（俄罗斯最大电商，强促销 + 高退货率）
# ────────────────────────────────────────────────────────────────
WB = PlatformProfile(
    code="WB",
    display_name="Wildberries",
    display_name_zh="瓦尔贝瑞",
    commission_rate=0.19,        # WB 佣金普遍高于 Ozon (15-25%)
    return_loss_rate=0.12,       # WB 退货率显著高于 Ozon（消费者免费试穿模式）
    ad_reserve_rate=0.10,        # 内部广告位竞争更激烈
    first_mile_per_kg_cny=32.0,  # WB 跨境头程略低（仓库布点更密）
    fx_loss_rate=0.02,
    title_max_chars=60,          # WB 标题字符数硬限制 60
    title_recommend_chars=55,
    bullet_count=5,
    image_count=8,               # WB 主图允许 8 张甚至更多
    prompt_traits=(
        "Wildberries (WB) 是俄罗斯第一大电商平台，用户对低价、促销和包邮高度敏感，"
        "客单价偏低（100-2000₽ 主力），退货率高（服饰类常 20%+），"
        "标题字符严格限制 60，卡片图必须吸引点击，"
        "促销机制（红色横幅、SPP 折扣）是核心曝光位。"
    ),
    listing_rules=[
        "标题 ≤60 字符，前 30 字符必须含核心搜索词",
        "强调促销与低价感（标题含 `Скидка` / `Хит` / `Тренд` 等触发词）",
        "卖点 5 条，每条 ≤80 字符（移动端阅读为主）",
        "详情 2 段（核心利益→信任背书），不要长篇",
        "8 张图（主图/细节×3/穿搭场景/规格/对比/退换说明）",
    ],
)


# ────────────────────────────────────────────────────────────────
# 注册表 + 查询接口
# ────────────────────────────────────────────────────────────────
_PROFILES: Dict[str, PlatformProfile] = {
    "OZON": OZON,
    "WB": WB,
}

SUPPORTED_PLATFORMS = list(_PROFILES.keys())


def get_profile(platform: str) -> PlatformProfile:
    """根据平台代码取配置，未知平台回退到 OZON。"""
    if not platform:
        return OZON
    p = platform.upper().strip()
    return _PROFILES.get(p, OZON)


def is_supported(platform: str) -> bool:
    return (platform or "").upper().strip() in _PROFILES


def all_profiles() -> List[PlatformProfile]:
    """返回所有平台配置，用于前端展示 / 批处理。"""
    return list(_PROFILES.values())


def platform_display(platform: str) -> str:
    """OZON → Ozon, WB → Wildberries"""
    return get_profile(platform).display_name
