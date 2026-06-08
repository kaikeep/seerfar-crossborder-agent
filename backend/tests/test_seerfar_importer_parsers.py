# -*- coding: utf-8 -*-
"""Seerfar 导入器字段解析器测试（数据总入口，守住"解析错=下游全脏"）。

覆盖 9 个值解析器 + detect_type。重点是会静默污染数据的边界：
空串 / "-" / None / 逗号 / 缺单位 / 错单位 / 负数 / 脏值。
"""
import pytest

from services.seerfar_importer import (
    SeerfarImporter,
    parse_currency, parse_percent, parse_weight_g, parse_volume_l,
    parse_int, parse_float, parse_str, parse_cn_name, parse_ru_name,
)


# ── 金额：剥 ₽/¥/逗号 ──
@pytest.mark.parametrize("raw,exp", [
    ("5887298435₽", 5887298435.0),
    ("1,234.56¥", 1234.56),
    ("0", 0.0),
    ("9325592471", 9325592471.0),
])
def test_parse_currency_ok(raw, exp):
    assert parse_currency(raw) == exp


@pytest.mark.parametrize("raw", [None, "", "-", "abc", "₽"])
def test_parse_currency_none(raw):
    assert parse_currency(raw) is None


# ── 百分比：÷100；裸数原样 ──
@pytest.mark.parametrize("raw,exp", [
    ("2%", 0.02), ("41.27%", 0.4127), ("0%", 0.0),
    ("100%", 1.0), ("0.5", 0.5), ("1,234%", 12.34),
])
def test_parse_percent_ok(raw, exp):
    assert parse_percent(raw) == exp


@pytest.mark.parametrize("raw", [None, "", "-", "abc%"])
def test_parse_percent_none(raw):
    assert parse_percent(raw) is None


# ── 重量 → 克（kg×1000，默认 g）──
@pytest.mark.parametrize("raw,exp", [
    ("414 g", 414.0), ("1.5 kg", 1500.0), ("1.5kg", 1500.0),
    ("300", 300.0), ("2克", 2.0),
])
def test_parse_weight_g_ok(raw, exp):
    assert parse_weight_g(raw) == exp


@pytest.mark.parametrize("raw", [None, "", "-", "abc", "5 lb"])
def test_parse_weight_g_none(raw):
    assert parse_weight_g(raw) is None


# ── 体积 → 升（ml÷1000，默认 l）──
@pytest.mark.parametrize("raw,exp", [
    ("3.278 L", 3.278), ("500 ml", 0.5), ("2", 2.0), ("1.5升", 1.5),
])
def test_parse_volume_l_ok(raw, exp):
    assert parse_volume_l(raw) == exp


@pytest.mark.parametrize("raw", [None, "", "-", "abc", "5 oz"])
def test_parse_volume_l_none(raw):
    assert parse_volume_l(raw) is None


# ── 整数：去逗号、截断 float、容负数 ──
@pytest.mark.parametrize("raw,exp", [
    ("127,884", 127884), ("127884", 127884), ("12.0", 12), ("-5", -5),
])
def test_parse_int_ok(raw, exp):
    assert parse_int(raw) == exp


@pytest.mark.parametrize("raw", [None, "", "-", "abc"])
def test_parse_int_none(raw):
    assert parse_int(raw) is None


# ── 通用浮点 ──
def test_parse_float():
    assert parse_float("1,234.5") == 1234.5
    assert parse_float("0") == 0.0
    for r in (None, "", "-", "x"):
        assert parse_float(r) is None


# ── 字符串：trim，空→None ──
def test_parse_str():
    assert parse_str("  abc  ") == "abc"
    assert parse_str("玩具") == "玩具"
    assert parse_str("") is None
    assert parse_str("   ") is None
    assert parse_str(None) is None


# ── 中俄名拆分（"裤子\nБрюки"）──
def test_parse_cn_name():
    assert parse_cn_name("裤子\nБрюки") == "裤子"
    assert parse_cn_name("纯中文玩具") == "纯中文玩具"
    assert parse_cn_name(None) is None


def test_parse_ru_name():
    assert parse_ru_name("裤子\nБрюки") == "Брюки"
    assert parse_ru_name("只有中文") is None      # 无第二行 → None
    assert parse_ru_name(None) is None


# ── 文件名 → 数据类型路由 ──
@pytest.mark.parametrize("fname,exp", [
    ("Seerfar-CategoryReport20260526_2000.csv", "category_daily"),
    ("Seerfar-Product20260526_2000.csv", "seller_top100"),
    ("Seerfar-Market20260526_2000.csv", "category_keyword"),
    ("Seerfar-Hashtag20260526_2000.csv", "category_hashtag"),
    ("Seerfar-BrandReport20260526.csv", None),     # 品牌未导入
    ("Seerfar-ShopReport20260526.csv", None),      # 店铺未导入
    ("random.csv", None),
])
def test_detect_type(fname, exp):
    assert SeerfarImporter.detect_type(fname) == exp
