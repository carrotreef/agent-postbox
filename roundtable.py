#!/usr/bin/env python3
"""Run a bounded Agent Postbox discussion using explicit, trusted local CLI commands.

Dry-run is the default. Version 2 execution requires trusted status/response
adapters; version 1 is dry-run/manual only. No provider client is bundled.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

import agent_relay as relay

MAX_CONFIG = 64 * 1024
MAX_ROUNDS = 5
MAX_AGENTS = 6
MAX_WALL_BUDGET = 3600
MAX_ADAPTER_OUTPUT = relay.MAX_TEXT * 6 + 1024
STATUS_FIELDS = {"version", "status", "authenticated", "allowance_only", "billing_disabled", "context", "warnings"}
TURN_FIELDS = {"version", "status", "response", "context", "warnings"}
CONTEXT_HASH = re.compile(r"[0-9a-f]{64}\Z")


def check_argv(argv, *, allow_prompt):
    if not isinstance(argv, list) or not 1 <= len(argv) <= 32:
        raise relay.RelayError("argv must be a nonempty list of 1-32 strings")
    for arg in argv:
        if not isinstance(arg, str) or not arg or "\x00" in arg or len(arg.encode("utf-8")) > 4096:
            raise relay.RelayError("invalid argv value")
        if "{prompt}" in arg and (not allow_prompt or arg != "{prompt}"):
            raise relay.RelayError("status commands cannot receive prompts; {prompt} must be one complete turn argument")
    if argv[0] == "{prompt}" or argv.count("{prompt}") > 1:
        raise relay.RelayError("one optional {prompt} argument after executable is allowed")
    return argv


def agent_spec(value, *, moderator=False, version=1):
    expected = {"name", "argv"} if moderator else {"name", "role", "argv"}
    if version == 2:
        expected.add("preflight_argv")
    if not isinstance(value, dict) or set(value) != expected:
        raise relay.RelayError("invalid agent config fields for this version")
    name = relay.check_id(value["name"], "name")
    role = "moderator" if moderator else relay.check_id(value["role"], "role")
    if not moderator and role == "moderator":
        raise relay.RelayError("participant role can not be moderator")
    spec = {"name": name, "role": role, "argv": check_argv(value["argv"], allow_prompt=True)}
    if version == 2:
        spec["preflight_argv"] = check_argv(value["preflight_argv"], allow_prompt=False)
    return spec


def validate_config(data):
    if not isinstance(data, dict) or set(data) != {"version", "rounds", "timeout_seconds", "agents", "moderator"}:
        raise relay.RelayError("invalid config: expected version, rounds, timeout_seconds, agents, moderator")
    if type(data["version"]) is not int or data["version"] not in (1, 2):
        raise relay.RelayError("config version must equal 1 (dry-run only) or 2")
    version = data["version"]
    rounds, timeout = data["rounds"], data["timeout_seconds"]
    if type(rounds) is not int or not 1 <= rounds <= MAX_ROUNDS:
        raise relay.RelayError(f"rounds must be 1-{MAX_ROUNDS}")
    if type(timeout) is not int or not 1 <= timeout <= 600:
        raise relay.RelayError("timeout_seconds must be 1-600")
    if not isinstance(data["agents"], list) or not 2 <= len(data["agents"]) <= MAX_AGENTS:
        raise relay.RelayError(f"configure 2-{MAX_AGENTS} participants")
    agents = [agent_spec(a, version=version) for a in data["agents"]]
    moderator = agent_spec(data["moderator"], moderator=True, version=version)
    names = [a["name"] for a in agents] + [moderator["name"]]
    if len(names) != len(set(names)):
        raise relay.RelayError("agent names must be unique")
    calls = rounds * len(agents) + 1
    processes = calls * (3 if version == 2 else 1)
    if processes * timeout > MAX_WALL_BUDGET:
        raise relay.RelayError(f"configured worst-case turn budget exceeds {MAX_WALL_BUDGET} seconds")
    return {"version": version, "rounds": rounds, "timeout_seconds": timeout,
            "agents": agents, "moderator": moderator, "max_calls": calls,
            "max_subprocess_calls": processes}


def stop_child(proc):
    if proc.poll() is None:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
    proc.wait(timeout=5)


def _adapter_json(argv, *, prompt, timeout_seconds, stage):
    """Invoke only a trusted configured argv. Discard raw diagnostic payloads."""
    inline = "{prompt}" in argv
    command = [prompt if arg == "{prompt}" else arg for arg in argv]
    executable = shutil.which(command[0])
    if executable is None:
        raise relay.RelayError(f"{stage}: configured executable is not available")
    if os.name == "nt" and executable.lower().endswith((".bat", ".cmd")):
        raise relay.RelayError("Windows batch shims are not supported; use a real executable or a trusted adapter")
    command[0] = executable
    # A provider stderr event is not a confirmed success, even on exit 0.
    # Both streams stay in private temporary files; neither diagnostic is printed.
    with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        if prompt is not None and not inline:
            stdin.write(prompt.encode("utf-8"))
        stdin.seek(0)
        proc = subprocess.Popen(command, stdin=stdin, stdout=stdout, stderr=stderr,
                                shell=False, start_new_session=os.name == "posix")
        deadline = time.monotonic() + timeout_seconds
        try:
            while proc.poll() is None:
                if os.fstat(stderr.fileno()).st_size:
                    raise relay.RelayError(f"{stage}: unexpected stderr; stopped for manual review")
                if os.fstat(stdout.fileno()).st_size > MAX_ADAPTER_OUTPUT:
                    raise relay.RelayError(f"{stage}: adapter output exceeds byte limit")
                if time.monotonic() >= deadline:
                    raise relay.RelayError(f"{stage}: command timed out")
                time.sleep(0.025)
            # Check at exit as well; a fast process can produce output between polls.
            if os.fstat(stderr.fileno()).st_size:
                raise relay.RelayError(f"{stage}: unexpected stderr; stopped for manual review")
            if proc.returncode != 0:
                raise relay.RelayError(f"{stage}: command exited {proc.returncode}")
            stdout.seek(0)
            raw = stdout.read(MAX_ADAPTER_OUTPUT + 1)
            if len(raw) > MAX_ADAPTER_OUTPUT:
                raise relay.RelayError(f"{stage}: adapter output exceeds byte limit")
            if not raw.strip():
                raise relay.RelayError(f"{stage}: empty adapter output")
            try:
                return json.loads(raw.decode("utf-8"), object_pairs_hook=relay.unique_pairs,
                                  parse_constant=_reject_json_constant)
            except (UnicodeError, ValueError, RecursionError, relay.RelayError):
                raise relay.RelayError(f"{stage}: invalid adapter JSON; stopped for manual review") from None
        finally:
            stop_child(proc)


def _reject_json_constant(_value):
    raise ValueError("invalid JSON constant")


def _ready(data):
    # Strict positive proof from the trusted status adapter. Missing, ambiguous,
    # non-boolean or extra fields are not interpreted as consent.
    return (isinstance(data, dict) and set(data) == STATUS_FIELDS
            and type(data["version"]) is int and data["version"] == 1
            and data["status"] == "ready" and data["authenticated"] is True
            and data["allowance_only"] is True and data["billing_disabled"] is True
            and isinstance(data["context"], str) and CONTEXT_HASH.fullmatch(data["context"]) is not None
            and data["warnings"] == [])


def _checked_status(agent, timeout_seconds, stage):
    data = _adapter_json(agent["preflight_argv"], prompt=None,
                         timeout_seconds=timeout_seconds, stage=stage)
    if not _ready(data):
        raise relay.RelayError(f"{stage}: account/quota/billing status not confirmed; stopped for manual review")
    return data["context"]


def run_agent(agent, prompt, timeout_seconds):
    """One bounded turn: positive status, confirmed response, positive status."""
    if "preflight_argv" not in agent:
        raise relay.RelayError("version 2 status adapter required; use manual operation")
    name = agent["name"]
    context = _checked_status(agent, timeout_seconds, f"{name} preflight")
    data = _adapter_json(agent["argv"], prompt=prompt,
                         timeout_seconds=timeout_seconds, stage=f"{name} turn")
    if (not isinstance(data, dict) or set(data) != TURN_FIELDS
            or type(data["version"]) is not int or data["version"] != 1
            or data["status"] != "completed" or data["warnings"] != []
            or data["context"] != context):
        raise relay.RelayError(f"{name} turn: completion not confirmed; stopped for manual review")
    response = data["response"]
    relay.check_text(response, f"{name} response")
    if _checked_status(agent, timeout_seconds, f"{name} postflight") != context:
        raise relay.RelayError(f"{name} postflight: account context changed; stopped for manual review")
    return response


def run_group(path, group_id, topic, body, plan):
    if plan.get("version") != 2:
        raise relay.RelayError("version 1 is dry-run/manual only; version 2 status adapters required")
    agents, moderator = plan["agents"], plan["moderator"]
    with relay.connect(path, initialize=True) as db:
        created = relay.group_create(db, group_id, topic, moderator["name"],
                                     {a["name"]: a["role"] for a in agents}, body)
        if not created["created"]:
            raise relay.RelayError("group already exists; use a fresh ID or continue manually")
        calls = 0
        # No shell, no command chosen by any participant; strict finite loop.
        for round_no in range(1, plan["rounds"] + 1):
            for agent in agents:
                prompt = relay.group_prompt(db, group_id, agent["name"])["prompt"]
                prompt += f"\nThis is discussion round {round_no} of {plan['rounds']}. Provide evidence/reasoning, not commands."
                response = run_agent(agent, prompt, plan["timeout_seconds"])
                relay.group_post(db, group_id, f"r{round_no}.{agent['name']}", agent["name"], response)
                calls += 1
        prompt = relay.group_prompt(db, group_id, moderator["name"])["prompt"]
        prompt += ("\nSynthesize the discussion as the moderator. Distinguish agreed findings, "
                   "uncertainties, dissent, and a proposed next step. Do not claim consensus "
                   "or proof where there is none.")
        response = run_agent(moderator, prompt, plan["timeout_seconds"])
        relay.group_post(db, group_id, "final-conclusion", moderator["name"], response, conclude=True)
        return {"group": group_id, "closed": True, "calls": calls + 1}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True, help="trusted human-authored JSON config, never an AI message")
    p.add_argument("--db", default="agent-relay.sqlite3")
    p.add_argument("--group", required=True)
    p.add_argument("--topic", required=True)
    b = p.add_mutually_exclusive_group(required=True)
    b.add_argument("--body")
    b.add_argument("--body-file")
    p.add_argument("--run", action="store_true", help="explicitly execute configured local commands")
    args = p.parse_args(argv)
    try:
        plan = validate_config(json.loads(relay.read_bounded(args.config, MAX_CONFIG), object_pairs_hook=relay.unique_pairs))
        body = args.body if args.body is not None else relay.read_bounded(args.body_file, relay.MAX_TEXT)
        relay.check_id(args.group, "group")
        relay.check_text(args.topic, "topic")
        if len(args.topic.encode("utf-8")) > 512:
            raise relay.RelayError("topic exceeds 512 UTF-8 bytes")
        relay.check_text(body, "kickoff")
        if not args.run:
            relay.output({"dry_run": True, "group": args.group, "rounds": plan["rounds"],
                          "max_calls": plan["max_calls"], "max_subprocess_calls": plan["max_subprocess_calls"],
                          "timeout_seconds": plan["timeout_seconds"],
                          "worst_case_turn_budget_seconds": plan["max_subprocess_calls"] * plan["timeout_seconds"],
                          "status_adapters_configured": plan["version"] == 2,
                          "agents": [{"name": a["name"], "role": a["role"]} for a in plan["agents"]],
                          "moderator": plan["moderator"]["name"],
                          "note": ("No database changed or command executed. Inspect the trusted adapters before using --run."
                                   if plan["version"] == 2 else
                                   "Version 1 is dry-run/manual only; no confirmed status adapters. --run will refuse.")})
            return 0
        relay.output(run_group(args.db, args.group, args.topic, body, plan))
        return 0
    except (relay.RelayError, OSError, UnicodeError, subprocess.SubprocessError,
            ValueError, RecursionError, sqlite3.Error) as exc:
        detail = str(exc) if isinstance(exc, relay.RelayError) else type(exc).__name__
        print(f"roundtable: {detail}; if a discussion began, inspect it with group-view", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("roundtable: interrupted; inspect any partial discussion", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
