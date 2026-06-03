# -*- coding: utf-8 -*-
"""
build_selection_data.py

Reads the 6 latest Seerfar CSV exports, normalizes them, computes opportunity
scores, assigns A/B/C/D grades, and writes selection_data.js for the dashboard.

注意: 这是【看板专用】评分体系 — 4 级 (A≥80 / B≥65 / C≥50 / D), 由 grade_of() 定义,
供 selection_dashboard.html 展示与筛选。它与后端 category_scorer 的 opportunity_score
(5 级 A+/A/B/C/D, 见 score_level) 是两套【独立】评分: 算法、量纲、阈值都不同, 切勿混用。

Run:
    python build_selection_data.py
    python build_selection_data.py --date 20260526
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE / "data" / "date_now"
OUT_FILE = BASE / "selection_data.js"

SOURCES = {
    "category": "CategoryReport",
    "market":   "Market",
    "hashtag":  "Hashtag",
    "product":  "Product",
    "brand":    "BrandReport",
    "shop":     "ShopReport",
}


# ---------- unit / number parsing ----------

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_number(s) -> float | None:
    """Robust numeric parse. Handles ₽ , %, g, kg, L, mL, 万, scientific notation, empty."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip()
    if not s or s in {"-", "—", "/", "N/A", "null"}:
        return None

    # Scientific notation like "4.87749626E8"
    try:
        return float(s.replace(",", ""))
    except ValueError:
        pass

    # Pull first number
    m = _NUM_RE.search(s.replace(",", ""))
    if not m:
        return None
    val = float(m.group())

    # Unit suffix handling
    lower = s.lower()
    if "万" in s:
        val *= 1e4
    if "亿" in s:
        val *= 1e8
    if "kg" in lower:
        val *= 1000  # to grams
    if re.search(r"\bml\b", lower):
        val /= 1000  # to L
    return val


def parse_pct(s) -> float | None:
    """'84%' → 84.0; '20%' → 20.0. Returns the percent number (not /100)."""
    return parse_number(s)


def parse_years(s) -> float | None:
    """'3 年' → 3, '6 个月' → 0.5."""
    if not s:
        return None
    s = str(s)
    n = _NUM_RE.search(s)
    if not n:
        return None
    v = float(n.group())
    if "月" in s:
        v /= 12
    return v


# ---------- CSV loader ----------

def find_csv(prefix: str, date: str | None) -> Path | None:
    pattern = f"Seerfar-{prefix}*.csv"
    candidates = sorted(DATA_DIR.glob(pattern))
    if not candidates:
        return None
    if date:
        for p in candidates:
            if date in p.name:
                return p
    return candidates[-1]  # most recent by name


def read_csv(path: Path) -> list[dict]:
    text = path.read_bytes().decode("utf-8-sig")
    reader = csv.DictReader(text.splitlines())
    rows = []
    for r in reader:
        # strip BOM/whitespace from keys
        rows.append({(k.lstrip("﻿").strip() if k else k): (v.strip() if isinstance(v, str) else v)
                     for k, v in r.items()})
    return rows


# ---------- normalizers (one per source) ----------

def norm_category(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "name": r.get("类目"),
            "sale_method": r.get("销售方式"),
            "revenue": parse_number(r.get("销售额")),
            "revenue_growth": parse_pct(r.get("销售额增长率")),
            "cross_border_share": parse_pct(r.get("跨境商品份额")),
            "revenue_share": parse_pct(r.get("销售额占比")),
            "sales": parse_number(r.get("销量")),
            "sales_growth": parse_pct(r.get("销量增长率")),
            "avg_price": parse_number(r.get("平均价格")),
            "avg_revenue": parse_number(r.get("平均销售额")),
            "avg_sales": parse_number(r.get("平均销量")),
            "competitors": parse_number(r.get("竞对数")),
            "products": parse_number(r.get("竞品数")),
            "brands": parse_number(r.get("品牌数量")),
            "conv_share": parse_pct(r.get("转换集中度")),
            "return_rate": parse_pct(r.get("退货取消率")),
            "rating": parse_number(r.get("平均评分")),
            "reviews": parse_number(r.get("平均评论数")),
            "seasonality": r.get("季节性"),
            "seasonality_coef": parse_number(r.get("季节性系数")),
            "weight_g": parse_number(r.get("平均重量")),
            "volume_l": parse_number(r.get("平均体积")),
        })
    return out


