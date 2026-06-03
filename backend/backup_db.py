# -*- coding: utf-8 -*-
"""
备份 / 恢复工具

用法：
  python backup_db.py backup              # 备份到 data/backups/seerfar_YYYYMMDD_HHMMSS.db
  python backup_db.py backup <文件名>     # 备份到指定路径
  python backup_db.py list               # 列出所有备份
  python backup_db.py restore <文件名>   # 从备份恢复（先备份当前再恢复）
  python backup_db.py verify <文件名>    # 校验备份完整性
  python backup_db.py clean --keep 7    # 只保留最近 N 个备份
"""
import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "seerfar.db"
BACKUP_DIR = BASE_DIR / "data" / "backups"


def _ts() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def cmd_backup(dest: Path | None = None) -> Path:
    if not DB_PATH.exists():
        print(f"[ERROR] 数据库不存在: {DB_PATH}")
        sys.exit(1)

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    out = dest or (BACKUP_DIR / f"seerfar_{_ts()}.db")
    out = Path(out)

    # 用 SQLite Online Backup API，保证热备份一致性
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(out)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    size_kb = out.stat().st_size / 1024
    print(f"[OK] 备份完成: {out}  ({size_kb:.1f} KB)")
    return out


def cmd_list():
    if not BACKUP_DIR.exists():
        print("暂无备份。")
        return
    backups = sorted(BACKUP_DIR.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not backups:
        print("暂无备份。")
        return
    print(f"{'#':<4} {'文件名':<40} {'大小':>8}  {'时间'}")
    print("-" * 72)
    for i, p in enumerate(backups, 1):
        size_kb = p.stat().st_size / 1024
        mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        print(f"{i:<4} {p.name:<40} {size_kb:>6.1f}KB  {mtime}")
    print(f"\n共 {len(backups)} 个备份，目录: {BACKUP_DIR}")


def cmd_verify(path: Path):
    path = Path(path)
    if not path.exists():
        # 尝试在备份目录里找
        candidate = BACKUP_DIR / path.name
        if candidate.exists():
            path = candidate
        else:
            print(f"[ERROR] 找不到文件: {path}")
            sys.exit(1)

    try:
        conn = sqlite3.connect(path)
        result = conn.execute("PRAGMA integrity_check").fetchone()
        conn.close()
        if result and result[0] == "ok":
            tables = sqlite3.connect(path).execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            print(f"[OK] 完整性校验通过: {path.name}")
            print(f"     表数量: {len(tables)}")
            for (t,) in tables:
                count = sqlite3.connect(path).execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                print(f"       {t}: {count} 行")
        else:
            print(f"[FAIL] 完整性校验失败: {result}")
            sys.exit(1)
    except Exception as e:
        print(f"[ERROR] 校验出错: {e}")
        sys.exit(1)


def cmd_restore(path: Path):
    path = Path(path)
    if not path.exists():
        candidate = BACKUP_DIR / path.name
        if candidate.exists():
            path = candidate
        else:
            print(f"[ERROR] 找不到备份文件: {path}")
            sys.exit(1)

    # 先自动备份当前数据库
    print("1. 自动备份当前数据库...")
    safety = cmd_backup(BACKUP_DIR / f"seerfar_pre_restore_{_ts()}.db")

    print(f"2. 从 {path.name} 恢复...")
    src = sqlite3.connect(path)
    dst = sqlite3.connect(DB_PATH)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    print(f"[OK] 恢复完成。当前数据库已替换为: {path.name}")
    print(f"     恢复前备份保存在: {safety.name}")


def cmd_clean(keep: int):
    if not BACKUP_DIR.exists():
        print("暂无备份目录。")
        return
    backups = sorted(BACKUP_DIR.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    to_delete = backups[keep:]
    if not to_delete:
        print(f"共 {len(backups)} 个备份，无需清理（保留 {keep} 个）。")
        return
    for p in to_delete:
        p.unlink()
        print(f"  删除: {p.name}")
    print(f"[OK] 已删除 {len(to_delete)} 个旧备份，保留最新 {keep} 个。")


def main():
    parser = argparse.ArgumentParser(description="seerfar.db 备份/恢复工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_backup = sub.add_parser("backup", help="备份数据库")
    p_backup.add_argument("dest", nargs="?", help="指定输出路径（可选）")

    sub.add_parser("list", help="列出所有备份")

    p_verify = sub.add_parser("verify", help="校验备份完整性")
    p_verify.add_argument("file", help="备份文件名或路径")

    p_restore = sub.add_parser("restore", help="从备份恢复（自动先备份当前库）")
    p_restore.add_argument("file", help="备份文件名或路径")

    p_clean = sub.add_parser("clean", help="清理旧备份")
    p_clean.add_argument("--keep", type=int, default=7, help="保留最新 N 个（默认 7）")

    args = parser.parse_args()

    if args.cmd == "backup":
        cmd_backup(args.dest)
    elif args.cmd == "list":
        cmd_list()
    elif args.cmd == "verify":
        cmd_verify(args.file)
    elif args.cmd == "restore":
        cmd_restore(args.file)
    elif args.cmd == "clean":
        cmd_clean(args.keep)


if __name__ == "__main__":
    main()
