# -*- coding: utf-8 -*-
"""PlannerAgent — 自主决策大脑（记忆层第 3 层）。

与 Orchestrator 的区别：
  Orchestrator — 程序员写死的状态机，转移图固定
  PlannerAgent — 复用 ReAct 循环，让 LLM 自己决定"下一步调哪个能力"，
                 决策前先 recall 历史记忆，决策后 write_memory 沉淀经验。

它的"工具"就是系统已有的能力（agent / service），外加记忆读写与状态查询：
  inspect_candidate / recall_memory / write_memory
  run_sourcing / run_profit_check / run_listing

→ 由此同时具备：自主决策（planner 选）+ 长期记忆（recall/write）。
短期记忆由 ReAct 循环自带的 messages 累积承载。
"""
from typing import Any, Dict, Optional

from .react_base_agent import ReActBaseAgent
from tools.tool_registry import ToolRegistry


def build_planner_registry(db_path: str) -> ToolRegistry:
    """为一次 planner 任务构造工具集（每次新建，闭包绑定 db_path，避免全局重名）。"""
    reg = ToolRegistry()

    # ── 状态查询 ──
    @reg.register(
        name="inspect_candidate",
        description="查候选当前状态：status/stage/各项评分/已找到的货源模式。决策前先看清现状。",
        parameters={
            "type": "object",
            "properties": {"candidate_id": {"type": "string", "description": "候选 ID"}},
            "required": ["candidate_id"],
        },
    )
    def inspect_candidate(candidate_id: str) -> Dict[str, Any]:
        import sqlite3
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT candidate_id,status,current_stage,opportunity_score,profit_score,"
                "final_score,sourcing_mode,name_cn,category_id "
                "FROM product_candidate WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            if not row:
                return {"found": False, "error": f"候选不存在: {candidate_id}"}
            sup = conn.execute(
                "SELECT COUNT(*) AS n FROM supplier_candidate WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            d = dict(row)
            d["found"] = True
            d["supplier_count"] = sup["n"]
            return d
        finally:
            conn.close()

    # ── 记忆读写 ──
    @reg.register(
        name="recall_memory",
        description="按 scope 取相关历史记忆（含 global）。scope 例: 'candidate:cand_x' 或 'category:123'。",
        parameters={
            "type": "object",
            "properties": {
                "scope": {"type": "string", "description": "记忆范围"},
                "k": {"type": "number", "description": "取几条，默认 5"},
            },
            "required": ["scope"],
        },
    )
    def recall_memory(scope: str, k: int = 5) -> Any:
        from services.memory_service import recall
        mems = recall(db_path, scope=scope, k=int(k))
        return [{"type": m["mem_type"], "content": m["content"],
                 "importance": m["importance"]} for m in mems] or "（无相关记忆）"

    @reg.register(
        name="write_memory",
        description="把一条关键判断/决策/结论写入长期记忆，供以后复用。重要结论才写。",
        parameters={
            "type": "object",
            "properties": {
                "scope": {"type": "string", "description": "记忆范围，如 candidate:xxx / category:xxx"},
                "content": {"type": "string", "description": "记忆正文，一句话讲清"},
                "mem_type": {"type": "string", "description": "fact/decision/outcome/preference，默认 decision"},
                "importance": {"type": "number", "description": "0-1 重要度，默认 0.6"},
            },
            "required": ["scope", "content"],
        },
    )
    def write_memory(scope: str, content: str, mem_type: str = "decision",
                     importance: float = 0.6) -> Dict[str, Any]:
        from services.memory_service import write_memory as _wm
        return _wm(db_path, scope=scope, content=content, mem_type=mem_type,
                   importance=importance, source_run="planner")

    # ── 能力调度：把现有 agent / service 包成工具 ──
    @reg.register(
        name="run_sourcing",
        description="对候选跑 1688 找货源（ReAct，较慢 2-4 分钟）。返回是否找到货源。",
        parameters={
            "type": "object",
            "properties": {
                "candidate_id": {"type": "string"},
                "target_price_rub": {"type": "number", "description": "目标售价卢布，默认 1290"},
            },
            "required": ["candidate_id"],
        },
    )
    def run_sourcing(candidate_id: str, target_price_rub: float = 1290.0) -> Dict[str, Any]:
        import sqlite3
        from .sourcing_react import SourcingReActAgent
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            c = conn.execute(
                "SELECT * FROM product_candidate WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
        finally:
            conn.close()
        if not c:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}
        res = SourcingReActAgent(db_path=db_path).run_react({
            "candidate_id": candidate_id,
            "platform": c["platform"],
            "product_name_cn": c["name_cn"] or "",
            "product_name_ru": c["name_ru"] or "",
            "target_category": "",
            "target_price_rub": target_price_rub,
        })
        return {"ok": res["status"] == "success", "status": res["status"],
                "task_id": res.get("task_id"), "steps": res.get("steps_taken")}

    @reg.register(
        name="run_profit_check",
        description="算利润：给采购价(元)/售价(卢布)/重量(克)，返回毛利率和是否过线。",
        parameters={
            "type": "object",
            "properties": {
                "purchase_price_cny": {"type": "number"},
                "sell_price_rub": {"type": "number"},
                "weight_g": {"type": "number"},
                "platform": {"type": "string", "description": "OZON / WB，默认 OZON"},
            },
            "required": ["purchase_price_cny", "sell_price_rub", "weight_g"],
        },
    )
    def run_profit_check(purchase_price_cny: float, sell_price_rub: float,
                         weight_g: float, platform: str = "OZON") -> Dict[str, Any]:
        from services.profit_calculator import calculate_profit
        return calculate_profit(
            purchase_price_cny=purchase_price_cny, sell_price_rub=sell_price_rub,
            weight_g=weight_g, platform=platform,
        )

    @reg.register(
        name="run_restock_advice",
        description="对某候选的本土库存给出补货/淘汰建议（RESTOCK/HOLD/DISCONTINUE）。",
        parameters={
            "type": "object",
            "properties": {"candidate_id": {"type": "string"}},
            "required": ["candidate_id"],
        },
    )
    def run_restock_advice(candidate_id: str) -> Any:
        from services.restock_advisor import advise
        res = advise(db_path, candidate_id=candidate_id)
        return res["recommendations"] or "（该候选无本土库存项）"

    @reg.register(
        name="run_listing",
        description="给候选生成 Ozon 俄语上架资料（需已找到货源）。",
        parameters={
            "type": "object",
            "properties": {
                "candidate_id": {"type": "string"},
                "target_buyer": {"type": "string", "description": "目标买家画像，可选"},
            },
            "required": ["candidate_id"],
        },
    )
    def run_listing(candidate_id: str, target_buyer: str = "") -> Dict[str, Any]:
        from .listing_agent import ListingAgent
        res = ListingAgent(db_path=db_path).generate(
            candidate_id=candidate_id, target_buyer=target_buyer or None,
        )
        return {"ok": res.get("status") == "success", "status": res.get("status"),
                "error": res.get("error")}

    return reg


class PlannerAgent(ReActBaseAgent):
    """自主决策大脑：给一个候选 + 目标，自行规划并调度能力推进它。"""

    REPORT_TYPE = "planner"
    TEMPERATURE = 0.2
    MAX_STEPS = 12

    def __init__(self, db_path: str, **kwargs):
        registry = kwargs.pop("registry", None) or build_planner_registry(db_path)
        super().__init__(db_path=db_path, registry=registry, **kwargs)

    def build_role_prompt(self) -> str:
        return (
            "你是跨境电商选品运营的【决策大脑】。你的职责不是亲自干活，而是看清候选现状、"
            "回忆过去经验，然后决定下一步该调度哪个能力，一步步把候选推进到「可上架」。\n"
            "原则：\n"
            "1. 先 inspect_candidate 看现状，再 recall_memory 查同候选/同类目的历史经验，避免重蹈覆辙。\n"
            "2. 候选还没货源 → run_sourcing；有货源没算利润 → run_profit_check；利润过线 → run_listing。\n"
            "3. 遇到值得记住的判断（如某类目退货率高、某价位利润压不住），用 write_memory 沉淀。\n"
            "4. 当候选已推进到位或无法继续时，给出 Final Answer，总结你做了什么、结论是什么。"
        )

    def build_user_goal(self, context: Dict[str, Any]) -> str:
        cand = context.get("candidate_id", "")
        goal = context.get("goal") or f"把候选 {cand} 尽量推进到可上架（READY_FOR_REVIEW）"
        return f"【候选 ID】{cand}\n【目标】{goal}"

    def build_task_id(self, context: Dict[str, Any]) -> str:
        import time
        cand = context.get("candidate_id", "x")
        return f"plan_{cand}_{int(time.time())}"
