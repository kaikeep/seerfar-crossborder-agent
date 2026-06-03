# -*- coding: utf-8 -*-
"""SKU 级关键词富集：Seerfar 关键词反查 → sku_keyword_daily（之前一直空着）。

职责：
  1. refresh_sku_keywords(): 反查一批 SKU 的真实搜索词，归一化后落 sku_keyword_daily。
     ⭐ 缓存优先：同 SKU N 天内有数据就跳过，不重复烧额度。
  2. sku_keywords_for_category(): 给 listing 读——按类目取 SKU 级真实热搜词（top-k）。

成本守卫：调真实 API 前先 ensure_quota；测试一律注入假 client，不打网络。
单位约定：与 CSV 导入的 *_daily 表一致——百分比归一到 0-1（除 100）；
         exposure/conversion 贡献度本就是 0-1 分数，原样存。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from services.common import connect as _conn, now_str as _now


def _pct(v) -> Optional[float]:
    """百分比数字（如 47.7）→ 0.477。None 透传。"""
    if v is None:
        return None
    try:
        return round(float(v) / 100.0, 6)
    except (TypeError, ValueError):
        return None


def _num(v) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _map_record(rec: Dict[str, Any], sku: Any, platform: str) -> Dict[str, Any]:
    """backsearch 单条 record → sku_keyword_daily 列。"""
    dim = rec.get("dimension") or {}
    cats = rec.get("categories") or []
    return {
        "platform": platform.upper(),
        "snapshot_date": datetime.now().strftime("%Y-%m-%d"),
        "category_id": cats[0] if cats else None,
        "sku": str(sku),
        "keyword": rec.get("query"),
        "monthly_search_heat": _num(rec.get("searchVolume")),
        "monthly_search_growth": _pct(rec.get("count30GrowthRate")),
        "conversion_concentration": _pct(rec.get("conversionSharing")),
        "market_space": _num(rec.get("marketSpace")),
        "return_rate": _pct(rec.get("returnCancellationRate")),
        "product_count": _num(rec.get("productCount")),
        "rival_count": _num(rec.get("competingProducts")),
        "title_density": _num(rec.get("titleDensity")),
        "word_count": _num(rec.get("wordCount")),
        "position_rank": _num(dim.get("naturalRank")),
        "keyword_type": dim.get("type"),                  # 0 自然 / 1 广告
        "exposure_share": _num(dim.get("exposure")),      # 已是 0-1 分数
        "conversion_share": _num(dim.get("conversion")),
        "ad_competitor_count": _num(dim.get("adRivalCount")),
    }


def _has_fresh(conn, platform: str, sku: str, max_age_days: int) -> bool:
    cutoff = (datetime.now() - timedelta(days=max_age_days)).strftime("%Y-%m-%d %H:%M:%S")
    row = conn.execute(
        "SELECT 1 FROM sku_keyword_daily WHERE platform=? AND sku=? AND created_at>=? LIMIT 1",
        (platform.upper(), str(sku), cutoff),
    ).fetchone()
    return row is not None


def _upsert_sku(conn, sku: str, platform: str, records: List[Dict[str, Any]]) -> int:
    """刷新某 SKU 的关键词集：先删旧、再插新（该 SKU 整组替换，保持最新快照）。"""
    conn.execute(
        "DELETE FROM sku_keyword_daily WHERE platform=? AND sku=?",
        (platform.upper(), str(sku)),
    )
    n = 0
    now = _now()
    for rec in records:
        m = _map_record(rec, sku, platform)
        if not m["keyword"]:
            continue
        cols = list(m.keys()) + ["created_at"]
        vals = list(m.values()) + [now]
        conn.execute(
            f"INSERT INTO sku_keyword_daily ({','.join(cols)}) "
            f"VALUES ({','.join('?' * len(cols))})",
            vals,
        )
        n += 1
    return n


def refresh_sku_keywords(
    db_path: str,
    sku_ids: List[Any],
    platform: str = "ozon",
    client=None,
    max_age_days: int = 7,
    min_quota: int = 1,
) -> Dict[str, Any]:
    """反查 SKU 关键词并落 sku_keyword_daily。缓存优先 + 额度守卫。

    client: 注入 SeerfarClient（测试传假对象）；不传则用 get_client()。
    返回 {fetched, skipped, inserted, errors}。
    """
    if client is None:
        from services.seerfar_client import get_client
        client = get_client()

    conn = _conn(db_path)
    fetched, skipped, inserted, errors = 0, 0, 0, []
    try:
        # 先挑出需要真正调 API 的 SKU（其余命中缓存跳过）
        to_fetch = [s for s in sku_ids if not _has_fresh(conn, platform, str(s), max_age_days)]
        skipped = len(sku_ids) - len(to_fetch)
        if not to_fetch:
            return {"fetched": 0, "skipped": skipped, "inserted": 0, "errors": []}

        # 额度守卫：真调前确认还有额度
        try:
            client.ensure_quota(min_remaining=min_quota)
        except Exception as e:
            return {"fetched": 0, "skipped": skipped, "inserted": 0,
                    "errors": [f"额度守卫拦截: {e}"]}

        for sku in to_fetch:
            try:
                records = client.keyword_backsearch([sku], platform=platform)
                inserted += _upsert_sku(conn, str(sku), platform, records)
                fetched += 1
            except Exception as e:
                errors.append(f"sku {sku}: {e}")
        conn.commit()
        return {"fetched": fetched, "skipped": skipped, "inserted": inserted, "errors": errors}
    finally:
        conn.close()


def sku_keywords_for_category(
    db_path: str, category_id: str, platform: str = "OZON", k: int = 20,
) -> List[Dict[str, Any]]:
    """给 listing 读：某类目下 SKU 级真实热搜词 top-k（按曝光贡献度 + 月搜热度）。
    sku_keyword_daily 为空（未富集）时返回 []，调用方回退类目级。"""
    conn = _conn(db_path)
    try:
        rows = conn.execute(
            "SELECT keyword, monthly_search_heat, exposure_share, conversion_share, keyword_type "
            "FROM sku_keyword_daily WHERE platform=? AND category_id=? AND keyword IS NOT NULL "
            "ORDER BY COALESCE(exposure_share,0) DESC, COALESCE(monthly_search_heat,0) DESC "
            "LIMIT ?",
            (platform.upper(), category_id, k),
        ).fetchall()
        # 去重关键词（不同 SKU 可能命中同词）
        seen, out = set(), []
        for r in rows:
            kw = (r["keyword"] or "").strip()
            if kw and kw not in seen:
                seen.add(kw)
                out.append(dict(r))
        return out
    finally:
        conn.close()
