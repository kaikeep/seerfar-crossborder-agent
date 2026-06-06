# -*- coding: utf-8 -*-
"""OpenClaw 交互入口 Gateway —— 实现"方向盘"：人在回路 / 推送候选 / 唤醒任务。

定位（与 openclaw_gateway.py 的执行器模型相反）：
  OpenClaw 是【交互入口/操作台】，不是可靠生产调度器，也不直接写业务状态。
  它只通过这一层薄 Gateway：
    - 唤醒任务   → dispatch_command(run_daily_pipeline / publish_to_ozon ...)
    - 推送候选   → today_report() / candidate_card() 拉取 + notifier 推送
    - 人在回路   → dispatch_command(accept_candidate / reject_candidate) → record_decision

FastAPI 仍是唯一业务状态源（命令最终落到现有 services）。外部系统（OpenClaw / Coze）
只认这层，不直接调内部几十个接口。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from services.common import connect
# 状态分桶/动作统一引用单一真源（此前这里另定义了一份 _BUCKETS，已收掉）
from services.candidate_status import BUCKETS as _BUCKETS, bucket_of as _bucket_of, actions_for


# ════════════════════════════════════════════════════════════════
# 推送候选：今日报告 + 候选卡
# ════════════════════════════════════════════════════════════════
def today_report(db_path: str, platform: str = "OZON") -> Dict[str, Any]:
    """回答"今天数据新不新 / 有哪些候选要处理 / 下一步做什么"。供 OpenClaw 推送。"""
    conn = connect(db_path)
    try:
        latest = conn.execute(
            "SELECT MAX(snapshot_date) FROM category_daily WHERE platform=?", (platform,)
        ).fetchone()[0]
        data_fresh = bool(latest) and str(latest) == date.today().isoformat()

        counts = {b: 0 for b in _BUCKETS}
        rows = conn.execute(
            "SELECT status, COUNT(*) n FROM product_candidate WHERE platform=? GROUP BY status",
            (platform,),
        ).fetchall()
        for r in rows:
            counts[_bucket_of(r["status"])] = counts.get(_bucket_of(r["status"]), 0) + r["n"]

        # 待人工处理的候选（READY_FOR_REVIEW）
        review_rows = conn.execute(
            "SELECT candidate_id, name_cn, name_ru FROM product_candidate "
            "WHERE platform=? AND status='READY_FOR_REVIEW' ORDER BY updated_at DESC LIMIT 10",
            (platform,),
        ).fetchall()
    finally:
        conn.close()

    next_actions = [
        {"type": "review_candidate", "candidate_id": r["candidate_id"],
         "title": (r["name_ru"] or r["name_cn"] or r["candidate_id"])[:80],
         "hint": "审核后可 accept/reject 或上架"}
        for r in review_rows
    ]
    summary = (
        f"数据{'已更新' if data_fresh else '未更新(今日)'}；"
        f"待找货 {counts['new']}，进行中 {counts['sourcing'] + counts['in_progress']}，"
        f"待审核 {counts['waiting_review']}，已上架 {counts['published']}，失败 {counts['failed']}。"
    )
    return {
        "summary": summary,
        "data_fresh": data_fresh,
        "latest_snapshot": latest,
        "candidates": counts,
        "next_actions": next_actions,
    }


def candidate_card(db_path: str, candidate_id: str) -> Dict[str, Any]:
    """单候选紧凑卡片，供 OpenClaw 推送 + 人工决策。"""
    import json
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT candidate_id, name_cn, name_ru, status, opportunity_score, "
            "sourcing_mode, mode_reason, extra_json FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}
        sup_n = conn.execute(
            "SELECT COUNT(*) FROM supplier_candidate WHERE candidate_id=? OR task_id IN "
            "(SELECT task_id FROM sourcing_task WHERE candidate_id=?)",
            (candidate_id, candidate_id),
        ).fetchone()[0]
    finally:
        conn.close()

    extra = {}
    if row["extra_json"]:
        try:
            extra = json.loads(row["extra_json"])
        except (json.JSONDecodeError, TypeError):
            extra = {}
    profit = extra.get("profit_result") or {}
    listing = extra.get("listing") or {}
    status = row["status"]
    actions = actions_for(status)   # 按状态给可用动作（真源在 candidate_status）

    return {
        "ok": True,
        "candidate_id": candidate_id,
        "title": (row["name_ru"] or row["name_cn"] or candidate_id)[:120],
        "name_cn": row["name_cn"],
        "status": status,
        "bucket": _bucket_of(status),
        "opportunity_score": row["opportunity_score"],
        "profit_rate": profit.get("profit_rate"),
        "sourcing_mode": row["sourcing_mode"],
        "suppliers_count": sup_n,
        "listing_title": listing.get("title_ru", ""),
        "recommendation": row["mode_reason"] or "",
        "actions": actions,
    }


def _card_to_md(card: Dict[str, Any]) -> str:
    if not card.get("ok"):
        return card.get("error", "候选不存在")
    pr = card.get("profit_rate")
    return (
        f"**{card['title']}**\n"
        f"状态: `{card['status']}` · 机会分: {card.get('opportunity_score') or '-'} · "
        f"毛利: {f'{pr*100:.0f}%' if pr else '-'} · 货源: {card['suppliers_count']}\n"
        f"ID: `{card['candidate_id']}`\n"
        f"可操作: {', '.join(card.get('actions') or [])}"
    )


# ════════════════════════════════════════════════════════════════
# 唤醒任务 / 人在回路：统一命令
# ════════════════════════════════════════════════════════════════
def dispatch_command(
    db_path: str,
    command: str,
    candidate_id: Optional[str] = None,
    params: Optional[Dict[str, Any]] = None,
    actor: str = "openclaw",
) -> Dict[str, Any]:
    """统一命令入口。OpenClaw/Coze 只调这一个，不碰内部几十个接口。"""
    params = params or {}
    cmd = (command or "").strip()

    # ── 推送候选（读） ──
    if cmd in ("get_today", "get_today_report"):
        return {"ok": True, "command": cmd, "result": today_report(db_path, params.get("platform", "OZON"))}

    if cmd == "get_card":
        if not candidate_id:
            return {"ok": False, "error": "get_card 需要 candidate_id"}
        return {"ok": True, "command": cmd, "result": candidate_card(db_path, candidate_id)}

    if cmd in ("push_today", "push_card"):
        from services import notifier
        if cmd == "push_today":
            rep = today_report(db_path, params.get("platform", "OZON"))
            acts = "\n".join(f"- 审核 `{a['candidate_id']}` {a['title']}" for a in rep["next_actions"][:5])
            body = rep["summary"] + ("\n\n**待审核：**\n" + acts if acts else "")
            sent = notifier.notify("[Seerfar] 今日候选", body)
        else:
            if not candidate_id:
                return {"ok": False, "error": "push_card 需要 candidate_id"}
            sent = notifier.notify("[Seerfar] 候选卡", _card_to_md(candidate_card(db_path, candidate_id)))
        return {"ok": True, "command": cmd, "pushed": sent}

    # ── 人在回路（写决策） ──
    if cmd in ("accept_candidate", "reject_candidate"):
        if not candidate_id:
            return {"ok": False, "error": f"{cmd} 需要 candidate_id"}
        from services import decision_service as D
        action = "accept" if cmd == "accept_candidate" else "reject"
        r = D.record_decision(db_path, candidate_id, action,
                              reason=params.get("reason"), decided_by=actor)
        return {"ok": r.get("ok", False), "command": cmd, "result": r}

    if cmd == "record_preference":
        content = params.get("content")
        if not content:
            return {"ok": False, "error": "record_preference 需要 params.content"}
        from services import decision_service as D
        return {"ok": True, "command": cmd, "result": D.record_preference(db_path, content)}

    # ── 唤醒任务 ──
    if cmd == "run_daily_pipeline":
        from services.daily_pipeline import DailyPipeline
        pipe = DailyPipeline(db_path, platform=params.get("platform", "OZON"))
        res = pipe.run(
            do_import=params.get("do_import", True),
            do_score=params.get("do_score", True),
            do_selection=params.get("do_selection", False),   # 默认不跑 LLM 选品（省钱）
            do_orchestrate=params.get("do_orchestrate", False),
            triggered_by=f"gateway:{actor}",
        )
        return {"ok": True, "command": cmd, "result": res}

    if cmd == "publish_to_ozon":
        if not candidate_id:
            return {"ok": False, "error": "publish_to_ozon 需要 candidate_id"}
        cat = params.get("description_category_id")
        typ = params.get("type_id")
        if not (cat and typ):
            return {"ok": False, "error": "publish_to_ozon 需要 params.description_category_id + type_id"}
        from services import ozon_publisher as P
        prep = P.prepare_publish(db_path, candidate_id, description_category_id=int(cat),
                                 type_id=int(typ), attr_values=params.get("attr_values"),
                                 price_cny=params.get("price_cny"),
                                 target_margin=params.get("target_margin", 0.30))
        if not prep.get("ok"):
            return {"ok": False, "command": cmd, "result": prep}
        if not params.get("confirm"):     # 默认只备料预览，confirm=True 才真提交（人在回路）
            return {"ok": True, "command": cmd, "preview_only": True, "result": prep}
        ov = dict(prep["overrides"])
        for k in ("weight_g", "depth", "width", "height"):
            if params.get(k):
                ov[k] = params[k]
        pub = P.publish_candidate(db_path, candidate_id, overrides=ov)
        return {"ok": pub.get("ok", False), "command": cmd, "result": pub, "prepared": prep["pricing"]}

    return {
        "ok": False,
        "error": f"未知命令: {cmd}",
        "supported": ["get_today", "get_card", "push_today", "push_card",
                      "accept_candidate", "reject_candidate", "record_preference",
                      "run_daily_pipeline", "publish_to_ozon"],
    }
