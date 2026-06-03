# -*- coding: utf-8 -*-
"""Prometheus 指标定义 + /metrics 端点。

设计:
  - 全局 Counter/Histogram, 进程级共享
  - 业务侧调用方式: metrics.candidate_created.labels(source="auto").inc()
  - 没装 prometheus_client 时全部退化为 no-op (本地开发零依赖)
"""
from __future__ import annotations

try:
    from prometheus_client import (
        Counter,
        Histogram,
        Gauge,
        CollectorRegistry,
        CONTENT_TYPE_LATEST,
        generate_latest,
    )
    _ENABLED = True
except ImportError:
    _ENABLED = False
    CONTENT_TYPE_LATEST = "text/plain"

    class _Noop:
        def labels(self, *_, **__): return self
        def inc(self, *_, **__): pass
        def observe(self, *_, **__): pass
        def set(self, *_, **__): pass
        def time(self): return _NoopCtx()

    class _NoopCtx:
        def __enter__(self): return self
        def __exit__(self, *_): pass

    Counter = Histogram = Gauge = lambda *_, **__: _Noop()  # type: ignore
    def generate_latest(*_, **__): return b""  # type: ignore


# ──────────────────────────────────────────────────────────────
# HTTP 层
# ──────────────────────────────────────────────────────────────
http_requests = Counter(
    "seerfar_http_requests_total",
    "HTTP 请求计数",
    ["method", "path", "status"],
)
http_duration = Histogram(
    "seerfar_http_request_duration_seconds",
    "HTTP 请求延迟",
    ["method", "path"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300),
)


# ──────────────────────────────────────────────────────────────
# 业务流核心指标
# ──────────────────────────────────────────────────────────────
candidate_created = Counter(
    "seerfar_candidate_created_total",
    "候选生成数",
    ["source"],  # auto / manual
)

sourcing_duration = Histogram(
    "seerfar_sourcing_duration_seconds",
    "Sourcing ReAct Agent 端到端耗时",
    buckets=(30, 60, 90, 120, 180, 240, 300, 600),
)
sourcing_steps = Histogram(
    "seerfar_sourcing_steps",
    "Sourcing 一次任务的 ReAct 步数",
    buckets=(5, 10, 15, 20, 22, 25, 30),
)
sourcing_outcome = Counter(
    "seerfar_sourcing_outcome_total",
    "Sourcing 任务结果",
    ["outcome"],  # success / max_steps / error
)

profit_verdict = Counter(
    "seerfar_profit_verdict_total",
    "利润计算判定",
    ["verdict"],  # pass / marginal / fail
)

listing_generated = Counter(
    "seerfar_listing_generated_total",
    "Listing 包生成次数",
    ["mode"],  # CROSSBORDER_FBP / DOMESTIC_FBS / UNDECIDED
)

orchestrator_state_transitions = Counter(
    "seerfar_orchestrator_transitions_total",
    "Orchestrator 状态机迁移",
    ["from_state", "to_state"],
)

feedback_recorded = Counter(
    "seerfar_feedback_recorded_total",
    "运营反馈录入数",
    ["outcome"],  # pending / success / fail / paused
)

# LLM
llm_calls = Counter(
    "seerfar_llm_calls_total",
    "LLM 调用次数",
    ["agent", "model"],
)
llm_tokens = Counter(
    "seerfar_llm_tokens_total",
    "LLM token 用量",
    ["agent", "model", "kind"],  # kind: prompt / completion
)
llm_latency = Histogram(
    "seerfar_llm_latency_seconds",
    "LLM 单次调用延迟",
    ["agent"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)
llm_errors = Counter(
    "seerfar_llm_errors_total",
    "LLM 调用失败",
    ["agent", "kind"],  # kind: timeout / 5xx / parse / other
)


# ──────────────────────────────────────────────────────────────
# 系统状态 (Gauge, 由后台定时任务刷新)
# ──────────────────────────────────────────────────────────────
db_row_count = Gauge(
    "seerfar_db_row_count",
    "关键业务表行数",
    ["table"],
)
profit_pass_ratio_7d = Gauge(
    "seerfar_profit_pass_ratio_7d",
    "近 7 天利润达标比例",
)


def render_metrics() -> tuple[bytes, str]:
    """供 FastAPI 端点用: return Response(*render_metrics())。"""
    return generate_latest(), CONTENT_TYPE_LATEST


def enabled() -> bool:
    return _ENABLED
