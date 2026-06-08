# -*- coding: utf-8 -*-
"""
ListingAgent — 上架资料生成 Agent（阶段四，增强版）

定位：固定 Agent，不是 ReAct
职责：根据候选商品 + 已找到的货源信息 + 类目真实数据，
     生成 Ozon 俄语上架资料（标题、关键词、卖点、详情、3-5 张图 brief、定价）

数据源：
  - product_candidate     候选商品基础信息
  - supplier_candidate    Top 供应商（采购价/MOQ/重量）
  - category_tree         类目中文路径
  - seller_top100_daily   真实竞品 Top10 标题（俄语，同类目）
  - category_keyword_daily 真实热搜关键词（俄语，同类目，按 monthly_search_heat 排序）
"""
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

from .base_agent import BaseAgent


# Listing 图片的 5 个标准用途
IMAGE_PURPOSES = [
    ("CTR 主图",     "突出产品主体 + 一句核心卖点"),
    ("规格场景图",   "标尺 / 尺寸 / 多色多款排列"),
    ("使用场景图",   "真实用户使用画面（生活情境）"),
    ("卖点对比图",   "材质 / 工艺 / 功能细节放大"),
    ("信任背书图",   "包装 / 证书 / 物流 / 售后说明"),
]


def _extract_ru(text: str) -> str:
    """从 Seerfar 的 '俄语\\n(中文译注)' 提取俄语部分。"""
    if not text:
        return ""
    return str(text).split("\n")[0].strip()


def _strip_brand_suffix(title: str) -> str:
    """去掉 '商品名 BRANDNAME' 末尾的品牌词。"""
    if not title:
        return ""
    # 只移除最末的连续大写英文（典型品牌格式）
    return re.sub(r"\s+[A-Z][A-Z0-9_]{2,}$", "", str(title).strip())


def _mode_listing_guidance(mode: str) -> Dict[str, str]:
    """
    返回模式对应的 listing 文案指引。
    跨境强调"国际直邮 / 全新货源"；本土强调"莫斯科仓发货 / 极速到货"。
    """
    if mode == "DOMESTIC_FBS":
        return {
            "label": "本土仓发货 (FBS)",
            "hint": "突出'莫斯科仓发货 3 天到货'、'本地售后'、'已验证好评爆款'",
            "bullet_example": "Быстрая доставка: со склада в Москве 3 дня до клиента (本土仓直发)",
            "detail_hint": "正文要写明：本地仓库直发、3 天到货、本地客服 / 售后承诺",
        }
    # CROSSBORDER_FBP（默认）
    return {
        "label": "跨境直邮 (FBP)",
        "hint": "突出'工厂直发新品 / 国际航空直邮 7-14 天 / 中国正品'",
        "bullet_example": "Прямая отправка с фабрики Китая 7-14 дней (中国工厂直发)",
        "detail_hint": "正文要写明：中国工厂直供、国际航空运输 7-14 天、平台保护",
    }


