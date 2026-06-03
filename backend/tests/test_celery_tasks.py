# -*- coding: utf-8 -*-
"""Celery 任务层测试 (不需要 Redis)。

用 _build() 直接按当前 env 重建 app, 避免 module reload 的脆弱性。
"""
import pytest


@pytest.fixture
def clean_env(monkeypatch):
    for k in ("CELERY_BROKER_URL", "REDIS_URL", "CELERY_RESULT_BACKEND"):
        monkeypatch.delenv(k, raising=False)
    yield monkeypatch


def test_celery_disabled_without_broker(clean_env):
    from tasks.celery_app import celery_enabled, _build
    assert celery_enabled() is False
    app = _build()
    assert app.conf.task_always_eager is True


def test_celery_enabled_with_redis_url(clean_env):
    clean_env.setenv("REDIS_URL", "redis://localhost:6379/0")
    from tasks.celery_app import celery_enabled, _build
    assert celery_enabled() is True
    app = _build()
    assert app.conf.task_always_eager is False


def test_broker_url_precedence(clean_env):
    clean_env.setenv("REDIS_URL", "redis://r:6379/0")
    clean_env.setenv("CELERY_BROKER_URL", "redis://broker:6379/1")
    from tasks.celery_app import _build
    app = _build()
    assert "broker:6379" in str(app.conf.broker_url)


def test_tasks_registered():
    """任务在 import tasks.jobs 后注册到全局 celery_app。"""
    import tasks.jobs  # noqa: F401
    from tasks.celery_app import celery_app
    names = [t for t in celery_app.tasks if t.startswith("tasks.")]
    assert "tasks.jobs.run_orchestrator_job_task" in names
    assert "tasks.jobs.run_pipeline_job_task" in names


def test_queue_routing_configured(clean_env):
    clean_env.setenv("REDIS_URL", "redis://localhost:6379/0")
    from tasks.celery_app import _build
    app = _build()
    routes = app.conf.task_routes
    assert routes["tasks.jobs.run_orchestrator_job_task"]["queue"] == "llm"
    assert routes["tasks.jobs.run_pipeline_job_task"]["queue"] == "import"
