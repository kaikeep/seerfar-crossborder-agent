# -*- coding: utf-8 -*-
"""文档计数【单一真源】：自动数项目规模，回填文档里的 <!--stat:KEY-->值<!--/stat--> 标记。

为什么：测试/服务/文件数散在 6+ 个文档里硬编码，每加一批测试就要满项目手改、还易写错。
本脚本算一次、回填所有标记位，从此只跑脚本、不手改。标记是 HTML 注释 → 渲染不可见。

用法（用 conda env 的 python 跑，含 pytest 收集，约 10-15s）：
    python scripts/sync_doc_stats.py            # 回填所有标记到最新值
    python scripts/sync_doc_stats.py --check     # 只检查是否同步（CI 用，不同步则退出码 1）
    python scripts/sync_doc_stats.py --print      # 只打印当前统计，不改文档

标记写法（在文档里）：  ... <!--stat:tests-->545<!--/stat--> 测试 ...
支持的 KEY：tests / test_files / services / agents / endpoints / tables / py_kloc
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

try:                                      # Windows 控制台默认 GBK，强制 UTF-8 防 ✓/中文崩
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"

# 受管文档（含 stat 标记的）
DOCS = [
    ROOT / "docs" / "PROJECT_STRUCTURE.md",
    ROOT / "docs" / "OVERVIEW.md",
    ROOT / "DEV_GUIDE.md",
    ROOT / "PROJECT.md",
    ROOT / "TESTING.md",
]

_INFRA_AGENTS = {
    "__init__", "base_agent", "react_base_agent", "ollama_client",
    "openai_client", "fallback_client", "llm_config", "rate_limiter",
}


def _count_tests() -> int | None:
    """跑 pytest --collect-only，解析收集到的用例数（含 parametrize 展开）。"""
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pytest", "backend/tests", "--collect-only", "-q"],
            cwd=ROOT, capture_output=True, text=True, timeout=180,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[stats] pytest 收集失败: {e}")
        return None
    text = out.stdout + "\n" + out.stderr
    # 优先：汇总行
    m = (re.search(r"(\d+)\s+tests?\s+collected", text)
         or re.search(r"collected\s+(\d+)\s+items?", text))
    if m:
        return int(m.group(1))
    # 退化：本项目 collect-only -q 逐行 "文件.py: N" → 求和
    per_file = re.findall(r"\.py:\s*(\d+)\s*$", text, re.M)
    return sum(int(x) for x in per_file) if per_file else None


def _py_lines() -> int:
    total = 0
    for p in BACKEND.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        try:
            total += sum(1 for _ in p.open(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    return total


def compute_stats() -> dict:
    tests = _count_tests()
    test_files = len(list((BACKEND / "tests").glob("test_*.py")))
    services = len([p for p in (BACKEND / "services").glob("*.py") if p.stem != "__init__"])
    agents = len([p for p in (BACKEND / "agents").glob("*.py") if p.stem not in _INFRA_AGENTS])
    endpoints = 0
    for p in [BACKEND / "main.py", *(BACKEND / "routers").glob("*.py")]:
        if p.exists():
            endpoints += len(re.findall(r"@(?:app|router)\.(?:get|post|patch|delete|put)",
                                        p.read_text(encoding="utf-8", errors="ignore")))
    schema = BACKEND / "init_schema.sql"
    tables = len(re.findall(r"CREATE TABLE", schema.read_text(encoding="utf-8"), re.I)) if schema.exists() else 0
    return {
        "tests": tests,
        "test_files": test_files,
        "services": services,
        "agents": agents,
        "endpoints": endpoints,
        "tables": tables,
        "py_kloc": round(_py_lines() / 1000, 1),
    }


_MARK = re.compile(r"(<!--stat:(\w+)-->)(.*?)(<!--/stat-->)", re.S)


def _apply(text: str, stats: dict) -> tuple[str, int]:
    changed = 0

    def repl(m):
        nonlocal changed
        key, old = m.group(2), m.group(3)
        if key not in stats or stats[key] is None:
            return m.group(0)
        new = str(stats[key])
        if new != old:
            changed += 1
        return f"{m.group(1)}{new}{m.group(4)}"

    return _MARK.sub(repl, text), changed


def main():
    args = sys.argv[1:]
    stats = compute_stats()
    print("统计:", ", ".join(f"{k}={v}" for k, v in stats.items()))
    if "--print" in args:
        return
    check = "--check" in args
    total_changed, out_of_sync = 0, []
    for doc in DOCS:
        if not doc.exists():
            continue
        text = doc.read_text(encoding="utf-8")
        new_text, changed = _apply(text, stats)
        if changed:
            if check:
                out_of_sync.append((doc.name, changed))
            else:
                doc.write_text(new_text, encoding="utf-8")
                print(f"  更新 {doc.name}: {changed} 处")
            total_changed += changed
    if check:
        if out_of_sync:
            print("✗ 文档计数未同步:", out_of_sync, "→ 跑 python scripts/sync_doc_stats.py")
            sys.exit(1)
        print("✓ 所有文档计数已同步")
    else:
        print(f"完成，共更新 {total_changed} 处标记。")


if __name__ == "__main__":
    main()
