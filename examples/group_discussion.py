"""Offline group workflow: one human, a solver, a critic, a conclusion."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "agent_relay.py"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "group.sqlite3"
        def call(*args):
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--db", str(db), *args],
                capture_output=True, text=True, timeout=15,
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr)
            return json.loads(proc.stdout)

        call("init")
        call("group-create", "review", "--moderator", "human",
             "--member", "solver=solver", "--member", "critic=reviewer",
             "--topic", "Evaluate a search feature",
             "--body", "Propose one test, examine flaws, agree on a test plan.")
        print("human: kickoff")
        # These are fixed synthetic demo contributions, not model responses.
        assert call("group-prompt", "review", "--for", "solver")["context"]["role"] == "solver"
        call("group-post", "review", "--from", "solver", "--id", "proposal",
             "--body", "Measure precision on 20 synthetic queries.")
        print("solver: proposal")
        prior = call("group-view", "review")["events"]
        assert prior[-1]["event_id"] == "proposal"
        call("group-post", "review", "--from", "critic", "--id", "review",
             "--body", "Include recall and a separate held-out set; synthetic queries alone are insufficient.")
        print("critic: review")
        call("group-post", "review", "--from", "solver", "--id", "revision",
             "--body", "Agreed: precision and recall, with separate synthetic and held-out sets.")
        print("solver: revision")
        call("group-conclude", "review", "--from", "human", "--id", "summary",
             "--body", "Use the revised plan. No external data or execution authorized yet.")
        result = call("group-view", "review")
        assert result["group"]["closed"]
        assert [e["kind"] for e in result["events"]] == [
            "kickoff", "message", "message", "message", "conclusion"]
        print("human: conclusion")
        print("PASS: shared transcript, role context, review, revision, final conclusion")


if __name__ == "__main__":
    main()
