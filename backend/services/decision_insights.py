# -*- coding: utf-8 -*-
"""决策数据资产 + 偏好洞察（ML Phase 0 / 1）。

Phase 0 —— snapshot_features(): 决策那一刻把候选特征快照成向量，写进 decision_event。
           这是后续一切 ML（偏好学习 / 销量归因）的训练样本来源。
Phase 1 —— categorize_reason(): 把运营自由文本拒绝理由归入固定 taxonomy。
           默认规则匹配（确定性、零依赖、写路径不阻塞）；可选传 LLM client 做更准的归类。
           insights(): 描述统计——拒绝理由分布 + 接受/拒绝的特征均值对比（发现隐性阈值）。

设计：写路径（record_decision）只用规则归类，绝不在决策捕获时同步调 LLM
（避免 60s 延迟 / Ollama 挂了拖垮录入）。LLM 精修留给批量反思 job。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional

# ── Phase 1 拒绝理由 taxonomy + 关键词规则 ──
REASON_TAXONOMY = {
    "TOO_HEAVY": ["重", "物流", "体积", "kg", "公斤", "笨重", "运费"],
    "BRAND_RISK": ["品牌", "侵权", "商标", "授权", "山寨", "假货"],
    "HIGH_RETURN": ["退货", "售后", "退款", "易损", "破损", "差评"],
    "SEASONAL": ["季", "节日", "时令", "过季"],
    "BAD_IMAGES": ["图", "主图", "套图", "视觉", "实拍", "对版"],
    "TOO_COMPETITIVE": ["卷", "竞争", "红海", "卖家多", "饱和", "扎堆"],
    "LOW_PRICE": ["客单价", "价低", "利润薄", "单价低", "太便宜"],
    "CERT_RISK": ["认证", "合规", "资质", "标准", "eac", "强检"],
    "OVERLAP": ["重复", "重叠", "已有", "撞款", "同款"],
}
REASON_LABELS_CN = {
    "TOO_HEAVY": "太重/物流贵", "BRAND_RISK": "品牌/侵权风险", "HIGH_RETURN": "售后退货高",
    "SEASONAL": "季节性", "BAD_IMAGES": "图片不对版", "TOO_COMPETITIVE": "类目太卷",
    "LOW_PRICE": "客单价低", "CERT_RISK": "认证门槛", "OVERLAP": "与现有SKU重叠",
    "OTHER": "其它/未归类",
}

# 参与对比的数值特征（接受 vs 拒绝的均值差能暴露隐性阈值）
NUMERIC_FEATURES = [
    "opportunity_score", "risk_score", "profit_score", "final_score",
    "mode_confidence", "profit_rate", "purchase_cny", "sell_rub", "weight_g", "price_rub",
]


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


# ════════════════════════════════════════════════════════════════
# Phase 0：特征快照
# ════════════════════════════════════════════════════════════════
def snapshot_features(conn: sqlite3.Connection, candidate_id: str) -> Dict[str, Any]:
    """抓候选在【当前时刻】的特征向量。由 record_decision 在决策瞬间调用 → 即"决策时快照"。

    来源：product_candidate 列 + extra_json（profit_result / 价格 / 重量）。
    缺失的特征留 None（下游统计自动跳过），不报错。
    """
    row = conn.execute(
        "SELECT candidate_id, category_id, platform, opportunity_score, risk_score, "
        "profit_score, final_score, sourcing_mode, mode_confidence, status, extra_json "
        "FROM product_candidate WHERE candidate_id=?",
        (candidate_id,),
    ).fetchone()
    if not row:
        return {}
    d = dict(row)
    extra = {}
    if d.get("extra_json"):
        try:
            extra = json.loads(d["extra_json"])
        except (json.JSONDecodeError, TypeError):
            extra = {}

    profit = extra.get("profit_result") or {}
    listing = extra.get("listing") or {}
    pricing = listing.get("pricing_advice") or {}

    feat = {
        "opportunity_score": _num(d.get("opportunity_score")),
        "risk_score": _num(d.get("risk_score")),
        "profit_score": _num(d.get("profit_score")),
        "final_score": _num(d.get("final_score")),
        "mode_confidence": _num(d.get("mode_confidence")),
        "sourcing_mode": d.get("sourcing_mode"),          # 类别特征
        "platform": d.get("platform"),
        "status_at_decision": d.get("status"),
        # extra_json 里的经济特征
        "profit_rate": _num(profit.get("profit_rate") or profit.get("net_profit_rate")),
        "purchase_cny": _num(profit.get("purchase_price_cny") or extra.get("purchase_cny")),
        "sell_rub": _num(profit.get("sell_price_rub")),
        "weight_g": _num(profit.get("weight_g") or extra.get("weight_g")),
        "price_rub": _num(pricing.get("anchor_price_rub") or extra.get("price_rub")),
    }
    return {k: v for k, v in feat.items() if v is not None}


# ════════════════════════════════════════════════════════════════
# Phase 1：理由归类
# ════════════════════════════════════════════════════════════════
def categorize_reason(reason_raw: Optional[str], llm_client=None) -> str:
    """自由文本理由 → taxonomy key。默认规则匹配；给了 llm_client 则用 LLM（更准）。"""
    if not reason_raw or not reason_raw.strip():
        return "OTHER"
    text = reason_raw.lower()

    # 规则匹配：命中关键词最多的类别胜出
    best, best_hits = "OTHER", 0
    for cat, kws in REASON_TAXONOMY.items():
        hits = sum(1 for kw in kws if kw.lower() in text)
        if hits > best_hits:
            best, best_hits = cat, hits
    if best != "OTHER" or llm_client is None:
        return best

    # 规则没命中且有 LLM：让 LLM 归类（容错，失败回 OTHER）
    try:
        cats = ", ".join(REASON_TAXONOMY.keys())
        resp = llm_client.chat(
            prompt=f"把下面的选品拒绝理由归到一个类别，只输出类别英文 key（{cats}, OTHER）：\n{reason_raw}",
            temperature=0.0, max_tokens=20,
        )
        out = (resp.get("content") or "").strip().upper()
        for cat in list(REASON_TAXONOMY.keys()) + ["OTHER"]:
            if cat in out:
                return cat
    except Exception:
        pass
    return "OTHER"


# ════════════════════════════════════════════════════════════════
# 描述统计洞察
# ════════════════════════════════════════════════════════════════
def insights(db_path: str, min_samples: int = 20) -> Dict[str, Any]:
    """决策数据画像：动作分布 + 拒绝理由分布 + 接受/拒绝特征均值对比。

    纯描述统计，不训模型（数据量到 min_samples 前别上模型）。
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT action, reason_category, features_json FROM decision_event"
        ).fetchall()
    finally:
        conn.close()

    total = len(rows)
    by_action: Dict[str, int] = {}
    reason_dist: Dict[str, int] = {}
    # 按 action 聚合数值特征
    sums: Dict[str, Dict[str, float]] = {"accept": {}, "reject": {}}
    counts: Dict[str, Dict[str, int]] = {"accept": {}, "reject": {}}

    for r in rows:
        act = r["action"]
        by_action[act] = by_action.get(act, 0) + 1
        if act == "reject":
            cat = r["reason_category"] or "OTHER"
            reason_dist[cat] = reason_dist.get(cat, 0) + 1
        if act in ("accept", "reject") and r["features_json"]:
            try:
                feat = json.loads(r["features_json"])
            except (json.JSONDecodeError, TypeError):
                continue
            for f in NUMERIC_FEATURES:
                v = feat.get(f)
                if isinstance(v, (int, float)):
                    sums[act][f] = sums[act].get(f, 0.0) + v
                    counts[act][f] = counts[act].get(f, 0) + 1

    feature_comparison = []
    for f in NUMERIC_FEATURES:
        na, nr = counts["accept"].get(f, 0), counts["reject"].get(f, 0)
        if na == 0 and nr == 0:
            continue
        am = round(sums["accept"][f] / na, 3) if na else None
        rm = round(sums["reject"][f] / nr, 3) if nr else None
        hint = None
        if am is not None and rm is not None:
            if rm > am * 1.15:
                hint = f"拒绝的{f}明显更高 → 可能是隐性扣分项"
            elif am > rm * 1.15:
                hint = f"接受的{f}明显更高 → 可能是隐性加分项"
        feature_comparison.append({
            "feature": f, "accepted_mean": am, "rejected_mean": rm,
            "n_accepted": na, "n_rejected": nr, "hint": hint,
        })

    return {
        "total_decisions": total,
        "by_action": by_action,
        "reject_reason_distribution": {
            k: {"count": v, "label": REASON_LABELS_CN.get(k, k)}
            for k, v in sorted(reason_dist.items(), key=lambda x: -x[1])
        },
        "feature_comparison": feature_comparison,
        "sample_warning": (
            f"样本仅 {total} 条（<{min_samples}），只看描述统计，别据此训模型或下硬结论"
            if total < min_samples else None
        ),
        "next_step": (
            "攒到 ~50-80 条 reject/accept 后可上可解释偏好模型（逻辑回归/决策树）"
            if total < 50 else "样本量可尝试拟合可解释偏好模型，抽取人类判据"
        ),
    }
