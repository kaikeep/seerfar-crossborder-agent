# -*- coding: utf-8 -*-
"""决策捕获 + 偏好服务 —— 激活记忆/决策层的"数据入口"。

背景：记忆层（agent_memory）+ 决策大脑（Planner）已建，但一直"有大脑没记忆"——
没有任何用户偏好/否决判断被捕获。本服务补上这个入口：

  1. record_decision()  —— 运营对单个候选拍板（reject/accept/defer + 原因），
     写进 agent_memory（候选维度 + 类目维度），并联动 product_candidate.status。
     → 以后同类目候选出现时，Planner recall 到"前车之鉴"，自动避坑。

  2. record_preference()/list_preferences() —— 把长期偏好（不做品牌货/优先轻小件/
     不喜欢 AI 科技感图）结构化进 agent_memory(global/preference)。
     → ProductSelectionAgent 选品时 recall 这些偏好注入 prompt，体现"该不该做"。

与 candidate_feedback 的区别：
  candidate_feedback = 上架后的【实际成交结果】（销量/退货/利润）
  decision           = 上架前的【选品判断】（要不要做、为什么否决）
两者都喂记忆，但语义不同。
"""
import json
from typing import Any, Dict, List, Optional

from services.common import connect as _conn, now_str as _now
from services.decision_insights import categorize_reason, snapshot_features
from services.memory_service import write_memory, list_memories, forget

# action → (中文, 落库 status, 重要度)
DECISION_ACTIONS = {
    "reject": ("否决", "REJECTED", 0.85),
    "accept": ("采纳", None, 0.6),
    "defer": ("搁置", None, 0.5),
}


# ════════════════════════════════════════════════════════════════
# 候选决策捕获
# ════════════════════════════════════════════════════════════════
def record_decision(
    db_path: str,
    candidate_id: str,
    action: str,
    reason: Optional[str] = None,
    decided_by: Optional[str] = None,
) -> Dict[str, Any]:
    """记录一条选品决策。

    - 写候选维度记忆（candidate:xxx）—— 给 LLM recall 的文本
    - reject 额外写类目维度记忆（category:xxx），让同类目后续选品避坑
    - reject → product_candidate.status=REJECTED + reason；accept → DISCOVERED 提升为 SELECTED
    - 写一条 decision_event —— 给 ML 的结构化样本（决策时特征快照 + 理由归类）

    返回 {"ok": True, "memories_written": n, "status": "...", "reason_category": "..."}
    """
    action = (action or "").lower().strip()
    if action not in DECISION_ACTIONS:
        return {"ok": False, "error": f"非法决策动作: {action}（reject/accept/defer）"}
    label, new_status, importance = DECISION_ACTIONS[action]

    # ── 第一段：所有"主库写"在一个连接里做完即提交 + 关闭，再去写记忆 ──
    # （write_memory 会另开连接；若此处仍持有未提交的写事务，非 WAL 库会死锁）
    conn = _conn(db_path)
    try:
        cand = conn.execute(
            "SELECT candidate_id, category_id, name_cn, status, extra_json FROM product_candidate "
            "WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not cand:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}

        # ML Phase 0/1：决策【前】快照特征 + 规则归类，落 decision_event
        # 必须在 status UPDATE 之前抓，才是真正的"决策时"状态。
        features = snapshot_features(conn, candidate_id)
        reason_category = categorize_reason(reason)  # 写路径只用规则，不调 LLM
        # OPE 地基：从候选 extra_json.selection 取回 slate/propensity/exploration（form_and_stamp 写的）
        sel = {}
        if cand["extra_json"]:
            try:
                sel = (json.loads(cand["extra_json"]) or {}).get("selection") or {}
            except (json.JSONDecodeError, TypeError):
                sel = {}
        conn.execute(
            "INSERT INTO decision_event "
            "(candidate_id, action, reason_raw, reason_category, features_json, "
            " category_id, decided_by, slate_id, propensity, is_exploration, policy_version, "
            " created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (candidate_id, action, reason, reason_category,
             json.dumps(features, ensure_ascii=False), cand["category_id"], decided_by,
             sel.get("slate_id"), sel.get("propensity"),
             1 if sel.get("is_exploration") else 0, sel.get("policy_version"),
             _now()),
        )

        # 联动候选状态
        status = cand["status"]
        if new_status:
            conn.execute(
                "UPDATE product_candidate SET status=?, reason=?, updated_at=? WHERE candidate_id=?",
                (new_status, (reason or label)[:1000], _now(), candidate_id),
            )
            status = new_status
        elif action == "accept" and cand["status"] == "DISCOVERED":
            conn.execute(
                "UPDATE product_candidate SET status='SELECTED', updated_at=? WHERE candidate_id=?",
                (_now(), candidate_id),
            )
            status = "SELECTED"
        conn.commit()
        category_id = cand["category_id"]
        name = cand["name_cn"] or candidate_id
    finally:
        conn.close()

    # ── 第二段：写记忆（write_memory 各自管理连接，此时主库写事务已提交释放）──
    content = f"[选品决策] {label}「{name}」" + (f"，原因：{reason}" if reason else "。")
    written = 0
    r1 = write_memory(db_path, scope=f"candidate:{candidate_id}", content=content,
                      mem_type="decision", importance=importance, source_run="decision")
    if r1.get("ok") and not r1.get("deduped"):
        written += 1
    if action == "reject" and category_id:
        cat_content = f"[避坑] 类目内「{name}」被否决" + (f"：{reason}" if reason else "。")
        r2 = write_memory(db_path, scope=f"category:{category_id}",
                          content=cat_content, mem_type="decision",
                          importance=importance, source_run="decision")
        if r2.get("ok") and not r2.get("deduped"):
            written += 1

    return {"ok": True, "action": action, "memories_written": written,
            "status": status, "reason_category": reason_category}


def list_decisions(db_path: str, candidate_id: str) -> List[Dict[str, Any]]:
    """某候选的决策历史（取候选维度的 decision 记忆）。"""
    return list_memories(db_path, scope=f"candidate:{candidate_id}", mem_type="decision")


# ════════════════════════════════════════════════════════════════
# 长期偏好
# ════════════════════════════════════════════════════════════════
def record_preference(db_path: str, content: str, importance: float = 0.9) -> Dict[str, Any]:
    """写一条长期偏好（global/preference）。偏好默认高重要度，确保选品时优先被 recall。"""
    if not content or not content.strip():
        return {"ok": False, "error": "偏好内容不能为空"}
    return write_memory(db_path, scope="global", content=content.strip(),
                        mem_type="preference", importance=importance, source_run="preference")


def list_preferences(db_path: str) -> List[Dict[str, Any]]:
    return list_memories(db_path, scope="global", mem_type="preference")


def remove_preference(db_path: str, memory_id: str) -> Dict[str, Any]:
    return forget(db_path, memory_id)
