# -*- coding: utf-8 -*-
"""本地服务：把 17Lands 牌局、本地卡表、本地卡图串起来。

只监听 127.0.0.1，单用户单进程，状态放内存（本局）+ SQLite（历史）。
"""
from __future__ import annotations

import json
import mimetypes
import random
import threading
import traceback
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config, images, l17, sbwsz, store, mock_history

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"

_lock = threading.Lock()
STATE: dict = {
    "client": None,
    "draft": None,      # 当前牌局
    "cards": {},        # set_code -> {uuid: card, name_lower: card}
    "ratings": {},      # (set, fmt) -> {name_lower: rating}
    "importing": {},    # set_code -> {"done": n, "total": n, "stage": str}
}


# ---------------------------------------------------------------- 卡表缓存

def card_index(set_code: str) -> dict:
    key = set_code.upper()
    idx = STATE["cards"].get(key)
    if idx is None:
        cards = store.get_cards(key)
        idx = {"by_uuid": {c["uuid"]: c for c in cards},
               "by_name": {c["name_en"].lower(): c for c in cards},
               "all": cards}
        STATE["cards"][key] = idx
    return idx


def rating_index(set_code: str, fmt: str) -> dict:
    key = (set_code.upper(), fmt)
    idx = STATE["ratings"].get(key)
    if idx is None:
        idx = store.ratings_map(set_code, fmt)
        STATE["ratings"][key] = idx
    return idx


def clear_cache(set_code: str | None = None) -> None:
    if set_code:
        STATE["cards"].pop(set_code.upper(), None)
        for key in [k for k in STATE["ratings"] if k[0] == set_code.upper()]:
            STATE["ratings"].pop(key, None)
    else:
        STATE["cards"].clear()
        STATE["ratings"].clear()


# ---------------------------------------------------------------- 出牌

def enrich_card(card: dict, set_code: str, fmt: str) -> dict:
    """17Lands 的牌（含 card_id）→ 界面要的牌（中文名、费用、颜色、本地图、评级）。"""
    uid = l17.uuid_in(card.get("image_url") or "")
    idx = card_index(set_code)
    local = idx["by_uuid"].get(uid) if uid else None
    if local is None:
        local = idx["by_name"].get((card.get("name") or "").lower())

    rating = rating_index(set_code, fmt).get((card.get("name") or "").lower()) or {}

    out = {
        "card_id": card.get("card_id"),
        "name": card.get("name") or "",
        "uuid": uid or (local or {}).get("uuid"),
        "name_zh": (local or {}).get("name_zh") or (rating.get("name_zh") or ""),
        "types": card.get("types") or [],
        "type_zh": (local or {}).get("type_zh") or "",
        "rarity": card.get("rarity") or (local or {}).get("rarity") or "",
        "layout": card.get("layout") or "normal",
        "cmc": (local or {}).get("cmc") if (local or {}).get("cmc") is not None else card.get("cmc"),
        "colors": (local or {}).get("colors") or (rating.get("color") or ""),
        "mana_cost": (local or {}).get("mana_cost") or "",
        "oracle_zh": (local or {}).get("oracle_zh") or "",
        "flavor_zh": (local or {}).get("flavor_zh") or "",
        "stats": {
            "gihwr": rating.get("ever_drawn_win_rate"),
            "ohwr": rating.get("opening_hand_win_rate"),
            "gdwr": rating.get("drawn_win_rate"),
            "iwd": rating.get("drawn_improvement_win_rate"),
            "alsa": rating.get("avg_seen"),
            "ata": rating.get("avg_pick"),
            "play_rate": rating.get("play_rate"),
            "games": rating.get("game_count"),
            "picks": rating.get("pick_count"),
        },
        "image": (f"/img/{set_code.upper()}/{(local or {}).get('uuid')}.webp"
                  if (local or {}).get("image_path") else (card.get("image_url") or "")),
        "image_remote": card.get("image_url") or "",
    }
    return out


