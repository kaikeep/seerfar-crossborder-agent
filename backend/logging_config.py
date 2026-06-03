# -*- coding: utf-8 -*-
"""结构化日志配置。

用法:
    from logging_config import setup_logging, log
    setup_logging()  # 在 main.py 顶层调用一次
    log.info("event_name", key=value)

环境变量:
    LOG_LEVEL   默认 INFO
    LOG_FORMAT  json (默认) | console (彩色, 给本地开发用)
"""
from __future__ import annotations

import logging
import os
import sys
import uuid
from contextvars import ContextVar
from typing import Any

try:
    import structlog
except ImportError:  # 兼容尚未安装的环境, fall back 到 stdlib logging
    structlog = None  # type: ignore


# 请求级 context (从中间件注入, 跨 await 边界保留)
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
user_id_ctx: ContextVar[str] = ContextVar("user_id", default="-")


def _add_context(_, __, event_dict: dict) -> dict:
    """把 ContextVar 注入每条日志。"""
    event_dict.setdefault("request_id", request_id_ctx.get())
    uid = user_id_ctx.get()
    if uid and uid != "-":
        event_dict.setdefault("user_id", uid)
    return event_dict


def setup_logging() -> None:
    """配置 stdlib logging + structlog。
    生产建议 LOG_FORMAT=json (Loki/CloudWatch 解析友好);
    本地开发用 console 彩色易读。
    """
    level_name = os.environ.get("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    fmt = os.environ.get("LOG_FORMAT", "json").lower()

    # 让 stdlib root logger 也走 stdout, 后续 uvicorn 接管
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stdout,
        force=True,
    )

    if structlog is None:
        return  # 没装 structlog 就只用 stdlib

    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        _add_context,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if fmt == "console":
        processors.append(structlog.dev.ConsoleRenderer(colors=True))
    else:
        processors.append(structlog.processors.JSONRenderer(sort_keys=False))

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None):
    """统一入口。structlog 不可用时退回 stdlib。"""
    if structlog is not None:
        return structlog.get_logger(name)
    return logging.getLogger(name or "seerfar")


# 模块级默认 logger
log = get_logger("seerfar")


def new_request_id() -> str:
    """生成新的 request_id (8 位 hex)。"""
    return uuid.uuid4().hex[:8]