def norm_market(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "rank": parse_number(r.get("排名")),
            "keyword": r.get("关键词"),
            "category": r.get("类目"),
            "related_products": parse_number(r.get("关键词相关产品")),
            "sale_method": r.get("销售方式"),
            "avg_price": parse_number(r.get("平均价格")),
            "sales": parse_number(r.get("销量")),
            "revenue": parse_number(r.get("销售额")),
            "search_heat": parse_number(r.get("月搜热度")),
            "search_growth": parse_pct(r.get("月搜增长")),
            "product_count": parse_number(r.get("商品数")),
            "competitors": parse_number(r.get("竞对数")),
            "rival_products": parse_number(r.get("竞品数")),
            "reviews": parse_number(r.get("评论数")),
            "rating": parse_number(r.get("评分")),
            "market_space": parse_number(r.get("市场空间")),
            "product_views": parse_number(r.get("商品可见度")),
            "conv_share": parse_pct(r.get("转化集中度")),
            "weight_g": parse_number(r.get("重量")),
            "volume_l": parse_number(r.get("体积")),
            "return_rate": parse_pct(r.get("退货取消率")),
        })
    return out


def norm_hashtag(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "rank": parse_number(r.get("排名")),
            "tag": r.get("标签词"),
            "category": r.get("类目"),
            "related_products": parse_number(r.get("标签词相关产品")),
            "avg_price": parse_number(r.get("平均价格")),
            "sales": parse_number(r.get("销量")),
            "revenue": parse_number(r.get("销售额")),
            "competitors": parse_number(r.get("竞对数")),
            "rival_products": parse_number(r.get("竞品数")),
            "reviews": parse_number(r.get("评论数")),
            "rating": parse_number(r.get("评分")),
            "conv_share": parse_pct(r.get("转换集中度")),
            "return_rate": parse_pct(r.get("退货取消率")),
            "weight_g": parse_number(r.get("重量")),
            "volume_l": parse_number(r.get("体积")),
        })
    return out


def norm_product(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "rank": parse_number(r.get("排名")),
            "image": r.get("主图"),
            "title": r.get("标题"),
            "url": r.get("详情页地址"),
            "sku": r.get("SKU"),
            "brand": r.get("品牌"),
            "category": r.get("类目"),
            "sale_method": r.get("销售方式"),
            "price": parse_number(r.get("售价")),
            "sales": parse_number(r.get("销量")),
            "revenue": parse_number(r.get("销售额")),
            "sales_growth": parse_pct(r.get("销量增长率")),
            "revenue_growth": parse_pct(r.get("销售额增长率")),
            "gross_margin": parse_pct(r.get("毛利率")),
            "impressions": parse_number(r.get("展示总数")),
            "exposure": parse_number(r.get("曝光量")),
            "pdp_views": parse_number(r.get("产品卡浏览量")),
            "cart_rate": parse_pct(r.get("加购率")),
            "conv_rate": parse_pct(r.get("订单转化率")),
            "ad_share": parse_pct(r.get("广告费用份额")),
            "return_rate": parse_pct(r.get("退货取消率")),
            "missed_revenue": parse_number(r.get("错失销售额")),
            "variants": parse_number(r.get("变体数")),
            "reviews": parse_number(r.get("评论数")),
            "rating": parse_number(r.get("评分")),
            "listed_at": r.get("上架时间"),
            "weight_g": parse_number(r.get("重量")),
            "volume_l": parse_number(r.get("体积")),
            "shop": r.get("店铺"),
            "seller_type": r.get("卖家类型"),
            "fulfillment": r.get("配送方式"),
            "qna": parse_number(r.get("Q&A")),
        })
    return out


