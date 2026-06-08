# -*- coding: utf-8 -*-
"""记忆决策层路由：Agent 长期记忆 + 决策捕获/偏好 + Planner 决策大脑。

从 main.py 抽出。端点路径保持不变（/api/memory、/api/preferences、
/api/candidates/{id}/decision(s)、/api/agents/plan）。
"""
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field

from auth import require, AuthUser
from core import DB_PATH, get_db, ok, fail
from logging_config import log

router = APIRouter()


# ════════════════════════════════════════════════════════════════
# 6.6.7 Agent 长期记忆
# ════════════════════════════════════════════════════════════════
class MemoryInput(BaseModel):
    scope: str = Field(..., description="global / category:x / candidate:x / supplier:x")
    content: str
    mem_type: str = Field("fact", description="fact / decision / outcome / preference")
    importance: float = 0.5
    source_run: Optional[str] = None


@router.post("/api/memory")
def memory_write(body: MemoryInput,
                 user: AuthUser = Depends(require("write:fulfillment"))):
    """写一条长期记忆（同 scope+content 自动去重）。"""
    from services import memory_service as MEM
    r = MEM.write_memory(
        str(DB_PATH), scope=body.scope, content=body.content,
        mem_type=body.mem_type, importance=body.importance, source_run=body.source_run,
    )
    if not r.get("ok"):
        return fail(r.get("error", "写入失败"), error=r.get("error", ""))
    return ok(r)


@router.get("/api/memory")
def memory_list(scope: Optional[str] = Query(None), mem_type: Optional[str] = Query(None),
                limit: int = Query(200, le=1000)):
    """列出记忆，可按 scope / mem_type 过滤。"""
    from services import memory_service as MEM
    return ok(MEM.list_memories(str(DB_PATH), scope=scope, mem_type=mem_type, limit=limit))


@router.get("/api/memory/recall")
def memory_recall(scope: str = Query(...), k: int = Query(5, le=50),
                  mem_type: Optional[str] = Query(None)):
    """按 scope 取 top-k 相关记忆（importance×recency 排序，含 global）。"""
    from services import memory_service as MEM
    return ok(MEM.recall(str(DB_PATH), scope=scope, k=k, mem_type=mem_type))


@router.delete("/api/memory/{memory_id}")
def memory_forget(memory_id: str,
                  user: AuthUser = Depends(require("write:fulfillment"))):
    from services import memory_service as MEM
    r = MEM.forget(str(DB_PATH), memory_id)
    return ok(r) if r.get("ok") else fail("记忆不存在", error="not_found")


@router.post("/api/memory/reflect-feedback")
def memory_reflect_feedback(user: AuthUser = Depends(require("write:fulfillment"))):
    """把 candidate_feedback 的真实结果批量转成 outcome 记忆（盘活反馈表）。"""
    from services import memory_service as MEM
    return ok(MEM.reflect_from_feedback(str(DB_PATH)))


# ════════════════════════════════════════════════════════════════
# 6.6.9 决策捕获 + 长期偏好（激活记忆/决策层）
# ════════════════════════════════════════════════════════════════
class DecisionInput(BaseModel):
    action: str = Field(..., description="reject / accept / defer")
    reason: Optional[str] = None


class PreferenceInput(BaseModel):
    content: str = Field(..., description="一条长期偏好，如：不做品牌货 / 优先轻小件")
    importance: float = 0.9


@router.post("/api/candidates/{candidate_id}/decision")
def candidate_decision(candidate_id: str, body: DecisionInput,
                       user: AuthUser = Depends(require("write:candidate"))):
    """运营对候选拍板（否决/采纳/搁置 + 原因）→ 写入长期记忆 + 联动状态。
    否决原因会沉淀到类目维度，供同类目后续选品避坑。"""
    from services import decision_service as D
    r = D.record_decision(str(DB_PATH), candidate_id, body.action, body.reason,
                          decided_by=getattr(user, "user_id", None))
    if not r.get("ok"):
        return fail(r.get("error", "决策记录失败"), error=r.get("error", ""))
    return ok(r)


