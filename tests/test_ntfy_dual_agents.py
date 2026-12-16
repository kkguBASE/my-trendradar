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
        f, d = [c.kwargs for c in self.sender.call_args_list]
        self.assertEqual((f["topic"], d["topic"]), ("foreign-test", "domestic-test"))
        self.assertEqual(f["report_data"]["stats"], [])
        self.assertEqual([x["source_name"] for x in f["rss_items"][0]["titles"]], foreign)
        self.assertEqual(d["rss_items"][0]["titles"][0]["source_name"], "阮一峰的网络日志")
        self.assertEqual(d["report_data"]["stats"][0]["titles"][0]["source_name"], "微博")
        self.assertEqual(d["search_items"], [])
        self.assertIsNone(d["ai_analysis"])

    def test_independent_pause_resume(self):
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
        self.sender.reset_mock()
        dual.control("pause", "domestic")
        self.dispatch(hot=[item("微博", 1), item("微博", 3), item("百度", 4)],
                      rss=[item("OpenAI", 5)])
        self.dispatch(hot=[item("微博", 6), item("百度", 4)], rss=[item("OpenAI", 7)])
        self.assertEqual([x.kwargs["topic"] for x in self.sender.call_args_list], ["foreign-test", "foreign-test"])
        state = dual.load()["channels"]
        self.assertEqual(len(state["domestic"]["items"]), 3)
        self.assertFalse(state["foreign"]["paused"])
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            dual.flush()
            post.assert_not_called()
            dual.control("resume", "domestic")
            dual.flush()
            self.assertEqual(post.call_count, 2)
            self.assertTrue(all(c.kwargs["json"]["topic"] == "domestic-test" for c in post.call_args_list))
            self.assertEqual(dual.load()["channels"]["domestic"]["items"], {})

    def test_foreign_pause_and_utf8(self):
        dual.control("pause", "foreign")
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", i+10, "中文标题"*80) for i in range(30)])
        self.assertEqual(self.sender.call_args.kwargs["topic"], "domestic-test")
        dual.control("resume", "foreign")
        with patch.object(dual.requests, "post", return_value=Mock(status_code=200)) as post, patch.object(dual.time, "sleep"):
            dual.flush()
            self.assertGreater(post.call_count, 1)
            bodies = [c.kwargs["json"]["message"] for c in post.call_args_list]
            self.assertTrue(all(len(b.encode("utf-8")) <= 3800 for b in bodies))
            self.assertEqual(sum(b.count("https://example.test/") for b in bodies), 30)

    def test_failure_keeps_queue_and_does_not_block_other_agent(self):
        dual.control("pause", "both")
        self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
        dual.control("resume", "both")
        with patch.object(dual.requests, "post", side_effect=[Mock(status_code=429), Mock(status_code=200)]), patch.object(dual.time, "sleep"):
            with self.assertRaises(RuntimeError):
                dual.flush()
        channels = dual.load()["channels"]
        self.assertEqual(len(channels["foreign"]["items"]), 1)
        self.assertEqual(channels["domestic"]["items"], {})

    def test_missing_domestic_topic_never_leaks_to_foreign(self):
        with patch.dict(os.environ, {"NTFY_DOMESTIC_TOPIC": ""}):
            self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
            self.assertEqual(self.sender.call_count, 1)
            self.assertEqual(self.sender.call_args.kwargs["report_data"]["stats"], [])
            self.assertEqual(len(dual.load()["channels"]["domestic"]["items"]), 1)

    def test_normal_routing_without_encryption_key(self):
        with patch.dict(os.environ, {"NTFY_DIGEST_ENABLED": "0"}):
            self.dispatch(hot=[item("微博", 1)], rss=[item("OpenAI", 2)])
            self.assertEqual(self.sender.call_count, 2)
            self.assertFalse(dual.legacy.STATE.exists())
            with self.assertRaises(RuntimeError):
                dual.control("pause", "foreign")

    def test_migrate_existing_queue(self):
        old = dual.legacy.collect({"stats": group(item("微博", 1))}, group(item("DeepSeek", 2)), [], {}, [], [])
        dual.legacy.save({"paused": True, "items": old, "seen": {k: 1 for k in old}})
        channels = dual.load()["channels"]
        self.assertEqual(len(channels["foreign"]["items"]), 1)
        self.assertEqual(len(channels["domestic"]["items"]), 1)
        self.assertTrue(all(c["paused"] for c in channels.values()))

if __name__ == "__main__":
    unittest.main()
