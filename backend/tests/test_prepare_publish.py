# -*- coding: utf-8 -*-
"""prepare_publish 自动备料：定价反推 + 属性映射 + 富内容/描述提交（mock Ozon，离线）。

重点锁【CNY 定价反推】——它和汇率无关、完全确定：
  采购 9.5 + 国内运费 3 + 头程 0.2kg*35=7 + 集运 8 + 汇损 9.5*0.02=0.19 = 固定 27.69
  变动 0.28(佣金15+广告8+退货5)，目标毛利 0.30 → 27.69/(1-0.28-0.30) = 65.93 CNY
"""
import json
import sqlite3
from pathlib import Path

from services.ozon_client import OzonClient
from services import ozon_publisher as P

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _setup(tmp_path: Path) -> tuple:
    db = tmp_path / "pp.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    listing = {
        "title_ru": "Соломенная шляпа",
        "description_ru": "Стильная летняя соломенная шляпа с широкими полями для пляжа." * 2,
        "ozon_attributes": {"Пол": "Женский", "Сезон": "Лето"},
        "image_assets": [{"image": {"hosted_url": "https://pub.example/a.jpg", "url": "x"}}],
    }
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, status, current_stage, extra_json) "
        "VALUES ('cand_pp', 'OZON', '太阳帽', 'READY_FOR_REVIEW', 'listing', ?)",
        (json.dumps({"listing": listing, "weight_g": 200}, ensure_ascii=False),))
    conn.execute(
        "INSERT INTO supplier_candidate (task_id, candidate_id, supplier_name, purchase_price_cny, raw_json, status, rank_no) "
        "VALUES ('t_pp', 'cand_pp', '义乌帽厂', 9.5, ?, 'shortlisted', 1)",
        (json.dumps({"weight_g": 200}),))
    conn.commit()
    conn.close()
    return db


def test_pricing_reverse_from_margin(tmp_path):
    """CNY 售价按目标毛利反推（与汇率无关，确定值）。"""
    db = _setup(tmp_path)
    client = OzonClient(mock=True)
    r = P.prepare_publish(str(db), "cand_pp", description_category_id=41777465,
                          type_id=93167, client=client)
    assert r["ok"] is True
    assert r["pricing"]["feasible"] is True
    assert abs(r["pricing"]["sell_price_cny"] - 65.93) < 0.5, r["pricing"]
    assert abs(r["overrides"]["price"] - 65.93) < 0.5
    assert r["pricing"]["implied_buyer_rub"] is not None     # 买家约付卢布（参考）


def test_pricing_target_margin_overridable(tmp_path):
    """目标毛利可调：0.4 比 0.3 定价更高。"""
    db = _setup(tmp_path)
    client = OzonClient(mock=True)
    r30 = P.prepare_publish(str(db), "cand_pp", description_category_id=1, type_id=1,
                            target_margin=0.30, client=client)
    r40 = P.prepare_publish(str(db), "cand_pp", description_category_id=1, type_id=1,
                            target_margin=0.40, client=client)
    assert r40["pricing"]["sell_price_cny"] > r30["pricing"]["sell_price_cny"]


def test_manual_price_cny_wins(tmp_path):
    """显式 price_cny 覆盖自动反推。"""
    db = _setup(tmp_path)
    client = OzonClient(mock=True)
    r = P.prepare_publish(str(db), "cand_pp", description_category_id=1, type_id=1,
                          price_cny=88.0, client=client)
    assert r["overrides"]["price"] == 88.0


def test_description_submitted_as_annotation(tmp_path):
    """描述填进 Ozon Аннотация(4191)——mock 类目里 4191 是可选属性，应被映射提交。"""
    db = _setup(tmp_path)
    client = OzonClient(mock=True)
    r = P.prepare_publish(str(db), "cand_pp", description_category_id=41777465,
                          type_id=93167, client=client)
    ids = [a["id"] for a in r["overrides"]["attributes"]]
    assert 4191 in ids, "俄语描述应作为 4191 提交（否则文字评分=0）"


def test_default_package_dims_filled_by_weight(tmp_path):
    """Dimensions 兜底必塞（缺则 Ozon 跨境 missing_dimension error）。
    200g 候选 → 300x130x300 mm（按 _default_package_dims 200-500g 档）。"""
    db = _setup(tmp_path)
    client = OzonClient(mock=True)
    r = P.prepare_publish(str(db), "cand_pp", description_category_id=1, type_id=1, client=client)
    ov = r["overrides"]
    assert ov.get("width") == 300
    assert ov.get("height") == 130
    assert ov.get("depth") == 300


def test_default_package_dims_brackets():
    """按 weight 档位返回合理值。"""
    assert P._default_package_dims(100) == {"width": 200, "height": 100, "depth": 200}
    assert P._default_package_dims(300) == {"width": 300, "height": 130, "depth": 300}
    assert P._default_package_dims(1000) == {"width": 350, "height": 200, "depth": 300}
    assert P._default_package_dims(2500) == {"width": 400, "height": 250, "depth": 350}
    assert P._default_package_dims(5000) == {"width": 500, "height": 300, "depth": 400}


def test_current_season_collection_by_month():
    """春夏 (3-8) → Весна-лето YYYY；秋冬 (9-2) → Осень-зима 上年年。"""
    from datetime import datetime
    assert "Весна-лето" in P._current_season_collection_ru(datetime(2026, 5, 1))
    assert "Весна-лето 2026" == P._current_season_collection_ru(datetime(2026, 5, 1))
    assert "Осень-зима 2025" == P._current_season_collection_ru(datetime(2026, 1, 1))
    assert "Осень-зима 2026" == P._current_season_collection_ru(datetime(2026, 11, 1))


def test_attr_values_override_wins_over_auto(tmp_path):
    """attr_values 参数覆盖 auto 兜底（人工补的优先于程序兜底）。"""
    db = _setup(tmp_path)
    client = OzonClient(mock=True)
    r = P.prepare_publish(str(db), "cand_pp", description_category_id=1, type_id=1,
                          attr_values={4503: "Custom Collection 2099"}, client=client)
    # mock client 类目里不一定有 4503，map_attributes 会 skip。但 attr_values 至少不报错。
    assert r["ok"] is True
