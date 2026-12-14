# -*- coding: utf-8 -*-
"""SQLite 存储：系列、卡牌、评级、本局记录。

只存本地要用的东西；17Lands 的实时牌局不进库（牌包每次现拿）。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import config

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS sets (
  code        TEXT PRIMARY KEY,
  name        TEXT,
  set_type    TEXT,
  released_at TEXT,
  card_count  INTEGER,
  imported_at TEXT
);

CREATE TABLE IF NOT EXISTS cards (
  uuid        TEXT PRIMARY KEY,
  set_code    TEXT NOT NULL,
  collector   TEXT,
  name_en     TEXT NOT NULL,
  name_zh     TEXT,
  type_zh     TEXT,
  oracle_zh   TEXT,
  flavor_zh   TEXT,
  mana_cost   TEXT,
  cmc         REAL,
  colors      TEXT,
  rarity      TEXT,
  layout      TEXT,
  is_double_faced INTEGER,
  image_path  TEXT,
  back_image_path TEXT,
  art_crop    TEXT
);
CREATE INDEX IF NOT EXISTS idx_cards_set ON cards(set_code);
CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(name_en);
CREATE INDEX IF NOT EXISTS idx_cards_zh ON cards(name_zh);

CREATE TABLE IF NOT EXISTS ratings (
  set_code  TEXT NOT NULL,
  format    TEXT NOT NULL,
  name      TEXT NOT NULL,
  name_zh   TEXT,
  color     TEXT,
  rarity    TEXT,
  ever_drawn_win_rate REAL,
  opening_hand_win_rate REAL,
  drawn_win_rate REAL,
  drawn_improvement_win_rate REAL,
  avg_seen  REAL,
  avg_pick  REAL,
  pick_count INTEGER,
  seen_count INTEGER,
  game_count INTEGER,
  play_rate REAL,
  fetched_at TEXT,
  PRIMARY KEY (set_code, format, name)
);

CREATE TABLE IF NOT EXISTS drafts (
  id          TEXT PRIMARY KEY,
  set_code    TEXT,
  format      TEXT,
  started_at  TEXT,
  finished_at TEXT,
  picks_json  TEXT,
  pool_json   TEXT,
  note        TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    config.DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def transaction():
    with closing(connect()) as con, con:
        yield con


def init() -> None:
    with transaction() as con:
        con.executescript(SCHEMA)


# ---------------------------------------------------------------- 写入

def upsert_set(meta: dict) -> None:
    with transaction() as con:
        con.execute(
            "INSERT INTO sets(code,name,set_type,released_at,card_count,imported_at)"
            " VALUES(?,?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET"
            " name=excluded.name, set_type=excluded.set_type, released_at=excluded.released_at,"
            " card_count=excluded.card_count, imported_at=excluded.imported_at",
            (meta["code"], meta.get("name"), meta.get("set_type"), meta.get("released_at"),
             meta.get("card_count"), now()),
        )


CARD_COLS = ("uuid", "set_code", "collector", "name_en", "name_zh", "type_zh", "oracle_zh",
             "flavor_zh", "mana_cost", "cmc", "colors", "rarity", "layout", "is_double_faced",
             "image_path", "back_image_path", "art_crop")


def upsert_cards(cards: list[dict]) -> int:
    rows = [tuple(c.get(k) for k in CARD_COLS) for c in cards]
    sql = ("INSERT INTO cards(" + ",".join(CARD_COLS) + ") VALUES(" +
           ",".join("?" * len(CARD_COLS)) + ") ON CONFLICT(uuid) DO UPDATE SET " +
           ",".join(f"{c}=excluded.{c}" for c in CARD_COLS if c != "uuid"))
    with transaction() as con:
        con.executemany(sql, rows)
    return len(rows)


def set_image_paths(set_code: str, paths: dict[str, str]) -> int:
    """paths: uuid -> 相对路径"""
    with transaction() as con:
        con.executemany("UPDATE cards SET image_path=? WHERE uuid=?",
                        [(p, u) for u, p in paths.items()])
    return len(paths)


def upsert_ratings(set_code: str, fmt: str, rows: list[dict]) -> int:
    stamp = now()
    sql = """INSERT INTO ratings(set_code,format,name,name_zh,color,rarity,
             ever_drawn_win_rate,opening_hand_win_rate,drawn_win_rate,drawn_improvement_win_rate,
             avg_seen,avg_pick,pick_count,seen_count,game_count,play_rate,fetched_at)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
             ON CONFLICT(set_code,format,name) DO UPDATE SET
             name_zh=excluded.name_zh, color=excluded.color, rarity=excluded.rarity,
             ever_drawn_win_rate=excluded.ever_drawn_win_rate,
             opening_hand_win_rate=excluded.opening_hand_win_rate,
             drawn_win_rate=excluded.drawn_win_rate,
             drawn_improvement_win_rate=excluded.drawn_improvement_win_rate,
             avg_seen=excluded.avg_seen, avg_pick=excluded.avg_pick,
             pick_count=excluded.pick_count, seen_count=excluded.seen_count,
             game_count=excluded.game_count, play_rate=excluded.play_rate,
             fetched_at=excluded.fetched_at"""
    data = [(set_code, fmt, r.get("name"), r.get("name_zh"), r.get("color"), r.get("rarity"),
             r.get("ever_drawn_win_rate"), r.get("opening_hand_win_rate"), r.get("drawn_win_rate"),
             r.get("drawn_improvement_win_rate"), r.get("avg_seen"), r.get("avg_pick"),
             r.get("pick_count"), r.get("seen_count"), r.get("game_count"), r.get("play_rate"),
             stamp) for r in rows]
    with transaction() as con:
        con.executemany(sql, data)
    return len(data)


def save_draft(draft: dict) -> None:
    with transaction() as con:
        con.execute(
            "INSERT INTO drafts(id,set_code,format,started_at,finished_at,picks_json,pool_json,note)"
            " VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET"
            " finished_at=excluded.finished_at, picks_json=excluded.picks_json,"
            " pool_json=excluded.pool_json, note=excluded.note",
            (draft["id"], draft.get("set_code"), draft.get("format"),
             draft.get("started_at") or now(), draft.get("finished_at"),
             json.dumps(draft.get("picks") or [], ensure_ascii=False),
             json.dumps(draft.get("pool") or [], ensure_ascii=False),
             draft.get("note")),
        )


# ---------------------------------------------------------------- 读取

def list_sets() -> list[dict]:
    with transaction() as con:
        return [dict(r) for r in con.execute("SELECT * FROM sets ORDER BY imported_at DESC")]


def get_set(code: str) -> dict | None:
    with transaction() as con:
        row = con.execute("SELECT * FROM sets WHERE code=?", (code.upper(),)).fetchone()
        return dict(row) if row else None


def get_cards(set_code: str) -> list[dict]:
    with transaction() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM cards WHERE set_code=? ORDER BY cmc, name_en", (set_code.upper(),))]


def get_card(set_code: str, name: str) -> dict | None:
    with transaction() as con:
        row = con.execute(
            "SELECT * FROM cards WHERE set_code=? AND (name_en=? COLLATE NOCASE OR name_zh=?)",
            (set_code.upper(), name, name)).fetchone()
        return dict(row) if row else None


def ratings_map(set_code: str, fmt: str) -> dict[str, dict]:
    """按英文牌名（小写）索引，方便用 17Lands 牌名直接查。"""
    with transaction() as con:
        rows = con.execute("SELECT * FROM ratings WHERE set_code=? AND format=?",
                           (set_code.upper(), fmt)).fetchall()
        return {(r["name"] or "").lower(): dict(r) for r in rows}


def ratings_fetched_at(set_code: str, fmt: str) -> str | None:
    with transaction() as con:
        row = con.execute("SELECT MAX(fetched_at) FROM ratings WHERE set_code=? AND format=?",
                          (set_code.upper(), fmt)).fetchone()
        return row[0] if row and row[0] else None


def get_draft(draft_id: str) -> dict | None:
    with transaction() as con:
        row = con.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["picks"] = json.loads(d.get("picks_json") or "[]")
    d["pool"] = json.loads(d.get("pool_json") or "[]")
    return d


def list_drafts(limit: int = 50) -> list[dict]:
    with transaction() as con:
        return [dict(r) for r in con.execute(
            "SELECT id,set_code,format,started_at,finished_at,note FROM drafts"
            " ORDER BY started_at DESC LIMIT ?", (limit,))]


def set_meta(key: str, value: str) -> None:
    with transaction() as con:
        con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value))


def get_meta(key: str, default: str | None = None) -> str | None:
    with transaction() as con:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default
