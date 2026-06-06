# -*- coding: utf-8 -*-
"""Agent 报告/分析类端点：市场简报 / 类目诊断 / 策略 / 竞品 / 关键词 /
找货源(ReAct) / 选品决策 + 模型预热与健康检查。从 main.py 抽出。

端点路径不变（/api/agents/*）。Listing / Profit / Orchestrator 等仍在 main.py。
"""
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agents import (
    CategoryDiagnosisAgent,
    CategoryStrategyAgent,
    CompetitorAnalysisAgent,
    KeywordSuggestionAgent,
    MarketBriefAgent,
    ProductSelectionAgent,
    SourcingReActAgent,
)
from agents.ollama_client import get_client as get_ollama_client
from auth import require, AuthUser
from core import DB_PATH, get_db, rows_to_dicts, ok, fail

router = APIRouter()


# ════════════════════════════════════════════════════════════════
# 请求体
# ════════════════════════════════════════════════════════════════
class AgentRequest(BaseModel):
    platform: str = "OZON"
    snapshot_date: Optional[str] = None
    category_id: Optional[str] = None
    use_cache: bool = True  # True：优先用最近一次成功的报告，False：强制重新生成


class SourcingRequest(BaseModel):
    """1688 找货源 ReAct Agent 请求体。"""
    candidate_id: Optional[str] = None              # 关联 product_candidate
    platform: str = "OZON"
    product_name_cn: str = Field(..., description="商品中文名（必填）")
    product_name_ru: Optional[str] = ""
    target_category: Optional[str] = ""
    target_price_rub: float = Field(..., description="目标售价（卢布）")
    notes: Optional[str] = None
    max_steps: int = 25


class ProductSelectionRequest(BaseModel):
    """选品决策 Agent 请求体。"""
    platform: str = "OZON"
    snapshot_date: Optional[str] = None
    level: int = 3
    min_revenue: Optional[float] = None
    min_growth_rate: Optional[float] = None
    max_return_rate: Optional[float] = 0.35
    min_cross_border_share: Optional[float] = None
    only_cross_border: bool = True
    limit_candidates: int = 30
    limit_pick: int = 5
    write_to_pool: bool = True


# ════════════════════════════════════════════════════════════════
# 6. Agents（LLM 报告接口）
# ════════════════════════════════════════════════════════════════
@router.post("/api/agents/market-brief")
def agent_market_brief(body: AgentRequest):
    """每日市场简报 Agent — 基于 category_daily 全平台数据。"""
    agent = MarketBriefAgent(db_path=str(DB_PATH))
    result = agent.brief(
        platform=body.platform,
        snapshot_date=body.snapshot_date,
        use_cache=body.use_cache,
    )
    if result.get("status") == "failed":
        return fail("MarketBrief 失败", error=result.get("error", ""))
    return ok(result)


@router.post("/api/agents/category-diagnosis")
def agent_category_diagnosis(body: AgentRequest):
    """类目诊断 Agent：基于 category_tree + category_daily + score 给出选品判断。
    走当前配置的 LLM provider（见 LLM_PROVIDER；默认 deepseek-chat）。"""
    if not body.category_id:
        raise HTTPException(status_code=400, detail="category_id 必填")

    agent = CategoryDiagnosisAgent(db_path=str(DB_PATH))
    use_cache = (body.use_cache if hasattr(body, 'use_cache') else True)
    result = agent.diagnose_by_id(
        platform=body.platform,
        category_id=body.category_id,
        snapshot_date=body.snapshot_date,
        use_cache=use_cache,
    )

    if result.get("status") == "failed":
        return fail("Agent 调用失败", error=result.get("error", ""))
    return ok(result)


@router.post("/api/agents/warmup")
def agents_warmup():
    """预热模型：发一个最简请求让 Ollama 把模型加载到显存。
    建议在跑 ProductSelection / Sourcing 等大任务前先调用一次（约 60-90 秒）。"""
    import time as _t
    client = get_ollama_client()
    start = _t.time()
    if not client.health():
        return fail("Ollama 未启动", error=f"无法连接 {client.base_url}")
    try:
        result = client.chat(prompt="hi", temperature=0.1, max_tokens=5)
        return ok({
            "ok": True,
            "model": client.model,
            "warmup_seconds": round(_t.time() - start, 1),
            "first_response": (result.get("content") or "")[:80],
        })
    except Exception as e:
        return fail("Warmup 失败", error=str(e))


@router.get("/api/agents/health")
def agent_health():
    """检查 Ollama 是否可用 + 当前模型 + 已加载的模型列表。"""
    client = get_ollama_client()
    if not client.health():
        return ok({
            "ollama": "down",
            "base_url": client.base_url,
            "message": "Ollama 未启动。请运行 `ollama serve`",
        })
    models = client.list_models()
    return ok({
        "ollama": "up",
        "base_url": client.base_url,
        "default_model": client.model,
        "available_models": models,
    })


@router.post("/api/agents/category-strategy")
def agent_category_strategy(body: AgentRequest):
    """L3 类目运营策略 Agent — 基于市场+竞品+关键词。"""
    if not body.category_id:
        raise HTTPException(400, "category_id 必填")
    agent = CategoryStrategyAgent(db_path=str(DB_PATH))
    result = agent.strategy(
        platform=body.platform,
        category_id=body.category_id,
        snapshot_date=body.snapshot_date,
        use_cache=body.use_cache,
    )
    if result.get("status") == "failed":
        return fail("CategoryStrategy 失败", error=result.get("error", ""))
    return ok(result)


