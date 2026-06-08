# -*- coding: utf-8 -*-
"""
Seerfar CSV → 数据库导入器

支持 4 种 CSV（Brand / Shop 报表暂不识别，详见 docs/DATA_SOURCES.md）：
  - Seerfar-CategoryReport*.csv  → category_daily（L3 类目，30 天窗口聚合值）
  - Seerfar-Product*.csv         → seller_top100_daily（实为 SKU 榜，非店铺榜）
  - Seerfar-Market*.csv          → category_keyword_daily（类目级搜索词）
  - Seerfar-Hashtag*.csv         → category_keyword_daily（标签词，与搜索词混表）

CSV 文件命名约定（从中提取 snapshot_date）：
  Seerfar-<Type><YYYYMMDD>_<N>.csv

调用示例：
    from services.seerfar_importer import SeerfarImporter
    imp = SeerfarImporter(db_path="data/seerfar.db")
    imp.import_csv(Path("Seerfar-CategoryReport20260522_200.csv"))
"""
import csv
import hashlib
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


# ════════════════════════════════════════════════════════════════
# 值解析器（处理 Seerfar 特殊格式）
# ════════════════════════════════════════════════════════════════
def parse_currency(v: str) -> Optional[float]:
    """5887298435₽ → 5887298435.0"""
    if v is None or v == "" or v == "-":
        return None
    s = str(v).replace(",", "").replace("₽", "").replace("¥", "").strip()
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def parse_percent(v: str) -> Optional[float]:
    """'2%' → 0.02   '41.27%' → 0.4127"""
    if v is None or v == "" or v == "-":
        return None
    s = str(v).replace(",", "").strip()
    if s.endswith("%"):
        try:
            return round(float(s[:-1]) / 100, 6)
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_weight_g(v: str) -> Optional[float]:
    """'414 g' → 414.0    '1.5 kg' → 1500.0"""
    if v is None or v == "" or v == "-":
        return None
    s = str(v).strip().lower()
    m = re.match(r"^(-?[\d.]+)\s*(kg|g|克)?$", s)
    if not m:
        return None
    try:
        val = float(m.group(1))
        unit = m.group(2) or "g"
        if unit == "kg":
            val *= 1000
        return val
    except ValueError:
        return None


def parse_volume_l(v: str) -> Optional[float]:
    """'3.278 L' → 3.278   '500 ml' → 0.5"""
    if v is None or v == "" or v == "-":
        return None
    s = str(v).strip().lower()
    m = re.match(r"^(-?[\d.]+)\s*(l|ml|升)?$", s)
    if not m:
        return None
    try:
        val = float(m.group(1))
        unit = m.group(2) or "l"
        if unit == "ml":
            val /= 1000
        return val
    except ValueError:
        return None


def parse_int(v: str) -> Optional[int]:
    """'127884' → 127884   '127,884' → 127884"""
    if v is None or v == "" or v == "-":
        return None
    s = str(v).replace(",", "").strip()
    try:
        return int(float(s))
    except ValueError:
        return None


def parse_float(v: str) -> Optional[float]:
    """通用浮点"""
    if v is None or v == "" or v == "-":
        return None
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse_str(v: str) -> Optional[str]:
    """字符串：去首尾空白，空串→None"""
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def parse_cn_name(v: str) -> Optional[str]:
    """从 '裤子\nБрюки' 提取 '裤子'，从纯中文返回原样。"""
    if v is None:
        return None
    parts = str(v).strip().split("\n")
    return parts[0].strip() if parts and parts[0].strip() else None


def parse_ru_name(v: str) -> Optional[str]:
    """从 '裤子\nБрюки' 提取 'Брюки'，没有俄文返回 None。"""
    if v is None:
        return None
    parts = str(v).strip().split("\n")
    return parts[1].strip() if len(parts) >= 2 and parts[1].strip() else None


# ════════════════════════════════════════════════════════════════
# 列名映射定义（中文 CSV 列名 → DB 字段 + 解析器）
# ════════════════════════════════════════════════════════════════

