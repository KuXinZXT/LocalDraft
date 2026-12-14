# -*- coding: utf-8 -*-
"""导入一个系列：中文卡表 + 17Lands 评级 + 中文卡图。

用法：
  python tools/import_set.py TRK
  python tools/import_set.py TRK --no-images
  python tools/import_set.py TRK --format QuickDraft
"""
from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # tools/draftapp/ -> 项目根
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from app import config, images, sbwsz, store  # noqa: E402

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/158.0.0.0 Safari/537.36"


def fetch_ratings(set_code: str, fmt: str, days: int = 90) -> list[dict]:
    end = datetime.date.today()
    start = end - datetime.timedelta(days=days)
    r = requests.get("https://www.17lands.com/api/card_data", params={
        "expansion": set_code.upper(), "event_type": fmt,
        "start_date": start.isoformat(), "end_date": end.isoformat(),
    }, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=90)
    r.raise_for_status()
    payload = r.json()
    rows = payload.get("data") if isinstance(payload, dict) else payload
    out = []
    for row in rows or []:
        out.append({
            "name": row.get("name"),
            "uuid": (row.get("url") or "").split("/")[-1].split(".")[0].lower() or None,
            "color": row.get("color"),
            "rarity": row.get("rarity"),
            "ever_drawn_win_rate": row.get("ever_drawn_win_rate"),
            "opening_hand_win_rate": row.get("opening_hand_win_rate"),
            "drawn_win_rate": row.get("drawn_win_rate"),
            "drawn_improvement_win_rate": row.get("drawn_improvement_win_rate"),
            "avg_seen": row.get("avg_seen"),
            "avg_pick": row.get("avg_pick"),
            "pick_count": row.get("pick_count"),
            "seen_count": row.get("seen_count"),
            "game_count": row.get("game_count"),
            "play_rate": row.get("play_rate"),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("set_code")
    ap.add_argument("--format", default="QuickDraft")
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--size", default="normal", choices=["normal", "large", "small"])
    args = ap.parse_args()
    code = args.set_code.upper()

    store.init()

    print(f"[1/4] 拉中文卡表 {code} …")
    meta, cards = sbwsz.fetch_set(code)
    print(f"      {meta['name']}　{len(cards)} 张　{meta['released_at'] or '—'}")
    store.upsert_set(meta)
    store.upsert_cards(cards)

    print(f"[2/4] 拉 17Lands 评级（{args.format}）…")
    try:
        ratings = fetch_ratings(code, args.format)
    except Exception as exc:
        ratings = []
        print(f"      失败：{exc}")
    if ratings:
        by_uuid = {c["uuid"]: c for c in cards}
        by_name = {c["name_en"].lower(): c for c in cards}
        hit = 0
        for row in ratings:
            local = by_uuid.get(row.get("uuid") or "") or by_name.get((row.get("name") or "").lower())
            if local:
                row["name_zh"] = local.get("name_zh") or ""
                row["color"] = row.get("color") or local.get("colors") or ""
                hit += 1
        store.upsert_ratings(code, args.format, ratings)
        print(f"      {len(ratings)} 条，中文对齐 {hit}")
    else:
        print("      跳过（没有评级数据，界面会缺徽章）")

    if args.no_images:
        print("[3/4] 跳过卡图")
        print("[4/4] 完成")
        return 0

    print(f"[3/4] 下载中文卡图（{args.size}）…")
    stats = images.download_set(code, cards, size=args.size,
                                progress=lambda d, t: print(f"      {d}/{t}", flush=True))
    if stats["paths"]:
        store.set_image_paths(code, stats["paths"])
    print(f"      新下载 {stats['downloaded']}，已有 {stats['skipped']}，失败 {stats['failed']}，"
          f"{stats['bytes'] / 1048576:.1f} MB，{stats['seconds']} 秒")
    for err in stats["errors"]:
        print(f"      ! {err}")

    print("[4/4] 完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
