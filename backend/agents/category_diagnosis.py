# -*- coding: utf-8 -*-
"""
类目诊断 Agent
作用：判断某个类目是否值得做，输出 opportunity_level / 原因 / 风险 / 下一步动作
"""
import sqlite3
from typing import Dict, Any, Optional

from .base_agent import BaseAgent


class CategoryDiagnosisAgent(BaseAgent):
    REPORT_TYPE = "category_diagnosis"
    DEFAULT_MODEL = "qwen3.5:latest"
    TEMPERATURE = 0.3

    # ──────────────────────────────────────────────
    # Prompts
    # ──────────────────────────────────────────────
    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        return (
            f"你是一名俄罗斯 {prof.display_name} 跨境电商高级选品运营专家。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            "【硬性规则】\n"
            "1. 你只能基于用户提供的类目数据进行判断，不允许编造任何数据。\n"
            "2. 你不允许重新计算销售额、增长率、退货率等数字。\n"
            "3. 每个结论必须能对应到输入数据里的具体字段。\n"
            "4. 如果数据不足（比如没有今日经营指标），必须明确说\"等待每日数据接入\"，"
            "并基于类目层级、跨境可售性、费率范围、子类目数量给出初步方向判断。\n"
            "5. 输出必须是合法 JSON，符合用户指定的 schema。\n"
            "6. 中文输出，语气直接专业，不要废话。\n"
            "7. 不要使用 markdown 代码块。直接输出 JSON。\n"
            "8. 一级类目（L1）只判断方向，不要给「建议测品」这类决策；"
            "二级（L2）判断赛道；三级（L3）才能决定能否上品。"
        )

    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        cat = ctx.get("category", {}) or {}
        metrics = ctx.get("metrics") or {}
        score = ctx.get("score") or {}

        level = cat.get("level") or 0
        level_label = {1: "一级方向", 2: "二级赛道", 3: "三级选品"}.get(level, "未知")

        lines = [
            "【类目基础信息】",
            f"- 平台: {cat.get('platform', 'OZON')}",
            f"- 中文名: {cat.get('cn_title', '')}",
            f"- 俄文名: {cat.get('ru_title', '')}",
            f"- 完整路径: {cat.get('path_cn', '')}",
            f"- 层级: L{level}（{level_label}）",
            f"- 跨境可售: {'是' if cat.get('cross_border_sellable') else '否'}",
            f"- 已禁用: {'是' if cat.get('disabled') else '否'}",
            f"- 子类目数量: {cat.get('children_count', 0)}",
        ]

        # 费率信息（如果有）
        fbo = cat.get("fbo_fee")
        fbs = cat.get("fbs_fee")
        cb_fee = cat.get("cb_fbp_fee_range")
        if fbo or fbs or cb_fee:
            lines.append("\n【平台费率】")
            if fbo: lines.append(f"- FBO 费率: {fbo}")
            if fbs: lines.append(f"- FBS 费率: {fbs}")
            if cb_fee: lines.append(f"- 跨境 FBP 费率范围: {cb_fee}")

        # 今日经营指标
        if metrics:
            lines.append("\n【今日经营指标】")
            field_map = [
                ("revenue", "销售额"),
                ("sales", "销量"),
                ("revenue_growth_rate", "销售额增长率"),
                ("sales_growth_rate", "销量增长率"),
                ("cross_border_share", "跨境份额"),
                ("revenue_share", "销售额占比"),
                ("return_rate", "退货取消率"),
                ("rival_count", "竞对数"),
                ("product_count", "竞品数"),
                ("brand_count", "品牌数"),
                ("avg_price", "平均价格(₽)"),
                ("avg_rating", "平均评分"),
                ("seasonality", "季节性"),
            ]
            for k, label in field_map:
                v = metrics.get(k)
                if v is not None and v != "":
                    lines.append(f"- {label}: {v}")
        else:
            lines.append("\n【今日经营指标】暂无（每日数据抓取尚未接入，请基于类目本身特征判断）")

        # 评分（如果规则层已计算）
        if score:
            lines.append("\n【系统评分】")
            for k, label in [
                ("opportunity_score", "机会分"),
                ("risk_score", "风险分"),
                ("opportunity_level", "机会等级"),
                ("tags", "标签"),
            ]:
                v = score.get(k)
                if v is not None:
                    lines.append(f"- {label}: {v}")

        # 输出格式说明
        lines.append(
            "\n\n请严格按以下 JSON 格式输出（直接输出，不要用 markdown 包裹）：\n\n"
            "{\n"
            '  "conclusion": "一句话核心结论",\n'
            '  "opportunity_level": "A+/A/B/C/D/数据不足",\n'
            '  "suitable_for": ["适合的卖家类型或场景"],\n'
            '  "not_suitable_for": ["不适合的场景"],\n'
            '  "key_reasons": ["原因1（必须引用数据）", "原因2"],\n'
            '  "risk_points": ["风险点1", "风险点2"],\n'
            '  "next_actions": ["下一步可执行动作1", "动作2"]\n'
            "}"
        )

        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务方法：根据 category_id 自动查数据库
    # ──────────────────────────────────────────────
    def diagnose_by_id(
        self,
        platform: str,
        category_id: str,
        snapshot_date: Optional[str] = None,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """根据 category_id 自动构造 context 并运行诊断。"""

        # 缓存优先
        if use_cache and snapshot_date:
            cached = self.get_cached_report(platform, category_id, snapshot_date)
            if cached:
                return cached

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()

        tree_row = c.execute(
            "SELECT * FROM category_tree WHERE platform=? AND category_id=?",
            (platform, category_id),
        ).fetchone()
        if not tree_row:
            conn.close()
            return {
                "status": "failed",
                "error": f"类目不存在: {platform} / {category_id}",
            }

        metrics_row = None
        score_row = None
        if snapshot_date:
            metrics_row = c.execute(
                "SELECT * FROM category_daily WHERE platform=? AND category_id=? AND snapshot_date=?",
                (platform, category_id, snapshot_date),
            ).fetchone()
            score_row = c.execute(
                "SELECT * FROM analysis_category_score WHERE platform=? AND category_id=? AND snapshot_date=?",
                (platform, category_id, snapshot_date),
            ).fetchone()
        conn.close()

        context = {
            "platform": platform,
            "snapshot_date": snapshot_date,
            "category_id": category_id,
            "category": dict(tree_row),
            "metrics": dict(metrics_row) if metrics_row else None,
            "score": dict(score_row) if score_row else None,
        }

        return self.run(context)
