# -*- coding: utf-8 -*-
"""ε-greedy 选品探索策略 + propensity 记录（OPE 数据地基，支点二的前提）。

为什么需要它：运营/Agent 的选品是【确定性】的（只推高分品）→ 低分品永远拿不到判断
→ off-policy 评估（OPE）没有 overlap、IPS 分母为 0、反事实估计失效。
ε-greedy 强制留 ε 比例的名额给低分候选，制造 overlap，并把每个候选被"展示"的
概率（propensity）记下来——这是日后做 IPS/DR 反事实评估唯一无法事后重建的数据。

form_slate() 是纯函数（给定 seed 可复现），易测；form_and_stamp() 负责落库。
slate = 一次展示给运营的候选集；同 slate 的 accept/reject 还能喂 pairwise LTR（支点一）。
"""
from __future__ import annotations

import json
import random
import uuid
from typing import Any, Dict, List, Optional

from services.common import connect, now_str

DEFAULT_POLICY_VERSION = "egreedy_v1"


def form_slate(
    scored: List[Dict[str, Any]],
    k: int,
    epsilon: float,
    policy_version: str = DEFAULT_POLICY_VERSION,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    """从打分候选池里按 ε-greedy 组一个展示 slate，并算每个被选中候选的 propensity。

    scored: [{"candidate_id": str, "score": float}, ...]（不必预排序）
    k: slate 大小（展示给运营的数量）
    epsilon: 探索比例 [0,1]，留给低分候选的名额占比

    propensity 语义 = 该候选在本策略下"被展示"的概率：
      - exploit（按分进 top）   → 1.0（确定性入选）
      - explore（随机补位）     → n_explore / |可探索池|（罕见入选 → IPS 高权重）
    返回 {slate_id, policy_version, epsilon, k, items:[{candidate_id, rank, score,
          is_exploration, propensity}]}
    """
    epsilon = max(0.0, min(1.0, float(epsilon)))
    rng = random.Random(seed)
    pool = sorted(scored, key=lambda c: (c.get("score") or 0.0), reverse=True)
    n = len(pool)
    slate_id = f"slate_{uuid.uuid4().hex[:12]}"

    # 池子 <= k：全展示，无需探索
    if n <= k:
        items = [
            {"candidate_id": c["candidate_id"], "rank": i, "score": c.get("score"),
             "is_exploration": 0, "propensity": 1.0}
            for i, c in enumerate(pool)
        ]
        return {"slate_id": slate_id, "policy_version": policy_version,
                "epsilon": epsilon, "k": n, "items": items}

    n_explore = min(round(epsilon * k), k, n - k)   # 探索名额不超过可探索池
    n_exploit = k - n_explore

    exploit = pool[:n_exploit]
    explorable = pool[n_exploit:]                    # 可被探索抽中的（分数较低的）
    m = len(explorable)
    chosen_explore = rng.sample(explorable, n_explore) if n_explore > 0 else []
    explore_prop = (n_explore / m) if m > 0 else 0.0

    items = []
    for i, c in enumerate(exploit):
        items.append({"candidate_id": c["candidate_id"], "rank": i, "score": c.get("score"),
                      "is_exploration": 0, "propensity": 1.0})
    for c in chosen_explore:
        items.append({"candidate_id": c["candidate_id"], "rank": None, "score": c.get("score"),
                      "is_exploration": 1, "propensity": round(explore_prop, 6)})
    return {"slate_id": slate_id, "policy_version": policy_version,
            "epsilon": epsilon, "k": k, "items": items}


def _pool_from_db(db_path: str, status, limit: int) -> List[Dict[str, Any]]:
    """取有评分的候选作为打分池（final_score 优先，回退 opportunity_score）。

    status 可为：None（不限）/ 单个状态字符串 / 状态列表（如 ['SELECTED','DISCOVERED']
    —— 让探索 slate 同时覆盖"入选高分品"与"未入选观测池"，制造 ε-greedy 需要的 overlap）。
    """
    conn = connect(db_path)
    try:
        where = "WHERE COALESCE(final_score, opportunity_score) IS NOT NULL"
        params: List[Any] = []
        if status:
            if isinstance(status, (list, tuple, set)):
                placeholders = ",".join("?" * len(status))
                where += f" AND status IN ({placeholders})"
                params.extend(status)
            else:
                where += " AND status=?"
                params.append(status)
        rows = conn.execute(
            f"SELECT candidate_id, COALESCE(final_score, opportunity_score) AS score "
            f"FROM product_candidate {where} ORDER BY score DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [{"candidate_id": r["candidate_id"], "score": r["score"]} for r in rows]
    finally:
        conn.close()


def stamp_slate(db_path: str, slate: Dict[str, Any]) -> int:
    """把 slate 元数据写进各候选 extra_json.selection（决策时 record_decision 会读回）。"""
    conn = connect(db_path)
    stamped = 0
    try:
        for it in slate["items"]:
            row = conn.execute(
                "SELECT extra_json FROM product_candidate WHERE candidate_id=?",
                (it["candidate_id"],),
            ).fetchone()
            if not row:
                continue
            extra = {}
            if row["extra_json"]:
                try:
                    extra = json.loads(row["extra_json"])
                except (json.JSONDecodeError, TypeError):
                    extra = {}
            extra["selection"] = {
                "slate_id": slate["slate_id"],
                "policy_version": slate["policy_version"],
                "rank": it["rank"],
                "is_exploration": it["is_exploration"],
                "propensity": it["propensity"],
            }
            conn.execute(
                "UPDATE product_candidate SET extra_json=?, updated_at=? WHERE candidate_id=?",
                (json.dumps(extra, ensure_ascii=False), now_str(), it["candidate_id"]),
            )
            stamped += 1
        conn.commit()
        return stamped
    finally:
        conn.close()


def form_and_stamp(
    db_path: str,
    k: int = 10,
    epsilon: float = 0.2,
    status=None,
    limit: int = 200,
    policy_version: str = DEFAULT_POLICY_VERSION,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    """组 slate + 落库一条龙。返回 slate（含每候选 propensity/exploration）+ stamped 数。
    status 支持 None / 单状态 / 状态列表（见 _pool_from_db）。"""
    pool = _pool_from_db(db_path, status, limit)
    if not pool:
        return {"ok": False, "error": "没有带评分的候选可组 slate"}
    slate = form_slate(pool, k=k, epsilon=epsilon, policy_version=policy_version, seed=seed)
    stamped = stamp_slate(db_path, slate)
    n_explore = sum(1 for it in slate["items"] if it["is_exploration"])
    return {"ok": True, "slate_id": slate["slate_id"], "policy_version": policy_version,
            "k": slate["k"], "epsilon": epsilon, "n_exploration": n_explore,
            "stamped": stamped, "items": slate["items"]}
