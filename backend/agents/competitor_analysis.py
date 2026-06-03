# -*- coding: utf-8 -*-
"""
CompetitorAnalysisAgent — 竞品深度拆解 Agent（阶段一）

作用：对某 L3 类目的 Top100 商品做深度分析
     发现：价格带分布 / 卖家集中度 / 高毛利特征 / 痛点机会

数据源：
  - seller_top100_daily   该类目 Top100 商品
  - category_daily        该类目整体数据（参考）
"""
import sqlite3
from typing import Any, Dict, Optional

from .base_agent import BaseAgent


class CompetitorAnalysisAgent(BaseAgent):
    REPORT_TYPE = "competitor_analysis"
    DEFAULT_MODEL = "qwen3.5:latest"
    TEMPERATURE = 0.3

    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        return (
            f"你是一名俄罗斯 {prof.display_name} 跨境电商竞品分析专家。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            "【硬性规则】\n"
            "1. 你只能基于用户提供的真实 Top100 数据分析，不允许编造。\n"
            "2. 必须给出具体数字：价格带分布、CR10 集中度、平均毛利。\n"
            "3. 'differentiation_opportunities' 必须基于数据发现的痛点，比如：\n"
            "   - 某价格带有空缺\n"
            "   - 高销售额商品都有共同弱点（评分低/退货高）\n"
            "   - 某品牌垄断风险\n"
            "4. 输出严格 JSON，中文，不要 markdown 包裹。"
        )

    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        cat = ctx.get("category", {})
        metric = ctx.get("metric") or {}
        products = ctx.get("products", [])
        stats = ctx.get("stats", {})

        lines = [
            f"【类目: {cat.get('cn_title', '')} / {cat.get('ru_title', '')}】",
            f"路径: {cat.get('path_cn', '')}",
        ]

        if metric:
            lines.append(
                f"\n【类目市场数据】\n"
                f"- 月销售额: {(metric.get('revenue') or 0):,.0f} ₽\n"
                f"- 平均价: {metric.get('avg_price') or 0:.0f} ₽\n"
                f"- 退货率: {(metric.get('return_rate') or 0)*100:.1f}%\n"
                f"- 跨境份额: {(metric.get('cross_border_share') or 0)*100:.1f}%"
            )

        if stats:
            lines.append(
                f"\n【Top100 聚合统计】\n"
                f"- Top10 销售额合计: {stats.get('top10_revenue') or 0:,.0f} ₽\n"
                f"- Top10 占类目销售额: {(stats.get('top10_share') or 0)*100:.1f}%（CR10 集中度）\n"
                f"- Top100 平均售价: {stats.get('avg_price') or 0:.0f} ₽\n"
                f"- Top100 价格区间: {stats.get('min_price') or 0:.0f} - {stats.get('max_price') or 0:.0f} ₽\n"
                f"- Top100 平均毛利率: {(stats.get('avg_gross_margin') or 0)*100:.1f}%\n"
                f"- Top100 平均退货率: {(stats.get('avg_return_rate') or 0)*100:.1f}%\n"
                f"- 出现品牌数: {stats.get('brand_count') or '?'}\n"
                f"- 出现店铺数: {stats.get('shop_count') or '?'}"
            )

        if products:
            lines.append(f"\n【Top 15 商品（按销售额）】")
            for i, p in enumerate(products[:15], 1):
                lines.append(
                    f"{i}. {(p.get('title') or '')[:40]:40s} "
                    f"售价 {p.get('price') or 0:.0f}₽ "
                    f"销 {p.get('sales') or 0:,} "
                    f"营收 {p.get('revenue') or 0:,.0f}₽ "
                    f"毛利 {(p.get('gross_margin') or 0)*100:.0f}% "
                    f"退货 {(p.get('return_rate') or 0)*100:.0f}% "
                    f"评 {p.get('rating') or '?'} "
                    f"({p.get('shop') or '?'})"
                )

        lines.append(
            "\n\n请输出（严格 JSON）：\n"
            "{\n"
            '  "market_structure": {\n'
            '    "cr10_pct": 数字（0-100, Top10 销售额占比）,\n'
            '    "concentration_level": "高/中/低",\n'
            '    "dominant_player": "如有头部店铺名"\n'
            '  },\n'
            '  "price_bands": [\n'
            '    {"range": "0-500₽",   "product_count": N, "feature": "..."},\n'
            '    {"range": "500-1500₽", "product_count": N, "feature": "..."}\n'
            '  ],\n'
            '  "winner_patterns": ["头部商品共同特征1", "2"],\n'
            '  "common_weaknesses": ["头部商品共同弱点（机会点）1", "2"],\n'
            '  "title_keywords": ["头部标题高频词1", "2", "3", "4", "5"],\n'
            '  "differentiation_opportunities": ["差异化机会1", "2", "3"],\n'
            '  "risk_points": ["风险1", "2"]\n'
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务入口
    # ──────────────────────────────────────────────
    def analyze(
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

            metric = conn.execute(
                "SELECT * FROM category_daily "
                "WHERE platform=? AND category_id=? "
                "ORDER BY snapshot_date DESC LIMIT 1",
                (platform, category_id),
            ).fetchone()

            products_q = (
                "SELECT title, price, sales, revenue, gross_margin, return_rate, "
                "       rating, brand, shop, sales_growth_rate, revenue_growth_rate "
                "FROM seller_top100_daily "
                "WHERE platform=? AND category_id=? "
            )
            params = [platform, category_id]
            if snapshot_date:
                products_q += "AND snapshot_date=? "
                params.append(snapshot_date)
            products_q += "ORDER BY revenue DESC LIMIT 100"
            products = conn.execute(products_q, params).fetchall()

            if not products:
                return {"status": "failed", "error": f"该类目暂无 Top100 数据"}

            stats = conn.execute(
                """
                SELECT
                  AVG(price) AS avg_price,
                  MIN(price) AS min_price,
                  MAX(price) AS max_price,
                  AVG(gross_margin) AS avg_gross_margin,
                  AVG(return_rate) AS avg_return_rate,
                  COUNT(DISTINCT brand) AS brand_count,
                  COUNT(DISTINCT shop) AS shop_count
                FROM seller_top100_daily
                WHERE platform=? AND category_id=?
                """,
                (platform, category_id),
            ).fetchone()
            stats = dict(stats) if stats else {}

            # Top10 销售额 + CR10
            top10_rev = sum((p["revenue"] or 0) for p in products[:10])
            stats["top10_revenue"] = top10_rev
            if metric and metric["revenue"]:
                stats["top10_share"] = top10_rev / float(metric["revenue"])
        finally:
            conn.close()

        ctx = {
            "platform": platform,
            "category_id": category_id,
            "snapshot_date": snapshot_date,
            "category": dict(cat),
            "metric": dict(metric) if metric else None,
            "products": [dict(r) for r in products],
            "stats": stats,
        }
        return self.run(ctx)
