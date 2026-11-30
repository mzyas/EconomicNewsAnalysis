"""Tests for the unified item identity (issue #23, part 2)."""

import unittest

from tools.item_identity import clean_title, make_item_id, normalize_url
from tools.normalizer import normalize_news_item


class NormalizeUrlTests(unittest.TestCase):
    def test_tracking_parameters_are_dropped(self):
        self.assertEqual(
            normalize_url("https://Example.com/story/?utm_source=rss&id=7&ref=home#top"),
            "https://example.com/story?id=7",
        )

    def test_trailing_slash_and_case(self):
        self.assertEqual(normalize_url("HTTPS://example.com/a/b/"), "https://example.com/a/b")
        self.assertEqual(normalize_url("https://example.com/"), "https://example.com/")

    def test_non_url_values_pass_through(self):
        self.assertEqual(normalize_url(""), "")
        self.assertEqual(normalize_url("item-123"), "item-123")

    def test_malformed_ipv6_url_does_not_raise(self):
        self.assertEqual(normalize_url("https://[invalid/news"), "https://[invalid/news")
        self.assertEqual(normalize_url("http://a[b/c/"), "http://a[b/c")


class CleanTitleTests(unittest.TestCase):
    def test_publisher_suffix_is_stripped(self):
        self.assertEqual(clean_title("Fed holds rates steady - Reuters"), "Fed holds rates steady")
        self.assertEqual(
            clean_title("Fed holds rates steady - The Wall Street Journal"),
            "Fed holds rates steady",
        )

    def test_headline_without_suffix_is_unchanged(self):
        self.assertEqual(clean_title("Fed holds rates steady"), "Fed holds rates steady")

    def test_short_remainder_keeps_suffix(self):
        self.assertEqual(clean_title("GDP - Reuters"), "GDP - Reuters")

    def test_sentence_like_suffix_is_kept(self):
        title = "Markets rally hard today - stocks jump, yields fall."
        self.assertEqual(clean_title(title), title)


class MakeItemIdTests(unittest.TestCase):
    def test_same_article_same_id_across_variants(self):
        base = make_item_id("Fed holds rates steady", "https://example.com/story?id=7")
        self.assertEqual(
            base,
            make_item_id(
                "Fed holds rates steady - Reuters", "https://example.com/story/?id=7&utm_medium=rss"
            ),
        )
        self.assertEqual(
            base, make_item_id("FED HOLDS RATES STEADY", "https://example.com/story?id=7")
        )

    def test_different_articles_differ(self):
        self.assertNotEqual(
            make_item_id("Fed holds rates steady", "https://example.com/a"),
            make_item_id("Fed holds rates steady", "https://example.com/b"),
        )

    def test_normalizer_fallback_matches_fetcher_algorithm(self):
        item = normalize_news_item(
            {"title": "Fed holds rates steady - Reuters", "link": "https://example.com/story"}
        )
        self.assertEqual(
            item["id"],
            make_item_id("Fed holds rates steady - Reuters", "https://example.com/story"),
        )


if __name__ == "__main__":
    unittest.main()
