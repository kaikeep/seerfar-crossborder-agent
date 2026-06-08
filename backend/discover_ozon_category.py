# -*- coding: utf-8 -*-
"""查 Ozon 某品类的上架必填字段清单（只读，不上架）。

用法：
    python backend/discover_ozon_category.py "方向盘玩具"
    python backend/discover_ozon_category.py "руль" --lang RU      # 用俄语类目名搜
    python backend/discover_ozon_category.py "футболка" --no-values  # 不拉字典取值样例

前置：.env 配好 OZON_CLIENT_ID + OZON_API_KEY（独立脚本会手动加载 .env）。
缺凭证 → 自动 mock，给样例结构（也能离线看输出长什么样）。
"""
import sys
from pathlib import Path

try:                                      # Windows 控制台默认 GBK，强制 UTF-8 防中文乱码
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))   # backend/ 进 sys.path

# 手动加载项目根 .env（独立脚本不会自动加载）
_envf = _ROOT / ".env"
if _envf.exists():
    import os
    for _line in _envf.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _, _v = _line.partition("=")
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

from services.ozon_client import get_ozon_client       # noqa: E402
from services import ozon_discovery as DISC             # noqa: E402


def main():
    args = [a for a in sys.argv[1:]]
    lang = "ZH_HANS"
    with_values = True
    if "--no-values" in args:
        with_values = False
        args.remove("--no-values")
    if "--lang" in args:
        i = args.index("--lang")
        lang = args[i + 1]
        del args[i:i + 2]
    keyword = args[0] if args else ""
    if not keyword:
        print("用法: python backend/discover_ozon_category.py \"品类关键词\" [--lang RU] [--no-values]")
        return

    client = get_ozon_client()
    print(f"模式: {client.mode}   关键词: {keyword!r}   语言: {lang}")
    if client.mode == "mock":
        print("⚠️ 当前 mock（缺 OZON_CLIENT_ID/OZON_API_KEY 或 OZON_MOCK=1）→ 下面是样例结构，非真实类目。")

    res = DISC.discover(client, keyword, language=lang, with_values=with_values)
    matches = res.get("matches") or []
    print(f"\n命中 {len(matches)} 个候选 (类目,类型):")
    for m in matches[:15]:
        print(f"  [cat={m['description_category_id']} type={m['type_id']}] {m['path']}")

    f = res.get("fields")
    if not f:
        print("\n没命中类目。换个关键词，或加 --lang RU 用俄语类目名搜。")
        return
    p = res["picked"]
    print(f"\n=== 对第一个命中拉必填字段: {p['path']} "
          f"(description_category_id={p['description_category_id']}, type_id={p['type_id']}) ===")
    print(f"属性总数 {f['total_attributes']}  必填 {f['required_count']}  可选 {f['optional_count']}")
    print("\n【必填属性】(★=字典属性，取值须从样例里选):")
    for a in f["required"]:
        star = "★" if a["is_dictionary"] else " "
        coll = "[多值]" if a["is_collection"] else ""
        line = f"  {star} id={a['id']:<8} {a['name']} {coll}"
        if a.get("sample_values"):
            line += f"   取值样例: {a['sample_values']}"
        print(line)
    print("\n下一步：把这些 id/取值映射进 ozon_publisher overrides 的 attributes，即可真上架。")


if __name__ == "__main__":
    main()
