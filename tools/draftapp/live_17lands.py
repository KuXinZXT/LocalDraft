# -*- coding: utf-8 -*-
"""17Lands 实时查询层：给 agent 当工具用，不做全量镜像。

设计原则（用户定的）：
  - 数据每天变，绝不入库；用的时候现查
  - 查询失败要明说，不要拿旧数据糊弄
  - 控频，17Lands 会限流

对外三个函数：
  card_ratings(expansion, event_type)  -> 单卡胜率/抓位
  color_ratings(expansion, event_type) -> 色组胜率（含混色）
  archetype_table(expansion, event_type) -> 整理好的「哪个色组强」表
"""
import json, sys, time, datetime
import requests

BASE = "https://www.17lands.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
_HDR = {"User-Agent": UA, "Accept": "application/json"}


def _date_range(days=90):
    end = datetime.date.today()
    start = end - datetime.timedelta(days=days)
    return start.isoformat(), end.isoformat()


def _get(path, params):
    r = requests.get(BASE + path, params=params, headers=_HDR, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"17Lands {path} -> HTTP {r.status_code}")
    try:
        return r.json()
    except Exception:
        raise RuntimeError(f"17Lands {path} 返回的不是 JSON：{r.text[:120]}")


def card_ratings(expansion, event_type="QuickDraft", days=90):
    s, e = _date_range(days)
    data = _get("/card_ratings/data", {"expansion": expansion.upper(), "event_type": event_type,
                                       "start_date": s, "end_date": e})
    return data


def color_ratings(expansion, event_type="QuickDraft", days=90):
    s, e = _date_range(days)
    data = _get("/color_ratings/data", {"expansion": expansion.upper(), "event_type": event_type,
                                        "start_date": s, "end_date": e})
    return data


def archetype_table(expansion, event_type="QuickDraft", min_games=200, days=90):
    """返回 {'pure': [(名字, 胜率, 场次)], 'splash': [...], 'delta': [...]}"""
    rows = color_ratings(expansion, event_type, days)
    pure, splash = [], []
    for r in rows:
        if r.get("is_summary"):
            continue
        g = r.get("games") or 0
        if g < min_games:
            continue
        name = r.get("color_name") or ""
        wr = (r.get("wins") or 0) / g
        (splash if "+ Splash" in name else pure).append((name, wr, g))
    pure.sort(key=lambda x: -x[1])
    splash.sort(key=lambda x: -x[1])

    delta = []
    pm = {n: (w, g) for n, w, g in pure}
    for n, w, g in splash:
        base = n.replace(" + Splash", "")
        if base in pm:
            delta.append((base, pm[base][0], w, w - pm[base][0]))
    delta.sort(key=lambda x: x[3])
    return {"pure": pure, "splash": splash, "delta": delta,
            "queried_at": datetime.datetime.now().isoformat(timespec="seconds")}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    exp = sys.argv[1] if len(sys.argv) > 1 else "TRK"
    ev = sys.argv[2] if len(sys.argv) > 2 else "QuickDraft"
    t = archetype_table(exp, ev)
    print(f"{exp} / {ev}　查询于 {t['queried_at']}\n")
    print("纯两色：")
    for n, w, g in t["pure"][:12]:
        print(f"  {n:<18}{w*100:5.1f}%  ({g} 场)")
    print("\n混色 vs 纯色：")
    for n, pw, sw, d in t["delta"]:
        print(f"  {n:<16}纯 {pw*100:5.1f}% → 混 {sw*100:5.1f}%   {d*100:+5.1f}pt")
