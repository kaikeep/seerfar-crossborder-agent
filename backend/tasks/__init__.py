# -*- coding: utf-8 -*-
"""Celery 异步任务层。

设计:
  - 有 broker (CELERY_BROKER_URL / REDIS_URL) → 真异步, worker 执行
  - 无 broker → celery_enabled()=False, 调用方回退到 FastAPI BackgroundTasks
    (保持开发/测试零基础设施)

worker 启动:
  celery -A tasks.celery_app worker -l info -Q default,llm
  celery -A tasks.celery_app beat   -l info
"""
from tasks.celery_app import celery_app, celery_enabled  # noqa: F401
