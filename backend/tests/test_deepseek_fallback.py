# -*- coding: utf-8 -*-
"""DeepSeek provider + 故障转移 (fallback) 测试。不发真实请求。"""
import importlib

import pytest


@pytest.fixture
def clean_env(monkeypatch):
    for k in ("LLM_PROVIDER", "LLM_BASE_URL", "OLLAMA_URL", "LLM_MODEL", "LLM_API_KEY",
              "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
              "LLM_FALLBACK_PROVIDER", "LLM_FALLBACK_BASE_URL", "LLM_FALLBACK_MODEL",
              "LLM_FALLBACK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    yield monkeypatch


def _cfg():
    import agents.llm_config as c
    importlib.reload(c)
    return c


# ──────────── DeepSeek 作为主 provider ────────────
def test_deepseek_provider_defaults(clean_env):
    clean_env.setenv("LLM_PROVIDER", "deepseek")
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-test")
    cfg = _cfg().load_config()
    assert cfg.provider == "deepseek"
    assert cfg.base_url == "https://api.deepseek.com"
    assert cfg.model == "deepseek-chat"
    assert cfg.api_key == "sk-test"


def test_deepseek_model_override(clean_env):
    clean_env.setenv("LLM_PROVIDER", "deepseek")
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-x")
    clean_env.setenv("DEEPSEEK_MODEL", "deepseek-reasoner")
    cfg = _cfg().load_config()
    assert cfg.model == "deepseek-reasoner"


def test_deepseek_factory_returns_openai_compat(clean_env):
    clean_env.setenv("LLM_PROVIDER", "deepseek")
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-x")
    import agents.llm_config; importlib.reload(agents.llm_config)
    import agents.ollama_client as oc; importlib.reload(oc)
    oc.reset_client()
    client = oc.get_client()
    from agents.openai_client import OpenAICompatClient
    # 无 fallback (主就是 deepseek) → 直接返回 OpenAICompatClient
    assert isinstance(client, OpenAICompatClient)
    assert client.base_url == "https://api.deepseek.com"
    oc.reset_client()


# ──────────── Fallback 配置探测 ────────────
def test_no_fallback_by_default(clean_env):
    assert _cfg().load_fallback_config() is None


def test_deepseek_key_auto_enables_fallback(clean_env):
    # 主 ollama + 配了 DEEPSEEK_API_KEY → 自动用 DeepSeek 兜底
    clean_env.setenv("LLM_PROVIDER", "ollama")   # 默认已是 deepseek，这里显式测 ollama 主+ds兜底
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-auto")
    fb = _cfg().load_fallback_config()
    assert fb is not None
    assert fb.provider == "deepseek"
    assert fb.api_key == "sk-auto"


def test_explicit_fallback_provider(clean_env):
    clean_env.setenv("LLM_FALLBACK_PROVIDER", "deepseek")
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-fb")
    fb = _cfg().load_fallback_config()
    assert fb and fb.provider == "deepseek" and fb.api_key == "sk-fb"


def test_deepseek_primary_no_self_fallback(clean_env):
    # 主已是 deepseek → 不再把 deepseek 当 fallback
    clean_env.setenv("LLM_PROVIDER", "deepseek")
    clean_env.setenv("DEEPSEEK_API_KEY", "sk-x")
    assert _cfg().load_fallback_config() is None


# ──────────── FallbackLLMClient 行为 ────────────
class _FakePrimary:
    base_url = "http://primary"; model = "local"; timeout = 180
    def __init__(self, mode): self.mode = mode
    def chat(self, *a, **k):
        if self.mode == "infra":
            raise RuntimeError("Ollama 调用超时 timeout")
        if self.mode == "biz":
            raise ValueError("JSON 解析失败")
        return {"content": "primary-ok", "usage": {}}
    def chat_json(self, *a, **k): return {"data": {"x": 1}, "usage": {}}
    def chat_messages(self, *a, **k): return self.chat()
    def health(self): return self.mode != "infra"
    def list_models(self): return ["local"]


class _FakeFallback:
    base_url = "https://api.deepseek.com"; model = "deepseek-chat"; timeout = 180
    def chat(self, *a, **k): return {"content": "deepseek-ok", "usage": {}}
    def chat_json(self, *a, **k): return {"data": {"y": 2}, "usage": {}}
    def chat_messages(self, *a, **k): return self.chat()
    def health(self): return True
    def list_models(self): return ["deepseek-chat"]


def test_fallback_switches_on_infra_error():
    from agents.fallback_client import FallbackLLMClient
    c = FallbackLLMClient(_FakePrimary("infra"), _FakeFallback())
    out = c.chat("hi")
    assert out["content"] == "deepseek-ok"   # 切到了 DeepSeek


def test_fallback_not_triggered_on_business_error():
    from agents.fallback_client import FallbackLLMClient
    c = FallbackLLMClient(_FakePrimary("biz"), _FakeFallback())
    with pytest.raises(ValueError):   # 业务错误不切, 原样抛出
        c.chat("hi")


def test_fallback_primary_ok_no_switch():
    from agents.fallback_client import FallbackLLMClient
    c = FallbackLLMClient(_FakePrimary("ok"), _FakeFallback())
    assert c.chat("hi")["content"] == "primary-ok"


def test_fallback_health_either():
    from agents.fallback_client import FallbackLLMClient
    c = FallbackLLMClient(_FakePrimary("infra"), _FakeFallback())
    assert c.health() is True   # primary 挂了但 fallback 健康
