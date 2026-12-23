"""Run the real roundtable controller with deterministic fake CLI agents."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = root / "agents.json"
        fake = str(ROOT / "examples" / "fake_agent.py")
        preflight = [sys.executable, fake, "status"]  # mock only
        config.write_text(json.dumps({
            "version": 2, "rounds": 2, "timeout_seconds": 10,
            "agents": [
                {"name": "solver", "role": "solver", "argv": [sys.executable, fake, "solver"], "preflight_argv": preflight},
                {"name": "critic", "role": "reviewer", "argv": [sys.executable, fake, "critic", "{prompt}"], "preflight_argv": preflight},
            ],
            "moderator": {"name": "moderator", "argv": [sys.executable, fake, "moderator"], "preflight_argv": preflight},
        }), encoding="utf-8")
        db = root / "group.sqlite3"
        command = [sys.executable, str(ROOT / "roundtable.py"), "--config", str(config),
                   "--db", str(db), "--group", "review", "--topic", "Choose metrics",
                   "--body", "Assess synthetic evaluation metrics."]
        subprocess.run(command, check=True)
        assert not db.exists(), "Dry run should never create a database"
        subprocess.run([*command, "--run"], check=True)
        result = subprocess.run([sys.executable, str(ROOT / "agent_relay.py"), "--db", str(db),
                                 "group-view", "review"], check=True, capture_output=True, text=True)
        group = json.loads(result.stdout)
        assert group["group"]["closed"] and len(group["events"]) == 6
        assert group["events"][-1]["kind"] == "conclusion"
        print("PASS: one kickoff, four mock contributions, moderator synthesis; 10 mock status checks")


if __name__ == "__main__":
    main()
