import html
import http.client
import hashlib
import json
import queue
from concurrent.futures import ThreadPoolExecutor
import re
import sqlite3
import socket
import time
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import urlencode

import agent_relay as relay
import postbox_ui as ui

ROOT = Path(__file__).resolve().parents[1]


class UITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "mail.sqlite3"
        ui.seed_demo(self.path)
        self.server, self.thread = self.launch(True)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.stop, self.server, self.thread)

    def launch(self, writable):
        server = ui.LocalServer(self.path, port=0, writable=writable)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    @staticmethod
    def stop(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    def request(self, path="/", method="GET", form=None, headers=None, server=None, raw=None):
        server = server or self.server
        headers = dict(headers or {})
        body = raw
        if form is not None:
            body = urlencode(form).encode("ascii")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        if method == "POST":
            headers.setdefault("Origin", server.origin)
        conn = http.client.HTTPConnection(*server.server_address, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read().decode("utf-8"), dict(response.getheaders())
        finally:
            conn.close()

    def token(self, server=None):
        _, page, _ = self.request(server=server)
        found = re.search(r'name="csrf" value="([A-Za-z0-9_-]+)"', page)
        self.assertIsNotNone(found)
        return found.group(1)

    def post(self, endpoint, form, token=None, **kwargs):
        return self.request(endpoint, method="POST", form={"csrf": token or self.token(), **form}, **kwargs)

    def seed_local_question(self, group="local-review"):
        import local_offline as local
        settings={"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":20}
        with relay.connect(self.path) as db:
            return local.run_discussion(db,group,"Synthetic local review","One synthetic task",settings,
                                        lambda *a:"@user: 请选择方案 <img src=x onerror=alert(1)>?",human_questions=True)["question"]

    def test_local_question_web_reply_utf8_xss_and_no_model_call(self):
        import local_offline as local
        question=self.seed_local_question()
        status,page,_=self.request("/?group=local-review&lang=zh")
        self.assertEqual(status,200)
        self.assertIn('action="/human-reply"',page)
        self.assertIn("等待人工回复",page)
        self.assertIn("请选择方案 &lt;img src=x",page)
        self.assertNotIn("<img src=x",page)
        self.assertIn(f'name="question_id" value="{question["id"]}"',page)
        self.assertIn(f'name="question_hash" value="{question["hash"]}"',page)
        self.assertNotIn('action="/post"',page)
        self.assertNotIn('action="/conclude"',page)
        token=re.search(r'name="csrf" value="([A-Za-z0-9_-]+)"',page).group(1)
        live=self.request("/?group=local-review&lang=zh&live=1")[1]
        self.assertIn("等待人工回复",live)
        self.assertNotIn('action="/human-reply"',live)
        form={"group":"local-review","question_id":question["id"],"question_hash":question["hash"],
              "body":"同意方案 A <script>alert(2)</script>","confirm":"reply-reviewed","lang":"zh","view":"chat"}
        with patch("local_offline.call_model",side_effect=AssertionError("Web reply must not call model")), \
             patch("local_offline.run_discussion",side_effect=AssertionError("Web reply must not resume")):
            response=self.post("/human-reply",form,token=token)
            self.assertEqual(response[0],303)
            self.assertIn("group=local-review", response[2]["Location"])
            self.assertEqual(self.post("/human-reply",form,token=token)[0],303)
            self.assertEqual(self.post("/human-reply",form|{"body":"different"},token=token)[0],409)
        answered=self.request("/?group=local-review&lang=zh")[1]
        self.assertIn("已回复，待继续",answered)
        self.assertIn("同意方案 A",answered)
        self.assertIn("&lt;script&gt;",answered)
        self.assertNotIn("<script>alert(2)</script>",answered)
        self.assertNotIn('action="/human-reply"',answered)
        with relay.connect(self.path) as db:
            rows=relay.group_view(db,"local-review")["events"]
            replies=[r for r in rows if r["event_id"].startswith("local-reply.")]
            self.assertEqual(len(replies),1)
            self.assertEqual(json.loads(replies[0]["body"])["answer"],form["body"])
            self.assertFalse(relay.get_group(db,"local-review")["closed"])
            self.assertEqual(sum(r["event_id"].startswith("local-attempt.") for r in rows),1)

    def test_local_question_web_reply_security_and_cross_group(self):
        q=self.seed_local_question()
        other=self.seed_local_question("other-local")
        form={"group":"local-review","question_id":q["id"],"question_hash":q["hash"],
              "body":"Reviewed answer","confirm":"reply-reviewed"}
        token=self.token()
        readonly,thread=self.launch(False)
        self.addCleanup(self.stop,readonly,thread)
        page=self.request("/?group=local-review&lang=en",server=readonly)[1]
        self.assertIn("Awaiting human reply",page)
        self.assertNotIn('action="/human-reply"',page)
        self.assertEqual(self.post("/human-reply",form,token=token,server=readonly)[0],405)
        self.assertEqual(self.post("/human-reply",form,token="x"*43)[0],403)
        self.assertEqual(self.post("/human-reply",form,token=token,headers={"Origin":"https://evil.example"})[0],403)
        self.assertEqual(self.post("/human-reply",form|{"confirm":"no"},token=token)[0],400)
        missing=dict(form); missing.pop("confirm")
        self.assertEqual(self.post("/human-reply",missing,token=token)[0],400)
        self.assertEqual(self.post("/human-reply",form|{"group":"other-local"},token=token)[0],409)
        self.assertEqual(self.post("/human-reply",form|{"question_hash":other["hash"]},token=token)[0],409)
        self.assertEqual(self.post("/human-reply",form|{"model_path":"not allowed"},token=token)[0],400)
        with relay.connect(self.path) as db:
            for group in ("local-review","other-local"):
                self.assertFalse(any(r["event_id"].startswith("local-reply.") for r in relay.group_view(db,group)["events"]))

    def test_local_question_concurrent_reply_and_server_restart(self):
        q=self.seed_local_question()
        form={"group":"local-review","question_id":q["id"],"question_hash":q["hash"],
              "body":"Reviewed answer","confirm":"reply-reviewed"}
        token=self.token()
        def submit(_):
            return self.post("/human-reply",form,token=token)[0]
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(submit,range(6))),[303]*6)
        restarted,thread=self.launch(True)
        self.addCleanup(self.stop,restarted,thread)
        self.assertIn("已回复，待继续",self.request("/?group=local-review&lang=zh",server=restarted)[1])
        self.assertEqual(self.post("/human-reply",form,token=token,server=restarted)[0],403)
        self.assertEqual(self.post("/human-reply",form,token=self.token(restarted),server=restarted)[0],303)
        with relay.connect(self.path) as db:
            rows=relay.group_view(db,"local-review")["events"]
            self.assertEqual(sum(r["event_id"].startswith("local-reply.") for r in rows),1)

    def test_local_managed_web_generic_mutations_and_reserved_ids(self):
        self.seed_local_question()
        token=self.token()
        post={"group":"local-review","author":"solver","event_id":"ordinary","body":"Reviewed","confirm":"reviewed"}
        close={"group":"local-review","event_id":"ordinary-final","body":"Final","confirm":"close"}
        self.assertEqual(self.post("/post",post,token=token)[0],409)
        self.assertEqual(self.post("/conclude",close,token=token)[0],409)
        self.assertEqual(self.post("/post",post|{"group":"feature-review","event_id":"local-plan-v1"},token=token)[0],400)
        with relay.connect(self.path) as db:
            self.assertFalse(relay.get_group(db,"local-review")["closed"])
            self.assertFalse(any(r["event_id"]=="ordinary" for r in relay.group_view(db,"local-review")["events"]))

    def test_local_plan_race_cannot_admit_generic_ui_post(self):
        import local_offline as local
        settings={"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":20}
        with relay.connect(self.path) as db:
            relay.group_create(db,"race-local","Race","moderator",local.ROLES,"Fixture")
        original=relay.group_post
        def race(*args,**kwargs):
            with relay.connect(self.path) as writer:
                local.run_discussion(writer,"race-local","Race","Fixture",settings,
                                     lambda *a:"@user: Which fixture?",resume=True,human_questions=True)
            return original(*args,**kwargs)
        form={"group":"race-local","author":"solver","event_id":"late-manual","body":"manual","confirm":"reviewed"}
        with patch("postbox_ui.relay.group_post",side_effect=race):
            self.assertIn(self.post("/post",form,token=self.token())[0],(409,503))
        with relay.connect(self.path) as db:
            rows=relay.group_view(db,"race-local")["events"]
            self.assertFalse(any(r["event_id"]=="late-manual" for r in rows))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='prevent_local_managed_post'").fetchone())
            question=local.question_reference(next(r for r in rows if r["event_id"].startswith("local-question.")))
            self.assertTrue(local.reply_to_question(db,"race-local",question["id"],question["hash"],"A",confirm=True)["created"])

    def test_web_resume_fixed_group_and_single_flight(self):
        import local_offline as local
        q=self.seed_local_question()
        self.seed_local_question("other-local")
        path=Path(self.temp.name)/"model-fixture"
        path.mkdir()
        calls=[]
        entered,release=threading.Event(),threading.Event()
        def generate(*args):
            calls.append(args[-1])
            entered.set()
            if not release.wait(5):
                raise AssertionError("test release not received")
            return "Synthetic contribution"
        with patch("local_offline.model_fingerprint",return_value="a"*64), patch("local_offline.call_model",side_effect=generate):
            server=ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                token=self.token(server)
                question={"group":"local-review","question_id":q["id"],"question_hash":q["hash"],"body":"A","confirm":"reply-reviewed"}
                self.assertNotIn('action="/local-resume"',self.request("/?group=local-review",server=server)[1])
                self.assertEqual(self.post("/human-reply",question,token=token,server=server)[0],303)
                self.assertEqual(calls,[])
                page=self.request("/?group=local-review",server=server)[1]
                self.assertIn('action="/local-resume"',page)
                proof=re.search(r'name="resume_hash" value="([0-9a-f]{64})"',page).group(1)
                form={"group":"local-review","resume_hash":proof,"confirm":"resume-local"}
                self.assertNotIn(str(path),page)
                self.assertNotIn('action="/local-resume"',self.request("/?group=local-review&live=1",server=server)[1])
                self.assertEqual(self.post("/local-resume",form,token=self.token(),server=self.server)[0],409)
                self.assertEqual(self.post("/local-resume",form,token="x"*43,server=server)[0],403)
                self.assertEqual(self.post("/local-resume",form,token=token,server=server,headers={"Origin":"https://evil.example"})[0],403)
                self.assertEqual(self.post("/local-resume",form|{"group":"other-local"},token=token,server=server)[0],409)
                self.assertEqual(self.post("/local-resume",form|{"resume_hash":"0"*64},token=token,server=server)[0],409)
                self.assertEqual(self.post("/local-resume",form|{"model_dir":"other"},token=token,server=server)[0],400)
                self.assertEqual(self.post("/local-resume",form|{"confirm":"no"},token=token,server=server)[0],400)
                self.assertEqual(calls,[])
                self.assertEqual(self.post("/local-resume",form,token=token,server=server)[0],303)
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.post("/local-resume",form,token=token,server=server)[0],409)
                self.assertIn("本地模型正在继续",self.request("/?group=local-review&lang=zh",server=server)[1])
                release.set()
                server.resume_worker.join(timeout=5)
                self.assertFalse(server.resume_worker.is_alive())
                self.assertEqual(len(calls),5)
                self.assertIn("本地讨论已结束",self.request("/?group=local-review&lang=zh",server=server)[1])
                self.assertEqual(self.post("/local-resume",form,token=token,server=server)[0],409)
                with relay.connect(self.path) as db:
                    rows=local.snapshot(db,"local-review")
                    self.assertTrue(relay.get_group(db,"local-review")["closed"])
                    self.assertEqual(sum(r["event_id"].startswith("local-attempt.") for r in rows),6)
                    self.assertFalse(relay.get_group(db,"other-local")["closed"])
            finally:
                release.set()
                if getattr(server,"resume_worker",None):
                    server.resume_worker.join(timeout=5)
                self.stop(server,worker)

    def test_web_resume_model_error_is_durable_and_not_reissued(self):
        import local_offline as local
        q=self.seed_local_question()
        path=Path(self.temp.name)/"model-fixture"; path.mkdir()
        with relay.connect(self.path) as db:
            local.reply_to_question(db,"local-review",q["id"],q["hash"],"reviewed",confirm=True)
        with patch("local_offline.model_fingerprint",return_value="a"*64), patch("local_offline.call_model",side_effect=local.TurnError("timeout")) as model:
            server=ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            second=ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
            second_thread=threading.Thread(target=second.serve_forever,daemon=True); second_thread.start()
            readonly,ro_thread=self.launch(False)
            try:
                page=self.request("/?group=local-review",server=server)[1]
                proof=re.search(r'name="resume_hash" value="([0-9a-f]{64})"',page).group(1)
                form={"group":"local-review","resume_hash":proof,"confirm":"resume-local"}
                self.assertEqual(self.post("/local-resume",form,token=self.token(server),server=readonly)[0],405)
                self.assertEqual(self.post("/local-resume",form,token=self.token(server),server=server)[0],303)
                server.resume_worker.join(timeout=5)
                self.assertFalse(server.resume_worker.is_alive())
                self.assertEqual(self.post("/local-resume",form,token=self.token(second),server=second)[0],409)
                self.assertEqual(model.call_count,1)
                page=self.request("/?group=local-review&lang=en",server=server)[1]
                self.assertIn("Resume did not complete",page)
                self.assertIn("timeout",page)
                with relay.connect(self.path) as db:
                    rows=local.snapshot(db,"local-review")
                    self.assertEqual(rows[-1]["event_id"],"local-error.r1.solver.2")
                    self.assertFalse(relay.get_group(db,"local-review")["closed"])
                with self.assertRaises(relay.RelayError):
                    ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
            finally:
                self.stop(server,thread)
                self.stop(second,second_thread)
                self.stop(readonly,ro_thread)

    def test_web_resume_checkpoint_change_and_restart(self):
        import local_offline as local
        q=self.seed_local_question()
        path=Path(self.temp.name)/"model-fixture"
        path.mkdir()
        with relay.connect(self.path) as db:
            local.reply_to_question(db,"local-review",q["id"],q["hash"],"reviewed",confirm=True)
        with patch("local_offline.model_fingerprint",return_value="b"*64):
            with self.assertRaises(relay.RelayError):
                ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
        with patch("local_offline.model_fingerprint",side_effect=["a"*64,"b"*64]), patch("local_offline.call_model") as model:
            server=ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            try:
                page=self.request("/?group=local-review",server=server)[1]
                proof=re.search(r'name="resume_hash" value="([0-9a-f]{64})"',page).group(1)
                form={"group":"local-review","resume_hash":proof,"confirm":"resume-local"}
                self.assertEqual(self.post("/local-resume",form,token=self.token(server),server=server)[0],303)
                server.resume_worker.join(timeout=5)
                self.assertFalse(server.resume_worker.is_alive())
                page=self.request("/?group=local-review&lang=en",server=server)[1]
                self.assertIn("Resume did not complete",page)
                self.assertNotIn('action="/local-resume"',page)
                self.assertEqual(self.post("/local-resume",form,token=self.token(server),server=server)[0],409)
                model.assert_not_called()
                with relay.connect(self.path) as db:
                    self.assertEqual(sum(r["event_id"].startswith("local-attempt.") for r in local.snapshot(db,"local-review")),1)
            finally:
                self.stop(server,thread)
        # Existing CLI can resume; a later explicit startup permits only the
        # same unconsumed reply, and an old Web CSRF cannot authorize it.
        with relay.connect(self.path) as db:
            result=local.run_discussion(db,"local-review","Synthetic local review","One synthetic task",
                {"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":20},
                lambda *args:"Recovered via CLI",resume=True,human_questions=True)
            self.assertTrue(result["closed"])
            self.assertEqual(result["calls"],5)
        with patch("local_offline.model_fingerprint",return_value="a"*64):
            with self.assertRaises(relay.RelayError):
                ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))

    def test_web_resume_interrupted_reservation_and_stale_prefix(self):
        import local_offline as local
        q=self.seed_local_question()
        path=Path(self.temp.name)/"model-fixture"
        path.mkdir()
        with relay.connect(self.path) as db:
            local.reply_to_question(db,"local-review",q["id"],q["hash"],"reviewed",confirm=True)
            prior=local.snapshot(db,"local-review")
            local.append_checked(db,"local-review",prior,"local-attempt.r1.solver.2","moderator","message",
                                 local.attempt_body("r1.solver","solver",2))
            # A competing/old worker has reserved this turn, so the exact
            # previously reviewed prefix cannot silently restart.
            with self.assertRaisesRegex(relay.RelayError,"confirmed local transcript changed"):
                local.run_discussion(db,"local-review","Synthetic local review","One synthetic task",
                    {"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":20},
                    lambda *args:self.fail("must not infer"),resume=True,human_questions=True,expected_rows=prior)
        with patch("local_offline.model_fingerprint",return_value="a"*64):
            with self.assertRaisesRegex(relay.RelayError,"unfinished attempt"):
                ui.LocalServer(self.path,port=0,writable=True,local_resume=("local-review",path,"a"*64))
            with self.assertRaises(relay.RelayError):
                ui.LocalServer(self.path,port=0,writable=False,local_resume=("local-review",path,"a"*64))

    def test_empty_query_bypasses_older_python_strict_parser(self):
        with patch("postbox_ui.parse_qsl", side_effect=ValueError("legacy strict empty query")) as parser:
            self.assertEqual(ui.parse_params("", {"group"}), {})
            parser.assert_not_called()
        self.assertEqual(self.request("/")[0], 200)

    def test_demo_dashboard_and_security_headers(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, page, headers = self.request("/?group=feature-review&lang=en")
        self.assertEqual(status, 200)
        self.assertIn("检索功能评审", page)
        self.assertIn("独立验证集", page)
        self.assertIn("round 1 (ID)", page)
        self.assertIn("PROVIDER CALLS OFF", page)
        self.assertIn("Dispatch", page)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertIn("form-action 'self'", headers["Content-Security-Policy"])
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["Referrer-Policy"], "same-origin")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn("<script", page)
        self.assertNotIn("https://", page)
        self.assertEqual(self.request("/style.css")[0], 200)
        self.assertEqual(self.request("/../../etc/passwd")[0], 404)

    def test_workflow_overview_reflects_saved_records(self):
        initial = self.request("/?group=feature-review&lang=en")[1]
        self.assertIn("Kickoff → Discuss → Review → Dispatch", initial)
        self.assertIn("7 contribution(s)", initial)
        self.assertIn("Awaiting human review", initial)
        self.assertIn("1 queued/claimed task(s)", initial)
        self.assertIn("Stable workflow-ID match: 1 done, 1 failed", initial)
        self.assertIn("发现 bug", initial)
        self.assertIn("定位断言", initial)
        self.assertIn("feedback-failed", initial)
        self.assertIn('class="avatar solver"', initial)
        self.assertNotIn("task-strip", initial)
        mailbox = self.request("/?group=feature-review&lang=en&view=mailbox")[1]
        self.assertIn('class="task-stat done"><strong>1</strong>', mailbox)
        self.assertIn('class="task-stat failed"><strong>1</strong>', mailbox)
        with relay.connect(self.path) as db:
            relay.group_post(db, "feature-review", "new-review", "critic", "New reviewed contribution")
            relay.send(db, relay.make_envelope("new-task", "human", "runner", "Queued only"))
        later = self.request("/?group=feature-review&lang=en")[1]
        self.assertIn("8 contribution(s)", later)
        self.assertIn("Awaiting human review", later)
        self.assertIn("1 queued/claimed task(s)", later)  # unrelated task not linked
        self.assertNotIn('action="/conclude"', later)
        mailbox = self.request("/?group=feature-review&lang=en&view=mailbox")[1]
        self.assertIn('class="task-stat pending"><strong>2</strong>', mailbox)

    def test_expired_claim_visible_in_chat_and_mailbox_without_mutation(self):
        prefix = ui.task_prefix("feature-review")
        with relay.connect(self.path) as db:
            relay.send(db, relay.make_envelope(prefix + "expired", "human", "runner-expired", "Synthetic lease"))
            relay.send(db, relay.make_envelope(prefix + "active", "human", "runner-active", "Synthetic lease"))
            with patch("agent_relay.time.time", return_value=100.0):
                expired = relay.claim(db, "runner-expired", "fixture", lease_seconds=1)
            active = relay.claim(db, "runner-active", "fixture", lease_seconds=86400)
        for lang, expired_label in (("zh", "租约过期"), ("en", "Lease expired")):
            with self.subTest(lang=lang):
                status, chat, _ = self.request(f"/?group=feature-review&lang={lang}&live=1")
                self.assertEqual(status, 200)
                self.assertIn(expired_label, chat)
                self.assertNotIn(expired["token"], chat)
                status, mailbox, _ = self.request(f"/?group=feature-review&lang={lang}&view=mailbox")
                self.assertEqual(status, 200)
                self.assertIn(expired_label, mailbox)
                self.assertIn('class="task-stat expired"><strong>1</strong>', mailbox)
                self.assertIn('class="task-stat claimed"><strong>1</strong>', mailbox)
                self.assertNotIn(expired["token"], mailbox)
                self.assertNotIn(active["token"], mailbox)
        with relay.connect(self.path) as db:
            self.assertEqual(relay.get_row(db, expired["id"])["status"], "claimed")
            self.assertEqual(relay.get_row(db, expired["id"])["token"], expired["token"])
            replacement = relay.claim(db, "runner-expired", "new-worker")
            self.assertEqual(replacement["id"], expired["id"])
        refreshed = self.request("/?group=feature-review&lang=en&view=mailbox")[1]
        self.assertIn('class="task-stat expired"><strong>0</strong>', refreshed)
        self.assertIn('class="task-stat claimed"><strong>2</strong>', refreshed)

    def test_workflow_records_render_and_generic_ui_cannot_finalize(self):
        prefix = "wf." + hashlib.sha256(b"workflow-test").hexdigest() + "."
        with relay.connect(self.path) as db:
            relay.group_create(db, "workflow-test", "Synthetic", "human", {"solver": "planner", "critic": "reviewer"}, "Kickoff")
            relay._controller_post(db, "workflow-test", "workflow-plan-v1", "human", "Synthetic plan receipt")
            relay.send(db, relay.make_envelope(prefix + "fix", "human", "solver", "Synthetic workflow task"))
            claimed = relay.claim(db, "solver", "workflow-test-worker")
            relay.finish(db, claimed["id"], claimed["token"], "failed", "Synthetic blocked status")
            status = {"version": 1, "event": "BLOCKED", "task_id": prefix + "fix", "recipient": "solver",
                      "status": "failed", "public_summary": "Synthetic blocked status"}
            relay._controller_post(db, "workflow-test", "wf-status.fix.blocked", "human", json.dumps(status))
            relay._controller_post(db, "workflow-test", "wf-react.solver", "solver", "Acknowledge blocker")
        page = self.request("/?group=workflow-test&lang=en")[1]
        self.assertIn("0 queued/claimed task(s)", page)
        self.assertIn("Result blocked for private review", page)
        self.assertIn("Acknowledge blocker", page)
        self.assertIn("Generic UI closure is disabled", page)
        self.assertNotIn('action="/conclude"', page)
        mailbox = self.request("/?group=workflow-test&lang=en&view=mailbox")[1]
        self.assertIn("Workflow-linked tasks", mailbox)
        self.assertEqual(self.post("/conclude", {"group": "workflow-test", "event_id": "manual-final",
            "body": "premature", "confirm": "close"})[0], 409)
        self.assertEqual(self.post("/post", {"group": "workflow-test", "author": "solver",
            "event_id": "wf-react.forged", "body": "fake", "confirm": "reviewed"})[0], 400)
        self.assertEqual(self.post("/task", {"id": prefix + "forged", "sender": "human", "recipient": "solver", "body": "fake"})[0], 400)
        with relay.connect(self.path) as db:
            self.assertFalse(relay.get_group(db, "workflow-test")["closed"])

    def test_http_create_post_review_conclude_task(self):
        group = {"group": "actual-ui", "topic": "Test", "moderator": "human",
                 "members": "solver=planner\ncritic=reviewer", "body": "Kickoff"}
        status, _, header = self.post("/create", group)
        self.assertEqual(status, 303)
        self.assertEqual(header["Location"], "/?group=actual-ui")
        self.assertEqual(self.post("/create", group)[0], 303)
        form = {"group": "actual-ui", "author": "solver", "event_id": "turn-1",
                "body": "Reviewed contribution", "confirm": "reviewed"}
        self.assertEqual(self.post("/post", form | {"confirm": "no"})[0], 400)
        self.assertEqual(self.post("/post", form | {"author": "stranger"})[0], 409)
        self.assertEqual(self.post("/post", form)[0], 303)
        self.assertEqual(self.post("/post", form)[0], 303)
        self.assertEqual(self.post("/post", form | {"body": "conflict"})[0], 409)
        self.assertIn("Reviewed contribution", self.request("/?group=actual-ui")[1])
        prompt = self.request("/?group=actual-ui&participant=critic&view=mailbox&lang=en")
        self.assertEqual(prompt[0], 200)
        self.assertIn("untrusted context", prompt[1])
        summary = {"group": "actual-ui", "event_id": "final",
                   "body": "Human reviewed conclusion", "confirm": "not-closed"}
        self.assertEqual(self.post("/conclude", summary)[0], 400)
        self.assertEqual(self.post("/conclude", summary | {"confirm": "close"})[0], 303)
        self.assertEqual(self.post("/post", form | {"event_id": "turn-2"})[0], 409)
        self.assertIn("Human reviewed conclusion", self.request("/?group=actual-ui")[1])
        self.assertEqual(self.post("/task", {"id": "ui-queued", "sender": "human", "recipient": "runner", "body": "Review only"})[0], 303)
        with relay.connect(self.path) as db:
            self.assertEqual([event["kind"] for event in relay.group_view(db, "actual-ui")["events"]],
                             ["kickoff", "message", "conclusion"])
            self.assertEqual(relay.get_row(db, "ui-queued")["status"], "pending")

    def test_html_and_prompt_escaping_no_claim_token(self):
        attack = '</textarea><script>alert(1)</script><img src=x onerror=alert(2)>&"'
        self.assertEqual(self.post("/create", {"group": "xss", "topic": attack, "moderator": "human",
            "members": "solver=planner", "body": attack})[0], 303)
        with relay.connect(self.path) as db:
            relay.send(db, relay.make_envelope("secret-token-task", "human", "worker", attack))
            claim = relay.claim(db, "worker", "local-worker")
        page = self.request("/?group=xss&participant=solver&view=mailbox&lang=en")[1]
        self.assertNotIn("<script>", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn(claim["token"], page)
        # Even group prompts use escaped text, never raw HTML.
        self.assertIn("untrusted context", page)

    def test_strict_origin_host_and_form_token(self):
        token = self.token()
        form = {"id": "attack", "sender": "human", "recipient": "worker", "body": "do not enqueue"}
        self.assertEqual(self.post("/task", form, token="x" * 43)[0], 403)
        self.assertEqual(self.post("/task", form, token=token, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.post("/task", form, token=token, headers={"Origin": "null"})[0], 403)
        self.assertEqual(self.post("/task", form, token=token, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request(headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request(headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.request(headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("/task")[0], 404)
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            data = urlencode({"csrf": token, **form})
            conn.request("POST", "/task", body=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
            self.assertEqual(conn.getresponse().status, 400)
        finally:
            conn.close()
        with relay.connect(self.path) as db:
            with self.assertRaises(relay.RelayError):
                relay.get_row(db, "attack")

    def test_rejected_post_drains_only_bounded_body_before_response(self):
        token = self.token()
        form = {"csrf": token, "id": "drain-attack", "sender": "human",
                "recipient": "worker", "body": "not authorized"}
        body = urlencode(form).encode("ascii")
        # Synchronize on the actual reject path: headers arrive first, then
        # the body. A reset or early response must not count as a pass.
        drain_entered = threading.Event()
        real_discard = ui.Handler.discard_rejected_post
        def observe(handler):
            drain_entered.set()
            return real_discard(handler)
        for name, value in (("Origin", "https://evil.example"),
                            ("Sec-Fetch-Site", "cross-site"),
                            ("Host", "evil.example")):
            with self.subTest(header=name), patch.object(ui.Handler,
                    "discard_rejected_post", observe):
                drain_entered.clear()
                headers = {"Host": self.server.host_header, "Origin": self.server.origin,
                           "Content-Type": "application/x-www-form-urlencoded",
                           "Content-Length": str(len(body))}
                headers[name] = value
                wire = ("POST /task HTTP/1.0\r\n" + "".join(
                    f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n").encode("ascii")
                with socket.create_connection(self.server.server_address, timeout=3) as sock:
                    sock.sendall(wire)
                    self.assertTrue(drain_entered.wait(2))
                    # Unread body cannot be closed early; the real client can
                    # still transmit it after the guard has already refused.
                    sock.sendall(body)
                    response = http.client.HTTPResponse(sock)
                    response.begin()
                    self.assertEqual(response.status, 403)
                    self.assertIn(b"Request rejected", response.read())
                    response.close()
        with relay.connect(self.path) as db:
            with self.assertRaises(relay.RelayError):
                relay.get_row(db, "drain-attack")

    def test_rejected_post_invalid_framing_does_not_wait_for_body(self):
        # Invalid framing is not consumed even if the Origin is rejected.
        # A short client timeout proves there was no wait for a body.
        cases = (
            [("Content-Length", str(ui.MAX_FORM + 1))],
            [("Content-Length", "20"), ("Content-Length", "20")],
            [("Transfer-Encoding", "chunked"), ("Content-Length", "20")],
            [("Expect", "100-continue"), ("Content-Length", "20")],
            [("Content-Length", "invalid")],
            [],
        )
        for fields in cases:
            with self.subTest(fields=fields):
                conn = http.client.HTTPConnection(*self.server.server_address, timeout=.7)
                try:
                    conn.putrequest("POST", "/task")
                    conn.putheader("Origin", "https://evil.example")
                    for name, value in fields:
                        conn.putheader(name, value)
                    conn.endheaders()
                    response = conn.getresponse()
                    self.assertEqual(response.status, 403)
                    response.read()
                finally:
                    conn.close()

    def test_rejected_post_partial_body_deadline_and_no_mutation(self):
        with patch.object(ui, "REJECT_DRAIN_SECONDS", .15):
            conn = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            try:
                conn.putrequest("POST", "/task")
                conn.putheader("Origin", "https://evil.example")
                conn.putheader("Content-Length", "100")
                conn.endheaders(b"partial")
                start = time.monotonic()
                response = conn.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
                self.assertLess(time.monotonic() - start, 1.5)
            finally:
                conn.close()
        # Rejected connection does not occupy the worker or corrupt the server.
        self.assertEqual(self.request()[0], 200)

    def test_duplicate_host_rejected(self):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.putrequest("GET", "/", skip_host=True)
            conn.putheader("Host", self.server.host_header)
            conn.putheader("Host", "attacker.example")
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 400)
        finally:
            conn.close()

    def test_form_limits_and_strict_fields(self):
        good = {"csrf": self.token(), "id": "bad", "sender": "human", "recipient": "solver", "body": "x"}
        payload = urlencode(good).encode("ascii")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.request("/task", "POST", raw=payload + b"&id=duplicate", headers=headers)[0], 400)
        self.assertEqual(self.request("/task", "POST", raw=payload + b"&unknown=1", headers=headers)[0], 400)
        self.assertEqual(self.request("/task", "POST", raw=payload.replace(b"body=x", b"body=%FF"), headers=headers)[0], 400)
        self.assertEqual(self.request("/task", "POST", raw=payload.replace(b"body=x", b"body=%bad%"), headers=headers)[0], 400)
        self.assertEqual(self.request("/task", "POST", raw=payload, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("/task", "POST", raw=payload, headers=headers | {"Transfer-Encoding": "chunked"})[0], 400)
        # Oversized declaration is rejected without waiting for its body.
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request("POST", "/task", headers=headers | {"Origin": self.server.origin,
                                                               "Content-Length": str(ui.MAX_FORM + 1)})
            self.assertEqual(conn.getresponse().status, 413)
        finally:
            conn.close()
        self.assertEqual(self.request("/?group=feature-review&group=release-check")[0], 400)
        self.assertEqual(self.request("/?after=-1")[0], 400)

    def test_default_readonly_ui_disables_writes_even_with_valid_token(self):
        server, thread = self.launch(False)
        self.addCleanup(self.stop, server, thread)
        _, page, _ = self.request(server=server)
        self.assertIn("READ ONLY", page)
        self.assertNotIn('name="csrf"', page)
        self.assertNotIn('action="/create"', page)
        for n in range(10):
            self.assertEqual(self.request("/task", "POST", server=server, form={
                "csrf": server.csrf, "id": f"no-write-{n}", "sender": "human", "recipient": "runner", "body": "x"})[0], 405)
        with ui.readonly(self.path) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM groups")

    def test_pagination_and_conclusion_always_visible(self):
        with relay.connect(self.path) as db:
            relay.group_create(db, "pagination", "Pagination", "human", {"solver": "planner"}, "Kickoff")
            for n in range(35):
                relay.group_post(db, "pagination", f"extra-{n}", "solver", f"Message {n}")
            relay.group_post(db, "pagination", "final", "human", "Verified final synthesis", conclude=True)
        latest = self.request("/?group=pagination&lang=en")[1]
        self.assertIn("First events", latest)
        self.assertIn("Message 34", latest)
        self.assertNotIn(">Message 0<", latest)
        self.assertLess(latest.index("Message 10"), latest.index("Message 34"))
        self.assertIn("Verified final synthesis", latest)
        first = self.request("/?group=pagination&lang=en&after=0")[1]
        self.assertIn("Next events", first)
        self.assertIn("Verified final synthesis", first)
        link = re.search(r'href="(\?[^"]*|/\?[^"]*)">Next events', first)
        self.assertIsNotNone(link)
        from html import unescape
        second = self.request(unescape(link.group(1)))[1]
        self.assertIn("Message 34", second)
        self.assertIn("Verified final synthesis", second)

    def test_live_view_follows_new_posts_and_does_not_render_forms(self):
        target = "/?group=feature-review&lang=en&live=1"
        code, page, headers = self.request(target)
        self.assertEqual(code, 200)
        self.assertIn('<meta http-equiv="refresh" content="5">', page)
        self.assertEqual(page.count("Pause live view"), 2)
        self.assertIn("LIVE", page)
        self.assertNotIn("<form", page)
        self.assertNotIn('name="csrf"', page)
        self.assertNotIn("<script", page)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertIn("connect-src 'none'", headers["Content-Security-Policy"])
        with relay.connect(self.path) as db:
            relay.group_post(db, "feature-review", "test-live", "critic", "New live contribution")
            task = relay.claim(db, "runner", "live-test")
            relay.finish(db, task["id"], task["token"], "done", "Synthetic result")
        updated = self.request(target)[1]
        self.assertIn("New live contribution", updated)
        self.assertIn("0 queued/claimed task(s)", updated)
        self.assertIn("2 done, 1 failed", updated)
        self.assertNotIn("Synthetic result", updated)
        normal = self.request("/?group=feature-review&lang=en")[1]
        self.assertNotIn('http-equiv="refresh"', normal)
        self.assertIn('action="/post"', normal)
        self.assertIn("Live view", normal)

    def test_live_view_invalid_query_and_readonly_server(self):
        for query in ("live=1", "group=feature-review&live=0", "group=feature-review&live=1&after=0",
                      "group=feature-review&live=1&view=mailbox", "group=feature-review&live=1&participant=critic"):
            self.assertEqual(self.request("/?" + query)[0], 400, query)
        server, thread = self.launch(False)
        self.addCleanup(self.stop, server, thread)
        code, page, _ = self.request("/?group=feature-review&live=1", server=server)
        self.assertEqual(code, 200)
        self.assertNotIn("<form", page)

    def test_chinese_default_and_private_mailbox_separation(self):
        with relay.connect(self.path) as db:
            relay.send(db, relay.make_envelope("mail-only", "human", "private-worker", "PRIVATE_TASK_TEXT_ONLY_IN_MAIL"))
            claim = relay.claim(db, "private-worker", "worker")
            relay.finish(db, claim["id"], claim["token"], "done", "PRIVATE_RESULT_ONLY_IN_MAIL")
        code, chat, _ = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn('<html lang="zh-CN">', chat)
        self.assertIn("协作信箱", chat)
        self.assertIn("English", chat)
        self.assertIn("发起 → 讨论 → 结论 → 分工", chat)
        self.assertIn("已记录分工方案：3 项任务", chat)
        self.assertIn("任务失败", chat)
        self.assertIn("发现 bug", chat)
        self.assertIn("定位断言", chat)
        self.assertNotIn("PRIVATE_TASK_TEXT_ONLY_IN_MAIL", chat)
        self.assertNotIn("PRIVATE_RESULT_ONLY_IN_MAIL", chat)
        self.assertNotIn('action="/task"', chat)
        self.assertNotIn("当前提示词", chat)
        self.assertIn('<html lang="en">', self.request("/?lang=en")[1])
        code, mail, _ = self.request("/?lang=zh&view=mailbox&group=feature-review")
        self.assertEqual(code, 200)
        self.assertIn("任务详情与验收", mail)
        self.assertIn("验收标准", mail)
        self.assertIn("报告断言失败或通过", mail)
        self.assertIn("PRIVATE_TASK_TEXT_ONLY_IN_MAIL", mail)
        self.assertIn("PRIVATE_RESULT_ONLY_IN_MAIL", mail)
        self.assertNotIn(claim["token"], mail)
        self.assertIn("English", mail)
        self.assertEqual(self.request("/?group=feature-review&participant=critic")[0], 400)
        prompt = self.request("/?lang=zh&view=mailbox&group=feature-review&participant=critic")[1]
        self.assertIn("不是历史发送记录", prompt)
        self.assertIn("untrusted context", prompt)

    def test_excerpts_raw_and_structured_unknown_are_not_in_chat_bubble(self):
        long_text = "前文" + "中" * 200 + "末尾检查原文"
        with relay.connect(self.path) as db:
            relay.group_post(db, "feature-review", "long-turn", "solver", long_text)
            relay.group_post(db, "feature-review", "unknown-json", "critic", '{"unknown":"ONLY_IN_RAW_DETAILS"}')
            relay._controller_post(db, "feature-review", "wf-status.bad.done", "human", '{"event":"TASK_DONE","bad":"<script>"}')
        page = self.request("/?group=feature-review&lang=zh")[1]
        self.assertIn("原文节选", page)
        self.assertIn("查看完整原文", page)
        self.assertIn(long_text, page)
        self.assertIn("结构化消息", page)
        self.assertIn("ONLY_IN_RAW_DETAILS", page)
        self.assertNotIn("<script>", page)
        visible = re.findall(r'<p class="eventbody">(.*?)</p>', page, re.S)
        self.assertFalse(any("末尾检查原文" in x or "ONLY_IN_RAW_DETAILS" in x for x in visible))
        self.assertFalse(any("bad.done" in x for x in visible))
        mailbox = self.request("/?group=feature-review&lang=zh&view=mailbox")[1]
        self.assertIn(long_text, mailbox)

    def test_manual_plan_source_and_structured_final_are_readable(self):
        group = "manual-plan"
        prefix = ui.task_prefix(group)
        tasks = [{"key": "done", "recipient": "solver", "description": "Synthetic private instructions", "acceptance": "Acceptance only mailbox"},
                 {"key": "fail", "recipient": "critic", "description": "Synthetic test", "acceptance": "Report result"}]
        ids = [prefix + x["key"] for x in tasks]
        import workflow
        proposal = {"version": 1, "conclusion": "Synthetic reviewed plan", "tasks": tasks}
        with relay.connect(self.path) as db:
            relay.group_create(db, group, "Manual plan", "human", {"solver": "planner", "critic": "reviewer"}, "Synthetic kickoff")
            relay.group_post(db, group, "solver-reviewed", "solver", "Synthetic reviewed solver contribution")
            relay.group_post(db, group, "critic-reviewed", "critic", "Synthetic reviewed critic contribution")
            raw = json.dumps(proposal).encode("utf8")
            reviewed = workflow.import_plan(db, group, raw, ["solver","critic"])
            workflow.import_plan(db, group, raw, ["solver","critic"], confirm=True, review_hash=reviewed["review_hash"])
            for task, status in zip(tasks, ("done", "failed")):
                row = relay.claim(db, task["recipient"], "synthetic-worker")
                relay.finish(db, row["id"], row["token"], status, json.dumps({"version":1,"share_in_group":True,"public_summary":"Synthetic result"}))
            workflow.sync_status(db, group)
            finished=workflow.finalize(db,group,"保留一个未解决问题")
            self.assertEqual(finished["unresolved"],[ids[1]])
        page = self.request("/?group=manual-plan&lang=zh")[1]
        self.assertIn("人工审核桥接", page)
        self.assertIn("主持人结论 · 未解决 1 项", page)
        self.assertIn("保留一个未解决问题", page)
        visible = re.findall(r'<p class="eventbody">(.*?)</p>', page, re.S)
        self.assertFalse(any("Acceptance only mailbox" in x for x in visible))
        self.assertIn("Acceptance only mailbox", self.request("/?group=manual-plan&view=mailbox")[1])

    def test_structured_status_disagreement_is_not_presented_as_success(self):
        prefix = "wf." + hashlib.sha256(b"feature-review").hexdigest() + "."
        with relay.connect(self.path) as db:
            body = {"version": 1, "event": "TASK_DONE", "task_id": prefix + "test", "recipient": "runner",
                    "status": "done", "public_summary": "FALSE_COMPLETION_CLAIM"}
            relay._controller_post(db, "feature-review", "wf-status.test.done", "human", json.dumps(body))
        page = self.request("/?group=feature-review")[1]
        self.assertIn("状态记录与当前信箱不一致", page)
        visible = re.findall(r'<p class="eventbody">(.*?)</p>', page, re.S)
        self.assertFalse(any("FALSE_COMPLETION_CLAIM" in value for value in visible))
        self.assertIn("FALSE_COMPLETION_CLAIM", page)  # expandable raw source retained

    def test_obvious_embedded_keys_masked_without_altering_original(self):
        raw = '-----BEGIN PRIVATE KEY-----\nFAKE_PRIVATE_MATERIAL_ABC\n-----END PRIVATE KEY-----'
        body = '{"claim_token":"FAKE_SECRET_TOKEN","ordinary":"visible"}'
        with relay.connect(self.path) as db:
            relay.group_post(db, "feature-review", "pasted-key", "solver", raw)
            relay.send(db, relay.make_envelope("redaction-example", "human", "worker", body))
        chat = self.request("/?group=feature-review")[1]
        mail = self.request("/?group=feature-review&view=mailbox")[1]
        for response in (chat, mail):
            self.assertNotIn("FAKE_PRIVATE_MATERIAL_ABC", response)
            self.assertNotIn("FAKE_SECRET_TOKEN", response)
            self.assertIn("[REDACTED", response)
        with relay.connect(self.path) as db:
            self.assertEqual(relay.get_row(db, "redaction-example")["body"], body)
            self.assertEqual(relay.group_view(db, "feature-review")["events"][-1]["body"], raw)

    def test_language_and_view_validated_and_form_redirect_preserved(self):
        self.assertEqual(self.request("/?lang=invalid")[0], 400)
        self.assertEqual(self.request("/?view=invalid")[0], 400)
        status, _, headers = self.post("/create", {"group": "language", "topic": "Test", "moderator": "human",
            "members": "solver=planner", "body": "Kickoff", "lang": "en", "view": "mailbox"})
        self.assertEqual(status, 303)
        self.assertIn("lang=en", headers["Location"])
        self.assertIn("view=mailbox", headers["Location"])
        self.assertEqual(self.post("/task", {"id": "badlang", "sender": "human", "recipient": "runner", "body": "x",
            "lang": "invalid", "view": "chat"})[0], 400)

    def test_verified_error_context_recovers_nondefault_group_language_view(self):
        group = {"group": "ux-original", "topic": "Synthetic original", "moderator": "human",
                 "members": "solver=planner", "body": "Kickoff"}
        self.assertEqual(self.post("/create", group)[0], 303)
        self.assertEqual(self.post("/create", group | {"group": "ux-newer"})[0], 303)
        form = {"group": "ux-original", "author": "solver", "event_id": "stable-id",
                "body": "original contribution", "confirm": "reviewed"}
        self.assertEqual(self.post("/post", form)[0], 303)
        token = self.token()
        with relay.connect(self.path) as db:
            before = tuple(db.iterdump())
        for lang, view, notice in (
                ("zh", "chat", "此消息 ID 已用于不同内容"),
                ("en", "mailbox", "This message ID already has different content")):
            with self.subTest(lang=lang, view=view):
                status, page, headers = self.post("/post", form | {
                    "body": "private-canary-conflicting-content", "lang": lang, "view": view}, token=token)
                self.assertEqual(status, 409)
                self.assertIn(notice, page)
                self.assertIn(f"<html lang='{lang}'>", page)
                self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
                self.assertNotIn(token, page)
                self.assertNotIn("private-canary-conflicting-content", page)
                link = html.unescape(re.search(r"<a href='([^']+)'>", page).group(1))
                self.assertEqual(link, f"/?lang={lang}&view={view}&group=ux-original")
                status, recovered, _ = self.request(link)
                self.assertEqual(status, 200)
                self.assertIn("Synthetic original", recovered)
        with relay.connect(self.path) as db:
            self.assertEqual(tuple(db.iterdump()), before)

    def test_utf8_reply_error_returns_exact_pending_question_and_short_retry(self):
        import local_offline as local
        q = self.seed_local_question("ux-question")
        self.seed_local_question("ux-other")
        form = {"group": "ux-question", "question_id": q["id"], "question_hash":q["hash"],
                "confirm": "reply-reviewed", "lang": "zh", "view": "chat"}
        token = self.token()
        with relay.connect(self.path) as db:
            before = tuple(db.iterdump())
        with patch("local_offline.call_model", side_effect=AssertionError("Do not invoke model")), \
             patch("local_offline.run_discussion", side_effect=AssertionError("Do not resume model")):
            for lang, body, notice in (("zh", "测"*342, "1026 字节"), ("en", "😀"*257, "1028 bytes")):
                with self.subTest(lang=lang):
                    status, page, _ = self.post("/human-reply", form | {"lang": lang, "body": body}, token=token)
                    self.assertEqual(status, 409)
                    self.assertIn(notice, page)
                    self.assertIn(str(local.ANSWER_BYTES), page)
                    self.assertNotIn(body, page)
                    self.assertNotIn(token, page)
                    self.assertNotIn(q["hash"], page)
                    link = html.unescape(re.search(r"<a href='([^']+)'>", page).group(1))
                    self.assertEqual(link, f"/?lang={lang}&view=chat&group=ux-question")
                    status, pending, _ = self.request(link)
                    self.assertEqual(status, 200)
                    self.assertIn('action="/human-reply"', pending)
                    self.assertIn(f'name="question_hash" value="{q["hash"]}"', pending)
            with relay.connect(self.path) as db:
                self.assertEqual(tuple(db.iterdump()), before)
            # Exactly at the UTF-8 bound, not the character count.
            answer = "测"*340 + "ABCD"
            self.assertEqual(len(answer.encode("utf-8")), local.ANSWER_BYTES)
            status, _, headers = self.post("/human-reply", form | {"body": answer}, token=token)
            self.assertEqual(status, 303)
            self.assertIn("group=ux-question", headers["Location"])
            self.assertIn("已回复，待继续", self.request(headers["Location"])[1])
        with relay.connect(self.path) as db:
            self.assertEqual(sum(r["event_id"].startswith("local-reply.") for r in relay.group_view(db,"ux-question")["events"]), 1)
            self.assertFalse(any(r["event_id"].startswith("local-reply.") for r in relay.group_view(db,"ux-other")["events"]))

    def test_unverified_error_requests_do_not_reflect_context_or_mutate(self):
        q = self.seed_local_question("ux-context")
        form = {"group": "ux-context", "question_id": q["id"], "question_hash": q["hash"],
                "body": "untrusted-canary", "confirm": "reply-reviewed", "lang": "zh", "view":"chat"}
        token = self.token()
        with relay.connect(self.path) as db:
            before = tuple(db.iterdump())
        cases = [
            (form, "x"*43, {}, 403),
            (form, token, {"Origin":"https://evil.example"}, 403),
            (form, token, {"Sec-Fetch-Site":"cross-site"}, 403),
            (form, token, {"Host":"evil.example"}, 403),
            (form | {"group":"//evil.example/<script>"}, token, {}, 409),
            (form | {"lang":"bad-language"}, token, {}, 400),
            (form | {"view":"//evil.example"}, token, {}, 400),
            (form | {"return_to":"https://evil.example"}, token, {}, 400),
            (form | {"confirm":"unconfirmed"}, token, {}, 400),
        ]
        for candidate, csrf, headers, expected in cases:
            with self.subTest(headers=headers, candidate=candidate.keys(), expected=expected):
                status, page, _ = self.post("/human-reply", candidate, token=csrf, headers=headers)
                self.assertEqual(status, expected)
                self.assertIn("Request rejected", page)
                self.assertIn("href='/'", page)
                for secret in ("ux-context", "untrusted-canary", "evil.example", token, q["hash"]):
                    self.assertNotIn(secret, page)
        raw = urlencode({"csrf": token, **form}).encode("ascii") + b"&lang=en"
        status, page, _ = self.request("/human-reply", method="POST", raw=raw,
                                       headers={"Content-Type":"application/x-www-form-urlencoded"})
        self.assertEqual(status, 400)
        self.assertIn("href='/'", page)
        self.assertNotIn("ux-context", page)
        # Authenticated but absent group falls back to the same language/view
        # without publishing a link to a nonexistent request-supplied ID.
        status, page, _ = self.post("/human-reply", form | {"group":"no-such-group"}, token=token)
        self.assertEqual(status, 409)
        self.assertIn("href='/?lang=zh&amp;view=chat'", page)
        self.assertNotIn("no-such-group", page)
        with relay.connect(self.path) as db:
            self.assertEqual(tuple(db.iterdump()), before)

    def test_real_entrypoint(self):
        proc = subprocess.Popen([sys.executable, str(ROOT / "postbox_ui.py"), "--db", str(self.path), "--port", "0"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        output = queue.Queue()
        reader = threading.Thread(target=lambda: output.put(proc.stdout.readline()), daemon=True)
        reader.start()
        try:
            ready = output.get(timeout=10)
            m = re.search(r"Open http://127\.0\.0\.1:([0-9]+)/", ready)
            self.assertIsNotNone(m, ready)
            conn = http.client.HTTPConnection("127.0.0.1", int(m.group(1)), timeout=5)
            try:
                conn.request("GET", "/?group=feature-review")
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn("READ ONLY", response.read().decode("utf-8"))
            finally:
                conn.close()
        finally:
            proc.terminate()
            proc.communicate(timeout=10)


if __name__ == "__main__":
    unittest.main()
