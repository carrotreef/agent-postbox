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

    def test_group_html_long_closed_export_keeps_final_conclusion(self):
        self.create(topic="Topic <script>not code</script>", body="KICKOFF <img src=x>")
        for i in range(125):
            self.post(f"seq-{i}", body=f"TURN-{i:03d} </article>")
        relay.group_post(self.db, "review", "final", "human", "FINAL <script>conclusion</script>", conclude=True)
        # Mailbox content and completion claim are not group events.
        relay.send(self.db, relay.make_envelope("job", "human", "runner", "PRIVATE_TASK_ONLY"))
        claim = relay.claim(self.db, "runner", "worker")
        relay.finish(self.db, "job", claim["token"], "done", "PRIVATE_RESULT_ONLY")
        full = relay.group_html(self.db, "review")
        self.assertEqual(full.count('<article class='), 127)
        self.assertNotIn("Transcript truncated", full)
        self.assertIn("TURN-000", full)
        self.assertIn("TURN-124", full)
        self.assertIn("FINAL &lt;script&gt;conclusion&lt;/script&gt;", full)
        self.assertNotIn("<script>", full)
        self.assertNotIn("<img src=x", full)
        self.assertNotIn("PRIVATE_TASK_ONLY", full)
        self.assertNotIn("PRIVATE_RESULT_ONLY", full)
        self.assertNotIn(claim["token"], full)
        for limit, omitted in ((1, 126), (2, 125), (3, 124), (100, 27)):
            with self.subTest(limit=limit):
                excerpt = relay.group_html(self.db, "review", limit=limit)
                self.assertEqual(excerpt.count('<article class='), limit)
                self.assertIn("FINAL &lt;script&gt;conclusion&lt;/script&gt;", excerpt)
                self.assertIn(f"{omitted} event(s) omitted", excerpt)
                self.assertLess(excerpt.index("Transcript truncated"), excerpt.index('<article class='))
                if limit > 1:
                    self.assertIn("KICKOFF &lt;img src=x&gt;", excerpt)
        script = str(Path(relay.__file__).resolve())
        result = subprocess.run([sys.executable, script, "--db", str(self.path), "group-html", "review"],
                                capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count('<article class='), 127)
        self.assertIn("FINAL &lt;script&gt;conclusion&lt;/script&gt;", result.stdout)

    def test_group_html_open_and_limit_bounds(self):
        self.create(body="kickoff")
        self.post("old", body="older")
        self.post("latest", body="newest")
        result = relay.group_html(self.db, "review", limit=2)
        self.assertIn("kickoff", result)
        self.assertIn("newest", result)
        self.assertNotIn("older</p>", result)
        self.assertIn("1 event(s) omitted", result)
        for bad in (0, 1001, True):
            with self.subTest(bad=bad), self.assertRaises(relay.RelayError):
                relay.group_html(self.db, "review", limit=bad)

    def test_group_html_default_cap_preserves_conclusion_beyond_1000(self):
        self.create(body="START")
        # Insert deterministic group events inside one transaction for a large fixture.
        with relay.write(self.db):
            self.db.executemany("""INSERT INTO group_events(group_id,event_id,author,kind,body,created_at)
                VALUES('review',?,'solver','message',?,100.0)""",
                ((f"event-{i}", f"TURN-{i:04d}") for i in range(1005)))
        relay.group_post(self.db, "review", "last", "human", "FINAL", conclude=True)
        output = relay.group_html(self.db, "review")
        self.assertEqual(output.count('<article class='), 1000)
        self.assertIn("7 event(s) omitted", output)
        self.assertIn("START</p>", output)
        self.assertNotIn("TURN-0000</p>", output)
        self.assertIn("FINAL</p>", output)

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
