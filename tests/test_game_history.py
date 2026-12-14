import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.draftapp import game_history


class GameHistoryTests(unittest.TestCase):
    def test_game_list_entries_have_stable_ids_and_replay_metadata(self):
        game = {
            "link": "/history/draft-123/0/1",
            "game_time": "2026-12-13T12:00:00Z",
            "event_name": "Traditional Standard",
            "account_name": "player",
            "on_play": True,
            "won": True,
            "turns": 12,
        }

        first = game_history._normalise_game(game)
        second = game_history._normalise_game(game)

        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["result"], "胜")
        self.assertEqual(first["turns"], 12)
        self.assertNotIn("replay", first)

    def test_shared_game_history_replay_link_uses_direct_history_path(self):
        game = {
            "link": "/user/game_replay/20261213/e1ea8cf4d0564c3a863945100bbc2177/0",
            "won": False,
        }

        row = game_history._normalise_game(game)

        self.assertEqual(row["kind"], "direct")
        self.assertEqual(row["history_path"], "20261213/e1ea8cf4d0564c3a863945100bbc2177")
        self.assertEqual(row["result"], "负")

    def test_compact_replay_extracts_card_moves_life_and_combat(self):
        full = {
            "type": "GameStateType_Full",
            "turnInfo": {"turnNumber": 1, "activePlayer": 1, "phase": "Phase_Main1"},
            "players": [
                {"systemSeatNumber": 1, "lifeTotal": 20},
                {"systemSeatNumber": 2, "lifeTotal": 20},
            ],
            "zones": [
                {"zoneId": 1, "type": "ZoneType_Hand", "ownerSeatId": 1},
                {"zoneId": 2, "type": "ZoneType_Battlefield", "ownerSeatId": 1},
                {"zoneId": 3, "type": "ZoneType_Battlefield", "ownerSeatId": 2},
            ],
            "gameObjects": [
                {"instanceId": 10, "grpId": 100, "type": "GameObjectType_Card", "zoneId": 1, "ownerSeatId": 1},
                {"instanceId": 20, "grpId": 200, "type": "GameObjectType_Card", "zoneId": 3, "ownerSeatId": 2},
            ],
        }
        diff = {
            "type": "GameStateType_Diff",
            "turnInfo": {"turnNumber": 3, "activePlayer": 2, "phase": "Phase_Combat"},
            "players": [{"systemSeatNumber": 2, "lifeTotal": 17}],
            "gameObjects": [
                {"instanceId": 10, "grpId": 100, "type": "GameObjectType_Card", "zoneId": 2, "ownerSeatId": 1, "isTapped": True},
                {"instanceId": 20, "grpId": 200, "type": "GameObjectType_Card", "zoneId": 3, "ownerSeatId": 2, "attackState": "AttackState_Attacking"},
            ],
        }
        raw = {
            "seat_id": 1,
            "opponent_seat_id": 2,
            "events": [
                {"type": "GREMessageType_GameStateMessage", "gameStateMessage": full},
                {"type": "GREMessageType_GameStateMessage", "gameStateMessage": diff},
            ],
        }
        cached = {
            "game": {"id": "abc", "result": "胜", "turns": 6},
            "info": {},
            "replay": raw,
            "cards": {"100": {"name": "Example Creature"}, "200": {"name": "Opponent Creature"}},
        }

        compact = game_history.compact_replay(cached)
        serialized = json.dumps(compact, ensure_ascii=False)

        self.assertIn("Example Creature", serialized)
        self.assertIn("手牌", serialized)
        self.assertIn("战场", serialized)
        self.assertIn("对手 20→17", serialized)
        self.assertIn("攻击", serialized)
        self.assertIn("your_hand", serialized)
        self.assertIn("Example Creature", compact["initial_state"]["your_hand"])
        self.assertLess(len(serialized), len(json.dumps(raw, ensure_ascii=False)))

    def test_replay_uses_local_cache_without_network(self):
        game = {"id": "0123456789abcdefabcd", "link": "/history/draft-123/0/1"}
        cached = {"version": game_history.CACHE_VERSION, "game": game, "replay": {"events": []}}

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(game_history, "CACHE_DIR", Path(directory)):
                game_history._json_write(game_history._replay_file(game["id"]), cached)
                with patch.object(game_history, "_new_client") as new_client:
                    result = game_history.fetch_replay(game)

        self.assertEqual(result, cached)
        new_client.assert_not_called()

    def test_direct_replay_link_fetches_only_the_selected_history_path(self):
        game = game_history._normalise_game({
            "link": "/user/game_replay/20261213/replay-key/0",
            "won": True,
        })
        replay = {"seat_id": 1, "opponent_seat_id": 2, "events": []}
        client = unittest.mock.Mock()
        client.game_history_replay.return_value = replay
        client.card_data.return_value = {}

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(game_history, "CACHE_DIR", Path(directory)):
                with patch.object(game_history.l17, "Client", return_value=client):
                    result = game_history.fetch_replay(game)

        self.assertEqual(result["replay"], replay)
        client.game_history_info.assert_not_called()
        client.game_history_replay.assert_called_once_with("20261213/replay-key")
        client.is_logged_in.assert_not_called()
        client.login.assert_not_called()

    def test_latest_run_selects_only_adjacent_games_from_one_event(self):
        rows = [
            {"date": "2026-12-13 11:06", "event": "QuickDraft_TRK", "id": "latest"},
            {"date": "2026-12-13 10:51", "event": "QuickDraft_TRK", "id": "previous"},
            {"date": "2026-12-13 08:00", "event": "QuickDraft_TRK", "id": "earlier-run"},
            {"date": "2026-12-13 11:10", "event": "Play", "id": "other-event"},
        ]

        selected = game_history._latest_run(rows, "QuickDraft_", "2026-12-13")

        self.assertEqual([game["id"] for game in selected], ["previous", "latest"])


if __name__ == "__main__":
    unittest.main()
