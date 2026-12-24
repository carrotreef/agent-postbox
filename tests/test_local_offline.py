import json
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import unittest
from pathlib import Path

import agent_relay as relay
import local_offline as local


class LocalDiscussionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "group.sqlite3"
        self.settings = {"model_sha256": "a" * 64, "device": "cpu", "output_tokens": 80, "timeout_seconds": 20}
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def generate(self, prompt, author):
        self.calls.append((author, prompt))
        if len(self.calls) > 1:
            self.assertIn("SYNTHETIC-1", prompt)
        return f"SYNTHETIC-{len(self.calls)} {author} response"

    def run_group(self, generate=None, **kwargs):
        with relay.connect(self.path, initialize=True) as db:
            return local.run_discussion(db, "review", "Review synthetic task", "One user task",
                                        self.settings, generate or self.generate, **kwargs)

    def test_two_rounds_shared_context_work_and_closed_replay(self):
        report = self.run_group()
        self.assertEqual(report["calls"], 5)
        self.assertEqual([author for author, _ in self.calls], ["solver", "critic", "solver", "critic", "moderator"])
        self.assertIn("SYNTHETIC-2", self.calls[2][1])
        self.assertIn("SYNTHETIC-3", self.calls[3][1])
        self.assertIn("SYNTHETIC-4", self.calls[4][1])
        self.assertIn("One user task", self.calls[0][1])
        self.assertTrue(report["closed"])
        with relay.connect(self.path) as db:
            view = relay.group_view(db, "review")
            self.assertTrue(view["group"]["closed"])
            self.assertEqual(view["events"][-1]["kind"], "conclusion")
            self.assertEqual(view["events"][-1]["body"], "SYNTHETIC-5 moderator response")
            self.assertEqual(sum(e["event_id"].startswith("local-turn.") for e in view["events"]), 5)
        self.assertEqual(self.run_group(resume=True)["calls"], 0)
        self.assertEqual(len(self.calls), 5)

    def test_failure_broadcast_and_resume_does_not_repeat_completed_turns(self):
        def fail_second(prompt, author):
            if author == "critic":
                raise local.TurnError("timeout")
            return self.generate(prompt, author)
        with self.assertRaises(relay.RelayError):
            self.run_group(fail_second)
        with relay.connect(self.path) as db:
            view = relay.group_view(db, "review")
            self.assertFalse(view["group"]["closed"])
            self.assertIn("@user", view["events"][-1]["body"])
            self.assertIn("timeout", view["events"][-1]["body"])
        with self.assertRaises(relay.RelayError):
            self.run_group()
        restored = self.run_group(resume=True)
        self.assertEqual(restored["calls"], 4)
        self.assertEqual([author for author, _ in self.calls], ["solver", "critic", "solver", "critic", "moderator"])
        with relay.connect(self.path) as db:
            view = relay.group_view(db, "review")
            self.assertEqual(sum(e["event_id"] == "local-turn.r1.solver" for e in view["events"]), 1)
            self.assertEqual(sum(e["event_id"].startswith("local-attempt.r1.critic.") for e in view["events"]), 2)

    def test_unrecorded_attempt_stops_resume_and_foreign_posts_reject(self):
        class LostProcess(BaseException):
            pass
        def interrupted(prompt, author):
            raise LostProcess()
        with self.assertRaises(LostProcess):
            self.run_group(interrupted)
        with self.assertRaisesRegex(relay.RelayError, "unfinished attempt"):
            self.run_group(resume=True)
        self.assertEqual(self.calls, [])
        with relay.connect(self.path) as db:
            relay.group_post(db, "review", "foreign", "solver", "unrelated intervention")
        with self.assertRaises(relay.RelayError):
            self.run_group(resume=True)
        self.assertEqual(self.calls, [])

    def test_mismatched_model_or_kickoff_rejected(self):
        with self.assertRaises(relay.RelayError):
            self.run_group(lambda p, a: (_ for _ in ()).throw(local.TurnError("timeout")))
        self.settings["model_sha256"] = "b" * 64
        with self.assertRaisesRegex(relay.RelayError, "configuration"):
            self.run_group(resume=True)
        self.assertEqual(self.calls, [])

    def test_concurrent_resume_cannot_repeat_inflight_turn(self):
        started, allow = threading.Event(), threading.Event()
        def generate(prompt, author):
            if not started.is_set():
                started.set()
                self.assertTrue(allow.wait(5))
            return self.generate(prompt, author)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.run_group, generate)
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(relay.RelayError, "unfinished attempt"):
                    self.run_group(resume=True)
            finally:
                allow.set()
            self.assertTrue(future.result(timeout=10)["closed"])
        self.assertEqual(len(self.calls), 5)

    def test_truncated_model_response_is_not_completion(self):
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            "response": "unfinished output", "input_tokens": 15, "output_tokens": 80,
            "finish_reason": "length"}).encode())
        with patch("local_offline.subprocess.run", return_value=result):
            with self.assertRaisesRegex(relay.RelayError, "token limit"):
                self.run_group(lambda p,a: local.call_model(self.path, self.settings, p))
        with relay.connect(self.path) as db:
            events = relay.group_view(db, "review")["events"]
            self.assertIn("@user", events[-1]["body"])
            self.assertIn("token limit", events[-1]["body"])
            self.assertFalse(any(r["event_id"].startswith("local-turn.") for r in events))
            self.assertFalse(relay.get_group(db, "review")["closed"])

    def test_dry_run_hashes_model_but_never_calls_or_creates_mailbox(self):
        model = Path(self.temp.name) / "model"
        model.mkdir()
        for file, data in (("config.json", b'{"model_type":"qwen2"}'), ("model.safetensors", b"fixture"),
                           ("tokenizer.json", b"{}"), ("tokenizer_config.json", b"{}")):
            (model / file).write_bytes(data)
        before = local.model_fingerprint(model)
        (model / "model.safetensors").write_bytes(b"fixture modification")
        after = local.model_fingerprint(model)
        self.assertNotEqual(before, after)
        with patch("local_offline.call_model", side_effect=AssertionError("dry run called model")), \
             patch("local_offline.relay.output") as out:
            result = local.main(["--db", str(self.path), "--model-dir", str(model), "--group", "review",
                                 "--topic", "Fixture", "--body", "Synthetic task"])
            self.assertEqual(result, 0)
            self.assertTrue(out.call_args.args[0]["dry_run"])
            self.assertEqual(out.call_args.args[0]["model_sha256"], after)
        self.assertFalse(self.path.exists())

    def test_retry_limit_is_bounded(self):
        def failing(prompt, author):
            raise local.TurnError("model error")
        with self.assertRaises(relay.RelayError):
            self.run_group(failing)
        with self.assertRaises(relay.RelayError):
            self.run_group(failing, resume=True)
        with self.assertRaisesRegex(relay.RelayError, "retry limit"):
            self.run_group(resume=True)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
