"""Mock Draft 历史与按局缓存。回放在本地用当前卡表重新补全。"""
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import config, store


def cache_path(key):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key):
        raise ValueError("无效的轮抓编号")
    return config.DATA / "drafts" / f"replay-{key}.json"


def history(records):
    formats = {r["id"]: r["format"] for r in store.list_drafts(-1)}
    with store.transaction() as con:
        saved = dict(con.execute("SELECT key,value FROM meta WHERE key LIKE 'format:%'"))
    rows = []
    for h in records:
        key = h["link_uuid"]
        rows.append(dict(draft_id=key, set=h["expansion"], created_at=h["created_at"],
                         completed_at=h.get("completed_at"), completed=bool(h.get("completed_at")),
                         format=h.get("format") or formats.get(key) or saved.get("format:" + key),
                         cached=cache_path(key).is_file()))
    return sorted(rows, key=lambda r: r["created_at"], reverse=True)


def cached_history():
    rows = []
    for path in (config.DATA / "drafts").glob("replay-*.json"):
        key = path.stem[7:]
        try:
            meta = store.get_meta("replay:" + key)
            if meta:
                rows.append(json.loads(meta))
            else:
                # 兼容早期探测工具留下的原始样本
                raw = json.loads(path.read_text("utf-8"))
                if raw.get("picks"):
                    rows.append(dict(draft_id=key, set=raw["expansion"], created_at="",
                                     completed=True, cached=True))
        except (ValueError, KeyError, OSError, AttributeError):
            continue
    return sorted(rows, key=lambda r: r["created_at"], reverse=True)


def translate(raw, enrich, fmt):
    if not isinstance(raw, dict) or not raw.get("picks"):
        raise ValueError("暂无回放，请确认该局已结束")
    code = raw["expansion"]
    ratings = raw.get("card_performance_data") or {}
    seats = raw.get("num_seats")
    cards, index, steps = [], {}, []

    def card_id(c):
        k = (c["name"], c.get("image_url"))
        if k not in index:
            card = enrich(c, code, fmt or "QuickDraft")
            rating = ratings.get(c["name"]) or {}
            for field, src in (("gihwr", "game_in_hand_win_rate"), ("ata", "avg_pick_position"),
                               ("alsa", "avg_seen_position")):
                if card["stats"].get(field) is None:
                    card["stats"][field] = rating.get(src)
            index[k] = len(cards)
            cards.append(card)
        return index[k]

    taken = {}
    for p in raw["picks"]:
        pack, pick = p["pack_number"], p["pick_number"]
        chosen = card_id(p["pick"])
        available = list(map(card_id, p["available"]))
        missing = list(map(card_id, p.get("known_missing") or []))
        # 同一包转回来时，缺牌也包括自己前一圈拿走的牌。重复牌只扣一次。
        if seats and missing:
            for earlier in range(pick - seats, -1, -seats):
                own = taken.get((pack, earlier))
                if own in missing:
                    missing.remove(own)
        taken[pack, pick] = chosen
        steps.append(dict(pack_number=pack, pick_number=pick, available=available,
                          pick=chosen, missing=missing))
    return dict(set=code, cards=cards, steps=steps, seats=seats)


def replay(key, client, enrich, created="", fmt=None, offline=False):
    path = cache_path(key)
    fmt = store.get_meta("format:" + key) or fmt
    try:
        raw = json.loads(path.read_text("utf-8"))
        return translate(raw, enrich, fmt)
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
        if offline:
            raise ValueError("缓存缺失或损坏，请联网重新打开该局") from None
    raw = client().replay(key)
    result = translate(raw, enrich, fmt)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump(raw, f, ensure_ascii=False)
    Path(f.name).replace(path)
    meta = dict(draft_id=key, set=result["set"], created_at=created, completed=True,
                format=fmt, cached=True)
    store.set_meta("replay:" + key, json.dumps(meta))
    return result
