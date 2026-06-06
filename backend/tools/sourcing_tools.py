# -*- coding: utf-8 -*-
"""
1688 找货源 Agent 的工具集合

数据源策略（路径 C：半自动 CSV）：
  - search_1688_products → 优先读取 backend/data/raw/1688_search/<keyword>.csv
                           找不到时回退到 stub mock 数据
  - parse_1688_product_detail → 优先读取 1688_detail/<product_id>.json
                                找不到时基于 search CSV 的字段做合理推断
  - 详细 CSV 规范见 1688_search/_SCHEMA.md
"""
import csv
import json as _json
import os
import random
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .tool_registry import ToolRegistry

# ────────────────────────────────────────
# CSV 数据目录
# ────────────────────────────────────────
_BASE = Path(__file__).resolve().parent.parent
SEARCH_CSV_DIR = _BASE / "data" / "raw" / "1688_search"
DETAIL_JSON_DIR = _BASE / "data" / "raw" / "1688_detail"

# 内存缓存：避免一次 ReAct 多次工具调用重复读盘
_search_cache: Dict[str, List[Dict[str, Any]]] = {}


def _load_search_csv(keyword: str) -> Optional[List[Dict[str, Any]]]:
    """从 backend/data/raw/1688_search/ 读 CSV。
    优先精确匹配，然后模糊匹配文件名。
    """
    if keyword in _search_cache:
        return _search_cache[keyword]

    if not SEARCH_CSV_DIR.exists():
        return None

    # 1) 精确匹配
    exact = SEARCH_CSV_DIR / f"{keyword}.csv"
    target: Optional[Path] = exact if exact.exists() else None

    # 2) 模糊匹配 —— 收集所有候选,按"最长公共子串长度 / max(len)"打分,
    #    取分数最高;并列时取 stem 最短(更具体的优先)。
    #    避免 "婴幼儿T恤" 命中 "婴幼儿短裤" 这种因前缀重合的错配。
    if target is None:
        def _lcs_ratio(a: str, b: str) -> float:
            """最长公共子串长度 / 较长串长度;1.0 = 完全包含。"""
            if not a or not b:
                return 0.0
            m, n = len(a), len(b)
            dp = [[0] * (n + 1) for _ in range(m + 1)]
            best = 0
            for i in range(1, m + 1):
                for j in range(1, n + 1):
                    if a[i-1] == b[j-1]:
                        dp[i][j] = dp[i-1][j-1] + 1
                        if dp[i][j] > best:
                            best = dp[i][j]
            return best / max(m, n)

        candidates: List[tuple] = []   # (score, stem_len, path)
        for f in SEARCH_CSV_DIR.glob("*.csv"):
            if f.stem.startswith("_"):
                continue
            score = _lcs_ratio(keyword, f.stem)
            # 至少 60% 重合才算候选(避免 "宽袜圈" 匹到 "婴幼儿短裤" 的"裤"字)
            if score >= 0.6:
                candidates.append((score, len(f.stem), f))

        if candidates:
            # 高分优先;分相同时 stem 短的优先(更具体)
            candidates.sort(key=lambda x: (-x[0], x[1]))
            target = candidates[0][2]
            # 多个候选时打日志提示
            if len(candidates) > 1:
                runners = [str(c[2].name) for c in candidates[:3]]
                print(
                    f"[sourcing_tools] CSV 模糊匹配 '{keyword}' → {target.name} "
                    f"(score={candidates[0][0]:.2f}; 其他候选: {runners[1:]})"
                )

    if target is None:
        return None

    rows: List[Dict[str, Any]] = []
    try:
        with target.open("r", encoding="utf-8-sig") as fp:
            reader = csv.DictReader(fp)
            for row in reader:
                # 数值字段安全转换
                for k in ("price_cny", "supplier_rating", "weight_g"):
                    if k in row and row[k]:
                        try:
                            row[k] = float(row[k])
                        except (ValueError, TypeError):
                            row[k] = None
                for k in ("moq", "sold_30d", "supplier_years", "is_factory"):
                    if k in row and row[k]:
                        try:
                            row[k] = int(float(row[k]))
                        except (ValueError, TypeError):
                            row[k] = None
                rows.append(row)
    except Exception as e:
        print(f"[sourcing_tools] 读 {target} 失败: {e}")
        return None

    _search_cache[keyword] = rows
    return rows


