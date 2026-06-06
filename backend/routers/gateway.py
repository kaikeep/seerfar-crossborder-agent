# -*- coding: utf-8 -*-
"""OpenClaw 交互入口 Gateway 路由——"方向盘"对外的唯一一层。

OpenClaw / Coze 只调这三个端点：
  POST /api/gateway/command                统一命令（唤醒任务 / 人在回路）
  GET  /api/gateway/today                  今日候选报告（推送用）
  GET  /api/gateway/candidates/{id}/card   候选卡（推送 + 决策用）

业务逻辑全在 services/gateway_service.py，最终落到现有 services（FastAPI 仍是唯一状态源）。
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from auth import AuthUser, require
from core import DB_PATH, ok, fail
from services import gateway_service as G

router = APIRouter()


class GatewayCommand(BaseModel):
    command: str = Field(..., description="get_today/get_card/push_today/accept_candidate/"
                                          "reject_candidate/run_daily_pipeline/publish_to_ozon ...")
    candidate_id: Optional[str] = None
    params: Optional[Dict[str, Any]] = None
    actor: str = "openclaw"


@router.post("/api/gateway/command")
def gateway_command(body: GatewayCommand,
                    user: AuthUser = Depends(require("run:sourcing"))):
    """统一命令入口。唤醒任务 / 人在回路 accept-reject / 上架。"""
    r = G.dispatch_command(str(DB_PATH), body.command, candidate_id=body.candidate_id,
                           params=body.params, actor=body.actor)
    if not r.get("ok"):
        return fail(r.get("error", "命令失败"), error=r.get("error", "")) | {"data": r}
    return ok(r)


@router.get("/api/gateway/today")
def gateway_today(platform: str = "OZON",
                  user: AuthUser = Depends(require("read:*"))):
    """今日候选报告：数据新鲜度 + 各状态计数 + 待处理动作。OpenClaw 拉取后推送。"""
    return ok(G.today_report(str(DB_PATH), platform))


@router.get("/api/gateway/candidates/{candidate_id}/card")
def gateway_card(candidate_id: str,
                 user: AuthUser = Depends(require("read:*"))):
    """候选紧凑卡片（标题/状态/机会分/毛利/货源数/可用动作）。"""
    r = G.candidate_card(str(DB_PATH), candidate_id)
    if not r.get("ok"):
        return fail(r.get("error", "候选不存在"), error=r.get("error", ""))
    return ok(r)
