import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

MODULE = Path(__file__).resolve().parents[1] / "trendradar/notification/pause_digest.py"
spec = importlib.util.spec_from_file_location("pause_digest", MODULE)
digest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(digest)

def report(*items):
    return {"stats": [{"titles": [
        {"source_name": source, "title": title, "url": url}
        for source, title, url in items
    ]}]}

def intercept(data):
    return digest.intercept(data, [], [], {}, [], [])

class PauseDigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        state = patch.object(digest, "STATE", Path(self.tmp.name) / "state.json")
        state.start()
        self.addCleanup(state.stop)
        env = patch.dict(os.environ, {"NTFY_DIGEST_ENABLED": "1", "NTFY_TOPIC": "test-topic", "NTFY_SERVER_URL": "https://example.test", "NTFY_TOKEN": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_pause_accumulates_only_new_links_and_groups_sources(self):
        old = ("OpenAI", "old", "https://example.test/old")
        one = ("OpenAI", "one", "https://example.test/one")
        two = ("DeepSeek", "two", "https://example.test/two")
        three = ("OpenAI", "three", "https://example.test/three")
        self.assertFalse(intercept(report(old)))
        digest.control("pause")
        self.assertTrue(intercept(report(old, one, two)))
        self.assertTrue(intercept(report(one, three)))
        self.assertEqual(len(digest.load()["items"]), 3)
        batches = list(digest.batches(digest.load()["items"]))
        self.assertEqual({source: len(keys) for source, body, keys in batches}, {"OpenAI": 2, "DeepSeek": 1})
        self.assertTrue(all("https://example.test/" in body for _, body, _ in batches))

    def test_utf8_splitting_retains_every_link(self):
        digest.control("pause")
        intercept(report(*[("测试", "中文标题" * 30, f"https://example.test/{i}") for i in range(40)]))
        batches = list(digest.batches(digest.load()["items"]))
        self.assertGreater(len(batches), 1)
        self.assertEqual(sum(len(keys) for _, _, keys in batches), 40)
        self.assertTrue(all(len(body.encode("utf-8")) <= 3800 for _, body, _ in batches))

    def test_no_send_while_paused_then_resume_and_retry(self):
        digest.control("pause")
        intercept(report(("A", "one", "https://example.test/1"), ("B", "two", "https://example.test/2")))
        with patch("requests.post") as post, patch.object(digest.time, "sleep"):
            digest.flush()
            post.assert_not_called()
            digest.control("resume")
            post.side_effect = [Mock(status_code=200), Mock(status_code=429)]
            with self.assertRaises(RuntimeError):
                digest.flush()
            self.assertEqual(len(digest.load()["items"]), 1)
            post.side_effect = None
            post.return_value = Mock(status_code=200)
            digest.flush()
            self.assertEqual(digest.load()["items"], {})
            self.assertIn("B", post.call_args.kwargs["json"]["title"])
        self.assertFalse(intercept(report(("B", "two", "https://example.test/2"))))

    def test_no_state_change_when_disabled(self):
        with patch.dict(os.environ, {"NTFY_DIGEST_ENABLED": "0"}):
            self.assertFalse(intercept(report(("A", "one", "https://example.test/1"))))
        self.assertFalse(digest.STATE.exists())

if __name__ == "__main__":
    unittest.main()
