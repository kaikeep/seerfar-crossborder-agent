# -*- coding: utf-8 -*-
"""Seerfar 关键词反查富集测试（全程 mock，绝不打真实网络/烧额度）。"""
import sqlite3
from pathlib import Path

import pytest

from services import keyword_enrichment as KE
from services.seerfar_client import SeerfarClient, SeerfarError

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "kw.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return str(p)


class FakeClient:
    """假 SeerfarClient：记录调用次数，不联网。"""
    def __init__(self, records, remaining=100):
        self._records = records
        self.remaining = remaining
        self.backsearch_calls = 0

    def ensure_quota(self, min_remaining=1):
        if self.remaining < min_remaining:
            raise SeerfarError(8000, "额度不足")
        return self.remaining

    def keyword_backsearch(self, sku_ids, platform="ozon", **kw):
        self.backsearch_calls += 1
        return self._records


# 一条贴近真实响应的 backsearch record
_REC = {
    "query": "кроссовки женские", "queryCn": "女士运动鞋",
    "categories": ["15621032_15621048_91248"],
    "searchVolume": 1389359, "count30GrowthRate": 24.9,
    "conversionSharing": 30.5, "marketSpace": 328, "returnCancellationRate": 54.4,
    "productCount": 1015144, "competingProducts": 4240, "titleDensity": 1.0, "wordCount": 2,
    "dimension": {"naturalRank": 3, "type": 0, "exposure": 0.36, "conversion": 0.21,
                  "adRivalCount": 12},
}


# ── 归一化映射 ──
def test_map_record_normalization():
    m = KE._map_record(_REC, sku=123, platform="ozon")
    assert m["sku"] == "123"
    assert m["keyword"] == "кроссовки женские"
    assert m["category_id"] == "15621032_15621048_91248"
    assert m["monthly_search_heat"] == 1389359
    assert m["return_rate"] == 0.544           # 54.4% → 0.544
    assert m["conversion_concentration"] == 0.305
    assert m["monthly_search_growth"] == 0.249
    assert m["exposure_share"] == 0.36         # 贡献度本就是 0-1，原样
    assert m["keyword_type"] == 0
    assert m["position_rank"] == 3


# ── 富集 + 缓存 ──
def test_refresh_inserts_and_caches(db):
    fake = FakeClient([_REC])
    r1 = KE.refresh_sku_keywords(db, [123], platform="ozon", client=fake, max_age_days=7)
    assert r1["fetched"] == 1 and r1["inserted"] == 1 and r1["skipped"] == 0
    assert fake.backsearch_calls == 1
    # 第二次：命中缓存 → 不再调 API
    r2 = KE.refresh_sku_keywords(db, [123], platform="ozon", client=fake, max_age_days=7)
    assert r2["skipped"] == 1 and r2["fetched"] == 0
    assert fake.backsearch_calls == 1          # 未增加


def test_refresh_quota_guard_blocks(db):
    fake = FakeClient([_REC], remaining=0)     # 没额度了
    r = KE.refresh_sku_keywords(db, [999], platform="ozon", client=fake, min_quota=1)
    assert r["fetched"] == 0 and r["errors"]
    assert fake.backsearch_calls == 0          # 守卫拦在调用前


def test_refresh_upsert_replaces(db):
    fake = FakeClient([_REC])
    KE.refresh_sku_keywords(db, [123], platform="ozon", client=fake, max_age_days=0)
    # max_age_days=0 → 不命中缓存，重新拉，应替换而非累加
    KE.refresh_sku_keywords(db, [123], platform="ozon", client=fake, max_age_days=0)
    conn = sqlite3.connect(db)
    n = conn.execute("SELECT COUNT(*) FROM sku_keyword_daily WHERE sku='123'").fetchone()[0]
    conn.close()
    assert n == 1                              # 整组替换，没累加


# ── 读取（给 listing） ──
def test_sku_keywords_for_category(db):
    KE.refresh_sku_keywords(db, [123], platform="ozon", client=FakeClient([_REC]))
    out = KE.sku_keywords_for_category(db, "15621032_15621048_91248", platform="OZON", k=10)
    assert len(out) == 1 and out[0]["keyword"] == "кроссовки женские"
    # 不相关类目 → 空
    assert KE.sku_keywords_for_category(db, "nope", platform="OZON") == []


# ── 客户端骨架（不联网）──
def test_client_unconfigured_raises():
    c = SeerfarClient(api_key="")
    assert not c.configured()
    with pytest.raises(SeerfarError) as e:
        c.quota()
    assert e.value.code == 401


def test_seerfar_error_flags():
    assert SeerfarError(8000, "x").is_quota_exhausted
    assert SeerfarError(429, "x").is_rate_limited
    assert not SeerfarError(403, "x").is_quota_exhausted
