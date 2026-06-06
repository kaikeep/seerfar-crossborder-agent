# -*- coding: utf-8 -*-
"""LLM 提供方配置 — env 驱动, 单一真源。

主 provider:
  LLM_PROVIDER     deepseek (默认) | ollama | openai
  LLM_BASE_URL     覆盖默认 base url
  OLLAMA_URL       ollama 专用 base (兼容 docker-compose), 优先级低于 LLM_BASE_URL
  LLM_MODEL        模型名 (默认按 provider: ollama→qwen3.5:latest, deepseek→deepseek-chat)
  LLM_TIMEOUT      单次请求超时秒 (默认 180)
  LLM_API_KEY      openai 兼容协议的 key (vLLM 可留空)

DeepSeek 专用 (provider=deepseek 或作为冗余 fallback 时):
  DEEPSEEK_API_KEY   DeepSeek 平台 key (sk-...)
  DEEPSEEK_BASE_URL  默认 https://api.deepseek.com
  DEEPSEEK_MODEL     默认 deepseek-chat (另有 deepseek-reasoner)

冗余/故障转移 (主 provider 调用失败时自动切到这个):
  LLM_FALLBACK_PROVIDER   deepseek | openai | ollama   (留空=不启用 fallback)
  LLM_FALLBACK_BASE_URL   覆盖 fallback base
  LLM_FALLBACK_MODEL      覆盖 fallback 模型
  LLM_FALLBACK_API_KEY    覆盖 fallback key
  # 便捷: 若 LLM_FALLBACK_PROVIDER 未设但配了 DEEPSEEK_API_KEY, 自动用 DeepSeek 兜底

限流 (token bucket, per-agent):
  LLM_RATE_CAPACITY  桶容量 (默认 0 = 不限流)
  LLM_RATE_REFILL    每秒补充令牌数 (默认 1.0)
"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MODEL = "qwen3.5:latest"
DEFAULT_TIMEOUT = 180
_OLLAMA_FALLBACK = "http://127.0.0.1:11434"   # 强制 IPv4 (Windows localhost → ::1 会连不上)
_OPENAI_FALLBACK = "http://127.0.0.1:8000/v1"
_DEEPSEEK_BASE = "https://api.deepseek.com"
_DEEPSEEK_MODEL = "deepseek-chat"

_VALID_PROVIDERS = ("ollama", "openai", "deepseek")


@dataclass
class LLMConfig:
    provider: str
    base_url: str
    model: str
    timeout: int
    api_key: str | None
    rate_capacity: float
    rate_refill: float


def _default_model_for(provider: str) -> str:
    if provider == "deepseek":
        return os.environ.get("DEEPSEEK_MODEL", _DEEPSEEK_MODEL)
    return DEFAULT_MODEL


def _resolve_base_url(provider: str) -> str:
    # LLM_BASE_URL 最高优先
    explicit = os.environ.get("LLM_BASE_URL")
    if explicit:
        return explicit.rstrip("/")
    if provider == "ollama":
        return os.environ.get("OLLAMA_URL", _OLLAMA_FALLBACK).rstrip("/")
    if provider == "deepseek":
        return os.environ.get("DEEPSEEK_BASE_URL", _DEEPSEEK_BASE).rstrip("/")
    return _OPENAI_FALLBACK


def _api_key_for(provider: str) -> str | None:
    if provider == "deepseek":
        return os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("LLM_API_KEY") or None
    return os.environ.get("LLM_API_KEY") or None


def load_config() -> LLMConfig:
    """主 provider 配置。"""
    provider = os.environ.get("LLM_PROVIDER", "deepseek").strip().lower()
    if provider not in _VALID_PROVIDERS:
        provider = "deepseek"
    return LLMConfig(
        provider=provider,
        base_url=_resolve_base_url(provider),
        model=os.environ.get("LLM_MODEL") or _default_model_for(provider),
        timeout=int(os.environ.get("LLM_TIMEOUT", DEFAULT_TIMEOUT)),
        api_key=_api_key_for(provider),
        rate_capacity=float(os.environ.get("LLM_RATE_CAPACITY", "0")),
        rate_refill=float(os.environ.get("LLM_RATE_REFILL", "1.0")),
    )


def _deepseek_config() -> LLMConfig | None:
    """从 DEEPSEEK_API_KEY 构造一个 DeepSeek 配置 (key 缺失则 None)。"""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        return None
    return LLMConfig(
        provider="deepseek",
        base_url=os.environ.get("DEEPSEEK_BASE_URL", _DEEPSEEK_BASE).rstrip("/"),
        model=os.environ.get("DEEPSEEK_MODEL", _DEEPSEEK_MODEL),
        timeout=int(os.environ.get("LLM_TIMEOUT", DEFAULT_TIMEOUT)),
        api_key=key,
        rate_capacity=0.0,
        rate_refill=1.0,
    )


def load_fallback_config() -> LLMConfig | None:
    """冗余 provider 配置。返回 None 表示不启用故障转移。

    优先级:
      1) 显式 LLM_FALLBACK_PROVIDER
      2) 便捷默认: 配了 DEEPSEEK_API_KEY 且主 provider 不是 deepseek → 自动用 DeepSeek 兜底
    """
    fb = os.environ.get("LLM_FALLBACK_PROVIDER", "").strip().lower()
    if fb:
        if fb not in _VALID_PROVIDERS:
            return None
        if fb == "deepseek":
            cfg = _deepseek_config()
            # 允许用 LLM_FALLBACK_* 覆盖
        else:
            cfg = LLMConfig(
                provider=fb,
                base_url=(os.environ.get("LLM_FALLBACK_BASE_URL") or _resolve_base_url(fb)).rstrip("/"),
                model=os.environ.get("LLM_FALLBACK_MODEL") or _default_model_for(fb),
                timeout=int(os.environ.get("LLM_TIMEOUT", DEFAULT_TIMEOUT)),
                api_key=os.environ.get("LLM_FALLBACK_API_KEY") or _api_key_for(fb),
                rate_capacity=0.0,
                rate_refill=1.0,
            )
        if cfg is None:
            return None
        # 通用覆盖
        if os.environ.get("LLM_FALLBACK_BASE_URL"):
            cfg.base_url = os.environ["LLM_FALLBACK_BASE_URL"].rstrip("/")
        if os.environ.get("LLM_FALLBACK_MODEL"):
            cfg.model = os.environ["LLM_FALLBACK_MODEL"]
        if os.environ.get("LLM_FALLBACK_API_KEY"):
            cfg.api_key = os.environ["LLM_FALLBACK_API_KEY"]
        return cfg

    # 便捷默认: 有 DeepSeek key 且主 provider 非 deepseek → 自动兜底
    primary = os.environ.get("LLM_PROVIDER", "deepseek").strip().lower()
    if primary != "deepseek":
        return _deepseek_config()
    return None
