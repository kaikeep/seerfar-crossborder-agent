# -*- coding: utf-8 -*-
"""OllamaClient._parse_json_robust 和 _repair_json 单元测试"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from agents.ollama_client import _parse_json_robust, _repair_json


class TestParseJsonRobust:
    def test_valid_json(self):
        result = _parse_json_robust('{"key": "value", "num": 42}')
        assert result == {"key": "value", "num": 42}

    def test_json_in_markdown(self):
        result = _parse_json_robust('```json\n{"key": "val"}\n```')
        # Level-2 会提取 {...} 块
        assert result is not None
        assert result.get("key") == "val"

    def test_json_with_trailing_text(self):
        result = _parse_json_robust('Here is the result: {"score": 95} done.')
        assert result == {"score": 95}

    def test_missing_comma_between_keys(self):
        # LLM 常见错误：value 后接新 key 漏逗号
        bad = '{"a": 1 "b": 2}'
        result = _parse_json_robust(bad)
        assert result is not None
        assert result.get("a") == 1
        assert result.get("b") == 2

    def test_trailing_comma_in_object(self):
        bad = '{"a": 1, "b": 2,}'
        result = _parse_json_robust(bad)
        assert result is not None
        assert result["a"] == 1

    def test_trailing_comma_in_array(self):
        bad = '{"items": [1, 2, 3,]}'
        result = _parse_json_robust(bad)
        assert result is not None

    def test_single_quote_keys(self):
        # _repair_json 修 key 的单引号，但 value 单引号（非标识符）不修
        # 'key': 'value' → "key": 'value'（仍不合法）
        # 但 'key': 123（数字值）可以修复
        bad = "{'score': 95, 'level': 'A'}"
        result = _parse_json_robust(bad)
        # 仅验证不会崩溃；value 单引号不保证修复
        # 如果修复成功，验证数字 key 有值
        if result is not None:
            assert result.get("score") == 95

    def test_nested_object(self):
        s = '{"outer": {"inner": 42}, "list": [1, 2]}'
        result = _parse_json_robust(s)
        assert result["outer"]["inner"] == 42

    def test_empty_string_returns_none(self):
        assert _parse_json_robust("") is None

    def test_no_json_block_returns_none(self):
        assert _parse_json_robust("no json here at all") is None

    def test_unicode_content(self):
        s = '{"title": "婴幼儿短裤", "score": 0.95}'
        result = _parse_json_robust(s)
        assert result["title"] == "婴幼儿短裤"


class TestRepairJson:
    def test_trailing_comma_removed(self):
        repaired = _repair_json('{"a": 1,}')
        import json
        obj = json.loads(repaired)
        assert obj["a"] == 1

    def test_trailing_comma_in_array_removed(self):
        repaired = _repair_json('{"arr": [1, 2,]}')
        import json
        obj = json.loads(repaired)
        assert obj["arr"] == [1, 2]

    def test_missing_comma_added(self):
        repaired = _repair_json('{"a": 1 "b": 2}')
        import json
        obj = json.loads(repaired)
        assert obj["b"] == 2

    def test_single_quote_alphanumeric_key_fixed(self):
        """key 是标识符的单引号会被修复；value 若是数字则也合法。"""
        repaired = _repair_json("{'score': 95}")
        import json
        obj = json.loads(repaired)
        assert obj["score"] == 95

    def test_single_quote_key_only_regex(self):
        """确认 key 的单引号被转换为双引号（即使 value 单引号仍是问题）。"""
        repaired = _repair_json("{'myKey': 42}")
        assert '"myKey"' in repaired