def norm_brand(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "logo": r.get("Logo"),
            "brand_id": r.get("品牌ID"),
            "brand": r.get("品牌"),
            "revenue": parse_number(r.get("销售额")),
            "revenue_growth": parse_pct(r.get("销售额增长率")),
            "sales": parse_number(r.get("销量")),
            "sales_growth": parse_pct(r.get("销量增长率")),
            "avg_price": parse_number(r.get("平均价格")),
            "avg_revenue": parse_number(r.get("平均销售额")),
            "avg_sales": parse_number(r.get("平均销量")),
            "competitors": parse_number(r.get("竞对数")),
            "products": parse_number(r.get("竞品数")),
            "avg_reviews": parse_number(r.get("平均评论数")),
            "avg_rating": parse_number(r.get("平均评分")),
            "conv_share": parse_pct(r.get("转换集中度")),
            "return_rate": parse_pct(r.get("退货取消率")),
            "avg_weight_g": parse_number(r.get("平均重量")),
            "avg_volume_l": parse_number(r.get("平均体积")),
        })
    return out


def norm_shop(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "logo": r.get("Logo"),
            "shop_id": r.get("店铺ID"),
            "shop": r.get("店铺"),
            "url": r.get("详情页地址"),
            "level": r.get("店铺级别"),
            "revenue": parse_number(r.get("销售额")),
            "revenue_growth": parse_pct(r.get("销售额增长率")),
            "sales": parse_number(r.get("销量")),
            "sales_growth": parse_pct(r.get("销量增长率")),
            "product_count": parse_number(r.get("产品总数")),
            "avg_price": parse_number(r.get("平均价格")),
            "avg_revenue": parse_number(r.get("平均销售额")),
            "avg_sales": parse_number(r.get("平均销量")),
            "avg_rating": parse_number(r.get("平均评分")),
            "avg_reviews": parse_number(r.get("平均评论数")),
            "rating": parse_number(r.get("评分")),
            "followers": parse_number(r.get("店铺粉丝数")),
            "age_years": parse_years(r.get("开店时长")),
        })
    return out


NORMALIZERS = {
    "category": norm_category,
    "market":   norm_market,
    "hashtag":  norm_hashtag,
    "product":  norm_product,
    "brand":    norm_brand,
    "shop":     norm_shop,
}


# ---------- scoring ----------

def safe(v, default=0.0):
    return v if isinstance(v, (int, float)) else default


def clip(v, lo, hi):
    return max(lo, min(hi, v))


def score_category(c: dict) -> dict:
    """
    类目机会分 = 需求30 + 增长25 + 竞争20 + 利润/物流15 + 风险10
    """
    rev = safe(c.get("revenue"))
    rev_growth = safe(c.get("revenue_growth"))
    sales_growth = safe(c.get("sales_growth"))
    competitors = safe(c.get("competitors"))
    brands = safe(c.get("brands"))
    avg_price = safe(c.get("avg_price"))
    weight = safe(c.get("weight_g"), 1000)
    volume = safe(c.get("volume_l"), 5)
    return_rate = safe(c.get("return_rate"))
    conv_share = safe(c.get("conv_share"))

    # 需求 (revenue scale, log) 0-30
    import math
    demand = clip(math.log10(max(rev, 1)) / 9 * 30, 0, 30)

    # 增长 (avg of revenue+sales growth) 0-25
    growth = clip((rev_growth + sales_growth) / 2 / 50 * 25, 0, 25)

    # 竞争: 品牌数 20+ 满分; 竞争对手数过高扣分 0-20
    competition = 20
    if brands < 20:
        competition -= (20 - brands) * 0.5
    if competitors > 5000:
        competition -= min(10, (competitors - 5000) / 1000)
    competition = clip(competition, 0, 20)

    # 利润/物流: 价格在 800-5000 ₽ + 轻小 0-15
    profit = 0
    if 800 <= avg_price <= 5000:
        profit += 8
    elif 500 <= avg_price < 800 or 5000 < avg_price <= 8000:
        profit += 4
    if weight <= 500:
        profit += 4
    elif weight <= 1000:
        profit += 2
    if volume <= 3:
        profit += 3
    elif volume <= 5:
        profit += 1
    profit = clip(profit, 0, 15)

    # 风险: 退货率/转化集中度越高越扣 0-10
    risk = 10
    if return_rate > 40:
        risk -= min(6, (return_rate - 40) / 5)
    elif return_rate > 25:
        risk -= (return_rate - 25) / 5
    if conv_share > 60:
        risk -= 2
    risk = clip(risk, 0, 10)

    total = round(demand + growth + competition + profit + risk, 1)
    return {
        "score": total,
        "score_breakdown": {
            "demand": round(demand, 1),
            "growth": round(growth, 1),
            "competition": round(competition, 1),
            "profit_logistics": round(profit, 1),
            "risk": round(risk, 1),
        },
        "grade": grade_of(total),
    }