# category_daily（CategoryReport）
CATEGORY_DAILY_MAP: List[Tuple[str, str, Callable]] = [
    ("类目",         "category_name",            parse_cn_name),
    ("销售方式",     "sales_mode",               parse_str),
    ("销售额",       "revenue",                  parse_currency),
    ("销售额增长率", "revenue_growth_rate",      parse_percent),
    ("跨境商品份额", "cross_border_share",       parse_percent),
    ("销售额占比",   "revenue_share",            parse_percent),
    ("销量",         "sales",                    parse_int),
    ("销量增长率",   "sales_growth_rate",        parse_percent),
    ("平均价格",     "avg_price",                parse_currency),
    ("平均销售额",   "avg_revenue",              parse_currency),
    ("平均销量",     "avg_sales",                parse_float),
    ("竞对数",       "rival_count",              parse_int),
    ("竞品数",       "product_count",            parse_int),
    ("品牌数量",     "brand_count",              parse_int),
    ("转换集中度",   "conversion_concentration", parse_percent),
    ("退货取消率",   "return_rate",              parse_percent),
    ("平均评分",     "avg_rating",               parse_float),
    ("平均评论数",   "avg_review_count",         parse_float),
    ("季节性",       "seasonality",              parse_str),
    ("季节性系数",   "seasonality_coefficient",  parse_str),   # "旺季 1.38" 含文本，原样保留
    ("平均重量",     "avg_weight",               parse_weight_g),
    ("平均体积",     "avg_volume",               parse_volume_l),
]

# seller_top100_daily（Product*.csv）
SELLER_TOP100_MAP: List[Tuple[str, str, Callable]] = [
    ("排名",         "rank_no",                  parse_int),
    ("主图",         "main_image",               parse_str),
    ("标题",         "title",                    parse_str),
    ("详情页地址",   "detail_url",               parse_str),
    ("SKU",          "sku",                      parse_str),
    ("品牌",         "brand",                    parse_str),
    ("类目",         "category_name",            parse_cn_name),
    ("销售方式",     "sales_mode",               parse_str),
    ("售价",         "price",                    parse_currency),
    ("销量",         "sales",                    parse_int),
    ("销售额",       "revenue",                  parse_currency),
    ("销量增长率",   "sales_growth_rate",        parse_percent),
    ("销售额增长率", "revenue_growth_rate",      parse_percent),
    ("毛利率",       "gross_margin",             parse_percent),
    ("展示总数",     "impression_total",         parse_int),
    ("曝光量",       "exposure",                 parse_int),
    ("产品卡浏览量", "pdp_views",                parse_int),
    ("加购率",       "add_to_cart_rate",         parse_percent),
    ("订单转化率",   "order_conversion_rate",    parse_percent),
    ("广告费用份额", "ad_cost_share",            parse_percent),
    ("退货取消率",   "return_rate",              parse_percent),
    ("错失销售额",   "lost_revenue",             parse_currency),
    ("变体数",       "variant_count",            parse_int),
    ("评论数",       "review_count",             parse_int),
    ("评分",         "rating",                   parse_float),
    ("上架时间",     "listed_at",                parse_str),  # "2026-02-20\n3 个月"
    ("重量",         "weight",                   parse_weight_g),
    ("体积",         "volume",                   parse_volume_l),
    ("店铺",         "shop",                     parse_str),
    ("卖家类型",     "seller_type",              parse_str),
    ("配送方式",     "shipping",                 parse_str),
    ("Q&A",          "qa_text",                  parse_str),
]

# category_keyword_daily（Market*.csv）
CATEGORY_KEYWORD_MAP: List[Tuple[str, str, Callable]] = [
    ("排名",             "rank_no",                  parse_int),
    ("关键词",           "keyword",                  parse_str),   # 不拆分中俄
    ("类目",             "category_name",            parse_cn_name),
    ("关键词相关产品",   "related_products",         parse_str),
    ("平均价格",         "avg_price",                parse_currency),
    ("销量",             "sales",                    parse_int),
    ("销售额",           "revenue",                  parse_currency),
    ("月搜热度",         "monthly_search_heat",      parse_int),
    ("月搜增长",         "monthly_search_growth",    parse_percent),
    ("商品数",           "goods_count",              parse_int),
    ("竞对数",           "rival_count",              parse_int),
    ("竞品数",           "product_count",            parse_int),
    ("评论数",           "review_count",             parse_int),
    ("评分",             "rating",                   parse_float),
    ("市场空间",         "market_space",             parse_float),
    ("商品可见度",       "visibility",               parse_float),
    ("转化集中度",       "conversion_concentration", parse_percent),
    ("退货取消率",       "return_rate",              parse_percent),
    ("重量",             "weight",                   parse_weight_g),
    ("体积",             "volume",                   parse_volume_l),
]


