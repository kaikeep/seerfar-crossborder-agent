# -*- coding: utf-8 -*-
"""Ozon 上架接入测试（Step 8）：client(mock/real 归一化) + publisher 编排。"""
import json
import sqlite3
from pathlib import Path

import pytest

from services import ozon_publisher as P
from services.ozon_client import OzonClient

_SCHEMA = Path(__file__).resolve().parent.parent / "init_schema.sql"

_LISTING = {
    "title_ru": "Детский руль-игрушка",
    "keywords_ru": ["руль", "игрушка"],
    "bullet_points_ru": ["безопасно", "ярко"],
    "description_ru": "Описание...",
    "pricing_advice": {"anchor_price_rub": 1290, "promo_price_rub": 990},
}


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "ozon.db"
    conn = sqlite3.connect(p)
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, name_ru, "
        "status, current_stage, extra_json) VALUES "
        "('cand_x','ozon','方向盘玩具','Руль', 'READY_FOR_REVIEW','listing', ?)",
        (json.dumps({"listing": _LISTING}, ensure_ascii=False),),
    )
    # 一个没 listing 的候选
    conn.execute(
        "INSERT INTO product_candidate (candidate_id, platform, name_cn, status) "
        "VALUES ('cand_nolisting','ozon','空','SELECTED')"
    )
    conn.commit()
    conn.close()
    return str(p)


# ── client 归一化 ──
def test_client_defaults_to_mock_without_creds():
    c = OzonClient()
    assert c.mode == "mock" and c.ping() is True


def test_mock_import_and_info_roundtrip():
    c = OzonClient(mock=True)
    res = c.import_products([{"offer_id": "o1", "name": "x", "price": "100"}])
    assert res["task_id"].startswith("mock_task_") and res["mode"] == "mock"
    info = c.get_import_info(res["task_id"], offer_id="o1")
    assert info["status"] == "imported" and info["product_id"].startswith("mock_")


def test_real_mode_when_creds_present():
    c = OzonClient(client_id="1", api_key="k")
    assert c.mode == "real"


def test_import_empty_rejected():
    from services.ozon_client import OzonError
    with pytest.raises(OzonError):
        OzonClient(mock=True).import_products([])


# ── 映射 ──
def test_build_item_maps_listing():
    cand = {"candidate_id": "cand_x", "name_ru": "Руль", "_extra": {"weight_g": 300}}
    item = P.build_ozon_item(cand, _LISTING, {"images": ["http://img/1.jpg"], "weight_g": 300})
    assert item["offer_id"] == "cand_x"
    assert item["name"] == "Детский руль-игрушка"
    assert item["price"] == "1290"            # 取 anchor_price_rub
    assert item["currency_code"] == "RUB"
    assert item["primary_image"] == "http://img/1.jpg"
    assert item["weight"] == 300 and item["weight_unit"] == "g"


def test_build_item_price_override_wins():
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING, {"price_rub": 1500})
    assert item["price"] == "1500"


def test_build_item_auto_pulls_hosted_images():
    """无 override 图片时，自动从 listing.image_assets 取已托管的公网 URL（接通图片管线）。"""
    listing = {**_LISTING, "image_assets": [
        {"image": {"hosted_url": "https://cdn/a.png", "url": "mock://x"}},
        {"image": {"hosted_url": "https://cdn/b.png"}},
        {"image": {"url": "mock://only-mock.png"}},   # 仅 mock → 不进真实上架
    ]}
    item = P.build_ozon_item({"candidate_id": "c"}, listing, None)
    assert item["images"] == ["https://cdn/a.png", "https://cdn/b.png"]
    assert item["primary_image"] == "https://cdn/a.png"


def test_override_images_beat_assets():
    listing = {**_LISTING, "image_assets": [{"image": {"hosted_url": "https://cdn/a.png"}}]}
    item = P.build_ozon_item({"candidate_id": "c"}, listing, {"images": ["http://override/1.jpg"]})
    assert item["images"] == ["http://override/1.jpg"]


def test_vat_override_wins_over_env(monkeypatch):
    monkeypatch.setenv("OZON_VAT", "0.1")
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING, {"vat": "0.2"})
    assert item["vat"] == "0.2"


def test_vat_from_env(monkeypatch):
    monkeypatch.setenv("OZON_VAT", "0.1")
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING, None)
    assert item["vat"] == "0.1"


