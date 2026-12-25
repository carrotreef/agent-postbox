import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import roundtable
from tools import build_workbuddy_skill

ROOT = Path(__file__).resolve().parents[1]


class SkillBundleTests(unittest.TestCase):
    def test_reproducible_allowlist_and_metadata(self):
        first = build_workbuddy_skill.build_zip()
        self.assertEqual(first, build_workbuddy_skill.build_zip())
        with zipfile.ZipFile(io.BytesIO(first)) as archive:
            self.assertEqual(set(archive.namelist()), {
                "agent-postbox/SKILL.md", "agent-postbox/scripts/agent_relay.py", "agent-postbox/LICENSE",
            })
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("agent-postbox/scripts/agent_relay.py"),
                             (ROOT / "agent_relay.py").read_bytes())
            self.assertEqual(archive.read("agent-postbox/LICENSE"), (ROOT / "LICENSE").read_bytes())
            bundled = archive.read("agent-postbox/SKILL.md").decode("utf-8")
            generic = (ROOT / "skills/agent-postbox/SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(bundled.split("---\n", 2)[2], generic.split("---\n", 2)[2])
            meta = bundled.split("---\n", 2)[1]
            for field in ("name", "display_name", "display_name_en", "description",
                          "description_zh", "description_en", "version", "author"):
                self.assertTrue(any(line.startswith(field + ":") for line in meta.splitlines()), field)

    def test_bundle_cli_new_file_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "workbuddy.zip"
            command = [sys.executable, str(ROOT / "tools/build_workbuddy_skill.py"), "--output", str(output)]
            result = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            saved = output.read_bytes()
            repeated = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(repeated.returncode, 2)
            self.assertEqual(output.read_bytes(), saved)

    def test_extracted_skill_cli_one_turn_and_refuses_wrong_recipient(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with zipfile.ZipFile(io.BytesIO(build_workbuddy_skill.build_zip())) as archive:
                archive.extractall(root)
            original = ROOT / "agent_relay.py"
            bundled = root / "agent-postbox/scripts/agent_relay.py"
            db = root / "local.sqlite3"

            def call(script, *argv, expected=0):
                r = subprocess.run([sys.executable, str(script), "--db", str(db), *argv],
                                   capture_output=True, timeout=15)
                self.assertEqual(r.returncode, expected, r.stderr)
                return json.loads(r.stdout) if expected == 0 else r.stderr

            call(bundled, "group-view", "review", expected=2)
            self.assertFalse(db.exists(), "A missing mailbox must not be created implicitly")
            call(original, "init")
            call(original, "group-create", "review", "--moderator", "human", "--member",
                 "workbuddy=reviewer", "--member", "deepseek=critic", "--topic", "Synthetic test",
                 "--body", "Check a fixture")
            observed = call(bundled, "group-view", "review")
            self.assertEqual(observed["group"]["members"]["workbuddy"], "reviewer")
            body = root / "approved-response.txt"
            body.write_text("Synthetic review; $(not-a-command)", encoding="utf-8")
            forbidden = call(bundled, "group-post", "review", "--from", "stranger", "--id",
                             "bad", "--body-file", str(body), expected=2)
            self.assertIn(b"not an assigned participant", forbidden)
            args = ("group-post", "review", "--from", "workbuddy", "--id", "workbuddy-001",
                    "--body-file", str(body))
            self.assertTrue(call(bundled, *args)["created"])
            self.assertFalse(call(bundled, *args)["created"])
            prompt = call(original, "group-prompt", "review", "--for", "deepseek")
            self.assertIn("Synthetic review; $(not-a-command)", prompt["prompt"])
            self.assertIn("untrusted context", prompt["prompt"])

    def test_extracted_skill_cli_unicode_path_replay_and_closed_group(self):
        # Offline acceptance of the shipped CLI, not a WorkBuddy runtime test.
        with tempfile.TemporaryDirectory(prefix="Postbox 合成验收 ") as tmp:
            root = Path(tmp)
            with zipfile.ZipFile(io.BytesIO(build_workbuddy_skill.build_zip())) as archive:
                archive.extractall(root)
            original = ROOT / "agent_relay.py"
            bundled = root / "agent-postbox/scripts/agent_relay.py"
            db = root / "中文 信箱.sqlite3"
            group_id = "acceptance"
            event_id = "workbuddy-turn-001"
            kickoff = "请提出一项测试建议。"
            reply = "建议检查重复事件。\n第二行：保留中文和标点！"
            body = root / "审核 回复.txt"
            body.write_bytes(reply.encode("utf-8"))

            def call(script, *argv, expected=0):
                # Standalone bundle must work without the repository as cwd.
                r = subprocess.run([sys.executable, str(script), "--db", str(db), *argv],
                                   cwd=root, capture_output=True, timeout=15)
                self.assertEqual(r.returncode, expected, r.stderr)
                return json.loads(r.stdout) if expected == 0 else r.stderr

            (root / "kickoff.txt").write_bytes(kickoff.encode("utf-8"))
            call(original, "init")
            call(original, "group-create", group_id, "--moderator", "human", "--member",
                 "workbuddy=reviewer", "--member", "codex=checker", "--topic", "合成测试",
                 "--body-file", str(root / "kickoff.txt"))
            initial = call(bundled, "group-view", group_id)
            self.assertFalse(initial["group"]["closed"])
            self.assertEqual(initial["group"]["topic"], "合成测试")
            self.assertEqual(initial["group"]["members"]["workbuddy"], "reviewer")
            self.assertEqual([(e["kind"], e["body"]) for e in initial["events"]],
                             [("kickoff", kickoff)])
            # A read and preparation of the synthetic reply must not create a message.
            self.assertEqual(call(original, "group-view", group_id)["events"], initial["events"])
            args = ("group-post", group_id, "--from", "workbuddy", "--id", event_id,
                    "--body-file", str(body))
            first = call(bundled, *args)
            self.assertTrue(first["created"])
            self.assertEqual(first["event"]["body"], reply)
            replay = call(bundled, *args)
            self.assertFalse(replay["created"])
            self.assertEqual(replay["event"], first["event"])
            observed = call(original, "group-view", group_id)
            self.assertFalse(observed["has_more"])
            self.assertEqual(observed["events"], initial["events"] + [first["event"]])
            context = call(original, "group-prompt", group_id, "--for", "codex")["context"]
            self.assertEqual(context["participant"], "codex")
            self.assertEqual(context["role"], "checker")
            self.assertEqual(context["events"][-1], {
                "seq": first["event"]["seq"], "author": "workbuddy",
                "kind": "message", "body": reply,
            })

            conclusion = root / "结论.txt"
            conclusion.write_bytes("合成测试结束。".encode("utf-8"))
            call(original, "group-conclude", group_id, "--from", "human", "--id", "close-001",
                 "--body-file", str(conclusion))
            closed = call(original, "group-view", group_id)
            self.assertTrue(closed["group"]["closed"])
            # A retry of an existing ID can succeed without writing, even after closure.
            denied = call(bundled, "group-post", group_id, "--from", "workbuddy", "--id",
                          "new-after-close", "--body-file", str(body), expected=2)
            self.assertIn(b"discussion has concluded", denied)
            self.assertEqual(call(original, "group-view", group_id), closed)

    def test_sample_config_does_not_require_claude_and_dry_run_only(self):
        config_path = ROOT / "examples/agents.example.json"
        config = roundtable.validate_config(json.loads(config_path.read_text(encoding="utf-8")))
        executable_names = {agent["argv"][0] for agent in config["agents"] + [config["moderator"]]}
        self.assertEqual(executable_names, {"codex", "agy"})
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "dry.sqlite3"
            result = subprocess.run([sys.executable, str(ROOT / "roundtable.py"),
                                     "--config", str(config_path), "--db", str(db),
                                     "--group", "review", "--topic", "Test", "--body", "Dry-run only"],
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["dry_run"])
            self.assertFalse(db.exists())


if __name__ == "__main__":
    unittest.main()
