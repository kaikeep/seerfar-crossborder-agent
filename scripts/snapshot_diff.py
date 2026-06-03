# -*- coding: utf-8 -*-
"""
scripts/snapshot_diff.py

Archive today's category_scores.json under data/snapshots/YYYY-MM-DD.json and
compute a diff against the previous archived snapshot.

Outputs:
  data/snapshots/<YYYY-MM-DD>.json         — today's archived copy
  data/snapshots/diff_latest.json          — structured diff (consumed by frontend)

Diff schema:
{
  "today": "2026-05-28",
  "previous": "2026-05-27",
  "a_grade_delta": +12,           # number of A-grade categories: today - previous
  "b_grade_delta": -3,
  "new_a": [ {"name": "...", "score": 88.2}, ... ],   # entered A today
  "dropped_a": [ ... ],                                # left A today (still in dataset)
  "missing":   [ ... ],                                # in previous, not in today's dataset
  "appeared":  [ ... ],                                # new today, not in previous
  "top_gains": [ {"name": "...", "before": 71, "after": 86, "delta": +15}, ... ],
  "top_losses": [ ... ]
}

Usage:
  python scripts/snapshot_diff.py
  python scripts/snapshot_diff.py --date 2026-05-28
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import date
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
LIVE = REPO / "data" / "mapping" / "category_scores.json"
SNAP_DIR = REPO / "data" / "snapshots"
DIFF_FILE = SNAP_DIR / "diff_latest.json"

DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.json$")


def list_snapshots() -> list[Path]:
    if not SNAP_DIR.exists():
        return []
    return sorted(p for p in SNAP_DIR.glob("*.json") if DATE_RE.match(p.name))


def archive(target_date: date) -> Path:
    if not LIVE.exists():
        raise FileNotFoundError(
            f"missing {LIVE} — run build_selection_data.py first"
        )
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    out = SNAP_DIR / f"{target_date.isoformat()}.json"
    shutil.copyfile(LIVE, out)
    return out


def grade_of(score: float) -> str:
    if score >= 80: return "A"
    if score >= 65: return "B"
    if score >= 50: return "C"
    return "D"


def load_snapshot(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def compute_diff(today_path: Path, prev_path: Path) -> dict:
    today = load_snapshot(today_path)
    prev = load_snapshot(prev_path)

    today_keys = set(today.keys())
    prev_keys = set(prev.keys())

    def grade_count(snap: dict, g: str) -> int:
        return sum(1 for v in snap.values() if grade_of(v.get("score", 0)) == g)

    # Entered / left A
    today_a = {k for k, v in today.items() if grade_of(v.get("score", 0)) == "A"}
    prev_a  = {k for k, v in prev.items()  if grade_of(v.get("score", 0)) == "A"}

    new_a = sorted(today_a - prev_a)
    dropped_a = sorted(prev_a - today_a)

    # Score movements (only among names present in both)
    common = today_keys & prev_keys
    deltas = []
    for k in common:
        before = float(prev[k].get("score") or 0)
        after  = float(today[k].get("score") or 0)
        d = after - before
        if abs(d) >= 1:
            deltas.append({"name": k, "before": round(before, 1),
                           "after": round(after, 1), "delta": round(d, 1)})
    deltas.sort(key=lambda x: -x["delta"])

    top_gains  = deltas[:10]
    top_losses = sorted(deltas, key=lambda x: x["delta"])[:10]

    appeared = sorted(today_keys - prev_keys)
    missing  = sorted(prev_keys - today_keys)

    def details(name: str, src: dict) -> dict:
        v = src.get(name, {})
        return {"name": name, "score": v.get("score"), "grade": grade_of(v.get("score", 0)),
                "ru": v.get("ru"), "sales": v.get("sales")}

    return {
        "today": today_path.stem,
        "previous": prev_path.stem,
        "counts": {
            "today_total": len(today_keys),
            "previous_total": len(prev_keys),
        },
        "a_grade_delta": grade_count(today, "A") - grade_count(prev, "A"),
        "b_grade_delta": grade_count(today, "B") - grade_count(prev, "B"),
        "a_grade_today": grade_count(today, "A"),
        "a_grade_previous": grade_count(prev, "A"),
        "new_a": [details(k, today) for k in new_a][:30],
        "dropped_a": [details(k, prev) for k in dropped_a][:30],
        "appeared":  [details(k, today) for k in appeared][:30],
        "missing":   [details(k, prev) for k in missing][:30],
        "top_gains": top_gains,
        "top_losses": top_losses,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="archive date (default = today)")
    ap.add_argument("--no-archive", action="store_true", help="skip archive, only diff")
    args = ap.parse_args()

    today_date = date.fromisoformat(args.date) if args.date else date.today()

    # 1) archive
    if not args.no_archive:
        path = archive(today_date)
        print(f"archived → {path.relative_to(REPO)}")
    else:
        path = SNAP_DIR / f"{today_date.isoformat()}.json"
        if not path.exists():
            print(f"no archive for {today_date} (use without --no-archive)")
            return 2

    # 2) find previous
    snaps = list_snapshots()
    snaps = [p for p in snaps if p.stem != today_date.isoformat()]
    if not snaps:
        # first snapshot ever — no diff possible
        diff = {
            "today": today_date.isoformat(),
            "previous": None,
            "note": "first snapshot — no diff available",
        }
    else:
        diff = compute_diff(path, snaps[-1])

    DIFF_FILE.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"diff   → {DIFF_FILE.relative_to(REPO)}")

    # console summary
    if diff.get("previous"):
        print(f"\n  {diff['previous']}  →  {diff['today']}")
        print(f"  A 级类目: {diff['a_grade_previous']} → {diff['a_grade_today']}  "
              f"({'+' if diff['a_grade_delta'] >= 0 else ''}{diff['a_grade_delta']})")
        print(f"  新进 A 级: {len(diff['new_a'])} 个")
        print(f"  跌出 A 级: {len(diff['dropped_a'])} 个")
        if diff["top_gains"]:
            print(f"  涨幅榜首: {diff['top_gains'][0]['name']} "
                  f"({diff['top_gains'][0]['before']} → {diff['top_gains'][0]['after']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