def test_no_vat_by_default(monkeypatch):
    monkeypatch.delenv("OZON_VAT", raising=False)
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING, None)
    assert "vat" not in item


# ── 视频 → complex_attributes ──
def test_video_url_builds_complex_attributes(monkeypatch):
    for k in ("OZON_VIDEO_URL_ATTR_ID", "OZON_VIDEO_NAME_ATTR_ID", "OZON_VIDEO_COMPLEX_ID"):
        monkeypatch.delenv(k, raising=False)
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING,
                             {"video_url": "https://cdn/v.mp4", "video_name": "演示"})
    ca = item["complex_attributes"][0]["attributes"]
    url_attr = next(a for a in ca if a["id"] == 21841)        # 视频链接 id（Озон.Видео: ссылка）
    assert url_attr["values"][0]["value"] == "https://cdn/v.mp4"
    assert any(a["id"] == 21837 for a in ca)                  # 视频名称 id（название）


def test_video_attr_ids_configurable(monkeypatch):
    monkeypatch.setenv("OZON_VIDEO_URL_ATTR_ID", "999")
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING, {"video_url": "https://cdn/v.mp4"})
    ca = item["complex_attributes"][0]["attributes"]
    assert any(a["id"] == 999 for a in ca)                    # env 覆盖生效


def test_video_auto_pulled_from_listing():
    listing = {**_LISTING, "video_url": "https://cdn/auto.mp4"}
    item = P.build_ozon_item({"candidate_id": "c"}, listing, None)
    assert item["complex_attributes"][0]["attributes"][0]["values"][0]["value"] == "https://cdn/auto.mp4"


def test_complex_attributes_override_wins():
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING,
                             {"video_url": "https://cdn/v.mp4",
                              "complex_attributes": [{"attributes": [{"id": 1, "values": []}]}]})
    assert item["complex_attributes"] == [{"attributes": [{"id": 1, "values": []}]}]


def test_no_video_no_complex_attributes():
    item = P.build_ozon_item({"candidate_id": "c"}, _LISTING, None)
    assert "complex_attributes" not in item


# ── _post 瞬时错误重试 ──
class _FakeResp:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text
    def json(self):
        return self._payload


def _real_client():
    return OzonClient(client_id="1", api_key="k")


def test_post_retries_transient_then_succeeds(monkeypatch):
    """SSL/网络异常前两次，第三次成功 → 应返回成功（不抛）。"""
    import requests
    from services import ozon_client as OC
    monkeypatch.setattr(OC.time, "sleep", lambda *_: None)
    calls = {"n": 0}
    def fake_post(url, **kw):
        calls["n"] += 1
        if calls["n"] < 3:
            raise requests.exceptions.SSLError("EOF")
        return _FakeResp(200, {"result": "ok"})
    monkeypatch.setattr(requests, "post", fake_post)
    c = _real_client()
    assert c._post("/x", {})["result"] == "ok"
    assert calls["n"] == 3


def test_post_retries_5xx(monkeypatch):
    """5xx 视为瞬时，重试；最终成功。"""
    import requests
    from services import ozon_client as OC
    monkeypatch.setattr(OC.time, "sleep", lambda *_: None)
    calls = {"n": 0}
    def fake_post(url, **kw):
        calls["n"] += 1
        return _FakeResp(503, text="busy") if calls["n"] == 1 else _FakeResp(200, {"ok": 1})
    monkeypatch.setattr(requests, "post", fake_post)
    c = _real_client()
    assert c._post("/x", {})["ok"] == 1
    assert calls["n"] == 2


def test_post_4xx_not_retried(monkeypatch):
    """4xx 是请求本身问题，立即抛、不重试。"""
    import requests
    calls = {"n": 0}
    def fake_post(url, **kw):
        calls["n"] += 1
        return _FakeResp(400, text="bad request")
    monkeypatch.setattr(requests, "post", fake_post)
    c = _real_client()
    with pytest.raises(Exception):
        c._post("/x", {})
    assert calls["n"] == 1   # 只调一次


def test_post_gives_up_after_retries(monkeypatch):
    """一直瞬时失败 → 重试用尽后抛。"""
    import requests
    from services import ozon_client as OC
    monkeypatch.setattr(OC.time, "sleep", lambda *_: None)
    calls = {"n": 0}
    def fake_post(url, **kw):
        calls["n"] += 1
        raise requests.exceptions.ConnectionError("reset")
    monkeypatch.setattr(requests, "post", fake_post)
    c = _real_client()
    with pytest.raises(Exception):
        c._post("/x", {})
    assert calls["n"] == 3   # _RETRY_ATTEMPTS


