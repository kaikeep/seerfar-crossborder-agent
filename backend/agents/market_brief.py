# -*- coding: utf-8 -*-
"""
MarketBriefAgent — 每日市场简报 Agent（阶段一）

作用：给运营每天 1 条 100-200 字的"市场早报"
     基于 category_daily 全平台数据汇总分析

输出：
  - title: 今日简报标题
  - hot_categories: 今日机会类目（增长+跨境友好+退货低）
  - risk_categories: 风险类目（高退货/负增长）
  - market_summary: 一段话总结
  - actions: 今天建议做的 3 件事
"""
import sqlite3
from typing import Any, Dict, List, Optional
from datetime import date

from .base_agent import BaseAgent


class MarketBriefAgent(BaseAgent):
    REPORT_TYPE = "market_brief"
    DEFAULT_MODEL = "qwen3.5:latest"
    TEMPERATURE = 0.4

    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        return (
            f"你是一名俄罗斯 {prof.display_name} 跨境电商资深市场分析师。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            "【硬性规则】\n"
            "1. 你只能基于用户提供的当日类目数据做判断，不允许编造。\n"
            "2. 简报必须简洁，语气专业但接地气，像给老板做晨会汇报。\n"
            "3. 'hot_categories' 必须从用户数据里挑，引用真实增长率/退货率数据。\n"
            "4. 'risk_categories' 同样必须来自数据。\n"
            "5. 'actions' 是今天可执行的 3 件事，每条 ≤ 30 字。\n"
            f"6. 'actions' 需结合 {prof.display_name} 平台特性给出建议。\n"
            "7. 输出严格 JSON，中文，不要 markdown 包裹。"
        )

    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        platform = ctx.get("platform", "OZON")
        sd = ctx.get("snapshot_date", "")
        top_growth = ctx.get("top_growth", [])
        top_risk = ctx.get("top_risk", [])
        market_stats = ctx.get("market_stats", {})

        lines = [
            f"【{sd} {platform} 市场概览】",
            f"- 全平台类目数: {market_stats.get('total_categories', 0)}",
            f"- 平均销售额增长率: {(market_stats.get('avg_growth') or 0) * 100:.1f}%",
            f"- 平均退货率: {(market_stats.get('avg_return_rate') or 0) * 100:.1f}%",
            f"- 跨境友好类目数（跨境份额≥10%）: {market_stats.get('cross_border_friendly_count', 0)}",
        ]

        if top_growth:
            lines.append("\n【增长 Top 10 类目（增长率 + 销售额）】")
            for i, r in enumerate(top_growth, 1):
                lines.append(
                    f"{i}. {r['category_name']:12s}  "
                    f"销售额 {r['revenue']:>13,.0f}₽  "
                    f"增长 {(r.get('revenue_growth_rate') or 0)*100:>5.1f}%  "
                    f"跨境 {(r.get('cross_border_share') or 0)*100:>5.1f}%  "
                    f"退货 {(r.get('return_rate') or 0)*100:>5.1f}%"
                )

        if top_risk:
            lines.append("\n【高风险类目（退货高 或 负增长）】")
            for i, r in enumerate(top_risk, 1):
                lines.append(
                    f"{i}. {r['category_name']:12s}  "
                    f"退货 {(r.get('return_rate') or 0)*100:>5.1f}%  "
                    f"增长 {(r.get('revenue_growth_rate') or 0)*100:>5.1f}%"
                )

        lines.append(
            "\n\n请输出（严格 JSON）：\n"
            "{\n"
            '  "title": "今日简报标题（一句话）",\n'
            '  "market_summary": "今日市场总结（100-150 字）",\n'
            '  "hot_categories": [\n'
            '    {"name": "类目名", "reason": "为什么看好（引用数据）"}\n'
            "  ],\n"
            '  "risk_categories": [\n'
            '    {"name": "类目名", "reason": "为什么避雷"}\n'
            "  ],\n"
            '  "actions": ["今天该做的事1", "事2", "事3"]\n'
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务入口
    # ──────────────────────────────────────────────
    def brief(
        self,
        platform: str = "OZON",
        snapshot_date: Optional[str] = None,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        sd = snapshot_date or date.today().isoformat()

        # 缓存
        if use_cache:
            cached = self.get_cached_report(platform, "_market", sd)
            if cached:
                return cached

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            # 增长 Top 10（要求增长率 > 0，销售额 > 100万）
            top_growth = conn.execute(
                "SELECT category_name, revenue, revenue_growth_rate, "
                "       cross_border_share, return_rate "
                "FROM category_daily "
                "WHERE platform=? AND snapshot_date=? "
                "  AND COALESCE(revenue, 0) > 1000000 "
                "  AND COALESCE(revenue_growth_rate, 0) > 0 "
                "ORDER BY revenue_growth_rate DESC LIMIT 10",
                (platform, sd),
            ).fetchall()

            # 风险 Top 10：退货率 ≥ 35% 或负增长 ≤ -20%
            top_risk = conn.execute(
                "SELECT * FROM category_daily "
                "WHERE platform=? AND snapshot_date=? "
                "  AND (return_rate >= 0.35 OR revenue_growth_rate <= -0.20) "
                "  AND COALESCE(revenue, 0) > 500000 "
                "ORDER BY revenue DESC LIMIT 10",
                (platform, sd),
            ).fetchall()

            # 市场统计
            stats = conn.execute(
                "SELECT "
                "  COUNT(*) AS total_categories, "
                "  AVG(revenue_growth_rate) AS avg_growth, "
                "  AVG(return_rate) AS avg_return_rate, "
                "  SUM(CASE WHEN cross_border_share >= 0.1 THEN 1 ELSE 0 END) AS cross_border_friendly_count "
                "FROM category_daily "
                "WHERE platform=? AND snapshot_date=?",
                (platform, sd),
            ).fetchone()
        finally:
            conn.close()

        if not top_growth and not top_risk:
            return {
                "status": "failed",
                "error": f"快照日 {sd} 没有 category_daily 数据，请先导入 Seerfar CSV",
            }

        ctx = {
            "platform": platform,
            "snapshot_date": sd,
            "category_id": "_market",   # 用 _market 作为占位（用于缓存）
            "top_growth": [dict(r) for r in top_growth],
            "top_risk": [dict(r) for r in top_risk],
            "market_stats": dict(stats) if stats else {},
        }
        return self.run(ctx)