def pack_from_ids(ids: list, info: dict, set_code: str, fmt: str) -> list[dict]:
    """牌包是 id 数组，按本局缓存的牌面信息翻译成界面卡片。"""
    out = []
    for cid in ids or []:
        card = info.get(str(cid))
        if not card:
            continue
        out.append(enrich_card({**card, "card_id": cid}, set_code, fmt))
    return out


def get_client(force: bool = False) -> l17.Client:
    with _lock:
        client = STATE["client"]
        if client is None or force:
            email, pwd = config.credentials()
            client = l17.Client(email, pwd, config.session_cookie())
            STATE["client"] = client
        return client


def draft_view() -> dict | None:
    d = STATE["draft"]
    if not d:
        return None
    return {
        "draft_id": d["draft_id"],
        "set": d["set"],
        "format": d["format"],
        "pack_number": d.get("pack_number"),
        "pick_number": d.get("pick_number"),
        "pack": d.get("pack") or [],
        "pool": d.get("pool") or [],
        "finished": bool(d.get("finished")),
        "demo": bool(d.get("demo")),
    }


# ---------------------------------------------------------------- 本地预览牌包

DEMO_LAYOUT = [("rare", 1), ("uncommon", 3), ("common", 10)]


def demo_pack(set_code: str, fmt: str) -> list[dict]:
    """从本地卡表发一包：1 稀有 + 3 非普通 + 10 普通，只取有评级的可轮抽牌。"""
    idx = card_index(set_code)
    ratings = rating_index(set_code, fmt)
    usable = [c for c in idx["all"]
              if c["name_en"].lower() in ratings
              and c["rarity"] in ("common", "uncommon", "rare", "mythic")
              and c["image_path"]]
    by_rarity: dict[str, list] = {}
    for c in usable:
        by_rarity.setdefault(c["rarity"], []).append(c)
    # 稀有和秘稀合成一个池，模拟补充包里的「稀有槽」
    rare_pool = by_rarity.get("rare", []) + by_rarity.get("mythic", [])
    random.shuffle(rare_pool)

    picked: list[dict] = []
    for rarity, count in DEMO_LAYOUT:
        source = rare_pool if rarity == "rare" else by_rarity.get(rarity, [])
        for c in source:
            if count <= 0:
                break
            if c in picked:
                continue
            picked.append(c)
            count -= 1

    cards = [enrich_card({"name": c["name_en"], "rarity": c["rarity"], "types": []},
                         set_code, fmt) for c in picked]
    random.shuffle(cards)
    return cards


def demo_pick(d: dict, card: dict) -> None:
    """本地预览的选牌：拿走这一张（只拿一张，同名基本地不会连带拿走），包空了发下一包，三包抓完结束。"""
    with _lock:
        key = card.get("uuid") or card.get("name")
        before = [c["name"] for c in d["pack"]]
        for i, c in enumerate(d["pack"]):
            if (c.get("uuid") or c.get("name")) == key:
                d["pack"].pop(i)
                break
        d["pool"].append(card)
        d["picks"].append({"pack": before, "picked": card.get("name"),
                           "pack_number": d.get("pack_number"), "pick_number": d.get("pick_number")})
        if d["pack"]:
            d["pick_number"] = d.get("pick_number", 0) + 1
            return
        d["pack_number"] = d.get("pack_number", 0) + 1
        d["pick_number"] = 0
        if d["pack_number"] >= 3:
            d["finished"] = True
            store.save_draft({"id": d["draft_id"], "set_code": d["set"], "format": d["format"],
                              "picks": d["picks"], "pool": d["pool"],
                              "finished_at": store.now(), "note": "本地预览"})
        else:
            d["pack"] = demo_pack(d["set"], d["format"])


# ---------------------------------------------------------------- 导入系列

