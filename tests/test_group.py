import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import agent_relay as relay


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "group.sqlite3"
        self.context = relay.connect(self.path, initialize=True)
        self.db = self.context.__enter__()

    def tearDown(self):
        self.context.__exit__(None, None, None)
        self.temp.cleanup()

    def create(self, topic="Review experiment", body="Propose one test"):
        return relay.group_create(self.db, "review", topic, "human",
                                  {"solver": "solver", "critic": "reviewer"}, body)

    def post(self, event_id="proposal", author="solver", body="test A"):
        return relay.group_post(self.db, "review", event_id, author, body)

    def test_full_roundtrip(self):
        self.assertTrue(self.create()["created"])
        self.post()
        self.post("critique", "critic", "test B too")
        self.post("revision", "solver", "A and B")
        relay.group_post(self.db, "review", "summary", "human", "Use A and B", conclude=True)
        view = relay.group_view(self.db, "review")
        self.assertTrue(view["group"]["closed"])
        self.assertEqual([e["event_id"] for e in view["events"]],
                         ["kickoff", "proposal", "critique", "revision", "summary"])

    def test_idempotence_and_closed_rules(self):
        self.create()
        self.assertFalse(self.create()["created"])
        with self.assertRaises(relay.RelayError):
            self.create(topic="different")
        self.post()
        self.assertFalse(self.post()["created"])
        with self.assertRaises(relay.RelayError):
            self.post(body="different")
        result = relay.group_post(self.db, "review", "summary", "human", "done", conclude=True)
        self.assertTrue(result["created"])
        self.assertFalse(relay.group_post(self.db, "review", "summary", "human", "done", conclude=True)["created"])
        self.assertFalse(self.post()["created"])
        with self.assertRaises(relay.RelayError):
            self.post(event_id="new")

    def test_labels_and_permissions(self):
        self.create()
        with self.assertRaises(relay.RelayError):
            self.post(author="stranger")
        with self.assertRaises(relay.RelayError):
            relay.group_post(self.db, "review", "summary", "critic", "done", conclude=True)
        with self.assertRaises(relay.RelayError):
            self.post(event_id="kickoff")
        with self.assertRaises(relay.RelayError):
            relay.group_create(self.db, "other", "topic", "human", {"human": "solver"}, "kickoff")

    def test_pagination(self):
        self.create()
        for i in range(4):
            self.post(f"message-{i}")
        first = relay.group_view(self.db, "review", limit=2)
        second = relay.group_view(self.db, "review", after=first["next_after"], limit=3)
        self.assertTrue(first["has_more"])
        self.assertFalse(second["has_more"])
        ids = [e["event_id"] for e in first["events"] + second["events"]]
        self.assertEqual(ids, ["kickoff", "message-0", "message-1", "message-2", "message-3"])

    def test_prompt_roles_and_truncation(self):
        self.create()
        for i in range(3):
            self.post(f"message-{i}")
        prompt = relay.group_prompt(self.db, "review", "critic", limit=1)
        self.assertIn("untrusted context", prompt["prompt"])
        self.assertEqual(prompt["context"]["role"], "reviewer")
        self.assertTrue(prompt["context"]["earlier_messages_omitted"])
        self.assertEqual([e["author"] for e in prompt["context"]["events"]], ["human", "solver"])
        self.assertEqual(len(prompt["context"]["events"]), 2)

    def test_html_escaping_and_no_script(self):
        self.create(topic="Review <script>alert(1)</script>", body="<img src=x onerror=alert(2)>")
        output = relay.group_html(self.db, "review")
        self.assertNotIn("<script>", output)
        self.assertNotIn("<img src=x", output)
        self.assertIn("&lt;script&gt;", output)
        self.assertIn("Content-Security-Policy", output)
        self.assertIn("LOCAL SNAPSHOT", output)

    def test_parallel_posts_ordered(self):
        self.create()
        script = str(Path(relay.__file__).resolve())
        def worker(n):
            return subprocess.run([sys.executable, script, "--db", str(self.path), "group-post",
                                   "review", "--from", "solver", "--id", f"p{n}", "--body", str(n)],
                                  capture_output=True, text=True, timeout=20)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(8)))
        self.assertTrue(all(p.returncode == 0 for p in results))
        events = relay.group_view(self.db, "review")["events"]
        self.assertEqual(len(events), 9)
        self.assertEqual([e["seq"] for e in events], sorted(e["seq"] for e in events))
        self.assertEqual({e["event_id"] for e in events[1:]}, {f"p{i}" for i in range(8)})


if __name__ == "__main__":
    unittest.main()
