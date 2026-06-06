# -*- coding: utf-8 -*-
"""文档计数同步脚本的标记替换逻辑测试（scripts/sync_doc_stats.py 的 _apply）。"""
import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sync_doc_stats.py"


def _mod():
    spec = importlib.util.spec_from_file_location("sync_doc_stats", _SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_apply_replaces_marked_values():
    m = _mod()
    text = "测试 <!--stat:tests-->100<!--/stat--> 个，服务 <!--stat:services-->5<!--/stat--> 个"
    new, changed = m._apply(text, {"tests": 545, "services": 27})
    assert "<!--stat:tests-->545<!--/stat-->" in new
    assert "<!--stat:services-->27<!--/stat-->" in new
    assert changed == 2


def test_apply_no_change_when_equal():
    m = _mod()
    text = "<!--stat:tests-->545<!--/stat-->"
    new, changed = m._apply(text, {"tests": 545})
    assert changed == 0 and new == text


def test_apply_ignores_unknown_key():
    m = _mod()
    text = "<!--stat:zzz-->1<!--/stat-->"
    new, changed = m._apply(text, {"tests": 545})
    assert changed == 0 and new == text


def test_apply_skips_none_value():
    """统计取数失败(None) → 不动标记，保留旧值，不会写成 'None'。"""
    m = _mod()
    text = "<!--stat:tests-->100<!--/stat-->"
    new, changed = m._apply(text, {"tests": None})
    assert changed == 0 and "100" in new
