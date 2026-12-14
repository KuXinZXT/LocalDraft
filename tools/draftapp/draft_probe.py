# -*- coding: utf-8 -*-
"""开局探针：真跑一局，把每一步的原始响应落盘。

实测结论（2026-12-11，TRK）：
  - 牌包是**卡牌 id 数组**，牌面信息在 /data/site_draft_card_info/<draft_id>
  - 真 8 座传包：每一抓收到的都是**另一包**（相邻两包重合 0 张），包内 14 → 13 → … → 1
  - 选牌传整数 card_id
  - 建局：GET /data/site_draft_next/<系列> 会 302 到 /data/site_draft_next/<32位id>

用法：
  python tools/draft_probe.py TRK
  python tools/draft_probe.py TRK --picks 5
  python tools/draft_probe.py TRK --by random
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # tools/draftapp/ -> 项目根
sys.path.insert(0, str(ROOT))

from app import config, l17, store  # noqa: E402

OUT_DIR = config.DATA / "drafts"


def pick_key(card: dict, ratings: dict, mode: str):
    if mode == "random":
        return random.random()
    r = ratings.get((card.get("name") or "").lower()) or {}
    ata = r.get("avg_pick")
    gih = r.get("ever_drawn_win_rate")
    if ata is not None:
        return (0, ata)
    if gih is not None:
        return (1, -gih)
    return (2, 99)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("set_code")
    ap.add_argument("--format", default="QuickDraft")
    ap.add_argument("--picks", type=int, default=42)
    ap.add_argument("--by", default="avg_pick", choices=["avg_pick", "random"])
    ap.add_argument("--sleep", type=float, default=0.6, help="每抓之间的间隔（秒）")
    args = ap.parse_args()
    code = args.set_code.upper()

    store.init()
    email, pwd = config.credentials()
    cookie = config.session_cookie()
    if not cookie and not (email and pwd):
        print("缺少凭据：先在应用里登录，或设置 L17_COOKIE / L17_EMAIL+L17_PASSWORD")
        return 2

    client = l17.Client(email, pwd, cookie)
    if not client.is_logged_in():
        print("登录中…")
        client.login()
    print(f"已登录（{'cookie' if cookie else 'password'}）")

    ratings = store.ratings_map(code, args.format)
    print(f"本地评级：{len(ratings)} 条")

    res = client.new_draft(code)
    draft_id = res["draft_id"]
    info = client.card_info(draft_id)
    print(f"draft_id = {draft_id}")
    print(f"第一包：{len(res['pack_ids'])} 张　pack={res['pack_number']} pick={res['pick_number']}")
    print(f"牌面信息：{len(info)} 张")

    raw_log = [{"type": "new_draft", "response": res, "info_size": len(info)}]
    ids = res["pack_ids"]
    sizes, rarities = [], Counter()
    pool, picks = [], []

    for step in range(args.picks):
        if not ids:
            print("包空了，结束")
            break
        cards = [info[str(i)] for i in ids if str(i) in info]
        rarities.update(c.get("rarity") or "?" for c in cards)
        sizes.append(len(ids))

        if step == 0:
            print("\n第一包牌面样例：")
            print(json.dumps(cards[0], ensure_ascii=False, indent=1)[:600])

        chosen = sorted(cards, key=lambda c: pick_key(c, ratings, args.by))[0]
        cid = next(i for i in ids if str(i) in info and info[str(i)] is chosen)
        before = [info[str(i)].get("name") for i in ids if str(i) in info]
        print(f"  第{step + 1:>2}抓  包内{len(ids):>2}张  选 {chosen.get('name')}")

        resp = client.make_pick(draft_id, cid)
        raw_log.append({"type": "make_pick", "card_id": cid, "response": resp})
        picks.append({"pick": step, "pack_number": resp.get("pack_number"),
                      "pick_number": resp.get("pick_number"), "pack": before,
                      "picked": chosen.get("name")})
        pool.append(chosen.get("name"))

        available = resp.get("available") or []
        if len(available) > len(ids):
            print(f"      → 换包：新包 {len(available)} 张")
        ids = available
        time.sleep(args.sleep)

    print("\n=== 实测 ===")
    print(f"包大小序列：{sizes}")
    print(f"稀有度累计：{dict(rarities)}")
    print(f"共抓 {len(pool)} 张")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"probe-{code}-{draft_id[:8]}.json"
    out.write_text(json.dumps({
        "draft_id": draft_id, "set": code, "format": args.format,
        "sizes": sizes, "rarities": dict(rarities),
        "picks": picks, "pool": pool, "raw": raw_log,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"原始数据：{out}")

    try:
        rep = client.replay(draft_id)
        (OUT_DIR / f"replay-{draft_id[:8]}.json").write_text(
            json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        print("回放数据已保存")
    except Exception as exc:
        print(f"回放没取到：{exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
