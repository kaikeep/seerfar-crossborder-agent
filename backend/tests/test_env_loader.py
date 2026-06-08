# -*- coding: utf-8 -*-
"""core.load_env_file —— 后端启动时加载 .env（之前后端根本不读 .env 的修复）。"""
import os

from core import load_env_file


def test_sets_missing_keys(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        '# 注释行\nFOO_LOADER_X=bar\n\n无等号行\nQUOTED_LOADER=\"hello\"\n',
        encoding="utf-8",
    )
    for k in ("FOO_LOADER_X", "QUOTED_LOADER"):
        os.environ.pop(k, None)
    try:
        n = load_env_file(env)
        assert os.environ["FOO_LOADER_X"] == "bar"
        assert os.environ["QUOTED_LOADER"] == "hello"    # 去引号
        assert n == 2                                     # 注释/空行/无等号行跳过
    finally:
        for k in ("FOO_LOADER_X", "QUOTED_LOADER"):
            os.environ.pop(k, None)


def test_does_not_override_existing(monkeypatch):
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        env = Path(d) / ".env"
        env.write_text("ALREADY_SET=fromfile\n", encoding="utf-8")
        monkeypatch.setenv("ALREADY_SET", "fromos")
        load_env_file(env)
        assert os.environ["ALREADY_SET"] == "fromos"      # OS 环境变量优先


def test_missing_file_returns_zero(tmp_path):
    assert load_env_file(tmp_path / "nope.env") == 0