class ListingAgent(BaseAgent):
    REPORT_TYPE = "listing"
    TEMPERATURE = 0.4   # 文案需要一点创造性
    NUM_CTX = 16384
    MAX_TOKENS = 4096
    # 两阶段已把单次输出缩短，开 format=json 让 Ollama 语法约束解码，
    # 输出保证是合法 JSON，根除"Expecting ':' delimiter / 无法提取 JSON"类失败。
    FORCE_JSON_MODE = True

    # 两阶段模式：True = 拆 2 次调用（核心结构 + 视觉内容），稳定性更高
    # False = 单次调用（兼容老代码路径，已少用）
    TWO_STAGE_MODE = True

    # ──────────────────────────────────────────────
    # System Prompt
    # ──────────────────────────────────────────────
    def build_system_prompt(self) -> str:
        prof = self.current_platform_profile()
        # 平台 listing 规则注入
        rules_text = "\n".join(f"   - {r}" for r in prof.listing_rules)
        return (
            f"你是一名俄罗斯 {prof.display_name} 平台资深运营，擅长俄语商品标题、详情页和广告文案撰写。\n\n"
            f"【平台特性】\n{prof.prompt_traits}\n\n"
            f"【{prof.display_name} 平台 Listing 硬性规则】\n{rules_text}\n\n"
            "【通用硬性规则】\n"
            f"1. 标题必须是俄语，**严格不超过 {prof.title_max_chars} 字符**（推荐 {prof.title_recommend_chars} 字符）。\n"
            f"2. 关键词必须是俄语，至少 10 个；优先使用我提供的「真实热搜词」，再补充派生词。\n"
            f"3. 卖点 {prof.bullet_count} 条，俄语，遵循 '关键词:解释' 格式（如 'Мягкий хлопок: ...'）。\n"
            "4. 详情描述俄语，结构：场景代入 → 信任建立 → 行动呼吁。\n"
            f"5. **必须输出 {prof.image_count} 张图 brief**（不能少于 3 张），按平台 listing 规则依次设计。\n"
            "6. 主图 brief 用中文写给设计师（scene_cn 和 design_note_cn），俄语写图上文字（copy_ru）。\n"
            "7. 不要使用 markdown 包裹，直接输出 JSON。\n"
            "8. 不要编造数据，只能基于用户提供的 features 和真实参考数据。\n"
            "9. 参考「竞品标题」借鉴结构和表达方式，但不要照抄。"
        )

    # ──────────────────────────────────────────────
    # User Prompt
    # ──────────────────────────────────────────────
    def build_user_prompt(self, ctx: Dict[str, Any]) -> str:
        candidate = ctx.get("candidate", {})
        suppliers = ctx.get("suppliers", [])
        keywords_ru = ctx.get("known_keywords_ru", [])
        competitor_titles = ctx.get("competitor_titles", [])
        category_metrics = ctx.get("category_metrics", {})

        lines = [
            "【目标商品】",
            f"- 中文名: {candidate.get('name_cn', '')}",
            f"- 俄文名（如有）: {candidate.get('name_ru', '')}",
            f"- 类目路径: {candidate.get('category', '')}",
            f"- 目标买家画像: {ctx.get('target_buyer', '俄罗斯普通消费者')}",
            f"- 价格区间: {ctx.get('price_range_rub', '')}",
        ]

        if candidate.get("features"):
            lines.append(f"- 产品特性: {', '.join(candidate['features'])}")

        # 类目市场参考
        if category_metrics:
            cm = category_metrics
            lines.append(
                "\n【类目市场数据（参考）】\n"
                f"- 月销售额: {cm.get('revenue', '?'):,.0f} ₽（增长 {(cm.get('revenue_growth_rate') or 0)*100:.0f}%）\n"
                f"- 平均价: {cm.get('avg_price', '?')} ₽\n"
                f"- 退货率: {(cm.get('return_rate') or 0)*100:.1f}%\n"
                f"- 跨境份额: {(cm.get('cross_border_share') or 0)*100:.1f}%"
            )

        # 供应商参考
        if suppliers:
            best = suppliers[0]
            lines.append(
                f"\n【货源参考（首选供应商）】\n"
                f"- 供应商: {best.get('supplier_name')}\n"
                f"- 采购价: {best.get('purchase_price_cny')} 元\n"
                f"- 重量: {best.get('weight_g', '未知')} g\n"
                f"- MOQ: {best.get('moq')}\n"
                f"- 相似度: {best.get('similarity_score')}\n"
                f"- 供应商分: {best.get('supplier_score')}"
            )

        # 竞品 Top 10 标题
        if competitor_titles:
            lines.append(f"\n【同类目竞品 Top {len(competitor_titles)} 真实标题（俄语，按销售额降序）】")
            for i, t in enumerate(competitor_titles, 1):
                lines.append(f"{i}. {t}")

        # 真实热搜关键词
        if keywords_ru:
            lines.append(f"\n【同类目真实热搜词（俄语，按月搜热度降序，共 {len(keywords_ru)} 个）】")
            lines.append(", ".join(keywords_ru))
            lines.append("→ 你的 keywords_ru 应该优先复用这些真实热词，再补充长尾和派生词")

        # 图片要求详细说明
        lines.append(
            "\n【5 张图 brief 必须依次覆盖以下 5 个用途】\n"
            + "\n".join(f"  {i+1}. {p[0]} — {p[1]}" for i, p in enumerate(IMAGE_PURPOSES))
        )

        # 输出 schema
        lines.append(
            "\n\n请输出（严格 JSON，不要 markdown 包裹）：\n\n"
            "{\n"
            '  "title_ru": "俄语标题（150-200 字符）",\n'
            '  "title_alt_ru": ["备选标题1", "备选标题2"],\n'
            '  "keywords_ru": ["至少 10 个俄语关键词"],\n'
            '  "bullet_points_ru": ["卖点1", "卖点2", "卖点3", "卖点4", "卖点5"],\n'
            '  "description_ru": "俄语详情描述 3-5 段",\n'
            '  "image_brief": [\n'
            '    {"image_no": 1, "purpose": "CTR 主图",     "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 2, "purpose": "规格场景图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 3, "purpose": "使用场景图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 4, "purpose": "卖点对比图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 5, "purpose": "信任背书图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."}\n'
            "  ],\n"
            '  "pricing_advice": {\n'
            '    "anchor_price_rub": 1290,\n'
            '    "promo_price_rub": 990,\n'
            '    "advice_cn": "定价策略建议"\n'
            "  }\n"
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 业务入口：根据 candidate_id 自动收集数据并生成
    # ──────────────────────────────────────────────
    def generate(
        self,
        candidate_id: str,
        target_buyer: str = "俄罗斯普通消费者",
        price_range_rub: str = "",
        snapshot_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cand_row = conn.execute(
                "SELECT * FROM product_candidate WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
            if not cand_row:
                return {"status": "failed", "error": f"候选商品不存在: {candidate_id}"}

            cat_id = cand_row["category_id"]

            # 类目树信息
            tree_row = None
            if cat_id:
                tree_row = conn.execute(
                    "SELECT cn_title, ru_title, path_cn FROM category_tree "
                    "WHERE platform=? AND category_id=?",
                    (cand_row["platform"], cat_id),
                ).fetchone()

            # 类目市场数据
            category_metrics: Dict[str, Any] = {}
            if cat_id:
                metrics_row = conn.execute(
                    "SELECT revenue, revenue_growth_rate, avg_price, return_rate, "
                    "       cross_border_share, rival_count "
                    "FROM category_daily WHERE platform=? AND category_id=? "
                    "ORDER BY snapshot_date DESC LIMIT 1",
                    (cand_row["platform"], cat_id),
                ).fetchone()
                if metrics_row:
                    category_metrics = dict(metrics_row)

            # 同类目竞品 Top 10 真实标题（俄语）
            competitor_titles: List[str] = []
            if cat_id:
                comp_rows = conn.execute(
                    "SELECT title FROM seller_top100_daily "
                    "WHERE platform=? AND category_id=? "
                    "ORDER BY revenue DESC LIMIT 10",
                    (cand_row["platform"], cat_id),
                ).fetchall()
                competitor_titles = [
                    _strip_brand_suffix(r["title"])
                    for r in comp_rows
                    if r["title"]
                ]

            # 真实热搜关键词（俄语）：SKU 级优先（Seerfar 关键词反查，更精准），
            # 为空时回退类目级。listing 只读表、不直连 API（避免生成时烧额度）。
            known_keywords_ru: List[str] = []
            keywords_source = "none"
            if cat_id:
                sku_kw = []
                try:
                    from services.keyword_enrichment import sku_keywords_for_category
                    sku_kw = sku_keywords_for_category(
                        self.db_path, cat_id, cand_row["platform"], k=20)
                except Exception:
                    sku_kw = []
                if sku_kw:
                    known_keywords_ru = [_extract_ru(r["keyword"]) for r in sku_kw if r.get("keyword")]
                    keywords_source = "sku"
                else:
                    kw_rows = conn.execute(
                        "SELECT keyword FROM category_keyword_daily "
                        "WHERE platform=? AND category_id=? AND keyword NOT LIKE '#%' "  # 滤掉 hashtag 标签词
                        "ORDER BY monthly_search_heat DESC LIMIT 20",
                        (cand_row["platform"], cat_id),
                    ).fetchall()
                    known_keywords_ru = [_extract_ru(r["keyword"]) for r in kw_rows if r["keyword"]]
                    keywords_source = "category" if known_keywords_ru else "none"
                # 去空 + 去重
                known_keywords_ru = list(dict.fromkeys(k for k in known_keywords_ru if k))

            # Top 3 供应商
            supplier_rows = conn.execute(
                "SELECT supplier_name, purchase_price_cny, moq, "
                "       (SELECT json_extract(raw_json, '$.weight_g')) as weight_g, "
                "       similarity_score, supplier_score "
                "FROM supplier_candidate "
                "WHERE candidate_id=? OR task_id IN "
                "  (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
                "ORDER BY rank_no, final_score DESC LIMIT 3",
                (candidate_id, candidate_id),
            ).fetchall()

            # 从 extra_json 里挖之前 ProductSelection 给的建议
            extra: Dict[str, Any] = {}
            if cand_row["extra_json"]:
                try:
                    extra = json.loads(cand_row["extra_json"])
                except json.JSONDecodeError:
                    pass
        finally:
            conn.close()

        category_path = (
            (tree_row["path_cn"] if tree_row else None)
            or extra.get("path_cn")
            or extra.get("cn_title")
            or cat_id
            or ""
        )

        # 从 candidate 行读 sourcing_mode（schema 升级后才有；缺时降级为 CROSSBORDER）
        sourcing_mode = None
        try:
            sourcing_mode = cand_row["sourcing_mode"]
        except (IndexError, KeyError):
            sourcing_mode = None
        if not sourcing_mode:
            sourcing_mode = "CROSSBORDER_FBP"

        ctx = {
            "platform": cand_row["platform"],
            "candidate_id": candidate_id,
            "candidate": {
                "name_cn": cand_row["name_cn"],
                "name_ru": cand_row["name_ru"] or (tree_row["ru_title"] if tree_row else ""),
                "category": category_path,
                "features": extra.get("suggested_actions", []),
            },
            "suppliers": [dict(r) for r in supplier_rows],
            "known_keywords_ru": known_keywords_ru,
            "competitor_titles": competitor_titles,
            "category_metrics": category_metrics,
            "target_buyer": target_buyer,
            "price_range_rub": price_range_rub,
            "sourcing_mode": sourcing_mode,
        }

        # 两阶段模式：分两次 LLM 调用，每次输出短，稳定性更高
        if self.TWO_STAGE_MODE:
            return self._run_two_stage(ctx)
        # 兼容旧版单次模式
        return self.run_with_retry(ctx)

    # ──────────────────────────────────────────────
    # 两阶段调用主流程
    # ──────────────────────────────────────────────
    def _run_two_stage(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """两次 LLM 调用 → 合并结果。"""
        import time as _time
        t0 = _time.time()

        # 暴露 platform 供 build_system_prompt 通过 current_platform_profile() 取
        # 因为 _run_two_stage 绕过 BaseAgent.run()，需要手动设置
        self._current_ctx = ctx or {}

        # ───── Stage 1: 核心结构（标题/关键词/卖点/定价）─────
        # 临时覆盖 build_user_prompt 让 run_with_retry 用我们的 stage 1 prompt
        original_build = self.build_user_prompt
        self.build_user_prompt = self._build_structure_prompt
        try:
            stage1 = self.run_with_retry(ctx)
        finally:
            self.build_user_prompt = original_build

        if stage1.get("status") != "success":
            return {
                "status": "failed",
                "data": None,
                "error": f"Stage 1 (核心结构) 失败: {stage1.get('error', '?')}",
                "stage_failed": 1,
                "stage1_attempts": stage1.get("attempts", []),
                "model": self.client.model,
            }

        structure_data = stage1.get("data") or {}

        # 校验 Stage 1 数据完整
        missing = [k for k in ("title_ru", "keywords_ru", "bullet_points_ru") if not structure_data.get(k)]
        if missing:
            return {
                "status": "failed",
                "data": None,
                "error": f"Stage 1 输出缺少必需字段: {missing}",
                "stage1_data": structure_data,
                "stage_failed": 1,
                "model": self.client.model,
            }

        # ───── Stage 2: 视觉内容（详情 + 5 张图 brief）─────
        # 把 structure 注入 ctx，给 stage 2 用
        ctx_with_structure = {**ctx, "_structure": structure_data}

        # 同样临时覆盖 build_user_prompt
        self.build_user_prompt = lambda c: self._build_visuals_prompt(c, c.get("_structure", {}))
        try:
            stage2 = self.run_with_retry(ctx_with_structure)
        finally:
            self.build_user_prompt = original_build

        if stage2.get("status") != "success":
            # Stage 1 成功，Stage 2 失败：把 Stage 1 数据作为部分结果返回
            return {
                "status": "failed",
                "data": structure_data,  # 部分数据
                "error": f"Stage 2 (详情+图片) 失败: {stage2.get('error', '?')}",
                "stage_failed": 2,
                "stage1_data": structure_data,
                "stage2_attempts": stage2.get("attempts", []),
                "model": self.client.model,
            }

        visuals_data = stage2.get("data") or {}

        # 合并两个 stage 的输出
        merged = {
            **structure_data,        # title / keywords / bullets / pricing
            **visuals_data,          # description / image_brief
        }

        # ───── Stage 2.5: 可选生图（IMAGE_PROVIDER=openai 才启用；默认 none → 不改行为）─────
        # 把 image_brief 逐条变成真实图片(image_assets)。失败绝不拖垮 listing。
        try:
            from services.image_gen import (
                provider_status, generate_for_briefs, localize_for_briefs)
            if provider_status()["provider"] == "openai":
                briefs = merged.get("image_brief") or []
                # 取候选选定供应商的 1688 实拍图（图生图的参考图）
                src_imgs: list = []
                try:
                    _cid = ctx.get("candidate_id")
                    if _cid:
                        _c = sqlite3.connect(self.db_path)
                        _r = _c.execute(
                            "SELECT raw_json FROM supplier_candidate WHERE candidate_id=? OR "
                            "task_id IN (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
                            "ORDER BY rank_no, final_score DESC LIMIT 1", (_cid, _cid)).fetchone()
                        _c.close()
                        if _r and _r[0]:
                            _d = json.loads(_r[0])
                            src_imgs = [u for u in (_d.get("images") or []) if u][:5]
                except Exception:
                    src_imgs = []
                # 有 1688 实拍图 → 图生图(图+俄语文本配 brief)；否则 → 纯文生图兜底
                assets = (localize_for_briefs(src_imgs, briefs) if src_imgs
                          else generate_for_briefs(briefs))
                # 生图后托管到公网，给每张补 hosted_url(host 关则透传)；Ozon 上架要公网 URL
                from services import image_host
                merged["image_assets"] = image_host.host_generated(assets)
                # 可选：把图拼成轮播视频挂到 listing（OZON_AUTO_VIDEO=1 且有 ffmpeg；失败跳过）
                import os as _os
                if _os.environ.get("OZON_AUTO_VIDEO", "").strip() in ("1", "true", "True"):
                    from services import video_gen
                    b64s = [(a.get("image") or {}).get("b64_json") for a in assets]
                    vurl = video_gen.make_and_host_from_b64_images([b for b in b64s if b])
                    if vurl:
                        merged["video_url"] = vurl
        except Exception as e:  # noqa: BLE001
            print(f"[listing] 生图/托管步骤跳过: {type(e).__name__}: {e}")

        elapsed = round(_time.time() - t0, 1)
        return {
            "status": "success",
            "data": merged,
            "two_stage": True,
            "elapsed_seconds": elapsed,
            "stage1_attempts": stage1.get("attempts", []),
            "stage2_attempts": stage2.get("attempts", []),
            "usage": {
                "stage1_tokens": (stage1.get("usage", {}) or {}).get("completion_tokens", 0),
                "stage2_tokens": (stage2.get("usage", {}) or {}).get("completion_tokens", 0),
            },
            "model": self.client.model,
        }

    # ──────────────────────────────────────────────
    # 两阶段 Prompts
    # ──────────────────────────────────────────────
    def _build_structure_prompt(self, ctx: Dict[str, Any]) -> str:
        """Stage 1：标题 + 关键词 + 卖点 + 定价（短输出，~1000 token）"""
        candidate = ctx.get("candidate", {})
        suppliers = ctx.get("suppliers", [])
        keywords_ru = ctx.get("known_keywords_ru", [])
        competitor_titles = ctx.get("competitor_titles", [])
        category_metrics = ctx.get("category_metrics", {})
        sourcing_mode = ctx.get("sourcing_mode") or "CROSSBORDER_FBP"
        mode_guidance = _mode_listing_guidance(sourcing_mode)

        prof = self.current_platform_profile()
        lines = [
            f"你正在为俄罗斯 {prof.display_name} 商品撰写【上架核心信息】（第 1 阶段，详情和图片下次再做）。",
            f"⚠️ 标题硬性上限：{prof.title_max_chars} 字符（推荐 {prof.title_recommend_chars}）",
            f"📦 履约模式: {mode_guidance['label']} — {mode_guidance['hint']}",
            "",
            "【目标商品】",
            f"- 中文名: {candidate.get('name_cn', '')}",
            f"- 类目路径: {candidate.get('category', '')}",
            f"- 价格区间: {ctx.get('price_range_rub', '')}",
            f"- 目标买家: {ctx.get('target_buyer', '俄罗斯普通消费者')}",
        ]

        if category_metrics:
            cm = category_metrics
            lines.append(f"- 类目均价: {cm.get('avg_price', '?')} ₽, 退货率 {(cm.get('return_rate') or 0)*100:.0f}%")

        if suppliers:
            best = suppliers[0]
            lines.append(f"- 货源: {best.get('purchase_price_cny')} 元 / MOQ {best.get('moq')} / 重量 {best.get('weight_g', '?')}g")

        if competitor_titles:
            lines.append(f"\n【同类目 Top {len(competitor_titles)} 竞品标题（参考结构）】")
            for i, t in enumerate(competitor_titles[:8], 1):
                lines.append(f"{i}. {t}")

        if keywords_ru:
            lines.append(f"\n【真实热搜词（按月搜热度，请优先复用）】")
            lines.append(", ".join(keywords_ru[:15]))

        lines.append(
            f"\n卖点要求：至少 1 条要体现【{mode_guidance['label']}】带来的物流 / 履约优势。"
            f"\n例如：{mode_guidance['bullet_example']}"
        )

        lines.append(
            f"\n\n请输出（严格 JSON，不要 markdown 包裹，不要其他文字）：\n\n"
            "{\n"
            f'  "title_ru": "俄语标题 ≤{prof.title_max_chars} 字符",\n'
            '  "title_alt_ru": ["备选标题1", "备选标题2"],\n'
            '  "keywords_ru": ["至少10个俄语关键词，优先复用上面真实热词"],\n'
            f'  "bullet_points_ru": ["{prof.bullet_count} 条卖点，格式 关键词:解释"],\n'
            '  "pricing_advice": {\n'
            '    "anchor_price_rub": 1290,\n'
            '    "promo_price_rub": 990,\n'
            '    "advice_cn": "中文定价策略说明"\n'
            "  }\n"
            "}"
        )
        return "\n".join(lines)

    def _build_visuals_prompt(self, ctx: Dict[str, Any], structure: Dict[str, Any]) -> str:
        """Stage 2：详情描述 + 5 张图 brief（基于 Stage 1 结果保持一致性）"""
        candidate = ctx.get("candidate", {})
        sourcing_mode = ctx.get("sourcing_mode") or "CROSSBORDER_FBP"
        mode_guidance = _mode_listing_guidance(sourcing_mode)

        # 把 Stage 1 的结果作为上下文注入，让 Stage 2 文案与之一致
        title = structure.get("title_ru", "")
        keywords = structure.get("keywords_ru", [])
        bullets = structure.get("bullet_points_ru", [])

        prof = self.current_platform_profile()
        lines = [
            f"你正在为俄罗斯 {prof.display_name} 商品撰写【详情 + {prof.image_count} 张图设计 brief】（第 2 阶段）。",
            f"📦 履约模式: {mode_guidance['label']} — {mode_guidance['detail_hint']}",
            "",
            "【商品信息】",
            f"- 中文名: {candidate.get('name_cn', '')}",
            f"- 价格区间: {ctx.get('price_range_rub', '')}",
            f"- 目标买家: {ctx.get('target_buyer', '俄罗斯普通消费者')}",
            "",
            "【第 1 阶段已确定的核心内容（必须与下面一致，文案围绕这些展开）】",
            f"- 主标题: {title}",
            f"- 关键词: {', '.join(keywords[:10])}",
            f"- 五点卖点:",
        ]
        for b in bullets:
            lines.append(f"  • {b}")

        lines.append(
            "\n\n【任务】生成俄语详情描述 + 5 张图 brief\n\n"
            "请输出（严格 JSON，不要 markdown 包裹，不要其他文字）：\n\n"
            "{\n"
            '  "description_ru": "俄语详情 3-5 段，结构：场景代入 → 信任建立 → 行动呼吁。每段 2-4 句。",\n'
            '  "image_brief": [\n'
            '    {"image_no": 1, "purpose": "CTR 主图",     "scene_cn": "中文场景描述", "copy_ru": "俄语图上文字", "design_note_cn": "中文设计要点"},\n'
            '    {"image_no": 2, "purpose": "规格场景图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 3, "purpose": "使用场景图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 4, "purpose": "卖点对比图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."},\n'
            '    {"image_no": 5, "purpose": "信任背书图",   "scene_cn": "...", "copy_ru": "...", "design_note_cn": "..."}\n'
            "  ]\n"
            "}"
        )
        return "\n".join(lines)

    # ──────────────────────────────────────────────
    # 内置重试：失败时降温度 + 再来一次
    # ──────────────────────────────────────────────
    MAX_RETRIES = 2
    # 重试时使用的温度（越低越确定性，但可能更死板）
    RETRY_TEMPERATURES = [0.4, 0.2, 0.1]

    def run_with_retry(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """先按默认温度跑，失败则降温度重试。
        每次重试不重新落 agent_report 失败记录（只在最终失败时落一条）。
        """
        attempts: List[Dict[str, Any]] = []
        last_error = None
        # 备份原 TEMPERATURE，结束后还原
        original_temp = self.TEMPERATURE

        for i, temp in enumerate(self.RETRY_TEMPERATURES):
            try:
                self.TEMPERATURE = temp
                # 第一次走完整流程（含落库），后续重试不重复落失败 report
                save = (i == 0)
                result = self.run(context, save_to_db=save)
            except Exception as e:
                result = {"status": "failed", "error": f"{type(e).__name__}: {e}"}
            finally:
                self.TEMPERATURE = original_temp

            attempts.append({
                "attempt": i + 1,
                "temperature": temp,
                "status": result.get("status"),
                "error": result.get("error", "")[:200] if result.get("error") else None,
            })

            if result.get("status") == "success":
                # 成功 → 把重试信息附进去
                result["attempts"] = attempts
                if i > 0:
                    print(f"[ListingAgent] 第 {i+1} 次重试成功 (temp={temp})")
                    # 重试成功时也落一条成功的 agent_report
                    self._save_report(context, result.get("data"), "",
                                       result.get("usage", {}), "success", None)
                return result

            last_error = result.get("error")

        # 全部重试都失败
        print(f"[ListingAgent] 重试 {self.MAX_RETRIES} 次后仍失败")
        return {
            "status": "failed",
            "data": None,
            "error": f"重试 {len(attempts)} 次均失败。最后错误: {last_error}",
            "attempts": attempts,
            "model": self.client.model,
        }
