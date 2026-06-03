# -*- coding: utf-8 -*-
"""Celery 应用 — env 驱动 broker，队列分层。

环境变量:
  CELERY_BROKER_URL   优先；否则用 REDIS_URL；都没有 → 内存 broker + eager
  CELERY_RESULT_BACKEND 默认同 broker
"""
from __future__ import annotations

import os


def _broker_url() -> str | None:
    return os.environ.get("CELERY_BROKER_URL") or os.environ.get("REDIS_URL")


def celery_enabled() -> bool:
    """是否有真实 broker。无则调用方应回退 BackgroundTasks。"""
    return bool(_broker_url())


def _build():
    from celery import Celery
    from kombu import Queue

    broker = _broker_url() or "memory://"
    backend = os.environ.get("CELERY_RESULT_BACKEND") or (
        broker if broker != "memory://" else "cache+memory://"
    )
    app = Celery("seerfar", broker=broker, backend=backend, include=["tasks.jobs"])

    app.conf.task_queues = (
        Queue("default", routing_key="default"),
        Queue("llm", routing_key="llm.#"),       # ReAct / Listing / orchestrator
        Queue("import", routing_key="import.#"),  # CSV 导入 / pipeline
    )
    app.conf.task_default_queue = "default"
    app.conf.task_routes = {
        "tasks.jobs.run_orchestrator_job_task": {"queue": "llm"},
        "tasks.jobs.run_pipeline_job_task": {"queue": "import"},
    }
    app.conf.task_acks_late = True
    app.conf.task_reject_on_worker_lost = True
    app.conf.task_time_limit = 1800          # 30 min 硬超时 (run_full 最长)
    app.conf.task_soft_time_limit = 1500
    app.conf.worker_max_tasks_per_child = 50  # 防内存泄漏
    app.conf.worker_prefetch_multiplier = 1   # 长任务不预取多个

    # 无 broker 时 eager: .delay() 立即在本进程同步执行 (仅测试/兜底)
    if not celery_enabled():
        app.conf.task_always_eager = True
        app.conf.task_eager_propagates = True

    return app


celery_app = _build()
