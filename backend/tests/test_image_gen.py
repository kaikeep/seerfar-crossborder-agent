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


# ── 图生图（1688 实拍图 + 俄语文本 → 本地化图）──
def test_fetch_image_bytes_skips_mock_and_empty():
    assert IG.fetch_image_bytes("mock://x.png") is None
    assert IG.fetch_image_bytes("") is None


def test_fetch_image_bytes_success(monkeypatch):
    import requests

    class _R:
        status_code = 200
        content = b"IMGDATA"
    monkeypatch.setattr(requests, "get", lambda *a, **k: _R())
    assert IG.fetch_image_bytes("https://1688/x.jpg") == b"IMGDATA"


def test_fetch_image_bytes_http_error(monkeypatch):
    import requests

    class _R:
        status_code = 403
        content = b""
    monkeypatch.setattr(requests, "get", lambda *a, **k: _R())
    assert IG.fetch_image_bytes("https://1688/x.jpg") is None


def test_edit_image_mock_by_default():
    r = IG.edit_image(b"imgdata", "俄语本地化主图")
    assert r["provider"] == "mock" and r["images"][0]["url"].startswith("mock://")


def test_edit_image_no_bytes_returns_mock():
    assert IG.edit_image(b"", "p")["provider"] == "mock"


def test_edit_image_openai_path(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(IG, "_openai_edit", lambda b, p, s: {
        "ok": True, "provider": "openai",
        "images": [{"url": None, "b64_json": "QkFS", "index": 0}], "note": "x"})
    r = IG.edit_image(b"img", "p")
    assert r["provider"] == "openai" and r["images"][0]["b64_json"] == "QkFS"


def test_edit_image_openai_failure_falls_back(monkeypatch):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setattr(IG, "_openai_edit", lambda *a: None)
    assert IG.edit_image(b"img", "p")["provider"] == "mock"


def test_localize_images_edits_and_skips_failed_downloads(monkeypatch):
    monkeypatch.setattr(IG, "fetch_image_bytes",
                        lambda u, timeout=20: b"data" if u.endswith("ok.jpg") else None)
    monkeypatch.setattr(IG, "edit_image", lambda data, prompt, size=None: {
        "provider": "mock", "images": [{"url": "mock://e.png", "b64_json": None, "index": 0}]})
    out = IG.localize_images(["http://1688/ok.jpg", "http://1688/bad.jpg"], "俄语本地化")
    assert len(out) == 1                        # bad.jpg 下载失败被跳过
    assert out[0]["source_url"].endswith("ok.jpg")
    assert out[0]["purpose"] == "localized"
    assert out[0]["image"]["url"] == "mock://e.png"


def test_localize_for_briefs_pairs_and_falls_back(monkeypatch):
    """1688图[i] 配 brief[i] 图生图；图不够时该 brief 回退纯文生图。"""
    monkeypatch.setattr(IG, "fetch_image_bytes", lambda u, timeout=20: b"data")
    monkeypatch.setattr(IG, "edit_image", lambda data, prompt, size=None: {
        "provider": "openai-edit", "images": [{"url": "edited", "b64_json": None, "index": 0}]})
    monkeypatch.setattr(IG, "generate_image", lambda prompt, size=None, n=1: {
        "provider": "openai-gen", "images": [{"url": "generated", "b64_json": None, "index": 0}]})
    briefs = [{"image_no": 1, "purpose": "主图", "copy_ru": "Скидка"},
              {"image_no": 2, "purpose": "场景"}]
    out = IG.localize_for_briefs(["http://1688/a.jpg"], briefs)   # 只有 1 张实拍图
    assert len(out) == 2
    assert out[0]["source_url"] == "http://1688/a.jpg" and out[0]["provider"] == "openai-edit"
    assert out[1]["source_url"] is None and out[1]["provider"] == "openai-gen"  # 第二条 → 文生图