@router.post("/api/agents/competitor-analysis")
def agent_competitor_analysis(body: AgentRequest):
    """竞品深度拆解 Agent — 基于 Top100。"""
    if not body.category_id:
        raise HTTPException(400, "category_id 必填")
    agent = CompetitorAnalysisAgent(db_path=str(DB_PATH))
    result = agent.analyze(
        platform=body.platform,
        category_id=body.category_id,
        snapshot_date=body.snapshot_date,
        use_cache=body.use_cache,
    )
    if result.get("status") == "failed":
        return fail("CompetitorAnalysis 失败", error=result.get("error", ""))
    return ok(result)


@router.post("/api/agents/keyword-suggestion")
def agent_keyword_suggestion(body: AgentRequest):
    """关键词运营建议（标题/广告/侵权）。"""
    if not body.category_id:
        raise HTTPException(400, "category_id 必填")
    agent = KeywordSuggestionAgent(db_path=str(DB_PATH))
    result = agent.suggest(
        platform=body.platform,
        category_id=body.category_id,
        snapshot_date=body.snapshot_date,
        use_cache=body.use_cache,
    )
    if result.get("status") == "failed":
        return fail("KeywordSuggestion 失败", error=result.get("error", ""))
    return ok(result)


@router.get("/api/agents/reports")
def agent_reports_list(
    platform: Optional[str] = None,
    report_type: Optional[str] = None,
    limit: int = 30,
):
    with get_db() as conn:
        sql = "SELECT * FROM agent_report WHERE 1=1"
        params = []
        if platform:
            sql += " AND platform=?"
            params.append(platform)
        if report_type:
            sql += " AND report_type=?"
            params.append(report_type)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


# ════════════════════════════════════════════════════════════════
# 6.5 Sourcing ReAct Agent（1688 找货源）
# ════════════════════════════════════════════════════════════════
@router.post("/api/agents/sourcing")
def agent_sourcing(body: SourcingRequest, user: AuthUser = Depends(require("run:sourcing"))):
    """启动一次 1688 找货源 ReAct 任务。
    同步执行（可能 30s-3min），完成后返回 task_id + 最终结果。
    若需要异步，后续可改成 BackgroundTasks。"""
    agent = SourcingReActAgent(db_path=str(DB_PATH))
    agent.MAX_STEPS = body.max_steps

    context = {
        "candidate_id": body.candidate_id,
        "platform": body.platform,
        "product_name_cn": body.product_name_cn,
        "product_name_ru": body.product_name_ru or "",
        "target_category": body.target_category or "",
        "target_price_rub": body.target_price_rub,
        "notes": body.notes,
    }

    result = agent.run_react(context)
    if result["status"] != "success":
        # 即使失败也返回完整 history 便于调试
        return {
            "success": False,
            "data": result,
            "message": f"Sourcing Agent 未完成（status={result['status']}）",
            "error": result.get("error") or "",
        }
    return ok(result)


@router.get("/api/agents/sourcing/tasks")
def sourcing_tasks_list(
    candidate_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 30,
):
    """列出找货源任务历史。"""
    with get_db() as conn:
        sql = "SELECT * FROM sourcing_task WHERE 1=1"
        params: List[Any] = []
        if candidate_id:
            sql += " AND candidate_id=?"
            params.append(candidate_id)
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return ok(rows_to_dicts(rows))


@router.get("/api/agents/sourcing/tasks/{task_id}")
def sourcing_task_detail(task_id: str):
    """查看一次找货源任务的完整执行过程：主表 + 每一步 + 供应商候选。"""
    with get_db() as conn:
        task = conn.execute(
            "SELECT * FROM sourcing_task WHERE task_id=?", (task_id,)
        ).fetchone()
        if not task:
            raise HTTPException(404, f"任务不存在: {task_id}")

        steps = conn.execute(
            "SELECT step_index, thought, action_name, action_input, observation, "
            "status, duration_ms, error_message, created_at "
            "FROM sourcing_tool_call WHERE task_id=? ORDER BY step_index",
            (task_id,)
        ).fetchall()

        suppliers = conn.execute(
            "SELECT * FROM supplier_candidate WHERE task_id=? "
            "ORDER BY COALESCE(rank_no, 9999), final_score DESC",
            (task_id,)
        ).fetchall()

    return ok({
        "task": dict(task),
        "steps": rows_to_dicts(steps),
        "suppliers": rows_to_dicts(suppliers),
    })


# ════════════════════════════════════════════════════════════════
# 6.6 ProductSelectionAgent（阶段二：选品决策）
# ════════════════════════════════════════════════════════════════
@router.post("/api/agents/product-selection")
def agent_product_selection(body: ProductSelectionRequest):
    """从类目数据池中筛选候选商品。结果写入 product_candidate 表。"""
    agent = ProductSelectionAgent(db_path=str(DB_PATH))
    result = agent.select(
        platform=body.platform,
        snapshot_date=body.snapshot_date,
        level=body.level,
        min_revenue=body.min_revenue,
        min_growth_rate=body.min_growth_rate,
        max_return_rate=body.max_return_rate,
        min_cross_border_share=body.min_cross_border_share,
        only_cross_border=body.only_cross_border,
        limit_candidates=body.limit_candidates,
        limit_pick=body.limit_pick,
        write_to_pool=body.write_to_pool,
    )
    if result.get("status") not in ("success",):
        return {
            "success": False,
            "data": result,
            "message": f"ProductSelectionAgent: {result.get('status')}",
            "error": result.get("error") or result.get("message", ""),
        }
    return ok(result)
