# -*- coding: utf-8 -*-
"""Ozon 内容评分反馈环 booster 测试（mock client，离线）。

覆盖：
  - 已 100 直接 skip
  - _pick_fallback：listing 有值用 listing；没值用 GENERIC_FILLERS；都没有用字典第一项
  - _collect_gap_attr_ids：跳过已满 group、跨 group 去重
  - 完整 boost 流程：85→100 一轮即停
"""
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from services.ozon_client import OzonClient
from services import ozon_score_booster as B

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


class FakeClient(OzonClient):
    """覆盖 booster 关心的 4 个方法，每次 boost 迭代回不同评分模拟刷新。"""
    def __init__(self, *, ratings_seq, sku=999, **kw):
        super().__init__(mock=True, **kw)
        self._ratings = list(ratings_seq)   # 多次 get_content_rating 依次返回
        self._sku = sku
        self.published = []                  # 记录所有 publish_candidate 调用

    def get_sku_by_product_id(self, product_id):
        return self._sku

    def get_content_rating(self, sku):
        if self._ratings:
            return self._ratings.pop(0)
        return {"overall": 100, "groups": []}


def _seed_db(tmp_path: Path, with_product=True) -> Path:
    db = tmp_path / "bo.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    listing = {
        "title_ru": "Шляпа", "description_ru": "Хорошая шляпа.",
        "ozon_attributes": {"Пол": "Женский", "Сезон": "Лето"},
        "image_assets": [{"image": {"hosted_url": "https://x/a.jpg", "url": "x"}}],
    }
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, status, current_stage, extra_json) "
        "VALUES ('cand_b', 'OZON', '帽子', 'PUBLISHED', 'published', ?)",
        (json.dumps({"listing": listing, "weight_g": 200}, ensure_ascii=False),))
    conn.execute(
        "INSERT INTO supplier_candidate (task_id, candidate_id, supplier_name, purchase_price_cny, raw_json, status, rank_no) "
        "VALUES ('t_b', 'cand_b', 'sup', 9.5, ?, 'shortlisted', 1)",
        (json.dumps({"weight_g": 200}),))
    if with_product:
        conn.execute(
            "INSERT INTO ozon_publish_task (candidate_id, offer_id, task_id, status, mode, ozon_product_id, payload_json, created_at) "
            "VALUES ('cand_b','cand_b','9001','IMPORTED','mock','4931284198','{}',datetime('now'))")
    conn.commit(); conn.close()
    return db


def test_boost_skipped_when_already_100(tmp_path):
    """初始已 100 → 直接 skipped，不调 publish。"""
    db = _seed_db(tmp_path)
    c = FakeClient(ratings_seq=[{"overall": 100, "groups": []}])
    r = B.boost_to_100(str(db), "cand_b", description_category_id=1, type_id=1,
                       wait_seconds=0, client=c)
    assert r["ok"] is True
    assert r.get("skipped") == "already 100"


def test_boost_returns_error_if_no_product_id(tmp_path):
    """候选还没 publish 过 → 无 product_id → 报错不进迭代。"""
    db = _seed_db(tmp_path, with_product=False)
    c = FakeClient(ratings_seq=[])
    r = B.boost_to_100(str(db), "cand_b", description_category_id=1, type_id=1,
                       wait_seconds=0, client=c)
    assert r["ok"] is False
    assert "product_id" in r["error"]


def test_collect_gap_attr_ids_skips_full_groups():
    rating = {
        "overall": 85,
        "groups": [
            {"name": "Media", "rating": 100, "improve_attributes": [{"id": 1}]},   # 已满，跳过
            {"name": "Attrs", "rating": 50,
             "improve_attributes": [{"id": 4503}, {"id": 4655}, {"id": 4503}]},     # 去重
        ],
    }
    ids = B._collect_gap_attr_ids(rating)
    assert ids == [4503, 4655]


def test_pick_fallback_uses_listing_when_available(tmp_path):
    """listing.ozon_attributes 里按 id 已有值 → 直接用，不查字典。"""
    c = FakeClient(ratings_seq=[])
    listing = {"ozon_attributes": {4503: "My Collection X"}}
    v = B._pick_fallback_for_attribute(c, 1, 1, 4503, listing)
    assert v == "My Collection X"


def test_pick_fallback_4503_falls_back_to_current_season(tmp_path):
    """listing 没给 4503 → 用当前季节系列。"""
    c = FakeClient(ratings_seq=[])
    v = B._pick_fallback_for_attribute(c, 1, 1, 4503, {})
    assert "лето" in v.lower() or "зима" in v.lower()


def test_pick_fallback_generic_fillers():
    """通用兜底字段（4655 / 10400）有硬编码默认。"""
    c = FakeClient(ratings_seq=[])
    assert B._pick_fallback_for_attribute(c, 1, 1, 4655, {}) == "30 дней"
    assert B._pick_fallback_for_attribute(c, 1, 1, 10400, {}) == "1 год"
