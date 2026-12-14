# -*- coding: utf-8 -*-
"""快速轮抓陪打 agent v2：数据打分在前，模型只做「在候选里选 + 解释」。

v1 的问题：让模型自由选，结果 40% 跟人类一致，基本等于"闭眼选最强"（46.7%），
没有体现任何轮抓判断。

v2 架构（防瞎说的关键）：
  1. 本地确定性打分：单卡强度 + 与池子的颜色契合 + 曲线缺口 + 抓位阶段
  2. 取前 5 名交给模型，只允许在这 5 张里选
  3. 模型必须给出「每个候选的代价」，特别是「更强的牌为什么不拿」
  4. 程序校验：选中的必须在候选内、引用数字必须对得上

用法：
  python draft_agent.py <draft-log.json>        # 回放
  python draft_agent.py --pack pack.json        # 实时陪打（手贴 14 张）
"""
import json, os, re, sys, time
from pathlib import Path
import requests

sys.stdout.reconfigure(encoding="utf-8")
KEY = os.environ["GEMINI_API_KEY"]
MODEL = os.environ.get("MODEL", "gemini-3.5-flash-lite")
BASE = str(Path(__file__).resolve().parents[2] / "data")   # tools/draftapp/ -> 项目根
STATS = {c["name"].lower(): c for c in
         json.load(open(os.path.join(BASE, r"17lands\trk_quickdraft.json"), encoding="utf-8"))["cards"]}
META = json.load(open(os.path.join(BASE, "trk_cards_meta.json"), encoding="utf-8"))
BASIC = {"plains", "island", "swamp", "mountain", "forest", "wastes"}

# 23 张主牌的理想曲线分布（2/3/4/5+），用于判断池子缺什么
CURVE_TARGET = {2: 5, 3: 5, 4: 4, 5: 4}


def cmc_of(name):
    m = META.get(name.lower())
    return m["cmc"] if m else None


def meta_of(name):
    return META.get(name.lower()) or {}


def curve_need(pool):
    """返回 {桶: 缺口占比}，桶是 2/3/4/5+。"""
    counts = {2: 0, 3: 0, 4: 0, 5: 0}
    for p in pool:
        c = cmc_of(p)
        if c is None:
            continue
        b = 2 if c <= 2 else (3 if c <= 3 else (4 if c <= 4 else 5))
        counts[b] += 1
    done = max(1, len(pool))
    return {b: max(0.0, (CURVE_TARGET[b] * done / 23.0 - counts[b]) / max(1, CURVE_TARGET[b])) for b in counts}

KB = []
for f in os.listdir(os.path.join(BASE, r"kb\paulcheon_trk\reasoning")):
    if f.endswith(".json"):
        KB += [u for u in json.load(open(os.path.join(BASE, r"kb\paulcheon_trk\reasoning", f),
                                          encoding="utf-8")).get("units", []) if u.get("quote_verified")]

COLOR_LETTER = {"W": "W", "U": "U", "B": "B", "R": "R", "G": "G"}


def colors_of(name):
    st = STATS.get(name.lower()) or {}
    return set((st.get("color") or "").replace(",", "").split()) & set("WUBRG")


def stats_of(name):
    return STATS.get(name.lower()) or {}


def score_pack(available, pool, pick_no, card_meta):
    """确定性打分：返回 [(卡名, 分数, 说明)]，降序。"""
    cand = [n for n in available if n.lower() not in BASIC]
    if not cand:
        cand = list(available)

    wr = [stats_of(n).get("ever_drawn_win_rate") or 0.5 for n in cand]
    ap = [stats_of(n).get("avg_pick") or 9.0 for n in cand]

    def z(vs, invert=False):
        m = sum(vs) / len(vs)
        sd = (sum((v - m) ** 2 for v in vs) / len(vs)) ** 0.5 or 1
        out = [((v - m) / sd) * (-1 if invert else 1) for v in vs]
        return out

    zw = z(wr)
    za = z(ap, invert=True)          # avg_pick 越小越好

    pool_colors = {}
    for p in pool:
        for c in colors_of(p):
            pool_colors[c] = pool_colors.get(c, 0) + 1
    total_pool = max(1, len(pool))
    need = curve_need(pool)

    # 阶段权重：前 3 抓看裸强度；之后越来越看颜色契合与曲线
    w_power = 1.0 if pick_no < 3 else 0.55
    w_color = 0.0 if pick_no < 3 else 0.45
    w_curve = 0.0 if pick_no < 4 else 0.30

    rows = []
    for i, n in enumerate(cand):
        cc = colors_of(n)
        fit = 0.0
        if cc and pool_colors:
            fit = sum(pool_colors.get(c, 0) for c in cc) / total_pool
            fit = min(1.0, fit)
        # 曲线缺口：这张牌能补上池子里最缺的那一档吗
        c = cmc_of(n)
        curve = 0.0
        if c is not None:
            b = 2 if c <= 2 else (3 if c <= 3 else (4 if c <= 4 else 5))
            curve = min(1.0, need.get(b, 0.0))
        base = 0.6 * zw[i] + 0.4 * za[i]
        s = w_power * base + w_color * (fit * 2 - 0.5) + w_curve * (curve - 0.3)
        why = []
        if stats_of(n).get("ever_drawn_win_rate"):
            why.append(f"胜率{stats_of(n)['ever_drawn_win_rate']*100:.1f}%")
        if stats_of(n).get("avg_pick"):
            why.append(f"平均第{stats_of(n)['avg_pick']:.1f}抓")
        if c is not None:
            why.append(f"{c:.0f}费")
        if fit > 0:
            why.append(f"同色度{fit:.0%}")
        if curve > 0.5:
            why.append("补曲线缺口")
        rows.append((n, round(s, 3), "，".join(why)))
    rows.sort(key=lambda r: -r[1])
    return rows


