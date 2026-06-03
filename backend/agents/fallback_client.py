# -*- coding: utf-8 -*-
"""故障转移 LLM 客户端 — 主用本地, 失败自动切冗余 (如 DeepSeek)。

包装 primary + fallback 两个底层 client, 对外暴露统一接口
(chat / chat_json / chat_messages / health / list_models + model/base_url/timeout)。

任一调用在 primary 抛异常时, 自动用 fallback 重试一次并记日志。
只在"真失败"(连接不上/超时/HTTP错)时切换, 业务级失败(如 JSON 解析)不切。
"""
from __future__ import annotations

from typing import Any

try:
    from logging_config import log
except Exception:  # pragma: no cover
    import logging
    log = logging.getLogger("seerfar")


# 这些异常被视为"基础设施失败", 触发 fallback
_INFRA_ERRORS = ("Timeout", "ConnectionError", "ConnectError", "RuntimeError")


def _is_infra_error(e: Exception) -> bool:
    name = type(e).__name__
    msg = str(e)
    if name in _INFRA_ERRORS:
        return True
    # OllamaClient 把连接/超时包成 RuntimeError, 文案里含关键词
    return any(k in msg for k in ("超时", "无法连接", "暂时不可用", "timeout", "Connection"))


class FallbackLLMClient:
    def __init__(self, primary, fallback):
        self.primary = primary
        self.fallback = fallback
        # 对外属性以 primary 为准
        self.model = getattr(primary, "model", "?")
        self.base_url = getattr(primary, "base_url", "")
        self.timeout = getattr(primary, "timeout", 180)

    def _call(self, method: str, *args, **kwargs) -> Any:
        try:
            return getattr(self.primary, method)(*args, **kwargs)
        except Exception as e:
            if not _is_infra_error(e):
                raise  # 业务失败不切换
            log.warning(
                "llm.fallback_triggered",
                method=method,
                primary=getattr(self.primary, "base_url", "?"),
                fallback=getattr(self.fallback, "base_url", "?"),
                fallback_model=getattr(self.fallback, "model", "?"),
                error=str(e)[:200],
            )
            result = getattr(self.fallback, method)(*args, **kwargs)
            log.info("llm.fallback_ok", method=method,
                     fallback_model=getattr(self.fallback, "model", "?"))
            return result

    # ── 统一接口 (全部经 _call 走故障转移) ──
    def chat(self, *args, **kwargs):
        return self._call("chat", *args, **kwargs)

    def chat_json(self, *args, **kwargs):
        return self._call("chat_json", *args, **kwargs)

    def chat_messages(self, *args, **kwargs):
        return self._call("chat_messages", *args, **kwargs)

    def health(self) -> bool:
        try:
            if self.primary.health():
                return True
        except Exception:
            pass
        try:
            return self.fallback.health()
        except Exception:
            return False

    def list_models(self):
        try:
            m = self.primary.list_models()
            if m:
                return m
        except Exception:
            pass
        try:
            return self.fallback.list_models()
        except Exception:
            return []


def build_client_from_config(cfg):
    """按单个 LLMConfig 造一个底层 client (不含 fallback)。"""
    if cfg.provider in ("openai", "deepseek"):
        from .openai_client import OpenAICompatClient
        return OpenAICompatClient(
            base_url=cfg.base_url, model=cfg.model,
            timeout=cfg.timeout, api_key=cfg.api_key,
        )
    from .ollama_client import OllamaClient
    return OllamaClient(base_url=cfg.base_url, model=cfg.model, timeout=cfg.timeout)
