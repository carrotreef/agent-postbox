"""Fail-closed handoff entry for antigravity; no model execution."""
from pathlib import Path
from official_cli import adapter_main

if __name__ == "__main__":
    raise SystemExit(adapter_main("antigravity", Path(__file__).with_suffix(".json")))
