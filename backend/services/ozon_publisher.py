# -*- coding: utf-8 -*-
"""Ozon 上架编排（Step 8）。

把候选已生成的 listing（extra_json.listing）映射成 Ozon 商品导入 item，
调 ozon_client 提交，落 ozon_publish_task 跟踪，联动 product_candidate.status。

real 模式硬性要求（缺则拒绝并明确告知，因为 LLM listing 给不了这些）：
  - description_category_id + type_id（Ozon 类目，需从 Ozon 类目树查/映射）
  - 至少 1 张真实图片 URL（listing 只有文字 image_brief，没有真图）
  - price（有 pricing_advice 兜底）
mock 模式：全部可缺，模拟成功，用于无凭证联调。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from services.common import connect, now_str
from services.ozon_client import OzonClient, OzonError, get_ozon_client
# 上架相关候选状态：统一引用单一真源（此前这里硬编码三个字面量）
from services.candidate_status import ST_PUBLISHING, ST_PUBLISHED, ST_FAILED


def _video_complex_attributes(video_url: str, video_name: Optional[str]) -> List[Dict[str, Any]]:
    """视频公网 URL → Ozon `complex_attributes`（产品视频）。

    属性 ID 走 env 可配（默认用 Ozon 文档常见值）——**务必用 `discover_ozon_category.py`
    查你类目的真实视频属性 ID 核实**，不同类目可能不同：
      OZON_VIDEO_URL_ATTR_ID  默认 21837（视频链接）
      OZON_VIDEO_NAME_ATTR_ID 默认 21841（视频名称）
      OZON_VIDEO_COMPLEX_ID   默认 100001（complex 分组 id）
    """
    complex_id = int(os.environ.get("OZON_VIDEO_COMPLEX_ID", "100001"))
    # 实测此账户类目：21841=「Озон.Видео: ссылка」(链接)、21837=「название」(名称)
    url_attr = int(os.environ.get("OZON_VIDEO_URL_ATTR_ID", "21841"))
    name_attr = int(os.environ.get("OZON_VIDEO_NAME_ATTR_ID", "21837"))
    attrs = [{"complex_id": complex_id, "id": url_attr, "values": [{"value": video_url}]}]
    if video_name:
        attrs.append({"complex_id": complex_id, "id": name_attr,
                      "values": [{"value": str(video_name)[:200]}]})
    return [{"attributes": attrs}]


def build_ozon_item(
    candidate: Dict[str, Any],
    listing: Dict[str, Any],
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """候选 + listing + 覆盖项 → Ozon /v3/product/import 的单个 item。"""
    ov = overrides or {}
    pricing = (listing or {}).get("pricing_advice") or {}
    # price：currency-neutral override 优先（CNY 账户用它）；兼容旧 price_rub
    price = (ov.get("price") or ov.get("price_rub")
             or pricing.get("anchor_price_rub") or pricing.get("promo_price_rub"))
    name = ov.get("name") or (listing or {}).get("title_ru") \
        or candidate.get("name_ru") or candidate.get("name_cn") or candidate["candidate_id"]

    # 货币按账户合同币种（跨境中国卖家常为 CNY）：override > OZON_CURRENCY(env) > RUB
    currency = ov.get("currency_code") or os.environ.get("OZON_CURRENCY", "RUB")
    item: Dict[str, Any] = {
        "offer_id": ov.get("offer_id") or candidate["candidate_id"],
        "name": name[:500],
        "currency_code": currency,
    }
    if price is not None:
        item["price"] = str(int(round(float(price))))
    if ov.get("old_price"):
        item["old_price"] = str(int(round(float(ov["old_price"]))))
    # VAT（Ozon 通常必填 "0"/"0.1"/"0.2"）：override > OZON_VAT(env)；未设则不带
    # （是否强制属"待核实"，故不硬性要求，只在配置时附上）
    vat = ov.get("vat") or os.environ.get("OZON_VAT")
    if vat:
        item["vat"] = str(vat)
    if ov.get("description_category_id"):
        item["description_category_id"] = int(ov["description_category_id"])
    if ov.get("type_id"):
        item["type_id"] = int(ov["type_id"])

    images = ov.get("images") or []
    if not images:
        # 自动接图片管线：从 listing 生成的 image_assets 取已托管的公网 URL（喂料口③收尾）
        assets = (listing or {}).get("image_assets") or []
        if assets:
            try:
                from services.image_host import usable_urls
                images = usable_urls(assets)
            except Exception:
                images = []
    if images:
        item["images"] = list(images)
        item["primary_image"] = images[0]

    # 重量/尺寸（候选 extra_json 里可能有；Ozon 跨境必填）
    extra = candidate.get("_extra") or {}
    weight_g = ov.get("weight_g") or extra.get("weight_g")
    if weight_g:
        item["weight"] = int(weight_g)
        item["weight_unit"] = "g"
    for k_ov, k_oz in (("depth", "depth"), ("width", "width"), ("height", "height")):
        if ov.get(k_ov):
            item[k_oz] = int(ov[k_ov])
            item["dimension_unit"] = "mm"

    # 属性：调用方可直接给 Ozon 属性数组；否则留空（real 时 Ozon 会校验必填项）
    if ov.get("attributes"):
        item["attributes"] = ov["attributes"]

    # 视频：video_gen 产出的公网 MP4 URL → complex_attributes
    # 优先级：完整 complex_attributes override > video_url(override/listing) 自动构造
    if ov.get("complex_attributes"):
        item["complex_attributes"] = ov["complex_attributes"]
    else:
        video_url = ov.get("video_url") or (listing or {}).get("video_url")
        if video_url:
            item["complex_attributes"] = _video_complex_attributes(
                video_url, ov.get("video_name") or item.get("name"))
    return item


def _missing_for_real(item: Dict[str, Any]) -> List[str]:
    """real 模式上架前的本地预校验（省一次注定失败的远程调用）。"""
    missing = []
    if "price" not in item:
        missing.append("price（无 pricing_advice，需 overrides.price_rub）")
    if not item.get("description_category_id"):
        missing.append("description_category_id（Ozon 类目 ID）")
    if not item.get("type_id"):
        missing.append("type_id（Ozon 商品类型 ID）")
    if not item.get("images"):
        missing.append("images（至少 1 张真实图片 URL，listing 只有文字 brief）")
    return missing


DEFAULT_NO_BRAND = "Нет бренда"   # Ozon 服装品牌字典里的"无品牌"标准取值


def _fetch_ozone_images(client: OzonClient, offer_id: str) -> List[str]:
    """读回 Ozon 当前认可的商品图源 URL 列表，给富内容用。

    优先级：
      1) ozone.ru / ozon-st CDN 域名（Ozon 已转存完成的图，富内容首选）
      2) Ozon images[] 字段里其他 URL（含 R2 等外链）——这是 Ozon 实际"在用"的图源，
         哪怕没转存，富内容引用同一域名通常也被接受（与你刚 import 设的图源一致）

    注：项目早期注释说"富内容里的图必须用 ozone.ru CDN，外链 R2 会被丢"——
    实测每次 import 会重置图源回原始外链（R2），ozone CDN 转存需要数分钟到数小时；
    如果一直等转存才更新富内容，会陷入"提交→重置→等转存"循环。所以这里改成：
    用 Ozon 当下返回的 images（无论是 ozone 还是 R2），保持与 images[] 一致。

    商品没上架过 / 接口失败 → 空列表（调用方走 listing.rich_content 兜底）。
    """
    if client.mode != "real":
        return []
    try:
        raw = client._post("/v4/product/info/attributes",
                           {"filter": {"offer_id": [offer_id], "visibility": "ALL"}, "limit": 1})
    except OzonError:
        return []
    items = raw.get("result") or []
    if not items:
        return []
    it = items[0]
    urls = ([it["primary_image"]] if it.get("primary_image") else []) + \
           [i for i in (it.get("images") or []) if isinstance(i, str)]
    # 去重保序
    seen, dedup = set(), []
    for u in urls:
        if u and u not in seen:
            seen.add(u)
            dedup.append(u)
    # 优先返回 ozone CDN；若没有则降级到 images[] 里的任何 URL
    ozone = [u for u in dedup if "ozone.ru" in u or "ozon-st" in u]
    return ozone if ozone else dedup


def _current_season_collection_ru(now=None) -> str:
    """按当前月份算 Ozon "Коллекция"(系列, attr 4503) 的字面值。
    Ozon 字典 927 用"Весна-лето YYYY" / "Осень-зима YYYY" 这种俗成命名；
    map_attributes 会按字面值在字典里精确匹配 dictionary_value_id。
    3-8 月 → 春夏；9-2 月 → 秋冬。"""
    from datetime import datetime
    n = now or datetime.now()
    if 3 <= n.month <= 8:
        return f"Весна-лето {n.year}"
    # 9-12 月用本年秋冬；1-2 月用上年秋冬（仍然是同一波"上一年秋天上的新款"）
    year = n.year if n.month >= 9 else n.year - 1
    return f"Осень-зима {year}"


def _default_package_dims(weight_g: float) -> Dict[str, int]:
    """按重量给保守包装尺寸（mm）—— Ozon 跨境必填 width/height/depth，缺则 error。
    宁可略大（运费可能贵一点）也不要缺。listing 没维度信息时用这套兜底。

    根据 200g 遮阳帽实测 300x120x300 通过、按 weight 粗略缩放（体积大致随重量线性）：
      < 200g  → 200x100x200
      200-500g → 300x130x300
      500-1500g → 350x200x300
      1500-3000g → 400x250x350
      > 3000g → 500x300x400
    """
    w = float(weight_g or 300)
    if w < 200:
        return {"width": 200, "height": 100, "depth": 200}
    if w < 500:
        return {"width": 300, "height": 130, "depth": 300}
    if w < 1500:
        return {"width": 350, "height": 200, "depth": 300}
    if w < 3000:
        return {"width": 400, "height": 250, "depth": 350}
    return {"width": 500, "height": 300, "depth": 400}


def _format_hashtags(listing: Dict[str, Any], max_tags: int = 10) -> Optional[str]:
    """Ozon #Хештеги 格式：每个以 # 开头、空格分隔、标签内无空格、仅字母数字下划线。
    优先 listing.keywords_ru；没有则从俄语标题抽词（≥4 字）。"""
    import re
    kw = listing.get("keywords_ru") or []
    if not kw:
        title = listing.get("title_ru") or ""
        kw = [w for w in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", title) if len(w) >= 4]
    tags = []
    for w in kw:
        t = re.sub(r"[^A-Za-zА-Яа-яЁё0-9_]", "", str(w))
        if t:
            tags.append("#" + t)
    return " ".join(tags[:max_tags]) or None


def prepare_publish(
    db_path: str,
    candidate_id: str,
    *,
    description_category_id: int,
    type_id: int,
    price_cny: Optional[float] = None,
    target_margin: float = 0.30,
    price_rub: Optional[float] = None,
    brand: str = DEFAULT_NO_BRAND,
    attr_values: Optional[Dict[Any, Any]] = None,
    language: str = "RU",
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """上架前【自动备料】：把候选的 listing/货源/默认值拼成 Ozon 上架 overrides。

    自动来源：俄语 listing.ozon_attributes（性别/材质/季节…）+ 品牌(默认无品牌)
      + 合并卡片(=offer_id) + 价格(参数或候选利润) + 实拍图(image_assets 已托管)。
    必填字典属性走 ozon_discovery.map_required_attributes(RU) 解析成 Ozon attributes，
    把【还缺的必填项】列出来给人工一次补齐（如尺码/颜色——listing 给不了的生意决定）。

    返回 {ok, overrides, preview, attributes_missing, ready}。不提交，只备料+预览。
    """
    from services import ozon_discovery as D

    client = client or get_ozon_client()
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT candidate_id, name_cn, name_ru, platform, sourcing_mode, extra_json "
            "FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}
        extra = {}
        if row["extra_json"]:
            try:
                extra = json.loads(row["extra_json"])
            except json.JSONDecodeError:
                extra = {}
        listing = extra.get("listing")
        if not listing:
            return {"ok": False, "error": "该候选还没有 listing（先导入或生成）"}
        platform = row["platform"] or "OZON"
        sourcing_mode = row["sourcing_mode"] or "CROSSBORDER_FBP"
        # 首选供应商的采购价 + 重量（算 CNY 售价用）
        sup = conn.execute(
            "SELECT purchase_price_cny, raw_json FROM supplier_candidate "
            "WHERE candidate_id=? OR task_id IN "
            "  (SELECT task_id FROM sourcing_task WHERE candidate_id=?) "
            "ORDER BY rank_no, final_score DESC LIMIT 1",
            (candidate_id, candidate_id),
        ).fetchone()
    finally:
        conn.close()

    purchase_cny = sup["purchase_price_cny"] if sup else None
    weight_g = extra.get("weight_g")
    if not weight_g and sup and sup["raw_json"]:
        try:
            weight_g = (json.loads(sup["raw_json"]) or {}).get("weight_g")
        except Exception:
            weight_g = None
    weight_g = float(weight_g) if weight_g else 300.0

    # ── 拼 provided 属性值（按 Ozon 属性 id 或俄语属性名）──
    provided: Dict[Any, Any] = {}
    # listing 的俄语属性（性别/材质/季节/风格…）按名字喂，map 内按属性名匹配
    for k, v in (listing.get("ozon_attributes") or {}).items():
        if v not in (None, ""):
            provided[k] = v
    provided[31] = brand                 # 服装和鞋类品牌 → 无品牌
    provided[8292] = candidate_id        # 合并至一张卡片（自由文本）→ 用 offer_id
    # 描述 → Аннотация(id=4191)：不填则 Ozon 文字描述评分=0（白生成俄语描述）
    desc = listing.get("description_ru")
    if desc:
        provided[4191] = desc

    # ── 自动富化：把已知数据按 Ozon 属性 id 补上（类目没有该 id 时 map_attributes 自动忽略，
    #    所以对任何类目都安全）。这些是服装/配饰常见属性，拉内容评分用。──
    oa = listing.get("ozon_attributes") or {}
    hashtags = _format_hashtags(listing)
    auto = {
        4180: (listing.get("title_ru") or "")[:200],              # Название
        4497: (str(int(weight_g)) if weight_g else None),         # Вес с упаковкой, г
        4604: oa.get("Материал"),                                 # Состав материала
        4389: oa.get("Страна производства"),                     # Страна-изготовитель
        23171: hashtags or None,                                  # #Хештеги
        9437: "Без рисунка",                                      # Рисунок（纯色默认）
        9661: "1",                                                # Количество в упаковке
        4300: "Пакет",                                            # Тип упаковки одежды（软袋默认）
        # —— 通用兜底（map_attributes 在类目无该 id 时自动忽略，对所有类目都安全）——
        # 这 3 项加上后，属性填充率从 50-70% 推到 70%+，Group3 直接 +15-30 分。
        4503: _current_season_collection_ru(),                    # Коллекция → "Весна-лето 2026"
        4655: "30 дней",                                          # Срок за вещами（自由文本）
        10400: "1 год",                                           # Гарантия（字典自动查 id）
    }
    for k, v in auto.items():
        if v and k not in provided:
            provided[k] = v
    # Rich-контент JSON(11254)：先用 importer 的纯文字版兜底
    if listing.get("rich_content") and 11254 not in provided:
        provided[11254] = listing["rich_content"]
    # 升级：商品已上架过（有 ozone CDN 图）→ 用 ozone 图重建【带图】富内容
    # （首次上架时 ozone 图还不存在，自动退回纯文字版；第二次起自动带图）
    ozone_imgs = _fetch_ozone_images(client, candidate_id)
    if ozone_imgs:
        from services.openclaw_importer import _build_rich_content
        rc_img = _build_rich_content(ozone_imgs, listing.get("title_ru", ""),
                                     listing.get("bullet_points_ru") or [],
                                     listing.get("description_ru", ""))
        if rc_img:
            provided[11254] = rc_img

    if attr_values:
        provided.update(attr_values)     # 人工补的（尺码/颜色/类型…）优先
    # 自由文本属性复用已有值（颜色名←颜色、厂码尺寸←俄码）
    if provided.get(10096) and 10097 not in provided:
        provided[10097] = provided[10096]
    if provided.get(4295) and 9533 not in provided:
        provided[9533] = provided[4295]

    # L2 类目驱动对齐（两步，都只填 provided 没有的，不覆盖显式值）：
    #   ① 从 listing 俄语文本反向抽字典属性（颜色/材质等描述里有、ozon_attributes 没抽出来的）
    #   ② 必填字典属性里仍空的，挑中性通用值兜底（单值字典/Универсальный 这类，颜色不乱猜）
    # 把"对齐"从事后 booster 提前到首发，直接压低 attributes_missing。
    try:
        from services.category_attr_spec import (
            extract_dict_attrs_from_text, autofill_required_dict_attrs)
        for k, v in extract_dict_attrs_from_text(
                client, description_category_id, type_id, listing, provided=provided).items():
            provided.setdefault(k, v)
        for k, v in autofill_required_dict_attrs(
                client, description_category_id, type_id, provided).items():
            provided.setdefault(k, v)
    except Exception:
        pass

    # include_optional：把材质/季节/风格等可选属性也填上（拉内容评分）
    mapped = D.map_attributes(
        client, description_category_id, type_id, provided,
        language=language, include_optional=True)

    overrides: Dict[str, Any] = {
        "description_category_id": int(description_category_id),
        "type_id": int(type_id),
        "attributes": mapped["attributes"],
    }
    # Dimensions 兜底（Ozon 跨境 width/height/depth 缺 → error 级，必补）
    overrides.update(_default_package_dims(weight_g))
    # ── 定价：account 按 CNY 结算，卖家设 CNY 价 ──
    # 优先级：显式 price_cny > 显式 price_rub(旧) > 由采购成本+目标毛利反推 CNY 价
    pricing_info: Dict[str, Any] = {}
    if price_cny is not None:
        overrides["price"] = float(price_cny)
        pricing_info = {"source": "manual_cny", "sell_price_cny": float(price_cny)}
    elif price_rub is not None:
        overrides["price_rub"] = float(price_rub)
        pricing_info = {"source": "manual_rub", "sell_price_rub": float(price_rub)}
    elif purchase_cny:
        from services.profit_calculator import ProfitCalculator
        calc = ProfitCalculator(platform=platform, mode=sourcing_mode)
        pr = calc.price_for_margin(float(purchase_cny), weight_g, target_margin=target_margin)
        pricing_info = pr
        if pr.get("feasible"):
            overrides["price"] = pr["sell_price_cny"]
    else:
        pricing_info = {"source": "none", "reason": "无采购价，无法反推 CNY 售价（需手填 price_cny）"}

    prev = preview_publish(db_path, candidate_id, overrides=overrides, client=client)
    ready = bool(prev.get("ready")) and not mapped["missing"]
    return {
        "ok": True,
        "candidate_id": candidate_id,
        "category": {"description_category_id": int(description_category_id), "type_id": int(type_id)},
        "pricing": pricing_info,
        "weight_g": weight_g,
        "overrides": overrides,
        "attributes_mapped": len(mapped["attributes"]),
        "attributes_missing": mapped["missing"],
        "preview": prev,
        "ready": ready,
    }


def publish_candidate(
    db_path: str,
    candidate_id: str,
    overrides: Optional[Dict[str, Any]] = None,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """发起一次上架。返回 {ok, task_id, mode, offer_id, status} 或 {ok:False, error, missing?}。"""
    client = client or get_ozon_client()
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT candidate_id, name_cn, name_ru, status, extra_json "
            "FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}
        cand = dict(row)
        extra = {}
        if cand.get("extra_json"):
            try:
                extra = json.loads(cand["extra_json"])
            except json.JSONDecodeError:
                extra = {}
        cand["_extra"] = extra
        listing = extra.get("listing")
        if not listing:
            return {"ok": False, "error": "该候选还没有 listing（先调 /api/agents/listing 生成）"}

        item = build_ozon_item(cand, listing, overrides)

        # real 模式预校验
        if client.mode == "real":
            missing = _missing_for_real(item)
            if missing:
                return {"ok": False, "error": "real 上架缺必填项", "missing": missing}

        # 提交
        try:
            res = client.import_products([item])
        except OzonError as e:
            offer_id = item["offer_id"]
            _insert_task(conn, candidate_id, offer_id, None, ST_FAILED,
                         client.mode, str(e), item, None)
            return {"ok": False, "error": str(e), "offer_id": offer_id}

        task_id = res["task_id"]
        offer_id = item["offer_id"]
        _insert_task(conn, candidate_id, offer_id, task_id, "IMPORTING",
                     client.mode, None, item, None)
        _set_candidate_status(conn, candidate_id, ST_PUBLISHING)
        conn.commit()
        return {"ok": True, "task_id": task_id, "mode": client.mode,
                "offer_id": offer_id, "status": "IMPORTING"}
    finally:
        conn.close()


def preview_publish(
    db_path: str,
    candidate_id: str,
    overrides: Optional[Dict[str, Any]] = None,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """上架前【干跑】：构造 Ozon item 但**不提交**。

    给"提交前预览"——看清将要发什么 + real 模式还缺哪些必填，避免盲目提交建错商品。
    返回 {ok, mode, item, missing, summary}。
    """
    client = client or get_ozon_client()
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT candidate_id, name_cn, name_ru, status, extra_json "
            "FROM product_candidate WHERE candidate_id=?",
            (candidate_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"候选不存在: {candidate_id}"}
        cand = dict(row)
        extra = {}
        if cand.get("extra_json"):
            try:
                extra = json.loads(cand["extra_json"])
            except json.JSONDecodeError:
                extra = {}
        cand["_extra"] = extra
        listing = extra.get("listing")
        if not listing:
            return {"ok": False, "error": "该候选还没有 listing（先调 /api/agents/listing 生成）"}
        item = build_ozon_item(cand, listing, overrides)
        missing = _missing_for_real(item) if client.mode == "real" else []
        return {
            "ok": True,
            "mode": client.mode,
            "item": item,
            "missing": missing,
            "ready": not missing,
            "summary": {
                "offer_id": item.get("offer_id"),
                "name": item.get("name"),
                "price": item.get("price"),
                "currency": item.get("currency_code"),
                "images": len(item.get("images") or []),
                "has_video": "complex_attributes" in item,
                "attributes": len(item.get("attributes") or []),
                "vat": item.get("vat"),
                "description_category_id": item.get("description_category_id"),
                "type_id": item.get("type_id"),
            },
        }
    finally:
        conn.close()


def refresh_publish_status(
    db_path: str,
    candidate_id: str,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """轮询最近一次上架任务的结果，更新 task + 候选状态。"""
    client = client or get_ozon_client()
    conn = connect(db_path)
    try:
        task = conn.execute(
            "SELECT * FROM ozon_publish_task WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        if not task:
            return {"ok": False, "error": "没有上架任务"}
        task = dict(task)
        if task["status"] in (ST_PUBLISHED, ST_FAILED) or not task["task_id"]:
            return {"ok": True, "status": task["status"],
                    "ozon_product_id": task["ozon_product_id"], "cached": True}

        try:
            info = client.get_import_info(task["task_id"], offer_id=task["offer_id"])
        except OzonError as e:
            return {"ok": False, "error": str(e)}

        st = info["status"]
        if st == "imported":
            new_status, cand_status = ST_PUBLISHED, ST_PUBLISHED
        elif st == "failed":
            new_status, cand_status = ST_FAILED, ST_FAILED
        else:
            new_status, cand_status = "IMPORTING", None

        conn.execute(
            "UPDATE ozon_publish_task SET status=?, ozon_product_id=?, error=?, "
            "result_json=?, updated_at=? WHERE id=?",
            (new_status, info.get("product_id"),
             "; ".join(info.get("errors") or []) or None,
             json.dumps(info.get("raw"), ensure_ascii=False) if info.get("raw") else None,
             now_str(), task["id"]),
        )
        if cand_status:
            _set_candidate_status(conn, candidate_id, cand_status)
        conn.commit()
        # 首次转 PUBLISHED → 主动推送（已 PUBLISHED 的任务上面会 cached 早返回，不重复推）
        if new_status == ST_PUBLISHED:
            try:
                from services import notifier
                notifier.notify(
                    f"[Seerfar] 上架成功: {candidate_id}",
                    f"✅ 已上架到 Ozon\nproduct_id: `{info.get('product_id')}` · offer: `{task['offer_id']}`\n"
                    f"商品卡已建，加库存后开卖",
                )
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "status": new_status,
                "ozon_product_id": info.get("product_id"), "errors": info.get("errors")}
    finally:
        conn.close()


def list_publish_tasks(db_path: str, candidate_id: str) -> List[Dict[str, Any]]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, candidate_id, offer_id, task_id, status, ozon_product_id, "
            "mode, error, created_at, updated_at "
            "FROM ozon_publish_task WHERE candidate_id=? ORDER BY id DESC",
            (candidate_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def publish_and_boost_pipeline(
    db_path: str,
    candidate_id: str,
    *,
    description_category_id: int,
    type_id: int,
    price_cny: Optional[float] = None,
    target_margin: float = 0.30,
    attr_values: Optional[Dict[Any, Any]] = None,
    poll_attempts: int = 10,
    poll_interval: int = 8,
    boost_max_iter: int = 2,
    boost_wait: int = 60,
    do_boost: bool = True,
    client: Optional[OzonClient] = None,
) -> Dict[str, Any]:
    """一键全链：备料 → 上架 → 轮询 imported → 内容评分反馈环。

    串起本模块 + ozon_score_booster，给前端/选品流程单次调用。每一段都把
    结果记进 stages，失败即短路（保留已完成 stage 供排查）。

    返回：
      {ok, candidate_id, stages: {prepare, publish, poll, boost}, product_id, final_rating}

    阶段：
      1) prepare_publish —— 自动 dimensions + 兜底属性 + 定价
      2) publish_candidate —— 提交 Ozon（real 返回 IMPORTING）
      3) 轮询 refresh_publish_status —— 等到 imported 拿 product_id（mock 立即 imported）
      4) boost_to_100 —— 评分驱动补属性（do_boost=False 可跳过）

    do_boost=False：只上架不追评分（快速建卡），3、4 阶段仍跑轮询但不补分。
    """
    import time
    from services.ozon_score_booster import boost_to_100

    client = client or get_ozon_client()
    stages: Dict[str, Any] = {}

    # 1) prepare
    prep = prepare_publish(db_path, candidate_id,
                           description_category_id=description_category_id, type_id=type_id,
                           price_cny=price_cny, target_margin=target_margin,
                           attr_values=attr_values, client=client)
    stages["prepare"] = {"ok": prep.get("ok"), "ready": prep.get("ready"),
                         "attributes_mapped": prep.get("attributes_mapped"),
                         "attributes_missing": prep.get("attributes_missing"),
                         "pricing": prep.get("pricing")}
    if not prep.get("ok"):
        return {"ok": False, "stage": "prepare", "error": prep.get("error"), "stages": stages}

    # 2) publish
    pub = publish_candidate(db_path, candidate_id, overrides=prep.get("overrides"), client=client)
    stages["publish"] = pub
    if not pub.get("ok"):
        return {"ok": False, "stage": "publish", "error": pub.get("error"),
                "missing": pub.get("missing"), "stages": stages}

    # 3) 轮询直到 imported / failed
    poll_result = None
    for _ in range(poll_attempts):
        poll_result = refresh_publish_status(db_path, candidate_id, client=client)
        st = poll_result.get("status")
        if st in (ST_PUBLISHED, ST_FAILED, "imported", "failed"):
            break
        time.sleep(poll_interval)
    stages["poll"] = poll_result
    product_id = (poll_result or {}).get("ozon_product_id")
    if not product_id:
        # 没拿到 product_id（还在 IMPORTING 或失败）——上架本身成功，评分留待后续
        return {"ok": True, "candidate_id": candidate_id, "stages": stages,
                "product_id": None,
                "note": "已提交但还没 imported，product_id 未就绪；稍后单独调 boost-score"}

    # 4) 评分反馈环
    if do_boost:
        boost = boost_to_100(db_path, candidate_id,
                             description_category_id=description_category_id, type_id=type_id,
                             max_iter=boost_max_iter, wait_seconds=boost_wait, client=client)
        stages["boost"] = boost
        final_rating = (boost.get("final_rating") or boost.get("initial_rating") or {}).get("overall")
    else:
        stages["boost"] = {"skipped": "do_boost=False"}
        final_rating = None

    return {"ok": True, "candidate_id": candidate_id, "product_id": product_id,
            "final_rating": final_rating, "stages": stages}


# ──────────────────────────────────────────────
# 内部
# ──────────────────────────────────────────────
def _insert_task(conn, candidate_id, offer_id, task_id, status, mode, error, payload, result):
    conn.execute(
        "INSERT INTO ozon_publish_task "
        "(candidate_id, offer_id, task_id, status, mode, error, payload_json, "
        " result_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (candidate_id, offer_id, task_id, status, mode, error,
         json.dumps(payload, ensure_ascii=False) if payload else None,
         json.dumps(result, ensure_ascii=False) if result else None,
         now_str(), now_str()),
    )


def _set_candidate_status(conn, candidate_id: str, status: str):
    conn.execute(
        "UPDATE product_candidate SET status=?, updated_at=? WHERE candidate_id=?",
        (status, now_str(), candidate_id),
    )
