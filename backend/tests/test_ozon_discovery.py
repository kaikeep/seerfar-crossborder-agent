# -*- coding: utf-8 -*-
"""Ozon 类目/必填字段发现工具测试（mock client，不打网络）。"""
from services import ozon_discovery as D
from services.ozon_client import OzonClient


def _client():
    return OzonClient(mock=True)   # mock 给样例树/属性/取值


# ── 树展平 ──
def test_flatten_tree_pairs_cat_and_type():
    tree = [{
        "description_category_id": 100, "category_name": "根",
        "children": [{
            "description_category_id": 200, "category_name": "中类",
            "children": [
                {"type_id": 91565, "type_name": "方向盘玩具", "children": []},
                {"type_id": 91566, "type_name": "儿童方向盘", "children": []},
            ],
        }],
    }]
    leaves = D.flatten_tree(tree)
    assert len(leaves) == 2
    assert leaves[0]["description_category_id"] == 200   # 取最近的 cat_id，不是根
    assert leaves[0]["type_id"] == 91565
    assert "方向盘玩具" in leaves[0]["path"]


# ── 关键词搜索 ──
def test_find_categories_by_keyword():
    hits = D.find_categories(_client(), "方向盘")
    assert hits and all("方向盘" in h["path"] or "方向盘" in (h["type_name"] or "") for h in hits)


def test_find_categories_empty_keyword_returns_all():
    hits = D.find_categories(_client(), "")
    assert len(hits) >= 1


def test_find_categories_no_match():
    assert D.find_categories(_client(), "完全不存在的品类zzz") == []


# ── 必填字段汇总 ──
def test_required_fields_splits_required_and_dict():
    f = D.category_required_fields(_client(), 17028619, 91565)
    names = {a["name"] for a in f["required"]}
    assert "品牌(mock)" in names          # is_required=True
    assert "卖点描述(mock)" not in names   # is_required=False → 不进 required
    assert f["required_count"] == 3 and f["optional_count"] == 1
    # 字典属性带取值样例
    brand = next(a for a in f["required"] if a["name"] == "品牌(mock)")
    assert brand["is_dictionary"] and brand["sample_values"]


def test_required_fields_can_skip_values():
    f = D.category_required_fields(_client(), 17028619, 91565, with_values=False)
    brand = next(a for a in f["required"] if a["is_dictionary"])
    assert "sample_values" not in brand


# ── 一站式 discover ──
def test_discover_end_to_end():
    res = D.discover(_client(), "方向盘")
    assert res["mode"] == "mock"
    assert res["picked"]["type_id"] in (91565, 91566)
    assert res["fields"]["required_count"] >= 1


# ── 必填属性映射（listing → Ozon attributes 数组）──
def test_map_required_attributes_all_provided():
    r = D.map_required_attributes(_client(), 17028619, 91565, {
        9048: "Руль игрушка", 85: "示例值A(mock)", 10096: "示例值B(mock)"})
    assert r["missing"] == []
    by_id = {a["id"]: a for a in r["attributes"]}
    assert by_id[9048]["values"][0]["value"] == "Руль игрушка"     # 非字典 → 文本
    assert by_id[85]["values"][0]["dictionary_value_id"] == 1       # 字典 → 查到 id
    assert by_id[10096]["values"][0]["dictionary_value_id"] == 2


def test_map_required_attributes_reports_missing():
    r = D.map_required_attributes(_client(), 17028619, 91565, {9048: "x", 85: "示例值A(mock)"})
    assert 10096 in {m["id"] for m in r["missing"]}                 # 颜色没给 → missing
    assert len(r["attributes"]) == 2


def test_map_by_name_keyword():
    r = D.map_required_attributes(_client(), 17028619, 91565, {
        "商品名称": "Руль", "品牌": "示例值A(mock)", "颜色": "示例值B(mock)"})
    assert r["missing"] == []
    by_id = {a["id"]: a for a in r["attributes"]}
    assert by_id[9048]["values"][0]["value"] == "Руль"


def test_dict_value_not_found_falls_back_to_text():
    r = D.map_required_attributes(_client(), 17028619, 91565, {
        9048: "x", 85: "未知品牌XYZ", 10096: "示例值A(mock)"})
    brand = next(a for a in r["attributes"] if a["id"] == 85)
    assert "dictionary_value_id" not in brand["values"][0]          # 字典没匹配 → 只传文本
    assert brand["values"][0]["value"] == "未知品牌XYZ"
