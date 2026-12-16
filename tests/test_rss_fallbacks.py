import unittest
from unittest.mock import Mock, patch
import requests
from trendradar.crawler.rss.fetcher import RSSFetcher, RSSFeedConfig

class RSSFallbackTest(unittest.TestCase):
    def setUp(self):
        self.feed = RSSFeedConfig("test", "Test", "https://example.test/primary")
        self.fetcher = RSSFetcher([self.feed])
        self.fetcher.fallbacks = {"test": ["https://example.test/backup"]}
        self.parsed = Mock(title="News", url="https://example.test/news",
                           guid="1", published_at="", summary="", author="")

    def test_primary_success(self):
        with patch.object(self.fetcher, "_fetch_url", return_value=[self.parsed]) as get:
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertIsNone(error)
        self.assertEqual(items[0].feed_id, "test")
        get.assert_called_once_with(self.feed.url)

    def test_fallback_after_http_failure(self):
        with patch.object(self.fetcher, "_fetch_url", side_effect=[requests.HTTPError("404"), [self.parsed]]) as get:
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertIsNone(error)
        self.assertEqual(items[0].feed_name, "Test")
        self.assertEqual(get.call_count, 2)

    def test_fallback_after_empty_or_invalid_feed(self):
        for primary in ([], ValueError("invalid XML")):
            with patch.object(self.fetcher, "_fetch_url", side_effect=[primary, [self.parsed]]):
                items, error = self.fetcher.fetch_feed(self.feed)
            self.assertIsNone(error)
            self.assertEqual(len(items), 1)

    def test_all_failed_report_error(self):
        with patch.object(self.fetcher, "_fetch_url", side_effect=requests.HTTPError("404")):
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertEqual(items, [])
        self.assertIsNotNone(error)

if __name__ == "__main__":
    unittest.main()
