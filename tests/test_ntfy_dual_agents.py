import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
package = types.ModuleType("_ntfy_agents_test")
package.__path__ = [str(root / "trendradar/notification")]
sys.modules[package.__name__] = package
from _ntfy_agents_test import dual_ntfy as dual

def item(source, n, title=None):
    return {"source_name": source, "title": title or str(n),
            "url": "https://example.test/" + str(n)}

def group(*items):
    return [{"word": "test", "count": len(items), "titles": list(items)}]

class DualAgentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        state = patch.object(dual.legacy, "STATE", Path(self.tmp.name) / "state.json")
        state.start()
        self.addCleanup(state.stop)
        env = patch.dict(os.environ, {"NTFY_DIGEST_ENABLED": "1",
            "NTFY_TOPIC": "foreign-test", "NTFY_TOKEN": "",
            "NTFY_DOMESTIC_TOPIC": "domestic-test", "NTFY_DOMESTIC_TOKEN": "",
            "NTFY_SERVER_URL": "https://example.test"})
        env.start()
        self.addCleanup(env.stop)
        self.sender = Mock(return_value=True)
        dual.initialize()
        dual.control("resume", "foreign")

    def dispatch(self, hot=(), rss=(), search=(), standalone=None):
        return dual.dispatch(send=self.sender, server_url="https://example.test",
            foreign_topic="foreign-test", foreign_token="", report={"stats": group(*hot)},
            rss=group(*rss), rss_new=[], standalone=standalone,
            search=group(*search), search_new=[], sender_kwargs={})

    def test_normal_split(self):
        foreign = ["OpenAI", "DeepSeek", "Qwen", "Kimi", "GLM", "MiniMax", "Qoder", "OpenCode"]
        self.dispatch(hot=[item("微博", 1)], rss=[item("阮一峰的网络日志", 2)] +
            [item(name, 10+i) for i,name in enumerate(foreign)],
            search=[item("Search", 30)])
        self.sender.assert_not_called()
        channels = dual.load()["channels"]
        queued = channels["foreign"]["items"]
        self.assertEqual({x["source"] for x in queued.values()}, set(foreign + ["Search"]))
        self.assertEqual(len(queued), 9)
        self.assertEqual({x["source"] for x in channels["domestic"]["items"].values()},
                         {"微博", "阮一峰的网络日志"})

    def test_independent_pause_resume(self):
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)), patch.object(dual.time, "sleep"):
            dual.flush()
        self.sender.reset_mock()
        dual.control("pause", "domestic")
        self.dispatch(hot=[item("微博", 1), item("微博", 3), item("百度", 4)],
                      rss=[item("OpenAI", 5)])
        self.dispatch(hot=[item("微博", 6), item("百度", 4)], rss=[item("OpenAI", 7)])
        self.sender.assert_not_called()
        state = dual.load()["channels"]
        self.assertEqual(len(state["domestic"]["items"]), 3)
        self.assertFalse(state["foreign"]["paused"])
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            dual.flush()
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.kwargs["json"]["topic"], "foreign-test")
            post.reset_mock()
            dual.control("resume", "domestic")
            dual.flush()
            self.assertEqual(post.call_count, 1)
            self.assertTrue(all(c.kwargs["json"]["topic"] == "domestic-test" for c in post.call_args_list))
            self.assertIn("**微博**", post.call_args.kwargs["json"]["message"])
            self.assertIn("**百度**", post.call_args.kwargs["json"]["message"])
            self.assertEqual(dual.load()["channels"]["domestic"]["items"], {})

    def test_foreign_grouped_utf8(self):
        dual.control("pause", "foreign")
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", i+10, "中文标题"*80) for i in range(30)])
        self.sender.assert_not_called()
        dual.control("resume", "foreign")
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            delivered = set()
            for _ in range(30):
                post.reset_mock()
                dual.flush()
                bodies = [c.kwargs["json"]["message"] for c in post.call_args_list if c.kwargs["json"]["topic"] == "foreign-test"]
                self.assertLessEqual(len(bodies), 1)
                for b in bodies:
                    self.assertLessEqual(len(b.encode("utf-8")), 3800)
                    links = {line for line in b.splitlines() if line.startswith("<https://example.test/")}
                    self.assertFalse(delivered & links)
                    delivered.update(links)
                pending = dual.load()["channels"]["foreign"]["items"]
                self.assertEqual(len(delivered) + len(pending), 30)
                if not pending:
                    break
            self.assertEqual(len(delivered), 30)

    def test_failure_keeps_queue_and_does_not_block_other_agent(self):
        dual.control("pause", "both")
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
        dual.control("resume", "both")
        with patch.object(dual.requests, "post", side_effect=[Mock(status_code=503), Mock(status_code=200)]), patch.object(dual.time, "sleep"):
            with self.assertRaises(RuntimeError):
                dual.flush()
        channels = dual.load()["channels"]
        self.assertEqual(len(channels["foreign"]["items"]), 1)
        self.assertEqual(channels["domestic"]["items"], {})

    def test_rate_limit_retains_queue_and_respects_retry_after_across_runs(self):
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2), item("Qwen", 3)])
        limited = Mock(status_code=429, headers={"Retry-After": "120"})
        with patch.object(dual.time, "time", return_value=1000), patch.object(dual.time, "sleep"), patch.object(dual.requests, "post", side_effect=[Mock(status_code=200), limited]) as post:
            dual.flush()
            self.assertEqual(post.call_count, 2)
        saved = dual.load()
        self.assertEqual(saved["ntfy_retry_not_before"], 1121)
        self.assertEqual(len(saved["channels"]["foreign"]["items"]), 0)
        self.assertEqual(len(saved["channels"]["domestic"]["items"]), 1)
        with patch.object(dual.time, "time", return_value=1100), patch.object(dual.requests, "post") as post:
            dual.initialize()
            dual.flush()
            post.assert_not_called()
        with patch.object(dual.time, "time", return_value=1122), patch.object(dual.time, "sleep"), patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post:
            dual.flush()
            post.assert_called_once()
            self.assertEqual(post.call_args.kwargs["json"]["topic"], "domestic-test")
            self.assertIn("https://example.test/1", post.call_args.kwargs["json"]["message"])
            self.assertNotIn("https://example.test/2", post.call_args.kwargs["json"]["message"])
            self.assertNotIn("https://example.test/3", post.call_args.kwargs["json"]["message"])
        saved = dual.load()
        self.assertNotIn("ntfy_retry_not_before", saved)
        self.assertTrue(all(not c["items"] for c in saved["channels"].values()))

    def test_rate_limit_default_and_http_date(self):
        self.assertEqual(dual.retry_delay(Mock(headers={})), 3600)
        with patch.object(dual.time, "time", return_value=0):
            self.assertEqual(dual.retry_delay(Mock(headers={"Retry-After": "Thu, 01 Jan 1970 00:02:00 GMT"})), 121)

    def test_missing_domestic_topic_never_leaks_to_foreign(self):
        with patch.dict(os.environ, {"NTFY_DOMESTIC_TOPIC": ""}):
            self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
            self.sender.assert_not_called()
            self.assertEqual(len(dual.load()["channels"]["foreign"]["items"]), 1)
            self.assertEqual(len(dual.load()["channels"]["domestic"]["items"]), 1)

    def test_foreign_grouped_without_encryption_key(self):
        with patch.dict(os.environ, {"NTFY_DIGEST_ENABLED": "0"}), patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2), item("OpenAI", 3), item("Qwen", 4)])
            self.assertEqual(self.sender.call_count, 1)
            self.assertEqual(self.sender.call_args.kwargs["topic"], "domestic-test")
            self.assertEqual(post.call_count, 2)
            self.assertTrue(all(c.kwargs["json"]["topic"] == "foreign-test" for c in post.call_args_list))
            self.assertIn("https://example.test/2", post.call_args_list[0].kwargs["json"]["message"])
            self.assertIn("https://example.test/3", post.call_args_list[0].kwargs["json"]["message"])
            post.reset_mock()
            self.dispatch()
            post.assert_not_called()

    def test_direct_failure_is_reported(self):
        with patch.dict(os.environ, {"NTFY_DIGEST_ENABLED": "0"}), patch.object(dual.requests, "post", return_value=Mock(status_code=429)):
            self.assertFalse(self.dispatch(rss=[item("OpenAI", 1)]))

    def test_fresh_state_and_pause_command_never_block_foreign(self):
        dual.legacy.STATE.unlink()
        dual.initialize()
        dual.control("pause", "foreign")
        self.assertFalse(dual.load()["channels"]["foreign"]["paused"])
        self.dispatch(rss=[item("OpenAI", 1)])
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            dual.flush()
            post.assert_called_once()
        self.assertEqual(len(dual.load()["channels"]["foreign"]["items"]), 0)

    def test_foreign_only_new_grouped_and_no_empty_send(self):
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            self.dispatch(rss=[item("OpenAI", 1), item("OpenAI", 2), item("Qwen", 3)])
            dual.flush()
            post.assert_called_once()
            body = post.call_args.kwargs["json"]["message"]
            self.assertIn("**OpenAI**", body)
            self.assertIn("**Qwen**", body)
            self.assertEqual(body.count("https://example.test/"), 3)
            post.reset_mock()
            self.dispatch(rss=[item("OpenAI", 1), item("Qwen", 3)])
            dual.flush()
            post.assert_not_called()
            self.dispatch(rss=[item("OpenAI", 1), item("OpenAI", 4)])
            dual.flush()
            self.assertEqual(post.call_count, 1)
            body = post.call_args.kwargs["json"]["message"]
            self.assertIn("https://example.test/4", body)
            self.assertNotIn("https://example.test/1", body)

    def test_domestic_repeated_rankings_only_send_new_links(self):
        first, second, third = item("微博", 1), item("微博", 2), item("微博", 3)
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            self.dispatch(hot=[first, second], standalone={"platforms": [{"name": "微博", "items": [first, second]}]})
            dual.flush()
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.kwargs["json"]["topic"], "domestic-test")
            post.reset_mock()
            dual.initialize()
            self.dispatch(hot=[second, first])
            dual.flush()
            post.assert_not_called()
            self.dispatch(hot=[first, second, third])
            dual.flush()
            post.assert_called_once()
            message = post.call_args.kwargs["json"]["message"]
            self.assertIn("https://example.test/3", message)
            self.assertNotIn("https://example.test/1", message)
            self.assertNotIn("https://example.test/2", message)
            self.sender.assert_not_called()

    def test_domestic_preserves_existing_seen_and_retries_failed_digest(self):
        old = item("微博", 1)
        state = dual.load()
        known = dual.legacy.collect({"stats": group(old)}, [], [], {}, [], [])
        state["channels"]["domestic"]["seen"].update({k: int(dual.time.time()) for k in known})
        dual.legacy.save(state)
        self.dispatch(hot=[old, item("微博", 2), item("知乎", 3)])
        with patch.object(dual.requests, "post", return_value=Mock(status_code=503)), patch.object(dual.time, "sleep"):
            with self.assertRaises(RuntimeError):
                dual.flush()
        self.assertEqual(len(dual.load()["channels"]["domestic"]["items"]), 2)
        self.dispatch(hot=[old, item("微博", 2), item("知乎", 3)])
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            dual.flush()
            post.assert_called_once()
            self.assertIn("https://example.test/3", post.call_args.kwargs["json"]["message"])
            self.assertNotIn("https://example.test/1", post.call_args.kwargs["json"]["message"])
            self.assertIn("https://example.test/2", post.call_args.kwargs["json"]["message"])
            self.assertFalse(dual.load()["channels"]["domestic"]["items"])

    def test_standalone_unfiltered_news_and_duplicate_url(self):
        one = item("机器之心", 1)
        self.dispatch(rss=[one], standalone={"rss_feeds": [
            {"id": "jiqizhixin", "name": "机器之心", "items": [one, item("机器之心", 2)]}]})
        queued = dual.load()["channels"]["foreign"]["items"]
        self.assertEqual(len(queued), 2)

    def test_migrate_existing_queue(self):
        old = dual.legacy.collect({"stats": group(item("微博", 1))}, group(item("DeepSeek", 2)), [], {}, [], [])
        dual.legacy.save({"paused": True, "items": old, "seen": {k: 1 for k in old}})
        channels = dual.load()["channels"]
        self.assertEqual(len(channels["foreign"]["items"]), 1)
        self.assertEqual(len(channels["domestic"]["items"]), 1)
        self.assertFalse(channels["foreign"]["paused"])
        self.assertTrue(channels["domestic"]["paused"])

if __name__ == "__main__":
    unittest.main()
