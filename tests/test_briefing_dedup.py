"""Cross-run dedup applied at briefing generation time.

The briefing node filters out items that recent successful deliveries
already sent (see ``filter_previously_delivered``) so they never enter
the briefing body; the delivery node's ``_has_new_items`` stays as a
backstop and must agree with the pre-filter without warning twice.
"""

import tempfile
import unittest
from pathlib import Path

from tools.analyzer import analyze_item
from tools.dedup import filter_previously_delivered
from tools.graph.nodes import build_briefing_node
from tools.graph.nodes.delivery import _has_new_items
from tools.normalizer import normalize_news_item
from tools.run_log import append_log

OLD_URL = "https://example.com/old"
NEW_URL = "https://example.com/new"
OLD_TITLE = "昨日已经发送过的旧闻"
NEW_TITLE = "今日全新的新闻条目"


def _item(title: str, url: str) -> dict:
    return normalize_news_item(
        {
            "title": title,
            "summary": f"{title}的摘要内容。",
            "url": url,
            "source_country": "US",
            "source_name": "Example Wire",
        }
    )


def _state(items: list[dict], log_path: Path | None, mode: str = "deliver") -> dict:
    return {
        "mode": mode,
        "config": {"log_path": str(log_path)} if log_path else {},
        "ranked_items": list(items),
        "items": list(items),
        "analysis": [analyze_item(item) for item in items],
        "daily": {},
        "warnings": [],
        "errors": [],
    }


def _delivered(path: Path, *urls: str) -> None:
    append_log(path, {"email_sent": True, "mode": "deliver", "item_urls": list(urls)})


class FilterPreviouslyDeliveredTests(unittest.TestCase):
    def test_trend_mode_never_filters(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _delivered(path, OLD_URL)
            items = [_item(OLD_TITLE, OLD_URL)]
            kept, removed = filter_previously_delivered(items, {"log_path": str(path)}, "trend")
            self.assertEqual(kept, items)
            self.assertEqual(removed, 0)

    def test_matching_uses_the_normalized_delivery_log_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            # The log recorded the URL with a tracking parameter; the item
            # now carries a trailing slash. Both sides normalize to the
            # same key, exactly as the delivery-side comparison does.
            _delivered(path, OLD_URL + "?utm_source=feed")
            items = [_item(OLD_TITLE, OLD_URL + "/"), _item(NEW_TITLE, NEW_URL)]
            kept, removed = filter_previously_delivered(items, {"log_path": str(path)}, "deliver")
            self.assertEqual([item["url"] for item in kept], [NEW_URL])
            self.assertEqual(removed, 1)

    def test_missing_log_keeps_everything(self):
        items = [_item(OLD_TITLE, OLD_URL)]
        kept, removed = filter_previously_delivered(
            items, {"log_path": "/nonexistent/runtime.jsonl"}, "deliver"
        )
        self.assertEqual(kept, items)
        self.assertEqual(removed, 0)


class BriefingNodeDedupTests(unittest.TestCase):
    def test_previously_delivered_item_never_enters_briefing_body(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _delivered(path, OLD_URL)
            old, new = _item(OLD_TITLE, OLD_URL), _item(NEW_TITLE, NEW_URL)
            update = build_briefing_node(_state([old, new], path))
            self.assertNotIn(OLD_TITLE, update["briefing_markdown"])
            self.assertIn(NEW_TITLE, update["briefing_markdown"])
            self.assertEqual(update["ranked_items"], [new])
            self.assertEqual([a["news_item_id"] for a in update["analysis"]], [new["id"]])
            self.assertTrue(any("1 条已在先前投递中发送" in w for w in update["warnings"]))

    def test_item_beyond_the_history_window_is_kept(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _delivered(path, OLD_URL)
            for index in range(5):
                _delivered(path, f"https://example.com/other-{index}")
            old = _item(OLD_TITLE, OLD_URL)
            update = build_briefing_node(_state([old], path))
            self.assertIn(OLD_TITLE, update["briefing_markdown"])
            # Nothing was removed, so the node leaves the item lists alone.
            self.assertNotIn("ranked_items", update)
            self.assertNotIn("items", update)

    def test_missing_log_fails_open(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            old, new = _item(OLD_TITLE, OLD_URL), _item(NEW_TITLE, NEW_URL)
            update = build_briefing_node(_state([old, new], path))
            self.assertIn(OLD_TITLE, update["briefing_markdown"])
            self.assertIn(NEW_TITLE, update["briefing_markdown"])
            self.assertNotIn("ranked_items", update)

    def test_corrupt_log_fails_open(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            path.write_text("this is not json\n", encoding="utf-8")
            old, new = _item(OLD_TITLE, OLD_URL), _item(NEW_TITLE, NEW_URL)
            update = build_briefing_node(_state([old, new], path))
            self.assertIn(OLD_TITLE, update["briefing_markdown"])
            self.assertIn(NEW_TITLE, update["briefing_markdown"])
            self.assertNotIn("ranked_items", update)

    def test_all_items_filtered_uses_the_existing_empty_briefing_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _delivered(path, OLD_URL, NEW_URL)
            old, new = _item(OLD_TITLE, OLD_URL), _item(NEW_TITLE, NEW_URL)
            state = _state([old, new], path)
            update = build_briefing_node(state)
            self.assertEqual(update["ranked_items"], [])
            self.assertEqual(update["analysis"], [])
            self.assertNotIn(OLD_TITLE, update["briefing_markdown"])
            self.assertNotIn(NEW_TITLE, update["briefing_markdown"])
            self.assertIn("暂无", update["briefing_markdown"])
            # The delivery backstop agrees (no new items) and does not
            # warn a second time about the same dedup.
            merged = {**state, **update}
            warnings = list(merged["warnings"])
            self.assertFalse(_has_new_items(merged, {"log_path": str(path)}, "deliver", warnings))
            self.assertEqual(warnings, list(merged["warnings"]))

    def test_partial_filter_warns_once_and_delivery_check_agrees(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _delivered(path, OLD_URL)
            old, new = _item(OLD_TITLE, OLD_URL), _item(NEW_TITLE, NEW_URL)
            state = _state([old, new], path)
            update = build_briefing_node(state)
            merged = {**state, **update}
            warnings = list(merged["warnings"])
            self.assertTrue(_has_new_items(merged, {"log_path": str(path)}, "deliver", warnings))
            self.assertEqual(warnings, list(merged["warnings"]))


class HasNewItemsFailOpenTests(unittest.TestCase):
    def test_corrupt_log_counts_everything_as_new(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            path.write_text("this is not json\n", encoding="utf-8")
            state = _state([_item(OLD_TITLE, OLD_URL)], path)
            warnings: list[str] = []
            # Same fail-open contract as the briefing-time filter: an
            # unreadable history is treated as no history, not an error.
            self.assertTrue(_has_new_items(state, {"log_path": str(path)}, "deliver", warnings))
            self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
