"""Regression: URL-safe legacy tokens can begin with two option-like dashes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch

import agent_relay as relay
from examples import two_agents, workflow_demo


ROOT = Path(__file__).resolve().parents[1]
# Deterministic test-only entropy. The legacy encoder produces two initial '-'
# for these bytes. Do not assert or display the actual resulting token string.
LEGACY_ENTROPY = bytes([251, 224]) + bytes(range(30))
SAFE_ENTROPY = bytes(range(32))


class ClaimTokenTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "claims.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args):
        try:
            proc = subprocess.run(
                [sys.executable, str(ROOT / "agent_relay.py"), "--db", str(self.db), *args],
                capture_output=True, text=True, timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            raise AssertionError("fixture CLI subprocess failed") from None
        # Never include raw stdout/stderr or argv in a failure message.
        self.assertEqual(proc.returncode, 0, "fixture CLI returned an unexpected status")
        try:
            return json.loads(proc.stdout)
        except ValueError:
            raise AssertionError("fixture CLI did not return valid JSON") from None

    def test_new_tokens_resample_option_like_prefix_without_changing_format(self):
        with patch.object(relay.secrets, "token_bytes", side_effect=[LEGACY_ENTROPY, SAFE_ENTROPY]) as entropy:
            token = relay.new_claim_token()
        self.assertEqual(entropy.call_count, 2)
        self.assertEqual(len(token), 43)
        self.assertTrue(not token.startswith("-") and all(
            ch.isascii() and (ch.isalnum() or ch in "-_") for ch in token))

    def _legacy_claim(self, db, task_id):
        # Reproduce the old 32-byte token generator with fixture entropy, then
        # let actual claim() persist the legacy token using normal mailbox logic.
        with patch.object(relay.secrets, "token_bytes", return_value=LEGACY_ENTROPY):
            legacy = relay.secrets.token_urlsafe(32)
        self.assertTrue(len(legacy) == 43 and legacy.startswith("--"))
        relay.send(db, relay.make_envelope(task_id, "planner", "runner", "Synthetic task"))
        with patch.object(relay, "new_claim_token", return_value=legacy):
            claim = relay.claim(db, "runner", "fixture-worker")
        self.assertTrue(claim["token"] == legacy)
        return claim["token"]

    def test_actual_cli_renew_done_failed_accept_legacy_leading_dashes(self):
        for task_id, outcome in (("old-done", "done"), ("old-failed", "failed")):
            with self.subTest(outcome=outcome):
                with relay.connect(self.db, initialize=True) as db:
                    token = self._legacy_claim(db, task_id)
                renewed = self.cli("renew", task_id, "--token=" + token, "--lease", "60")
                self.assertEqual(renewed["status"], "claimed")
                completed = self.cli(outcome, task_id, "--token=" + token, "--result", "Synthetic result")
                self.assertEqual(completed["status"], outcome)
                self.assertTrue("token" not in completed)
                with relay.connect(self.db) as db:
                    row = relay.get_row(db, task_id)
                    self.assertEqual(row["status"], outcome)
                    self.assertTrue(row["token"] is None)

    def test_legacy_separate_argument_style_still_works_for_new_tokens(self):
        with relay.connect(self.db, initialize=True) as db:
            relay.send(db, relay.make_envelope("normal", "planner", "runner", "Synthetic task"))
            claimed = relay.claim(db, "runner", "fixture-worker")
        self.assertTrue(not claimed["token"].startswith("-"))
        self.assertEqual(self.cli("renew", "normal", "--token", claimed["token"], "--lease", "60")["status"],
                         "claimed")
        self.assertEqual(self.cli("done", "normal", "--token", claimed["token"], "--result", "pass")["status"],
                         "done")

    def test_demo_subprocess_error_reports_never_include_token_or_diagnostics(self):
        # A literal marker, NOT a claim token. Simulate an exception whose
        # command/stderr would include it, and ensure both demo helpers redact.
        marker = "PRIVATE_FIXTURE_MARKER"
        argv = ["fake", "done", "--token=" + marker]
        for module, arguments in (
            (workflow_demo, ("agent_relay.py", self.db, "done", "id", "--token=" + marker)),
            (two_agents, (self.db, "done", "id", "--token=" + marker)),
        ):
            for failure in ("nonzero", "timeout", "malformed", "called-process"):
                with self.subTest(demo=module.__name__, failure=failure):
                    if failure == "nonzero":
                        kwargs = {"return_value": subprocess.CompletedProcess(argv, 2, marker, marker)}
                    elif failure == "timeout":
                        kwargs = {"side_effect": subprocess.TimeoutExpired(argv, 1, output=marker, stderr=marker)}
                    elif failure == "malformed":
                        kwargs = {"return_value": subprocess.CompletedProcess(argv, 0, marker, marker)}
                    else:
                        kwargs = {"side_effect": subprocess.CalledProcessError(2, argv, marker, marker)}
                    with patch.object(module.subprocess, "run", **kwargs):
                        try:
                            module.call(*arguments)
                        except RuntimeError as exc:
                            formatted = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                            self.assertTrue(marker not in formatted, "subprocess diagnostics were not redacted")
                        else:
                            self.fail("subprocess failure did not stop the demo")


if __name__ == "__main__":
    unittest.main()
