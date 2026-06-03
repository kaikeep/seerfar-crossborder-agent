# -*- coding: utf-8 -*-
"""
scripts/daily_run.py

One-button daily workflow for the operations side:

  1. Run build_selection_data.py  → 6 CSVs → selection_data.js + category_scores.json
  2. Run snapshot_diff.py          → archive + diff vs previous day
  3. Run new_progress.py           → create tomorrow's empty progress template
                                     (skipped if file already exists; --force to overwrite)

After this you can open dashboard.html / selection_dashboard.html and see today's pool.

Usage:
  python scripts/daily_run.py
  python scripts/daily_run.py --date 20260526     # override CSV date
  python scripts/daily_run.py --no-progress       # skip step 3
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
PY = sys.executable


def run(cmd: list[str], desc: str) -> None:
    print(f"\n=== {desc} ===")
    print("  $", " ".join(str(c) for c in cmd))
    r = subprocess.run(cmd, cwd=str(REPO))
    if r.returncode != 0:
        raise SystemExit(f"step failed: {desc} (exit {r.returncode})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="CSV date stamp (YYYYMMDD) — passes to build_selection_data")
    ap.add_argument("--no-progress", action="store_true",
                    help="Skip creating tomorrow's progress template")
    ap.add_argument("--force-progress", action="store_true",
                    help="Overwrite tomorrow's progress template if exists")
    args = ap.parse_args()

    # 1) build
    cmd1 = [PY, str(REPO / "build_selection_data.py")]
    if args.date:
        cmd1 += ["--date", args.date]
    run(cmd1, "build selection data (6 CSVs → js + scores)")

    # 2) snapshot + diff
    snap_date = date.today().isoformat()
    if args.date:
        # parse YYYYMMDD into ISO date
        snap_date = f"{args.date[:4]}-{args.date[4:6]}-{args.date[6:8]}"
    run([PY, str(REPO / "scripts" / "snapshot_diff.py"), "--date", snap_date],
        "archive + diff vs previous snapshot")

    # 3) progress template
    if not args.no_progress:
        cmd3 = [PY, str(REPO / "scripts" / "new_progress.py")]
        if args.force_progress:
            cmd3.append("--force")
        # don't error out if file exists (exit 1 is the "exists" path for new_progress)
        r = subprocess.run(cmd3, cwd=str(REPO))
        if r.returncode == 1 and not args.force_progress:
            print("(skipped: tomorrow's progress file already exists)")
        elif r.returncode != 0:
            print(f"new_progress.py warned (exit {r.returncode}) — non-fatal")

    print("\n=== all done ===")
    print("open:")
    print("  - selection_dashboard.html  (漏斗 + 评分)")
    print("  - dashboard.html             (主看板 · 机会榜单)")
    print("  - data/snapshots/diff_latest.json  (今天 vs 昨天)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
