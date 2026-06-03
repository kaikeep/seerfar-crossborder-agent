# -*- coding: utf-8 -*-
"""
scripts/new_progress.py

Generate the next-day progress markdown file under progress/, prefilled with the
"续 X-XX 后的第 N 个完整工作日" header pattern used in this repo.

Behavior:
  - Scans progress/*.md for the latest YYYY-MM-DD.md
  - Picks the NEXT day (or --date YYYY-MM-DD if given)
  - Extracts unfinished items from the previous day's "## 仍待办" / "Pending" section
  - Writes the new file (refuses to overwrite an existing one unless --force)

Usage:
  python scripts/new_progress.py
  python scripts/new_progress.py --date 2026-06-01
  python scripts/new_progress.py --force
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
PROGRESS_DIR = REPO_ROOT / "progress"

DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.md$")


def latest_progress(before: date | None = None) -> Path | None:
    if not PROGRESS_DIR.exists():
        return None
    files = []
    for p in PROGRESS_DIR.glob("*.md"):
        m = DATE_RE.match(p.name)
        if m:
            d = date(*map(int, m.groups()))
            if before is None or d < before:
                files.append((d, p))
    if not files:
        return None
    files.sort()
    return files[-1][1]


def parse_date_from_name(p: Path) -> date | None:
    m = DATE_RE.match(p.name)
    if not m:
        return None
    return date(*map(int, m.groups()))


def count_workdays(target: date) -> int:
    """Count how many *.md files dated <= target exist. Used to fill 'the Nth workday'."""
    n = 0
    for p in PROGRESS_DIR.glob("*.md"):
        d = parse_date_from_name(p)
        if d and d <= target:
            n += 1
    return n + 1  # the file we're about to create


def extract_pending(prev_text: str) -> list[str]:
    """
    Find a '## 仍待办' or '## Pending' section and return its bullets.
    Stops at the next '##' or end of file.
    """
    m = re.search(r"^##\s+(?:\d+\.\s+)?(?:仍待办|Pending|未完成|待办)\s*$", prev_text, re.MULTILINE)
    if not m:
        return []
    rest = prev_text[m.end():]
    end = re.search(r"^##\s", rest, re.MULTILINE)
    body = rest[: end.start()] if end else rest
    items = re.findall(r"^\s*(?:\d+\.|-|\*)\s+(.+?)\s*$", body, re.MULTILINE)
    return [x.strip() for x in items if x.strip()]


def build_template(target: date, prev: Path | None, nth: int, pending: list[str]) -> str:
    prev_md_label = "—"
    if prev:
        d = parse_date_from_name(prev)
        if d:
            prev_md_label = f"{d.month}-{d.day:02d}"

    pending_block = "\n".join(f"{i+1}. {x}" for i, x in enumerate(pending)) or "_无_"

    return f"""# 开发进度 — {target.isoformat()}

> 续 {prev_md_label} 后的第 {nth} 个完整工作日。<一句话说今天做了什么大方向>

## 总览

```
今天目标: <一句话>
今天完成: <一句话>

关键指标:
  <指标1>:   <旧值> → <新值>
  <指标2>:   <旧值> → <新值>
```

## 1. <模块名>

### 1.1 背景

### 1.2 改动

### 1.3 验证

## 从上一日承接的待办

下面是 `{prev.name if prev else '?'}` 末尾 "仍待办" 章节迁移过来的，跑完一条划掉一条：

{pending_block}

## 仍待办

<把今天没做完的写下来；明天 `new_progress.py` 会自动迁移到下一日>

## 关键数字（{target.month}-{target.day:02d} 收盘）

| 指标 | {prev_md_label} | {target.month}-{target.day:02d} |
|------|------|------|
| <指标1> | <旧值> | <新值> |
| <指标2> | <旧值> | <新值> |
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="Force YYYY-MM-DD (otherwise = latest + 1 day)")
    ap.add_argument("--force", action="store_true", help="Overwrite if file exists")
    args = ap.parse_args()

    PROGRESS_DIR.mkdir(parents=True, exist_ok=True)

    if args.date:
        try:
            target = date.fromisoformat(args.date)
        except ValueError:
            print(f"bad --date: {args.date}", file=sys.stderr)
            return 2
    else:
        latest = latest_progress()
        target = (parse_date_from_name(latest) + timedelta(days=1)) if latest else date.today()

    # Pick the most recent file strictly BEFORE target (so we don't read ourselves)
    prev = latest_progress(before=target)

    out = PROGRESS_DIR / f"{target.isoformat()}.md"
    if out.exists() and not args.force:
        print(f"refusing to overwrite {out} (use --force)", file=sys.stderr)
        return 1

    prev_text = prev.read_text(encoding="utf-8") if prev else ""
    pending = extract_pending(prev_text) if prev_text else []
    nth = count_workdays(target)

    template = build_template(target, prev, nth, pending)
    out.write_text(template, encoding="utf-8")

    print(f"created {out.relative_to(REPO_ROOT)} ({len(pending)} pending items carried over)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
