"""End-to-end offline demonstration with separate CLI processes."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "agent_relay.py"


def call(db, *args, expected=0):
    category = args[0] if args and args[0] in {
        "init", "send", "claim", "done", "show", "export", "import"
    } else "command"
    # The CLI command contains claim tokens; suppress raw subprocess diagnostics.
    try:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--db", str(db), *args],
            capture_output=True, text=True, timeout=15,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"offline handoff {category}: timed out") from None
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(f"offline handoff {category}: subprocess failed") from None
    if proc.returncode != expected:
        raise RuntimeError(f"offline handoff {category}: exit {proc.returncode}")
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise RuntimeError(f"offline handoff {category}: invalid JSON") from None


def main():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "relay.sqlite3"
        call(db, "init")
        sent = call(db, "send", "--from", "planner", "--to", "runner",
                    "--id", "test-1", "--body", "Report the result of the synthetic test")
        assert sent["created"]
        print("planner -> runner: test-1 (pending)")
        job = call(db, "claim", "--to", "runner", "--worker", "runner-1")
        assert job["id"] == "test-1"
        print("runner claims test-1; lease acquired")
        assert call(db, "claim", "--to", "runner", "--worker", "runner-2", expected=3) is None
        result = call(db, "done", job["id"], "--token=" + job["token"],
                      "--result", "Synthetic check: pass")
        assert result["status"] == "done" and "token" not in result
        print("runner completes test-1: Synthetic check: pass")
        observed = call(db, "show", "test-1")
        assert observed["result"] == "Synthetic check: pass"
        call(db, "send", "--from", "runner", "--to", "planner", "--id", "reply-1",
             "--reply-to", "test-1", "--body", "Result recorded")
        envelope = call(db, "export", "reply-1")
        portable = Path(tmp) / "reply.json"
        portable.write_text(json.dumps(envelope), encoding="utf-8")
        other = Path(tmp) / "other.sqlite3"
        call(other, "init")
        assert call(other, "import", str(portable))["created"]
        assert not call(other, "import", str(portable))["created"]
        reply = call(other, "claim", "--to", "planner", "--worker", "planner-1")
        assert reply["reply_to"] == "test-1"
        print("portable reply imported twice, deduplicated; planner claims reply")
        print("PASS: local handoff, single live claim, completion, and portable dedup")


if __name__ == "__main__":
    main()
