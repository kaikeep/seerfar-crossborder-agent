# -*- coding: utf-8 -*-
"""
EcommerceOperatingAgent — 外贸电商运营总控（阶段四）

定位：不是聊天 Agent，是工作流编排器
职责：根据 product_candidate.status 决定下一步动作，
     调用对应的子 Agent / 服务，更新状态

状态机（简化版）：

  DISCOVERED  —— 刚被发现，等待分析
       │
       ▼
  SELECTED    —— 通过选品决策，进入找货源
       │
       ▼
  SOURCING    —— 正在 ReAct 找货源
       │
       ▼
  SOURCE_FOUND —— 已找到候选供应商
       │
       ▼
  PROFIT_CHECKING
       │
       ▼
  PROFIT_PASS / PROFIT_FAIL
       │
       ▼
  LISTING_PREPARING —— 正在生成上架资料
       │
       ▼
  READY_FOR_REVIEW —— 等人工确认
"""
import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .sourcing_react import SourcingReActAgent
from .listing_agent import ListingAgent


# ──────────────────────────────────────────────
# 状态机定义
# ──────────────────────────────────────────────
STATE_TRANSITIONS: Dict[str, str] = {
    "DISCOVERED":        "SOURCING",
    "SELECTED":          "SOURCING",
    "SOURCING":          "SOURCE_FOUND",
    "SOURCE_FOUND":      "PROFIT_CHECKING",
    "PROFIT_CHECKING":   "PROFIT_PASS",      # 实际由 calculator 决定 PASS/FAIL
    "PROFIT_PASS":       "LISTING_PREPARING",
    "LISTING_PREPARING": "READY_FOR_REVIEW",
}

# 终态：不能再继续推进
TERMINAL_STATES = {
    "READY_FOR_REVIEW", "REJECTED", "PROFIT_FAIL", "LISTED", "MONITORING",
}


