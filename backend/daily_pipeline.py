# -*- coding: utf-8 -*-
"""
每日运营流水线命令行入口

用法:
  python daily_pipeline.py                       # 跑完整流水线
  python daily_pipeline.py --no-selection        # 只导入 + 评分（不调 LLM）
  python daily_pipeline.py --no-import           # 跳过导入
  python daily_pipeline.py --pick 10             # 改选品数量
  python daily_pipeline.py --triggered-by cron   # 标记来源
  python daily_pipeline.py --history             # 查最近 10 次执行历史

适合用 Windows Task Scheduler 每天定时跑。
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

DB_PATH = str(BASE / "data" / "seerfar.db")


def cmd_run(args):
    # 定时/命令行跑也要加载 .env，否则没有 LLM(选品) / Server酱(推送) / Ozon 凭证
    try:
        from core import load_env_file
        load_env_file()
    except Exception as e:  # noqa: BLE001
        print(f"[daily_pipeline] .env 加载跳过: {e}")
    from services.daily_pipeline import DailyPipeline
    pipeline = DailyPipeline(db_path=DB_PATH, platform=args.platform)

    print(f"=" * 60)
    print(f"每日流水线启动")
    print(f"  平台: {args.platform}")
    print(f"  导入: {'否' if args.no_import else '是'}")
    print(f"  评分: {'否' if args.no_score else '是'}")
    print(f"  选品: {'否' if args.no_selection else '是 (LLM, 约 30s)'}")
    print(f"  编排: {'是 (每候选 5-8min, 共 ~30min)' if args.orchestrate else '否'}")
    print(f"  来源: {args.triggered_by}")
    print(f"=" * 60)

    result = pipeline.run(
        do_import=not args.no_import,
        do_score=not args.no_score,
        do_selection=not args.no_selection,
        do_orchestrate=args.orchestrate,
        selection_opts={
            "limit_pick": args.pick,
            "min_growth_rate": args.min_growth,
            "max_return_rate": args.max_return,
            "only_cross_border": args.only_cross_border,
        },
        orchestrate_opts={
            "target_price_rub": args.target_price,
            "max_candidates": args.max_orchestrate,
        },
        triggered_by=args.triggered_by,
    )

    print()
    print(f"✓ 完成: {result['run_id']} ({result['duration_seconds']}s)")
    print(f"  状态: {result['status']}")
    print()

    # 各阶段摘要
    for stage_name, stage_data in (result.get("stages") or {}).items():
        status = stage_data.get("status", "?")
        emoji = {"success": "✅", "failed": "❌", "skipped": "⏸"}.get(status, "❓")
        print(f"  {emoji} {stage_name}: {status}")
        if status == "success":
            if stage_name == "import":
                print(f"      文件 {stage_data.get('files_processed', 0)} 个 · "
                      f"行 {stage_data.get('total_rows_inserted', 0)}")
            elif stage_name == "score":
                print(f"      日期 {stage_data.get('snapshot_date')} · "
                      f"评分 {stage_data.get('scored_count', 0)} 类目 · "
                      f"分布 {stage_data.get('level_distribution', {})}")
                top3 = stage_data.get("top10_opportunity", [])[:3]
                for c in top3:
                    print(f"      Top  {c['score']:5.1f}  {c['category_name']}")
            elif stage_name == "selection":
                picks = stage_data.get("picks_summary", [])
                for p in picks:
                    print(f"      候选 {p.get('candidate_id')}  {p.get('level')} {p.get('score'):>3}  {p.get('cn_title')}")
            elif stage_name == "orchestrate":
                print(f"      处理 {stage_data.get('candidates_processed', 0)} 个 · "
                      f"成功 {stage_data.get('success_count', 0)} · "
                      f"📦 READY_FOR_REVIEW {stage_data.get('ready_for_review_count', 0)}")
                for det in (stage_data.get("details") or [])[:5]:
                    icon = "✅" if det.get('final_state') == 'READY_FOR_REVIEW' else "⚠️"
                    print(f"        {icon} {det.get('candidate_id')}  → {det.get('final_state', '?')}  "
                          f"({det.get('steps_taken', 0)} 步)")
        elif status == "failed":
            print(f"      错误: {stage_data.get('error', '?')}")

    if args.verbose:
        print()
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


def cmd_history(args):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT run_id, triggered_by, status, started_at, finished_at, "
        "       duration_seconds, import_status, score_status, selection_status, "
        "       error_message "
        "FROM daily_pipeline_run ORDER BY id DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    conn.close()

    print(f"最近 {len(rows)} 次执行:")
    print(f"  {'run_id':<35} {'状态':<10} {'触发':<10} {'耗时':<6} {'阶段'}")
    print("-" * 100)
    for r in rows:
        stages = f"I:{r['import_status'][:1] if r['import_status'] else '?'} " \
                 f"S:{r['score_status'][:1] if r['score_status'] else '?'} " \
                 f"L:{r['selection_status'][:1] if r['selection_status'] else '?'}"
        dur = f"{r['duration_seconds']}s" if r['duration_seconds'] else '-'
        print(f"  {r['run_id']:<35} {r['status']:<10} {r['triggered_by'] or '-':<10} {dur:<6} {stages}")


def main():
    parser = argparse.ArgumentParser(description="Seerfar 每日运营流水线")
    sub = parser.add_subparsers(dest="action")

    # run（默认）
    p_run = sub.add_parser("run", help="跑流水线 (默认)")
    p_run.add_argument("--platform", default="OZON")
    p_run.add_argument("--no-import", action="store_true", help="跳过导入")
    p_run.add_argument("--no-score", action="store_true", help="跳过评分")
    p_run.add_argument("--no-selection", action="store_true", help="跳过选品（不调 LLM）")
    p_run.add_argument("--pick", type=int, default=5, help="选品数量")
    p_run.add_argument("--min-growth", type=float, default=0.10, help="最低增长率")
    p_run.add_argument("--max-return", type=float, default=0.35, help="最大退货率")
    p_run.add_argument("--only-cross-border", action="store_true", help="只选跨境可售")
    p_run.add_argument("--orchestrate", action="store_true",
                       help="自动跑新候选的完整 orchestrator (找货源+利润+listing)，约 30 分钟")
    p_run.add_argument("--target-price", type=float, default=1290.0,
                       help="orchestrator 用的目标售价（卢布）")
    p_run.add_argument("--max-orchestrate", type=int, default=5,
                       help="最多 orchestrate 几个候选（防止 5 个跑 40 分钟）")
    p_run.add_argument("--triggered-by", default="cli", help="触发来源标签")
    p_run.add_argument("-v", "--verbose", action="store_true", help="完整 JSON 输出")

    # history
    p_hist = sub.add_parser("history", help="查最近执行历史")
    p_hist.add_argument("--limit", type=int, default=10)

    args = parser.parse_args()
    if not args.action or args.action == "run":
        if args.action is None:
            # 默认 run
            defaults = {
                "platform": "OZON", "no_import": False,
                "no_score": False, "no_selection": False,
                "pick": 5, "min_growth": 0.10,
                "max_return": 0.35, "only_cross_border": False,
                "orchestrate": False, "target_price": 1290.0, "max_orchestrate": 5,
                "triggered_by": "cli", "verbose": False,
            }
            for arg, default_val in defaults.items():
                if not hasattr(args, arg):
                    setattr(args, arg, default_val)
        cmd_run(args)
    elif args.action == "history":
        cmd_history(args)


if __name__ == "__main__":
    main()
