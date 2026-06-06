# -*- coding: utf-8 -*-
"""LLM provider 工厂 + 配置解析测试 (不发真实请求)。"""
import importlib

import pytest


@pytest.fixture
def clean_env(monkeypatch):
    for k in ("LLM_PROVIDER", "LLM_BASE_URL", "OLLAMA_URL", "LLM_MODEL",
              "LLM_TIMEOUT", "LLM_API_KEY", "LLM_RATE_CAPACITY", "LLM_RATE_REFILL"):
        monkeypatch.delenv(k, raising=False)
    yield monkeypatch


def _fresh_config():
    import agents.llm_config as c
    importlib.reload(c)
    return c.load_config()


def test_default_provider_deepseek(clean_env):
    cfg = _fresh_config()
    assert cfg.provider == "deepseek"
    assert cfg.base_url == "https://api.deepseek.com"
    assert cfg.model == "deepseek-chat"


def test_ollama_url_env_respected(clean_env):
    clean_env.setenv("LLM_PROVIDER", "ollama")
    clean_env.setenv("OLLAMA_URL", "http://ollama:11434")
    cfg = _fresh_config()
    assert cfg.base_url == "http://ollama:11434"


def test_llm_base_url_takes_precedence(clean_env):
    clean_env.setenv("OLLAMA_URL", "http://ollama:11434")
    clean_env.setenv("LLM_BASE_URL", "http://gateway:9000")
    cfg = _fresh_config()
    assert cfg.base_url == "http://gateway:9000"


def test_openai_provider_selected(clean_env):
    clean_env.setenv("LLM_PROVIDER", "openai")
    clean_env.setenv("LLM_BASE_URL", "http://vllm:8000/v1")
    clean_env.setenv("LLM_MODEL", "qwen2.5-7b")
    cfg = _fresh_config()
    assert cfg.provider == "openai"
    assert cfg.model == "qwen2.5-7b"


def test_factory_returns_openai_client(clean_env):
    clean_env.setenv("LLM_PROVIDER", "openai")
    clean_env.setenv("LLM_BASE_URL", "http://vllm:8000/v1")
    import agents.llm_config
    importlib.reload(agents.llm_config)
    import agents.ollama_client as oc
    importlib.reload(oc)
    oc.reset_client()
    client = oc.get_client()
    from agents.openai_client import OpenAICompatClient
    assert isinstance(client, OpenAICompatClient)
    assert client.base_url == "http://vllm:8000/v1"
    oc.reset_client()


def test_factory_returns_ollama_client(clean_env):
    clean_env.setenv("LLM_PROVIDER", "ollama")   # 默认已是 deepseek，显式选 ollama 测工厂
    import agents.llm_config
    importlib.reload(agents.llm_config)
    import agents.ollama_client as oc
    importlib.reload(oc)
    oc.reset_client()
    client = oc.get_client()
    assert isinstance(client, oc.OllamaClient)
    oc.reset_client()


def test_invalid_provider_falls_back_to_default(clean_env):
    clean_env.setenv("LLM_PROVIDER", "bananas")
    cfg = _fresh_config()
    assert cfg.provider == "deepseek"   # 非法值回退到默认 provider


def test_client_interface_parity():
    """两个 client 都要有统一接口方法。"""
    from agents.ollama_client import OllamaClient
    from agents.openai_client import OpenAICompatClient
    for cls in (OllamaClient, OpenAICompatClient):
        for m in ("chat", "chat_json", "chat_messages", "health", "list_models"):
            assert callable(getattr(cls, m, None)), f"{cls.__name__} 缺 {m}"