@router.get("/api/candidates/{candidate_id}/decisions")
def candidate_decisions(candidate_id: str):
    """某候选的决策历史。"""
    from services import decision_service as D
    return ok(D.list_decisions(str(DB_PATH), candidate_id))


@router.get("/api/analysis/decision-insights")
def decision_insights():
    """决策数据画像（ML Phase 1）：动作分布 + 拒绝理由归类分布 + 接受/拒绝特征均值对比。
    用于发现运营的隐性判据；样本不足时只给描述统计 + 提示。"""
    from services import decision_insights as DI
    return ok(DI.insights(str(DB_PATH)))


@router.get("/api/analysis/selection-coverage")
def selection_coverage():
    """幸存者偏差体检 + ML 就绪度门闸：连决策端(decision_event)与反馈端
    (candidate_feedback)，量化反馈覆盖率/等级偏斜/成败偏斜/探索 overlap。
    四条腿全绿才谈得上从启发式换成学出来的模型。"""
    from services import selection_coverage as SC
    return ok(SC.coverage_report(str(DB_PATH)))


@router.get("/api/ml/preference/status")
def preference_model_status():
    """偏好模型状态：样本量、正负样本、是否已有可用模型。"""
    from services import preference_model as PM
    return ok(PM.status(str(DB_PATH)))


@router.post("/api/ml/preference/train")
def preference_model_train(save: bool = Query(False, description="是否保存到 backend/data/preference_model.json"),
                           min_samples: int = Query(50, ge=1, le=10000),
                           min_per_class: int = Query(10, ge=1, le=5000),
                           user: AuthUser = Depends(require("write:candidate"))):
    """训练第一版偏好模型（逻辑回归）。样本不足时安全返回 disabled，不会硬训。"""
    from services import preference_model as PM
    return ok(PM.train_model(
        str(DB_PATH), min_samples=min_samples, min_per_class=min_per_class, save=save))


@router.get("/api/ml/preference/predict/{candidate_id}")
def preference_model_predict(candidate_id: str):
    """用已保存的偏好模型预测某候选的 accept 概率；未训练则返回清晰错误。"""
    from services import preference_model as PM
    r = PM.predict_candidate(str(DB_PATH), candidate_id)
    if not r.get("ok"):
        return fail(r.get("error", "偏好模型不可用"), error=r.get("error", "model_unavailable"))
    return ok(r)


@router.get("/api/ml/ope/report")
def ope_report(reward_source: str = Query("decision", pattern="^(decision|feedback)$"),
               target_policy: str = Query("logged", pattern="^(logged|score_rule|preference_model)$"),
               clip_weight: float = Query(20.0, gt=0, le=1000)):
    """反事实评估 MVP：IPS/SNIPS + 有效样本量 + 权重风险告警。

    这是离线诊断，不是自动上线判定。无 propensity/reward 时会安全返回不可评估。
    """
    from services import ope as OPE
    r = OPE.report(
        str(DB_PATH), reward_source=reward_source,
        target_policy=target_policy, clip_weight=clip_weight)
    if not r.get("ok"):
        return fail(r.get("error", "OPE 评估失败"), error=r.get("error", "ope_failed"))
    return ok(r)


@router.post("/api/analysis/reflect")
def run_reflection(window_days: int = 90,
                   user: AuthUser = Depends(require("write:fulfillment"))):
    """跑一轮反思：decision_event 情景记录 → 归因 → 写/强化带时效的经验条目，
    并降权被新证据推翻的旧经验、剪枝陈旧冷记忆。可由 daily_pipeline 或 cron 定时触发。"""
    from services import reflection as R
    return ok(R.reflect(str(DB_PATH), window_days=window_days))


