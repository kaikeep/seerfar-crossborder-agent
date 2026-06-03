# -*- coding: utf-8 -*-
"""图像生成接口测试：mock 默认 + OpenAI 可选 + 失败回退（全程不打网络）。"""
import json

import pytest

from services import image_gen as IG


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("IMAGE_PROVIDER", "OPENAI_API_KEY", "OPENAI_IMAGE_MODEL",
              "IMAGE_SIZE", "OPENAI_IMAGE_BASE", "IMAGE_TIMEOUT"):
        monkeypatch.delenv(k, raising=False)
    yield


# ── mock 默认 ──
def test_mock_by_default():
    r = IG.generate_image("一只猫")
    assert r["ok"] and r["provider"] == "mock"
    assert r["images"][0]["url"].startswith("mock://image/")


def test_mock_is_deterministic():
    a = IG.generate_image("同样的提示", size="512x512")
    b = IG.generate_image("同样的提示", size="512x512")
    assert a["images"][0]["url"] == b["images"][0]["url"]


def test_mock_respects_n():
    r = IG.generate_image("猫", n=3)
    assert len(r["images"]) == 3


# ── provider 状态 ──
def test_provider_status_default_is_none():
    s = IG.provider_status()
    assert s["provider"] == "none" and s["enabled"] is False


def test_provider_status_enabled(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    assert IG.provider_status()["enabled"] is True


def test_openai_set_but_no_key_not_enabled(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    assert IG.provider_status()["enabled"] is False


# ── OpenAI 路径 ──
def test_openai_path_used_when_enabled(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(IG, "_openai_generate", lambda prompt, size, n: {
        "ok": True, "provider": "openai", "model": "gpt-image-1", "size": size,
        "images": [{"url": "https://img/1.png", "b64_json": None, "index": 0}],
        "note": "openai 生成",
    })
    r = IG.generate_image("猫")
    assert r["provider"] == "openai" and r["images"][0]["url"] == "https://img/1.png"


def test_openai_failure_falls_back_to_mock(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(IG, "_openai_generate", lambda *a, **k: None)  # 模拟真实调用失败
    r = IG.generate_image("猫")
    assert r["provider"] == "mock" and "openai 失败" in r["note"]


def test_openai_generate_parses_b64_response(monkeypatch):
    """直接测 _openai_generate 的 HTTP 解析（mock urlopen，不打网络）。"""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")

    class _Resp:
        def __init__(self, payload):
            self._p = payload
        def read(self):
            return json.dumps(self._p).encode("utf-8")
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    payload = {"data": [{"b64_json": "QUJD"}]}
    monkeypatch.setattr(IG.urllib.request, "urlopen",
                        lambda req, timeout=60: _Resp(payload))
    r = IG._openai_generate("猫", "1024x1024", 1)
    assert r["provider"] == "openai" and r["images"][0]["b64_json"] == "QUJD"


def test_openai_generate_returns_none_without_key():
    assert IG._openai_generate("猫", "1024x1024", 1) is None


# ── brief → prompt → 批量 ──
def test_brief_to_prompt_includes_fields():
    p = IG.brief_to_prompt({
        "purpose": "CTR 主图", "scene_cn": "白底产品",
        "copy_ru": "Скидка", "design_note_cn": "高对比",
    })
    assert "CTR 主图" in p and "白底产品" in p and "Скидка" in p


def test_generate_for_briefs_aligns_to_input():
    briefs = [
        {"image_no": 1, "purpose": "主图", "scene_cn": "a"},
        {"image_no": 2, "purpose": "场景", "scene_cn": "b"},
    ]
    out = IG.generate_for_briefs(briefs)
    assert len(out) == 2
    assert out[0]["image_no"] == 1 and out[0]["provider"] == "mock"
    assert out[0]["image"]["url"].startswith("mock://")
