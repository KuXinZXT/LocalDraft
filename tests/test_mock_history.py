import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import config, l17, mock_history, store


def enrich(card, code, fmt):
    return dict(card, stats={})


class HistoryTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(config, DATA=root, DB_PATH=root / "draft.db"))
        store.init()
        self.client = Mock()
        a, b = {"name": "A"}, {"name": "B"}
        self.client.return_value.replay.return_value = {
            "expansion": "TEST", "num_seats": 2,
            "picks": [dict(pack_number=0, pick_number=i, available=[a,b], pick=a,
                           known_missing=[a,a] if i == 2 else []) for i in range(3)]}

    def test_history_and_lazy_cache(self):
        store.set_meta("format:one", "QuickDraft")
        rows = mock_history.history([
            dict(link_uuid="one", expansion="TEST", created_at="2026-10-01", completed_at="later"),
            dict(link_uuid="two", expansion="ABC", created_at="2026-12-01")])
        self.assertFalse(rows[0]["completed"])
        self.assertIsNone(rows[0]["format"])
        self.assertEqual(rows[1]["format"], "QuickDraft")
        self.assertFalse(rows[1]["cached"])
        self.client.assert_not_called()
        result = mock_history.replay("one", self.client, enrich)
        self.assertEqual(result["steps"][2]["missing"], [0])
        self.assertEqual(mock_history.cached_history()[0]["draft_id"], "one")
        for offline in (True, False):
            self.assertEqual(result, mock_history.replay("one", self.client, enrich, offline=offline))
        self.client.return_value.replay.assert_called_once_with("one")

    def test_errors_do_not_poison_cache(self):
        for err in (TimeoutError(), l17.NotLoggedIn("过期")):
            self.client.return_value.replay.side_effect = err
            with self.assertRaises(type(err)):
                mock_history.replay("one", self.client, enrich)
            self.assertFalse(mock_history.cache_path("one").exists())
        with self.assertRaisesRegex(ValueError, "缓存"):
            mock_history.replay("one", None, enrich, offline=True)

    def test_local_sample(self):
        path = Path(__file__).resolve().parents[1] / "data/drafts/replay-bea37547.json"
        if not path.exists():
            self.skipTest("本机没有 TRK 样本")
        raw = json.loads(path.read_text("utf-8"))
        review = mock_history.translate(raw, enrich, "QuickDraft")
        self.assertEqual(len(review["steps"]), 42)
        for i, step in enumerate(review["steps"]):
            self.assertEqual((step["pack_number"], step["pick_number"]), divmod(i,14))
            self.assertEqual(len(step["available"]), 14-i%14)
            self.assertIn(step["pick"], step["available"])
            self.assertEqual(review["cards"][step["pick"]]["name"], raw["picks"][i]["pick"]["name"])
            self.assertEqual(len(step["missing"]), 7 if i%14 >= 8 else 0)