def score_product(p: dict) -> dict:
    """
    商品机会分 = 销量20 + 增长20 + 利润15 + 竞争20 + 转化15 + 物流风险10
    """
    sales = safe(p.get("sales"))
    sales_growth = safe(p.get("sales_growth"))
    revenue_growth = safe(p.get("revenue_growth"))
    margin = safe(p.get("gross_margin"))
    price = safe(p.get("price"))
    reviews = safe(p.get("reviews"))
    cart_rate = safe(p.get("cart_rate"))
    conv_rate = safe(p.get("conv_rate"))
    return_rate = safe(p.get("return_rate"))
    weight = safe(p.get("weight_g"), 1000)
    volume = safe(p.get("volume_l"), 5)

    import math
    sales_s = clip(math.log10(max(sales, 1)) / 4 * 20, 0, 20)
    growth_s = clip((sales_growth + revenue_growth) / 2 / 80 * 20, 0, 20)

    profit_s = 0
    if margin >= 35: profit_s = 15
    elif margin >= 25: profit_s = 10
    elif margin >= 15: profit_s = 5
    if not (800 <= price <= 5000):
        profit_s = max(0, profit_s - 3)

    # 竞争: 评论 30-1500 最佳，多了说明红海
    if 30 <= reviews <= 1500: comp_s = 20
    elif reviews < 30: comp_s = 12
    elif reviews <= 3000: comp_s = 12
    else: comp_s = clip(20 - (reviews - 3000) / 500, 4, 12)

    conv_s = clip((cart_rate + conv_rate) / 2 / 10 * 15, 0, 15)

    risk_s = 10
    if return_rate > 35: risk_s -= min(6, (return_rate - 35) / 5)
    if weight > 1000: risk_s -= 2
    if volume > 5: risk_s -= 2
    risk_s = clip(risk_s, 0, 10)

    total = round(sales_s + growth_s + profit_s + comp_s + conv_s + risk_s, 1)
    return {
        "score": total,
        "grade": grade_of(total),
    }


def grade_of(score: float) -> str:
    if score >= 80: return "A"
    if score >= 65: return "B"
    if score >= 50: return "C"
    return "D"


def score_all(data: dict) -> dict:
    for c in data["category"]:
        c.update(score_category(c))
    for p in data["product"]:
        p.update(score_product(p))
    # 阶段五（5-28）：给每个商品打上跨境/本土建议
    _annotate_modes(data)
    return data


def _annotate_modes(data: dict) -> None:
    """
    给 product 行追加 sourcing_mode / mode_reason / mode_confidence。
    用 backend/services/mode_advisor 的同一套规则。
    """
    import sys as _sys
    backend_path = str(BASE / "backend")
    if backend_path not in _sys.path:
        _sys.path.insert(0, backend_path)
    try:
        from services.mode_advisor import advise_from_dict
    except Exception as e:
        print(f"[mode] skipped (cannot import mode_advisor: {e})")
        return

    for p in data["product"]:
        try:
            adv = advise_from_dict(p)
            p["sourcing_mode"] = adv.mode
            p["mode_emoji"] = adv.emoji
            p["mode_label"] = adv.display_name
            p["mode_reason"] = adv.reason
            p["mode_confidence"] = adv.confidence
        except Exception:
            p["sourcing_mode"] = "UNDECIDED"


# ---------- summary ----------

