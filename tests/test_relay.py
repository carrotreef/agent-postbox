import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import agent_relay as relay


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "mail.sqlite3"
        self.context = relay.connect(self.path, initialize=True)
        self.db = self.context.__enter__()

    def tearDown(self):
        self.context.__exit__(None, None, None)
        self.temp.cleanup()

    def enqueue(self, message_id="job-1", recipient="runner", body="synthetic task"):
        return relay.send(self.db, relay.make_envelope(message_id, "planner", recipient, body))

    def claim(self, worker="runner-1", seconds=10):
        return relay.claim(self.db, "runner", worker, seconds)

    def test_handoff_and_token_hidden(self):
        self.assertTrue(self.enqueue()["created"])
        job = self.claim()
        self.assertEqual(job["attempts"], 1)
        self.assertIn("token", job)
        self.assertNotIn("token", relay.inbox(self.db, "runner")[0])
        self.assertIsNone(self.claim("runner-2"))
        done = relay.finish(self.db, job["id"], job["token"], "done", "PASS")
        self.assertEqual((done["status"], done["result"]), ("done", "PASS"))
        self.assertNotIn("token", done)
        self.assertIsNone(self.claim())

    def test_send_dedup_does_not_reset_status(self):
        self.enqueue()
        job = self.claim()
        relay.finish(self.db, job["id"], job["token"], "done", "PASS")
        retry = self.enqueue()
        self.assertFalse(retry["created"])
        self.assertEqual(retry["message"]["status"], "done")
        with self.assertRaises(relay.RelayError):
            self.enqueue(body="different task")

    def test_reclaim_fences_old_worker(self):
        self.enqueue()
        with patch("agent_relay.time.time", return_value=100.0):
            first = self.claim(seconds=10)
        with patch("agent_relay.time.time", return_value=110.0):
            second = self.claim("runner-2")
            self.assertEqual(second["attempts"], 2)
            self.assertNotEqual(first["token"], second["token"])
            with self.assertRaises(relay.RelayError):
                relay.finish(self.db, first["id"], first["token"], "done", "stale")
            self.assertEqual(relay.finish(self.db, second["id"], second["token"], "done", "ok")["result"], "ok")

    def test_expired_token_rejected_without_reclaim(self):
        self.enqueue()
        with patch("agent_relay.time.time", return_value=100):
            job = self.claim(seconds=1)
        with patch("agent_relay.time.time", return_value=101):
            with self.assertRaises(relay.RelayError):
                relay.finish(self.db, job["id"], job["token"], "done", "old")

    def test_renew_and_invalid_token(self):
        self.enqueue()
        with patch("agent_relay.time.time", return_value=100):
            job = self.claim(seconds=5)
        with patch("agent_relay.time.time", return_value=104):
            with self.assertRaises(relay.RelayError):
                relay.renew(self.db, job["id"], "非ASCII", 15)
            renewed = relay.renew(self.db, job["id"], job["token"], 10)
            self.assertEqual(renewed["lease_until"], 114)
        with patch("agent_relay.time.time", return_value=105):
            self.assertIsNone(self.claim())
        with patch("agent_relay.time.time", return_value=114):
            self.assertIsNotNone(self.claim())

    def test_failure_is_terminal(self):
        self.enqueue()
        job = self.claim()
        failure = relay.finish(self.db, job["id"], job["token"], "failed", "test failed")
        self.assertEqual(failure["status"], "failed")
        with self.assertRaises(relay.RelayError):
            relay.finish(self.db, job["id"], job["token"], "done", "wrong")
        self.assertIsNone(self.claim())

    def test_recipient_filter_and_fifo(self):
        self.enqueue("first")
        self.enqueue("other", recipient="reviewer")
        self.enqueue("second")
        self.assertEqual(self.claim()["id"], "first")
        self.assertEqual(self.claim("runner-2")["id"], "second")
        self.assertEqual(relay.claim(self.db, "reviewer", "reviewer-1")["id"], "other")

    def test_portable_envelope_dedup(self):
        message = relay.make_envelope("reply", "runner", "planner", "你好", "remote-task")
        relay.send(self.db, message)
        portable = relay.export_message(self.db, "reply")
        self.assertEqual(portable, message)
        other = Path(self.temp.name) / "other.sqlite3"
        with relay.connect(other, initialize=True) as db:
            self.assertTrue(relay.send(db, portable)["created"])
            self.assertFalse(relay.send(db, portable)["created"])
            self.assertEqual(relay.claim(db, "planner", "planner-1")["reply_to"], "remote-task")

    def test_invalid_envelopes(self):
        good = relay.make_envelope("id", "a", "b", "text")
        for update in ({"version": True}, {"version": 2}, {"sender": "bad space"},
                       {"body": " "}, {"body": "中" * 6000}, {"token": "leaked"},
                       {"reply_to": "../relative"}, {"id": ""}, {"body": 123}):
            with self.subTest(update=list(update)):
                with self.assertRaises(relay.RelayError):
                    relay.send(self.db, good | update)

    def test_invalid_inputs_and_absent_mailbox(self):
        with self.assertRaises(relay.RelayError):
            relay.claim(self.db, "runner", "worker", 0)
        with self.assertRaises(relay.RelayError):
            relay.inbox(self.db, "runner", limit=1001)
        with self.assertRaises(relay.RelayError):
            with relay.connect(Path(self.temp.name) / "missing.sqlite3"):
                pass
        self.assertFalse((Path(self.temp.name) / "missing.sqlite3").exists())

    def test_unrelated_database_not_overwritten(self):
        other = Path(self.temp.name) / "unrelated.sqlite3"
        db = sqlite3.connect(other)
        db.execute("CREATE TABLE other_data (value TEXT)")
        db.execute("INSERT INTO other_data VALUES ('keep')")
        db.commit()
        db.close()
        with self.assertRaises(relay.RelayError):
            with relay.connect(other, initialize=True):
                pass
        db = sqlite3.connect(other)
        try:
            self.assertEqual(db.execute("SELECT value FROM other_data").fetchone()[0], "keep")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
        finally:
            db.close()

    def test_concurrent_cli_claim(self):
        self.enqueue()
        script = str(Path(relay.__file__).resolve())
        def worker(n):
            return subprocess.run([sys.executable, script, "--db", str(self.path),
                                   "claim", "--to", "runner", "--worker", f"w{n}"],
                                  capture_output=True, text=True, timeout=20)
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(worker, range(12)))
        self.assertEqual(sorted(p.returncode for p in results), [0] + [3] * 11)
        claimed = [json.loads(p.stdout) for p in results if p.returncode == 0]
        self.assertEqual(claimed[0]["attempts"], 1)
        self.assertEqual(claimed[0]["id"], "job-1")

    def test_reopen_persistence(self):
        self.enqueue()
        job = self.claim()
        relay.finish(self.db, job["id"], job["token"], "done", "PASS")
        with relay.connect(self.path) as second:
            self.assertEqual(relay.inbox(second, "runner")[0]["result"], "PASS")

    def test_payload_is_data_not_code(self):
        target = Path(self.temp.name) / "must-not-exist"
        text = f"touch {target}; $(echo malicious)"
        self.enqueue(body=text)
        job = self.claim()
        self.assertEqual(job["body"], text)
        relay.finish(self.db, job["id"], job["token"], "done", text)
        self.assertFalse(target.exists())

    def test_cli_invalid_json_and_duplicate_keys(self):
        script = str(Path(relay.__file__).resolve())
        for raw in ('{bad json}', '{"version":1,"version":1}'):
            p = subprocess.run([sys.executable, script, "--db", str(self.path), "import", "-"],
                               input=raw, text=True, capture_output=True, timeout=15)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