class EcommerceOperatingAgent:
    """编排器。"""

    def __init__(self, db_path: str, progress_cb=None):
        """
        progress_cb: 可选回调函数 (step_name: str, pct: int) → None
                     用于异步任务上报进度到 orchestrator_job 表
        """
        self.db_path = db_path
        self.progress_cb = progress_cb

    def _report(self, step_name: str, pct: int):
        if self.progress_cb:
            try:
                self.progress_cb(step_name, pct)
            except Exception as e:
                print(f"[Orchestrator] progress_cb 异常: {e}")

    # ──────────────────────────────────────────────
    # 状态读写
    # ──────────────────────────────────────────────
    def get_candidate(self, candidate_id: str) -> Optional[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM product_candidate WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _update_status(
        self,
        candidate_id: str,
        new_status: str,
        reason: Optional[str] = None,
        extra_patch: Optional[Dict[str, Any]] = None,
    ):
        conn = sqlite3.connect(self.db_path)
        try:
            existing = conn.execute(
                "SELECT extra_json FROM product_candidate WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            merged = {}
            if existing and existing[0]:
                try:
                    merged = json.loads(existing[0])
                except json.JSONDecodeError:
                    merged = {}
            if extra_patch:
                merged.update(extra_patch)

            conn.execute(
                """
                UPDATE product_candidate
                SET status=?, current_stage=?, reason=?, extra_json=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE candidate_id=?
                """,
                (
                    new_status,
                    self._stage_for_status(new_status),
                    reason or "",
                    json.dumps(merged, ensure_ascii=False, default=str),
                    candidate_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _stage_for_status(status: str) -> str:
        mapping = {
            "DISCOVERED": "selection", "SELECTED": "selection", "REJECTED": "selection",
            "SOURCING": "sourcing", "SOURCE_FOUND": "sourcing",
            "PROFIT_CHECKING": "profit", "PROFIT_PASS": "profit", "PROFIT_FAIL": "profit",
            "LISTING_PREPARING": "listing", "READY_FOR_REVIEW": "listing",
            "LISTED": "launched", "MONITORING": "launched",
        }
        return mapping.get(status, "unknown")

    # ──────────────────────────────────────────────
    # advance：推进一个状态
    # ──────────────────────────────────────────────
    def advance(
        self,
        candidate_id: str,
        target_price_rub: float = 1290.0,
    ) -> Dict[str, Any]:
        """从当前状态推进一步。"""
        cand = self.get_candidate(candidate_id)
        if not cand:
            return {"status": "error", "error": f"候选不存在: {candidate_id}"}

        current = cand["status"]
        if current in TERMINAL_STATES:
            return {
                "status": "noop",
                "message": f"候选已处于终态 {current}",
                "candidate": cand,
            }

        # 找下一状态
        next_state = STATE_TRANSITIONS.get(current)
        if not next_state:
            return {
                "status": "error",
                "error": f"未定义从 {current} 的转移",
            }

        # 调用对应 handler
        handler = self._handler_for_transition(current, next_state)
        result = handler(cand, target_price_rub=target_price_rub)

        return {
            "status": "advanced",
            "from_state": current,
            "to_state": result.get("final_state", next_state),
            "candidate_id": candidate_id,
            "result": result,
        }

    # ──────────────────────────────────────────────
    # run_full：连续推进直到终态
    # ──────────────────────────────────────────────
    def run_full(
        self,
        candidate_id: str,
        target_price_rub: float = 1290.0,
        max_steps: int = 10,
    ) -> Dict[str, Any]:
        """连续 advance 直到候选进入终态、状态停滞或达到 max_steps。"""
        history: List[Dict[str, Any]] = []
        prev_status: Optional[str] = None
        stuck_count = 0
        for i in range(max_steps):
            step_result = self.advance(candidate_id, target_price_rub=target_price_rub)
            history.append({"step": i + 1, **step_result})
            if step_result["status"] in ("noop", "error"):
                break
            cand = self.get_candidate(candidate_id)
            if not cand:
                break
            # 到达终态
            if cand["status"] in TERMINAL_STATES:
                break
            # 状态停滞检测（连续 2 次状态没变，说明 handler 卡住了，避免空转）
            if cand["status"] == prev_status:
                stuck_count += 1
                if stuck_count >= 1:  # 第二次原地踏步就停
                    history.append({
                        "step": i + 2,
                        "status": "stuck",
                        "message": f"状态停留在 {cand['status']}，停止推进。可手动重试该步。",
                    })
                    break
            else:
                stuck_count = 0
            prev_status = cand["status"]
        return {
            "candidate_id": candidate_id,
            "steps_taken": len(history),
            "history": history,
            "final_candidate": self.get_candidate(candidate_id),
        }

    # ──────────────────────────────────────────────
    # 各转移的 handler
    # ──────────────────────────────────────────────
    def _handler_for_transition(self, current: str, next_state: str):
        if next_state == "SOURCING":
            return self._handle_to_sourcing
        if next_state == "SOURCE_FOUND":
            return self._handle_finalize_sourcing
        if next_state == "PROFIT_CHECKING":
            return self._handle_profit_check
        if next_state == "LISTING_PREPARING":
            return self._handle_to_listing
        if next_state == "READY_FOR_REVIEW":
            return self._handle_finalize_listing
        # 默认：简单状态推进
        return lambda c, **kw: {"final_state": next_state, "note": "passthrough"}

    # ── DISCOVERED/SELECTED → SOURCING：触发 SourcingReActAgent
    def _handle_to_sourcing(self, cand: Dict[str, Any], target_price_rub: float = 1290.0):
        # 标记为 SOURCING
        self._update_status(cand["candidate_id"], "SOURCING", reason="开始找货源")
        self._report("ReAct 找货源（2-4 分钟）", 20)

        agent = SourcingReActAgent(db_path=self.db_path)
        result = agent.run_react({
            "candidate_id": cand["candidate_id"],
            "platform": cand["platform"],
            "product_name_cn": cand["name_cn"] or "",
            "product_name_ru": cand["name_ru"] or "",
            "target_category": "",
            "target_price_rub": target_price_rub,
        })

        if result["status"] == "success":
            self._update_status(
                cand["candidate_id"],
                "SOURCE_FOUND",
                reason=f"找货源成功，task={result['task_id']}",
                extra_patch={"sourcing_task_id": result["task_id"]},
            )
            return {"final_state": "SOURCE_FOUND", "sourcing_result": result}
        else:
            self._update_status(
                cand["candidate_id"],
                "REJECTED",
                reason=f"找货源失败: {result.get('error')}",
            )
            return {"final_state": "REJECTED", "sourcing_result": result}

    # ── SOURCING → SOURCE_FOUND：理论上 _handle_to_sourcing 已经设了 SOURCE_FOUND，
    #    这里如果走到，说明 SourcingReActAgent 之前没正常结束
    def _handle_finalize_sourcing(self, cand: Dict[str, Any], **kw):
        # 检查有没有真实供应商落库
        conn = sqlite3.connect(self.db_path)
        try:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM supplier_candidate WHERE candidate_id=? OR task_id IN "
                "(SELECT task_id FROM sourcing_task WHERE candidate_id=?)",
                (cand["candidate_id"], cand["candidate_id"]),
            ).fetchone()[0]
        finally:
            conn.close()

        if cnt > 0:
            self._update_status(cand["candidate_id"], "SOURCE_FOUND",
                                reason=f"找到 {cnt} 个候选供应商")
            return {"final_state": "SOURCE_FOUND", "supplier_count": cnt}
        else:
            self._update_status(cand["candidate_id"], "REJECTED",
                                reason="未找到任何供应商")
            return {"final_state": "REJECTED"}

    # ── SOURCE_FOUND → PROFIT_CHECKING/PASS/FAIL
    # 自动重试：若 PROFIT_FAIL，尝试用 +30% 和 +60% 售价再算
    PROFIT_MIN_RATE = 0.15
    PROFIT_RETRY_MULTIPLIERS = [1.30, 1.60]   # 第 1/2 次重试售价倍数

    def _handle_profit_check(self, cand: Dict[str, Any], target_price_rub: float = 1290.0):
        from services.profit_calculator import ProfitCalculator

        self._update_status(cand["candidate_id"], "PROFIT_CHECKING")
        self._report("计算利润", 60)

        # 拿首选供应商
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM supplier_candidate "
                "WHERE candidate_id=? OR task_id IN "
                "  (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
                "ORDER BY rank_no, final_score DESC LIMIT 1",
                (cand["candidate_id"], cand["candidate_id"]),
            ).fetchone()
        finally:
            conn.close()

        if not row:
            self._update_status(cand["candidate_id"], "PROFIT_FAIL",
                                reason="无候选供应商可算利润")
            return {"final_state": "PROFIT_FAIL"}

        weight_g = self._lookup_weight_g(cand["candidate_id"], row)
        purchase = row["purchase_price_cny"] or 0
        # 按候选所属平台用对应费率（OZON 15% 佣金 / WB 19% 佣金 + 12% 退货）
        platform = cand.get("platform") or "OZON"

        # 阶段五（5-28）：模式建议 — 跨境 / 本土
        sourcing_mode = self._advise_and_save_mode(cand, row, weight_g)

        calc = ProfitCalculator(platform=platform, mode=sourcing_mode)

        # 自动重试循环：原价 → +30% → +60%
        attempts = []
        prices_to_try = [target_price_rub] + [
            target_price_rub * m for m in self.PROFIT_RETRY_MULTIPLIERS
        ]

        for i, try_price in enumerate(prices_to_try):
            result = calc.calculate(
                purchase_price_cny=purchase,
                sell_price_rub=try_price,
                weight_g=weight_g,
            ).to_dict()
            attempt_info = {
                "attempt": i + 1,
                "sell_price_rub": round(try_price, 0),
                "profit_rate": result["profit_rate"],
                "profit_cny": result["profit_cny"],
                "verdict": result["verdict"],
            }
            attempts.append(attempt_info)

            if result["profit_rate"] >= self.PROFIT_MIN_RATE:
                # 成功
                retry_note = ""
                if i > 0:
                    retry_note = f"（自动重试 {i} 次，售价从 {target_price_rub}₽ 调到 {try_price:.0f}₽）"
                self._update_status(
                    cand["candidate_id"], "PROFIT_PASS",
                    reason=f"毛利率 {result['profit_rate']*100:.1f}%{retry_note}",
                    extra_patch={
                        "profit_result": result,
                        "profit_attempts": attempts,
                        "profit_final_price_rub": try_price,
                    },
                )
                self._report(f"利润通过 (毛利 {result['profit_rate']*100:.0f}%, 售价 {try_price:.0f}₽)", 70)
                return {"final_state": "PROFIT_PASS", "profit": result, "attempts": attempts}

        # 所有重试都失败
        last_result = attempts[-1]
        self._update_status(
            cand["candidate_id"], "PROFIT_FAIL",
            reason=(f"毛利率 {last_result['profit_rate']*100:.1f}% 仍低于 {self.PROFIT_MIN_RATE*100:.0f}%"
                    f"（已尝试售价 {target_price_rub}₽ → {prices_to_try[-1]:.0f}₽）"),
            extra_patch={
                "profit_result": result,
                "profit_attempts": attempts,
            },
        )
        return {"final_state": "PROFIT_FAIL", "profit": result, "attempts": attempts}

    # ── PROFIT_PASS → LISTING_PREPARING：触发 ListingAgent
    def _handle_to_listing(self, cand: Dict[str, Any], target_price_rub: float = 1290.0):
        self._update_status(cand["candidate_id"], "LISTING_PREPARING")
        self._report("生成俄语 listing（30-60 秒）", 80)

        # 如果利润检查阶段调整过售价（重试成功），使用调整后的价格生成 listing
        # 注意：必须从 DB 重读，因为 cand 是 advance 开头的快照
        effective_price = target_price_rub
        fresh = self.get_candidate(cand["candidate_id"])
        if fresh and fresh.get("extra_json"):
            try:
                extra = json.loads(fresh["extra_json"])
                if extra.get("profit_final_price_rub"):
                    effective_price = float(extra["profit_final_price_rub"])
            except Exception:
                pass

        agent = ListingAgent(db_path=self.db_path)
        listing = agent.generate(
            candidate_id=cand["candidate_id"],
            price_range_rub=f"{int(effective_price*0.8)}-{int(effective_price*1.2)} RUB",
        )

        # 把 listing 内置重试的 attempts 也存进 extra（用于诊断）
        listing_attempts = listing.get("attempts", [])

        if listing.get("status") == "success":
            retry_note = ""
            if len(listing_attempts) > 1:
                # 重试成功
                success_attempt = listing_attempts[-1]
                retry_note = f"（重试 {success_attempt['attempt']-1} 次后成功，temp={success_attempt['temperature']}）"
            self._update_status(
                cand["candidate_id"], "READY_FOR_REVIEW",
                reason=f"上架资料已生成{retry_note}",
                extra_patch={
                    "listing": listing.get("data"),
                    "listing_attempts": listing_attempts,
                },
            )
            return {"final_state": "READY_FOR_REVIEW", "listing": listing}
        else:
            # listing 失败：保留 LISTING_PREPARING 状态，记录错误，方便重试
            err_msg = listing.get("error", "未知错误")[:200]
            self._update_status(
                cand["candidate_id"], "LISTING_PREPARING",
                reason=f"listing 生成失败 (已内置重试 {len(listing_attempts)} 次): {err_msg}",
                extra_patch={
                    "listing_error": err_msg,
                    "listing_attempts": listing_attempts,
                },
            )
            return {"final_state": "LISTING_PREPARING", "listing_error": listing}

    def _handle_finalize_listing(self, cand: Dict[str, Any], **kw):
        """LISTING_PREPARING → READY_FOR_REVIEW 兜底兜。
        仅在 extra_json.listing 真有内容时才推进，否则保持 LISTING_PREPARING。
        """
        import json as _json
        extra = {}
        if cand.get("extra_json"):
            try:
                extra = _json.loads(cand["extra_json"])
            except Exception:
                pass
        if extra.get("listing"):
            self._update_status(cand["candidate_id"], "READY_FOR_REVIEW",
                                reason="上架资料已生成")
            # 触发候选就绪通知
            try:
                from services.notifier import notify_candidate_ready
                profit = extra.get("profit_result") or {}
                listing = extra.get("listing") or {}
                notify_candidate_ready(
                    candidate_id=cand["candidate_id"],
                    name_cn=cand.get("name_cn", "?"),
                    profit_rate=float(profit.get("profit_rate") or 0),
                    listing_title=listing.get("title_ru", ""),
                    sell_price_rub=float(profit.get("sell_price_rub") or 0),
                )
            except Exception:
                pass
            return {"final_state": "READY_FOR_REVIEW"}
        else:
            # 没有真实 listing 数据，不能伪装完成
            return {
                "final_state": "LISTING_PREPARING",
                "note": "listing 未生成，状态保持。可通过 /api/agents/listing 单独重试",
            }

    # ──────────────────────────────────────────────
    # 工具：模式建议 — 跨境 / 本土（阶段五 5-28）
    # ──────────────────────────────────────────────
    def _advise_and_save_mode(self, cand: Dict[str, Any], supplier_row, weight_g: float) -> str:
        """
        在 profit_check 之前调一次 mode_advisor，把建议存进 product_candidate.sourcing_mode。
        返回 mode 字符串供 ProfitCalculator 使用。
        """
        from services.mode_advisor import advise, ModeInput

        # 从 category_daily 拿市场信号（退货率 / 增长 / 评论 等）
        category_id = cand.get("category_id")
        cat_metrics = None
        if category_id:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                cat_metrics = conn.execute(
                    "SELECT revenue_growth_rate, return_rate, avg_price "
                    "FROM category_daily "
                    "WHERE platform=? AND category_id=? "
                    "ORDER BY snapshot_date DESC LIMIT 1",
                    (cand.get("platform") or "OZON", category_id),
                ).fetchone()
            finally:
                conn.close()

        grade = None
        opp = cand.get("opportunity_score")
        if opp is not None:
            # 与 category_scorer 共用同一套 5 级分级 (A+/A/B/C/D),
            # 避免同一 opportunity_score 在不同模块被打成不同字母
            from services.category_scorer import score_level
            grade = score_level(opp)

        # category_daily 的 rate 字段是 0-1 小数；mode_advisor 用百分点
        rev_growth = (cat_metrics["revenue_growth_rate"] * 100) if cat_metrics and cat_metrics["revenue_growth_rate"] is not None else None
        return_rate = (cat_metrics["return_rate"] * 100) if cat_metrics and cat_metrics["return_rate"] is not None else None

        advice = advise(ModeInput(
            weight_g=weight_g,
            grade=grade,
            revenue_growth=rev_growth,
            return_rate=return_rate,
        ))

        # 写回 candidate
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE product_candidate "
                "SET sourcing_mode=?, mode_reason=?, mode_confidence=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE candidate_id=?",
                (advice.mode, advice.reason, advice.confidence, cand["candidate_id"]),
            )
            conn.commit()
        finally:
            conn.close()

        return advice.mode

    # ──────────────────────────────────────────────
    # 工具：weight_g 多级回退查询
    # ──────────────────────────────────────────────
    def _lookup_weight_g(self, candidate_id: str, supplier_row) -> float:
        """按 raw_json → sourcing_tool_call → 默认 300g 顺序找重量。"""
        # 1) raw_json
        if supplier_row["raw_json"]:
            try:
                raw = json.loads(supplier_row["raw_json"])
                w = raw.get("weight_g")
                if w and float(w) > 0:
                    return float(w)
            except Exception:
                pass

        # 2) 翻 sourcing_tool_call 找 parse_1688_product_detail 的 observation
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT observation FROM sourcing_tool_call "
                "WHERE task_id IN (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
                "  AND action_name='parse_1688_product_detail' "
                "  AND status='success' "
                "ORDER BY id DESC",
                (candidate_id,),
            ).fetchall()
        finally:
            conn.close()

        sup_name = supplier_row["supplier_name"] or ""
        prod_title = supplier_row["product_title"] or ""

        # 优先找匹配供应商或商品名的 detail
        for (obs,) in rows:
            if not obs:
                continue
            try:
                d = json.loads(obs)
            except Exception:
                continue
            d_sup = (d.get("supplier") or {}).get("name", "")
            d_title = d.get("title", "")
            if d_sup and (d_sup == sup_name or sup_name in d_sup or d_sup in sup_name):
                w = d.get("weight_g")
                if w and float(w) > 0:
                    return float(w)
            if d_title and (d_title == prod_title or prod_title in d_title or d_title in prod_title):
                w = d.get("weight_g")
                if w and float(w) > 0:
                    return float(w)

        # 实在找不到，用第一个 detail 的 weight（同任务里通常品类一致）
        for (obs,) in rows:
            if not obs:
                continue
            try:
                d = json.loads(obs)
                w = d.get("weight_g")
                if w and float(w) > 0:
                    return float(w)
            except Exception:
                continue

        # 3) 默认
        return 300.0
