# -*- coding: utf-8 -*-
"""
KeywordSuggestionAgent — 关键词运营建议 Agent（阶段一）

作用：基于类目真实关键词数据，给出：
  - 核心词 / 长尾词 / 风险词分类
  - 标题模板（嵌入高搜索量词）
  - 广告投放词建议
  - 侵权 / 品牌避雷词

数据源：
  - category_keyword_daily  类目热搜词
  - category_tree           类目信息
"""
import sqlite3
from typing import Any, Dict, Optional

from .base_agent import BaseAgent


class KeywordSuggestionAgent(BaseAgent):
    REPORT_TYPE = "keyword_suggestion"
    TEMPERATURE = 0.3

    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        return (
            f"你是一名俄罗斯 {prof.display_name} 平台 SEO + 广告投放专家。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            "【硬性规则】\n"
            "1. 你只能基于用户提供的真实关键词数据分析，不允许编造俄语词。\n"
            "2. 'core_keywords' 取月搜热度 Top 5 的词。\n"
            "3. 'long_tail_keywords' 取长尾词（搜索量中等但增长快 或 退货低）。\n"
            "4. 'risk_keywords' 是高退货、高竞争或品牌词（避免侵权）。\n"
            "5. 'title_template' 用俄语写，必须嵌入至少 3 个真实核心词。\n"
            "6. 输出严格 JSON，中文备注 + 俄语关键词，不要 markdown 包裹。"
        )

    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        cat = ctx.get("category", {})
        keywords = ctx.get("keywords", [])

        lines = [
            f"【类目: {cat.get('cn_title', '')} / {cat.get('ru_title', '')}】",
        ]

        if keywords:
            lines.append(f"\n【真实热搜词数据（Top {len(keywords)}）】")
            lines.append(f"{'排名':4s} {'关键词(俄/中)':40s} {'月搜':>10s} {'增长':>7s} {'均价':>7s} {'市场空间':>8s} {'退货':>6s}")
            for i, k in enumerate(keywords, 1):
                kw = (k.get('keyword') or '').replace('\n', ' / ')[:38]
                lines.append(
                    f"{i:<4d} {kw:40s} "
                    f"{k.get('monthly_search_heat') or 0:>10,} "
                    f"{(k.get('monthly_search_growth') or 0)*100:>6.0f}% "
                    f"{k.get('avg_price') or 0:>6.0f}₽ "
                    f"{k.get('market_space') or 0:>8.1f} "
                    f"{(k.get('return_rate') or 0)*100:>5.0f}%"
                )

        lines.append(
            "\n\n请输出（严格 JSON）：\n"
            "{\n"
            '  "core_keywords": [\n'
            '    {"keyword_ru": "俄语词", "monthly_search": 数字, "why": "为什么选"}\n'
            "  ],\n"
            '  "long_tail_keywords": [\n'
            '    {"keyword_ru": "俄语词", "monthly_search": 数字, "why": "..."}\n'
            "  ],\n"
            '  "risk_keywords": [\n'
            '    {"keyword_ru": "俄语词", "risk_type": "high_return / brand / spam", "note": "..."}\n'
            "  ],\n"
            '  "title_template_ru": "俄语标题模板（嵌入核心词）",\n'
            '  "ad_keywords": ["建议投放的俄语词1", "2", "3", "4", "5"],\n'
            '  "negative_keywords": ["建议排除的俄语词1", "2"],\n'
            '  "search_intent_summary": "类目搜索意图总结（中文，1-2 句）"\n'
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务入口
    # ──────────────────────────────────────────────
    def suggest(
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

            keywords = conn.execute(
                "SELECT keyword, monthly_search_heat, monthly_search_growth, "
                "       avg_price, market_space, return_rate, "
                "       sales, revenue, product_count, rival_count "
                "FROM category_keyword_daily "
                "WHERE platform=? AND category_id=? AND keyword NOT LIKE '#%' "  # 滤掉 hashtag 标签词
                "ORDER BY monthly_search_heat DESC LIMIT 30",
                (platform, category_id),
            ).fetchall()

            if not keywords:
                return {
                    "status": "failed",
                    "error": f"该类目暂无关键词数据。导入 Seerfar-Market*.csv 后再试。",
                }
        finally:
            conn.close()

        ctx = {
            "platform": platform,
            "category_id": category_id,
            "snapshot_date": snapshot_date,
            "category": dict(cat),
            "keywords": [dict(r) for r in keywords],
        }
        return self.run(ctx)
