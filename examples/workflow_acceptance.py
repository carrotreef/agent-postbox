"""Replay existing independent, deterministic user-workflow acceptance lanes.

No input database, client credentials, model, or provider command is accepted.
The result deliberately distinguishes passing offline evidence from live gates.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Reuse the existing acceptance tests rather than create a second controller.
# These fixtures are separate workflows, not one end-to-end vendor run.
LANES = (
    ("task_lifecycle_and_feedback", (
        "test_workflow.WorkflowTests.test_real_cli_mock_workflow_and_replay_no_model_call",
        "test_workflow.WorkflowTests.test_sync_reaction_and_finalize",
        "test_workflow.WorkflowTests.test_lease_recovery_status_watch_and_stale_claim_fencing",
    )),
    ("manual_bridge_synthetic", (
        "test_workflow.WorkflowTests.test_manual_bridge_actual_cli_preview_confirm_replay_and_finalize",
        "test_workflow.WorkflowTests.test_manual_preview_stale_snapshot_and_cross_group_rejected",
    )),
    ("human_question_and_resume", (
        "test_local_offline.LocalDiscussionTests.test_human_question_wait_and_exact_reply_cli_restart",
        "test_local_offline.LocalDiscussionTests.test_failure_broadcast_and_resume_does_not_repeat_completed_turns",
        "test_local_offline.LocalDiscussionTests.test_unrecorded_attempt_stops_resume_and_foreign_posts_reject",
    )),
)
LIVE_GATES = (
    ("real_human_bridge", "not_run"),
    ("official_client_zero_inference", "not_run"),
    ("real_model_inference", "not_run"),
    ("cross_vendor_automatic_reassignment", "not_implemented"),
    ("single_workflow_all_stages_closed_loop", "not_verified"),
)


def main():
    if sys.argv[1:]:
        print("This acceptance runner takes no arguments.", file=sys.stderr)
        return 2
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    loader = unittest.TestLoader()
    results = []
    try:
        demo = subprocess.run(
            [sys.executable, str(ROOT / "examples" / "workflow_demo.py")],
            cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
            timeout=90)
        demo_ok = demo.returncode == 0 and "PASS: kickoff -> 2 rounds" in demo.stdout
    except (OSError, subprocess.SubprocessError):
        demo_ok = False
    results.append({"lane": "offline_cli_demo", "evidence": "synthetic",
                    "status": "pass" if demo_ok else "fail"})
    for name, cases in LANES:
        suite = loader.loadTestsFromNames(cases)
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
        passed = (result.wasSuccessful() and result.testsRun == len(cases)
                  and not result.skipped and not result.expectedFailures
                  and not result.unexpectedSuccesses)
        results.append({"lane": name, "evidence": "synthetic",
                        "status": "pass" if passed else "fail",
                        "tests_run": result.testsRun, "expected_tests": len(cases)})
    ui = loader.discover(str(ROOT / "tests"), pattern="test_ui.py")
    ui_count = ui.countTestCases()
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=1).run(ui)
    ui_pass = (result.wasSuccessful() and ui_count > 0 and result.testsRun == ui_count
               and not result.skipped and not result.expectedFailures
               and not result.unexpectedSuccesses)
    results.append({"lane": "local_http_ui", "evidence": "synthetic",
                    "status": "pass" if ui_pass else "fail",
                    "tests_run": result.testsRun})
    ok = all(lane["status"] == "pass" for lane in results)
    print(json.dumps({"version": 1, "offline_status": "pass" if ok else "fail",
                      "lanes": results, "live_gates": dict(LIVE_GATES)}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
