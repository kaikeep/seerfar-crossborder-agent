# -*- coding: utf-8 -*-
"""
CategoryStrategyAgent — L3 类目运营策略 Agent（阶段一）

作用：给某个具体 L3 类目，结合该类目的实际市场+竞品+关键词数据，
     给出"该不该做 / 做的话怎么打"的策略建议

数据源：
  - category_daily         市场容量、增长、退货、跨境
  - seller_top100_daily    Top 商家结构（CR10、价格带、品牌集中度）
  - category_keyword_daily 热搜关键词（流量入口）
  - analysis_category_score 评分（如有）
"""
import sqlite3
from typing import Any, Dict, Optional

from .base_agent import BaseAgent


class CategoryStrategyAgent(BaseAgent):
    REPORT_TYPE = "category_strategy"
    TEMPERATURE = 0.3

    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        return (
            f"你是一名俄罗斯 {prof.display_name} 跨境电商类目运营总监。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            "【硬性规则】\n"
            "1. 你只能基于用户给的数据判断，不允许编造。\n"
            "2. 必须给出明确决策：'重点投入' / '谨慎进入' / '不建议进入'。\n"
            "3. 价格策略要给具体卢布数（基于真实平均价、Top10 价格带）。\n"
            "4. 选品方向要具体到子品类或卖点，不要笼统。\n"
            f"5. 价格定位需考虑 {prof.display_name} 平台客单价特性。\n"
            "6. 输出严格 JSON，中文，不要 markdown 包裹。"
        )

    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        cat = ctx.get("category", {})
        metric = ctx.get("metric") or {}
        top_sellers = ctx.get("top_sellers", [])
        top_keywords = ctx.get("top_keywords", [])

        lines = [
            "【目标类目】",
            f"- 类目: {cat.get('cn_title', '')} / {cat.get('ru_title', '')}",
            f"- 完整路径: {cat.get('path_cn', '')}",
            f"- 层级: L{cat.get('level', '?')}",
            f"- 跨境可售: {'是' if cat.get('cross_border_sellable') else '否'}",
        ]

        if metric:
            lines.append(
                "\n【市场数据】\n"
                f"- 月销售额: {(metric.get('revenue') or 0):,.0f} ₽（增长 {(metric.get('revenue_growth_rate') or 0)*100:.1f}%）\n"
                f"- 月销量: {metric.get('sales') or 0:,}\n"
                f"- 平均价: {metric.get('avg_price') or 0:.0f} ₽\n"
                f"- 平均评分: {metric.get('avg_rating') or '?'}\n"
                f"- 跨境份额: {(metric.get('cross_border_share') or 0)*100:.1f}%\n"
                f"- 退货率: {(metric.get('return_rate') or 0)*100:.1f}%\n"
                f"- 竞对数: {metric.get('rival_count') or '?'}\n"
                f"- 品牌数: {metric.get('brand_count') or '?'}\n"
                f"- 季节性: {metric.get('seasonality') or '?'}"
            )

        if top_sellers:
            lines.append(f"\n【Top {len(top_sellers)} 竞品（按销售额）】")
            for i, p in enumerate(top_sellers, 1):
                lines.append(
                    f"{i}. {(p.get('title') or '')[:50]:50s}  "
                    f"售价 {p.get('price') or 0:.0f}₽  "
                    f"销售额 {p.get('revenue') or 0:,.0f}₽  "
                    f"毛利 {(p.get('gross_margin') or 0)*100:.0f}%  "
                    f"退货 {(p.get('return_rate') or 0)*100:.0f}%"
                )

        if top_keywords:
            lines.append(f"\n【Top {len(top_keywords)} 热搜词（按月搜热度）】")
            for i, k in enumerate(top_keywords, 1):
                kw = (k.get('keyword') or '').split('\n')[0]
                lines.append(
                    f"{i}. {kw:30s}  "
                    f"月搜 {k.get('monthly_search_heat') or 0:,}  "
                    f"增长 {(k.get('monthly_search_growth') or 0)*100:.0f}%"
                )

        lines.append(
            "\n\n请输出（严格 JSON）：\n"
            "{\n"
            '  "decision": "重点投入 / 谨慎进入 / 不建议进入",\n'
            '  "decision_reason": "为什么这么定（引用数据）",\n'
            '  "target_segments": ["建议主打的子品类或卖点1", "2"],\n'
            '  "price_strategy": {\n'
            '    "entry_price_rub": 数字,\n'
            '    "premium_price_rub": 数字,\n'
            '    "reason": "为什么这么定价"\n'
            '  },\n'
            '  "competitive_landscape": "竞争格局描述（CR10 集中度、品牌结构）",\n'
            '  "keyword_strategy": "关键词运营建议",\n'
            '  "risks": ["风险点1", "2"],\n'
            '  "next_actions": ["下一步动作1", "2", "3"]\n'
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务入口
    # ──────────────────────────────────────────────
    def strategy(
        self,
        platform: str,
        category_id: str,
        snapshot_date: Optional[str] = None,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        if use_cache and snapshot_date:
            cached = self.get_cached_report(platform, category_id, snapshot_date)
            if cached:
                return cached

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cat = conn.execute(
                "SELECT * FROM category_tree WHERE platform=? AND category_id=?",
                (platform, category_id),
            ).fetchone()
            if not cat:
                return {"status": "failed", "error": f"类目不存在: {category_id}"}

            metric = None
            if snapshot_date:
                metric = conn.execute(
                    "SELECT * FROM category_daily "
                    "WHERE platform=? AND category_id=? AND snapshot_date=?",
                    (platform, category_id, snapshot_date),
                ).fetchone()
            if not metric:
                # 退而求其次取最新一天
                metric = conn.execute(
                    "SELECT * FROM category_daily "
                    "WHERE platform=? AND category_id=? "
                    "ORDER BY snapshot_date DESC LIMIT 1",
                    (platform, category_id),
                ).fetchone()

            top_sellers = conn.execute(
                "SELECT title, price, revenue, gross_margin, return_rate, brand, shop "
                "FROM seller_top100_daily "
                "WHERE platform=? AND category_id=? "
                "ORDER BY revenue DESC LIMIT 10",
                (platform, category_id),
            ).fetchall()

            top_keywords = conn.execute(
                "SELECT keyword, monthly_search_heat, monthly_search_growth, avg_price "
                "FROM category_keyword_daily "
                "WHERE platform=? AND category_id=? AND keyword NOT LIKE '#%' "  # 滤掉 hashtag 标签词
                "ORDER BY monthly_search_heat DESC LIMIT 10",
                (platform, category_id),
            ).fetchall()
        finally:
            conn.close()

        ctx = {
            "platform": platform,
            "category_id": category_id,
            "snapshot_date": snapshot_date,
            "category": dict(cat),
            "metric": dict(metric) if metric else None,
            "top_sellers": [dict(r) for r in top_sellers],
            "top_keywords": [dict(r) for r in top_keywords],
        }
        return self.run(ctx)
