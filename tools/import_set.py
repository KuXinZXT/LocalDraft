# -*- coding: utf-8 -*-
"""导入一个系列：中文卡表 + 17Lands 评级 + 中文卡图。

用法：
  python tools/import_set.py TRK
  python tools/import_set.py TRK --no-images
  python tools/import_set.py TRK --format QuickDraft
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import images, l17, sbwsz, store  # noqa: E402


def fetch_ratings(set_code: str, fmt: str, days: int = 90) -> list[dict]:
    """保留这个别名，方便脚本里直接调用；实现只有一份，在 app/l17.py。"""
    return l17.fetch_ratings(set_code, fmt, days)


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
