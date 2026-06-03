# -*- coding: utf-8 -*-
"""
extract_content.py
从 categoryTree.txt 提取 Seerfar 类目树，输出 CSV / JSON / ID 列表。

用法：
    python extract_content.py categoryTree.txt
    python extract_content.py categoryTree.txt --platform oz
    python extract_content.py categoryTree.txt --cross-border-only
    python extract_content.py categoryTree.txt --level 3
    python extract_content.py categoryTree.txt --out data/mapping
"""

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

DEFAULT_OUT_DIR = Path("data") / "mapping"

SEERFAR_CATEGORY_URL = "https://seerfar.com/admin/category-search.html?categoryId={cid}&platform={platform}"


# ── I/O helpers ──────────────────────────────────────────────────────────────

def read_text_auto(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def load_json_file(path: Path) -> Any:
    text = read_text_auto(path).strip()
    if not (text.startswith("{") or text.startswith("[")):
        first_obj = text.find("{")
        first_arr = text.find("[")
        starts = [i for i in [first_obj, first_arr] if i >= 0]
        if starts:
            start = min(starts)
            end = max(text.rfind("}"), text.rfind("]"))
            if end > start:
                text = text[start : end + 1]
    return json.loads(text)


def safe_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def platform_name(key: str) -> str:
    k = str(key).lower()
    if k in ("oz", "ozon", "0"):
        return "OZON"
    if k in ("wb", "wildberries", "1"):
        return "WB"
    return str(key).upper()


# ── Fee parsing ───────────────────────────────────────────────────────────────

def parse_fee_tiers(raw: Any) -> List[Dict[str, Any]]:
    """将 fee / crossBorderFee 字段从 JSON 字符串解析为列表。"""
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            result = json.loads(raw)
            return result if isinstance(result, list) else []
        except json.JSONDecodeError:
            return []
    return []


def fee_summary(tiers: List[Dict[str, Any]], key: str) -> str:
    """把多档费率压缩成 'min~max' 字符串，方便 CSV 阅读。"""
    values = [t[key] for t in tiers if key in t and t[key] is not None]
    if not values:
        return ""
    mn, mx = min(values), max(values)
    if mn == mx:
        return f"{mn:.1%}"
    return f"{mn:.1%}~{mx:.1%}"


# ── Tree walker ───────────────────────────────────────────────────────────────

def walk_tree(
    nodes: Iterable[Dict[str, Any]],
    platform: str,
    path_id: Optional[List[str]] = None,
    path_cn: Optional[List[str]] = None,
    path_en: Optional[List[str]] = None,
    path_ru: Optional[List[str]] = None,
) -> Iterator[Dict[str, Any]]:
    path_id = path_id or []
    path_cn = path_cn or []
    path_en = path_en or []
    path_ru = path_ru or []

    for node in nodes or []:
        if not isinstance(node, dict):
            continue

        cid = safe_str(node.get("id") or node.get("categoryId") or node.get("value"))
        pid = safe_str(node.get("pid") or node.get("parentId") or node.get("parent_id"))

        cn = safe_str(node.get("cnTitle") or node.get("cn_title") or node.get("nameCn"))
        en = safe_str(node.get("enTitle") or node.get("en_title") or node.get("nameEn"))
        ru = safe_str(node.get("title") or node.get("ruTitle") or node.get("ru_title") or node.get("nameRu"))

        try:
            level = int(node.get("level"))
        except Exception:
            level = cid.count("_") + 1 if cid else len(path_id) + 1

        cross_border_sellable = node.get("crossBorderSellable", "")
        disabled = node.get("disabled", "")

        # 解析费率
        fee_tiers = parse_fee_tiers(node.get("fee"))
        cb_fee_tiers = parse_fee_tiers(node.get("crossBorderFee"))

        next_path_id = path_id + ([cid] if cid else [])
        next_path_cn = path_cn + ([cn] if cn else [])
        next_path_en = path_en + ([en] if en else [])
        next_path_ru = path_ru + ([ru] if ru else [])

        children = node.get("children") or []

        yield {
            "platform": platform,
            "category_id": cid,
            "parent_id": pid,
            "level": level,
            "cn_title": cn,
            "en_title": en,
            "ru_title": ru,
            "path_id": " > ".join(next_path_id),
            "path_cn": " > ".join(next_path_cn),
            "path_en": " > ".join(next_path_en),
            "path_ru": " > ".join(next_path_ru),
            "children_count": len(children) if isinstance(children, list) else 0,
            "cross_border_sellable": cross_border_sellable,
            "disabled": disabled,
            # 平台内费率（FBO/FBS）
            "fbo_fee": node.get("fboFee", ""),
            "fbs_fee": node.get("fbsFee", ""),
            "fbo_fee_range": fee_summary(fee_tiers, "fbo_fee"),
            "fbs_fee_range": fee_summary(fee_tiers, "fbs_fee"),
            # 跨境费率
            "cb_fbp_fee_range": fee_summary(cb_fee_tiers, "fbp_fee"),
            "cb_rfbs_fee_range": fee_summary(cb_fee_tiers, "rfbs_fee"),
            # 直达 Seerfar 的链接（方便复制到浏览器）
            "seerfar_url": SEERFAR_CATEGORY_URL.format(cid=cid, platform=platform.lower()) if cid else "",
        }

        if isinstance(children, list) and children:
            yield from walk_tree(
                children,
                platform,
                next_path_id,
                next_path_cn,
                next_path_en,
                next_path_ru,
            )


# ── Row extraction ────────────────────────────────────────────────────────────

def extract_rows(
    data: Any,
    platform_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    if isinstance(data, dict):
        if "oz" in data or "wb" in data:
            for key, value in data.items():
                pname = platform_name(key)
                if platform_filter and pname != platform_filter.upper():
                    continue
                if isinstance(value, list):
                    rows.extend(walk_tree(value, pname))
        elif isinstance(data.get("data"), dict):
            rows.extend(extract_rows(data["data"], platform_filter))
        elif isinstance(data.get("data"), list):
            rows.extend(walk_tree(data["data"], "UNKNOWN"))
        elif isinstance(data.get("children"), list):
            rows.extend(walk_tree([data], "UNKNOWN"))
    elif isinstance(data, list):
        rows.extend(walk_tree(data, "UNKNOWN"))

    return rows


# ── Writers ───────────────────────────────────────────────────────────────────

def write_csv(path: Path, rows: List[Dict[str, Any]]):
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def write_id_list(path: Path, rows: List[Dict[str, Any]], only_cross_border: bool = False):
    """输出纯 ID 列表，爬虫直接读取使用。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    ids = []
    for row in rows:
        cid = row.get("category_id", "")
        if not cid:
            continue
        if only_cross_border and row.get("cross_border_sellable") is not True and str(row.get("cross_border_sellable")).lower() != "true":
            continue
        ids.append(cid)
    path.write_text("\n".join(ids), encoding="utf-8")
    return ids


# ── Stats ─────────────────────────────────────────────────────────────────────

def make_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    stats: Dict[str, Any] = {
        "total": len(rows),
        "by_platform": {},
        "by_platform_level": {},
        "cross_border_sellable_count": 0,
        "disabled_count": 0,
        "duplicate_category_ids_count": 0,
    }
    seen: Dict[str, int] = {}

    for row in rows:
        platform = row.get("platform") or "UNKNOWN"
        level = str(row.get("level") or "?")

        stats["by_platform"].setdefault(platform, 0)
        stats["by_platform"][platform] += 1

        stats["by_platform_level"].setdefault(platform, {})
        stats["by_platform_level"][platform].setdefault(level, 0)
        stats["by_platform_level"][platform][level] += 1

        if row.get("cross_border_sellable") is True or str(row.get("cross_border_sellable")).lower() == "true":
            stats["cross_border_sellable_count"] += 1
        if row.get("disabled") is True or str(row.get("disabled")).lower() == "true":
            stats["disabled_count"] += 1

        cid = row.get("category_id")
        if cid:
            seen[cid] = seen.get(cid, 0) + 1

    stats["duplicate_category_ids_count"] = sum(1 for v in seen.values() if v > 1)
    return stats


# ── Main process ──────────────────────────────────────────────────────────────

def process_json(
    input_path: Path,
    out_dir: Path,
    platform_filter: Optional[str],
    cross_border_only: bool,
    level_filter: Optional[int],
) -> int:
    print(f"读取文件: {input_path} ...")
    data = load_json_file(input_path)

    print("解析类目树 ...")
    rows = extract_rows(data, platform_filter)

    if not rows:
        raise ValueError(
            "没有提取到类目树数据。\n"
            "请确认文件包含 oz/wb、id、title、cnTitle、enTitle、children 字段。"
        )

    # 按条件过滤
    if cross_border_only:
        rows = [r for r in rows if r.get("cross_border_sellable") is True or str(r.get("cross_border_sellable")).lower() == "true"]
        print(f"  → 仅保留跨境可售类目: {len(rows)} 条")

    if level_filter is not None:
        rows = [r for r in rows if r.get("level") == level_filter]
        print(f"  → 仅保留第 {level_filter} 级类目: {len(rows)} 条")

    if not rows:
        raise ValueError("过滤后没有剩余数据，请调整 --platform / --level / --cross-border-only 参数。")

    # 输出文件
    csv_path  = out_dir / "seerfar_category_mapping.csv"
    json_path = out_dir / "seerfar_category_mapping.json"
    ids_all_path = out_dir / "category_ids_all.txt"
    ids_cb_path  = out_dir / "category_ids_crossborder.txt"
    ids_by_level_path = out_dir / "category_ids_by_level.json"
    stats_path = out_dir / "seerfar_category_mapping_stats.json"

    write_csv(csv_path, rows)
    write_json(json_path, rows)

    all_ids = write_id_list(ids_all_path, rows, only_cross_border=False)
    cb_ids  = write_id_list(ids_cb_path, rows, only_cross_border=True)

    ids_by_level: Dict[str, List[str]] = {}
    for row in rows:
        lvl = str(row["level"])
        ids_by_level.setdefault(lvl, []).append(row["category_id"])
    write_json(ids_by_level_path, ids_by_level)

    stats = make_stats(rows)
    write_json(stats_path, stats)

    # 汇报
    print("\n[OK] 提取完成")
    print(f"  输出目录      : {out_dir}")
    print(f"  完整 CSV      : {csv_path}  ({len(rows)} 行)")
    print(f"  全部 ID 列表  : {ids_all_path}  ({len(all_ids)} 个)")
    print(f"  跨境 ID 列表  : {ids_cb_path}  ({len(cb_ids)} 个)")
    print(f"  按层级 ID     : {ids_by_level_path}")
    print(f"  统计          : {stats_path}")
    print("\n统计摘要:")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


def process_csv(input_path: Path, out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "normalized_input_category.csv"
    with input_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fieldnames = reader.fieldnames or []
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print("输入是 CSV，已去 BOM 另存:", out_path)
    print(f"行数: {len(rows)}  字段: {fieldnames}")
    return 0


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="从 Seerfar categoryTree.txt 提取类目树"
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="categoryTree.txt",
        help="输入文件，默认 categoryTree.txt",
    )
    parser.add_argument(
        "--out", default=str(DEFAULT_OUT_DIR),
        help="输出目录，默认 data/mapping",
    )
    parser.add_argument(
        "--platform", choices=["oz", "wb", "OZON", "WB"], default=None,
        help="只提取指定平台：oz（Ozon）或 wb（Wildberries）",
    )
    parser.add_argument(
        "--cross-border-only", action="store_true",
        help="只保留 crossBorderSellable=true 的类目",
    )
    parser.add_argument(
        "--level", type=int, default=None,
        help="只保留指定层级（如 --level 3）",
    )
    args = parser.parse_args()

    input_path = Path(args.input)
    out_dir = Path(args.out)

    if not input_path.exists():
        print(f"错误：找不到输入文件: {input_path}", file=sys.stderr)
        return 1

    if input_path.suffix.lower() == ".csv":
        return process_csv(input_path, out_dir)

    platform_filter = args.platform.upper() if args.platform else None
    if platform_filter in ("OZ", "OZON"):
        platform_filter = "OZON"
    elif platform_filter in ("WB", "WILDBERRIES"):
        platform_filter = "WB"

    return process_json(
        input_path,
        out_dir,
        platform_filter=platform_filter,
        cross_border_only=args.cross_border_only,
        level_filter=args.level,
    )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(f"运行失败: {e}", file=sys.stderr)
        raise
