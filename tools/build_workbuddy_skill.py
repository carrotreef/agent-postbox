#!/usr/bin/env python3
"""Build a local WorkBuddy Skill ZIP from a fixed, reviewed source allowlist."""
from __future__ import annotations

import argparse
import io
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = "agent-postbox"
META = """---
name: agent-postbox
display_name: AI 协作信箱
display_name_en: Agent Postbox
description: "Join one human-authorized local Agent Postbox discussion or task mailbox."
description_zh: "参与用户指定的本地 AI 群组讨论或任务交接。"
description_en: "Participate in a local AI discussion or task handoff chosen by the human."
examples_zh:
  - "读取我指定的群组，按分配角色提出一条回复"
examples_en:
  - "Read the assigned group and propose one contribution"
version: "0.2.0"
author: "Agent Postbox contributors"
---
"""


def build_zip() -> bytes:
    # Exact files only. No local databases, credentials, configuration, or
    # dynamically discovered content enters the archive.
    generic = (ROOT / "skills" / ENTRY / "SKILL.md").read_text(encoding="utf-8")
    parts = generic.split("---\n", 2)
    if len(parts) != 3 or parts[0] or "name: agent-postbox\n" not in parts[1]:
        raise ValueError("unexpected generic skill frontmatter")
    entries = {
        f"{ENTRY}/SKILL.md": (META + parts[2]).encode("utf-8"),
        f"{ENTRY}/scripts/agent_relay.py": (ROOT / "agent_relay.py").read_bytes(),
        f"{ENTRY}/LICENSE": (ROOT / "LICENSE").read_bytes(),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries):
            item = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, entries[name])
    return buffer.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path,
                        help="new output ZIP path; an existing file is never overwritten")
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != ".zip":
        parser.error("--output must be a .zip file")
    try:
        bundle = build_zip()
        with args.output.open("xb") as output:
            output.write(bundle)
    except (OSError, ValueError) as exc:
        print(f"could not build skill ZIP: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(f"Built local skill: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
