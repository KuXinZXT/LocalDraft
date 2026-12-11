# -*- coding: utf-8 -*-
"""中文卡库（大学院废墟 / MTGCH，API 基址 sbwsz.com）。

把「外部接口会变」关在这一个文件里：字段名只在这里出现一次。
实测字段（2026-12）：display_name / display_name_zh / display_type_line /
oracle_text_html / flavor_text_html / image_url / rarity / collector_number / id。
"""
from __future__ import annotations

import html
import re
import time

import requests

BASE = "https://sbwsz.com/api/v1"
UA = "mtga-local-draft/0.1 (personal fan project)"
HEADERS = {"User-Agent": UA, "Accept": "application/json"}

_TAG = re.compile(r"<[^>]+>")
_P = re.compile(r"<p[^>]*>(.*?)</p>", re.S | re.I)
_MANA = re.compile(r"\{([^}]+)\}")

_session = requests.Session()
_session.headers.update(HEADERS)


def _get(path: str, **params):
    r = _session.get(BASE + path, params=params or None, timeout=60)
    r.raise_for_status()
    return r.json()


def _text(fragment: str) -> str:
    s = _TAG.sub("", fragment or "")
    s = html.unescape(s).replace("\xa0", " ")
    return s.strip()


def _paras(fragment: str) -> list[str]:
    parts = [_text(p) for p in _P.findall(fragment or "")]
    if not parts:
        single = _text(fragment or "")
        return [single] if single else []
    return [p for p in parts if p]


def mana_value(mana_cost_html: str) -> float:
    """从 '{2}{W}{U}' 这类文本算总法术力费用（X 记 0）。"""
    total = 0.0
    for token in _MANA.findall(_text(mana_cost_html)):
        token = token.upper()
        if token.isdigit():
            total += int(token)
        elif token in ("X", "Y", "Z"):
            continue
        elif token in ("W", "U", "B", "R", "G", "C", "S", "P"):
            total += 1
        elif token.startswith("2/") or token.startswith("H"):
            total += 1
    return total


def colors_of(mana_cost_html: str) -> str:
    found = {t.upper() for t in _MANA.findall(_text(mana_cost_html))}
    return "".join(c for c in "WUBRG" if c in found)


def list_sets() -> list[dict]:
    raw = _get("/sets/")
    out = []
    for s in raw if isinstance(raw, list) else []:
        code = s.get("code")
        if not code:
            continue
        out.append({
            "code": code,
            "name": s.get("name") or code,
            "set_type": s.get("set_type") or "",
            "released_at": s.get("released_at") or s.get("release_date") or "",
            "card_count": s.get("card_count") or s.get("card_num") or 0,
        })
    return out


def fetch_set(code: str, page_size: int = 9999) -> tuple[dict, list[dict]]:
    """返回 (系列信息, 归一化后的卡牌列表)。"""
    info = _get(f"/set/{code.upper()}/")
    set_info = info.get("set_info") or {}
    items: list[dict] = []
    page = 1
    while True:
        data = _get(f"/set/{code.upper()}/cards/", page=page, page_size=page_size)
        batch = data.get("items") or []
        items.extend(batch)
        pages = int(data.get("total_pages") or 1)
        if page >= pages or not batch:
            break
        page += 1
        time.sleep(0.2)

    if not items:
        raise RuntimeError(f"系列 {code} 返回 0 张卡")

    cards = [normalize(item) for item in items]
    meta = {
        "code": code.upper(),
        "name": set_info.get("name") or code.upper(),
        "set_type": set_info.get("set_type") or "",
        "released_at": (set_info.get("released_at") or set_info.get("release_date") or "")[:10],
        "card_count": len(cards),
    }
    return meta, cards


def normalize(item: dict) -> dict:
    faces = item.get("other_faces") or []
    return {
        "uuid": (item.get("id") or "").lower(),
        "set_code": (item.get("set") or "").upper(),
        "collector": str(item.get("collector_number") or ""),
        "name_en": item.get("display_name") or "",
        "name_zh": item.get("display_name_zh") or "",
        "type_zh": item.get("display_type_line") or "",
        "oracle_zh": "\n".join(_paras(item.get("oracle_text_html") or "")),
        "flavor_zh": "\n".join(_paras(item.get("flavor_text_html") or "")),
        "flavor_name_zh": item.get("display_flavor_name_zh") or "",
        "mana_cost": _text(item.get("mana_cost_html") or ""),
        "cmc": mana_value(item.get("mana_cost_html") or ""),
        "colors": colors_of(item.get("mana_cost_html") or ""),
        "rarity": item.get("rarity") or "",
        "layout": item.get("layout") or ("double_faced" if faces else "normal"),
        "is_double_faced": 1 if faces or item.get("is_double_faced") else 0,
        "image_url": item.get("image_url") or "",
        "art_crop": item.get("art_crop") or "",
        "back_name_en": (faces[0].get("display_name") if faces else "") or "",
        "back_image_url": (faces[0].get("image_url") if faces else "") or "",
        "other_faces": len(faces),
    }
