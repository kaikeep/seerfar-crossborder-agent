# -*- coding: utf-8 -*-
"""反思引擎（闭环的"反思"层 + 记忆动力学）。

把 decision_event 的【情景记录】周期性归因成【经验条目】写回 agent_memory：
  1. 归因   —— 按类目/全局聚合决策，挖出高频否决原因 + 隐性特征阈值（定性为主）
  2. 强化   —— 经验内容写成"稳定泛化句"，复跑命中 dedup → importance 抬高 + 刷新时间
  3. 推翻   —— 同 scope 里【本轮未再生成】的旧经验 → 降权（新证据不再支持它）
  4. 衰减   —— 衰减在 recall 时算（memory_service），这里只负责"用进废退"的强化/降权
  5. 剪枝   —— 有效重要度过低且陈旧无用的经验直接删除

设计：经验句不含会变的计数（否则每次 dedup 不命中、永远强化不了），
计数强度编码进 importance。LLM 归因可选（批量场景可调，默认关、确定性、可测）。
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from services.common import connect, now_str
from services.decision_insights import REASON_LABELS_CN
from services.memory_service import _age_days, _effective_importance, write_memory

EXPERIENCE = "experience"


def reflect(
    db_path: str,
    window_days: int = 90,
    min_evidence: int = 3,
    decay_penalty: float = 0.6,
    prune_floor: float = 0.08,
    prune_min_age_days: float = 60.0,
    use_llm: bool = False,
    llm_client=None,
) -> Dict[str, Any]:
    """跑一轮反思。返回 {experiences, reinforced, overturned, pruned, window_days, scanned}。"""
    conn = connect(db_path)
    try:
        cutoff = (datetime.now() - timedelta(days=window_days)).strftime("%Y-%m-%d %H:%M:%S")
        rows = [dict(r) for r in conn.execute(
            "SELECT action, reason_category, category_id, features_json, created_at "
            "FROM decision_event WHERE created_at >= ?", (cutoff,)
        ).fetchall()]
    finally:
        conn.close()

    # ── 聚合：按类目分组 + 全局 ──
    by_cat_rejects: Dict[str, List[str]] = defaultdict(list)        # cat -> [reason_category]
    by_cat_feat: Dict[str, Dict[str, List[float]]] = defaultdict(
        lambda: {"accept_w": [], "reject_w": []})
    global_rejects: List[str] = []

    for r in rows:
        cat = r.get("category_id") or "global"
        if r["action"] == "reject":
            rc = r.get("reason_category") or "OTHER"
            by_cat_rejects[cat].append(rc)
            global_rejects.append(rc)
        # 重量特征（隐性阈值挖掘）
        if r.get("features_json"):
            try:
                w = json.loads(r["features_json"]).get("weight_g")
            except (json.JSONDecodeError, TypeError):
                w = None
            if isinstance(w, (int, float)):
                key = "reject_w" if r["action"] == "reject" else ("accept_w" if r["action"] == "accept" else None)
                if key:
                    by_cat_feat[cat][key].append(float(w))

    # ── 生成经验条目（content 稳定，强度进 importance）──
    # generated: scope -> set(stable_content)
    generated: Dict[str, set] = defaultdict(set)
    to_write: List[Dict[str, Any]] = []

    def _emit(scope, content, importance):
        generated[scope].add(content)
        to_write.append({"scope": scope, "content": content,
                         "importance": round(min(0.95, importance), 3)})

    for cat, rejects in by_cat_rejects.items():
        if len(rejects) < min_evidence:
            continue
        dom, n_dom = Counter(rejects).most_common(1)[0]
        label = REASON_LABELS_CN.get(dom, dom)
        _emit(f"category:{cat}" if cat != "global" else "global",
              f"该类目高频否决原因：{label}",
              0.45 + 0.08 * n_dom)
        # 重量隐性阈值
        feat = by_cat_feat.get(cat, {})
        aw, rw = feat.get("accept_w", []), feat.get("reject_w", [])
        if len(aw) >= 2 and len(rw) >= 2:
            am, rm = sum(aw) / len(aw), sum(rw) / len(rw)
            if rm > am * 1.3:
                _emit(f"category:{cat}" if cat != "global" else "global",
                      "被否决品平均重量显著高于被接受品 → 重量是隐性扣分项",
                      0.6)

    # 全局高频否决
    if len(global_rejects) >= min_evidence:
        dom, n_dom = Counter(global_rejects).most_common(1)[0]
        _emit("global", f"跨类目最常见的否决原因：{REASON_LABELS_CN.get(dom, dom)}",
              0.4 + 0.06 * n_dom)

    # 可选：LLM 定性归因（批量场景；失败静默）
    if use_llm and llm_client and rows:
        try:
            summary = _llm_attribution(llm_client, by_cat_rejects)
            if summary:
                _emit("global", f"[反思摘要] {summary[:300]}", 0.5)
        except Exception:
            pass

    # ── 写入（dedup → 命中即强化）──
    reinforced = written = 0
    for e in to_write:
        res = write_memory(db_path, scope=e["scope"], content=e["content"],
                           mem_type=EXPERIENCE, importance=e["importance"],
                           source_run="reflection")
        if res.get("deduped"):
            reinforced += 1
        elif res.get("ok"):
            written += 1

    # ── 推翻 + 剪枝 ──
    overturned = _overturn_unsupported(db_path, generated, decay_penalty)
    pruned = _prune_cold(db_path, prune_floor, prune_min_age_days)

    return {
        "ok": True, "window_days": window_days, "scanned": len(rows),
        "experiences_new": written, "experiences_reinforced": reinforced,
        "overturned": overturned, "pruned": pruned,
    }


def _overturn_unsupported(db_path, generated: Dict[str, set], penalty: float) -> int:
    """本轮处理过的 scope 里，未被再生成的旧经验 → 降权（新证据不再支持）。"""
    if not generated:
        return 0
    conn = connect(db_path)
    n = 0
    try:
        for scope, contents in generated.items():
            rows = conn.execute(
                "SELECT memory_id, content, importance FROM agent_memory "
                "WHERE scope=? AND mem_type=?", (scope, EXPERIENCE),
            ).fetchall()
            for r in rows:
                if r["content"] not in contents:
                    conn.execute(
                        "UPDATE agent_memory SET importance=?, updated_at=? WHERE memory_id=?",
                        (round((r["importance"] or 0.0) * penalty, 3), now_str(), r["memory_id"]),
                    )
                    n += 1
        conn.commit()
        return n
    finally:
        conn.close()


def _prune_cold(db_path, floor: float, min_age_days: float) -> int:
    """删掉有效重要度过低、且陈旧、且基本没被 recall 用过的经验条目。"""
    conn = connect(db_path)
    pruned = 0
    try:
        rows = conn.execute(
            "SELECT memory_id, importance, updated_at, use_count FROM agent_memory "
            "WHERE mem_type=?", (EXPERIENCE,),
        ).fetchall()
        for r in rows:
            eff = _effective_importance(r["importance"], r["updated_at"])
            if eff < floor and _age_days(r["updated_at"]) > min_age_days and (r["use_count"] or 0) <= 1:
                conn.execute("DELETE FROM agent_memory WHERE memory_id=?", (r["memory_id"],))
                pruned += 1
        conn.commit()
        return pruned
    finally:
        conn.close()


def _llm_attribution(llm_client, by_cat_rejects: Dict[str, List[str]]) -> Optional[str]:
    """让 LLM 用一句话归因当前的否决模式（可选、容错）。"""
    brief = "; ".join(
        f"类目{c}: {dict(Counter(rs))}" for c, rs in list(by_cat_rejects.items())[:8]
    )
    resp = llm_client.chat(
        prompt=f"下面是各类目的选品否决原因统计，用一句话总结运营的隐性偏好：\n{brief}",
        temperature=0.2, max_tokens=120,
    )
    return (resp.get("content") or "").strip() or None