def split_cn_ru(name: str) -> tuple[str, str]:
    """
    Seerfar CategoryReport puts cn+ru concatenated (e.g. '智能手机Смартфон').
    Slice at the first Cyrillic char. If no Cyrillic, return (name, '').
    """
    if not name:
        return ("", "")
    m = re.search(r"[Ѐ-ӿ]", name)
    if not m:
        return (name.strip(), "")
    return (name[: m.start()].strip(), name[m.start():].strip())


def write_category_scores_map(categories: list[dict]) -> None:
    """
    Emit data/mapping/category_scores.json keyed by Chinese category name,
    consumable by dashboard.html's renderOpportunityBoard pipeline.

    Conflict policy: if the same cn appears multiple times in CategoryReport
    (different sale_method / sub-categories), keep the row with the highest score.
    """
    out_dir = BASE / "data" / "mapping"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "category_scores.json"

    best: dict = {}
    for c in categories:
        cn, ru = split_cn_ru(c.get("name") or "")
        if not cn:
            continue
        score = c.get("score") or 0
        prev = best.get(cn)
        if prev and prev["_score"] >= score:
            continue
        best[cn] = {
            "_score": score,
            "score": round(score, 1),
            "grade": c.get("grade"),
            "ru": ru,
            "growth": _fmt_pct(c.get("revenue_growth")),
            "cross": _fmt_pct(c.get("cross_border_share")),
            "risk": _fmt_pct(c.get("return_rate")),
            "sales": _fmt_money(c.get("revenue")),
            "sales_raw": c.get("revenue"),
            "revenue_growth_rate": (c.get("revenue_growth") or 0) / 100,
            "cross_border_share":  (c.get("cross_border_share") or 0) / 100,
            "return_rate":         (c.get("return_rate") or 0) / 100,
        }
    # strip internal sort key
    final = {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in best.items()}

    out_path.write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out_path.relative_to(BASE)}  ({len(final)} categories)")


def _fmt_pct(v) -> str | None:
    if v is None:
        return None
    sign = "+" if v > 0 else ""
    return f"{sign}{v:.1f}%"


def _fmt_money(v) -> str | None:
    if v is None:
        return None
    if v >= 1e9: return f"{v/1e9:.2f}B ₽"
    if v >= 1e6: return f"{v/1e6:.2f}M ₽"
    if v >= 1e3: return f"{v/1e3:.1f}K ₽"
    return f"{int(v)} ₽"


def build_summary(data: dict) -> dict:
    grade_count = {"A": 0, "B": 0, "C": 0, "D": 0}
    for p in data["product"]:
        grade_count[p["grade"]] += 1
    cat_grade = {"A": 0, "B": 0, "C": 0, "D": 0}
    for c in data["category"]:
        cat_grade[c["grade"]] += 1

    return {
        "counts": {k: len(v) for k, v in data.items() if k != "_meta"},
        "product_grades": grade_count,
        "category_grades": cat_grade,
        "top_categories": sorted(data["category"], key=lambda x: -x["score"])[:10],
        "top_products":   sorted(data["product"],  key=lambda x: -x["score"])[:20],
    }


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYYMMDD filter, otherwise pick latest")
    ap.add_argument("--out", default=str(OUT_FILE))
    args = ap.parse_args()

    data: dict = {}
    used = {}
    for key, prefix in SOURCES.items():
        path = find_csv(prefix, args.date)
        if not path:
            print(f"[warn] no CSV found for {key} ({prefix})")
            data[key] = []
            continue
        rows = read_csv(path)
        data[key] = NORMALIZERS[key](rows)
        used[key] = path.name
        print(f"[ok] {key:9s}: {len(data[key])} rows  <- {path.name}")

    score_all(data)
    summary = build_summary(data)

    payload = {
        "_meta": {
            "files": used,
            "summary": summary,
        },
        **data,
    }

    js = "window.SEERFAR_DATA = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    Path(args.out).write_text(js, encoding="utf-8")

    # Also emit a name → score map for dashboard.html (the big leaderboard one)
    write_category_scores_map(data["category"])
    print(f"\nwrote {args.out} ({Path(args.out).stat().st_size/1024:.1f} KB)")
    print(f"product grades: {summary['product_grades']}")
    print(f"category grades: {summary['category_grades']}")


if __name__ == "__main__":
    main()
