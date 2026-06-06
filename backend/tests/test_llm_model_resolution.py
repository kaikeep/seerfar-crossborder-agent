# -*- coding: utf-8 -*-
"""get_client 模型解析：确保切 DeepSeek 只改 env、不用动每个 agent 的 DEFAULT_MODEL。

修复前 bug：agent 把写死的 'qwen3.5:latest' 传进 get_client，会覆盖掉远程 provider 的
模型 → 即使 LLM_PROVIDER=deepseek 也会拿 ollama 模型名请求 DeepSeek → model-not-found。
"""
import pytest

from agents import ollama_client as OC


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(OC, "_default_client", None)
    for k in ("LLM_PROVIDER", "LLM_MODEL", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL",
              "LLM_FALLBACK_PROVIDER", "LLM_API_KEY", "LLM_BASE_URL", "OLLAMA_URL"):
        monkeypatch.delenv(k, raising=False)
    yield


def test_ollama_default_honors_agent_model(monkeypatch):
    """provider=ollama：agent 传的模型名生效（行为不变）。"""
    monkeypatch.setenv("LLM_PROVIDER", "ollama")   # 默认已是 deepseek，显式选 ollama
    c = OC.get_client("qwen3.5:latest")
    assert getattr(c, "model") == "qwen3.5:latest"


def test_deepseek_ignores_agent_ollama_model(monkeypatch):
    """provider=deepseek 时，agent 传的 ollama 模型名被忽略，用 deepseek 模型。"""
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    c = OC.get_client("qwen3.5:latest")          # agent 仍传 ollama 默认名
    assert getattr(c, "model") == "deepseek-chat"  # 修复点：没被 qwen 覆盖


def test_explicit_llm_model_env_wins(monkeypatch):
    """显式 LLM_MODEL 永远最高优先（盖过 agent 传入）。"""
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "my-custom-model")
    c = OC.get_client("qwen3.5:latest")
    assert getattr(c, "model") == "my-custom-model"


def test_deepseek_custom_model_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-reasoner")
    c = OC.get_client("qwen3.5:latest")
    assert getattr(c, "model") == "deepseek-reasoner"