def _load_detail_json(product_id: str) -> Optional[Dict[str, Any]]:
    """从 backend/data/raw/1688_detail/<product_id>.json 读详情。"""
    if not DETAIL_JSON_DIR.exists():
        return None
    f = DETAIL_JSON_DIR / f"{product_id}.json"
    if not f.exists():
        return None
    try:
        return _json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[sourcing_tools] 读 {f} 失败: {e}")
        return None


# ════════════════════════════════════════════════════════════════
# openclaw 真实抓取接入点（预留钩子 / TODO）
# ────────────────────────────────────────────────────────────────
# 找货源 8 个工具里只有两个"外部取数"工具走这里：
#   search_1688_products / parse_1688_product_detail
# 其余 6 个（关键词/相似度/供应商/利润/排序/存库）是确定性算法，与数据源无关。
#
# 默认走 CSV→stub（离线、确定性、可测）。将来用 openclaw 的浏览器能力真实抓 1688 时，
# 只需实现下面 _openclaw_call 的跨进程调用 + 两处字段映射，工具主体与下游算法零改动。
#
# openclaw 形态：独立服务（HTTP / MCP，跨进程）。env 开关：
#   OPENCLAW_ENABLED=1                     打开真实抓取（默认关 → 行为与现在完全一致）
#   OPENCLAW_URL=http://127.0.0.1:8800     openclaw 服务地址
#   OPENCLAW_TIMEOUT=30
# 约定：启用但抓取失败/未实现 → 一律返回 None，调用方自动回退 CSV/stub，找货源不整体崩。
# ════════════════════════════════════════════════════════════════
def _openclaw_enabled() -> bool:
    return os.environ.get("OPENCLAW_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _openclaw_call(endpoint: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """统一调用 openclaw 服务（HTTP/MCP）。当前为预留骨架，永远返回 None。

    TODO(openclaw): 接入时在此实现真正的跨进程调用。HTTP 形态示例：
        import requests
        url = os.environ.get("OPENCLAW_URL", "").rstrip("/")
        if not url:
            return None
        timeout = int(os.environ.get("OPENCLAW_TIMEOUT", "30"))
        try:
            r = requests.post(f"{url}/{endpoint}", json=payload, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except Exception as e:                 # 超时/连接失败/非 2xx
            print(f"[openclaw] {endpoint} 调用失败，回退 CSV/stub: {e}")
            return None
    MCP 形态则换成对应的 client.call(endpoint, payload)。务必捕获异常并返回 None。
    """
    print(f"[sourcing_tools] openclaw 钩子尚未实现（endpoint={endpoint}）→ 回退 CSV/stub")
    return None


def _openclaw_search(
    keyword: str, max_price_cny: Optional[float], limit: int
) -> Optional[List[Dict[str, Any]]]:
    """openclaw 真实抓 1688 搜索结果（预留）。
    需返回与 _load_search_csv 同构的 product dict 列表（字段见 1688_search/_SCHEMA.md：
    product_id / title / price_cny / moq / supplier_name / location / image_url /
    sold_30d / weight_g ...）。未启用或失败 → None（调用方回退 CSV/stub）。
    """
    if not _openclaw_enabled():
        return None
    resp = _openclaw_call("search_1688", {
        "keyword": keyword, "max_price_cny": max_price_cny, "limit": limit,
    })
    if not resp:
        return None
    # TODO(openclaw): 把 openclaw 返回结构映射成上述 product schema
    return resp.get("products")


def _openclaw_fetch_detail(product_id: str) -> Optional[Dict[str, Any]]:
    """openclaw 真实抓 1688 商品详情（预留）。
    需返回与 parse_1688_product_detail 输出同构的 detail dict（price_tiers / moq /
    weight_g / supplier{name,years,repurchase_rate,is_factory,rating} / images /
    location / detail_url ...）。未启用或失败 → None（回退）。
    """
    if not _openclaw_enabled():
        return None
    resp = _openclaw_call("detail_1688", {"product_id": product_id})
    if not resp:
        return None
    # TODO(openclaw): 把 openclaw 返回结构映射成上述 detail schema
    return resp.get("detail")


# 工具注册器（模块单例）
sourcing_registry = ToolRegistry()


# ════════════════════════════════════════════════════════════════
# Tool 1: generate_1688_keywords
# 把俄语商品名 / 类目 转成中文采购搜索词
# ════════════════════════════════════════════════════════════════
@sourcing_registry.register(
    name="generate_1688_keywords",
    description=(
        "把目标商品（俄语名 + 类目）转换成 3-5 个中文采购关键词，"
        "用于后续在 1688 上搜索。会返回按精准度排序的关键词列表。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "product_name_ru": {"type": "string", "description": "商品俄语名或英文名"},
            "product_name_cn": {"type": "string", "description": "商品中文名（如已知）"},
            "category": {"type": "string", "description": "类目（中文或俄文）"},
        },
        "required": ["product_name_cn"],
    },
)
def generate_1688_keywords(
    product_name_cn: str,
    product_name_ru: str = "",
    category: str = "",
) -> Dict[str, Any]:
    """根据商品名生成中文采购关键词。

    当前为 stub：基于规则简单组合。
    后续可改为：调用一次轻量 LLM 翻译 + 行业词扩展。
    """
    base = product_name_cn.strip()
    keywords = [base]

    # 简单的同义扩展规则（实际应该用 LLM 或词库）
    expansions = {
        "玩具": ["儿童玩具", "益智玩具", "音乐玩具"],
        "方向盘": ["车载方向盘", "模拟驾驶", "宝宝方向盘"],
        "保温杯": ["真空杯", "不锈钢水壶", "便携水杯"],
        "服装": ["女装", "外贸服装", "厂家直销"],
    }
    for key, exts in expansions.items():
        if key in base:
            for ext in exts:
                kw = base.replace(key, ext) if key != base else ext
                if kw not in keywords:
                    keywords.append(kw)

    return {
        "keywords": keywords[:5],
        "primary": keywords[0],
        "source_input": {
            "product_name_cn": product_name_cn,
            "product_name_ru": product_name_ru,
            "category": category,
        },
        "note": "stub 实现，后续接入 LLM 翻译扩展",
    }


# ════════════════════════════════════════════════════════════════
# Tool 2: search_1688_products
# 在 1688 搜索商品列表
# ════════════════════════════════════════════════════════════════
@sourcing_registry.register(
    name="search_1688_products",
    description=(
        "在 1688 上搜索商品。返回最多 20 个商品的简要列表（标题、价格区间、MOQ、供应商）。"
        "可选用 max_price 过滤。如果某次搜索结果太少或质量不好，可以换一个关键词再次调用。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "keyword": {"type": "string", "description": "中文搜索关键词"},
            "max_price_cny": {"type": "number", "description": "最高单价（元），可选"},
            "limit": {"type": "integer", "description": "返回数量上限，默认 20"},
        },
        "required": ["keyword"],
    },
)
def search_1688_products(
    keyword: str,
    max_price_cny: Optional[float] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """1688 搜索 — 优先 openclaw 真实抓取（预留），否则读 CSV，再否则 stub。"""
    # ── 0) openclaw 真实抓取（预留钩子；默认 OPENCLAW_ENABLED 未设 → 跳过，行为不变）──
    oc_rows = _openclaw_search(keyword, max_price_cny, limit)
    if oc_rows:
        items = []
        for row in oc_rows:
            price = row.get("price_cny")
            if max_price_cny and price and price > max_price_cny:
                continue
            items.append(row)
            if len(items) >= limit:
                break
        return {
            "keyword": keyword,
            "total_results": len(items),
            "products": items,
            "data_source": "openclaw",
        }

    # ── 1) 尝试读 CSV ──
    csv_rows = _load_search_csv(keyword)
    if csv_rows:
        items = []
        for row in csv_rows:
            price = row.get("price_cny")
            if max_price_cny and price and price > max_price_cny:
                continue
            items.append(row)
            if len(items) >= limit:
                break
        return {
            "keyword": keyword,
            "total_results": len(items),
            "products": items,
            "data_source": "csv",
            "csv_path": str(SEARCH_CSV_DIR / f"{keyword}.csv"),
        }

    # ── 2) 回退到 stub ──
    base_price = max(10, len(keyword) * 3)
    items = []
    for i in range(min(limit, 8)):
        price = base_price + random.randint(-5, 30)
        if max_price_cny and price > max_price_cny:
            continue
        items.append({
            "product_id": f"1688_{abs(hash(keyword + str(i))) % 10**10}",
            "title": f"{keyword} 厂家直销 款式{i+1}",
            "price_cny": float(price),
            "moq": random.choice([1, 2, 5, 50, 100]),
            "supplier_name": f"义乌某某商行 #{i+1}",
            "location": random.choice(["浙江义乌", "广东深圳", "广东东莞", "浙江温州"]),
            "image_url": f"https://stub.example.com/img/{i+1}.jpg",
            "sold_30d": random.randint(50, 5000),
        })
    return {
        "keyword": keyword,
        "total_results": len(items),
        "products": items,
        "data_source": "stub",
        "note": f"未找到 {SEARCH_CSV_DIR}/{keyword}.csv，使用模拟数据。详见 _SCHEMA.md",
    }


# ════════════════════════════════════════════════════════════════
# Tool 3: parse_1688_product_detail
# 解析单个商品详情
# ════════════════════════════════════════════════════════════════
@sourcing_registry.register(
    name="parse_1688_product_detail",
    description=(
        "获取单个 1688 商品的详细信息（价格阶梯、规格、供应商年限、回头率、是否源头工厂等）。"
        "通常用于对前一步搜索结果里感兴趣的商品做深入了解。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "product_id": {"type": "string", "description": "search_1688_products 返回的 product_id"},
        },
        "required": ["product_id"],
    },
)
def parse_1688_product_detail(product_id: str) -> Dict[str, Any]:
    """1688 详情解析。
    优先级：
      0. openclaw 真实抓取（预留钩子；默认关，行为不变）
      1. data/raw/1688_detail/<product_id>.json
      2. data/raw/1688_search/*.csv 里的同 product_id 行 → 推断详情
      3. STUB（哈希种子）
    """
    # ── 0) openclaw 真实抓取（预留钩子；默认 OPENCLAW_ENABLED 未设 → 跳过）──
    oc_detail = _openclaw_fetch_detail(product_id)
    if oc_detail:
        oc_detail.setdefault("data_source", "openclaw")
        return oc_detail

    # ── 1) 真实详情 JSON ──
    real = _load_detail_json(product_id)
    if real:
        real["data_source"] = "json"
        return real

    # ── 2) 从已加载的搜索 CSV 里找同 product_id ──
    for keyword, rows in _search_cache.items():
        for row in rows:
            if row.get("product_id") == product_id:
                price = row.get("price_cny") or 25
                moq = row.get("moq") or 1
                return {
                    "product_id": product_id,
                    "title": row.get("title"),
                    "price_tiers": [
                        {"min_qty": moq, "price_cny": price},
                        {"min_qty": max(moq * 50, 100), "price_cny": round(price * 0.85, 2)},
                        {"min_qty": max(moq * 500, 1000), "price_cny": round(price * 0.65, 2)},
                    ],
                    "moq": moq,
                    "weight_g": row.get("weight_g") or 300,
                    "supplier": {
                        "name": row.get("supplier_name") or "未知",
                        "years": row.get("supplier_years") or 3,
                        "repurchase_rate": 0.30,  # CSV 通常没有，给中性值
                        "is_factory": row.get("is_factory") if row.get("is_factory") is not None else 0,
                        "rating": row.get("supplier_rating") or 4.5,
                    },
                    "images": [row.get("image_url")] if row.get("image_url") else [],
                    "location": row.get("location"),
                    "sold_30d": row.get("sold_30d"),
                    "detail_url": row.get("detail_url"),
                    "data_source": "csv_inferred",
                }

    # ── 3) 回退到 STUB ──
    seed = abs(hash(product_id)) % 10**8
    random.seed(seed)
    detail = {
        "product_id": product_id,
        "title": f"商品 {product_id[-6:]} 详细标题",
        "price_tiers": [
            {"min_qty": 1, "price_cny": round(20 + random.random() * 20, 2)},
            {"min_qty": 100, "price_cny": round(15 + random.random() * 15, 2)},
            {"min_qty": 1000, "price_cny": round(10 + random.random() * 10, 2)},
        ],
        "moq": random.choice([1, 2, 5, 50, 100]),
        "weight_g": random.randint(80, 800),
        "package_size_cm": f"{random.randint(10, 30)}x{random.randint(10, 30)}x{random.randint(5, 20)}",
        "supplier": {
            "name": f"供应商 #{seed % 1000}",
            "years": random.randint(1, 15),
            "repurchase_rate": round(random.uniform(0.05, 0.55), 2),
            "is_factory": random.choice([0, 1]),
            "rating": round(random.uniform(4.0, 5.0), 1),
        },
        "images": [f"https://stub.example.com/{product_id}/{i}.jpg" for i in range(3)],
        "data_source": "stub",
        "note": "未找到详情 JSON 也没有 CSV 行匹配，使用 stub",
    }
    random.seed()
    return detail


# ════════════════════════════════════════════════════════════════
# Tool 4: compare_product_similarity
# 比较两个商品是否同款
# ════════════════════════════════════════════════════════════════

# LLM 相似度打分的内存缓存，避免同 pair 重复调用
_sim_cache: Dict[str, float] = {}


def _llm_model_name() -> str:
    """当前 LLM 实际用的模型名（供 method 标签动态显示，避免写死过时的 qwen3.5）。"""
    try:
        from agents.ollama_client import get_client
        return getattr(get_client(), "model", "llm") or "llm"
    except Exception:
        return "llm"


def _ngram_similarity(a: str, b: str, n: int = 2) -> float:
    """字符 n-gram Jaccard 相似度，用于 fallback。"""
    def ngrams(s: str) -> set:
        s = s.replace(" ", "")
        return {s[i:i+n] for i in range(len(s) - n + 1)} if len(s) >= n else set(s)
    sa, sb = ngrams(a), ngrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _llm_similarity(target: str, candidate: str) -> Optional[float]:
    """调统一 LLM 客户端做语义相似度打分，返回 0-1 float，失败返回 None。"""
    cache_key = f"{target}|||{candidate}"
    if cache_key in _sim_cache:
        return _sim_cache[cache_key]

    prompt = (
        "判断两个商品标题描述的是否为同款或高度相似的商品。\n"
        f"商品A：{target}\n"
        f"商品B：{candidate}\n\n"
        "只输出 0.00~1.00 之间的小数，代表相似度（1.00=完全相同类型和规格，0.00=完全不同类目）。"
        "不要输出任何其他内容。"
    )
    try:
        # 走统一 client (provider 无关 + 限流), 用一个轻量 chat 调用
        from agents.ollama_client import get_client
        client = get_client()
        out = client.chat(prompt, temperature=0.0, max_tokens=10)
        raw = (out.get("content") or "").strip()
        # 从回复中提取第一个浮点数
        import re as _re
        m = _re.search(r"(\d+\.?\d*)", raw)
        if m:
            val = float(m.group(1))
            # 如果 LLM 输出的是 0-100 范围则归一化
            if val > 1.0:
                val = val / 100.0
            val = max(0.0, min(1.0, val))
            _sim_cache[cache_key] = val
            return val
    except Exception:
        pass
    return None


@sourcing_registry.register(
    name="compare_product_similarity",
    description=(
        "比较 1688 候选商品和目标商品的相似度，返回 0-1 的相似度分数。"
        "分数越高表示越接近同款。优先使用 LLM 语义理解打分，回退到 n-gram 文本相似度。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "target_title": {"type": "string", "description": "目标商品标题（Ozon 上的）"},
            "candidate_title": {"type": "string", "description": "1688 候选商品标题"},
            "target_image_url": {"type": "string", "description": "目标商品图片 URL，可选"},
            "candidate_image_url": {"type": "string", "description": "候选商品图片 URL，可选"},
        },
        "required": ["target_title", "candidate_title"],
    },
)
def compare_product_similarity(
    target_title: str,
    candidate_title: str,
    target_image_url: str = "",
    candidate_image_url: str = "",
) -> Dict[str, Any]:
    """商品相似度：优先 LLM 语义打分，fallback n-gram Jaccard。"""
    llm_score = _llm_similarity(target_title, candidate_title)

    if llm_score is not None:
        score = max(0.0, min(1.0, llm_score))
        method = f"llm_semantic ({_llm_model_name()})"
        note = "LLM 语义理解打分，结果已缓存避免重复调用"
    else:
        # fallback: 双 n-gram (bigram + trigram) 平均
        bi = _ngram_similarity(target_title, candidate_title, n=2)
        tri = _ngram_similarity(target_title, candidate_title, n=3)
        score = (bi * 0.6 + tri * 0.4)
        method = "ngram_text (fallback)"
        note = "LLM 不可用，使用 bigram+trigram Jaccard"

    return {
        "similarity_score": round(score, 3),
        "match_level": "high" if score >= 0.7 else ("medium" if score >= 0.4 else "low"),
        "method": method,
        "note": note,
    }


# ════════════════════════════════════════════════════════════════
# Tool 5: evaluate_supplier
# 评估供应商风险
# ════════════════════════════════════════════════════════════════
@sourcing_registry.register(
    name="evaluate_supplier",
    description=(
        "评估一个供应商的综合风险，返回 0-100 的供应商分数。"
        "考虑年限、回头率、是否源头工厂、评分等维度。分数越高越靠谱。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "years": {"type": "integer", "description": "经营年限"},
            "repurchase_rate": {"type": "number", "description": "回头率 0-1"},
            "is_factory": {"type": "integer", "description": "是否源头工厂 0/1"},
            "rating": {"type": "number", "description": "评分 0-5"},
        },
        "required": ["years"],
    },
)
def evaluate_supplier(
    years: int,
    repurchase_rate: float = 0.0,
    is_factory: int = 0,
    rating: float = 4.5,
) -> Dict[str, Any]:
    """供应商综合评分 — 真实计算规则。"""
    years_score = min(years * 5, 35)              # 满分 35
    repurchase_score = min(repurchase_rate * 100, 25)  # 满分 25
    factory_score = 20 if is_factory else 5       # 20 or 5
    rating_score = max(0, (rating - 3) * 10)      # 满分 20

    total = years_score + repurchase_score + factory_score + rating_score

    risk_flags = []
    if years < 2:
        risk_flags.append("供应商年限较短")
    if repurchase_rate < 0.15:
        risk_flags.append("回头率偏低")
    if not is_factory:
        risk_flags.append("非源头工厂，可能是贸易商")
    if rating < 4.5:
        risk_flags.append("评分偏低")

    return {
        "supplier_score": round(total, 1),
        "breakdown": {
            "years_score": years_score,
            "repurchase_score": round(repurchase_score, 1),
            "factory_score": factory_score,
            "rating_score": round(rating_score, 1),
        },
        "risk_flags": risk_flags,
        "level": "A" if total >= 80 else ("B" if total >= 60 else "C"),
    }


# ════════════════════════════════════════════════════════════════
# Tool 6: calculate_profit
# 利润计算（真实公式，不走 LLM）
# ════════════════════════════════════════════════════════════════
@sourcing_registry.register(
    name="calculate_profit",
    description=(
        "根据采购价、目标售价、重量计算 Ozon 销售的预估毛利和毛利率。"
        "已包含国内物流、头程物流、平台佣金、汇率损耗、广告预留、退货损耗。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "purchase_price_cny": {"type": "number", "description": "1688 采购价（元）"},
            "sell_price_rub": {"type": "number", "description": "Ozon 售价（卢布）"},
            "weight_g": {"type": "number", "description": "商品重量（克）"},
            "commission_rate": {"type": "number", "description": "平台佣金率，默认 0.15"},
        },
        "required": ["purchase_price_cny", "sell_price_rub", "weight_g"],
    },
)
def calculate_profit(
    purchase_price_cny: float,
    sell_price_rub: float,
    weight_g: float,
    commission_rate: float = 0.15,
) -> Dict[str, Any]:
    """利润计算 — 委托给 services.profit_calculator（确定性服务）。"""
    from services.profit_calculator import calculate_profit as _calc
    return _calc(
        purchase_price_cny=purchase_price_cny,
        sell_price_rub=sell_price_rub,
        weight_g=weight_g,
        commission_rate=commission_rate,
    )


# ════════════════════════════════════════════════════════════════
# Tool 7: rank_sourcing_candidates
# 综合排序
# ════════════════════════════════════════════════════════════════
@sourcing_registry.register(
    name="rank_sourcing_candidates",
    description=(
        "对多个候选货源按综合分排序。综合分 = 相似度 * 0.3 + 供应商分 * 0.3 + 利润率 * 0.4。"
        "返回带 rank 字段的排序后列表。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "candidates": {
                "type": "array",
                "description": "候选数组。每项必须包含 similarity_score / supplier_score / profit_rate",
            },
        },
        "required": ["candidates"],
    },
)
def rank_sourcing_candidates(candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
    """综合排序 — 真实加权。"""
    if not candidates:
        return {"ranked": [], "count": 0}

    for c in candidates:
        sim = c.get("similarity_score", 0) or 0
        sup = (c.get("supplier_score", 0) or 0) / 100  # 归一化
        prof = c.get("profit_rate", 0) or 0
        c["final_score"] = round(sim * 0.3 + sup * 0.3 + prof * 0.4, 4)

    ranked = sorted(candidates, key=lambda x: x["final_score"], reverse=True)
    for i, c in enumerate(ranked):
        c["rank"] = i + 1

    return {
        "ranked": ranked,
        "count": len(ranked),
        "formula": "sim*0.3 + sup_normalized*0.3 + profit_rate*0.4",
    }


# ════════════════════════════════════════════════════════════════
# Tool 8: save_sourcing_result
# 保存到 supplier_candidate 表
# ════════════════════════════════════════════════════════════════
def make_save_tool(db_path: str):
    """工厂函数：因为需要 db_path，所以延迟绑定。"""

    @sourcing_registry.register(
        name="save_sourcing_result",
        description=(
            "把最终选定的货源候选列表保存到数据库。在 Final Answer 之前调用一次。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "当前任务 ID"},
                "candidates": {"type": "array", "description": "最终候选列表（rank 已排好）"},
                "decision": {"type": "string", "description": "整体决策结论"},
            },
            "required": ["task_id", "candidates"],
        },
    )
    def save_sourcing_result(
        task_id: str,
        candidates: List[Dict[str, Any]],
        decision: str = "",
    ) -> Dict[str, Any]:
        """写入 supplier_candidate 表。
        若 final_score / profit_score 缺失，自动用 rank_sourcing_candidates 同款公式补算。
        """
        import json as _json
        conn = sqlite3.connect(db_path)
        try:
            saved = 0
            for c in candidates:
                # 自动补算缺失字段（兼容 LLM 没传过来的情况）
                sim = c.get("similarity_score") or 0
                sup = c.get("supplier_score") or 0
                prof = c.get("profit_rate") or 0
                if c.get("final_score") is None:
                    c["final_score"] = round(sim * 0.3 + (sup / 100.0) * 0.3 + prof * 0.4, 4)
                if c.get("profit_score") is None:
                    # profit_score: 把 profit_rate 归一到 0-100 便于和别的分对齐
                    c["profit_score"] = round(min(max(prof, 0), 1.0) * 100, 1)

                conn.execute(
                    """
                    INSERT INTO supplier_candidate
                      (task_id, candidate_id, supplier_name, product_title, product_url,
                       purchase_price_cny, moq, location, supplier_years,
                       similarity_score, supplier_score, profit_score, final_score,
                       estimated_profit_rate, estimated_profit_cny,
                       rank_no, recommendation, risk_points, raw_json, status)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'shortlisted')
                    """,
                    (
                        task_id,
                        c.get("candidate_id"),
                        c.get("supplier_name"),
                        c.get("product_title"),
                        c.get("product_url"),
                        c.get("purchase_price_cny"),
                        c.get("moq"),
                        c.get("location"),
                        c.get("supplier_years"),
                        c.get("similarity_score"),
                        c.get("supplier_score"),
                        c.get("profit_score"),
                        c.get("final_score"),
                        c.get("profit_rate"),
                        c.get("profit_cny"),
                        c.get("rank"),
                        c.get("recommendation", ""),
                        _json.dumps(c.get("risk_points", []), ensure_ascii=False),
                        _json.dumps(c, ensure_ascii=False),
                    ),
                )
                saved += 1
            conn.commit()
        finally:
            conn.close()

        return {
            "ok": True,
            "saved_count": saved,
            "task_id": task_id,
            "decision": decision,
            "auto_filled": "final_score/profit_score 缺失字段已自动补算",
        }

    return save_sourcing_result