def import_set_async(set_code: str, fmt: str = "QuickDraft") -> dict:
    code = set_code.upper()
    if STATE["importing"].get(code, {}).get("running"):
        return STATE["importing"][code]
    STATE["importing"][code] = {"running": True, "stage": "拉卡表", "done": 0, "total": 0}

    def run():
        info = STATE["importing"][code]
        try:
            meta, cards = sbwsz.fetch_set(code)
            store.upsert_set(meta)
            store.upsert_cards(cards)
            info.update(stage="拉评级", total=len(cards))
            try:
                rows = l17.fetch_ratings(code, fmt)
            except Exception:
                rows = []
            if rows:
                by_uuid = {c["uuid"]: c for c in cards}
                by_name = {c["name_en"].lower(): c for c in cards}
                for row in rows:
                    local = by_uuid.get(row.get("uuid") or "") or by_name.get((row.get("name") or "").lower())
                    if local:
                        row["name_zh"] = local.get("name_zh") or ""
                store.upsert_ratings(code, fmt, rows)
            info.update(stage="下载卡图", total=len(cards), done=0)

            def progress(done, total):
                info.update(done=done, total=total)

            stats = images.download_set(code, cards, progress=progress)
            if stats["paths"]:
                store.set_image_paths(code, stats["paths"])
            clear_cache(code)
            info.update(stage="完成", done=stats["downloaded"] + stats["skipped"], total=stats["total"])
        except Exception as exc:
            info.update(stage=f"失败：{exc}")
            traceback.print_exc()
        finally:
            info["running"] = False

    threading.Thread(target=run, daemon=True).start()
    return STATE["importing"][code]


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "LocalDraft/0.1"

    def log_message(self, fmt, *args):  # 安静一点
        if "/api/" in (args[0] if args else ""):
            return
        super().log_message(fmt, *args)

    # ---------------------------------------------------------- 工具

    def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data, status: int = 200):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, exc: Exception, status: int = 500):
        self._json({"ok": False, "error": str(exc), "kind": type(exc).__name__}, status)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---------------------------------------------------------- 路由

    def do_GET(self):
        try:
            self._route_get()
        except Exception as exc:
            traceback.print_exc()
            self._error(exc)

    def do_POST(self):
        try:
            self._route_post()
        except Exception as exc:
            traceback.print_exc()
            self._error(exc)

    def _route_get(self):
        url = urlparse(self.path)
        path, qs = url.path, parse_qs(url.query)

        if path.startswith("/img/"):
            return self._serve_image(path)
        if path.startswith("/static/"):
            return self._serve_static(path)
        if path in ("/", "/index.html"):
            return self._serve_static("/static/index.html")

        if path == "/api/window":
            # 持续连接随窗口销毁而断开，后台标签页的定时器限速不会影响退出判断。
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with _lock:
                windows.add(self)
            try:
                while True:
                    self.wfile.write(b": alive\n\n")
                    time.sleep(1)
            except OSError:
                return
            finally:
                with _lock:
                    windows.discard(self)

        if path == "/api/state":
            client = get_client()
            st = (client.status() if (client.email or client.cookie)
                  else {"email": "", "has_password": False, "has_cookie": False,
                        "logged_in": False, "enc": None})
            return self._json({
                "ok": True,
                "account": st,
                "settings": config.settings(),
                "sets": store.list_sets(),
                "draft": draft_view(),
            })

        if path == "/api/expansions":
            try:
                return self._json({"ok": True, "expansions": get_client().expansions()})
            except Exception as exc:
                return self._json({"ok": False, "error": str(exc), "expansions": {}}, 200)

        if path == "/api/cards":
            code = (qs.get("set") or [""])[0]
            if not code:
                return self._error(ValueError("缺少 set 参数"), 400)
            idx = card_index(code)
            ratings = rating_index(code, config.settings().get("format", "QuickDraft"))
            cards = []
            for c in idx["all"]:
                r = ratings.get(c["name_en"].lower()) or {}
                cards.append({
                    "uuid": c["uuid"], "name": c["name_en"], "name_zh": c["name_zh"],
                    "cmc": c["cmc"], "colors": c["colors"], "rarity": c["rarity"],
                    "type_zh": c["type_zh"], "oracle_zh": c["oracle_zh"],
                    "image": f"/img/{code.upper()}/{c['uuid']}.webp" if c["image_path"] else "",
                    "stats": {"gihwr": r.get("ever_drawn_win_rate"), "alsa": r.get("avg_seen"),
                              "ata": r.get("avg_pick"), "play_rate": r.get("play_rate"),
                              "games": r.get("game_count")},
                })
            return self._json({"ok": True, "set": code.upper(), "cards": cards,
                               "ratings_at": store.ratings_fetched_at(code, config.settings().get("format", "QuickDraft"))})

        if path == "/api/import/status":
            code = (qs.get("set") or [""])[0].upper()
            return self._json({"ok": True, "status": STATE["importing"].get(code) or {"running": False}})

        if path == "/api/history":
            rows = (mock_history.cached_history() if "offline" in qs
                    else mock_history.history(get_client().history()))
            return self._json({"ok": True, "history": rows})

        if path == "/api/drafts":
            return self._json({"ok": True, "drafts": store.list_drafts()})

        if path.startswith("/api/draft/") and path.endswith("/replay"):
            draft_id = path.split("/")[3]
            data = mock_history.replay(draft_id, get_client, enrich_card,
                                       qs.get("created", [""])[0], qs.get("format", [None])[0],
                                       offline="offline" in qs)
            return self._json({"ok": True, "replay": data})

        return self._error(FileNotFoundError(f"没有这个路径：{path}"), 404)

    def _route_post(self):
        url = urlparse(self.path)
        path = url.path
        body = self._body()

        if path == "/api/login":
            email = (body.get("email") or "").strip()
            pwd = body.get("password") or ""
            cookie = (body.get("cookie") or "").strip()
            if cookie:
                config.set_cookie(cookie)
            elif email and pwd:
                config.set_credentials(email, pwd)
            else:  # 用已保存的凭据自动登录
                email, pwd = config.credentials()
                if not (email and pwd) and not config.session_cookie():
                    return self._error(RuntimeError("还没有保存账号密码或 Cookie"), 400)
            client = get_client(force=True)
            if email and pwd:
                client.email, client.password = email, pwd
            info = client.login()
            return self._json({"ok": True, **info})

        if path == "/api/logout":
            client = get_client(force=True)
            client.s.cookies.clear()
            client._save_cookies()
            return self._json({"ok": True})

        if path == "/api/draft/new":
            set_code = (body.get("set") or config.settings().get("last_set") or "TRK").upper()
            fmt = body.get("format") or config.settings().get("format") or "QuickDraft"
            client = get_client()
            res = client.new_draft(set_code)
            info = client.card_info(res["draft_id"])
            pack = pack_from_ids(res.get("pack_ids"), info, set_code, fmt)
            with _lock:
                STATE["draft"] = {
                    "draft_id": res["draft_id"], "set": set_code, "format": fmt,
                    "pack_number": res.get("pack_number"), "pick_number": res.get("pick_number"),
                    "pack": pack, "pool": [], "picks": [], "info": info,
                    "finished": not pack,
                }
            store.set_meta("format:" + res["draft_id"], fmt)
            config.update_setting("last_set", set_code)
            return self._json({"ok": True, "draft": draft_view()})

        if path == "/api/draft/demo":
            set_code = (body.get("set") or config.settings().get("last_set") or "TRK").upper()
            fmt = body.get("format") or config.settings().get("format") or "QuickDraft"
            if not store.get_set(set_code):
                return self._error(RuntimeError(f"{set_code} 还没导入，先在开局页导入"), 400)
            pack = demo_pack(set_code, fmt)
            if not pack:
                return self._error(RuntimeError("本地卡表里没有可用的牌（缺评级或卡图）"), 400)
            with _lock:
                STATE["draft"] = {
                    "draft_id": f"demo-{int(random.random() * 1e9):09d}", "set": set_code,
                    "format": fmt, "pack_number": 0, "pick_number": 0,
                    "pack": pack, "pool": [], "picks": [], "finished": False, "demo": True,
                }
            return self._json({"ok": True, "draft": draft_view()})

        if path == "/api/draft/pick":
            card = body.get("card") or {}
            with _lock:
                d = STATE["draft"]
            if not d:
                return self._error(RuntimeError("还没有开局的牌局"), 400)
            if d.get("demo"):
                demo_pick(d, card)
                return self._json({"ok": True, "draft": draft_view()})
            client = get_client()
            res = client.make_pick(d["draft_id"], card.get("card_id"))
            available = pack_from_ids(res.get("available") or [], d.get("info") or {},
                                      d["set"], d["format"])
            picked = dict(card)
            with _lock:
                d["picks"].append({"pack": [c["name"] for c in d["pack"]], "picked": picked.get("name"),
                                   "pack_number": d.get("pack_number"), "pick_number": d.get("pick_number")})
                d["pool"].append(picked)
                d["pack"] = available
                d["pack_number"] = res.get("pack_number")
                d["pick_number"] = res.get("pick_number")
                d["finished"] = not available
                if d["finished"]:
                    store.save_draft({"id": d["draft_id"], "set_code": d["set"], "format": d["format"],
                                      "picks": d["picks"], "pool": d["pool"],
                                      "finished_at": store.now()})
            return self._json({"ok": True, "draft": draft_view()})

        if path == "/api/draft/resume":
            draft_id = (body.get("draft_id") or "").strip()
            set_code = (body.get("set") or "").upper()
            if not draft_id:
                return self._error(ValueError("缺少 draft_id"), 400)
            fmt = body.get("format") or config.settings().get("format") or "QuickDraft"
            client = get_client()
            if not set_code:  # 从历史里反查系列
                for h in client.history() or []:
                    if h.get("link_uuid") == draft_id:
                        set_code = (h.get("expansion") or "").upper()
                        break
            if not set_code:
                return self._error(RuntimeError("找不到这局的系列"), 400)

            res = client.next_pack(draft_id)
            info = client.card_info(draft_id)
            pack = pack_from_ids(res.get("next_pack"), info, set_code, fmt)
            pool = []
            for cid in res.get("picks") or []:
                card = info.get(str(cid))
                if card:
                    pool.append(enrich_card({**card, "card_id": cid}, set_code, fmt))
            with _lock:
                STATE["draft"] = {
                    "draft_id": draft_id, "set": set_code, "format": fmt,
                    "pack_number": res.get("pack_number"), "pick_number": res.get("pick_number"),
                    "pack": pack, "pool": pool, "picks": [], "info": info,
                    "finished": not pack,
                }
            return self._json({"ok": True, "draft": draft_view()})

        if path == "/api/draft/abandon":
            with _lock:
                STATE["draft"] = None
            return self._json({"ok": True})

        if path == "/api/import":
            code = (body.get("set") or "").upper()
            if not code:
                return self._error(ValueError("缺少 set"), 400)
            return self._json({"ok": True, "status": import_set_async(code)})

        return self._error(FileNotFoundError(f"没有这个路径：{path}"), 404)

    # ---------------------------------------------------------- 静态资源

    def _serve_static(self, path: str):
        rel = path[len("/static/"):] if path.startswith("/static/") else path.lstrip("/")
        target = (STATIC / rel).resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            return self._error(FileNotFoundError(rel), 404)
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), ctype, cache="no-cache")

    def _serve_image(self, path: str):
        parts = path.strip("/").split("/")   # img / SET / uuid.webp
        if len(parts) != 3:
            return self._error(FileNotFoundError(path), 404)
        set_code, name = parts[1], parts[2]
        target = (config.CARDS_DIR / set_code.upper() / name).resolve()
        if not str(target).startswith(str(config.CARDS_DIR.resolve())) or not target.is_file():
            return self._send(404, b"", "image/webp")
        self._send(200, target.read_bytes(), "image/webp", cache="public, max-age=604800")


windows = set()


def has_windows():
    with _lock:
        return bool(windows)


def create_server(port):
    store.init()
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(port: int = 17317) -> None:
    httpd = create_server(port)
    print(f"本地轮抓已启动：http://127.0.0.1:{port}", flush=True)
    httpd.serve_forever()
