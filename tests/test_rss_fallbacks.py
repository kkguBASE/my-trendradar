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

    def test_targeted_source_checks_backup_even_if_primary_succeeds(self):
        self.feed.id = "kimi"
        self.fetcher.fallbacks = {"kimi": ["https://example.test/backup"]}
        fresh = Mock(title="New", url="https://example.test/fresh",
                     guid="2", published_at="", summary="", author="")
        with patch.object(self.fetcher, "_fetch_url", side_effect=[[self.parsed], [self.parsed, fresh]]) as get:
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertIsNone(error)
        self.assertEqual(get.call_count, 2)
        self.assertEqual({i.url for i in items}, {self.parsed.url, fresh.url})

    def test_targeted_source_keeps_success_if_other_candidate_fails(self):
        self.feed.id = "qoder"
        self.fetcher.fallbacks = {"qoder": ["https://example.test/backup"]}
        with patch.object(self.fetcher, "_fetch_url", side_effect=[[self.parsed], requests.HTTPError("503")]):
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertIsNone(error)
        self.assertEqual(len(items), 1)

    def test_domestic_sogou_links_trigger_fallback(self):
        self.feed.id = "cn-test"
        self.fetcher.fallbacks = {"cn-test": ["https://example.test/backup"]}
        bad = Mock(title="News", url="https://weixin.sogou.com/link?url=expired")
        with patch.object(self.fetcher, "_fetch_url", side_effect=[[bad], [self.parsed]]) as get:
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertIsNone(error)
        self.assertEqual([i.url for i in items], [self.parsed.url])
        self.assertEqual(get.call_count, 2)

    def test_domestic_mixed_feed_preserves_usable_items(self):
        self.feed.id = "cn-test"
        self.fetcher.fallbacks = {"cn-test": ["https://example.test/backup"]}
        bad = Mock(title="Broken", url="https://weixin.sogou.com/link?url=expired")
        with patch.object(self.fetcher, "_fetch_url", side_effect=[[bad, self.parsed], requests.HTTPError("503")]):
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertIsNone(error)
        self.assertEqual([i.url for i in items], [self.parsed.url])

    def test_domestic_only_broken_links_are_not_pushed(self):
        self.feed.id = "cn-test"
        self.fetcher.fallbacks = {}
        bad = Mock(title="Broken", url="https://weixin.sogou.com/link?url=expired")
        with patch.object(self.fetcher, "_fetch_url", return_value=[bad]):
            items, error = self.fetcher.fetch_feed(self.feed)
        self.assertEqual(items, [])
        self.assertIsNotNone(error)

    def test_parser_uses_explicit_direct_article_id(self):
        from trendradar.crawler.rss.parser import RSSParser
        entry = {"title": "News", "link": "https://weixin.sogou.com/link?url=expired",
                 "id": "https://mp.weixin.qq.com/s/example"}
        self.assertEqual(RSSParser()._parse_entry(entry).url, entry["id"])

if __name__ == "__main__":
    unittest.main()