# ── publisher 编排（mock）──
def test_publish_mock_flow(db):
    c = OzonClient(mock=True)
    r = P.publish_candidate(db, "cand_x", client=c)
    assert r["ok"] and r["mode"] == "mock" and r["status"] == "IMPORTING"
    # 候选状态推进
    conn = sqlite3.connect(db)
    st = conn.execute("SELECT status FROM product_candidate WHERE candidate_id='cand_x'").fetchone()[0]
    conn.close()
    assert st == "PUBLISHING"
    # 轮询 → PUBLISHED + product_id
    s = P.refresh_publish_status(db, "cand_x", client=c)
    assert s["ok"] and s["status"] == "PUBLISHED" and s["ozon_product_id"]
    conn = sqlite3.connect(db)
    st = conn.execute("SELECT status FROM product_candidate WHERE candidate_id='cand_x'").fetchone()[0]
    conn.close()
    assert st == "PUBLISHED"


def test_publish_without_listing_rejected(db):
    r = P.publish_candidate(db, "cand_nolisting", client=OzonClient(mock=True))
    assert not r["ok"] and "listing" in r["error"]


def test_publish_unknown_candidate(db):
    r = P.publish_candidate(db, "nope", client=OzonClient(mock=True))
    assert not r["ok"] and "候选不存在" in r["error"]


def test_real_mode_missing_fields_blocked(db):
    """real 模式缺类目/图片 → 本地拒绝并列出缺项，不发请求。"""
    c = OzonClient(client_id="1", api_key="k")  # real
    r = P.publish_candidate(db, "cand_x", client=c)
    assert not r["ok"] and r.get("missing")
    assert any("description_category_id" in m for m in r["missing"])
    assert any("images" in m for m in r["missing"])


def test_real_mode_passes_with_all_overrides(db, monkeypatch):
    """real 模式补齐必填后通过预校验（import 用打桩避免真发网络）。"""
    c = OzonClient(client_id="1", api_key="k")
    monkeypatch.setattr(c, "import_products", lambda items: {"task_id": "777", "mode": "real"})
    r = P.publish_candidate(db, "cand_x", client=c, overrides={
        "description_category_id": 17028619, "type_id": 91565,
        "images": ["http://img/1.jpg"], "price_rub": 1290,
    })
    assert r["ok"] and r["task_id"] == "777" and r["mode"] == "real"


def test_publish_tasks_history(db):
    c = OzonClient(mock=True)
    P.publish_candidate(db, "cand_x", client=c)
    tasks = P.list_publish_tasks(db, "cand_x")
    assert len(tasks) == 1 and tasks[0]["offer_id"] == "cand_x"


# ── 上架前预览（干跑，不提交）──
def test_preview_publish_real_shows_missing(db):
    c = OzonClient(client_id="1", api_key="k")     # real
    pre = P.preview_publish(db, "cand_x", client=c)
    assert pre["ok"] and pre["mode"] == "real" and pre["ready"] is False
    assert pre["summary"]["price"] == "1290" and pre["summary"]["images"] == 0
    assert any("images" in m for m in pre["missing"])
    assert any("description_category_id" in m for m in pre["missing"])


def test_preview_publish_ready_with_overrides(db):
    c = OzonClient(client_id="1", api_key="k")
    pre = P.preview_publish(db, "cand_x", client=c, overrides={
        "description_category_id": 17028646, "type_id": 91810,
        "images": ["http://img/1.jpg"], "attributes": [{"id": 85, "values": []}],
    })
    assert pre["ready"] is True and pre["missing"] == []
    assert pre["summary"]["images"] == 1 and pre["summary"]["attributes"] == 1


def test_preview_publish_unknown_candidate(db):
    pre = P.preview_publish(db, "nope", client=OzonClient(mock=True))
    assert not pre["ok"] and "不存在" in pre["error"]


def test_preview_publish_no_listing(db):
    pre = P.preview_publish(db, "cand_nolisting", client=OzonClient(mock=True))
    assert not pre["ok"] and "listing" in pre["error"]


def test_preview_does_not_submit(db):
    """预览不应产生上架任务。"""
    P.preview_publish(db, "cand_x", client=OzonClient(mock=True))
    assert P.list_publish_tasks(db, "cand_x") == []