# Hashtag CSV 列结构和 Market 不同：没有 月搜热度/月搜增长/商品数/市场空间/商品可见度。
# 复用 category_keyword_daily 表，缺的字段写 None；keyword 字段就是 "#大码" 这种标签词。
# 之后查询时通过 `keyword LIKE '#%'` 区分标签词 vs 搜索词。
CATEGORY_HASHTAG_MAP: List[Tuple[str, str, Callable]] = [
    ("排名",             "rank_no",                  parse_int),
    ("标签词",           "keyword",                  parse_str),
    ("类目",             "category_name",            parse_cn_name),
    ("标签词相关产品",   "related_products",         parse_str),
    ("平均价格",         "avg_price",                parse_currency),
    ("销量",             "sales",                    parse_int),
    ("销售额",           "revenue",                  parse_currency),
    ("竞对数",           "rival_count",              parse_int),
    ("竞品数",           "product_count",            parse_int),
    ("评论数",           "review_count",             parse_int),
    ("评分",             "rating",                   parse_float),
    ("转换集中度",       "conversion_concentration", parse_percent),
    ("退货取消率",       "return_rate",              parse_percent),
    ("重量",             "weight",                   parse_weight_g),
    ("体积",             "volume",                   parse_volume_l),
]


# ════════════════════════════════════════════════════════════════
# 主导入器
# ════════════════════════════════════════════════════════════════
class SeerfarImporter:
    """读 CSV → 解析 → 写数据库 → 更新 raw_import_file。"""

    def __init__(self, db_path: str, platform: str = "OZON"):
        self.db_path = db_path
        self.platform = platform

    # ───── 工具：从文件名解析 snapshot_date ─────
    @staticmethod
    def extract_date_from_filename(filename: str) -> str:
        """Seerfar-CategoryReport20260522_200.csv → '2026-05-22'"""
        m = re.search(r"(20\d{2})(\d{2})(\d{2})", filename)
        if m:
            return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        return date.today().isoformat()

    # ───── 工具：自动识别文件类型 ─────
    @staticmethod
    def detect_type(filename: str) -> Optional[str]:
        """根据文件名识别数据类型。"""
        name = filename.lower()
        if "categoryreport" in name:
            return "category_daily"
        if "product" in name:
            return "seller_top100"
        if "market" in name:
            return "category_keyword"
        if "hashtag" in name:
            return "category_hashtag"   # 导入 → category_keyword_daily（与 Market 搜索词混表）
        return None

    # ───── 工具：根据 cn_title 反查 category_id ─────
    def lookup_category_id(self, cn_name: str, cache: Dict[str, Optional[str]]) -> Optional[str]:
        """从 category_tree 找最匹配的 category_id。
        命中策略：
          1. 精确匹配 cn_title
          2. 若多条，优先取 level 大的（L3 优先于 L2/L1）
        缓存以避免重复查询。
        """
        if not cn_name:
            return None
        if cn_name in cache:
            return cache[cn_name]
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT category_id, level FROM category_tree "
                "WHERE platform=? AND cn_title=? ORDER BY level DESC",
                (self.platform, cn_name),
            ).fetchall()
        finally:
            conn.close()
        result = rows[0][0] if rows else None
        cache[cn_name] = result
        return result

    # ───── 文件级入口 ─────
    def import_csv(self, csv_path: Path, snapshot_date: Optional[str] = None) -> Dict[str, Any]:
        """根据文件名自动选择导入器。返回 {data_type, snapshot_date, total_rows, inserted, skipped, errors}"""
        data_type = self.detect_type(csv_path.name)
        if not data_type:
            return {"data_type": "unknown", "error": f"未识别的文件类型: {csv_path.name}"}

        sdate = snapshot_date or self.extract_date_from_filename(csv_path.name)

        if data_type == "category_daily":
            return self._import_category_daily(csv_path, sdate)
        elif data_type == "seller_top100":
            return self._import_seller_top100(csv_path, sdate)
        elif data_type == "category_keyword":
            return self._import_category_keyword(csv_path, sdate)
        elif data_type == "category_hashtag":
            return self._import_category_hashtag(csv_path, sdate)
        return {"error": "unknown data_type"}

    # ───── 通用：读 CSV + 列映射 ─────
    @staticmethod
    def _read_rows(csv_path: Path, col_map: List[Tuple[str, str, Callable]]) -> List[Dict[str, Any]]:
        """读 CSV 并按列映射转换为 dict 列表。"""
        out = []
        with csv_path.open("r", encoding="utf-8-sig") as fp:
            reader = csv.DictReader(fp)
            # 兼容：移除 BOM 已经被 utf-8-sig 处理
            # 但有时 DictReader 仍可能识别异常，做一次首列名清洗
            fieldnames = [f.lstrip("﻿") for f in (reader.fieldnames or [])]
            reader.fieldnames = fieldnames

            for raw in reader:
                # 兼容首列 BOM 残留
                clean = {(k.lstrip("﻿") if k else k): v for k, v in raw.items()}
                row = {}
                # 保存原始 cn/ru name（如果是 category 列）
                row["_raw_cn"] = parse_cn_name(clean.get("类目", "") or clean.get("关键词", ""))
                row["_raw_ru"] = parse_ru_name(clean.get("类目", "") or clean.get("关键词", ""))
                for cn_col, db_col, parser in col_map:
                    row[db_col] = parser(clean.get(cn_col))
                out.append(row)
        return out

    # ───── raw_import_file 记录 ─────
    def _record_import(
        self, conn, csv_path: Path, data_type: str, snapshot_date: str,
        row_count: int, status: str, error_message: str = "",
    ) -> int:
        """写入 raw_import_file，返回 id 用于关联 raw_file_id。"""
        try:
            file_hash = hashlib.md5(csv_path.read_bytes()).hexdigest()
        except Exception:
            file_hash = ""
        cur = conn.execute(
            """
            INSERT INTO raw_import_file
              (file_name, file_path, file_hash, platform, data_type,
               snapshot_date, row_count, status, error_message)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (csv_path.name, str(csv_path), file_hash, self.platform, data_type,
             snapshot_date, row_count, status, error_message),
        )
        return cur.lastrowid

    def _purge_prior_imports(self, conn, table: str, data_type: str, current_raw_id: int) -> int:
        """幂等：重导【同一文件】(按 file_hash + data_type) 前，删掉它上次导入留下的所有行。

        按 raw_file_id 关联删，所以：
          - 含未匹配类目(category_id NULL/空串)的行也一起清，根治 INSERT OR REPLACE 对 NULL
            不去重、未匹配行每次重导累积的脏数据；
          - data_type 区分，Market(category_keyword) 与 Hashtag(category_hashtag) 共表也互不误删；
          - 只删这个文件自己的历史行，不碰别的文件/数据源。
        返回删除涉及的历史导入条数。
        """
        cur = conn.execute("SELECT file_hash FROM raw_import_file WHERE id=?", (current_raw_id,)).fetchone()
        file_hash = cur[0] if cur else None
        if not file_hash:
            return 0
        prior = [r[0] for r in conn.execute(
            "SELECT id FROM raw_import_file WHERE platform=? AND data_type=? AND file_hash=? AND id<>?",
            (self.platform, data_type, file_hash, current_raw_id),
        ).fetchall()]
        if prior:
            ph = ",".join("?" * len(prior))
            conn.execute(f"DELETE FROM {table} WHERE raw_file_id IN ({ph})", prior)
        return len(prior)

    # ════════════════════════════════════════════════
    # category_daily
    # ════════════════════════════════════════════════
    def _import_category_daily(self, csv_path: Path, snapshot_date: str) -> Dict[str, Any]:
        rows = self._read_rows(csv_path, CATEGORY_DAILY_MAP)
        inserted = 0
        unmatched_cats: List[str] = []
        cache: Dict[str, Optional[str]] = {}

        conn = sqlite3.connect(self.db_path)
        try:
            raw_id = self._record_import(conn, csv_path, "category_daily", snapshot_date, len(rows), "running")
            self._purge_prior_imports(conn, "category_daily", "category_daily", raw_id)

            for row in rows:
                cn = row["_raw_cn"]
                category_id = self.lookup_category_id(cn, cache)
                if not category_id:
                    unmatched_cats.append(cn or "?")
                    # 即使没匹配上也插入，category_id 为 NULL，至少保留原始数据
                cols = [c[1] for c in CATEGORY_DAILY_MAP]
                values = [row[c] for c in cols]
                placeholders = ",".join(["?"] * (len(cols) + 4))
                try:
                    conn.execute(
                        f"INSERT OR REPLACE INTO category_daily "
                        f"(platform, snapshot_date, category_id, raw_file_id, {','.join(cols)}) "
                        f"VALUES ({placeholders})",
                        [self.platform, snapshot_date, category_id, raw_id] + values,
                    )
                    inserted += 1
                except sqlite3.Error as e:
                    print(f"[import] category row 失败: {cn} - {e}")

            conn.execute(
                "UPDATE raw_import_file SET status=?, row_count=? WHERE id=?",
                ("success" if inserted else "partial", inserted, raw_id),
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "data_type": "category_daily",
            "snapshot_date": snapshot_date,
            "file": csv_path.name,
            "total_rows": len(rows),
            "inserted": inserted,
            "unmatched_categories": list(set(unmatched_cats))[:20],
            "unmatched_count": len(unmatched_cats),
        }

    # ════════════════════════════════════════════════
    # seller_top100_daily
    # ════════════════════════════════════════════════
    def _import_seller_top100(self, csv_path: Path, snapshot_date: str) -> Dict[str, Any]:
        rows = self._read_rows(csv_path, SELLER_TOP100_MAP)
        inserted = 0
        unmatched_cats: List[str] = []
        cache: Dict[str, Optional[str]] = {}

        conn = sqlite3.connect(self.db_path)
        try:
            raw_id = self._record_import(conn, csv_path, "seller_top100", snapshot_date, len(rows), "running")
            # 幂等：先删本文件上次导入的所有行（含未匹配类目，根治重导累积）
            self._purge_prior_imports(conn, "seller_top100_daily", "seller_top100", raw_id)

            # 再按"同日期同类目"清一次：覆盖"换文件名/换内容但同类目"的旧数据（matched 行）
            # 简化：先 DELETE 同日期同类目的数据，再插入
            cat_to_delete: set = set()
            for row in rows:
                cn = row["_raw_cn"]
                cid = self.lookup_category_id(cn, cache)
                if cid:
                    cat_to_delete.add(cid)
            for cid in cat_to_delete:
                conn.execute(
                    "DELETE FROM seller_top100_daily WHERE platform=? AND snapshot_date=? AND category_id=?",
                    (self.platform, snapshot_date, cid),
                )

            for row in rows:
                cn = row["_raw_cn"]
                category_id = self.lookup_category_id(cn, cache)
                if not category_id:
                    unmatched_cats.append(cn or "?")
                    # 仍要导入，category_id 用空串
                    category_id = ""
                cols = [c[1] for c in SELLER_TOP100_MAP]
                values = [row[c] for c in cols]
                placeholders = ",".join(["?"] * (len(cols) + 4))
                try:
                    conn.execute(
                        f"INSERT INTO seller_top100_daily "
                        f"(platform, snapshot_date, category_id, raw_file_id, {','.join(cols)}) "
                        f"VALUES ({placeholders})",
                        [self.platform, snapshot_date, category_id, raw_id] + values,
                    )
                    inserted += 1
                except sqlite3.Error as e:
                    print(f"[import] top100 row 失败 (sku={row.get('sku')}): {e}")

            conn.execute(
                "UPDATE raw_import_file SET status=?, row_count=? WHERE id=?",
                ("success" if inserted else "partial", inserted, raw_id),
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "data_type": "seller_top100",
            "snapshot_date": snapshot_date,
            "file": csv_path.name,
            "total_rows": len(rows),
            "inserted": inserted,
            "unmatched_categories": list(set(unmatched_cats))[:20],
            "unmatched_count": len(unmatched_cats),
        }

    # ════════════════════════════════════════════════
    # category_keyword_daily
    # ════════════════════════════════════════════════
    def _import_category_keyword(self, csv_path: Path, snapshot_date: str) -> Dict[str, Any]:
        rows = self._read_rows(csv_path, CATEGORY_KEYWORD_MAP)
        inserted = 0
        unmatched_cats: List[str] = []
        cache: Dict[str, Optional[str]] = {}

        conn = sqlite3.connect(self.db_path)
        try:
            raw_id = self._record_import(conn, csv_path, "category_keyword", snapshot_date, len(rows), "running")
            self._purge_prior_imports(conn, "category_keyword_daily", "category_keyword", raw_id)

            # 同样：先按类目+日期清空，再插入
            cat_to_delete: set = set()
            for row in rows:
                cn = row["_raw_cn"]
                cid = self.lookup_category_id(cn, cache)
                if cid:
                    cat_to_delete.add(cid)
            for cid in cat_to_delete:
                conn.execute(
                    "DELETE FROM category_keyword_daily WHERE platform=? AND snapshot_date=? AND category_id=?",
                    (self.platform, snapshot_date, cid),
                )

            for row in rows:
                cn = row["_raw_cn"]
                category_id = self.lookup_category_id(cn, cache)
                if not category_id:
                    unmatched_cats.append(cn or "?")
                    category_id = ""
                cols = [c[1] for c in CATEGORY_KEYWORD_MAP]
                values = [row[c] for c in cols]
                placeholders = ",".join(["?"] * (len(cols) + 4))
                try:
                    conn.execute(
                        f"INSERT INTO category_keyword_daily "
                        f"(platform, snapshot_date, category_id, raw_file_id, {','.join(cols)}) "
                        f"VALUES ({placeholders})",
                        [self.platform, snapshot_date, category_id, raw_id] + values,
                    )
                    inserted += 1
                except sqlite3.Error as e:
                    print(f"[import] keyword row 失败 (kw={row.get('keyword')}): {e}")

            conn.execute(
                "UPDATE raw_import_file SET status=?, row_count=? WHERE id=?",
                ("success" if inserted else "partial", inserted, raw_id),
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "data_type": "category_keyword",
            "snapshot_date": snapshot_date,
            "file": csv_path.name,
            "total_rows": len(rows),
            "inserted": inserted,
            "unmatched_categories": list(set(unmatched_cats))[:20],
            "unmatched_count": len(unmatched_cats),
        }

    # ════════════════════════════════════════════════
    # category_hashtag → 复用 category_keyword_daily 表
    # ════════════════════════════════════════════════
    def _import_category_hashtag(self, csv_path: Path, snapshot_date: str) -> Dict[str, Any]:
        """
        Hashtag CSV 比 Market 少 5 列（月搜热度/月搜增长/商品数/市场空间/商品可见度），
        但表结构一样可以复用 —— 缺的字段写 None。
        keyword 列写 '#大码' 这种带 # 的原值，下游用 keyword LIKE '#%' 区分标签 vs 搜索词。

        与 _import_category_keyword 不同的删除策略：
          为避免误删同日的搜索关键词，仅删除"上一次本类目 hashtag 行"
          （keyword LIKE '#%' AND category_id=? AND snapshot_date=?）
        """
        rows = self._read_rows(csv_path, CATEGORY_HASHTAG_MAP)
        inserted = 0
        unmatched_cats: List[str] = []
        cache: Dict[str, Optional[str]] = {}

        conn = sqlite3.connect(self.db_path)
        try:
            raw_id = self._record_import(conn, csv_path, "category_hashtag", snapshot_date, len(rows), "running")
            self._purge_prior_imports(conn, "category_keyword_daily", "category_hashtag", raw_id)

            cat_to_delete: set = set()
            for row in rows:
                cid = self.lookup_category_id(row["_raw_cn"], cache)
                if cid:
                    cat_to_delete.add(cid)
            for cid in cat_to_delete:
                conn.execute(
                    "DELETE FROM category_keyword_daily "
                    "WHERE platform=? AND snapshot_date=? AND category_id=? AND keyword LIKE '#%'",
                    (self.platform, snapshot_date, cid),
                )

            map_cols = [c[1] for c in CATEGORY_HASHTAG_MAP]
            for row in rows:
                cn = row["_raw_cn"]
                category_id = self.lookup_category_id(cn, cache)
                if not category_id:
                    unmatched_cats.append(cn or "?")
                    category_id = ""
                values = [row[c] for c in map_cols]
                placeholders = ",".join(["?"] * (len(map_cols) + 4))
                try:
                    conn.execute(
                        f"INSERT INTO category_keyword_daily "
                        f"(platform, snapshot_date, category_id, raw_file_id, {','.join(map_cols)}) "
                        f"VALUES ({placeholders})",
                        [self.platform, snapshot_date, category_id, raw_id] + values,
                    )
                    inserted += 1
                except sqlite3.Error as e:
                    print(f"[import] hashtag row 失败 (tag={row.get('keyword')}): {e}")

            conn.execute(
                "UPDATE raw_import_file SET status=?, row_count=? WHERE id=?",
                ("success" if inserted else "partial", inserted, raw_id),
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "data_type": "category_hashtag",
            "snapshot_date": snapshot_date,
            "file": csv_path.name,
            "total_rows": len(rows),
            "inserted": inserted,
            "unmatched_categories": list(set(unmatched_cats))[:20],
            "unmatched_count": len(unmatched_cats),
        }

    # ════════════════════════════════════════════════
    # 批量入口
    # ════════════════════════════════════════════════
    def import_directory(self, dir_path: Path) -> List[Dict[str, Any]]:
        """扫描目录里所有 Seerfar-*.csv 并依次导入。"""
        results = []
        for f in sorted(dir_path.glob("Seerfar-*.csv")):
            print(f"\n[import] 处理 {f.name}")
            r = self.import_csv(f)
            results.append(r)
            print(f"  → {r}")
        return results
