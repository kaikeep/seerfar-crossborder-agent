# -*- coding: utf-8 -*-
"""OpenAI 兼容客户端 — 适配 vLLM / OpenAI / 任何 /v1/chat/completions 接口。

接口与 OllamaClient 对齐 (chat / chat_json / chat_messages / health / list_models +
属性 base_url / model / timeout), 让 react_base_agent 等调用方无感切换。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

import requests


class OpenAICompatClient:
    def __init__(self, base_url: str, model: str, timeout: int = 180,
                 api_key: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.api_key = api_key

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def health(self) -> bool:
        try:
            r = requests.get(f"{self.base_url}/models", headers=self._headers(), timeout=3)
            return r.status_code == 200
        except Exception:
            return False

    def list_models(self) -> List[str]:
        try:
            r = requests.get(f"{self.base_url}/models", headers=self._headers(), timeout=5)
            r.raise_for_status()
            return [m.get("id", "") for m in r.json().get("data", [])]
        except Exception:
            return []

    def _post(self, messages: List[Dict[str, str]], temperature: float,
              max_tokens: Optional[int], json_mode: bool) -> Dict[str, Any]:
        from .ollama_client import _acquire_rate_token  # 复用同一限流逻辑
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        r = requests.post(f"{self.base_url}/chat/completions",
                          json=payload, headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        choice = (data.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content", "") or ""
        usage_raw = data.get("usage") or {}
        return {
            "content": content,
            "usage": {
                "prompt_tokens": usage_raw.get("prompt_tokens", 0),
                "completion_tokens": usage_raw.get("completion_tokens", 0),
            },
            "raw": data,
        }

    def chat(self, prompt: str, system: Optional[str] = None, json_mode: bool = False,
             model: Optional[str] = None, temperature: float = 0.3,
             num_ctx: int = 8192, max_tokens: Optional[int] = None,
             max_retries: int = 3) -> Dict[str, Any]:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self._post(messages, temperature, max_tokens, json_mode)

    def chat_messages(self, messages: List[Dict[str, str]], temperature: float = 0.2,
                      num_ctx: int = 16384, max_retries: int = 3,
                      agent_key: Optional[str] = None) -> Dict[str, Any]:
        from .ollama_client import _acquire_rate_token
        _acquire_rate_token(agent_key)
        return self._post(messages, temperature, None, json_mode=False)

    def chat_json(self, prompt: str, system: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        from .ollama_client import _parse_json_robust
        result = self.chat(prompt, system=system, json_mode=True, **kwargs)
        content = result["content"].strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*\n?", "", content)
            content = re.sub(r"\n?```\s*$", "", content).strip()
        parsed = _parse_json_robust(content)
        if parsed is None:
            raise RuntimeError(f"模型输出非合法 JSON。前 500 字符: {content[:500]}")
        return {"data": parsed, "usage": result["usage"], "raw_content": content}
