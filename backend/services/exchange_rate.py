# -*- coding: utf-8 -*-
"""
汇率服务 — RUB ↔ CNY（俄罗斯卢布 ↔ 人民币）

设计:
  - 优先调用免费公开 API（多源 fallback）
  - 24h 内存 + 文件缓存（避免高频调用 + 离线可用）
  - 全部源都失败时回退到硬编码兜底值（=之前 ProfitCalculator 一直用的值）
  - 不依赖任何 API key

数据源（按优先级）:
  1. https://open.er-api.com/v6/latest/RUB     (无 key，限速宽松)
  2. https://api.exchangerate.host/latest      (无 key)
  3. 硬编码兜底 0.078
"""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional
import urllib.request
import urllib.error

# 兜底值（与之前 ProfitCalculator 写死的一致）
FALLBACK_RUB_TO_CNY = 0.078

# 缓存文件路径
_CACHE_DIR = Path(__file__).resolve().parent.parent / "data"
_CACHE_FILE = _CACHE_DIR / "fx_cache.json"

# 缓存有效期（小时）
CACHE_TTL_HOURS = 24


def _http_get_json(url: str, timeout: int = 8) -> Optional[Dict[str, Any]]:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Seerfar-Dashboard/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, Exception) as e:
        print(f"[fx] {url} 失败: {type(e).__name__}: {e}")
        return None


# ───── 数据源实现 ─────
def _source_open_er_api() -> Optional[float]:
    """https://open.er-api.com/v6/latest/RUB → rates.CNY"""
    d = _http_get_json("https://open.er-api.com/v6/latest/RUB")
    if d and d.get("result") == "success":
        cny = (d.get("rates") or {}).get("CNY")
        if cny and cny > 0:
            return float(cny)
    return None


def _source_exchangerate_host() -> Optional[float]:
    """https://api.exchangerate.host/latest?base=RUB&symbols=CNY → rates.CNY"""
    d = _http_get_json("https://api.exchangerate.host/latest?base=RUB&symbols=CNY")
    if d:
        cny = (d.get("rates") or {}).get("CNY")
        if cny and cny > 0:
            return float(cny)
    return None


SOURCES = [
    ("open.er-api.com", _source_open_er_api),
    ("exchangerate.host", _source_exchangerate_host),
]


# ───── 缓存 ─────
_memory_cache: Dict[str, Any] = {}


def _load_disk_cache() -> Optional[Dict[str, Any]]:
    if not _CACHE_FILE.exists():
        return None
    try:
        return json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _save_disk_cache(data: Dict[str, Any]) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"[fx] 写缓存失败: {e}")


def _is_fresh(cached_at_iso: str, ttl_hours: int = CACHE_TTL_HOURS) -> bool:
    try:
        cached_at = datetime.fromisoformat(cached_at_iso)
        return datetime.now() - cached_at < timedelta(hours=ttl_hours)
    except Exception:
        return False


# ───── 主入口 ─────
def get_rub_to_cny(force_refresh: bool = False) -> Dict[str, Any]:
    """获取 1 RUB = ? CNY 的最新汇率。

    返回:
      {
        "rate": 0.0781,                           # 数值
        "source": "open.er-api.com",              # 来源 / "cache" / "fallback"
        "fetched_at": "2026-05-25T12:30:00",
        "is_fresh": True,                         # 是否在 TTL 内
        "ttl_hours": 24,
      }
    """
    global _memory_cache

    # 1) 内存缓存
    if not force_refresh and _memory_cache.get("rate"):
        if _is_fresh(_memory_cache.get("fetched_at", "")):
            return {**_memory_cache, "source": _memory_cache.get("source", "cache:memory")}

    # 2) 磁盘缓存
    if not force_refresh:
        disk = _load_disk_cache()
        if disk and disk.get("rate") and _is_fresh(disk.get("fetched_at", "")):
            _memory_cache = disk
            return {**disk, "source": f"cache:disk(was {disk.get('source')})"}

    # 3) 网络拉取
    for name, fn in SOURCES:
        try:
            rate = fn()
            if rate and rate > 0:
                data = {
                    "rate": round(rate, 6),
                    "source": name,
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                    "is_fresh": True,
                    "ttl_hours": CACHE_TTL_HOURS,
                }
                _memory_cache = data
                _save_disk_cache(data)
                return data
        except Exception as e:
            print(f"[fx] 源 {name} 异常: {e}")
            continue

    # 4) 网络全失败 → 用磁盘缓存（哪怕过期）
    disk = _load_disk_cache()
    if disk and disk.get("rate"):
        return {**disk, "source": f"cache:disk(stale, was {disk.get('source')})", "is_fresh": False}

    # 5) 最终兜底
    return {
        "rate": FALLBACK_RUB_TO_CNY,
        "source": "fallback:hardcoded",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "is_fresh": False,
        "ttl_hours": CACHE_TTL_HOURS,
        "note": f"所有汇率源均失败，使用硬编码值 {FALLBACK_RUB_TO_CNY}",
    }


def get_rate(force_refresh: bool = False) -> float:
    """简化版：只要 float。"""
    return float(get_rub_to_cny(force_refresh)["rate"])
