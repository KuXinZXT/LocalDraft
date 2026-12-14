# -*- coding: utf-8 -*-
"""Fetch and compact selected 17Lands Game History replays for an agent harness."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import config, l17  # noqa: E402

CACHE_DIR = config.DATA / "game_history"
INDEX_PATH = CACHE_DIR / "index.json"
CACHE_VERSION = 1
GAME_PATH_RE = re.compile(r"^/history/([^/]+)/([0-9]+)/([0-9]+)(?:/\d+)?/?$")
SHARED_REPLAY_RE = re.compile(r"^/user/game_replay/(.+)/\d+/?$")
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _json_read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _json_write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    temporary.write_text(encoded, encoding="utf-8")
    temporary.replace(path)


def _new_client() -> l17.Client:
    email, password = config.credentials()
    cookie = config.session_cookie()
    client = l17.Client(email, password, cookie)
    if not client.is_logged_in():
        client.login()
    return client


def _parse_game_link(link: str) -> dict:
    if not link:
        raise ValueError("17Lands 记录缺少 Replay 链接")
    parsed = urlparse(link)
    if parsed.netloc and parsed.netloc.lower() not in {"www.17lands.com", "17lands.com"}:
        raise ValueError("Replay 链接不是 17Lands 链接")
    path = parsed.path or link
    event_match = GAME_PATH_RE.fullmatch(path)
    if event_match:
        draft_id, match_index, game_index = event_match.groups()
        return {
            "link": path,
            "kind": "event",
            "draft_id": draft_id,
            "match_index": int(match_index),
            "game_index": int(game_index),
        }

    shared_match = SHARED_REPLAY_RE.fullmatch(path)
    if shared_match:
        history_path = shared_match.group(1).strip("/")
        segments = history_path.split("/")
        if segments and all(PATH_SEGMENT_RE.fullmatch(segment) for segment in segments):
            return {"link": path, "kind": "direct", "history_path": "/".join(segments)}

    raise ValueError(f"无法识别 Replay 链接格式：{link}")


def _game_key(link: str) -> str:
    return hashlib.sha256(link.encode("utf-8")).hexdigest()[:20]


def _normalise_game(game: dict) -> dict:
    replay = _parse_game_link(str(game.get("link") or ""))
    won = game.get("won")
    return {
        "id": _game_key(replay["link"]),
        "date": game.get("game_time"),
        "event": game.get("event_name"),
        "on_play": game.get("on_play"),
        "result": "胜" if won is True else "负" if won is False else "未知",
        "turns": game.get("turns"),
        **replay,
    }


def fetch_game_list() -> list[dict]:
    response = _new_client().game_history()
    games = response.get("games", []) if isinstance(response, dict) else response
    rows = [_normalise_game(game) for game in games or []]
    index = {
        "version": CACHE_VERSION,
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "games": rows,
    }
    _json_write(INDEX_PATH, index)
    return rows


def cached_game_list() -> list[dict]:
    index = _json_read(INDEX_PATH, {})
    return index.get("games", []) if isinstance(index, dict) else []


def _find_game(game_id: str) -> dict:
    for game in cached_game_list():
        if game.get("id") == game_id:
            return game
    raise ValueError(f"找不到对局 {game_id}。先运行 list 刷新历史列表。")


def _replay_file(game_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{20}", game_id):
        raise ValueError("对局 ID 格式无效")
    return CACHE_DIR / f"{game_id}.json"


def _extract_grp_ids(replay: dict) -> list[str]:
    ids = set()
    for event in replay.get("events") or []:
        message = event.get("gameStateMessage") or {}
        for obj in message.get("gameObjects") or []:
            group_id = obj.get("grpId")
            if group_id is not None:
                ids.add(str(group_id))
    return sorted(ids, key=lambda item: (not item.isdigit(), int(item) if item.isdigit() else item))


def fetch_replay(game: dict, refresh: bool = False) -> dict:
    path = _replay_file(game["id"])
    cached = _json_read(path, None)
    if cached and cached.get("version") == CACHE_VERSION and not refresh:
        return cached

    if game.get("kind") == "direct":
        client = l17.Client()
        info = {}
        history_path = game["history_path"]
    else:
        client = _new_client()
        info = client.game_history_info(game["draft_id"], game["match_index"], game["game_index"])
        history_path = info.get("history_path")
        if not history_path or not isinstance(history_path, str):
            raise l17.L17Error("17Lands 未返回此局的回放路径")
    replay = client.game_history_replay(history_path)
    card_ids = _extract_grp_ids(replay)
    try:
        cards = client.card_data(card_ids)
        if not isinstance(cards, dict):
            cards = {}
    except l17.L17Error:
        cards = {}

    cached = {
        "version": CACHE_VERSION,
        "game": game,
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "info": info,
        "replay": replay,
        "cards": cards,
    }
    _json_write(path, cached)
    return cached


def _card_name(obj: dict, cards: dict) -> str:
    group_id = str(obj.get("grpId", ""))
    card = cards.get(group_id)
    if isinstance(card, dict):
        name = (card.get("name") or card.get("cardName") or
                card.get("prettyName") or card.get("title"))
        if name:
            return str(name)
    return str(obj.get("name") or obj.get("cardName") or (f"grpId:{group_id}" if group_id else "未知牌"))


def compact_replay(cached: dict) -> dict:
    """Reduce GRE snapshots to opening hand, card movements, combat, and life changes."""
    replay = cached.get("replay") or {}
    cards = cached.get("cards") or {}
    if isinstance(cards, dict) and isinstance(cards.get("cards"), list):
        cards = {str(card.get("id")): card for card in cards["cards"] if card.get("id") is not None}
    events = replay.get("events") or []
    objects: dict[str, dict] = {}
    zones: dict[str, dict] = {}
    players: dict[str, dict] = {}
    last_turn = None
    last_active = None
    actions: list[dict] = []
    initial_state = None
    seat_id = replay.get("seat_id")
    opponent_seat_id = replay.get("opponent_seat_id")

    def player_label(value):
        if value is None:
            return None
        if str(value) == str(seat_id):
            return "我方"
        if str(value) == str(opponent_seat_id):
            return "对手"
        return str(value)

    def zone_name(obj):
        zone = zones.get(str(obj.get("zoneId")), {})
        raw = str(zone.get("type") or "")
        name = raw.removeprefix("ZoneType_")
        return {
            "Hand": "手牌",
            "Battlefield": "战场",
            "Graveyard": "坟墓场",
            "Library": "牌库",
            "Exile": "放逐区",
            "Stack": "堆叠",
            "Sideboard": "备牌",
            "Command": "指挥区",
        }.get(name, name or None)

    for event in events:
        message = event.get("gameStateMessage") or {}
        if not isinstance(message, dict):
            continue

        turn_info = message.get("turnInfo") or {}
        turn = turn_info.get("turnNumber", last_turn)
        active = turn_info.get("activePlayer", last_active)
        if turn is not None:
            last_turn = turn
        if active is not None:
            last_active = active

        changes = []
        for player in message.get("players") or []:
            player_id = str(player.get("systemSeatNumber", ""))
            life = player.get("lifeTotal")
            previous = players.get(player_id, {}).get("life")
            if life is not None and previous is not None and life != previous:
                changes.append({"life": f"{player_label(player_id)} {previous}→{life}"})
            if life is not None:
                players[player_id] = {"life": life}

        for zone in message.get("zones") or []:
            if zone.get("zoneId") is not None:
                zones[str(zone["zoneId"])] = zone

        for obj in message.get("gameObjects") or []:
            instance_id = str(obj.get("instanceId", ""))
            if not instance_id:
                continue
            previous = objects.get(instance_id)
            current = {**(previous or {}), **obj}
            moved = previous and previous.get("zoneId") != current.get("zoneId")
            card_object = current.get("type") in {"GameObjectType_Card", "GameObjectType_Token"}
            if moved and card_object:
                name = _card_name(current, cards)
                old_zone = zone_name(previous)
                new_zone = zone_name(current)
                move = {"move": name}
                if old_zone:
                    move["from"] = old_zone
                if new_zone:
                    move["to"] = new_zone
                owner = player_label(current.get("ownerSeatId"))
                if owner:
                    move["owner"] = owner
                changes.append(move)
            if previous:
                for field, label in (("isTapped", "横置"), ("attackState", "攻击"), ("blockState", "阻挡")):
                    if field in obj and previous.get(field) != obj.get(field):
                        changes.append({label: _card_name(current, cards), "state": obj[field]})
            objects[instance_id] = current

        if initial_state is None and message.get("type") == "GameStateType_Full":
            own_hand = []
            opponent_hand_count = 0
            for zone in zones.values():
                if zone.get("type") != "ZoneType_Hand":
                    continue
                zone_owner = zone.get("ownerSeatId")
                object_ids = zone.get("objectInstanceIds") or [
                    object_id for object_id, obj in objects.items()
                    if str(obj.get("zoneId")) == str(zone.get("zoneId"))
                ]
                if str(zone_owner) == str(seat_id):
                    own_hand.extend(
                        _card_name(objects[str(object_id)], cards)
                        for object_id in object_ids
                        if str(object_id) in objects
                        and objects[str(object_id)].get("type") == "GameObjectType_Card"
                    )
                elif str(zone_owner) == str(opponent_seat_id):
                    opponent_hand_count += len(object_ids)
            initial_state = {
                "your_hand": own_hand,
                "opponent_hand_count": opponent_hand_count,
                "life": {player_label(player_id): value["life"] for player_id, value in players.items()},
            }

        for annotation in message.get("annotations") or []:
            kind = str(annotation.get("type") or "")
            relevant = (
                "Damage", "Life", "Attack", "Block", "Countered", "Scry",
                "DieRoll", "CoinFlip", "ChoiceResult",
            )
            if not any(term in kind for term in relevant):
                continue
            affected = [objects.get(str(object_id), {}) for object_id in annotation.get("affectedIds") or []]
            names = [_card_name(obj, cards) for obj in affected if obj]
            item = {"event": kind.removeprefix("AnnotationType_")}
            if names:
                item["cards"] = names
            affector = objects.get(str(annotation.get("affectorId")))
            if affector:
                item["by"] = _card_name(affector, cards)
            details = annotation.get("details") or []
            if details:
                item["details"] = [
                    {key: detail.get(key) for key in ("key", "value") if key in detail}
                    for detail in details
                    if isinstance(detail, dict) and any(key in detail for key in ("key", "value"))
                ]
            changes.append(item)

        if changes:
            actions.append({
                "turn": turn,
                "active": player_label(active),
                "phase": str(turn_info.get("phase") or "").removeprefix("Phase_"),
                "changes": changes,
            })
    info = cached.get("info") or {}
    event_info = info.get("event_info") or {}
    deck_build = info.get("deck_build") or {}
    deck = []
    deck_cards = deck_build.get("cards") or {}
    if isinstance(deck_cards, dict):
        for value in deck_cards.values():
            if isinstance(value, dict):
                card = _card_name(value, cards)
                count = value.get("count") or value.get("quantity") or 1
                deck.append({"card": card, "count": count})

    return {
        "game": {
            "id": cached.get("game", {}).get("id"),
            "date": cached.get("game", {}).get("date"),
            "event": cached.get("game", {}).get("event") or event_info.get("event_name"),
            "result": cached.get("game", {}).get("result"),
            "on_play": cached.get("game", {}).get("on_play"),
            "turns_reported": cached.get("game", {}).get("turns"),
        },
        "deck": deck,
        "initial_state": initial_state,
        "actions": actions,
        "event_count": len(events),
        "state_message_count": sum(1 for event in events if isinstance(event.get("gameStateMessage"), dict)),
        "note": "行动从 17Lands GRE 状态变化提取。未识别的事件字段未纳入摘要。",
    }


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _list_output(rows: list[dict], limit: int) -> list[dict]:
    keys = ("id", "date", "event", "result", "on_play", "turns")
    return [{key: game.get(key) for key in keys} for game in rows[:limit]]


def _latest_run(rows: list[dict], event_prefix: str, game_date: str | None) -> list[dict]:
    candidates = [
        game for game in rows
        if str(game.get("event") or "").startswith(event_prefix)
        and (not game_date or str(game.get("date") or "").startswith(game_date))
    ]
    if not candidates:
        raise ValueError(f"缓存历史中找不到 {game_date or '最近'} 的 {event_prefix} 对局")

    candidates.sort(key=lambda game: game.get("date") or "", reverse=True)
    event = candidates[0].get("event")
    same_event = [game for game in candidates if game.get("event") == event]
    run = [same_event[0]]
    for newer, older in zip(same_event, same_event[1:]):
        newer_at = datetime.fromisoformat(newer["date"])
        older_at = datetime.fromisoformat(older["date"])
        if (newer_at - older_at).total_seconds() > 3600:
            break
        run.append(older)
    return sorted(run, key=lambda game: game.get("date") or "")


def _run_game_summary(cached: dict) -> dict:
    summary = compact_replay(cached)
    plays: dict[str, list[str]] = {"我方": [], "对手": []}
    life = []
    unblocked = []
    battlefield_departures = []

    for action in summary["actions"]:
        for change in action["changes"]:
            if change.get("from") == "堆叠" and change.get("to") == "战场":
                owner = change.get("owner") or "未知"
                plays.setdefault(owner, []).append(f"{action.get('turn')}回合 {change.get('move')}")
            if "life" in change:
                life.append(f"{action.get('turn')}回合 {change['life']}")
            if change.get("state") == "BlockState_Unblocked":
                unblocked.append(f"{action.get('turn')}回合 {action.get('active')} {change.get('阻挡')}")
            if change.get("from") == "战场":
                battlefield_departures.append(
                    f"{action.get('turn')}回合 {change.get('owner') or '未知'} {change.get('move')}"
                )

    return {
        "game": summary["game"],
        "opening_hand_and_mulligan": "回放未提供",
        "played_cards": plays,
        "life_changes": life,
        "unblocked_attacks": unblocked,
        "battlefield_departures": battlefield_departures,
        "replay_events": summary["event_count"],
        "review_note": "对手强度只能依据本局展现的牌和操作评价，17Lands 此回放不含双方完整牌表。",
    }


def _latest_run_summary(event_prefix: str, game_date: str | None, refresh: bool) -> dict:
    rows = _latest_run(cached_game_list(), event_prefix, game_date)
    games = []
    for game in rows:
        cached = fetch_replay(game, refresh=refresh)
        games.append(_run_game_summary(cached))

    wins = sum(1 for game in games if game["game"].get("result") == "胜")
    losses = sum(1 for game in games if game["game"].get("result") == "负")
    return {
        "event": rows[0].get("event"),
        "date_range": [rows[0].get("date"), rows[-1].get("date")],
        "record": f"{wins}-{losses}",
        "draft_picks": "当前数据没有 Draft Replay",
        "games": games,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="按需读取和精简 17Lands Game History 单局回放")
    subparsers = parser.add_subparsers(dest="command", required=True)
    list_parser = subparsers.add_parser("list", help="刷新实战历史列表")
    list_parser.add_argument("--offline", action="store_true", help="读取上次保存的列表")
    list_parser.add_argument("--limit", type=int, default=30, help="输出最近多少局（默认 30，最多 100）")
    replay_parser = subparsers.add_parser("replay", help="读取所选单局并输出精简行动摘要")
    replay_parser.add_argument("game_id", help="list 输出的对局 ID")
    replay_parser.add_argument("--refresh", action="store_true", help="忽略回放缓存并重新下载")
    replay_parser.add_argument("--pretty", action="store_true", help="缩进格式输出，便于人工阅读")
    run_parser = subparsers.add_parser("latest-run", help="批量读取最近一轮 Quick Draft 的所有对局")
    run_parser.add_argument("--event-prefix", default="QuickDraft_", help="事件名前缀，默认 QuickDraft_")
    run_parser.add_argument("--date", help="指定日期，格式 YYYY-MM-DD")
    run_parser.add_argument("--refresh", action="store_true", help="忽略所选对局的回放缓存")
    run_parser.add_argument("--pretty", action="store_true", help="缩进格式输出，便于人工阅读")
    args = parser.parse_args()

    try:
        if args.command == "list":
            if not 1 <= args.limit <= 100:
                raise ValueError("--limit 必须在 1 到 100 之间")
            rows = cached_game_list() if args.offline else fetch_game_list()
            _print_json(_list_output(rows, args.limit))
            return 0

        if args.command == "latest-run":
            if args.date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
                raise ValueError("--date 格式应为 YYYY-MM-DD")
            result = _latest_run_summary(args.event_prefix, args.date, args.refresh)
            output = json.dumps(
                result,
                ensure_ascii=False,
                indent=2 if args.pretty else None,
                separators=None if args.pretty else (",", ":"),
            )
            print(output)
            return 0

        game = _find_game(args.game_id)
        cached = fetch_replay(game, refresh=args.refresh)
        result = compact_replay(cached)
        output = json.dumps(
            result,
            ensure_ascii=False,
            indent=2 if args.pretty else None,
            separators=None if args.pretty else (",", ":"),
        )
        print(output)
        return 0
    except (l17.L17Error, l17.NotLoggedIn) as exc:
        print(f"17Lands 读取失败：{exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Game History 处理失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
