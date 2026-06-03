# -*- coding: utf-8 -*-
"""CORS 白名单环境变量解析测试。"""
import importlib
import os

import pytest


@pytest.fixture
def reload_main(monkeypatch):
    """按需用指定环境变量重载 main 模块, 读取其 CORS 配置。"""
    def _load(env: dict):
        for k in ("ALLOWED_ORIGINS", "FRONTEND_ORIGIN"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        import main
        importlib.reload(main)
        return main
    yield _load
    # 收尾: 还原成默认
    import main
    importlib.reload(main)


def test_default_is_wildcard_no_credentials(reload_main):
    m = reload_main({})
    assert m._CORS_ORIGINS == ["*"]
    assert m._ALLOW_CREDENTIALS is False


def test_allowed_origins_single(reload_main):
    m = reload_main({"ALLOWED_ORIGINS": "https://seerfar.example.com"})
    assert m._CORS_ORIGINS == ["https://seerfar.example.com"]
    assert m._ALLOW_CREDENTIALS is True


def test_allowed_origins_multi_csv(reload_main):
    m = reload_main({"ALLOWED_ORIGINS": "https://a.com, https://b.com ,https://c.com"})
    assert m._CORS_ORIGINS == ["https://a.com", "https://b.com", "https://c.com"]
    assert m._ALLOW_CREDENTIALS is True


def test_frontend_origin_fallback(reload_main):
    m = reload_main({"FRONTEND_ORIGIN": "https://only.example.com"})
    assert m._CORS_ORIGINS == ["https://only.example.com"]


def test_allowed_origins_takes_precedence(reload_main):
    m = reload_main({
        "ALLOWED_ORIGINS": "https://primary.com",
        "FRONTEND_ORIGIN": "https://secondary.com",
    })
    assert m._CORS_ORIGINS == ["https://primary.com"]
