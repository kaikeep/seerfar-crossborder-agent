# -*- coding: utf-8 -*-
"""OpenClaw 1688 找货产出【目录导入器】——把 skill 落地的文件夹灌进项目主库。

为什么需要：用户的 OpenClaw 用法是「写提示词 → 跑 1688-category-sourcing skill →
结果落到一个输出目录」(staging/products/listing/sourcing/image-assets.json + rank-*/图)，
不是会回调 POST 的 worker。openclaw_gateway.py 那套「排队+回调」用不上，真正缺的是
把【一个输出目录】映射成 FastAPI 主库里的：
    product_candidate（含俄语 listing + 实拍图 image_assets）
  + supplier_candidate（rank-1/2/3 三个 1688 货源）
  + sourcing_task（串起来，让 orchestrator/_lookup_weight_g 能 join）

这一步同时打通「找货源」(真实 1688 供应商) 和「上架图片」(实拍图 re-host 到 R2 拿公网 URL)。
导完候选直接是 READY_FOR_REVIEW，可走 ozon_publisher 预览→人工确认→真上架。

只读 OpenClaw 文件 + 写主库；不调 LLM。图片 re-host 走 image_host（R2），失败回退原图 URL。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.common import connect, now_str

# rank 目录里图片分类 → 简单排序权重（主图永远第一）
_CLASS_ORDER = {"main": 0, "sku": 1, "detail": 2, "size": 3,
                "package": 4, "scene": 5, "gen-reference": 9}


# ════════════════════════════════════════════════════════════════
# 读文件
# ════════════════════════════════════════════════════════════════
def _read_json(d: Path, name: str) -> Any:
    f = d / name
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def _by_rank(items: Optional[List[Dict[str, Any]]], rank: int) -> Dict[str, Any]:
    for it in items or []:
        if int(it.get("rank") or 0) == rank:
            return it
    return {}


# ════════════════════════════════════════════════════════════════
# 解析器：从 "¥9.50 (≥3000顶)" / "2顶起批" / "200g" 抠数字
# ════════════════════════════════════════════════════════════════
def _first_float(s: Any) -> Optional[float]:
    if s is None:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(s))
    return float(m.group()) if m else None


def _first_int(s: Any) -> Optional[int]:
    f = _first_float(s)
    return int(f) if f is not None else None


def _weight_g(s: Any) -> Optional[float]:
    """'200g' / '1.2kg' → 克。"""
    if s is None:
        return None
    txt = str(s).lower()
    f = _first_float(txt)
    if f is None:
        return None
    return f * 1000 if "kg" in txt else f


def _best_price_cny(product: Dict[str, Any], sourcing: Dict[str, Any]) -> Optional[float]:
    """采购价：sourcing.bestPrice > price.wholesale 最低档 > retailSuggestion。"""
    for cand in (sourcing.get("bestPrice"), sourcing.get("priceRange")):
        v = _first_float(cand)
        if v:
            return v
    price = product.get("price") or {}
    ws = price.get("wholesale")
    if isinstance(ws, dict) and ws:
        vals = [_first_float(v) for v in ws.values()]
        vals = [v for v in vals if v]
        if vals:
            return min(vals)
    if isinstance(ws, list) and ws:
        vals = [_first_float(x.get("price") if isinstance(x, dict) else x) for x in ws]
        vals = [v for v in vals if v]
        if vals:
            return min(vals)
    return _first_float(price.get("retailSuggestion"))


# ════════════════════════════════════════════════════════════════
# 图片 re-host
# ════════════════════════════════════════════════════════════════
def _clean_alicdn(url: str) -> str:
    """alicdn 处理后缀 '....jpg_.webp' / '....jpg_460x460.jpg' → 原始 '....jpg'。
    truncate 到第一个 .jpg/.png/.jpeg，拿原图（jpeg，Ozon 友好），避开 webp。"""
    for ext in (".jpg", ".jpeg", ".png"):
        i = url.lower().find(ext)
        if i != -1:
            return url[: i + len(ext)]
    return url


def _rehost_images(images: List[Dict[str, Any]], rehost: bool) -> List[Dict[str, Any]]:
    """OpenClaw image-assets[].images → listing.image_assets 格式（usable_urls 认得）。
    每项 {image:{hosted_url, url}, classification, description}。
    rehost=True 且 R2 就绪 → 下载 alicdn 原图传 R2 拿公网 URL；失败/关闭 → 透传原 URL。"""
    ordered = sorted(images or [], key=lambda im: _CLASS_ORDER.get(im.get("classification"), 6))
    out: List[Dict[str, Any]] = []
    sess = None
    if rehost:
        try:
            import requests
            from services import image_host
            if image_host.host_status().get("enabled"):
                sess = requests.Session()
        except Exception:
            sess = None

    for im in ordered:
        raw_url = im.get("url") or ""
        clean = _clean_alicdn(raw_url)
        hosted = None
        if sess and clean:
            try:
                r = sess.get(clean, timeout=20)
                if r.status_code == 200 and r.content:
                    from services import image_host
                    ct = r.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
                    ext = "png" if "png" in ct else ("webp" if "webp" in ct else "jpg")
                    hosted = image_host.upload_bytes(r.content, ext=ext, content_type=ct or "image/jpeg")
            except Exception:
                hosted = None
        out.append({
            "image": {"hosted_url": hosted, "url": clean or raw_url},
            "classification": im.get("classification"),
            "description": im.get("description"),
        })
    return out


# ════════════════════════════════════════════════════════════════
# 主入口
# ════════════════════════════════════════════════════════════════
def _join(v: Any) -> str:
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v if x)
    return str(v) if v else ""


def _build_gen_prompt(brief: Dict[str, Any], title: str = "") -> Optional[str]:
    """OpenClaw imageGenerationBrief → 图生图提示词（1688 图 + 场景词 → Ozon 营销图）。
    brief 空 → None（调用方回退原图）。"""
    if not brief:
        return None
    parts: List[str] = []
    if brief.get("appearance"):
        parts.append(_join(brief["appearance"]))
    if brief.get("materialTexture"):
        parts.append(f"материал/текстура: {_join(brief['materialTexture'])}")
    if brief.get("colors"):
        parts.append(f"цвета: {_join(brief['colors'])}")
    if brief.get("details"):
        parts.append(f"детали: {_join(brief['details'])}")
    if brief.get("sceneIdeas"):
        parts.append(f"сцена: {_join(brief['sceneIdeas'])}")          # ← 场景词主来源
    if brief.get("textIdeas"):
        parts.append(f"текст на фото: {_join(brief['textIdeas'])}")
    prompt = ". ".join(p for p in parts if p)
    if not prompt:
        return None
    prompt += (". Профессиональное e-commerce фото товара для маркетплейса Ozon, "
               "чистая композиция, высокое качество, реалистичный свет.")
    neg = brief.get("negativePrompts")
    if neg:
        prompt += f" НЕ добавлять: {_join(neg)}."
    return prompt


def _build_rich_content(image_urls: List[str], title: str,
                        bullets: List[str], description: str) -> Optional[str]:
    """生成 Ozon Rich-контент JSON（id=11254）：主图 + 标题 + 卖点图文交替 + 描述。
    文字组评分项之一；图文并茂也提转化。无图无文 → None。"""
    if not (image_urls or title):
        return None

    def _img(u: str):
        return {"widgetName": "raShowcase", "type": "billboard", "blocks": [
            {"imgLink": "", "img": {"src": u, "srcMobile": u, "alt": title[:120],
                                    "position": "width_full", "positionMobile": "width_full"}}]}

    def _txt(s: str, size: str = "size2", align: str = "left"):
        return {"widgetName": "raText", "text": {"size": size, "align": align,
                                                 "color": "color1", "content": [s]}}

    content: List[Dict[str, Any]] = []
    if image_urls:
        content.append(_img(image_urls[0]))
    if title:
        content.append(_txt(title[:200], size="size4", align="center"))
    for i, b in enumerate((bullets or [])[:4]):
        content.append(_txt(str(b)[:500]))
        if i + 1 < len(image_urls):
            content.append(_img(image_urls[i + 1]))
    if description:
        content.append(_txt(description[:1500]))
    return json.dumps({"content": content, "version": 0.3}, ensure_ascii=False)


def import_output_dir(
    db_path: str,
    output_dir: str | Path,
    *,
    candidate_id: Optional[str] = None,
    platform: str = "OZON",
    listing_rank: int = 1,
    rehost_images: bool = True,
    gen_video: bool = True,
    gen_images: bool = False,
    notify: bool = True,
    category_id: Optional[str] = None,
) -> Dict[str, Any]:
    """把一个 OpenClaw 输出目录导入主库。

    - candidate_id 给定 → 更新该候选；否则按 staging.category 新建一个候选。
    - listing_rank：用第几名的俄语 listing + 实拍图作为候选的上架资料（默认 rank-1）。
    - 三个 rank 全部作为 supplier_candidate 落库。
    返回 {ok, candidate_id, suppliers, images_hosted, listing_title, status}。
    """
    d = Path(output_dir)
    if not d.is_dir():
        return {"ok": False, "error": f"目录不存在: {d}"}

    staging = _read_json(d, "staging.json") or {}
    products = (_read_json(d, "products.json") or {}).get("products") or []
    listings = (_read_json(d, "listing.json") or {}).get("listings") or []
    sourcing = (_read_json(d, "sourcing.json") or {}).get("sourcingInfo") or []
    img_assets = (_read_json(d, "image-assets.json") or {}).get("imageAssets") or []

    if not products:
        return {"ok": False, "error": "products.json 为空或缺失，无法导入"}

    category_name = staging.get("category") or (products[0].get("title") or "")[:40]
    chosen_listing = _by_rank(listings, listing_rank)
    chosen_imgs = _by_rank(img_assets, listing_rank).get("images") or []

    conn = connect(db_path)
    try:
        # ── 1) 落定候选 ──
        if not candidate_id:
            candidate_id = f"cand_oc_{datetime.now():%Y%m%d}_{uuid.uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO product_candidate "
                "(candidate_id, platform, category_id, name_cn, name_ru, source_type, "
                " status, current_stage, reason, created_at, updated_at) "
                "VALUES (?,?,?,?,?, 'openclaw_sourcing', 'DISCOVERED', 'selection', ?, ?, ?)",
                (candidate_id, platform, category_id, category_name,
                 chosen_listing.get("ozonTitle", ""), "OpenClaw 1688 找货导入",
                 now_str(), now_str()),
            )
        else:
            exists = conn.execute(
                "SELECT 1 FROM product_candidate WHERE candidate_id=?", (candidate_id,)
            ).fetchone()
            if not exists:
                return {"ok": False, "error": f"候选不存在: {candidate_id}"}

        # ── 2) 建一条 sourcing_task 串供应商 ──
        task_id = f"oc_{datetime.now():%Y%m%d}_{uuid.uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO sourcing_task "
            "(task_id, candidate_id, platform, product_name_cn, product_name_ru, "
            " target_category, status, current_step, total_steps, final_decision, "
            " final_output_json, model_name, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?, 'success', 1, ?, ?, ?, 'openclaw-import', ?, ?)",
            (task_id, candidate_id, platform, category_name,
             chosen_listing.get("ozonTitle", ""), category_name, len(products),
             f"导入 {len(products)} 个 1688 货源",
             json.dumps({"source_dir": str(d), "staging": staging}, ensure_ascii=False),
             now_str(), now_str()),
        )

        # ── 3) 三个 rank → supplier_candidate ──
        conn.execute("DELETE FROM supplier_candidate WHERE task_id=?", (task_id,))
        n_sup = 0
        for prod in products:
            rk = int(prod.get("rank") or (n_sup + 1))
            src = _by_rank(sourcing, rk)
            imgs = _by_rank(img_assets, rk).get("images") or []
            main_img = next((im.get("url") for im in imgs if im.get("classification") == "main"),
                            imgs[0].get("url") if imgs else None)
            wg = _weight_g(prod.get("weight") or src.get("weight"))
            raw = dict(prod)
            raw["_sourcing"] = src
            if wg:
                raw["weight_g"] = wg
            conn.execute(
                "INSERT INTO supplier_candidate "
                "(task_id, candidate_id, supplier_name, product_title, product_url, "
                " product_image, purchase_price_cny, moq, location, similarity_score, "
                " final_score, rank_no, recommendation, risk_points, raw_json, status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'shortlisted')",
                (task_id, candidate_id, prod.get("shopName"), prod.get("title"),
                 prod.get("url") or src.get("productUrl"), main_img,
                 _best_price_cny(prod, src), _first_int(prod.get("moq") or src.get("moq")),
                 src.get("freight_ref"), None, None, rk,
                 src.get("sourcingAdvice", ""),
                 json.dumps(src.get("riskFlags") or [], ensure_ascii=False),
                 json.dumps(raw, ensure_ascii=False, default=str)),
            )
            n_sup += 1

        # ── 4) 选定 rank 的 listing + 实拍图 → 候选 extra_json.listing ──
        chosen_product = _by_rank(products, listing_rank) or (products[0] if products else {})
        chosen_weight_g = _weight_g(chosen_product.get("weight")
                                    or _by_rank(sourcing, listing_rank).get("weight"))

        # 图片：默认搬 1688 原图(rehost)；gen_images=True 时用 1688 图 + 场景词(brief) 生图
        gen_used = False
        if gen_images:
            brief = (chosen_product.get("imageGenerationBrief")
                     or chosen_listing.get("imageGenerationBrief") or {})
            prompt = _build_gen_prompt(brief, chosen_listing.get("ozonTitle", ""))
            src_urls = [_clean_alicdn(im.get("url", "")) for im in chosen_imgs if im.get("url")]
            if prompt and src_urls:
                try:
                    from services import image_gen, image_host
                    localized = image_gen.localize_images(src_urls, prompt)   # 逐张图生图
                    image_host.host_generated(localized)                      # b64 → R2 公网 URL
                    # 只认【真实公网 URL】：未配生图/图床时会透传 mock://，真上架会被 usable_urls
                    # 排除 → 必须过滤掉，否则"看着生成成功、实际 0 图"（复检 #2）
                    def _real(u):
                        return bool(u) and str(u).startswith(("http://", "https://"))
                    image_assets = [
                        {"image": it["image"], "classification": "gen",
                         "description": "AI 生成(1688图+场景词)"}
                        for it in localized
                        if _real((it.get("image") or {}).get("hosted_url"))
                    ]
                    gen_used = bool(image_assets)
                except Exception as e:  # noqa: BLE001
                    print(f"[openclaw_importer] 生图失败，回退原图: {type(e).__name__}: {e}")
            if not gen_used:
                print("[openclaw_importer] 生图未产出(brief缺/失败)，回退 1688 原图")
        if not gen_used:
            image_assets = _rehost_images(chosen_imgs, rehost_images)
        n_hosted = sum(1 for a in image_assets if a["image"].get("hosted_url"))

        # 本地实拍图 → 轮播视频 → R2（Ozon 媒体评分 +40）
        video_url = None
        if gen_video:
            import glob
            rank_dir = d / f"rank-{listing_rank}"
            local_imgs = (sorted(glob.glob(str(rank_dir / "*.jpg")))
                          or sorted(glob.glob(str(rank_dir / "*.png"))))
            if local_imgs:
                try:
                    from services import video_gen
                    video_url = video_gen.make_and_host_slideshow(local_imgs, seconds_per_image=2.0)
                except Exception as e:  # noqa: BLE001
                    print(f"[openclaw_importer] 生成视频失败: {type(e).__name__}: {e}")

        # 富内容 JSON：首次上架用【纯文字】版（可靠）。
        # ⚠️ Ozon 富内容里的图必须用 ozone.ru CDN 链接（外链 R2 会被静默丢弃）；
        # 带图的富内容由 ozon_publisher.apply_rich_content() 在首次上架后用 ozone 图升级。
        rich_content = _build_rich_content(
            [], chosen_listing.get("ozonTitle", ""),
            chosen_listing.get("ozonBulletPoints") or [],
            chosen_listing.get("ozonDescription", ""))

        listing_obj = {
            "title_ru": chosen_listing.get("ozonTitle", ""),
            "bullet_points_ru": chosen_listing.get("ozonBulletPoints") or [],
            "description_ru": chosen_listing.get("ozonDescription", ""),
            "ozon_category_hint": chosen_listing.get("ozonCategory", ""),
            "ozon_attributes": chosen_listing.get("ozonAttributes") or {},
            "image_assets": image_assets,
            "video_url": video_url,
            "video_name": (chosen_listing.get("ozonTitle", "") or "")[:100],
            "rich_content": rich_content,
            "source": "openclaw",
            "source_rank": listing_rank,
        }

        row = conn.execute(
            "SELECT extra_json FROM product_candidate WHERE candidate_id=?", (candidate_id,)
        ).fetchone()
        extra = {}
        if row and row["extra_json"]:
            try:
                extra = json.loads(row["extra_json"])
            except Exception:
                extra = {}
        extra["listing"] = listing_obj
        if chosen_weight_g:
            extra["weight_g"] = chosen_weight_g     # build_ozon_item 上架时读它（Ozon 跨境必填）
        extra["openclaw_import"] = {
            "source_dir": str(d), "task_id": task_id,
            "suppliers": n_sup, "images_hosted": n_hosted, "at": now_str(),
        }

        has_listing = bool(listing_obj["title_ru"])
        new_status = "READY_FOR_REVIEW" if has_listing else "SOURCE_FOUND"
        conn.execute(
            "UPDATE product_candidate SET status=?, current_stage=?, name_ru=?, "
            "extra_json=?, reason=?, updated_at=? WHERE candidate_id=?",
            (new_status, "listing" if has_listing else "sourcing",
             listing_obj["title_ru"] or None,
             json.dumps(extra, ensure_ascii=False, default=str),
             f"OpenClaw 导入：{n_sup} 货源 / {n_hosted} 图已托管", now_str(), candidate_id),
        )
        conn.commit()

        # 候选就绪 → 主动推送（Server酱/钉钉/邮件，未配则各自 no-op）
        if notify and has_listing:
            try:
                from services import notifier
                notifier.notify(
                    f"[Seerfar] 新候选就绪: {category_name}",
                    f"**{listing_obj['title_ru'] or category_name}**\n"
                    f"来源: OpenClaw 1688 · 货源 {n_sup} · 图 {n_hosted} · 视频 {'有' if video_url else '无'}\n"
                    f"ID: `{candidate_id}`\n"
                    f"回\"看 {candidate_id}\"查详情，或\"上架 {candidate_id}\"走上架流程",
                )
            except Exception as e:  # noqa: BLE001
                print(f"[openclaw_importer] 推送失败(不影响导入): {type(e).__name__}: {e}")

        return {
            "ok": True,
            "candidate_id": candidate_id,
            "task_id": task_id,
            "suppliers": n_sup,
            "images_total": len(image_assets),
            "images_hosted": n_hosted,
            "images_generated": gen_used,
            "video": bool(video_url),
            "listing_title": listing_obj["title_ru"],
            "ozon_category_hint": listing_obj["ozon_category_hint"],
            "status": new_status,
        }
    finally:
        conn.close()
