# -*- coding: utf-8 -*-
"""
ProductSelectionAgent — 选品决策 Agent（阶段二）

定位：固定工作流 + LLM 解释，不是 ReAct
职责：从已有的类目/关键词/评分数据中筛选出候选商品池

执行流程：
  1. 按筛选条件从 DB 读取候选类目（category_tree + category_daily + analysis_category_score）
  2. 排序、聚合
  3. 构造 LLM 上下文（精简后的 Top-N 类目摘要）
  4. LLM 给出推荐 + 理由
  5. 写入 product_candidate 表（DISCOVERED 状态）
"""
import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from .base_agent import BaseAgent


class ProductSelectionAgent(BaseAgent):
    REPORT_TYPE = "product_selection"
    TEMPERATURE = 0.3
    # 选品时 recall 长期偏好（不做品牌货/优先轻小件…）注入 prompt，体现"该不该做"
    USE_MEMORY = True
    # 多类目批量判断，召回的是 global 偏好 + 多个候选类目经验，故比单候选 agent 多给点额度
    MEMORY_RECALL_K = 8
    # recall 时最多带几个候选类目的经验进 prompt（候选已按机会分降序，取头部即可，防 prompt 爆炸）
    RECALL_TOP_CATEGORIES = 12

    def _memory_scope(self, context: Dict[str, Any]) -> str:
        # 选品主 scope 是全局偏好；类目维度的"前车之鉴"由下面 _recall_block 额外召回
        return "global"

    def _recall_block(self, context: Dict[str, Any]) -> str:
        """选品是多类目批量判断：global 全局偏好 + 当前在看的各 category 经验一起召回。

        修复 scope 断点——单 scope recall('global') 永远拉不到写在 'category:xxx' 的
        反馈/反思经验（reflect_from_feedback 把前车之鉴写在类目维度），导致类目经验
        影响不到批量选品。这里按当前候选类目拼出多 scope 一次性召回。
        """
        scopes = ["global"]
        for c in (context.get("candidates") or [])[: self.RECALL_TOP_CATEGORIES]:
            cid = c.get("category_id")
            if cid:
                scopes.append(f"category:{cid}")
        try:
            from services.memory_service import recall_as_prompt_multi
        except ImportError:
            from ..services.memory_service import recall_as_prompt_multi  # 包内 fallback
        return recall_as_prompt_multi(self.db_path, scopes, k=self.MEMORY_RECALL_K)

    def _reflect(self, context: Dict[str, Any], output: Dict[str, Any]) -> None:
        # 选品产出是候选列表，不往记忆里写（决策由 decision_service 显式捕获）
        return

    # ──────────────────────────────────────────────
    # System prompt — 角色 + 硬性规则
    # ──────────────────────────────────────────────
    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        return (
            f"你是一名俄罗斯 {prof.display_name} 跨境电商资深选品官。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            "【硬性规则】\n"
            "1. 你只能从用户提供的候选类目里筛选，不允许编造新的类目或商品方向。\n"
            "2. 你的判断必须引用数据字段（如：「revenue_growth_rate=0.35，增长明显」）。\n"
            "3. 数据不足的类目，opportunity_level 必须标 \"数据不足\"，不要拍脑袋。\n"
            "4. 跨境占比 < 0.2 的类目要谨慎推荐。\n"
            "5. 退货率 > 0.35 的类目要标记风险。\n"
            "6. 输出必须是合法 JSON，不要 markdown 包裹。\n"
            "7. 中文输出，语气直接。"
        )

    # ──────────────────────────────────────────────
    # User prompt — 候选数据 + 输出 schema
    # ──────────────────────────────────────────────
    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        candidates = ctx.get("candidates", [])
        criteria = ctx.get("criteria", {})
        limit_pick = ctx.get("limit_pick", 5)

        lines = ["【用户筛选条件】"]
        for k, v in criteria.items():
            lines.append(f"- {k}: {v}")

        lines.append(f"\n【候选类目数据】共 {len(candidates)} 个，按机会分降序")
        for i, c in enumerate(candidates[:30], 1):  # 最多塞 30 个进 prompt
            lines.append(
                f"\n{i}. [{c.get('category_id')}] {c.get('cn_title')} "
                f"(L{c.get('level')}, 路径: {c.get('path_cn', '')})"
            )
            if c.get("opportunity_score") is not None:
                lines.append(f"   - 机会分: {c['opportunity_score']}  风险分: {c.get('risk_score', 'N/A')}")
            if c.get("revenue") is not None:
                lines.append(
                    f"   - 销售额: {c['revenue']}, 增长率: {c.get('revenue_growth_rate', 'N/A')}, "
                    f"跨境份额: {c.get('cross_border_share', 'N/A')}, "
                    f"退货率: {c.get('return_rate', 'N/A')}"
                )
            if c.get("rival_count") is not None:
                lines.append(
                    f"   - 竞对数: {c['rival_count']}, 品牌数: {c.get('brand_count', 'N/A')}, "
                    f"平均价: {c.get('avg_price', 'N/A')}₽"
                )
            if c.get("cross_border_sellable") is not None:
                lines.append(f"   - 跨境可售: {'是' if c['cross_border_sellable'] else '否'}")

        lines.append(
            f"\n\n请从上述候选里挑出最值得做的 {limit_pick} 个，"
            "严格按以下 JSON 输出（不要 markdown 包裹）：\n\n"
            "{\n"
            '  "summary": "整体判断（1-2 句）",\n'
            '  "picks": [\n'
            "    {\n"
            '      "category_id": "...",\n'
            '      "cn_title": "...",\n'
            '      "opportunity_level": "A+/A/B/C/D/数据不足",\n'
            '      "score": 0-100,\n'
            '      "reason": "为什么推荐（必须引用数据字段）",\n'
            '      "risk_points": ["..."],\n'
            '      "suggested_actions": ["进入1688找货源", "查看Top100竞品", ...]\n'
            "    }\n"
            "  ],\n"
            '  "rejected": [{"category_id": "...", "why": "..."}]\n'
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务入口：根据筛选条件自动查 DB + 跑 LLM + 写入候选池
    # ──────────────────────────────────────────────
    def select(
        self,
        platform: str = "OZON",
        snapshot_date: Optional[str] = None,
        level: int = 3,
        min_revenue: Optional[float] = None,
        min_growth_rate: Optional[float] = None,
        max_return_rate: Optional[float] = None,
        min_cross_border_share: Optional[float] = None,
        only_cross_border: bool = True,
        limit_candidates: int = 30,
        limit_pick: int = 5,
        write_to_pool: bool = True,
        pool_size: int = 0,
    ) -> Dict[str, Any]:
        """主入口。

        pool_size>0 时，额外把"未入选"的打分候选存为 DISCOVERED 观测池（破幸存者偏差的
        执行面）：① 给 ε-greedy 探索一个 >k 的池子制造 overlap；② 低分候选将来也能被
        展示/拿反馈。默认 0 → 行为与从前完全一致。
        """
        # 1) 查候选
        candidates = self._query_candidates(
            platform=platform,
            snapshot_date=snapshot_date,
            level=level,
            min_revenue=min_revenue,
            min_growth_rate=min_growth_rate,
            max_return_rate=max_return_rate,
            min_cross_border_share=min_cross_border_share,
            only_cross_border=only_cross_border,
            limit=limit_candidates,
        )

        if not candidates:
            return {
                "status": "no_candidates",
                "message": "没有符合条件的候选类目（可能是 category_daily 没数据）",
                "criteria_used": {
                    "platform": platform, "level": level,
                    "min_revenue": min_revenue, "min_growth_rate": min_growth_rate,
                    "max_return_rate": max_return_rate,
                    "only_cross_border": only_cross_border,
                },
                "picked": [],
            }

        # 2) 跑 LLM
        ctx = {
            "platform": platform,
            "snapshot_date": snapshot_date,
            "candidates": candidates,
            "criteria": {
                "level": level,
                "min_revenue": min_revenue,
                "min_growth_rate": min_growth_rate,
                "max_return_rate": max_return_rate,
                "min_cross_border_share": min_cross_border_share,
                "only_cross_border": only_cross_border,
            },
            "limit_pick": limit_pick,
        }
        result = self.run(ctx)

        # 3) 写入 product_candidate
        if write_to_pool and result.get("status") == "success" and result.get("data"):
            picked = result["data"].get("picks", []) if isinstance(result["data"], dict) else []
            saved_ids = self._save_to_pool(
                platform=platform,
                picks=picked,
                snapshot_date=snapshot_date,
                candidates_map={c["category_id"]: c for c in candidates},
                criteria=ctx["criteria"],
            )
            result["candidate_ids_saved"] = saved_ids

            # 存"未入选"打分候选作为观测/探索池（opt-in）
            if pool_size > 0:
                picked_ids = {p.get("category_id") for p in picked}
                pool = [c for c in candidates
                        if c.get("category_id") not in picked_ids][:pool_size]
                result["pool_ids_saved"] = self._save_pool(
                    platform=platform, pool=pool,
                    snapshot_date=snapshot_date, criteria=ctx["criteria"],
                )

        return result

    # ──────────────────────────────────────────────
    # DB 查询
    # ──────────────────────────────────────────────
    def _query_candidates(
        self,
        platform: str,
        snapshot_date: Optional[str],
        level: int,
        min_revenue: Optional[float],
        min_growth_rate: Optional[float],
        max_return_rate: Optional[float],
        min_cross_border_share: Optional[float],
        only_cross_border: bool,
        limit: int,
    ) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            # snapshot_date=None 时解析成最新一天，否则下面的
            # (? IS NULL OR cd.snapshot_date=?) 会把该类目【所有历史快照】JOIN 进来 → 候选重复+新旧混
            if snapshot_date is None:
                r = conn.execute(
                    "SELECT MAX(snapshot_date) FROM category_daily WHERE platform=?",
                    (platform,),
                ).fetchone()
                snapshot_date = r[0] if r and r[0] else None
            sql = (
                "SELECT "
                "  t.category_id, t.cn_title, t.ru_title, t.level, t.path_cn, "
                "  t.cross_border_sellable, "
                "  cd.revenue, cd.revenue_growth_rate, cd.cross_border_share, "
                "  cd.return_rate, cd.rival_count, cd.brand_count, cd.avg_price, "
                "  s.opportunity_score, s.risk_score, s.opportunity_level, s.tags "
                "FROM category_tree t "
                "LEFT JOIN category_daily cd "
                "  ON t.platform=cd.platform AND t.category_id=cd.category_id "
                "  AND (? IS NULL OR cd.snapshot_date=?) "
                "LEFT JOIN analysis_category_score s "
                "  ON t.platform=s.platform AND t.category_id=s.category_id "
                "  AND (? IS NULL OR s.snapshot_date=?) "
                "WHERE t.platform=? AND t.level=? AND COALESCE(t.disabled,0)=0 "
            )
            params: List[Any] = [snapshot_date, snapshot_date, snapshot_date, snapshot_date, platform, level]

            if only_cross_border:
                sql += " AND COALESCE(t.cross_border_sellable,0)=1 "

            if min_revenue is not None:
                sql += " AND cd.revenue >= ? "
                params.append(min_revenue)
            if min_growth_rate is not None:
                sql += " AND cd.revenue_growth_rate >= ? "
                params.append(min_growth_rate)
            if max_return_rate is not None:
                sql += " AND (cd.return_rate IS NULL OR cd.return_rate <= ?) "
                params.append(max_return_rate)
            if min_cross_border_share is not None:
                sql += " AND cd.cross_border_share >= ? "
                params.append(min_cross_border_share)

            sql += (
                " ORDER BY COALESCE(s.opportunity_score, 0) DESC, "
                " COALESCE(cd.revenue, 0) DESC LIMIT ? "
            )
            params.append(limit)

            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ──────────────────────────────────────────────
    # 写入候选池
    # ──────────────────────────────────────────────
    def _save_to_pool(
        self,
        platform: str,
        picks: List[Dict[str, Any]],
        snapshot_date: Optional[str] = None,
        candidates_map: Optional[Dict[str, Any]] = None,
        criteria: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        saved: List[str] = []
        conn = sqlite3.connect(self.db_path)
        try:
            for p in picks:
                cid = f"cand_{datetime.now().strftime('%Y%m%d')}_{uuid.uuid4().hex[:8]}"
                # 把驱动本次选品决策的市场指标一并存入，供"为什么选我"回放
                raw = candidates_map.get(p.get("category_id"), {}) if candidates_map else {}
                extra = {
                    **p,
                    "market_data": {
                        "revenue": raw.get("revenue"),
                        "revenue_growth_rate": raw.get("revenue_growth_rate"),
                        "cross_border_share": raw.get("cross_border_share"),
                        "return_rate": raw.get("return_rate"),
                        "rival_count": raw.get("rival_count"),
                        "avg_price": raw.get("avg_price"),
                        "opportunity_score": raw.get("opportunity_score"),
                    },
                    "selection_criteria": criteria or {},
                }
                conn.execute(
                    """
                    INSERT INTO product_candidate
                      (candidate_id, platform, category_id, name_cn, name_ru,
                       source_type, opportunity_score, status, current_stage,
                       reason, extra_json)
                    VALUES (?,?,?,?,?, 'product_selection', ?, 'SELECTED', 'sourcing', ?, ?)
                    """,
                    (
                        cid,
                        platform,
                        p.get("category_id"),
                        p.get("cn_title"),
                        p.get("ru_title", ""),
                        p.get("score"),
                        p.get("reason", "")[:1000],
                        json.dumps(extra, ensure_ascii=False, default=str),
                    ),
                )
                saved.append(cid)
            conn.commit()
        finally:
            conn.close()
        return saved

    # ──────────────────────────────────────────────
    # 写入"未入选"观测/探索池（status=DISCOVERED）
    # ──────────────────────────────────────────────
    def _save_pool(
        self,
        platform: str,
        pool: List[Dict[str, Any]],
        snapshot_date: Optional[str] = None,
        criteria: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """把未入选的打分候选存为 DISCOVERED 观测池。

        与 picks（SELECTED，进 orchestrate/listing）区别：这些只用于探索展示 + 将来回流反馈，
        不会被 orchestrate 自动跑全链路（它只捡 SELECTED）。带评分 → ε-greedy 可拿来当
        低分探索位，制造 overlap。
        """
        saved: List[str] = []
        conn = sqlite3.connect(self.db_path)
        try:
            for c in pool:
                # 去重防无限堆积：该类目已有任何候选(入选/历史/池)就跳过，不重复入池。
                # 池子规模因此锁在"distinct 类目"量级，而非每日 +N 无限增长。
                cat_id = c.get("category_id")
                if cat_id and conn.execute(
                    "SELECT 1 FROM product_candidate WHERE platform=? AND category_id=? LIMIT 1",
                    (platform, cat_id),
                ).fetchone():
                    continue
                cid = f"pool_{datetime.now().strftime('%Y%m%d')}_{uuid.uuid4().hex[:8]}"
                extra = {
                    "market_data": {
                        "revenue": c.get("revenue"),
                        "revenue_growth_rate": c.get("revenue_growth_rate"),
                        "cross_border_share": c.get("cross_border_share"),
                        "return_rate": c.get("return_rate"),
                        "rival_count": c.get("rival_count"),
                        "avg_price": c.get("avg_price"),
                        "opportunity_score": c.get("opportunity_score"),
                    },
                    "selection_criteria": criteria or {},
                    "pool": True,   # 标记：未入选观测池（非 LLM 选中）
                }
                conn.execute(
                    """
                    INSERT INTO product_candidate
                      (candidate_id, platform, category_id, name_cn, name_ru,
                       source_type, opportunity_score, status, current_stage,
                       reason, extra_json)
                    VALUES (?,?,?,?,?, 'selection_pool', ?, 'DISCOVERED', 'pool', ?, ?)
                    """,
                    (
                        cid,
                        platform,
                        c.get("category_id"),
                        c.get("cn_title"),
                        c.get("ru_title", ""),
                        c.get("opportunity_score"),
                        "未入选（探索/观测池）",
                        json.dumps(extra, ensure_ascii=False, default=str),
                    ),
                )
                saved.append(cid)
            conn.commit()
        finally:
            conn.close()
        return saved
