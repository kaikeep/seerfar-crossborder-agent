# -*- coding: utf-8 -*-
"""core.load_env_file 测试：python-dotenv 健壮解析 + setdefault 语义 + 兜底。"""
import os

import pytest

from core import load_env_file, _load_env_file_fallback

_KEYS = ["TESTKEY_A", "TESTKEY_B", "TESTKEY_C", "TESTKEY_D"]


@pytest.fixture(autouse=True)
def _clean():
    for k in _KEYS:
        os.environ.pop(k, None)
    yield
    for k in _KEYS:
        os.environ.pop(k, None)


def _write(tmp_path, content):
    p = tmp_path / ".env"
    p.write_text(content, encoding="utf-8")
    return p


def test_parses_plain_quoted_and_inline_comment(tmp_path):
    env = _write(
        tmp_path,
        'TESTKEY_A=plain\n'
        'TESTKEY_B="quoted value"\n'
        'TESTKEY_C=val123 # 行内注释\n'
        '# 整行注释\n'
    )
    n = load_env_file(env)
    assert os.environ["TESTKEY_A"] == "plain"
    assert os.environ["TESTKEY_B"] == "quoted value"   # 引号被剥
    assert os.environ["TESTKEY_C"] == "val123"          # ★ 行内注释被剥（手写解析做不到）
    assert n >= 3


def test_os_env_wins_setdefault(tmp_path):
    os.environ["TESTKEY_A"] = "from_os"
    env = _write(tmp_path, "TESTKEY_A=from_file\n")
    load_env_file(env)
    assert os.environ["TESTKEY_A"] == "from_os"          # 真实环境变量优先


def test_missing_file_returns_zero(tmp_path):
    assert load_env_file(tmp_path / "nope.env") == 0


def test_fallback_parser_basic(tmp_path):
    env = _write(tmp_path, 'TESTKEY_D="x"\n# c\n\nTESTKEY_A=y\n')
    n = _load_env_file_fallback(env)
    assert os.environ["TESTKEY_D"] == "x" and os.environ["TESTKEY_A"] == "y"
    assert n == 2
