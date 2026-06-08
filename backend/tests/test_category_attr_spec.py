# -*- coding: utf-8 -*-
"""类目属性规格 + 必填字典属性中性兜底（L2 类目驱动对齐）。

用 FakeClient 自定义类目属性表 + 字典值，验证：
  - pick_neutral_dict_value: strict 找不到通用值返回 None；非 strict 退第一个；命中通用值返回它
  - build_attribute_spec: required_only、dict_sample 截断
  - autofill_required_dict_attrs: 只填必填字典属性里缺的、且能找到通用值的；已有值不动
"""
from typing import Any, Dict, List

from services.ozon_client import OzonClient
from services import category_attr_spec as S


class FakeClient(OzonClient):
    """自定义类目属性表 + 每属性字典值。"""
    def __init__(self, attrs: List[Dict[str, Any]], dicts: Dict[int, List[str]]):
        super().__init__(mock=True)
        self._attrs = attrs
        self._dicts = dicts

    def get_category_attributes(self, dci, tid, language="RU"):
        return self._attrs

    def get_attribute_values(self, dci, tid, aid, limit=100, last_value_id=0, language="RU"):
        vals = [{"id": 1000 + i, "value": v} for i, v in enumerate(self._dicts.get(aid, []))]
        return {"values": vals[:limit], "has_next": False}


# 一套典型类目：颜色(必填字典,无通用值) / 尺寸(必填字典,有 Универсальный) /
#               保修(可选字典) / 名称(必填自由文本)
ATTRS = [
    {"id": 10096, "name": "Цвет товара", "is_required": True, "is_collection": True, "dictionary_id": 1494, "type": "String"},
    {"id": 4295, "name": "Российский размер", "is_required": True, "is_collection": True, "dictionary_id": 835, "type": "String"},
    {"id": 10400, "name": "Гарантия", "is_required": False, "is_collection": False, "dictionary_id": 46700526, "type": "String"},
    {"id": 4180, "name": "Название", "is_required": True, "is_collection": False, "dictionary_id": 0, "type": "String"},
]
DICTS = {
    10096: ["бежевый", "белый", "красный"],            # 无通用值
    4295: ["44", "46", "Универсальный", "48"],         # 有通用值
    10400: ["1 год", "2 года", "Без гарантии"],
}


def _client():
    return FakeClient(ATTRS, DICTS)


# ──────────────── pick_neutral_dict_value ────────────────
def test_pick_neutral_returns_universal_when_present():
    c = _client()
    v = S.pick_neutral_dict_value(c, 1, 1, 4295, strict=True)
    assert v == "Универсальный"


def test_pick_neutral_strict_none_when_no_universal():
    """颜色字典(多值,无通用) → strict 返回 None（不乱猜颜色）。"""
    c = _client()
    assert S.pick_neutral_dict_value(c, 1, 1, 10096, strict=True) is None


def test_pick_neutral_single_value_dict_returns_it():
    """单值字典 → 那唯一值就是答案（即使不含通用关键词）。"""
    c = FakeClient(ATTRS, {8229: ["Панама"]})
    assert S.pick_neutral_dict_value(c, 1, 1, 8229, strict=True) == "Панама"


def test_pick_neutral_nonstrict_falls_back_to_first():
    """非 strict → 没有通用值时退回第一个。"""
    c = _client()
    assert S.pick_neutral_dict_value(c, 1, 1, 10096, strict=False) == "бежевый"


def test_neutral_matching_is_word_boundary_aware():
    """短词 нет/без 必须按词边界匹配，不能子串误命中
    （曾踩坑：'нет' 子串命中 'монетная двор' 把品牌填错）。"""
    assert S._is_neutral_value("Универсальный") is True
    assert S._is_neutral_value("Без рисунка") is True
    assert S._is_neutral_value("Нет бренда") is True
    assert S._is_neutral_value("Единый размер") is True
    # 不该命中：нет/без 只在词中间或词尾，不在首词
    assert S._is_neutral_value("Частная монетная двор") is False   # моНЕТная 含 'нет'
    assert S._is_neutral_value("Сорняка.НЕТ") is False             # 真品牌，НЕТ 在尾词（曾误命中）
    assert S._is_neutral_value("Безопасный") is False              # 'без' 是首词前缀但非整词
    assert S._is_neutral_value("Интернет") is False                # 含 'нет' 子串
    assert S._is_neutral_value("красный") is False
    # 首词是中性词缀 → 命中
    assert S._is_neutral_value("Стандартный размер") is True       # 首词 стандарт*


