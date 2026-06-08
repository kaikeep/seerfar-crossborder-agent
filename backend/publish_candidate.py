# -*- coding: utf-8 -*-
"""预览 / 上架某候选到 Ozon（默认只预览，--go 才真提交；真提交不可逆，慎用）。

用法：
    python backend/publish_candidate.py <candidate_id>                       # 只预览(看要发什么+缺什么)
    python backend/publish_candidate.py <candidate_id> --cat 17028646 --type 91810   # 指定类目/类型
    python backend/publish_candidate.py <candidate_id> --cat .. --type .. --go        # 预览通过则真上架+轮询

前置：.env 配好 OZON_CLIENT_ID + OZON_API_KEY（独立脚本会手动加载 .env）。
必填属性请先用 discover_ozon_category.py 查，再补进候选 listing / 这里的 overrides。
"""
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

_envf = _ROOT / ".env"
if _envf.exists():
    import os
    for _line in _envf.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _, _v = _line.partition("=")
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

from core import DB_PATH                                  # noqa: E402
from services import ozon_publisher as P                  # noqa: E402


def _arg(args, name):
    if name in args:
        i = args.index(name)
        v = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
        return v
    return None


def main():
    args = list(sys.argv[1:])
    go = "--go" in args
    if go:
        args.remove("--go")
    cat = _arg(args, "--cat")
    typ = _arg(args, "--type")
    cid = args[0] if args else ""
    if not cid:
        print('用法: python backend/publish_candidate.py <candidate_id> [--cat ID --type ID] [--go]')
        return

    overrides = {}
    if cat:
        overrides["description_category_id"] = int(cat)
    if typ:
        overrides["type_id"] = int(typ)

    db = str(DB_PATH)
    pre = P.preview_publish(db, cid, overrides=overrides or None)
    if not pre.get("ok"):
        print("✗", pre.get("error"))
        return

    s = pre["summary"]
    print(f"模式: {pre['mode']}   候选: {cid}")
    print("将提交的 Ozon item 摘要:")
    for k, v in s.items():
        print(f"  {k:26} {v}")
    if pre["missing"]:
        print("\n⚠️ real 上架还缺必填:")
        for m in pre["missing"]:
            print(f"  - {m}")
        print("\n补齐后再加 --go 上架。")
        return
    print("\n✓ 预览通过(无缺项)。")

    if not go:
        print("（这是预览。确认无误后加 --go 真上架。）")
        return

    print("\n→ 真上架中...")
    r = P.publish_candidate(db, cid, overrides=overrides or None)
    if not r.get("ok"):
        print("✗ 提交失败:", r.get("error"), r.get("missing") or "")
        return
    print(f"✓ 已提交 task_id={r['task_id']}  轮询结果中...")
    st = P.refresh_publish_status(db, cid)
    print("状态:", st.get("status"), "  product_id:", st.get("ozon_product_id"),
          "  errors:", st.get("errors"))


if __name__ == "__main__":
    main()
