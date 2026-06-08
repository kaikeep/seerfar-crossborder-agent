# -*- coding: utf-8 -*-
"""类目属性规格（L2 类目驱动对齐）。

解决的问题：每个 Ozon 类目要求的属性不同，OpenClaw 抓来的 ozon_attributes 是泛化的、
不知道目标类目的 schema，导致首发 attributes_missing 高、要靠事后 booster 补救。

本模块让对齐【主动化】：上架备料时，直接读目标类目的真实属性表，为类目【必填的
字典属性】里还没值的挑一个"中性通用值"兜底——但只填能找到通用值的（универсальный /
стандартный / без…），找不到通用值的留空给人工（绝不乱猜颜色/尺寸这种语义敏感属性）。

三个函数：
  - build_attribute_spec       —— 类目属性表 → 紧凑 spec（给 LLM/人看，或驱动自动填充）
  - pick_neutral_dict_value    —— 从某字典里挑"中性通用值"（共享给 booster 复用）
  - autofill_required_dict_attrs —— 为必填字典属性里缺的挑通用值，返回 {attr_id: value}

真源仍是 Ozon：类目要什么、字典有哪些值，全实时查，代码不维护任何"每类目字段清单"。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional


# "通用/中性"值判别。分两类匹配，避免短词子串误命中
# （曾踩坑：用 "нет" 子串匹配会误中 "мо**нет**ная двор"(造币厂) 把品牌填错）：
#   STEM —— 词【前缀】匹配（универсальный/стандартный 这类有词尾变化的长词干）
#   WORD —— 整【词/短语】匹配（без/нет/любой 这类短词，必须按词边界，不能子串）
_NEUTRAL_STEMS = ("универс", "стандарт", "общ", "едины")
_NEUTRAL_WORDS = ("без", "нет", "любой", "one size")

# 暴露给外部/测试参考（不直接用于匹配）
UNIVERSAL_KEYWORDS = _NEUTRAL_STEMS + _NEUTRAL_WORDS


def _is_neutral_value(value: str) -> bool:
    """value 是否是"中性通用"字面值。

    只认【首词】是中性词——合法中性值都以中性词领头（"Нет бренда" / "Без рисунка" /
    "Универсальный" / "Единый размер"）。这样杜绝两类误命中：
      - 短词出现在词尾："Сорняка.НЕТ"（一个真品牌，НЕТ 在尾）
      - 短词出现在词中："монетная двор"（моНЕТная 含 нет）
    代价：极少数"Размер универсальный"(通用在第二词)会漏判——可接受（约定俗成都领头）。
    """
    v = (value or "").strip().lower()
    if not v:
        return False
    words = re.findall(r"[a-zа-яё0-9]+", v)
    if not words:
        return False
    first = words[0]
    # 首词以中性词干开头（универсальный / стандартный / общий / единый）
    if any(first.startswith(s) for s in _NEUTRAL_STEMS):
        return True
    # 首词正是某个中性整词（без / нет / любой）
    if first in _NEUTRAL_WORDS:
        return True
    # 短语型（如 "one size"）：整串以它开头
    if any(v.startswith(kw) for kw in _NEUTRAL_WORDS if " " in kw):
        return True
    return False


def pick_neutral_dict_value(client, description_category_id: int, type_id: int,
                            attribute_id: int, *, strict: bool = True,
                            max_values: int = 1000, language: str = "RU") -> Optional[str]:
    """从字典里挑一个"中性通用"值的字面文本。

    挑选优先级：
      1) 单值字典 —— 只有 1 个合法值，那它就是唯一答案（安全，必填单值类目常见，如帽型只有"Панама"）
      2) 命中通用关键词（универсальный / стандартный / без…，词边界感知）
      3) strict=False 时退回第一个值；strict=True 返回 None

    strict=True（默认，备料时用）：保守，只填单值或通用值；颜色/多选尺寸这类语义敏感的不乱猜。
    strict=False（booster 反馈环用）：Ozon 点名要补，找不到通用值也退第一个（填合规值比空着强）。

    max_values 默认 1000（单页足够覆盖绝大多数字典）——之前默认 50 会漏掉排在数字码后面的
    "Универсальный"（尺寸字典前几十条都是 44/46/48…）。
    """
    try:
        dv = client.get_attribute_values(description_category_id, type_id, attribute_id,
                                         limit=max_values, language=language)
    except Exception:
        return None
    vals = dv.get("values") or []
    if not vals:
        return None
    # 1) 单值字典：唯一合法值即答案
    if len(vals) == 1:
        return vals[0].get("value")
    # 2) 通用关键词
    for v in vals:
        if _is_neutral_value(v.get("value") or ""):
            return v.get("value")
    # 3) 非 strict 退回第一个
    if not strict:
        return vals[0].get("value")
    return None


def build_attribute_spec(client, description_category_id: int, type_id: int, *,
                         max_dict_values: int = 12, required_only: bool = False,
                         language: str = "RU") -> List[Dict[str, Any]]:
    """拉类目属性表 → 紧凑 spec。

    每项：{id, name, required, type, is_collection, has_dict, dict_sample: [前 N 个合法值]}。
    用途：① 注入 LLM 生成 prompt（让它按真实属性产值）；② 人工排查"这个类目要什么"；
         ③ 驱动 autofill。required_only=True 只看必填项。
    """
    attrs = client.get_category_attributes(description_category_id, type_id, language=language)
    spec: List[Dict[str, Any]] = []
    for a in attrs:
        required = bool(a.get("is_required"))
        if required_only and not required:
            continue
        item: Dict[str, Any] = {
            "id": a.get("id"),
            "name": a.get("name"),
            "required": required,
            "type": a.get("type"),
            "is_collection": bool(a.get("is_collection")),
            "has_dict": bool(a.get("dictionary_id")),
        }
        if a.get("dictionary_id") and max_dict_values:
            try:
                dv = client.get_attribute_values(
                    description_category_id, type_id, a.get("id"),
                    limit=max_dict_values, language=language)
                item["dict_sample"] = [v.get("value") for v in (dv.get("values") or [])[:max_dict_values]]
            except Exception:
                item["dict_sample"] = []
        spec.append(item)
    return spec


def _listing_text_corpus(listing: Dict[str, Any]) -> str:
    """把 listing 的俄语文本拼成一个小写检索语料（标题+描述+卖点+已有属性值）。"""
    parts: List[str] = [listing.get("title_ru") or "", listing.get("description_ru") or ""]
    parts += [str(b) for b in (listing.get("bullet_points_ru") or [])]
    parts += [str(v) for v in (listing.get("ozon_attributes") or {}).values()]
    return " ".join(p for p in parts if p).lower()


def _value_in_corpus(value_lc: str, corpus_lc: str) -> bool:
    """字典值是否作为【整词】出现在语料里（前后不接俄/英字母；连字符算边界，
    所以 'белый' 能在 'молочно-белый' 里命中）。"""
    return re.search(r"(?<![a-zа-яё])" + re.escape(value_lc) + r"(?![a-zа-яё])",
                     corpus_lc) is not None


def extract_dict_attrs_from_text(client, description_category_id: int, type_id: int,
                                 listing: Dict[str, Any], *, provided: Dict[Any, Any] = None,
                                 language: str = "RU", min_value_len: int = 3,
                                 required_or_collection_only: bool = True) -> Dict[Any, str]:
    """从 listing 已有俄语文本里反向抽字典属性值。

    动机：LLM 生成的描述里其实写了颜色/材质等（"Доступна в цветах: хаки, бежевый…"），
    但 OpenClaw 的 ozon_attributes 没抽出来 → 这些属性被标 missing。本函数拿类目字典值
    去描述里精确词匹配，命中就填——确定性、无需再调 LLM。

    安全约束：
      - 只填 provided 还没有的属性（不覆盖显式值）
      - 跳过过短/纯数字的字典值（"44"/"M"/"1"）——避免在自由文本里乱命中
      - 命中多个时取【最长】（最具体，如 "молочно-белый" 优先于 "белый"）
      - 默认只处理必填或多选字典属性（聚焦高价值、控制 API 调用量）

    返回 {attribute_id: value_text}（单值；多选属性也先填一个，满足必填+涨填充率）。
    """
    from services.ozon_discovery import _resolve_provided
    provided = provided or {}
    corpus = _listing_text_corpus(listing)
    if not corpus:
        return {}
    attrs = client.get_category_attributes(description_category_id, type_id, language=language)
    out: Dict[Any, str] = {}
    for a in attrs:
        if not a.get("dictionary_id"):
            continue
        if required_or_collection_only and not (a.get("is_required") or a.get("is_collection")):
            continue
        aid = a.get("id")
        if _resolve_provided(provided, aid, a.get("name") or "") not in (None, ""):
            continue
        try:
            dv = client.get_attribute_values(description_category_id, type_id, aid,
                                             limit=1000, language=language)
        except Exception:
            continue
        matches: List[str] = []
        for v in (dv.get("values") or []):
            text = (v.get("value") or "").strip()
            tl = text.lower()
            if len(tl) < min_value_len or not re.search(r"[a-zа-яё]", tl):
                continue   # 跳过纯数字/过短，防自由文本误命中
            if _value_in_corpus(tl, corpus):
                matches.append(text)
        if matches:
            out[aid] = max(matches, key=len)   # 取最具体的
    return out


def autofill_required_dict_attrs(client, description_category_id: int, type_id: int,
                                 provided: Dict[Any, Any], *,
                                 language: str = "RU") -> Dict[Any, str]:
    """为类目【必填字典属性】里 provided 还没覆盖的，挑中性通用值兜底。

    只填能找到"通用"值的（strict=True）；找不到的留给人工/LLM —— 不乱猜。
    返回 {attribute_id: value_text}（只含新填的，不含 provided 已有的）。
    """
    from services.ozon_discovery import _resolve_provided
    attrs = client.get_category_attributes(description_category_id, type_id, language=language)
    out: Dict[Any, str] = {}
    for a in attrs:
        if not a.get("is_required") or not a.get("dictionary_id"):
            continue
        aid = a.get("id")
        if _resolve_provided(provided, aid, a.get("name") or "") not in (None, ""):
            continue   # 已有值，不动
        v = pick_neutral_dict_value(client, description_category_id, type_id, aid, strict=True)
        if v:
            out[aid] = v
    return out