def test_brand_dict_not_falsely_neutral():
    """品牌字典含 'монетная двор' 这类词，strict 不该把它当通用值。"""
    c = FakeClient(ATTRS, {31: ["Ока", "монетная двор", "LEGO"]})
    # 31 不在 ATTRS 的必填里？在——把它加进去临时验证 pick
    assert S.pick_neutral_dict_value(c, 1, 1, 31, strict=True) is None


# ──────────────── build_attribute_spec ────────────────
def test_build_spec_shape_and_dict_sample():
    c = _client()
    spec = S.build_attribute_spec(c, 1, 1, max_dict_values=2)
    by_id = {s["id"]: s for s in spec}
    assert by_id[10096]["required"] is True
    assert by_id[10096]["has_dict"] is True
    assert by_id[10096]["dict_sample"] == ["бежевый", "белый"]   # 截断到 2
    assert by_id[4180]["has_dict"] is False
    assert "dict_sample" not in by_id[4180]                       # 自由文本无 sample


def test_build_spec_required_only():
    c = _client()
    spec = S.build_attribute_spec(c, 1, 1, required_only=True, max_dict_values=0)
    ids = {s["id"] for s in spec}
    assert ids == {10096, 4295, 4180}    # 10400 是可选，被滤掉


# ──────────────── autofill_required_dict_attrs ────────────────
def test_autofill_only_fills_universal_required_dict():
    """只填【必填字典 + 有通用值 + 还没值】的：4295 填 Универсальный；
    10096 没通用值跳过；10400 可选跳过；4180 自由文本跳过。"""
    c = _client()
    out = S.autofill_required_dict_attrs(c, 1, 1, provided={})
    assert out == {4295: "Универсальный"}


def test_autofill_skips_already_provided():
    """provided 已有 4295 → 不覆盖（即使按 id 或按名）。"""
    c = _client()
    assert S.autofill_required_dict_attrs(c, 1, 1, provided={4295: "46"}) == {}
    # 按俄语名提供也算已有
    assert S.autofill_required_dict_attrs(c, 1, 1, provided={"Российский размер": "46"}) == {}


# ──────────────── extract_dict_attrs_from_text ────────────────
_LISTING_WITH_COLORS = {
    "title_ru": "Соломенная шляпа женская летняя",
    "description_ru": "Стильная шляпа. Доступна в цветах: хаки, бежевый, молочно-белый. Регулируемый размер.",
    "bullet_points_ru": ["Широкие поля от солнца"],
    "ozon_attributes": {"Пол": "Женский"},
}


def test_extract_color_from_description_text():
    """颜色字典值在描述里 → 抽出来。多个命中取最长（молочно-белый > белый）。"""
    c = FakeClient(ATTRS, {**DICTS, 10096: ["хаки", "бежевый", "белый", "молочно-белый", "красный"]})
    out = S.extract_dict_attrs_from_text(c, 1, 1, _LISTING_WITH_COLORS, provided={})
    assert out.get(10096) == "молочно-белый"   # 最具体的命中


def test_extract_skips_already_provided():
    """provided 已有该属性 → 不再从文本抽。"""
    c = FakeClient(ATTRS, {**DICTS, 10096: ["хаки", "бежевый"]})
    out = S.extract_dict_attrs_from_text(c, 1, 1, _LISTING_WITH_COLORS, provided={10096: "бежевый"})
    assert 10096 not in out


def test_extract_skips_numeric_and_short_values():
    """纯数字/过短字典值不在自由文本里乱命中（размер 44/46 不该因描述里有'размер'被填）。"""
    c = FakeClient(ATTRS, {**DICTS, 4295: ["44", "46", "M", "L"]})
    out = S.extract_dict_attrs_from_text(c, 1, 1, _LISTING_WITH_COLORS, provided={})
    assert 4295 not in out


def test_extract_no_false_match_when_color_absent():
    """描述里没有任何颜色词 → 不乱填。"""
    c = FakeClient(ATTRS, {**DICTS, 10096: ["синий", "зелёный"]})
    listing = {"title_ru": "Шляпа", "description_ru": "Просто шляпа без указания цвета."}
    out = S.extract_dict_attrs_from_text(c, 1, 1, listing, provided={})
    assert 10096 not in out
