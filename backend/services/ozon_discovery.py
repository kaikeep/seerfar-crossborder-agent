# -*- coding: utf-8 -*-
"""Ozon 上架要求「发现」工具——把"按类目猜必填字段"变成"Ozon 亲口告诉你要什么"。

解决上架的两个喂料口（①类目映射 ②必填属性）：
  1. find_categories(关键词)  → 在类目树里搜出候选 (description_category_id, type_id)
  2. category_required_fields() → 拉该 (类目,类型) 的属性表，分出【必填/字典/可选】，
                                  并为必填字典属性取几个合法取值样例
只读，不上架、不改账号数据。mock 模式给样例（离线可测），real 模式真查 Ozon。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


# ════════════════════════════════════════════════════════════════
# 类目树搜索
# ════════════════════════════════════════════════════════════════
def _walk_tree(nodes: List[Dict[str, Any]], parent_cat_id: Optional[int],
               parent_path: List[str], out: List[Dict[str, Any]]) -> None:
    """递归展平类目树：遇到带 type_id 的叶子 → 记 (最近的 description_category_id, type_id)。"""
    for n in nodes or []:
        name = n.get("category_name") or n.get("type_name") or ""
        path = parent_path + [name] if name else parent_path
        if n.get("type_id"):
            out.append({
                "description_category_id": parent_cat_id,
                "type_id": n["type_id"],
                "type_name": n.get("type_name"),
                "path": " > ".join(path),
            })
        # 进入下一层时，更新"最近的 description_category_id"
        cat_id = n.get("description_category_id") or parent_cat_id
        if n.get("children"):
            _walk_tree(n["children"], cat_id, path, out)


def flatten_tree(tree: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """类目树 → 全部 (description_category_id, type_id, type_name, path) 叶子。"""
    out: List[Dict[str, Any]] = []
    _walk_tree(tree, None, [], out)
    return out


def find_categories(client, keyword: str, language: str = "ZH_HANS",
                    limit: int = 15) -> List[Dict[str, Any]]:
    """在 Ozon 类目树里按关键词搜候选 (类目,类型)。关键词大小写不敏感，匹配 path/type_name。"""
    leaves = flatten_tree(client.get_category_tree(language=language))
    kw = (keyword or "").strip().lower()
    if not kw:
        return leaves[:limit]
    hits = [lf for lf in leaves
            if kw in (lf.get("path") or "").lower()
            or kw in (lf.get("type_name") or "").lower()]
    return hits[:limit]


# ════════════════════════════════════════════════════════════════
# 必填字段汇总
# ════════════════════════════════════════════════════════════════
def category_required_fields(client, description_category_id: int, type_id: int,
                             with_values: bool = True, language: str = "ZH_HANS",
                             value_sample: int = 5) -> Dict[str, Any]:
    """拉某 (类目,类型) 的属性表，分类汇总。

    返回 {required:[...], optional_count, dictionary_required:[...], total}。
    required 每项 {id, name, is_collection, is_dictionary, sample_values?}。
    """
    attrs = client.get_category_attributes(description_category_id, type_id, language=language)
    required, dict_required = [], []
    optional = 0
    for a in attrs:
        is_dict = bool(a.get("dictionary_id"))   # dictionary_id>0 → 取值必须从字典选
        if not a.get("is_required"):
            optional += 1
            continue
        item = {
            "id": a.get("id"),
            "name": a.get("name"),
            "is_collection": bool(a.get("is_collection")),
            "is_dictionary": is_dict,
            "type": a.get("type"),
        }
        if is_dict and with_values:
            try:
                vals = client.get_attribute_values(
                    description_category_id, type_id, a["id"], limit=value_sample, language=language)
                item["sample_values"] = [v.get("value") for v in (vals.get("values") or [])][:value_sample]
            except Exception as e:  # noqa: BLE001
                item["sample_values_error"] = f"{type(e).__name__}: {e}"
            dict_required.append(item)
        required.append(item)
    return {
        "description_category_id": description_category_id,
        "type_id": type_id,
        "total_attributes": len(attrs),
        "required": required,
        "required_count": len(required),
        "dictionary_required": dict_required,
        "optional_count": optional,
    }


def _lookup_dict_value_id(client, description_category_id, type_id, attribute_id,
                          text, language="ZH_HANS", max_pages: int = 8):
    """字典属性：把文本值匹配成 Ozon 的 dictionary_value_id。查不到返回 None。

    翻多页（每页 1000，最多 max_pages 页）——大字典（如品牌上万条）单页 200 找不到
    合法值会导致属性被丢、内容评分上不去。精确匹配立即返回；否则记第一个包含匹配兜底。
    """
    t = str(text).strip().lower()
    if not t:
        return None
    last_id = 0
    contains_hit = None
    for _ in range(max_pages):
        try:
            res = client.get_attribute_values(
                description_category_id, type_id, attribute_id,
                limit=1000, last_value_id=last_id, language=language)
        except Exception:
            break
        vals = res.get("values") or []
        if not vals:
            break
        for v in vals:
            vv = str(v.get("value") or "").strip().lower()
            if vv == t:
                return v.get("id")                     # 精确，立即返回
            if contains_hit is None and len(vv) >= 2 and (t in vv or vv in t):
                contains_hit = v.get("id")             # 记包含兜底，继续找精确
        if not res.get("has_next"):
            break
        last_id = vals[-1].get("id") or 0
    return contains_hit


def map_required_attributes(client, description_category_id: int, type_id: int,
                            provided: Dict[Any, Any], language: str = "ZH_HANS") -> Dict[str, Any]:
    """把 {属性id 或 名称关键词: 文本值} 映射成 Ozon `attributes` 数组。

    - 字典属性自动查 `dictionary_value_id`（查不到则按文本传，Ozon 可能拒）。
    - 返回 {"attributes": [...可直接进 import item...], "missing": [必填但没给值的]}。
    这样调用方（上架前）一眼看到"还差哪些值要你填"，填齐即可真上架。
    """
    attrs_meta = client.get_category_attributes(description_category_id, type_id, language=language)
    provided = provided or {}
    result: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []
    for a in attrs_meta:
        if not a.get("is_required"):
            continue
        aid = a.get("id")
        name = a.get("name") or ""
        # 取值：先按 id（int 或 str），再按名称关键词匹配
        val = provided.get(aid)
        if val is None:
            val = provided.get(str(aid))
        if val is None:
            for k, v in provided.items():
                if isinstance(k, str) and k and k in name:
                    val = v
                    break
        if val is None or val == "":
            missing.append({"id": aid, "name": name, "is_dictionary": bool(a.get("dictionary_id"))})
            continue
        entry: Dict[str, Any] = {"id": aid, "complex_id": 0}
        if a.get("dictionary_id"):
            dvid = _lookup_dict_value_id(client, description_category_id, type_id, aid, val, language)
            entry["values"] = ([{"dictionary_value_id": dvid, "value": str(val)}] if dvid
                               else [{"value": str(val)}])
        else:
            entry["values"] = [{"value": str(val)}]
        result.append(entry)
    return {"attributes": result, "missing": missing}


def _resolve_provided(provided: Dict[Any, Any], aid: Any, name: str) -> Any:
    """从 provided 里给某属性找值：精确 id > 精确名(忽略大小写)。
    不用子串匹配——避免「Форма полей」误配到「Пол」这类坑。"""
    if aid in provided:
        return provided[aid]
    if str(aid) in provided:
        return provided[str(aid)]
    nl = (name or "").strip().lower()
    for k, v in provided.items():
        if isinstance(k, str) and k.strip().lower() == nl:
            return v
    return None


def map_attributes(client, description_category_id: int, type_id: int,
                   provided: Dict[Any, Any], *, language: str = "RU",
                   include_optional: bool = True) -> Dict[str, Any]:
    """把 {属性id 或 属性名: 文本值} 映射成 Ozon `attributes`，**含可选属性**（涨内容评分）。

    与 map_required_attributes 区别：① include_optional=True 时把所有有值的可选属性也填上
    （Ozon 内容评分按填充比例给分）；② 用精确名匹配，不用子串（防 Пол/полей 误配）。
    返回 {attributes, missing（仅必填缺的）, filled_count, total}。
    """
    attrs_meta = client.get_category_attributes(description_category_id, type_id, language=language)
    provided = provided or {}
    result: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []
    for a in attrs_meta:
        aid = a.get("id")
        name = a.get("name") or ""
        required = bool(a.get("is_required"))
        if not required and not include_optional:
            continue
        val = _resolve_provided(provided, aid, name)
        if val is None or val == "":
            if required:
                missing.append({"id": aid, "name": name, "is_dictionary": bool(a.get("dictionary_id"))})
            continue
        entry: Dict[str, Any] = {"id": aid, "complex_id": 0}
        if a.get("dictionary_id"):
            dvid = _lookup_dict_value_id(client, description_category_id, type_id, aid, val, language)
            if not dvid:
                # 值不在 Ozon 字典里 → 不提交（自由文本会被拒「Неверное значение」）。
                # 必填的记进 missing 让人工换合法值；可选的直接跳过。
                if required:
                    missing.append({"id": aid, "name": name, "is_dictionary": True,
                                    "bad_value": str(val)})
                continue
            entry["values"] = [{"dictionary_value_id": dvid, "value": str(val)}]
        else:
            entry["values"] = [{"value": str(val)}]
        result.append(entry)
    return {"attributes": result, "missing": missing,
            "filled_count": len(result), "total": len(attrs_meta)}


def discover(client, keyword: str, language: str = "ZH_HANS",
             with_values: bool = True) -> Dict[str, Any]:
    """一站式：搜类目 → 对第一个命中拉必填字段。返回结构供 CLI/接口打印。"""
    matches = find_categories(client, keyword, language=language)
    result: Dict[str, Any] = {"keyword": keyword, "mode": client.mode, "matches": matches}
    if matches:
        top = matches[0]
        result["picked"] = top
        result["fields"] = category_required_fields(
            client, top["description_category_id"], top["type_id"],
            with_values=with_values, language=language)
    return result