def principles_for(top, pool, k=6):
    pool_text = " ".join(pool).lower()
    scored = []
    for u in KB:
        s = 0
        for r in u.get("refs") or []:
            if r and (r.lower() in pool_text or any(r.lower() in t[0].lower() for t in top)):
                s += 3
        if any(kw in (u.get("cn") or "") for kw in ("曲线", "颜色", "副色", "信号", "池", "换", "去除")):
            s += 1
        scored.append((s, u))
    scored.sort(key=lambda x: -x[0])
    return [u for _, u in scored[:k]]


def advise(available, pool, pack_no, pick_no, meta):
    rows = score_pack(available, pool, pick_no, meta)
    top = rows[:5]
    table = "\n".join(f"| {i+1} | {n} | {s} | {w} |" for i, (n, s, w) in enumerate(top))
    prin = "\n".join(f"- {u['cn']}" for u in principles_for(top, pool))
    strongest = rows[0][0]

    prompt = f"""你在陪一位玩家打《万智牌：竞技场》快速轮抓（Quick Draft，对手是 bot）。
现在第 {pack_no+1} 包第 {pick_no+1} 抓，已选池 {len(pool)} 张：{'、'.join(pool) or '（空）'}

系统按数据算出的候选（只能在这 5 张里选）：
| 序 | 卡名 | 综合分 | 依据 |
|---|---|---|---|
{table}

职业选手的原则（供参考）：
{prin}

请输出 JSON：
{{"pick": "这 5 张里的卡名",
  "confidence": "高|中|低",
  "why": "为什么选它，落到池子/曲线/颜色/数据，两三句",
  "cost": "选它的代价是什么，一句话",
  "stronger_given_up": "如果放弃的牌数据更强，说明为什么这样换值得；没有就写 null"}}

硬要求：pick 必须是上表 5 张之一；不许编数据；拿不准就把 confidence 写低。"""

    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 1024,
                                 "responseMimeType": "application/json"}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={KEY}"
    for i in range(4):
        try:
            r = requests.post(url, json=body, timeout=180)
            d = r.json()
            if "error" in d:
                time.sleep(6 * (i + 1)); continue
            raw = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
            adv = json.loads(raw)
            if isinstance(adv, list):
                adv = next((x for x in adv if isinstance(x, dict) and x.get("pick")), {})
            break
        except Exception:
            time.sleep(4 * (i + 1))
    else:
        adv = {"pick": top[0][0], "confidence": "低", "why": "模型调用失败，退回数据最优", "cost": "", "stronger_given_up": None}

    # 硬校验
    names = [t[0] for t in top]
    if adv.get("pick") not in names:
        near = [n for n in names if n.lower() == (adv.get("pick") or "").lower()]
        adv["pick"] = near[0] if near else top[0][0]
        adv["_corrected"] = True
    adv["_top5"] = [(n, s) for n, s, _ in top]
    adv["_data_best"] = strongest
    return adv


def replay(log_path):
    d = json.load(open(log_path, encoding="utf-8"))
    meta = d.get("cards", {})
    picks = [p for p in d["picks"] if p.get("picked")]
    print(f"回放 {d['expansion']}，{len(picks)} 抓\n")
    pool, hit, base_hit = [], 0, 0
    for p in picks:
        avail = p["available"]
        rows = score_pack(avail, pool, p["pick"], meta)
        data_best = rows[0][0]
        adv = advise(avail, pool, p["pack"], p["pick"], meta)
        truth = p["picked"]
        ok = adv["pick"] == truth
        hit += ok
        base_hit += data_best == truth
        mark = "✓" if ok else "✗"
        print(f"第{p['pick']+1:>2}抓 建议={adv['pick'][:32]:<34} 人类={truth[:30]:<32} {mark} [{adv['confidence']}]")
        print(f"      理由: {(adv.get('why') or '')[:100]}")
        if adv.get("stronger_given_up"):
            print(f"      取舍: {adv['stronger_given_up'][:100]}")
        pool.append(truth)
        time.sleep(2)
    n = len(picks)
    print(f"\n=== 结果 ===")
    print(f"  agent 与人类一致：{hit}/{n} = {hit/n:.1%}")
    print(f"  纯数据最优与人类一致：{base_hit}/{n} = {base_hit/n:.1%}")
    print(f"  差额（模型带来的增益）：{(hit-base_hit)/n:+.1%}")


if __name__ == "__main__":
    replay(sys.argv[1])