class SlateRequest(BaseModel):
    """组一个 ε-greedy 选品 slate（OPE 数据地基）。"""
    k: int = Field(10, ge=1, le=100, description="展示给运营的候选数")
    epsilon: float = Field(0.2, ge=0.0, le=1.0, description="探索比例，留给低分候选的名额占比")
    status: Optional[str] = Field(None, description="候选状态过滤，如 DISCOVERED/SELECTED")
    seed: Optional[int] = None


@router.post("/api/selection/slate")
def form_selection_slate(body: SlateRequest,
                         user: AuthUser = Depends(require("write:candidate"))):
    """按 ε-greedy 从候选池组一个展示 slate：top 按分入选 + ε 名额随机探索低分品，
    并把 slate_id/propensity/is_exploration 盖进候选 extra_json，决策时落入 decision_event。
    这是支点二（反事实评估）唯一无法事后重建的数据。"""
    from services import exploration as EXP
    r = EXP.form_and_stamp(str(DB_PATH), k=body.k, epsilon=body.epsilon,
                           status=body.status, seed=body.seed)
    if not r.get("ok"):
        return fail(r.get("error", "组 slate 失败"), error=r.get("error", ""))
    return ok(r)


@router.post("/api/preferences")
def preference_create(body: PreferenceInput,
                      user: AuthUser = Depends(require("write:candidate"))):
    """新增一条长期偏好（global/preference）。选品 Agent 会 recall 进 prompt。"""
    from services import decision_service as D
    r = D.record_preference(str(DB_PATH), body.content, body.importance)
    if not r.get("ok"):
        return fail(r.get("error", "偏好写入失败"), error=r.get("error", ""))
    return ok(r)


@router.get("/api/preferences")
def preference_list():
    """所有长期偏好。"""
    from services import decision_service as D
    return ok(D.list_preferences(str(DB_PATH)))


@router.delete("/api/preferences/{memory_id}")
def preference_delete(memory_id: str,
                      user: AuthUser = Depends(require("write:candidate"))):
    from services import decision_service as D
    r = D.remove_preference(str(DB_PATH), memory_id)
    return ok(r) if r.get("ok") else fail("偏好不存在", error="not_found")


# ════════════════════════════════════════════════════════════════
# 6.6.8 PlannerAgent 决策大脑（自主调度 + 记忆）
# ════════════════════════════════════════════════════════════════
class PlanRequest(BaseModel):
    candidate_id: str
    goal: Optional[str] = Field(None, description="高层目标，不填默认推进到可上架")


def _run_planner_bg(candidate_id: str, goal: Optional[str]):
    """后台跑 planner（ReAct 循环慢，且依赖本地 LLM）。"""
    from agents import PlannerAgent
    try:
        PlannerAgent(db_path=str(DB_PATH)).run_react(
            {"candidate_id": candidate_id, "goal": goal}
        )
    except Exception as e:
        log.error("planner.failed", candidate_id=candidate_id, error=str(e))


@router.post("/api/agents/plan")
def agent_plan(body: PlanRequest, bg: BackgroundTasks,
               user: AuthUser = Depends(require("run:orchestrator"))):
    """让决策大脑自主规划并推进一个候选。异步执行，步骤过程入 sourcing_tool_call。

    返回 task_id 雏形提示；进度通过 GET /api/orchestrator/* 或日志观察。
    """
    with get_db() as conn:
        hit = conn.execute(
            "SELECT 1 FROM product_candidate WHERE candidate_id=?", (body.candidate_id,)
        ).fetchone()
    if not hit:
        return fail(f"候选不存在: {body.candidate_id}", error="not_found")
    # planner 暂只走 BackgroundTasks（无对应 Celery 任务），避免 Celery 开启时找不到任务
    bg.add_task(_run_planner_bg, body.candidate_id, body.goal)
    return ok({"dispatched": True, "candidate_id": body.candidate_id,
               "note": "决策大脑已在后台规划，步骤写入 sourcing_tool_call(task 前缀 plan_)"})
