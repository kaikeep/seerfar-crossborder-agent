# -*- coding: utf-8 -*-
"""Agent 长期记忆服务（记忆层第 1 层）。

与 agent_report（只写日志、从不回读）的本质区别：
  这里的记忆会被 recall() 取出、回喂进 agent 的 prompt，形成"用过去经验影响当前决策"的闭环。

设计（沿用 feedback_service / fulfillment_service 约定）:
  - 服务层接收 db_path，不长期持有 connection → 易测试
  - recall 用纯 SQL：scope 精确/前缀过滤 + importance×recency 排序，零依赖
  - embedding 列预留，语义检索是后续升级，不在本层
  - reflect_from_feedback(): 把 candidate_feedback 的真实结果转成 outcome 记忆，
    顺便盘活那张一直空着的反馈表
"""
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from services.common import connect as _conn, gen_id, now_str as _now

# experience = 反思引擎归因出的"经验条目"（区别于 decision 情景记录 / preference 人工偏好）
MEM_TYPES = {"fact", "decision", "outcome", "preference", "experience"}

# 记忆时间衰减半衰期（天）：recall 时 effective = importance * 0.5^(age/half_life)
DECAY_HALF_LIFE_DAYS = 30.0


def _age_days(ts: Optional[str]) -> float:
    """记忆自上次更新以来的天数（解析失败或未来时间则按 0 处理，不衰减）。"""
    if not ts:
        return 0.0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(ts[:19], fmt)
            return max(0.0, (datetime.now() - dt).total_seconds() / 86400.0)
        except ValueError:
            continue
    return 0.0


def _effective_importance(importance: Optional[float], updated_at: Optional[str],
                          half_life: float = DECAY_HALF_LIFE_DAYS) -> float:
    """时间衰减后的有效重要度。importance 是"基础强度"，不被破坏性修改；
    衰减在 recall 时计算 → 旧而未被强化的记忆自然沉底（用进废退）。"""
    base = importance if importance is not None else 0.0
    return base * (0.5 ** (_age_days(updated_at) / half_life))


def _gen_id() -> str:
    return gen_id("mem")


# ════════════════════════════════════════════════════════════════
# 写入
# ════════════════════════════════════════════════════════════════
def write_memory(
    db_path: str,
    scope: str,
    content: str,
    mem_type: str = "fact",
    importance: float = 0.5,
    source_run: Optional[str] = None,
    dedup: bool = True,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """写一条记忆。

    dedup=True 时，同 scope+content 已存在则更新 importance/use 而非重复插入
    （避免每次 run 把同一结论灌爆）。
    """
    if not scope or not content:
        return {"ok": False, "error": "scope 和 content 必填"}
    if mem_type not in MEM_TYPES:
        return {"ok": False, "error": f"非法 mem_type: {mem_type}"}
    importance = max(0.0, min(1.0, float(importance)))

    conn = _conn(db_path)
    try:
        now = _now()
        if dedup:
            dup = conn.execute(
                "SELECT memory_id, importance FROM agent_memory WHERE scope=? AND content=?",
                (scope, content),
            ).fetchone()
            if dup:
                # 重复出现 → 抬一点重要性（经验被反复印证），刷新时间
                new_imp = max(dup["importance"] or 0.0, importance)
                conn.execute(
                    "UPDATE agent_memory SET importance=?, updated_at=? WHERE memory_id=?",
                    (new_imp, now, dup["memory_id"]),
                )
                conn.commit()
                return {"ok": True, "memory_id": dup["memory_id"], "deduped": True}

        memory_id = _gen_id()
        conn.execute(
            "INSERT INTO agent_memory "
            "(memory_id, scope, mem_type, content, importance, source_run, "
            " extra_json, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                memory_id, scope, mem_type, content, importance, source_run,
                json.dumps(extra, ensure_ascii=False) if extra else None, now, now,
            ),
        )
        conn.commit()
        return {"ok": True, "memory_id": memory_id, "deduped": False}
    finally:
        conn.close()


