# -*- coding: utf-8 -*-
"""
SourcingReActAgent — 1688 找货源 ReAct Agent

输入：候选商品（俄语名/中文名/类目/目标售价）
输出：排序后的供应商候选清单（写入 supplier_candidate 表）

执行过程会自动记录到 sourcing_tool_call 表，可完整回放。
"""
import sqlite3
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from .react_base_agent import ReActBaseAgent
from tools.sourcing_tools import sourcing_registry, make_save_tool


class SourcingReActAgent(ReActBaseAgent):
    REPORT_TYPE = "sourcing_react"
    DEFAULT_MODEL = "qwen3.5:latest"
    TEMPERATURE = 0.2
    MAX_STEPS = 25                    # 完整跑完 2-3 个候选的全链路评估约需 18-22 步
    MAX_OBSERVATION_CHARS = 1500      # 比 base 默认值更紧，留更多空间给历史

    def __init__(self, db_path: str, **kwargs):
        # 绑定 save_sourcing_result 工具（需要 db_path）
        # 仅绑定一次：通过判断工具是否已注册
        if "save_sourcing_result" not in sourcing_registry.names():
            make_save_tool(db_path)
        super().__init__(db_path=db_path, registry=sourcing_registry, **kwargs)

    # ──────────────────────────────────────────────
    # 角色 prompt
    # ──────────────────────────────────────────────
    def build_role_prompt(self) -> str:
        return (
            "你是一名 1688 跨境电商找货源专家。\n\n"
            "你的目标：根据用户给出的目标商品信息，通过调用工具，"
            "在 1688 上找到 **2-3 个** 最合适的供应商候选，"
            "综合考虑相似度、供应商可靠性、利润空间。\n\n"
            "【关键策略：深度优先，不要广度优先】\n"
            "❌ 错误做法：对所有候选先全做 detail，再全做 similarity，再全做 supplier... → 步数浪费\n"
            "✅ 正确做法：选定一个候选后，连续完成它的 detail → similarity → supplier → profit，"
            "再切到下一个候选\n\n"
            "【推荐执行顺序（约 18-22 步）】\n"
            "Step 1     : generate_1688_keywords\n"
            "Step 2     : search_1688_products（结果太少时可换词重试一次）\n"
            "Step 3-6   : 候选 A 全套评估（parse_detail → compare_similarity → evaluate_supplier → calculate_profit）\n"
            "Step 7-10  : 候选 B 全套评估\n"
            "Step 11-14 : 候选 C 全套评估（可选，2 个候选也够）\n"
            "Step 15    : rank_sourcing_candidates（传入所有候选）\n"
            "Step 16    : save_sourcing_result（task_id 在用户输入的最后一行）\n"
            "Step 17    : Final Answer（输出 JSON）\n\n"
            "【硬性约束】\n"
            "- 只评估 2-3 个候选，不要贪多\n"
            "- 不要编造数据，必须基于工具实际返回\n"
            "- 不要跳过 save_sourcing_result\n"
            "- 最终 Final Answer 必须是合法 JSON，不要加 markdown 包裹\n"
            "- 每次只输出一个 Action，不要在一次回复里规划多个工具调用"
        )

    # ──────────────────────────────────────────────
    # 用户目标
    # ──────────────────────────────────────────────
    def build_user_goal(self, context: Dict[str, Any]) -> str:
        lines = [
            "【目标商品信息】",
            f"- 中文名: {context.get('product_name_cn', '')}",
            f"- 俄文名: {context.get('product_name_ru', '')}",
            f"- 类目: {context.get('target_category', '')}",
            f"- 目标售价（卢布）: {context.get('target_price_rub', 0)}",
            f"- 平台: {context.get('platform', 'OZON')}",
        ]
        if context.get("notes"):
            lines.append(f"- 备注: {context['notes']}")

        lines.append(
            "\n【期望输出（Final Answer 的 JSON schema）】\n"
            "{\n"
            '  "task_id": "...",\n'
            '  "decision": "整体决策结论（一句话）",\n'
            '  "best_candidates": [\n'
            '    {\n'
            '      "rank": 1,\n'
            '      "supplier_name": "...",\n'
            '      "product_title": "...",\n'
            '      "purchase_price_cny": 26,\n'
            '      "moq": 2,\n'
            '      "similarity_score": 0.86,\n'
            '      "supplier_score": 82,\n'
            '      "profit_rate": 0.38,\n'
            '      "recommendation": "适合首批小量测品",\n'
            '      "risk_points": ["..."]\n'
            '    }\n'
            '  ],\n'
            '  "next_actions": ["...", "..."]\n'
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 任务 ID
    # ──────────────────────────────────────────────
    def build_task_id(self, context: Dict[str, Any]) -> str:
        date_str = datetime.now().strftime("%Y%m%d")
        return f"src_{date_str}_{uuid.uuid4().hex[:8]}"

    # ──────────────────────────────────────────────
    # 任务开始 → 写入 sourcing_task
    # ──────────────────────────────────────────────
    def on_task_start(self, task_id: str, context: Dict[str, Any]):
        try:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                """
                INSERT INTO sourcing_task
                  (task_id, candidate_id, platform, product_name_cn, product_name_ru,
                   target_category, target_price_rub, status, current_step, model_name)
                VALUES (?,?,?,?,?,?,?, 'running', 0, ?)
                """,
                (
                    task_id,
                    context.get("candidate_id"),
                    context.get("platform", "OZON"),
                    context.get("product_name_cn", ""),
                    context.get("product_name_ru", ""),
                    context.get("target_category", ""),
                    context.get("target_price_rub", 0),
                    self.client.model,
                ),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[SourcingReActAgent] on_task_start failed: {e}")

    # ──────────────────────────────────────────────
    # 任务结束 → 更新 sourcing_task
    # ──────────────────────────────────────────────
    def on_task_end(
        self,
        task_id: str,
        status: str,
        final_output: Optional[Dict[str, Any]],
        total_steps: int,
        error: Optional[str] = None,
    ):
        import json as _json
        try:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                """
                UPDATE sourcing_task
                SET status=?, total_steps=?, final_decision=?,
                    final_output_json=?, error_message=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE task_id=?
                """,
                (
                    status,
                    total_steps,
                    (final_output or {}).get("decision", "") if isinstance(final_output, dict) else "",
                    _json.dumps(final_output, ensure_ascii=False, default=str) if final_output else None,
                    error,
                    task_id,
                ),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[SourcingReActAgent] on_task_end failed: {e}")
