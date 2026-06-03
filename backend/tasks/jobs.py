# -*- coding: utf-8 -*-
"""Celery 任务定义。

任务体复用 main.py 里已有的 worker 函数 (_run_orchestrator_job / _run_pipeline_job)，
通过 lazy import 避免 import 期循环依赖 (main 也 import tasks)。
"""
from __future__ import annotations

from typing import Any, Dict

from tasks.celery_app import celery_app


@celery_app.task(
    name="tasks.jobs.run_orchestrator_job_task",
    bind=True,
    max_retries=1,
    default_retry_delay=60,
)
def run_orchestrator_job_task(self, job_id: str, candidate_id: str,
                              target_price_rub: float, max_steps: int) -> Dict[str, Any]:
    import main
    main._run_orchestrator_job(job_id, candidate_id, target_price_rub, max_steps)
    return {"job_id": job_id, "status": "dispatched"}


@celery_app.task(name="tasks.jobs.run_pipeline_job_task", bind=True)
def run_pipeline_job_task(self, req_dict: Dict[str, Any]) -> Dict[str, Any]:
    import main
    main._run_pipeline_job(req_dict)
    return {"status": "dispatched"}
