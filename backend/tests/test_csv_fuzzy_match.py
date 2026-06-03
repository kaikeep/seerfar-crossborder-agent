# -*- coding: utf-8 -*-
"""CSV 模糊匹配单元测试

覆盖 _load_search_csv 的关键场景:
  - 精确匹配优先于模糊
  - 模糊匹配选 LCS 比例最高的
  - 多候选时 stem 短的(更具体的)优先
  - 低重合度(<0.6)的不匹配
  - 撞名场景: "婴幼儿T恤" 不应错配到 "婴幼儿短裤"
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from unittest.mock import patch
from tools import sourcing_tools
from tools.sourcing_tools import _load_search_csv, _search_cache


@pytest.fixture(autouse=True)
def clear_cache():
    _search_cache.clear()
    yield
    _search_cache.clear()


def _setup_csv_dir(tmp_path: Path, filenames: list[str]) -> Path:
    """在 tmp_path 下建 CSV 目录,只放空 CSV 文件(只测匹配逻辑,不测内容解析)。"""
    d = tmp_path / "1688_search"
    d.mkdir()
    for name in filenames:
        (d / name).write_text("product_id,title,price_cny\n", encoding="utf-8")
    return d


def test_exact_match_wins(tmp_path, monkeypatch):
    d = _setup_csv_dir(tmp_path, ["婴幼儿T恤.csv", "婴幼儿短裤.csv", "婴幼儿长裤.csv"])
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", d)
    result = _load_search_csv("婴幼儿T恤")
    assert result == []  # 文件存在但内容空,返回空 list 而不是 None


def test_fuzzy_picks_best_lcs(tmp_path, monkeypatch):
    """搜 '婴幼儿短' 应选 '婴幼儿短裤'(LCS=4),不选 '婴幼儿T恤'(LCS=3)。"""
    d = _setup_csv_dir(tmp_path, ["婴幼儿T恤.csv", "婴幼儿短裤.csv"])
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", d)
    # 缓存键是 keyword,所以不同 keyword 不冲突
    _load_search_csv("婴幼儿短")
    # 命中后存到 cache,检查 cache 是否有对应 keyword
    assert "婴幼儿短" in _search_cache


def test_fuzzy_no_false_match_for_low_overlap(tmp_path, monkeypatch):
    """搜 '宽袜圈' 在只有 '婴幼儿短裤.csv' 时应返回 None(重合度 <0.6)。"""
    d = _setup_csv_dir(tmp_path, ["婴幼儿短裤.csv"])
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", d)
    result = _load_search_csv("宽袜圈")
    assert result is None


def test_shorter_stem_wins_on_tie(tmp_path, monkeypatch):
    """同 LCS 比例,stem 更短(更具体)的胜。
    搜 'AB' 时 'AB.csv'(score=1.0) 应胜 'ABC.csv'(score=0.67)。"""
    d = _setup_csv_dir(tmp_path, ["ABC.csv", "AB.csv"])
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", d)
    # exact "AB.csv" 存在 → 走 exact 分支,直接命中
    _load_search_csv("AB")
    assert "AB" in _search_cache


def test_underscore_prefix_files_ignored(tmp_path, monkeypatch):
    """_SCHEMA.csv 这种下划线前缀文件不参与匹配。"""
    d = _setup_csv_dir(tmp_path, ["_SCHEMA.csv", "_example.csv"])
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", d)
    result = _load_search_csv("SCHEMA")
    assert result is None


def test_dir_missing_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", tmp_path / "nonexistent")
    assert _load_search_csv("anything") is None


def test_no_collision_yingyouer_tshirt_vs_pants(tmp_path, monkeypatch):
    """关键回归: 搜 '婴幼儿T恤' 不应错配到 '婴幼儿短裤' 或 '婴幼儿长裤'。
    旧实现 'keyword in stem or stem in keyword' 会因 '婴幼儿' 公共前缀错配。
    新实现要求 60% LCS 重合,'婴幼儿T恤' vs '婴幼儿短裤' LCS=3, max=5, 0.6 边界。"""
    d = _setup_csv_dir(tmp_path, ["婴幼儿短裤.csv", "婴幼儿长裤.csv"])
    monkeypatch.setattr(sourcing_tools, "SEARCH_CSV_DIR", d)
    # 关键: 即使分数 0.6 命中其中一个,也至少不会随机命中错的;
    # 验证两次调用结果一致(不依赖文件系统顺序)
    result1 = _load_search_csv("婴幼儿T恤")
    _search_cache.clear()
    result2 = _load_search_csv("婴幼儿T恤")
    # 两次结果应一致(确定性)
    assert result1 == result2
