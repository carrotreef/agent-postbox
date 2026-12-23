import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_relay as relay
import roundtable

ROOT = Path(__file__).resolve().parents[1]
FAKE = str(ROOT / "examples" / "fake_agent.py")


def command(mode, inline=False):
    return [sys.executable, FAKE, mode] + (["{prompt}"] if inline else [])


def config():
    return {
        "version": 2, "rounds": 2, "timeout_seconds": 5,
        "agents": [
            {"name": "solver", "role": "solver", "argv": command("solver"), "preflight_argv": command("status")},
            {"name": "critic", "role": "reviewer", "argv": command("critic", True), "preflight_argv": command("status")},
        ],
        "moderator": {"name": "moderator", "argv": command("moderator"), "preflight_argv": command("status")},
    }


class RoundtableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.db = self.path / "roundtable.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, data, run=False):
        cfg = self.path / "config.json"
        cfg.write_text(json.dumps(data), encoding="utf-8")
        args = [sys.executable, str(ROOT / "roundtable.py"), "--config", str(cfg),
                "--db", str(self.db), "--group", "group", "--topic", "test", "--body", "Review synthetic metrics"]
        return subprocess.run(args + (["--run"] if run else []), capture_output=True, text=True, timeout=20)

    def test_default_dry_run(self):
        response = self.cli(config())
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(json.loads(response.stdout)["max_calls"], 5)
        self.assertEqual(json.loads(response.stdout)["max_subprocess_calls"], 15)
        self.assertTrue(json.loads(response.stdout)["status_adapters_configured"])
        self.assertFalse(self.db.exists())

    def test_end_to_end(self):
        response = self.cli(config(), run=True)
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(json.loads(response.stdout)["calls"], 5)
        with relay.connect(self.db) as db:
            events = relay.group_view(db, "group")["events"]
            self.assertEqual([e["author"] for e in events],
                             ["moderator", "solver", "critic", "solver", "critic", "moderator"])
            self.assertEqual(events[-1]["kind"], "conclusion")
        again = self.cli(config(), run=True)
        self.assertEqual(again.returncode, 2, again.stderr)

    def test_failure_no_false_conclusion(self):
        data = config()
        data["agents"][1]["argv"] = command("fail")
        response = self.cli(data, run=True)
        self.assertEqual(response.returncode, 2)
        with relay.connect(self.db) as db:
            view = relay.group_view(db, "group")
            self.assertFalse(view["group"]["closed"])
            self.assertEqual([e["kind"] for e in view["events"]], ["kickoff", "message"])

    def test_invalid_config(self):
        for change in ({"rounds": 0}, {"rounds": 6}, {"rounds": True}, {"timeout_seconds": 999}, {"version": False}):
            response = self.cli(config() | change)
            self.assertEqual(response.returncode, 2)
        data = config()
        data["agents"][0]["argv"] = ["program", "prefix:{prompt}"]
        self.assertEqual(self.cli(data).returncode, 2)

    def test_timeout_and_oversize(self):
        for mode, error in (("slow", "timed out"), ("large", "output exceeds"),
                            ("large-response", "at most")):
            agent = {"name": "synthetic", "argv": command(mode), "preflight_argv": command("status")}
            with self.assertRaisesRegex(relay.RelayError, error):
                roundtable.run_agent(agent, "synthetic prompt", 1)

    def test_prompt_is_single_arg(self):
        prompt = "Synthetic proposal; $(touch not-executed); \nmore"
        critic = {"name": "critic", "argv": command("critic", True), "preflight_argv": command("status")}
        self.assertIn("Synthetic critique", roundtable.run_agent(critic, prompt, 5))

    def test_v1_is_dry_run_only_including_direct_entry(self):
        data = config()
        data["version"] = 1
        for item in [*data["agents"], data["moderator"]]:
            del item["preflight_argv"]
        dry = self.cli(data)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertFalse(json.loads(dry.stdout)["status_adapters_configured"])
        self.assertEqual(self.cli(data, run=True).returncode, 2)
        self.assertFalse(self.db.exists())

    def test_v2_status_is_required_and_never_receives_prompt(self):
        for argv in ([], ["tool", "{prompt}"], ["tool", "bad:{prompt}"]):
            data = config()
            data["agents"][0]["preflight_argv"] = argv
            self.assertEqual(self.cli(data, run=True).returncode, 2)
            self.assertFalse(self.db.exists())
        data = config()
        del data["moderator"]["preflight_argv"]
        self.assertEqual(self.cli(data, run=True).returncode, 2)
        self.assertFalse(self.db.exists())
        data = config()
        data["timeout_seconds"] = 300  # 5 turns * 3 subprocesses * 300 = 4500
        self.assertEqual(self.cli(data, run=True).returncode, 2)
        self.assertFalse(self.db.exists())

    def test_preflight_refuses_and_does_not_launch_turn(self):
        bad_modes = ("status-unknown", "status-exhausted", "status-unauthenticated",
                     "status-billed", "status-nonboolean", "status-warning",
                     "raw-warning", "empty", "bad-json", "warning-stderr", "fail")
        for mode in bad_modes:
            with self.subTest(mode=mode):
                agent = {"name": "synthetic", "argv": command("solver"),
                         "preflight_argv": command(mode)}
                with patch("roundtable.subprocess.Popen", wraps=subprocess.Popen) as launch:
                    with self.assertRaises(relay.RelayError) as failure:
                        roundtable.run_agent(agent, "synthetic", 5)
                    self.assertEqual(launch.call_count, 1)
                    self.assertNotIn("SYNTHETIC_SECRET", str(failure.exception))

    def test_turn_refuses_and_does_not_postflight(self):
        bad_modes = ("warning-stderr", "raw-warning", "warning-envelope",
                     "wrong-context", "empty", "bad-json", "fail")
        for mode in bad_modes:
            with self.subTest(mode=mode):
                agent = {"name": "synthetic", "argv": command(mode),
                         "preflight_argv": command("status")}
                with patch("roundtable.subprocess.Popen", wraps=subprocess.Popen) as launch:
                    with self.assertRaises(relay.RelayError) as failure:
                        roundtable.run_agent(agent, "synthetic", 5)
                    self.assertEqual(launch.call_count, 2)
                    self.assertNotIn("SYNTHETIC_SECRET", str(failure.exception))

    def test_postflight_quota_changes_halt_before_db_post(self):
        for mode in ("status-flip", "status-context-flip"):
            with self.subTest(mode=mode):
                self.db = self.path / (mode + ".sqlite3")
                marker = self.path / (mode + ".marker")
                data = config()
                data["agents"][0]["preflight_argv"] = command(mode) + [str(marker)]
                response = self.cli(data, run=True)
                self.assertEqual(response.returncode, 2)
                self.assertIn("postflight", response.stderr)
                self.assertNotIn("SYNTHETIC_SECRET", response.stdout + response.stderr)
                with relay.connect(self.db) as db:
                    view = relay.group_view(db, "group")
                    self.assertFalse(view["group"]["closed"])
                    self.assertEqual([e["kind"] for e in view["events"]], ["kickoff"])

    def test_stderr_on_exit_zero_preserves_prior_turn(self):
        data = config()
        data["agents"][1]["argv"] = command("warning-stderr")
        response = self.cli(data, run=True)
        self.assertEqual(response.returncode, 2)
        self.assertIn("unexpected stderr", response.stderr)
        self.assertNotIn("SYNTHETIC_SECRET", response.stdout + response.stderr)
        with relay.connect(self.db) as db:
            view = relay.group_view(db, "group")
            self.assertFalse(view["group"]["closed"])
            self.assertEqual([e["kind"] for e in view["events"]], ["kickoff", "message"])

    def test_moderator_status_block_leaves_group_open(self):
        data = config()
        data["moderator"]["preflight_argv"] = command("status-billed")
        response = self.cli(data, run=True)
        self.assertEqual(response.returncode, 2)
        with relay.connect(self.db) as db:
            view = relay.group_view(db, "group")
            self.assertFalse(view["group"]["closed"])
            self.assertEqual([e["kind"] for e in view["events"]], ["kickoff"] + ["message"] * 4)


if __name__ == "__main__":
    unittest.main()
