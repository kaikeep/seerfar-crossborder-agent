# -*- coding: utf-8 -*-
"""
每日运营流水线 — Import → Score → ProductSelection 三连击

可被三处复用:
  1. 命令行:  python daily_pipeline.py
  2. HTTP:    POST /api/ops/run-daily-pipeline
  3. cron:    通过 .bat 调度脚本调命令行

每次运行写入 daily_pipeline_run 表，可查历史。
"""
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


class DailyPipeline:
    """串联 import → score → selection 的运营流水线。"""

    def __init__(self, db_path: str, platform: str = "OZON"):
        self.db_path = db_path
        self.platform = platform

    # ──────────────────────────────────────────────
    # 主入口
    # ──────────────────────────────────────────────
    def run(
        self,
        scan_dir: Optional[Path] = None,
        do_import: bool = True,
        do_score: bool = True,
        do_selection: bool = True,
        do_explore: bool = True,
        do_orchestrate: bool = False,
        do_reflect: bool = True,
        selection_opts: Optional[Dict[str, Any]] = None,
        explore_opts: Optional[Dict[str, Any]] = None,
        orchestrate_opts: Optional[Dict[str, Any]] = None,
        triggered_by: str = "cli",
    ) -> Dict[str, Any]:
        """执行完整流水线，返回详细结果。"""
        run_id = f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        started_at = datetime.now()
        result: Dict[str, Any] = {
            "run_id": run_id,
            "triggered_by": triggered_by,
            "platform": self.platform,
            "started_at": started_at.isoformat(timespec="seconds"),
            "stages": {},
        }

        # 落 running 记录
        self._record_start(run_id, triggered_by)

        # ───── Stage 1: Import ─────
        if do_import:
            result["stages"]["import"] = self._stage_import(scan_dir)
        else:
            result["stages"]["import"] = {"status": "skipped"}

        # ───── Stage 2: Score ─────
        if do_score:
            result["stages"]["score"] = self._stage_score()
        else:
            result["stages"]["score"] = {"status": "skipped"}

        # ───── Stage 3: ProductSelection ─────
        if do_selection:
            result["stages"]["selection"] = self._stage_selection(selection_opts or {})
        else:
            result["stages"]["selection"] = {"status": "skipped"}

        # ───── Stage 3.5: Explore（ε-greedy 组 slate + 盖 propensity 戳，填 OPE 地基）─────
        if do_explore:
            result["stages"]["explore"] = self._stage_explore(explore_opts or {})
        else:
            result["stages"]["explore"] = {"status": "skipped"}

        # ───── Stage 4: Orchestrate（可选，最耗时） ─────
        if do_orchestrate:
            sel_result = result["stages"].get("selection", {})
            candidate_ids = sel_result.get("candidates_saved", []) if sel_result.get("status") == "success" else []

            # 兜底：若 selection 没产出（比如 do_selection=False 重跑场景），
            # 就从数据库捡所有 SELECTED 状态的候选。
            if not candidate_ids:
                conn = sqlite3.connect(self.db_path, timeout=10)
                conn.execute("PRAGMA busy_timeout=5000")
                try:
                    rows = conn.execute(
                        "SELECT candidate_id FROM product_candidate "
                        "WHERE platform=? AND status='SELECTED' "
                        "ORDER BY COALESCE(opportunity_score, 0) DESC, id DESC",
                        (self.platform,),
                    ).fetchall()
                    candidate_ids = [r[0] for r in rows]
                finally:
                    conn.close()
                fallback_used = True
            else:
                fallback_used = False

            if not candidate_ids:
                result["stages"]["orchestrate"] = {
                    "status": "skipped",
                    "reason": "无 SELECTED 候选可处理",
                }
            else:
                stage_result = self._stage_orchestrate(
                    candidate_ids, orchestrate_opts or {}
                )
                if fallback_used:
                    stage_result["candidates_source"] = "db_fallback (SELECTED 状态)"
                result["stages"]["orchestrate"] = stage_result
        else:
            result["stages"]["orchestrate"] = {"status": "skipped"}

        # ───── Stage 5: Reflect（反思：累积决策 → 经验条目，喂回选品） ─────
        if do_reflect:
            result["stages"]["reflect"] = self._stage_reflect()
        else:
            result["stages"]["reflect"] = {"status": "skipped"}

        # ───── 收尾 ─────
        finished_at = datetime.now()
        duration = int((finished_at - started_at).total_seconds())
        result["finished_at"] = finished_at.isoformat(timespec="seconds")
        result["duration_seconds"] = duration

        # 综合 status
        statuses = [v.get("status", "skipped") for v in result["stages"].values()]
        if all(s in ("success", "skipped") for s in statuses):
            overall = "success" if "success" in statuses else "skipped"
        elif any(s == "failed" for s in statuses):
            overall = "partial" if "success" in statuses else "failed"
        else:
            overall = "partial"
        result["status"] = overall

        self._record_finish(run_id, result)

        # 异步发通知（不阻塞主流程，失败也无妨）
        try:
            from .notifier import notify_pipeline_done
            notify_pipeline_done(result)
        except Exception:
            pass

        return result

    # ──────────────────────────────────────────────
    # Stage 5: Reflect — 两步互补，读多写少、默认不调 LLM、很快、失败不拖垮整体：
    #   1) feedback   : candidate_feedback 真实试销结果 → candidate/category 维度 outcome 记忆
    #                   （喂回选品召回——类目「前车之鉴」自动影响下次批量选品）
    #   2) experience : decision_event 情景 → 经验条目（强化/推翻/剪枝，含时间衰减）
    # 两步各自容错：一步失败不拖累另一步。
    # ──────────────────────────────────────────────
    def _stage_reflect(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}

        # ── 1) 反馈 → 记忆（盘活 candidate_feedback，闭合「反馈→记忆→下次选品」回路）──
        try:
            from .memory_service import reflect_from_feedback
            fb = reflect_from_feedback(self.db_path)
            out["feedback"] = {
                "status": "success",
                "scanned": fb.get("scanned", 0),
                "memories_written": fb.get("written", 0),
            }
        except Exception as e:
            out["feedback"] = {"status": "failed", "error": f"{type(e).__name__}: {e}"}

        # ── 2) 决策 → 经验 ──
        try:
            from .reflection import reflect
            r = reflect(self.db_path)
            out["experience"] = {
                "status": "success",
                "scanned": r.get("scanned", 0),
                "experiences_new": r.get("experiences_new", 0),
                "experiences_reinforced": r.get("experiences_reinforced", 0),
                "overturned": r.get("overturned", 0),
                "pruned": r.get("pruned", 0),
            }
        except Exception as e:
            out["experience"] = {"status": "failed", "error": f"{type(e).__name__}: {e}"}

        # stage 综合状态：任一子步成功即 success；两步都失败才 failed
        subs = [out["feedback"]["status"], out["experience"]["status"]]
        out["status"] = "success" if "success" in subs else "failed"
        return out

    # ──────────────────────────────────────────────
    # Stage 3.5: Explore（ε-greedy 展示 slate + propensity 戳）
    # 确定性选品只推高分品 → 低分品永远拿不到判断 → OPE 无 overlap、IPS 分母为 0。
    # 这里强制留 ε 名额给低分候选制造 overlap，并把每个候选「被展示概率」(propensity)
    # 盖进 extra_json.selection；运营对候选拍板时 record_decision 回读它写进 decision_event。
    # propensity 是日后做 IPS/DR 反事实评估唯一无法事后重建的数据。失败不拖垮整体流水线。
    # ──────────────────────────────────────────────
    def _stage_explore(self, opts: Dict[str, Any]) -> Dict[str, Any]:
        try:
            from .exploration import form_and_stamp
            r = form_and_stamp(
                self.db_path,
                k=opts.get("k", 10),
                epsilon=opts.get("epsilon", 0.2),
                # 同时覆盖入选高分品(SELECTED) + 未入选观测池(DISCOVERED)，
                # 让 ε-greedy 有 >k 的池子、低分品也能被探索展示
                status=opts.get("status", ("SELECTED", "DISCOVERED")),
                limit=opts.get("limit", 200),
                seed=opts.get("seed"),
            )
            if not r.get("ok"):
                # 没有带评分的候选可组 slate → 跳过（非错误，比如本次没选出东西）
                return {"status": "skipped", "reason": r.get("error")}
            return {
                "status": "success",
                "slate_id": r["slate_id"],
                "policy_version": r["policy_version"],
                "k": r["k"],
                "epsilon": r["epsilon"],
                "n_exploration": r["n_exploration"],
                "stamped": r["stamped"],
            }
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}

    # ──────────────────────────────────────────────
    # Stage 1: Import
    # ──────────────────────────────────────────────
    def _stage_import(self, scan_dir: Optional[Path]) -> Dict[str, Any]:
        try:
            from .seerfar_importer import SeerfarImporter
            scan_dir = scan_dir or (Path(self.db_path).resolve().parent.parent.parent
                                     / "data" / "date_now")
            if not scan_dir.exists():
                return {
                    "status": "skipped",
                    "reason": f"目录不存在: {scan_dir}",
                }
            imp = SeerfarImporter(db_path=self.db_path, platform=self.platform)
            results = imp.import_directory(scan_dir)
            total_rows = sum((r.get("inserted") or r.get("row_count") or 0) for r in results)
            return {
                "status": "success",
                "files_processed": len(results),
                "total_rows_inserted": total_rows,
                "scan_dir": str(scan_dir),
                "details": [
                    {
                        "file": Path(r.get("file_path", "?")).name,
                        "rows": r.get("inserted") or r.get("row_count") or 0,
                    }
                    for r in results
                ],
            }
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}

    # ──────────────────────────────────────────────
    # Stage 2: Score
    # ──────────────────────────────────────────────
    def _stage_score(self) -> Dict[str, Any]:
        try:
            from .category_scorer import CategoryScorer
            scorer = CategoryScorer(db_path=self.db_path)
            r = scorer.recalculate(platform=self.platform)
            if r.get("status") != "success":
                return {"status": "failed", "error": r.get("error")}
            return {
                "status": "success",
                "snapshot_date": r["snapshot_date"],
                "scored_count": r["scored_count"],
                "level_distribution": r["level_distribution"],
                "top10_opportunity": r.get("top10_opportunity", []),
            }
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}

    # ──────────────────────────────────────────────
    # Stage 3: ProductSelection
    # ──────────────────────────────────────────────
    def _stage_selection(self, opts: Dict[str, Any]) -> Dict[str, Any]:
        try:
            # 延迟导入避免初始化时连接 Ollama
            import sys
            from pathlib import Path as _P
            sys.path.insert(0, str(_P(self.db_path).resolve().parent.parent))
            from agents.product_selection import ProductSelectionAgent

            agent = ProductSelectionAgent(db_path=self.db_path)
            ctx = {
                "platform": self.platform,
                "level": opts.get("level", 3),
                "min_revenue": opts.get("min_revenue"),
                "min_growth_rate": opts.get("min_growth_rate", 0.10),
                "max_return_rate": opts.get("max_return_rate", 0.35),
                "min_cross_border_share": opts.get("min_cross_border_share"),
                "only_cross_border": opts.get("only_cross_border", False),
                "limit_pick": opts.get("limit_pick", 5),
                "limit_candidates": opts.get("limit_candidates", 30),
                # 存"未入选"打分候选作为观测/探索池（破幸存者偏差执行面 + 给探索制造 overlap）
                "pool_size": opts.get("pool_size", 20),
            }
            r = agent.select(**ctx)
            if r.get("status") != "success":
                return {"status": "failed", "error": r.get("error")}

            picks = (r.get("data") or {}).get("picks", [])
            saved_ids = r.get("candidate_ids_saved") or []
            pool_ids = r.get("pool_ids_saved") or []
            return {
                "status": "success",
                "candidates_saved": saved_ids,
                "pool_saved": len(pool_ids),
                "picks_summary": [
                    {
                        "candidate_id": cid,
                        "category_id": p.get("category_id"),
                        "cn_title": p.get("cn_title"),
                        "level": p.get("opportunity_level"),
                        "score": p.get("score"),
                    }
                    for cid, p in zip(saved_ids, picks)
                ],
                "summary": (r.get("data") or {}).get("summary", ""),
            }
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}

    # ──────────────────────────────────────────────
    # Stage 4: Orchestrate（对每个新候选跑完整链路）
    # ──────────────────────────────────────────────
    def _stage_orchestrate(
        self,
        candidate_ids: List[str],
        opts: Dict[str, Any],
    ) -> Dict[str, Any]:
        """串行对每个候选跑 EcommerceOperatingAgent.run_full。
        参数:
          - target_price_rub: 默认 1290（如有不同价格策略可改成 per-category）
          - max_steps: ReAct 内部最大步数
          - max_candidates: 最多跑几个（防止 5 个跑 40 分钟太久）
        """
        try:
            import sys
            from pathlib import Path as _P
            sys.path.insert(0, str(_P(self.db_path).resolve().parent.parent))
            from agents.orchestrator import EcommerceOperatingAgent
        except Exception as e:
            return {"status": "failed", "error": f"import orchestrator 失败: {e}"}

        target_price = opts.get("target_price_rub", 1290.0)
        max_cands = int(opts.get("max_candidates", 5))
        run_subset = candidate_ids[:max_cands]

        details = []
        success_count = 0
        ready_count = 0

        orch = EcommerceOperatingAgent(db_path=self.db_path)

        for cid in run_subset:
            entry = {"candidate_id": cid, "started_at": datetime.now().isoformat(timespec="seconds")}
            try:
                r = orch.run_full(cid, target_price_rub=target_price, max_steps=10)
                final = (r.get("final_candidate") or {})
                entry.update({
                    "status": "ok",
                    "final_state": final.get("status"),
                    "current_stage": final.get("current_stage"),
                    "steps_taken": r.get("steps_taken", 0),
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                })
                success_count += 1
                if final.get("status") == "READY_FOR_REVIEW":
                    ready_count += 1
            except Exception as e:
                entry.update({
                    "status": "error",
                    "error": f"{type(e).__name__}: {e}",
                    "finished_at": datetime.now().isoformat(timespec="seconds"),
                })
            details.append(entry)

        return {
            "status": "success" if success_count > 0 else "failed",
            "candidates_processed": len(run_subset),
            "candidates_skipped": max(0, len(candidate_ids) - len(run_subset)),
            "success_count": success_count,
            "ready_for_review_count": ready_count,
            "target_price_rub": target_price,
            "details": details,
        }

    # ──────────────────────────────────────────────
    # 数据库记录
    # ──────────────────────────────────────────────
    def _record_start(self, run_id: str, triggered_by: str):
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute(
                """INSERT INTO daily_pipeline_run
                  (run_id, triggered_by, platform, status, started_at)
                VALUES (?, ?, ?, 'running', ?)""",
                (run_id, triggered_by, self.platform,
                 datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[pipeline] _record_start 失败: {e}")

    def _record_finish(self, run_id: str, result: Dict[str, Any]):
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.execute("PRAGMA busy_timeout=5000")
            stages = result.get("stages") or {}
            conn.execute(
                """UPDATE daily_pipeline_run
                SET status=?, import_status=?, import_summary=?,
                    score_status=?, score_summary=?,
                    selection_status=?, selection_summary=?,
                    orchestrate_status=?, orchestrate_summary=?,
                    finished_at=?, duration_seconds=?
                WHERE run_id=?""",
                (
                    result["status"],
                    stages.get("import", {}).get("status"),
                    json.dumps(stages.get("import"), ensure_ascii=False, default=str),
                    stages.get("score", {}).get("status"),
                    json.dumps(stages.get("score"), ensure_ascii=False, default=str),
                    stages.get("selection", {}).get("status"),
                    json.dumps(stages.get("selection"), ensure_ascii=False, default=str),
                    stages.get("orchestrate", {}).get("status"),
                    json.dumps(stages.get("orchestrate"), ensure_ascii=False, default=str),
                    result["finished_at"],
                    result["duration_seconds"],
                    run_id,
                ),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[pipeline] _record_finish 失败: {e}")
