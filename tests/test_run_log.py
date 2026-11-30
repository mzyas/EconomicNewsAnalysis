import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tools.dedup import delivered_url_set
from tools.graph.nodes.delivery import _has_new_items
from tools.run_log import (
    append_log,
    evaluate_fetch_window,
    read_entries,
    read_last_entry,
    read_recent_delivery_urls,
)


def _write(path: Path, *entries: dict) -> None:
    for entry in entries:
        append_log(path, entry)


class RunLogTests(unittest.TestCase):
    def test_same_day_skips_fetch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            now = datetime(2026, 6, 10, 3, 0, tzinfo=timezone.utc)
            append_log(path, {"fetched_at": "2026-06-10T01:00:00+00:00"})
            result = evaluate_fetch_window(path, now)
            self.assertEqual(result["action"], "skip")

    def test_checkpoint_summary_does_not_shadow_last_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"run_id": "r1", "fetched_at": "2026-06-10T01:00:00+00:00"},
                {
                    "record_type": "stage_checkpoint_summary",
                    "run_id": "r1",
                    "budget": {},
                    "completed_at": "2026-06-10T01:05:00+00:00",
                },
            )
            last = read_last_entry(path)
            self.assertEqual(last["run_id"], "r1")
            self.assertEqual(last["fetched_at"], "2026-06-10T01:00:00+00:00")

    def test_fetch_window_uses_main_entry_when_checkpoint_follows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            now = datetime(2026, 6, 10, 3, 0, tzinfo=timezone.utc)
            _write(
                path,
                {"fetched_at": "2026-06-10T01:00:00+00:00"},
                {"record_type": "stage_checkpoint_summary", "run_id": "r1"},
            )
            result = evaluate_fetch_window(path, now)
            self.assertEqual(result["action"], "skip")
            self.assertEqual(result["reason"], "already fetched today")

    def test_log_with_only_checkpoint_lines_has_no_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(path, {"record_type": "stage_checkpoint_summary", "run_id": "r1"})
            self.assertIsNone(read_last_entry(path))


class RecentDeliveryUrlsTests(unittest.TestCase):
    def test_aggregates_urls_across_successful_deliveries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]},
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/2"]},
            )
            self.assertEqual(read_recent_delivery_urls(path), {"https://x/1", "https://x/2"})

    def test_trend_and_failed_runs_do_not_count(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]},
                {"email_sent": True, "mode": "trend", "item_urls": ["https://x/trend"]},
                {"email_sent": False, "mode": "deliver", "item_urls": ["https://x/failed"]},
                {"record_type": "stage_checkpoint_summary", "run_id": "r9"},
            )
            self.assertEqual(read_recent_delivery_urls(path), {"https://x/1"})

    def test_limit_counts_deliveries_not_entries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            for index in range(4):
                append_log(
                    path,
                    {"email_sent": True, "mode": "deliver", "item_urls": [f"https://x/{index}"]},
                )
            self.assertEqual(
                read_recent_delivery_urls(path, limit=2), {"https://x/2", "https://x/3"}
            )

    def test_empty_news_deliveries_do_not_evict_prior_deliveries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            append_log(path, {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]})
            for _ in range(5):
                append_log(path, {"email_sent": True, "mode": "deliver", "item_urls": []})
            self.assertEqual(read_recent_delivery_urls(path), {"https://x/1"})

    def test_failure_notification_does_not_count_or_pollute_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]},
                {
                    "email_sent": True,
                    "mode": "deliver",
                    "delivery_kind": "failure_notification",
                    "item_urls": ["https://x/unsent"],
                },
            )
            self.assertEqual(read_recent_delivery_urls(path), {"https://x/1"})

    def test_corrupt_and_non_object_lines_are_skipped_without_losing_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            path.write_text(
                '{"email_sent": true, "mode": "deliver", "item_urls": ["https://x/1"]}\n'
                "null\n"
                "[1, 2, 3]\n"
                "{broken json\n"
                '{"email_sent": true, "mode": "deliver", "item_urls": ["https://x/2"]}\n',
                encoding="utf-8",
            )
            self.assertEqual(len(read_entries(path)), 2)
            self.assertEqual(
                delivered_url_set({"log_path": str(path)}), {"https://x/1", "https://x/2"}
            )


class HasNewItemsTests(unittest.TestCase):
    def _state(self, urls):
        return {"items": [{"url": url} for url in urls]}

    def test_all_items_previously_sent_means_no_new_items(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]},
                {"record_type": "stage_checkpoint_summary", "run_id": "r1"},
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/2"]},
            )
            warnings: list[str] = []
            state = self._state(["https://x/1", "https://x/2"])
            self.assertFalse(_has_new_items(state, {"log_path": str(path)}, "deliver", warnings))
            self.assertTrue(warnings)

    def test_one_new_item_among_old_ones_is_new(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]},
            )
            warnings: list[str] = []
            state = self._state(["https://x/1", "https://x/2"])
            self.assertTrue(_has_new_items(state, {"log_path": str(path)}, "deliver", warnings))

    def test_intervening_trend_run_does_not_erase_delivery_record(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "runtime.jsonl"
            _write(
                path,
                {"email_sent": True, "mode": "deliver", "item_urls": ["https://x/1"]},
                {"email_sent": True, "mode": "trend", "item_urls": []},
            )
            warnings: list[str] = []
            state = self._state(["https://x/1"])
            self.assertFalse(_has_new_items(state, {"log_path": str(path)}, "deliver", warnings))

    def test_no_log_or_empty_history_means_new(self):
        warnings: list[str] = []
        state = self._state(["https://x/1"])
        self.assertTrue(_has_new_items(state, {}, "deliver", warnings))
        self.assertTrue(
            _has_new_items(state, {"log_path": "/nonexistent/runtime.jsonl"}, "deliver", warnings)
        )


if __name__ == "__main__":
    unittest.main()
