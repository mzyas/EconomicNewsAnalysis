import unittest
from unittest.mock import patch

from tools.google_news_enrichment import enrich_google_news_items
from tools.graph.nodes.fetch import google_news_resolve_node
from tools.item_identity import make_item_id


class _Response:
    def __init__(self, url, body):
        self._url = url
        self._body = body.encode("utf-8")
        self.headers = type("Headers", (), {"get_content_charset": lambda self: "utf-8"})()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self):
        return self._url

    def read(self):
        return self._body


class GoogleNewsEnrichmentTests(unittest.TestCase):
    def _item(self):
        return {
            "id": "g1",
            "title": "Discovery title",
            "url": "https://news.google.com/item",
            "summary": "",
            "source": {
                "id": "google_news_test",
                "name": "Google News",
                "country": "US",
                "language": "en",
            },
            "discovery": {
                "channel": "google_news",
                "feed_source_id": "google_news_test",
                "feed_source_name": "Google News",
                "original_url": "https://news.google.com/item",
                "verification_status": "unverified",
                "error": "尚未核验发布页",
            },
        }

    @patch("tools.google_news_enrichment.urllib.request.urlopen")
    def test_success_replaces_source_and_keeps_discovery_metadata(self, mocked_open):
        summary = "This verified source summary is long enough to satisfy the required verification threshold for testing."
        mocked_open.return_value = _Response(
            "https://publisher.example/story",
            f"<meta property='og:site_name' content='Publisher'><meta name='description' content='{summary}'>",
        )
        items, errors = enrich_google_news_items([self._item()], 5, 5)
        self.assertEqual(errors, [])
        self.assertEqual(items[0]["discovery"]["verification_status"], "verified")
        self.assertEqual(items[0]["source"]["name"], "Publisher")
        self.assertEqual(items[0]["url"], "https://publisher.example/story")
        self.assertEqual(items[0]["summary"], summary)

    @patch("tools.google_news_enrichment.urllib.request.urlopen", side_effect=OSError("blocked"))
    def test_failure_is_retained_and_reported(self, mocked_open):
        items, errors = enrich_google_news_items([self._item()], 5, 5)
        self.assertEqual(items[0]["discovery"]["verification_status"], "unverified")
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["type"], "PublisherResolveError")
        self.assertEqual(errors[0]["id"], "g1")
        self.assertEqual(errors[0]["title"], "Discovery title")
        self.assertIn("blocked", errors[0]["message"])


class GoogleNewsResolveNodeDedupTests(unittest.TestCase):
    """After resolution, a Google News copy and a direct-RSS copy of the
    same article (same publisher URL) must collapse into one item."""

    def _direct_item(self):
        return {
            "id": make_item_id("Fed holds rates", "https://publisher.example/story"),
            "title": "Fed holds rates",
            "url": "https://publisher.example/story",
            "summary": "Direct feed copy.",
            "source": {"id": "fed_fomc", "name": "Federal Reserve", "category": "central_bank"},
        }

    def _resolved_item(self):
        return {
            "id": "google-news-original-id",
            "title": "Fed holds rates - Publisher",
            "url": "https://publisher.example/story?utm_source=gn",
            "summary": "Resolved publisher summary.",
            "source": {"id": "publisher_publisher_example", "name": "Publisher"},
            "discovery": {
                "channel": "google_news",
                "feed_source_id": "google_news_test",
                "feed_source_name": "Google News",
                "original_url": "https://news.google.com/item",
                "verification_status": "verified",
                "error": None,
            },
        }

    def test_resolved_duplicate_of_direct_item_is_dropped(self):
        state = {"items": [self._direct_item(), self._resolved_item()], "config": {}}
        with patch(
            "tools.graph.nodes.fetch.enrich_google_news_items",
            side_effect=lambda items, ct, rt: (items, []),
        ):
            update = google_news_resolve_node(state)
        self.assertEqual(len(update["items"]), 1)
        self.assertEqual(update["items"][0]["id"], self._direct_item()["id"])

    def test_direct_item_wins_when_resolved_google_item_comes_first(self):
        state = {"items": [self._resolved_item(), self._direct_item()], "config": {}}
        with patch(
            "tools.graph.nodes.fetch.enrich_google_news_items",
            side_effect=lambda items, ct, rt: (items, []),
        ):
            update = google_news_resolve_node(state)
        self.assertEqual(len(update["items"]), 1)
        self.assertEqual(update["items"][0]["id"], self._direct_item()["id"])
        self.assertEqual(update["items"][0]["source"]["id"], "fed_fomc")
        self.assertEqual(update["items"][0]["source"]["category"], "central_bank")
        self.assertEqual(update["items"][0]["title"], "Fed holds rates")

    def test_two_resolutions_to_same_url_collapse(self):
        first = self._resolved_item()
        second = {**self._resolved_item(), "id": "another-gn-id"}
        state = {"items": [first, second], "config": {}}
        with patch(
            "tools.graph.nodes.fetch.enrich_google_news_items",
            side_effect=lambda items, ct, rt: (items, []),
        ):
            update = google_news_resolve_node(state)
        self.assertEqual(len(update["items"]), 1)
        # The surviving copy carries an id recomputed from its final URL.
        self.assertEqual(
            update["items"][0]["id"],
            make_item_id(
                "Fed holds rates - Publisher", "https://publisher.example/story?utm_source=gn"
            ),
        )


if __name__ == "__main__":
    unittest.main()
