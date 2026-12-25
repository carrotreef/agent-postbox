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

    def test_finish_exact_replay_for_done_and_failed(self):
        for outcome in ("done", "failed"):
            with self.subTest(outcome=outcome):
                self.enqueue(outcome)
                with patch("agent_relay.time.time", return_value=100.0):
                    job = self.claim()
                with patch("agent_relay.time.time", return_value=101.0):
                    first = relay.finish(self.db, job["id"], job["token"], outcome, "same result")
                with relay.connect(self.path) as reopened:
                    with patch("agent_relay.time.time", return_value=200.0):
                        replay = relay.finish(reopened, job["id"], job["token"], outcome, "same result")
                    self.assertTrue(first["created"])
                    self.assertFalse(replay["created"])
                    self.assertEqual(first | {"created": False}, replay)
                    self.assertIsNone(relay.get_row(reopened, job["id"])["token"])
                    receipt = reopened.execute("SELECT token_hash FROM completion_receipts WHERE message_id=?", (job["id"],)).fetchone()[0]
                    self.assertRegex(receipt, r"^[0-9a-f]{64}$")
                    self.assertNotEqual(receipt, job["token"])
                    for payload in (first, replay, relay.public(relay.get_row(reopened, job["id"])),
                                    relay.inbox(reopened, "runner"), relay.export_message(reopened, job["id"])):
                        self.assertNotIn(job["token"], json.dumps(payload))
                        self.assertNotIn(receipt, json.dumps(payload))
                    for tok, state, result in ((job["token"], "failed" if outcome == "done" else "done", "same result"),
                                               (job["token"], outcome, "different"),
                                               ("x" * 43, outcome, "same result")):
                        with self.assertRaises(relay.RelayError):
                            relay.finish(reopened, job["id"], tok, state, result)

    def test_finish_replay_fences_previous_and_other_task_claim(self):
        self.enqueue("reclaim")
        self.enqueue("different")
        with patch("agent_relay.time.time", return_value=100):
            stale = self.claim(seconds=5)
        with patch("agent_relay.time.time", return_value=105):
            current = self.claim("worker-new")
            different = self.claim("worker-other")
            first = relay.finish(self.db, current["id"], current["token"], "done", "same result")
            self.assertTrue(first["created"])
            for token in (stale["token"], different["token"]):
                with self.assertRaises(relay.RelayError):
                    relay.finish(self.db, current["id"], token, "done", "same result")
            with self.assertRaises(relay.RelayError):
                relay.finish(self.db, different["id"], current["token"], "done", "same result")
            self.assertFalse(relay.finish(self.db, current["id"], current["token"], "done", "same result")["created"])
            self.assertEqual(relay.get_row(self.db, different["id"])["status"], "claimed")

    def test_concurrent_cli_finish_replays_only_one_write(self):
        self.enqueue()
        job = self.claim(seconds=30)
        script = str(Path(relay.__file__).resolve())
        args = [sys.executable, script, "--db", str(self.path), "done", job["id"],
                "--token=" + job["token"], "--result", "same result"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            replies = list(pool.map(lambda _: subprocess.run(args, capture_output=True,
                                        text=True, timeout=20), range(8)))
        self.assertEqual([p.returncode for p in replies], [0] * 8)
        rows = [json.loads(p.stdout) for p in replies]
        self.assertEqual(sum(row["created"] for row in rows), 1)
        self.assertEqual(len({row["updated_at"] for row in rows}), 1)
        self.assertEqual(len(self.db.execute("SELECT * FROM completion_receipts").fetchall()), 1)
        self.assertNotIn(job["token"], json.dumps(rows))

    def test_receipt_and_terminal_state_rollback_together(self):
        self.enqueue()
        job = self.claim()
        self.db.execute("""CREATE TEMP TRIGGER reject_completion BEFORE INSERT ON completion_receipts
            BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertRaises(sqlite3.Error):
            relay.finish(self.db, job["id"], job["token"], "done", "same result")
        row = relay.get_row(self.db, job["id"])
        self.assertEqual((row["status"], row["token"], row["result"]), ("claimed", job["token"], None))
        self.assertEqual(self.db.execute("SELECT count(*) FROM completion_receipts").fetchone()[0], 0)
        self.db.execute("DROP TRIGGER reject_completion")
        self.assertTrue(relay.finish(self.db, job["id"], job["token"], "done", "same result")["created"])

    def test_v1_migration_preserves_records_and_active_claims_concurrently(self):
        self.enqueue("legacy")
        legacy = self.claim(seconds=300)
        relay.finish(self.db, legacy["id"], legacy["token"], "done", "legacy result")
        self.enqueue("active")
        active = self.claim(seconds=300)
        # Reconstruct the original v1 schema/state (no receipts; terminal tokens cleared).
        self.db.execute("DROP TABLE IF EXISTS completion_receipts")
        for name in relay.GROUP_WRITE_GUARDS:
            self.db.execute(f"DROP TRIGGER {name}")
        self.db.execute("PRAGMA user_version=1")
        from postbox_ui import readonly
        with readonly(self.path) as observer:
            self.assertEqual(observer.execute("PRAGMA user_version").fetchone()[0], 1)
        def finish_one(_):
            with relay.connect(self.path) as db:
                return relay.finish(db, active["id"], active["token"], "done", "same result")
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(finish_one, range(6)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        with relay.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], relay.SCHEMA_VERSION)
            self.assertEqual(relay.get_row(db, legacy["id"])["result"], "legacy result")
            with self.assertRaises(relay.RelayError):
                relay.finish(db, legacy["id"], legacy["token"], "done", "legacy result")
            self.assertEqual(relay.get_row(db, active["id"])["attempts"], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM completion_receipts").fetchone()[0], 1)
        with readonly(self.path) as observer:
            self.assertEqual(observer.execute("PRAGMA user_version").fetchone()[0], relay.SCHEMA_VERSION)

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
