# -*- coding: utf-8 -*-
"""汇率服务测试（关键路径：profit_calculator 用它折算 RUB↔CNY）。

全程 mock，不打网络：patch SOURCES / 磁盘缓存 / 内存缓存。覆盖 5 级兜底链。
"""
from datetime import datetime, timedelta

import pytest

from services import exchange_rate as FX


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _boom():
    raise AssertionError("不该走网络")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    # 每个测试前清内存缓存 + 禁止真写盘，保证互不污染、不碰真实 fx_cache.json
    monkeypatch.setattr(FX, "_memory_cache", {})
    monkeypatch.setattr(FX, "_save_disk_cache", lambda data: None)
    yield


# ── 新鲜度判定 ──
def test_is_fresh_true():
    assert FX._is_fresh(_iso(datetime.now())) is True


def test_is_fresh_false_when_old():
    assert FX._is_fresh(_iso(datetime.now() - timedelta(hours=25))) is False


def test_is_fresh_false_on_garbage():
    assert FX._is_fresh("not-a-date") is False


# ── 兜底链 ──
def test_network_success(monkeypatch):
    monkeypatch.setattr(FX, "_load_disk_cache", lambda: None)
    monkeypatch.setattr(FX, "SOURCES", [("fake", lambda: 0.0815)])
    r = FX.get_rub_to_cny(force_refresh=True)
    assert r["rate"] == 0.0815 and r["source"] == "fake" and r["is_fresh"] is True


def test_memory_cache_hit_skips_network(monkeypatch):
    monkeypatch.setattr(FX, "_memory_cache", {
        "rate": 0.08, "source": "open.er-api.com",
        "fetched_at": _iso(datetime.now()), "is_fresh": True, "ttl_hours": 24,
    })
    monkeypatch.setattr(FX, "SOURCES", [("boom", _boom)])  # 若走网络会炸
    assert FX.get_rub_to_cny()["rate"] == 0.08


def test_all_sources_fail_hardcoded(monkeypatch):
    monkeypatch.setattr(FX, "_load_disk_cache", lambda: None)
    monkeypatch.setattr(FX, "SOURCES", [("a", lambda: None), ("b", lambda: None)])
    r = FX.get_rub_to_cny(force_refresh=True)
    assert r["rate"] == FX.FALLBACK_RUB_TO_CNY
    assert r["source"] == "fallback:hardcoded" and r["is_fresh"] is False


def test_stale_disk_used_when_network_fails(monkeypatch):
    stale = {"rate": 0.0799, "source": "open.er-api.com",
             "fetched_at": _iso(datetime.now() - timedelta(hours=99))}
    monkeypatch.setattr(FX, "_load_disk_cache", lambda: stale)
    monkeypatch.setattr(FX, "SOURCES", [("a", lambda: None)])
    r = FX.get_rub_to_cny(force_refresh=True)
    assert r["rate"] == 0.0799 and "stale" in r["source"] and r["is_fresh"] is False


def test_zero_or_negative_rate_rejected(monkeypatch):
    """源返回 0/负值视为无效 → 跳过，落兜底。"""
    monkeypatch.setattr(FX, "_load_disk_cache", lambda: None)
    monkeypatch.setattr(FX, "SOURCES", [("bad", lambda: 0.0), ("neg", lambda: -1.0)])
    r = FX.get_rub_to_cny(force_refresh=True)
    assert r["source"] == "fallback:hardcoded"


def test_get_rate_returns_float(monkeypatch):
    monkeypatch.setattr(FX, "_load_disk_cache", lambda: None)
    monkeypatch.setattr(FX, "SOURCES", [("fake", lambda: 0.077)])
    v = FX.get_rate(force_refresh=True)
    assert isinstance(v, float) and v == 0.077
