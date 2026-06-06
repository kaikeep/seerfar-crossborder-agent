# -*- coding: utf-8 -*-
"""OpenClaw 输出目录导入器：把 skill 落地的 5 个 JSON → 候选+供应商+俄语listing+图。

离线测试：rehost_images/gen_video/gen_images 全关，不联网、不调 OpenAI、不跑 ffmpeg。
锁住字段映射与状态推进，防 importer 静默回归。
"""
import json
import sqlite3
from pathlib import Path

from services import openclaw_importer as I

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "oc.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    conn.close()
    return db


def _make_output_dir(tmp_path: Path) -> Path:
    d = tmp_path / "sun-hats-ozon-test"
    d.mkdir()
    (d / "staging.json").write_text(json.dumps(
        {"category": "太阳帽", "collectionMode": "ozon-listing-assets"}), encoding="utf-8")
    (d / "products.json").write_text(json.dumps({"products": [
        {"rank": 1, "title": "编织草帽", "offerId": "111", "url": "https://detail.1688.com/offer/111.html",
         "shopName": "义乌帽厂", "moq": "2件起批", "weight": "200g",
         "price": {"wholesale": {"t1": "¥9.5", "t2": "¥11"}}},
        {"rank": 2, "title": "空顶帽", "offerId": "222", "shopName": "另一家", "weight": "150g"},
    ]}), encoding="utf-8")
    (d / "sourcing.json").write_text(json.dumps({"sourcingInfo": [
        {"rank": 1, "bestPrice": "¥9.50 (≥3000件)", "freight_ref": "¥3.5 (浙江金华)",
         "sourcingAdvice": "适合中高端线", "riskFlags": ["需拿样"]},
    ]}), encoding="utf-8")
    (d / "listing.json").write_text(json.dumps({"listings": [
        {"rank": 1, "ozonTitle": "Соломенная шляпа", "ozonBulletPoints": ["Лёгкая", "Складная"],
         "ozonDescription": "Стильная летняя шляпа.", "ozonCategory": "Шляпы",
         "ozonAttributes": {"Пол": "Женский", "Сезон": "Лето"}},
    ]}), encoding="utf-8")
    (d / "image-assets.json").write_text(json.dumps({"imageAssets": [
        {"rank": 1, "offerId": "111", "images": [
            {"url": "https://cbu01.alicdn.com/a.jpg_.webp", "classification": "main", "description": "主图"},
            {"url": "https://cbu01.alicdn.com/b.jpg_.webp", "classification": "detail", "description": "细节"},
        ]},
    ]}), encoding="utf-8")
    return d


def test_import_output_dir_offline(tmp_path):
    db = _make_db(tmp_path)
    out = _make_output_dir(tmp_path)
    r = I.import_output_dir(str(db), out, rehost_images=False, gen_video=False,
                            gen_images=False, notify=False)

    assert r["ok"] is True
    assert r["suppliers"] == 2                      # 两个 rank → 两个供应商
    assert r["status"] == "READY_FOR_REVIEW"        # 有 listing → 直接可上架
    assert r["listing_title"] == "Соломенная шляпа"
    cid = r["candidate_id"]

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        cand = conn.execute("SELECT * FROM product_candidate WHERE candidate_id=?", (cid,)).fetchone()
        assert cand["name_cn"] == "太阳帽"
        extra = json.loads(cand["extra_json"])
        listing = extra["listing"]
        # 俄语 listing 原样搬入
        assert listing["title_ru"] == "Соломенная шляпа"
        assert listing["bullet_points_ru"] == ["Лёгкая", "Складная"]
        assert listing["ozon_attributes"]["Пол"] == "Женский"
        # rank-1 图进 image_assets（rehost 关 → 用清洗后的 alicdn url，.jpg_.webp 截到 .jpg）
        assert len(listing["image_assets"]) == 2
        assert listing["image_assets"][0]["image"]["url"].endswith(".jpg")
        # 重量从 products.weight 解析进候选 extra（上架必填）
        assert extra.get("weight_g") == 200.0

        sups = conn.execute(
            "SELECT * FROM supplier_candidate WHERE candidate_id=? ORDER BY rank_no", (cid,)).fetchall()
        assert sups[0]["supplier_name"] == "义乌帽厂"
        assert abs(sups[0]["purchase_price_cny"] - 9.5) < 0.01   # bestPrice ¥9.50 解析
    finally:
        conn.close()


def test_import_pushes_when_ready(tmp_path, monkeypatch):
    """候选就绪 → 主动推送（notify=True 时调 notifier.notify）。"""
    db = _make_db(tmp_path)
    out = _make_output_dir(tmp_path)
    calls = []
    from services import notifier
    monkeypatch.setattr(notifier, "notify", lambda title, body: calls.append((title, body)) or {})
    r = I.import_output_dir(str(db), out, rehost_images=False, gen_video=False, notify=True)
    assert r["ok"] is True
    assert len(calls) == 1, "就绪应推送一次"
    assert r["candidate_id"] in calls[0][1]      # 推送正文含候选 ID


def test_gen_images_falls_back_when_mock(tmp_path, monkeypatch):
    """gen_images=True 但生图/图床未配(产 mock://) → 必须回退 1688 原图，不能当成功（复检 #2）。"""
    db = _make_db(tmp_path)
    out = _make_output_dir(tmp_path)
    monkeypatch.setattr(I, "_build_gen_prompt", lambda brief, title="": "prompt")
    from services import image_gen, image_host
    called = []
    monkeypatch.setattr(
        image_gen, "localize_images",
        lambda urls, prompt, **kw: called.append(1) or [
            {"image": {"url": "mock://g.png", "b64_json": None}} for _ in urls])
    # 模拟未配图床：透传 mock:// 进 hosted_url（正是触发误判的情形）
    def _passthrough(items):
        for it in items:
            it["image"]["hosted_url"] = it["image"]["url"]
        return items
    monkeypatch.setattr(image_host, "host_generated", _passthrough)

    r = I.import_output_dir(str(db), out, gen_images=True, rehost_images=False,
                            gen_video=False, notify=False)
    assert r["ok"] is True
    assert called, "应进入生图分支"
    assert r["images_generated"] is False, "mock:// 生图必须回退，不能报 images_generated=True"


def test_import_into_existing_candidate(tmp_path):
    """给定 candidate_id → 更新该候选，不新建。"""
    db = _make_db(tmp_path)
    out = _make_output_dir(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, status, current_stage) "
        "VALUES ('cand_x', 'OZON', '占位', 'SELECTED', 'selection')")
    conn.commit()
    conn.close()

    r = I.import_output_dir(str(db), out, candidate_id="cand_x",
                            rehost_images=False, gen_video=False, notify=False)
    assert r["ok"] is True
    assert r["candidate_id"] == "cand_x"

    conn = sqlite3.connect(db)
    n = conn.execute("SELECT COUNT(*) FROM product_candidate").fetchone()[0]
    conn.close()
    assert n == 1, "应更新现有候选，不新建"
