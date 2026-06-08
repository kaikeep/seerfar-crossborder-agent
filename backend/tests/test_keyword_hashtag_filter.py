# -*- coding: utf-8 -*-
"""category_keyword_daily 里 Hashtag(#xxx)与真实搜索词混表，读取端须滤掉 hashtag。

数据实测：~15.7% 是 '#' 开头的标签词（#diy/#3d…）。listing/关键词建议/类目策略
拉「真实热搜词」时若不滤，会把标签当搜索词喂给 LLM，污染 listing 关键词质量。
"""
import sqlite3
from pathlib import Path

import pytest

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "kw.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    for plat, cid, kw, heat in [
        ("OZON", "c1", "adidas", 100),
        ("OZON", "c1", "футболка женская", 90),
        ("OZON", "c1", "#diy", 200),    # hashtag 热度最高，但应被滤
        ("OZON", "c1", "#3d", 150),
    ]:
        conn.execute(
            "INSERT INTO category_keyword_daily (platform, category_id, keyword, monthly_search_heat, snapshot_date) "
            "VALUES (?,?,?,?, '2026-06-03')", (plat, cid, kw, heat))
    conn.commit()
    conn.close()
    return str(p)


def test_filter_excludes_hashtags_keeps_real(db):
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT keyword FROM category_keyword_daily "
        "WHERE platform=? AND category_id=? AND keyword NOT LIKE '#%' "
        "ORDER BY monthly_search_heat DESC LIMIT 20",
        ("OZON", "c1"),
    ).fetchall()
    conn.close()
    kws = [r[0] for r in rows]
    assert kws == ["adidas", "футболка женская"]   # 高热度的 #diy/#3d 被滤掉
    assert not any(k.startswith("#") for k in kws)
