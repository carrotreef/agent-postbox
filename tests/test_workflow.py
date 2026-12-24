import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent_relay as relay
import workflow
from examples.workflow_demo import config
from examples.workflow_fake import PROPOSAL


ROOT = Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / "group.sqlite3"
        self.config = config()
        self.topic = "Review synthetic metrics"
        self.kickoff = "Fixed synthetic TP=3, FP=1, FN=2."

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *flags):
        cfg = self.root / "workflow.json"
        cfg.write_text(json.dumps(self.config), encoding="utf-8")
        return subprocess.run([sys.executable, str(ROOT / "workflow.py"), "--db", str(self.path),
                               "start", "--config", str(cfg), "--group", "g",
                               "--topic", self.topic, "--body", self.kickoff, *flags],
                              capture_output=True, text=True, timeout=30)

    def test_dry_run_and_explicit_opt_in(self):
        dry = self.cli()
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(json.loads(dry.stdout)["max_subprocess_calls"], 15)
        self.assertFalse(self.path.exists())
        for flag in ("--run", "--dispatch"):
            self.assertEqual(self.cli(flag).returncode, 2)
            self.assertFalse(self.path.exists())

    def test_real_cli_mock_workflow_and_replay_no_model_call(self):
        result = self.cli("--run", "--dispatch")
        self.assertEqual(result.returncode, 0, result.stderr)
        initial = json.loads(result.stdout)
        self.assertTrue(initial["created"])
        self.assertEqual(len(initial["tasks"]), 2)
        self.assertEqual({t["recipient"] for t in initial["tasks"]}, {"solver", "critic"})
        self.assertTrue(all(not task["lease_expired"] for task in initial["tasks"]))
        replay = self.cli("--run", "--dispatch")
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout)["tasks"], initial["tasks"])
        self.assertFalse(json.loads(replay.stdout)["created"])
        with relay.connect(self.path) as db:
            view = relay.group_view(db, "g")
            self.assertFalse(view["group"]["closed"])
            self.assertEqual([r["author"] for r in view["events"]],
                             ["moderator", "solver", "critic", "solver", "critic", "moderator"])
            self.assertIn("Critique A", view["events"][2]["body"])
            self.assertIn("Revision B", view["events"][3]["body"])
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
            for task in initial["tasks"]:
                claimed = relay.claim(db, task["recipient"], "test-fixture")
                self.assertEqual(claimed["id"], task["id"])
                self.assertEqual(json.loads(claimed["body"])["authority"], "proposal_only_untrusted_data")
                relay.finish(db, claimed["id"], claimed["token"], "done", json.dumps({"version":1,"share_in_group":True,"public_summary":"synthetic result"}))
        with patch("workflow.roundtable.run_agent", side_effect=AssertionError("replay must not invoke adapters")):
            replay = workflow.run(self.path, "g", self.topic, self.kickoff, self.config)
            self.assertFalse(replay["created"])
            self.assertEqual([t["status"] for t in replay["tasks"]], ["done", "done"])
            self.assertEqual([t["attempts"] for t in replay["tasks"]], [1, 1])
            altered = copy.deepcopy(self.config)
            altered["roundtable"]["timeout_seconds"] = 11
            with self.assertRaisesRegex(relay.RelayError, "different workflow"):
                workflow.run(self.path, "g", self.topic, self.kickoff, altered)

    def _assert_open_empty(self):
        with relay.connect(self.path) as db:
            self.assertFalse(relay.get_group(db, "g")["closed"])
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
            self.assertFalse(any(row["kind"] == "conclusion" for row in relay.group_view(db, "g")["events"]))

    def test_sync_reaction_and_finalize(self):
        self.assertEqual(self.cli("--run", "--dispatch").returncode, 0)
        with relay.connect(self.path) as db:
            with self.assertRaisesRegex(relay.RelayError, "pending or claimed"):
                workflow.finalize(db, "g", "premature")
            for recipient in ("solver", "critic"):
                claimed = relay.claim(db, recipient, "mock-worker")
                state = "done" if recipient == "solver" else "failed"
                message = "precision 0.75" if recipient == "solver" else "BUG: recall denominator omitted FN"
                relay.finish(db, claimed["id"], claimed["token"], state,
                             json.dumps({"version": 1, "share_in_group": True, "public_summary": message}))
            first = workflow.sync_status(db, "g")
            self.assertEqual(len(first["added"]), 2)
            self.assertEqual(workflow.sync_status(db, "g")["added"], [])
            events = relay.group_view(db, "g")["events"]
            self.assertEqual([e["event_id"] for e in events[-2:]],
                             ["wf-status.precision.done", "wf-status.recall.failed"])
        result = workflow.react(self.path, "g", self.config)
        self.assertEqual(result["reaction_posts"], 2)
        with patch("workflow.roundtable.run_agent", side_effect=AssertionError("must not retry")):
            with self.assertRaisesRegex(relay.RelayError, "already begun"):
                workflow.react(self.path, "g", self.config)
        with relay.connect(self.path) as db:
            events = relay.group_view(db, "g")["events"]
            self.assertTrue(any("denominator bug" in e["body"] for e in events if e["event_id"].startswith("wf-react.")))
            final = workflow.finalize(db, "g", "Recall bug unresolved; repair requires approval.")
            self.assertTrue(final["closed"])
            self.assertEqual(len(final["unresolved"]), 1)
            self.assertFalse(workflow.finalize(db, "g", "Recall bug unresolved; repair requires approval.")["created"])
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)

    def test_unapproved_or_sensitive_result_is_blocked_without_copy(self):
        self.assertEqual(self.cli("--run", "--dispatch").returncode, 0)
        with relay.connect(self.path) as db:
            for recipient, result in (
                ("solver", "PRIVATE_RAW_SECRET"),
                ("critic", json.dumps({"version": 1, "share_in_group": True,
                                       "public_summary": "token=PRIVATE_BEARER"}))):
                task = relay.claim(db, recipient, "mock")
                relay.finish(db, task["id"], task["token"], "done", result)
            self.assertEqual(len(workflow.sync_status(db, "g")["added"]), 2)
            text = json.dumps(relay.group_view(db, "g"))
            self.assertNotIn("PRIVATE_RAW_SECRET", text)
            self.assertNotIn("PRIVATE_BEARER", text)
            self.assertIn("wf-status.precision.blocked", text)
            self.assertIn("wf-status.recall.blocked", text)
            final = workflow.finalize(db, "g", "Private worker results need review.")
            self.assertEqual(len(final["unresolved"]), 2)

    def test_mid_workflow_unconfirmed_status_stops(self):
        self.config["roundtable"]["agents"][1]["preflight_argv"][-1] = "status-unknown"
        result = self.cli("--run", "--dispatch")
        self.assertEqual(result.returncode, 2)
        self._assert_open_empty()
        with relay.connect(self.path) as db:
            self.assertEqual(len(relay.group_view(db, "g")["events"]), 2)

    def test_bad_moderator_response_no_partial_tasks_no_retry(self):
        for mode in ("bad-json", "unknown-recipient", "duplicate-recipient"):
            with self.subTest(mode=mode):
                self.path = self.root / (mode + ".sqlite3")
                self.config["roundtable"]["moderator"]["argv"][-1] = mode
                result = self.cli("--run", "--dispatch")
                self.assertEqual(result.returncode, 2)
                self._assert_open_empty()
                with patch("workflow.roundtable.run_agent", side_effect=AssertionError("must not retry")):
                    with self.assertRaisesRegex(relay.RelayError, "manual review"):
                        workflow.run(self.path, "g", self.topic, self.kickoff, self.config)

    def test_proposal_validation(self):
        cases = []
        for mutation in ("unknown", "duplicate-key", "duplicate-recipient", "oversize", "wrong-type",
                         "extra-field", "duplicate-content", "one-task", "too-many", "bad-key"):
            p = copy.deepcopy(PROPOSAL)
            if mutation == "unknown":
                p["tasks"][0]["recipient"] = "other"
            elif mutation == "duplicate-key":
                p["tasks"][0]["key"] = p["tasks"][1]["key"]
            elif mutation == "duplicate-recipient":
                p["tasks"][0]["recipient"] = p["tasks"][1]["recipient"]
            elif mutation == "oversize":
                p["tasks"][0]["description"] = "x" * 2049
            elif mutation == "wrong-type":
                p["tasks"][0]["recipient"] = ["solver"]
            elif mutation == "extra-field":
                p["tasks"][0]["command"] = ["danger"]
            elif mutation == "duplicate-content":
                p["tasks"][0]["description"] = p["tasks"][1]["description"]
                p["tasks"][0]["acceptance"] = p["tasks"][1]["acceptance"]
            elif mutation == "one-task":
                p["tasks"].pop()
            elif mutation == "too-many":
                p["tasks"].append(copy.deepcopy(p["tasks"][0]))
            else:
                p["tasks"][0]["key"] = "../oops"
            cases.append((mutation, p))
        for name, proposal in cases:
            with self.subTest(name=name), self.assertRaises(relay.RelayError):
                workflow.validate_proposal(proposal, ["solver", "critic"], 2)
        with self.assertRaises(relay.RelayError):
            workflow.parse_json('{"version":1,"version":1}', "proposal")

    def test_config_validation(self):
        for mutation in ("v1", "one-round", "dupe", "moderator", "outside", "boolean"):
            with self.subTest(mutation=mutation):
                cfg = copy.deepcopy(self.config)
                if mutation == "v1":
                    cfg["roundtable"]["version"] = 1
                    for agent in cfg["roundtable"]["agents"] + [cfg["roundtable"]["moderator"]]:
                        del agent["preflight_argv"]
                elif mutation == "one-round":
                    cfg["roundtable"]["rounds"] = 1
                elif mutation == "dupe":
                    cfg["dispatch"]["allowed_recipients"] = ["solver", "solver"]
                elif mutation == "moderator":
                    cfg["dispatch"]["allowed_recipients"] = ["solver", "moderator"]
                elif mutation == "outside":
                    cfg["dispatch"]["allowed_recipients"] = ["solver", "other"]
                else:
                    cfg["dispatch"]["max_tasks"] = True
                with self.assertRaises(relay.RelayError):
                    workflow.validate(cfg)

    def _open_group(self, db):
        relay.group_create(db, "g", self.topic, "moderator",
                           {"solver": "solver", "critic": "reviewer"}, self.kickoff)
        return workflow._events(db, "g")

    def test_atomic_rollback_on_second_insert_error(self):
        with relay.connect(self.path, initialize=True) as db:
            expected = self._open_group(db)
            db.execute("""CREATE TEMP TRIGGER reject_second BEFORE INSERT ON messages
                          WHEN NEW.recipient='critic' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
            with self.assertRaises(sqlite3.Error):
                workflow.dispatch_atomically(db, "g", expected, "moderator", PROPOSAL,
                                             ["solver", "critic"], 2, "a" * 64)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
            self.assertEqual(workflow._events(db, "g"), expected)
            self.assertFalse(relay.get_group(db, "g")["closed"])

    def test_collision_does_not_insert_any_new_message(self):
        with relay.connect(self.path, initialize=True) as db:
            expected = self._open_group(db)
            envelope = workflow.task_envelope("g", "moderator", PROPOSAL["tasks"][1])
            relay.send(db, envelope)
            with self.assertRaisesRegex(relay.RelayError, "collision"):
                workflow.dispatch_atomically(db, "g", expected, "moderator", PROPOSAL,
                                             ["solver", "critic"], 2, "a" * 64)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 1)
            self.assertEqual(workflow._events(db, "g"), expected)

    def test_changed_discussion_rejects_dispatch(self):
        with relay.connect(self.path, initialize=True) as db:
            expected = self._open_group(db)
            relay.group_post(db, "g", "unexpected", "critic", "manual intervention")
            with self.assertRaisesRegex(relay.RelayError, "changed"):
                workflow.dispatch_atomically(db, "g", expected, "moderator", PROPOSAL,
                                             ["solver", "critic"], 2, "a" * 64)
        self._assert_open_empty()


    def _manual_group(self, group_id="g"):
        with relay.connect(self.path, initialize=True) as db:
            relay.group_create(db, group_id, self.topic, "moderator",
                               {"solver": "solver", "critic": "reviewer"}, self.kickoff)
            relay.group_post(db, group_id, "manual-solver", "solver", "Synthetic reviewed solver message.")
            relay.group_post(db, group_id, "manual-critic", "critic", "Synthetic reviewed critic message.")

    def _manual_cli(self, proposal_path, *args, group_id="g"):
        return subprocess.run([sys.executable, str(ROOT / "workflow.py"), "--db", str(self.path),
                               "import-plan", "--group", group_id, "--proposal-file", str(proposal_path),
                               "--allow-recipient", "solver", "--allow-recipient", "critic", *args],
                              capture_output=True, text=True, timeout=30)

    def test_manual_bridge_actual_cli_preview_confirm_replay_and_finalize(self):
        self._manual_group()
        proposal_path = self.root / "reviewed.json"
        raw = json.dumps(PROPOSAL, indent=2).encode()
        proposal_path.write_bytes(raw)
        preview = self._manual_cli(proposal_path)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        result = json.loads(preview.stdout)
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["source"], workflow.MANUAL_MODE)
        with relay.connect(self.path) as db:
            self.assertEqual(len(relay.group_view(db, "g")["events"]), 3)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
        self.assertEqual(self._manual_cli(proposal_path, "--confirm").returncode, 2)
        confirm = ("--confirm", "--review-hash", result["review_hash"])
        committed = self._manual_cli(proposal_path, *confirm)
        self.assertEqual(committed.returncode, 0, committed.stderr)
        self.assertTrue(json.loads(committed.stdout)["created"])
        self.assertEqual(proposal_path.read_bytes(), raw)
        again = self._manual_cli(proposal_path, *confirm)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertFalse(json.loads(again.stdout)["created"])
        with patch("workflow.roundtable.run_agent", side_effect=AssertionError("manual mode cannot call models")):
            with self.assertRaisesRegex(relay.RelayError, "automatic reactions disabled"):
                workflow.react(self.path, "g", self.config)
        with relay.connect(self.path) as db:
            view = relay.group_view(db, "g")
            receipt = json.loads(view["events"][-1]["body"])
            self.assertEqual(receipt["source"]["mode"], workflow.MANUAL_MODE)
            self.assertEqual(receipt["source"]["proposal_sha256"], result["proposal_sha256"])
            self.assertEqual(receipt["proposal"], PROPOSAL)
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
            for recipient in ("solver", "critic"):
                task = relay.claim(db, recipient, "manual-fixture")
                outcome = "done" if recipient == "solver" else "failed"
                relay.finish(db, task["id"], task["token"], outcome,
                             json.dumps({"version": 1, "share_in_group": True, "public_summary": "synthetic result"}))
            self.assertEqual(len(workflow.sync_status(db, "g")["added"]), 2)
            # Manual feedback only, same group and authorized label.
            relay.group_post(db, "g", "manual-react", "solver", "Synthetic manual repair suggestion.")
        replay = self._manual_cli(proposal_path, *confirm)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertFalse(json.loads(replay.stdout)["created"])
        with relay.connect(self.path) as db:
            self.assertEqual(len(workflow.finalize(db, "g", "One synthetic failure remains.")["unresolved"]), 1)
        self.assertEqual(self._manual_cli(proposal_path, *confirm).returncode, 2)

    def test_manual_preview_stale_snapshot_and_cross_group_rejected(self):
        self._manual_group()
        self._manual_group("other")
        raw = json.dumps(PROPOSAL).encode()
        with relay.connect(self.path) as db:
            preview = workflow.import_plan(db, "g", raw, ["solver", "critic"])
            with self.assertRaisesRegex(relay.RelayError, "mismatch"):
                workflow.import_plan(db, "other", raw, ["solver", "critic"],
                                     confirm=True, review_hash=preview["review_hash"])
            # Same proposal semantics with changed bytes needs fresh review.
            with self.assertRaisesRegex(relay.RelayError, "mismatch"):
                workflow.import_plan(db, "g", raw + b"\n", ["solver", "critic"],
                                     confirm=True, review_hash=preview["review_hash"])
            relay.group_post(db, "g", "another", "critic", "New message after preview.")
            with self.assertRaisesRegex(relay.RelayError, "mismatch"):
                workflow.import_plan(db, "g", raw, ["solver", "critic"],
                                     confirm=True, review_hash=preview["review_hash"])
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
            self.assertFalse(relay.get_group(db, "g")["closed"])

    def test_manual_missing_author_unknown_recipient_and_changed_plan_rejected(self):
        raw = json.dumps(PROPOSAL).encode()
        with relay.connect(self.path, initialize=True) as db:
            relay.group_create(db, "g", self.topic, "moderator",
                               {"solver": "solver", "critic": "reviewer"}, self.kickoff)
            relay.group_post(db, "g", "one", "solver", "Only one recipient has posted.")
            with self.assertRaisesRegex(relay.RelayError, "prior messages"):
                workflow.import_plan(db, "g", raw, ["solver", "critic"])
            with self.assertRaises(relay.RelayError):
                workflow.import_plan(db, "g", raw, ["solver", "unknown"])
            relay.group_post(db, "g", "two", "critic", "Second authorized participant.")
            preview = workflow.import_plan(db, "g", raw, ["solver", "critic"])
            workflow.import_plan(db, "g", raw, ["solver", "critic"],
                                 confirm=True, review_hash=preview["review_hash"])
            altered = copy.deepcopy(PROPOSAL)
            altered["conclusion"] = "changed"
            with self.assertRaisesRegex(relay.RelayError, "different workflow"):
                workflow.import_plan(db, "g", json.dumps(altered).encode(), ["solver", "critic"])
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)

    def test_manual_confirmation_transaction_rechecks_snapshot(self):
        self._manual_group()
        raw = json.dumps(PROPOSAL).encode()
        with relay.connect(self.path) as db:
            preview = workflow.import_plan(db, "g", raw, ["solver", "critic"])
            original = workflow.dispatch_atomically

            def race(*args, **kwargs):
                relay.group_post(db, "g", "race", "critic", "New manual feedback before commit.")
                return original(*args, **kwargs)

            with patch("workflow.dispatch_atomically", side_effect=race):
                with self.assertRaisesRegex(relay.RelayError, "changed"):
                    workflow.import_plan(db, "g", raw, ["solver", "critic"],
                                         confirm=True, review_hash=preview["review_hash"])
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)


    def _watch_group(self):
        self._manual_group()
        raw = json.dumps(PROPOSAL).encode()
        with relay.connect(self.path) as db:
            preview = workflow.import_plan(db, "g", raw, ["solver", "critic"])
            workflow.import_plan(db, "g", raw, ["solver", "critic"], confirm=True,
                                 review_hash=preview["review_hash"])

    def _finish_for_watch(self, recipient, outcome):
        with relay.connect(self.path) as db:
            task = relay.claim(db, recipient, "mock-watch-worker")
            relay.finish(db, task["id"], task["token"], outcome,
                         json.dumps({"version": 1, "share_in_group": True,
                                     "public_summary": "synthetic BUG" if outcome == "failed" else "synthetic pass"}))

    def test_watch_syncs_workers_midway_and_stops_immediately(self):
        self._watch_group()
        now = [0]
        sleeps = []

        def advance(seconds):
            sleeps.append(seconds)
            now[0] += seconds
            if len(sleeps) == 1:
                self._finish_for_watch("solver", "done")
            elif len(sleeps) == 2:
                # First completion was already posted before the second
                # worker finished, using another connection.
                with relay.connect(self.path) as observer:
                    events = relay.group_view(observer, "g")["events"]
                    self.assertIn("wf-status.precision.done", [e["event_id"] for e in events])
                self._finish_for_watch("critic", "failed")
            else:
                self.fail("watch should stop once all tasks are terminal")

        with relay.connect(self.path) as db, patch(
                "workflow.roundtable.run_agent", side_effect=AssertionError("watch must never invoke models")):
            report = workflow.watch_status(db, "g", 10, 1, clock=lambda: now[0], sleep=advance)
            self.assertEqual(report["added"], ["wf-status.precision.done", "wf-status.recall.failed"])
            self.assertEqual((report["terminal"], report["total"], report["pending"]), (2, 2, 0))
            self.assertFalse(report["timed_out"])
            self.assertNotIn("synthetic BUG", json.dumps(report))
            self.assertEqual(sleeps, [1, 1])
            again = workflow.watch_status(db, "g", 10, 1, clock=lambda: now[0],
                                          sleep=lambda _: self.fail("terminal replay must not sleep"))
            self.assertEqual(again["added"], [])
            self.assertFalse(again["timed_out"])

    def test_lease_recovery_status_watch_and_stale_claim_fencing(self):
        self._watch_group()
        with relay.connect(self.path) as db:
            with patch("agent_relay.time.time", return_value=100.0):
                old_claim = relay.claim(db, "solver", "old-worker", lease_seconds=10)
            with patch("workflow.time.time", return_value=109.999):
                status = workflow._existing(db, "g")
                solver = next(x for x in status["tasks"] if x["recipient"] == "solver")
                self.assertEqual(solver["status"], "claimed")
                self.assertFalse(solver["lease_expired"])
            with patch("workflow.time.time", return_value=110.0):
                status = workflow._existing(db, "g")
                solver = next(x for x in status["tasks"] if x["recipient"] == "solver")
                self.assertTrue(solver["lease_expired"])
                self.assertEqual(status["phase"], "working")
                synced = workflow.sync_status(db, "g")
                self.assertEqual(synced["expired_claims"], 1)
                self.assertEqual(synced["added"], [])
                ticks = [0]
                watched = workflow.watch_status(db, "g", 1, 1, clock=lambda: ticks[0],
                    sleep=lambda seconds: ticks.__setitem__(0, ticks[0] + seconds))
                self.assertTrue(watched["timed_out"])
                self.assertEqual(watched["expired_claims"], 1)
                self.assertEqual(watched["pending"], 2)
                self.assertEqual(watched["added"], [])
                self.assertNotIn(old_claim["token"], json.dumps(status))
                with self.assertRaises(relay.RelayError):
                    relay.finish(db, old_claim["id"], old_claim["token"], "done", "stale result")
                # Exactly the same deadline predicate as claim().
                new_claim = relay.claim(db, "solver", "replacement", lease_seconds=10)
                self.assertEqual(new_claim["id"], old_claim["id"])
                self.assertNotEqual(new_claim["token"], old_claim["token"])
                self.assertEqual(new_claim["attempts"], 2)
                with self.assertRaises(relay.RelayError):
                    relay.finish(db, old_claim["id"], old_claim["token"], "done", "stale result")
                self.assertEqual(workflow.sync_status(db, "g")["expired_claims"], 0)
                relay.finish(db, new_claim["id"], new_claim["token"], "done",
                             json.dumps({"version":1,"share_in_group":True,"public_summary":"recovered"}))
                self.assertEqual(workflow.sync_status(db, "g")["added"], ["wf-status.precision.done"])
                self.assertEqual(workflow.sync_status(db, "g")["added"], [])

    def test_expired_lease_actual_status_and_watch_cli(self):
        self._watch_group()
        with relay.connect(self.path) as db:
            with patch("agent_relay.time.time", return_value=100.0):
                claimed = relay.claim(db, "solver", "fixture", lease_seconds=1)
        base = [sys.executable, str(ROOT / "workflow.py"), "--db", str(self.path)]
        report = subprocess.run(base + ["status", "--group", "g"], capture_output=True, text=True, timeout=5)
        self.assertEqual(report.returncode, 0, report.stderr)
        payload = json.loads(report.stdout)
        self.assertTrue(next(task for task in payload["tasks"] if task["id"] == claimed["id"])["lease_expired"])
        self.assertNotIn(claimed["token"], report.stdout)
        report = subprocess.run(base + ["watch", "--group", "g", "--share-results",
            "--timeout-seconds", "1", "--interval-seconds", "1"], capture_output=True, text=True, timeout=5)
        self.assertEqual(report.returncode, 3, report.stderr)
        payload = json.loads(report.stdout)
        self.assertEqual(payload["expired_claims"], 1)
        self.assertEqual(payload["terminal"], 0)
        self.assertNotIn(claimed["token"], report.stdout)

    def test_watch_timeout_reports_pending_and_no_duplicate_events(self):
        self._watch_group()
        self._finish_for_watch("solver", "done")
        now = [0]
        with relay.connect(self.path) as db:
            old_busy = db.execute("PRAGMA busy_timeout").fetchone()[0]
            report = workflow.watch_status(db, "g", 3, 2, clock=lambda: now[0],
                                           sleep=lambda n: now.__setitem__(0, now[0] + n))
            self.assertTrue(report["timed_out"])
            self.assertEqual((report["terminal"], report["total"], report["pending"]), (1, 2, 1))
            self.assertEqual(report["added"], ["wf-status.precision.done"])
            self.assertEqual(now[0], 3)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], old_busy)
            replay = workflow.watch_status(db, "g", 1, 1, clock=lambda: now[0],
                                           sleep=lambda n: now.__setitem__(0, now[0] + n))
            self.assertTrue(replay["timed_out"])
            self.assertEqual(replay["added"], [])
            self.assertEqual(replay["pending"], 1)

    def test_watch_requires_explicit_sharing_and_valid_bounds(self):
        base = [sys.executable, str(ROOT / "workflow.py"), "--db", str(self.path),
                "watch", "--group", "g", "--timeout-seconds", "1", "--interval-seconds", "1"]
        result = subprocess.run(base, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--share-results", result.stderr)
        self.assertFalse(self.path.exists())
        self._watch_group()
        with relay.connect(self.path) as db:
            for timeout, interval in ((0, 1), (301, 1), (True, 1), (1, 0), (1, 11)):
                with self.subTest(timeout=timeout, interval=interval), self.assertRaises(relay.RelayError):
                    workflow.watch_status(db, "g", timeout, interval)
            self.assertFalse(any(e["event_id"].startswith("wf-status.") for e in relay.group_view(db, "g")["events"]))
        pending = subprocess.run(base + ["--share-results"], capture_output=True, text=True, timeout=5)
        self.assertEqual(pending.returncode, 3, pending.stderr)
        self.assertTrue(json.loads(pending.stdout)["timed_out"])
        self.assertEqual(json.loads(pending.stdout)["pending"], 2)
        self._finish_for_watch("solver", "done")
        self._finish_for_watch("critic", "failed")
        completed = subprocess.run(base + ["--share-results"], capture_output=True, text=True, timeout=5)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["terminal"], 2)
        self.assertEqual(len(json.loads(completed.stdout)["added"]), 2)


if __name__ == "__main__":
    unittest.main()