# ════════════════════════════════════════════════════════════════
# 检索（纯 SQL）
# ════════════════════════════════════════════════════════════════
def recall(
    db_path: str,
    scope: str,
    k: int = 5,
    mem_type: Optional[str] = None,
    include_global: bool = True,
    bump_usage: bool = True,
) -> List[Dict[str, Any]]:
    """取与 scope 相关的 top-k 记忆。

    匹配规则：
      - 精确 scope
      - 前缀匹配（传 'category:123' 时也命中更细的 'category:123:*'，反之不）
      - include_global=True 时附带 'global' 记忆
    排序：按【时间衰减后的有效重要度】effective = importance × 0.5^(age/半衰期) 降序。
      → 重要且新的优先；旧而未被强化的经验自然沉底（用进废退，呼应"经验带时效"）。
    bump_usage=True 时把命中的记忆 use_count+1（用于淘汰冷记忆）。
    """
    conn = _conn(db_path)
    try:
        clauses = ["(scope = ? OR scope LIKE ?)"]
        params: List[Any] = [scope, scope + ":%"]
        if include_global:
            clauses[0] = "(scope = ? OR scope LIKE ? OR scope = 'global')"
        if mem_type:
            clauses.append("mem_type = ?")
            params.append(mem_type)
        # 未过期
        clauses.append("(expires_at IS NULL OR expires_at > ?)")
        params.append(_now())

        # 先按原始 importance 拉一个有界候选集（记忆表很小），再用衰减后的有效分在 Python 里排序
        sql = (
            "SELECT * FROM agent_memory WHERE " + " AND ".join(clauses) +
            " ORDER BY importance DESC LIMIT 500"
        )
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for r in rows:
            r["_effective"] = _effective_importance(r.get("importance"), r.get("updated_at"))
        rows.sort(key=lambda r: r["_effective"], reverse=True)
        out = rows[:k]

        if bump_usage and out:
            ids = [r["memory_id"] for r in out]
            qm = ",".join("?" * len(ids))
            conn.execute(
                f"UPDATE agent_memory SET use_count=use_count+1, last_used_at=? "
                f"WHERE memory_id IN ({qm})",
                (_now(), *ids),
            )
            conn.commit()
        for r in out:
            r.pop("_effective", None)   # 去掉内部排序用的临时键
        return out
    finally:
        conn.close()


def recall_as_prompt(db_path: str, scope: str, k: int = 5, **kw) -> str:
    """把 recall 结果渲染成可直接塞进 prompt 的文本块。空则返回 ''。"""
    mems = recall(db_path, scope, k=k, **kw)
    if not mems:
        return ""
    lines = [f"- [{m['mem_type']}] {m['content']}" for m in mems]
    return "【相关历史记忆（供参考，可能过时）】\n" + "\n".join(lines)


def recall_multi(
    db_path: str,
    scopes: List[str],
    k: int = 8,
    mem_type: Optional[str] = None,
    include_global: bool = True,
    bump_usage: bool = True,
) -> List[Dict[str, Any]]:
    """跨多个 scope 取 top-k 记忆（合并去重 + 统一衰减排序 + 一次性 bump usage）。

    为什么需要：单 scope 的 recall() 查 'category:X' 时会自动带 global，但反过来不行
    —— 用 'global' 永远拉不到 'category:*' 的经验。选品是多类目批量判断，需要把
    global 全局偏好 + 当前在看的每个 category 经验一起召回，故有此多 scope 入口。

    匹配规则同 recall()：每个 scope 精确 + 前缀（'category:1' 命中 'category:1:*'），
    include_global=True 时附带 'global'。排序：时间衰减后的有效重要度降序（跨 scope 统一）。
    """
    scopes = [s for s in dict.fromkeys(scopes) if s]  # 去重保序 + 去空
    if not scopes:
        return []
    conn = _conn(db_path)
    try:
        ors: List[str] = []
        params: List[Any] = []
        for s in scopes:
            ors.append("(scope = ? OR scope LIKE ?)")
            params += [s, s + ":%"]
        if include_global:
            ors.append("scope = 'global'")
        clauses = ["(" + " OR ".join(ors) + ")"]
        if mem_type:
            clauses.append("mem_type = ?")
            params.append(mem_type)
        clauses.append("(expires_at IS NULL OR expires_at > ?)")
        params.append(_now())

        sql = (
            "SELECT * FROM agent_memory WHERE " + " AND ".join(clauses) +
            " ORDER BY importance DESC LIMIT 500"
        )
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for r in rows:
            r["_effective"] = _effective_importance(r.get("importance"), r.get("updated_at"))
        rows.sort(key=lambda r: r["_effective"], reverse=True)
        out = rows[:k]

        if bump_usage and out:
            ids = [r["memory_id"] for r in out]
            qm = ",".join("?" * len(ids))
            conn.execute(
                f"UPDATE agent_memory SET use_count=use_count+1, last_used_at=? "
                f"WHERE memory_id IN ({qm})",
                (_now(), *ids),
            )
            conn.commit()
        for r in out:
            r.pop("_effective", None)
        return out
    finally:
        conn.close()


