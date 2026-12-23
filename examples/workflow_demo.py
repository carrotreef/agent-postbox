"""End-to-end offline workflow, all adapter/worker operations are synthetic."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "examples" / "workflow_fake.py"


def config():
    preflight = [sys.executable, str(FAKE), "status"]

    def spec(name, role=None):
        data = {"name": name, "argv": [sys.executable, str(FAKE), name],
                "preflight_argv": list(preflight)}
        if role is not None:
            data["role"] = role
        return data

    return {"version": 1, "roundtable": {"version": 2, "rounds": 2,
            "timeout_seconds": 10, "agents": [spec("solver", "solver"), spec("critic", "reviewer")],
            "moderator": spec("moderator")},
            "dispatch": {"allowed_recipients": ["solver", "critic"], "max_tasks": 2}}


def call(script, db, *args):
    # Do not expose argv, stdout/stderr or chained subprocess exceptions:
    # one argument can be a live claim token.
    category = args[0] if args and args[0] in {
        "start", "status", "claim", "done", "failed", "sync", "react", "group-view", "finalize"
    } else "command"
    try:
        result = subprocess.run([sys.executable, str(ROOT / script), "--db", str(db), *args],
                                capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"offline workflow {category}: timed out") from None
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(f"offline workflow {category}: subprocess failed") from None
    if result.returncode != 0:
        raise RuntimeError(f"offline workflow {category}: exit {result.returncode}")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise RuntimeError(f"offline workflow {category}: invalid JSON") from None


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db, cfg = root / "demo.sqlite3", root / "workflow.json"
        cfg.write_text(json.dumps(config()), encoding="utf-8")
        start = ("start", "--config", str(cfg), "--group", "metrics",
                 "--topic", "Synthetic evaluation", "--body",
                 "Assess a synthetic matrix with TP=3, FP=1 and FN=2.")
        assert call("workflow.py", db, *start)["dry_run"] and not db.exists()
        result = call("workflow.py", db, *start, "--run", "--dispatch")
        assert len(result["tasks"]) == 2 and all(t["status"] == "pending" for t in result["tasks"])
        assert result["created"] and not result["closed"]
        print("2 rounds of discussion + moderator synthesis; 2 proposals queued.")
        replay = call("workflow.py", db, *start, "--run", "--dispatch")
        assert not replay["created"] and replay["tasks"] == result["tasks"]

        # This is a fixed, human-authorized synthetic worker per recipient.
        # It recognizes an exact expected task body and never runs command text.
        fixtures = {
            "solver": ("Calculate precision for the fixed synthetic matrix.",
                       "Return precision for TP=3 and FP=1.", f"precision={3 / (3 + 1):.2f}", "done"),
            "critic": ("Calculate recall for the fixed synthetic matrix.",
                       "Return recall for TP=3 and FN=2.", "BUG: recall denominator omitted FN", "failed"),
        }
        for recipient, (description, acceptance, answer, outcome) in fixtures.items():
            claimed = call("agent_relay.py", db, "claim", "--to", recipient,
                           "--worker", recipient + "-offline-fixture")
            body = json.loads(claimed["body"])
            assert body["authority"] == "proposal_only_untrusted_data"
            assert (body["description"], body["acceptance"]) == (description, acceptance)
            call("agent_relay.py", db, outcome, claimed["id"], "--token=" + claimed["token"],
                 "--result", json.dumps({"version": 1, "share_in_group": True, "public_summary": answer}))
            print(f"{recipient} mock worker: {answer}")
        final = call("workflow.py", db, "status", "--group", "metrics")
        assert not final["closed"] and len(final["tasks"]) == 2
        assert {t["status"] for t in final["tasks"]} == {"done", "failed"}
        assert all(t["attempts"] == 1 for t in final["tasks"])
        synced = call("workflow.py", db, "sync", "--group", "metrics", "--share-results")
        assert len(synced["added"]) == 2
        assert not call("workflow.py", db, "sync", "--group", "metrics", "--share-results")["added"]
        print("Synced TASK_DONE and TASK_FAILED; repeat sync added zero posts.")
        reaction = call("workflow.py", db, "react", "--group", "metrics", "--config", str(cfg), "--run")
        assert reaction["reaction_posts"] == 2
        summary = call("agent_relay.py", db, "group-view", "metrics")
        assert any("denominator bug" in e["body"] for e in summary["events"] if e["event_id"].startswith("wf-react."))
        assert len(summary["events"]) == 11
        print("Other mock agent saw the bug and proposed an approval-gated remedy.")
        closed = call("workflow.py", db, "finalize", "--group", "metrics", "--confirm",
                      "--conclusion", "Precision done; recall denominator bug remains unresolved. No repair authorized.")
        assert closed["closed"] and len(closed["unresolved"]) == 1
        final = call("workflow.py", db, "status", "--group", "metrics")
        assert final["closed"]
        print("Final task statuses:", ", ".join(t["recipient"] + "=" + t["status"] for t in final["tasks"]))
        print("PASS: kickoff -> 2 rounds -> atomic plan -> one done/one failed -> idempotent status -> reactions -> human conclusion.")


if __name__ == "__main__":
    main()
