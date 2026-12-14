# -*- coding: utf-8 -*-
"""17Lands 客户端：登录 + Mock Draft 状态机。

所有端点收在这里，站点改了只改这个文件。

实测（2026-12）：
  登录      POST /login            {email, password, remember_me}  → 会话 Cookie
  可选系列  GET  /data/site_draft_expansions
  历史      GET  /data/site_draft_history
  新建/取包 GET  /data/site_draft_next/<系列或draft_uuid>
                 带系列代码时服务端 302 到 /data/site_draft_next/<新uuid>
                 返回 {picks, next_pack, pack_number, pick_number}
  选牌      POST /data/site_draft_make_pick  {draft_id, card_id}
                 返回 {available, pack_number, pick_number}
  整局回放  GET  /data/site_draft_replay?draft_id=<uuid>
  实战历史  GET  /data/user_game_list
  实战信息  GET  /data/history_info/?draft_id=...&match_index=...&game_index=...
  实战回放  GET  /data/history?history_path=<history_path>
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import requests

from . import config

BASE = "https://www.17lands.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


class L17Error(RuntimeError):
    pass


class NotLoggedIn(L17Error):
    pass


def uuid_in(url: str) -> str | None:
    if not url:
        return None
    m = UUID_RE.search(url)
    return m.group(0).lower() if m else None


class Client:
    def __init__(self, email: str | None = None, password: str | None = None,
                 cookie: str | None = None, session_file: Path | None = None):
        self.email, self.password = email, password
        self.cookie = (cookie or "").strip()
        self.session_file = session_file or (config.DATA / "l17_session.json")
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Origin": BASE,
            "Referer": BASE + "/mock_draft",
        })
        if self.cookie:
            self.s.headers["Cookie"] = self.cookie
        self._logged_in: bool | None = None
        self._load_cookies()

    # ------------------------------------------------------------ 会话

    def _load_cookies(self) -> None:
        try:
            data = json.loads(self.session_file.read_text(encoding="utf-8"))
            for c in data.get("cookies") or []:
                self.s.cookies.set(c["name"], c["value"], domain=c.get("domain"), path=c.get("path", "/"))
        except Exception:
            pass

    def _save_cookies(self) -> None:
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        cookies = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
                   for c in self.s.cookies]
        self.session_file.write_text(json.dumps({"cookies": cookies}, ensure_ascii=False, indent=1),
                                     encoding="utf-8")

    def login(self) -> dict:
        if self.cookie:
            self._logged_in = None
            if self.is_logged_in():
                return {"ok": True, "via": "cookie"}
            raise L17Error("粘贴的 Cookie 无效或已过期")
        if not self.email or not self.password:
            raise L17Error("没有配置 17Lands 账号密码（data/config.local.json）")
        r = self.s.post(BASE + "/login", json={
            "email": self.email, "password": self.password, "remember_me": True,
        }, timeout=40)
        body = _maybe_json(r)
        if r.status_code >= 400:
            raise L17Error(f"登录失败 HTTP {r.status_code}：{_short(body or r.text)}")
        if isinstance(body, dict) and body.get("error"):
            raise L17Error(f"登录失败：{body['error']}")
        self._logged_in = None
        self._save_cookies()
        if not self.is_logged_in():
            raise L17Error("登录没有生效（账号密码错误，或站点要求邮箱验证）")
        return {"ok": True, "email": self.email}

    def is_logged_in(self) -> bool:
        if self._logged_in is not None:
            return self._logged_in
        try:
            r = self.s.get(BASE + "/data/site_draft_history", timeout=30)
            ok = r.status_code == 200 and _is_json(r)
        except Exception:
            ok = False
        self._logged_in = ok
        return ok

    def ensure_login(self) -> None:
        if self.is_logged_in():
            return
        self.login()

    def _json(self, method: str, path: str, **kw):
        self.ensure_login()
        r = self.s.request(method, BASE + path, timeout=60, **kw)
        if r.status_code == 401:
            self._logged_in = False
            raise NotLoggedIn("登录态失效")
        if not _is_json(r):
            self._logged_in = False
            raise NotLoggedIn(f"{path} 返回的不是 JSON（多半是未登录）")
        if r.status_code >= 400:
            raise L17Error(f"{path} -> HTTP {r.status_code}：{_short(r.text)}")
        return r.json()

    # ------------------------------------------------------------ 数据

    def expansions(self) -> dict:
        r = self.s.get(BASE + "/data/site_draft_expansions", timeout=30)
        return r.json()

    def history(self) -> list:
        return self._json("GET", "/data/site_draft_history")

    def game_history(self) -> dict:
        """读取 Game History 页面使用的近期实战记录。"""
        return self._json("GET", "/data/user_game_list")

    def game_history_info(self, draft_id: str, match_index: int, game_index: int) -> dict:
        """读取一局实战的元数据、牌组和服务端回放路径。"""
        return self._json(
            "GET", "/data/history_info/",
            params={"draft_id": draft_id, "match_index": match_index, "game_index": game_index},
        )

    def game_history_replay(self, history_path: str) -> dict:
        """读取 17Lands 分享回放。分享历史路径可匿名读取。"""
        try:
            response = self.s.get(
                BASE + "/data/history",
                params={"history_path": history_path},
                timeout=60,
            )
        except requests.RequestException as exc:
            raise L17Error(f"读取实战回放失败：{exc}") from exc
        if not _is_json(response):
            raise L17Error("实战回放返回的不是 JSON")
        if response.status_code >= 400:
            raise L17Error(f"实战回放 -> HTTP {response.status_code}：{_short(response.text)}")
        return response.json()

    def card_data(self, ids: list[int | str]) -> dict:
        """按回放中出现的 MTGA grpId 查询卡牌名称。"""
        if not ids:
            return {}
        try:
            response = self.s.get(
                BASE + "/data/cards",
                params={"ids": ",".join(map(str, ids))},
                timeout=60,
            )
        except requests.RequestException as exc:
            raise L17Error(f"读取实战卡牌信息失败：{exc}") from exc
        if not _is_json(response):
            raise L17Error("实战卡牌信息返回的不是 JSON")
        if response.status_code >= 400:
            raise L17Error(f"实战卡牌信息 -> HTTP {response.status_code}：{_short(response.text)}")
        return response.json()

    def new_draft(self, set_code: str) -> dict:
        """开一局。GET /data/site_draft_next/<系列> 会 302 到 /data/site_draft_next/<32位id>。

        返回的 next_pack 是**卡牌 id 的数组**（不是对象），牌面信息要另外调 card_info。
        """
        self.ensure_login()
        r = self.s.get(BASE + f"/data/site_draft_next/{set_code.upper()}", timeout=60,
                       allow_redirects=True)
        if not _is_json(r):
            self._logged_in = False
            raise NotLoggedIn(f"建局返回的不是 JSON（多半是未登录）：{_short(r.text)}")
        if r.status_code >= 400:
            raise L17Error(f"建局失败 HTTP {r.status_code}：{_short(r.text)}")
        draft_id = None
        for url in [r.url] + [h.url for h in r.history] + [h.headers.get("location") or "" for h in r.history]:
            m = re.search(r"/site_draft_next/([0-9a-f]{32})", url or "", re.I)
            if m:
                draft_id = m.group(1).lower()
                break
        body = r.json()
        if not draft_id:
            raise L17Error(f"建局成功但没拿到 draft_id（响应：{_short(json.dumps(body))}）")
        return {
            "draft_id": draft_id,
            "pack_ids": body.get("next_pack") or [],
            "pack_number": body.get("pack_number"),
            "pick_number": body.get("pick_number"),
            "picks": body.get("picks") or [],
        }

    def next_pack(self, draft_id: str) -> dict:
        return self._json("GET", f"/data/site_draft_next/{draft_id}")

    def make_pick(self, draft_id: str, card_id) -> dict:
        return self._json("POST", "/data/site_draft_make_pick",
                          json={"draft_id": draft_id, "card_id": card_id})

    def card_info(self, draft_id: str) -> dict:
        """返回 {卡牌id(字符串): {name, cmc, image_url, url_back, types, layout}}。"""
        data = self._json("GET", f"/data/site_draft_card_info/{draft_id}")
        return {str(k): v for k, v in (data or {}).items()}

    def replay(self, draft_id: str) -> dict:
        return self._json("GET", f"/data/site_draft_replay?draft_id={draft_id}")

    def status(self) -> dict:
        cfg = config.load()
        return {
            "email": cfg["17lands"].get("email") or "",
            "has_password": bool(cfg["17lands"].get("password")),
            "has_cookie": bool(cfg["17lands"].get("cookie")),
            "enc": cfg["17lands"].get("enc"),
            "logged_in": self.is_logged_in(),
        }


# ---------------------------------------------------------------- 工具

def _is_json(r: requests.Response) -> bool:
    """17Lands 有时候把 JSON 标成 text/html，所以内容类型只是参考，响应体说了算。"""
    if "json" in (r.headers.get("content-type") or "").lower():
        return True
    head = (r.text or "").lstrip()[:1]
    return head in ("[", "{")


def _maybe_json(r: requests.Response):
    try:
        return r.json()
    except Exception:
        return None


def _short(value, limit: int = 200) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text[:limit].replace("\n", " ")


def enrich(pack: list[dict], card_index: dict[str, dict]) -> list[dict]:
    """给 17Lands 的牌包补上本地中文名/费用/颜色/图片路径。card_index 以 uuid 索引。"""
    out = []
    for c in pack or []:
        item = dict(c)
        uid = uuid_in(c.get("image_url") or "")
        local = card_index.get(uid) if uid else None
        if local:
            item["uuid"] = uid
            item["name_zh"] = local.get("name_zh") or ""
            item["cmc"] = local.get("cmc")
            item["colors"] = local.get("colors") or ""
            item["rarity"] = item.get("rarity") or local.get("rarity")
            item["image_path"] = local.get("image_path")
        out.append(item)
    return out


def fetch_ratings(set_code: str, fmt: str = "QuickDraft", days: int = 90) -> list[dict]:
    """17Lands 单卡数据（全量历史口径，和网页上看到的一致）。"""
    import datetime

    end = datetime.date.today()
    start = end - datetime.timedelta(days=days)
    r = requests.get(BASE + "/api/card_data", params={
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