def recall_as_prompt_multi(db_path: str, scopes: List[str], k: int = 8, **kw) -> str:
    """recall_multi 的 prompt 渲染版。空则返回 ''。"""
    mems = recall_multi(db_path, scopes, k=k, **kw)
    if not mems:
        return ""
    lines = [f"- [{m['mem_type']}] {m['content']}" for m in mems]
    return "【相关历史记忆（供参考，可能过时）】\n" + "\n".join(lines)


def list_memories(
    db_path: str, scope: Optional[str] = None, mem_type: Optional[str] = None, limit: int = 200
) -> List[Dict[str, Any]]:
    conn = _conn(db_path)
    try:
        where, params = [], []
        if scope:
            where.append("scope=?")
            params.append(scope)
        if mem_type:
            where.append("mem_type=?")
            params.append(mem_type)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        rows = conn.execute(
            f"SELECT * FROM agent_memory {where_sql} "
            f"ORDER BY importance DESC, updated_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def forget(db_path: str, memory_id: str) -> Dict[str, Any]:
    conn = _conn(db_path)
    try:
        cur = conn.execute("DELETE FROM agent_memory WHERE memory_id=?", (memory_id,))
        conn.commit()
        return {"ok": cur.rowcount > 0, "deleted": cur.rowcount}
    finally:
        conn.close()


# ════════════════════════════════════════════════════════════════
# 从反馈结果生成记忆（盘活 candidate_feedback）
# ════════════════════════════════════════════════════════════════
def reflect_from_feedback(db_path: str) -> Dict[str, Any]:
    """扫描 candidate_feedback，把每条有结论的反馈转成一条 outcome 记忆。

    幂等：用 scope='candidate:{id}' + 固定句式 dedup，重复跑不会灌爆。
    返回 {"ok": True, "written": n}
    """
    conn = _conn(db_path)
    try:
        rows = conn.execute(
            "SELECT cf.candidate_id, cf.outcome, cf.predicted_grade, cf.actual_profit_rate, "
            "       cf.actual_units_sold, pc.category_id, pc.name_cn "
            "FROM candidate_feedback cf "
            "LEFT JOIN product_candidate pc ON pc.candidate_id = cf.candidate_id "
            "WHERE cf.outcome IS NOT NULL AND cf.outcome != 'pending'"
        ).fetchall()
    finally:
        conn.close()

    written = 0
    for r in rows:
        name = r["name_cn"] or r["candidate_id"]
        parts = [f"候选「{name}」试销结果: {r['outcome']}"]
        if r["predicted_grade"]:
            parts.append(f"预测等级 {r['predicted_grade']}")
        if r["actual_profit_rate"] is not None:
            parts.append(f"实际利润率 {r['actual_profit_rate']:.1%}")
        if r["actual_units_sold"] is not None:
            parts.append(f"实际销量 {r['actual_units_sold']}")
        content = "，".join(parts) + "。"
        # 成败结论更重要
        imp = 0.8 if r["outcome"] in ("success", "fail") else 0.5

        # 写到候选维度
        res = write_memory(
            db_path, scope=f"candidate:{r['candidate_id']}", content=content,
            mem_type="outcome", importance=imp, source_run="reflect_from_feedback",
        )
        if res.get("ok") and not res.get("deduped"):
            written += 1
        # 同时写到类目维度（让同类目后续选品能看到前车之鉴）
        if r["category_id"]:
            write_memory(
                db_path, scope=f"category:{r['category_id']}", content=content,
                mem_type="outcome", importance=imp, source_run="reflect_from_feedback",
            )
    return {"ok": True, "written": written, "scanned": len(rows)}
