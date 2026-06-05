# -*- coding: utf-8 -*-
"""OpenClaw executor gateway endpoints.

Workflow:
1. FastAPI creates a queued sourcing task.
2. OpenClaw polls /pending and claims work.
3. OpenClaw posts /callback with supplier results.
4. Existing candidate detail/orchestrator reads the saved supplier rows.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import AuthUser, require
from core import DB_PATH, ok, fail
from services import openclaw_gateway as OC


router = APIRouter()


class OpenClawTaskCreate(BaseModel):
    candidate_id: Optional[str] = None
    platform: str = "OZON"
    product_name_cn: Optional[str] = None
    product_name_ru: Optional[str] = ""
    target_category: Optional[str] = ""
    target_price_rub: float = 1290.0
    notes: Optional[str] = None
    priority: int = Field(5, ge=1, le=10)


class OpenClawHeartbeat(BaseModel):
    worker_id: Optional[str] = ""
    current_step: Optional[int] = None
    message: Optional[str] = ""


class OpenClawCallback(BaseModel):
    task_id: str
    status: str = Field("success", description="success / failed")
    decision: Optional[str] = ""
    suppliers: Optional[List[Dict[str, Any]]] = None
    candidates: Optional[List[Dict[str, Any]]] = None
    products: Optional[List[Dict[str, Any]]] = None
    error_message: Optional[str] = ""
    raw_result: Optional[Dict[str, Any]] = None


@router.post("/api/openclaw/tasks")
def openclaw_task_create(
    body: OpenClawTaskCreate,
    user: AuthUser = Depends(require("run:sourcing")),
):
    """Queue a sourcing task for an OpenClaw worker.

    Prefer passing candidate_id; product fields can be used for ad-hoc tasks.
    """
    result = OC.create_task(
        str(DB_PATH),
        candidate_id=body.candidate_id,
        platform=body.platform,
        product_name_cn=body.product_name_cn or "",
        product_name_ru=body.product_name_ru or "",
        target_category=body.target_category or "",
        target_price_rub=body.target_price_rub,
        notes=body.notes,
        priority=body.priority,
    )
    if not result.get("ok"):
        if str(result.get("error", "")).startswith("candidate_not_found"):
            raise HTTPException(404, result["error"])
        return fail("OpenClaw 任务创建失败", error=result.get("error", ""))
    return ok(result["task"])


@router.get("/api/openclaw/tasks/pending")
def openclaw_pending_tasks(
    worker_id: str = Query(..., description="OpenClaw worker id"),
    limit: int = Query(1, ge=1, le=20),
    user: AuthUser = Depends(require("run:sourcing")),
):
    """Claim queued OpenClaw tasks. Workers should poll this endpoint."""
    result = OC.claim_pending(str(DB_PATH), worker_id=worker_id, limit=limit)
    return ok(result)


@router.post("/api/openclaw/tasks/{task_id}/heartbeat")
def openclaw_task_heartbeat(
    task_id: str,
    body: OpenClawHeartbeat,
    user: AuthUser = Depends(require("run:sourcing")),
):
    result = OC.heartbeat(
        str(DB_PATH),
        task_id=task_id,
        worker_id=body.worker_id or "",
        current_step=body.current_step,
        message=body.message or "",
    )
    if not result.get("ok"):
        raise HTTPException(404, result["error"])
    return ok(result)


@router.post("/api/openclaw/callback")
def openclaw_callback(
    body: OpenClawCallback,
    user: AuthUser = Depends(require("run:sourcing")),
):
    payload = body.model_dump(exclude_none=True)
    result = OC.complete_task(
        str(DB_PATH),
        task_id=body.task_id,
        status=body.status,
        suppliers_payload=payload,
        decision=body.decision or "",
        error_message=body.error_message or "",
        raw_result=body.raw_result,
    )
    if not result.get("ok"):
        raise HTTPException(404, result["error"])
    return ok(result)


@router.get("/api/openclaw/tasks/{task_id}")
def openclaw_task_detail(
    task_id: str,
    user: AuthUser = Depends(require("read:*")),
):
    result = OC.get_task(str(DB_PATH), task_id)
    if not result.get("ok"):
        raise HTTPException(404, result["error"])
    return ok(result)
