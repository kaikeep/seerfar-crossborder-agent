# -*- coding: utf-8 -*-
"""
一键导入 Seerfar CSV 到数据库。

用法：
  python import_seerfar.py                         → 扫描默认目录 ../data/date_now/
  python import_seerfar.py <某个 CSV 文件>          → 导入指定文件
  python import_seerfar.py <某个目录>               → 扫描目录下所有 Seerfar-*.csv
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from services.seerfar_importer import SeerfarImporter

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "data" / "date_now"
DB_PATH = Path(__file__).resolve().parent / "data" / "seerfar.db"


def main():
    imp = SeerfarImporter(db_path=str(DB_PATH), platform="OZON")

    if len(sys.argv) > 1:
        target = Path(sys.argv[1])
    else:
        target = DEFAULT_DIR

    if not target.exists():
        print(f"路径不存在: {target}")
        sys.exit(1)

    print(f"数据库: {DB_PATH}")
    print(f"目标:   {target}")
    print()

    if target.is_file():
        result = imp.import_csv(target)
        print(result)
    else:
        results = imp.import_directory(target)
        print("\n" + "=" * 60)
        print("汇总：")
        for r in results:
            line = f"  {r.get('file', '?'):60s} "
            line += f"{r.get('data_type', '?'):20s} "
            line += f"{r.get('inserted', '?')}/{r.get('total_rows', '?')}"
            if r.get("unmatched_count"):
                line += f"  (未匹配类目 {r['unmatched_count']})"
            print(line)


if __name__ == "__main__":
    main()
