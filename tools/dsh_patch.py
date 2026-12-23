"""Generate a local DeepSeek Harness profile patch for Agent Postbox."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from postbox_mcp import Bridge


def make_patch(python, db, group, participant, *, writable=False, installed=False):
    bridge = Bridge(db, group, participant, writable=writable)
    executable = Path(python).expanduser().resolve()
    if not executable.is_file():
        raise ValueError("Choose an existing Python executable with the MCP extra installed")
    args = [str(ROOT / "postbox_mcp.py"), "--db", str(bridge.db),
            "--group", bridge.group, "--participant", bridge.participant]
    if writable:
        args.append("--write")
    row = {"id": "agent-postbox-mcp", "name": "@deepseek-ai/dsh-mcp-client",
           "disabled": False,
           "config": {"serverName": "postbox", "transport": "stdio",
                      "command": str(executable), "args": args}}
    return [row] if installed else [{"insert": [row]}]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--db", required=True)
    parser.add_argument("--group", required=True)
    parser.add_argument("--participant", required=True)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--installed-bundle", action="store_true")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if not args.out.name.endswith(".local.patch.yml"):
        parser.error("--out must end with .local.patch.yml (ignored by this repository)")
    patch = make_patch(args.python, args.db, args.group, args.participant,
                       writable=args.write, installed=args.installed_bundle)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(patch, f, indent=2, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    main()
