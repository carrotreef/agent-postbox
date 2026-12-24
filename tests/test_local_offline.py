import http.client
import json
import subprocess
import sys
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

    def test_human_question_wait_and_exact_reply_cli_restart(self):
        def generate(prompt, author):
            if author == "critic" and len(self.calls) == 1:
                self.calls.append((author, prompt))
                return "@user: Should we include the supplied fixture?"
            return self.generate(prompt, author)
        waiting = self.run_group(generate, human_questions=True)
        self.assertEqual((waiting["state"], waiting["calls"], waiting["completed"]), ("waiting_for_user", 2, 1))
        self.assertFalse(waiting["closed"])
        question = waiting["question"]
        self.assertIn("@user: Should we include", question["body"])
        self.assertEqual(len(self.calls), 2)
        # Restart: the durable question pauses without invoking any model.
        again = self.run_group(lambda *a: self.fail("model called while waiting"), resume=True, human_questions=True)
        self.assertEqual(again["question"], question)
        self.assertEqual(again["calls"], 0)
        script = str(Path(local.__file__).resolve())
        base = [sys.executable, script, "reply", "--db", str(self.path), "--group", "review",
                "--question-id", question["id"], "--question-hash", question["hash"]]
        def reply(*args):
            return subprocess.run(base + list(args), capture_output=True, encoding="utf-8", timeout=15)
        self.assertNotEqual(reply("--body","Use fixture A").returncode, 0)
        result = reply("--body","Use fixture A", "--confirm")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["created"])
        replay = reply("--body","Use fixture A", "--confirm")
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertFalse(json.loads(replay.stdout)["created"])
        self.assertNotEqual(reply("--body","Use fixture B", "--confirm").returncode, 0)
        restored = self.run_group(generate, resume=True, human_questions=True)
        self.assertTrue(restored["closed"])
        self.assertEqual(restored["calls"], 4)
        self.assertIn("Use fixture A", self.calls[2][1])
        self.assertEqual([a for a,_ in self.calls],
                         ["solver", "critic", "critic", "solver", "critic", "moderator"])
        self.assertFalse(json.loads(reply("--body","Use fixture A","--confirm").stdout)["created"])
        with relay.connect(self.path) as db:
            rows = relay.group_view(db, "review")["events"]
            self.assertEqual(sum(e["event_id"] == question["id"] for e in rows), 1)
            self.assertEqual(sum(e["event_id"].startswith("local-reply.") for e in rows), 1)
            self.assertEqual(sum(e["event_id"] == "local-turn.r1.solver" for e in rows), 1)

    def test_human_reply_cross_group_and_hash_conflict_and_concurrent_replay(self):
        def ask(prompt, author):
            return "@user: Which synthetic fixture?"
        first = self.run_group(ask, human_questions=True)["question"]
        with relay.connect(self.path, initialize=True) as db:
            second = local.run_discussion(db, "other", "Other fixture", "One user task", self.settings, ask,
                                          human_questions=True)["question"]
            self.assertNotEqual(first["hash"], second["hash"])
            with self.assertRaises(relay.RelayError):
                local.reply_to_question(db,"other",first["id"],first["hash"],"A",confirm=True)
            with self.assertRaises(relay.RelayError):
                local.reply_to_question(db,"review",first["id"],"0"*64,"A",confirm=True)
        def submit(_):
            with relay.connect(self.path) as db:
                return local.reply_to_question(db,"review",first["id"],first["hash"],"A",confirm=True)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(submit, range(6)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        with relay.connect(self.path) as db:
            self.assertEqual(sum(e["event_id"].startswith("local-reply.") for e in relay.group_view(db,"review")["events"]),1)
            self.assertFalse(relay.get_group(db,"other")["closed"])

    def test_second_question_and_unreviewed_manual_intervention_stop_safely(self):
        def ask(prompt, author):
            self.calls.append((author,prompt))
            return "@user: More context?"
        q=self.run_group(ask,human_questions=True)["question"]
        with relay.connect(self.path) as db:
            local.reply_to_question(db,"review",q["id"],q["hash"],"Context",confirm=True)
        with self.assertRaisesRegex(relay.RelayError, "question limit"):
            self.run_group(ask,resume=True,human_questions=True)
        self.assertEqual(len(self.calls),2)
        with relay.connect(self.path) as db:
            self.assertFalse(relay.get_group(db,"review")["closed"])
            self.assertIn("question limit",relay.group_view(db,"review")["events"][-1]["body"])

    def test_actual_waiting_cli_with_no_model_execution_and_stale_question(self):
        model = Path(self.temp.name)/"model"
        model.mkdir()
        for file, data in (("config.json",b'{"model_type":"qwen2"}'),("model.safetensors",b"not real weights"),
                           ("tokenizer.json",b"{}"),("tokenizer_config.json",b"{}")):
            (model/file).write_bytes(data)
        self.settings["model_sha256"]=local.model_fingerprint(model)
        first=self.run_group(lambda *a:"@user: What fixture?",human_questions=True)
        script=str(Path(local.__file__).resolve())
        args=[sys.executable,script,"--db",str(self.path),"--model-dir",str(model),"--group","review",
              "--topic","Review synthetic task","--body","One user task","--device","cpu",
              "--output-tokens","80","--timeout-seconds","20","--run","--resume","--human-questions"]
        result=subprocess.run(args,capture_output=True,encoding="utf-8",timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        waiting=json.loads(result.stdout)
        self.assertEqual(waiting["calls"],0)
        self.assertEqual(waiting["question"],first["question"])
        # Fresh database with the same group and text still has a new question identity.
        with relay.connect(self.path.parent/"fresh.sqlite3",initialize=True) as db:
            fresh=local.run_discussion(db,"review","Review synthetic task","One user task",self.settings,
                                       lambda *a:"@user: What fixture?",human_questions=True)
            self.assertNotEqual(fresh["question"]["id"],first["question"]["id"])
            with self.assertRaises(relay.RelayError):
                local.reply_to_question(db,"review",first["question"]["id"],first["question"]["hash"],"A",confirm=True)

    def test_human_question_conflicting_event_rejects_reply(self):
        q = self.run_group(lambda *a:"@user: Context?",human_questions=True)["question"]
        with relay.connect(self.path) as db:
            relay.group_post(db,"review","external","solver","External change")
            with self.assertRaises(relay.RelayError):
                local.reply_to_question(db,"review",q["id"],q["hash"],"A",confirm=True)
            self.assertFalse(any(e["event_id"].startswith("local-reply.") for e in relay.group_view(db,"review")["events"]))

    def test_builtin_final_checker_cli_and_no_code_execution(self):
        def pass_result(prompt, author):
            return '{"id":"A","amount":-1,"expected":"invalid"}' if author == "moderator" else "Discussion"
        self.run_group(pass_result)
        base=[sys.executable,str(Path(local.__file__).resolve()),"validate","--db",str(self.path),
              "--group","review","--checker","synthetic-negative-amount"]
        result=subprocess.run(base,capture_output=True,encoding="utf-8",timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(json.loads(result.stdout)["passed"])
        with relay.connect(self.path) as db:
            target=self.path.parent/"must-not-exist"
            def fail_result(prompt,author):
                return f"__import__('pathlib').Path({str(target)!r}).touch()" if author=="moderator" else "Discussion"
            local.run_discussion(db,"wrong","Fixture","One task",self.settings,fail_result)
            for final in ('{"id":"","amount":-1,"expected":"invalid"}',
                          '{"id":"A","amount":0,"expected":"invalid"}',
                          '{"id":"A","amount":true,"expected":"invalid"}',
                          '{"id":"A","amount":-1,"expected":"valid"}',
                          '{"id":"A","amount":-1,"amount":-2,"expected":"invalid"}'):
                self.assertFalse(local.check_final("synthetic-negative-amount",final)["passed"])
        bad=base.copy(); bad[bad.index("review")]="wrong"
        result=subprocess.run(bad,capture_output=True,encoding="utf-8",timeout=15)
        self.assertEqual(result.returncode,4,result.stderr)
        self.assertFalse(json.loads(result.stdout)["passed"])
        self.assertFalse(target.exists())

    def test_actual_live_chat_shows_question_and_reviewed_reply(self):
        import postbox_ui as ui
        q=self.run_group(lambda *a:"@user: Choose fixture?",human_questions=True)["question"]
        server=ui.LocalServer(self.path,port=0,writable=False)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def page():
            conn=http.client.HTTPConnection(*server.server_address,timeout=5)
            try:
                conn.request("GET","/?group=review&lang=zh&live=1")
                response=conn.getresponse()
                self.assertEqual(response.status,200)
                return response.read().decode("utf-8")
            finally:
                conn.close()
        try:
            waiting=page()
            self.assertIn("@user: Choose fixture?",waiting)
            self.assertNotIn("Human-approved fixture A",waiting)
            with relay.connect(self.path) as db:
                local.reply_to_question(db,"review",q["id"],q["hash"],"Human-approved fixture A",confirm=True)
            self.assertIn("Human-approved fixture A",page())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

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
