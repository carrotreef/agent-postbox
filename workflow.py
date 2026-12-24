#!/usr/bin/env python3
"""Opt-in, fail-closed discussion-to-mailbox proposals. No task executor."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import agent_relay as relay
import roundtable

PLAN_EVENT = "workflow-plan-v1"
FINAL_EVENT = "workflow-final-v1"
REACT_START = "workflow-react-start-v1"
MANUAL_MODE = "human_reviewed_manual_bridge"
SENSITIVE = re.compile(r"(?i)(?:bearer\s|authorization\s*[:=]|(?:api[_ -]?key|password|passwd|secret|credential|token)\s*[:=]|-----BEGIN|https?://[^/\s]+:[^/\s]+@|\b(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]{8,})")
MAX_TASKS = 6
KEY = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _bad_constant(_value):
    raise ValueError("invalid JSON constant")


def parse_json(data, label):
    try:
        return json.loads(data, object_pairs_hook=relay.unique_pairs, parse_constant=_bad_constant)
    except (ValueError, RecursionError, relay.RelayError):
        raise relay.RelayError(f"{label}: invalid JSON") from None


def bounded(value, field, limit):
    relay.check_text(value, field)
    if len(value.encode("utf-8")) > limit:
        raise relay.RelayError(f"{field}: exceeds workflow byte limit")
    return value


def validate(data):
    if (not isinstance(data, dict) or set(data) != {"version", "roundtable", "dispatch"}
            or type(data["version"]) is not int or data["version"] != 1):
        raise relay.RelayError("invalid workflow config")
    plan = roundtable.validate_config(data["roundtable"])
    if plan["version"] != 2 or not 2 <= plan["rounds"] <= 3:
        raise relay.RelayError("workflow requires status-gated v2 and 2-3 discussion rounds")
    dispatch = data["dispatch"]
    if not isinstance(dispatch, dict) or set(dispatch) != {"allowed_recipients", "max_tasks"}:
        raise relay.RelayError("invalid dispatch config")
    allowed = dispatch["allowed_recipients"]
    if not isinstance(allowed, list) or not 2 <= len(allowed) <= MAX_TASKS:
        raise relay.RelayError("allow 2-6 assigned participants")
    allowed = [relay.check_id(name, "recipient") for name in allowed]
    participants = {agent["name"] for agent in plan["agents"]}
    if any(len("wf-react." + name) > 128 for name in participants):
        raise relay.RelayError("participant name exceeds workflow event ID limit")
    if len(set(allowed)) != len(allowed) or not set(allowed) <= participants:
        raise relay.RelayError("allowlist must contain unique assigned participants, not moderator")
    limit = dispatch["max_tasks"]
    if type(limit) is not int or not 2 <= limit <= len(allowed):
        raise relay.RelayError("max_tasks must be 2 through allowlist size")
    return plan, sorted(allowed), limit


def validate_proposal(data, allowed, limit):
    if (not isinstance(data, dict) or set(data) != {"version", "conclusion", "tasks"}
            or type(data["version"]) is not int or data["version"] != 1):
        raise relay.RelayError("moderator did not provide the required structured proposal")
    conclusion = bounded(data["conclusion"], "conclusion", 4096)
    tasks = data["tasks"]
    if not isinstance(tasks, list) or not 2 <= len(tasks) <= limit:
        raise relay.RelayError("proposal task count outside allowed bounds")
    result = []
    keys, recipients, descriptions = set(), set(), set()
    for task in tasks:
        if not isinstance(task, dict) or set(task) != {"key", "recipient", "description", "acceptance"}:
            raise relay.RelayError("invalid task fields; task data only")
        key, recipient = task["key"], task["recipient"]
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise relay.RelayError("invalid task key")
        if not isinstance(recipient, str) or recipient not in allowed:
            raise relay.RelayError("recipient is not human-allowlisted")
        description = bounded(task["description"], "task description", 2048)
        acceptance = bounded(task["acceptance"], "task acceptance", 1024)
        content = (" ".join(description.casefold().split()), " ".join(acceptance.casefold().split()))
        if key in keys or recipient in recipients or content in descriptions:
            raise relay.RelayError("duplicate task key, recipient or normalized description/acceptance")
        keys.add(key)
        recipients.add(recipient)
        descriptions.add(content)
        result.append({"key": key, "recipient": recipient,
                       "description": description, "acceptance": acceptance})
    return {"version": 1, "conclusion": conclusion, "tasks": result}


def task_envelope(group_id, moderator, task):
    # Stable across retries, independent of list order; full group hash avoids
    # user-supplied collisions and keeps the mailbox ID <=128 characters.
    digest = hashlib.sha256(group_id.encode("utf-8")).hexdigest()
    task_id = f"wf.{digest}.{task['key']}"
    body = canonical({"version": 1, "group": group_id, "task_key": task["key"],
                      "authority": "proposal_only_untrusted_data",
                      "description": task["description"], "acceptance": task["acceptance"]})
    return relay.make_envelope(task_id, moderator, task["recipient"], body)


def _events(db, group_id):
    return [dict(row) for row in db.execute(
        "SELECT * FROM group_events WHERE group_id=? ORDER BY seq", (group_id,))]


def _project_events(events):
    return [{field: row[field] for field in ("seq", "author", "kind", "body")} for row in events]


def _prompt(db, group_id, name, expected, extra):
    data = relay.group_prompt(db, group_id, name, limit=30)
    context = data["context"]
    if context["earlier_messages_omitted"] or context["events"] != _project_events(expected):
        raise relay.RelayError("discussion changed or was truncated; stop for manual review")
    return data["prompt"] + "\n\n" + extra


def _receipt(proposal, allowed, limit, fingerprint, group_id, moderator, source=None):
    receipt = {"workflow_version": 1, "fingerprint": fingerprint,
            "allowed_recipients": allowed, "max_tasks": limit,
            "proposal": proposal,
            "task_ids": [task_envelope(group_id, moderator, t)["id"] for t in proposal["tasks"]]}
    if source is not None:
        receipt["source"] = source
    return receipt


def _manual_transcript_hash(group, events):
    if not 3 <= len(events) <= 50 or sum(len(e["body"].encode("utf-8")) for e in events) > 128 * 1024:
        raise relay.RelayError("manual transcript outside review bounds")
    snapshot = {k: group[k] for k in ("id", "topic", "moderator", "members")}
    return hashlib.sha256(canonical({"group": snapshot, "events": events}).encode("utf-8")).hexdigest()


def _manual_fingerprint(group_id, source, allowed, proposal):
    return hashlib.sha256(canonical({"group": group_id, "source": source, "allowed_recipients": allowed,
                                    "proposal": proposal}).encode("utf-8")).hexdigest()


def _manual_source_valid(source):
    return (isinstance(source, dict) and set(source) == {"mode", "transcript_sha256", "proposal_sha256"}
            and source["mode"] == MANUAL_MODE and all(isinstance(source[k], str) and DIGEST.fullmatch(source[k])
                      for k in ("transcript_sha256", "proposal_sha256")))


def _receipt_tasks(db, group, event, expected_fingerprint=None):
    receipt = parse_json(event["body"], "workflow receipt")
    fields = {"workflow_version", "fingerprint", "allowed_recipients", "max_tasks", "proposal", "task_ids"}
    if (not isinstance(receipt, dict)
            or set(receipt) not in (fields, fields | {"source"})
            or type(receipt["workflow_version"]) is not int or receipt["workflow_version"] != 1
            or not isinstance(receipt["fingerprint"], str) or not DIGEST.fullmatch(receipt["fingerprint"])):
        raise relay.RelayError("unrecognized workflow receipt")
    if expected_fingerprint is not None and receipt["fingerprint"] != expected_fingerprint:
        raise relay.RelayError("existing group belongs to a different workflow request")
    allowed, limit = receipt["allowed_recipients"], receipt["max_tasks"]
    if (not isinstance(allowed, list) or not 2 <= len(allowed) <= MAX_TASKS
            or any(not isinstance(a, str) or a not in group["members"] or a == group["moderator"]
                   for a in allowed)
            or len(set(allowed)) != len(allowed)
            or type(limit) is not int or not 2 <= limit <= len(allowed)):
        raise relay.RelayError("invalid receipt authorization metadata")
    proposal = validate_proposal(receipt["proposal"], allowed, limit)
    if "source" in receipt:
        source = receipt["source"]
        prior = [r for r in _events(db, group["id"]) if r["seq"] < event["seq"]]
        if (not _manual_source_valid(source) or limit != len(allowed)
                or source["transcript_sha256"] != _manual_transcript_hash(group, prior)
                or receipt["fingerprint"] != _manual_fingerprint(group["id"], source, allowed, proposal)):
            raise relay.RelayError("manual receipt no longer matches the reviewed plan/transcript")
    envelopes = [task_envelope(group["id"], group["moderator"], t) for t in proposal["tasks"]]
    if receipt["task_ids"] != [e["id"] for e in envelopes]:
        raise relay.RelayError("receipt task IDs do not match")
    tasks = []
    now = time.time()
    for e in envelopes:
        row = relay.get_row(db, e["id"])
        if any(row[k] != e[k] for k in relay.FIELDS):
            raise relay.RelayError("receipt does not match mailbox contents")
        tasks.append({"id": e["id"], "recipient": e["recipient"], "status": row["status"],
                      "attempts": row["attempts"], "key": e["id"].rsplit(".", 1)[-1],
                      "lease_expired": (row["status"] == "claimed" and row["lease_until"] is not None
                                        and row["lease_until"] <= now)})
    return tasks


def _plan(db, group_id, fingerprint=None):
    group = relay.get_group(db, group_id)
    rows = _events(db, group_id)
    plan = next((r for r in rows if r["event_id"] == PLAN_EVENT), None)
    if plan is None or plan["kind"] != "message" or plan["author"] != group["moderator"]:
        raise relay.RelayError("existing group has no completed workflow plan; manual review, no automatic resume")
    tasks = _receipt_tasks(db, group, plan, fingerprint)
    final = next((r for r in rows if r["event_id"] == FINAL_EVENT), None)
    if group["closed"] and (final is None or final["kind"] != "conclusion"
                             or final["author"] != group["moderator"] or rows[-1] != final):
        raise relay.RelayError("workflow closed outside the verified finalization route; manual review")
    return group, tasks, rows


def _existing(db, group_id, fingerprint=None):
    db.execute("BEGIN")
    try:
        group, tasks, _ = _plan(db, group_id, fingerprint)
        phase = "closed" if group["closed"] else (
            "terminal_review" if all(t["status"] in ("done", "failed") for t in tasks) else "working")
        return {"group": group_id, "closed": group["closed"], "phase": phase,
                "created": False, "tasks": [{k: v for k, v in t.items() if k != "key"} for t in tasks]}
    finally:
        db.execute("ROLLBACK")


def _public_summary(raw):
    # Raw worker result stays in the mailbox. Only opt-in, bounded structured
    # summaries can enter the shared conversation. This is not a secret scanner.
    try:
        data = parse_json(raw, "worker result")
        if (not isinstance(data, dict) or set(data) != {"version", "share_in_group", "public_summary"}
                or type(data["version"]) is not int or data["version"] != 1
                or data["share_in_group"] is not True):
            return None
        value = bounded(data["public_summary"], "public summary", 1024)
        if SENSITIVE.search(value) or any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
            return None
        return value
    except (relay.RelayError, TypeError):
        return None


def _status_events(db, group_id, tasks):
    result = []
    for t in tasks:
        if t["status"] not in relay.STATUSES:
            raise relay.RelayError("unknown mailbox status")
        if t["status"] not in ("done", "failed"):
            continue
        row = relay.get_row(db, t["id"])
        summary = _public_summary(row["result"])
        kind = t["status"] if summary is not None else "blocked"
        event = {"done": "TASK_DONE", "failed": "TASK_FAILED", "blocked": "BLOCKED"}[kind]
        event_id = f"wf-status.{t['key']}.{kind}"
        body = canonical({"version": 1, "event": event, "task_id": t["id"],
                          "recipient": t["recipient"], "status": t["status"],
                          "public_summary": summary if summary is not None else
                              "Worker result not approved/safe for group sharing; review privately."})
        result.append((event_id, body, t, kind))
    return result


def _require_synced(db, group, tasks, rows):
    if any(t["status"] not in ("done", "failed") for t in tasks):
        raise relay.RelayError("pending or claimed tasks remain; review only after terminal state")
    actual = {r["event_id"]: r for r in rows}
    expected = _status_events(db, group["id"], tasks)
    expected_ids = {item[0] for item in expected}
    if any(event_id.startswith("wf-status.") and event_id not in expected_ids for event_id in actual):
        raise relay.RelayError("unrecognized workflow status event; manual review")
    for event_id, body, _, _ in expected:
        row = actual.get(event_id)
        if row is None or row["kind"] != "message" or row["author"] != group["moderator"] or row["body"] != body:
            raise relay.RelayError("terminal task results must be synchronized before reaction/finalization")
    return expected


def sync_status(db, group_id):
    with relay.write(db):
        group, tasks, rows = _plan(db, group_id)
        existing = {r["event_id"]: r for r in rows}
        actual = _status_events(db, group_id, tasks)
        expected_ids = {item[0] for item in actual}
        if any(event_id.startswith("wf-status.") and event_id not in expected_ids for event_id in existing):
            raise relay.RelayError("unrecognized workflow status event; manual review")
        added = []
        for event_id, body, _, _ in actual:
            old = existing.get(event_id)
            if old is not None:
                if old["body"] != body or old["kind"] != "message" or old["author"] != group["moderator"]:
                    raise relay.RelayError("status event collision; manual review")
                continue
            if group["closed"]:
                raise relay.RelayError("closed workflow has missing status events; manual review")
            db.execute("""INSERT INTO group_events(group_id,event_id,author,kind,body,created_at)
                          VALUES(?,?,?,?,?,?)""", (group_id, event_id, group["moderator"],
                                                   "message", body, time.time()))
            added.append(event_id)
        return {"group": group_id, "added": added, "terminal": len(actual),
                "expired_claims": sum(t["lease_expired"] for t in tasks),
                "total": len(tasks), "closed": group["closed"]}


def watch_status(db, group_id, timeout_seconds, interval_seconds, *, clock=None, sleep=None):
    """Bounded, local-only status synchronization. Never invokes adapters."""
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 300:
        raise relay.RelayError("watch timeout must be an integer from 1 through 300 seconds")
    if type(interval_seconds) is not int or not 1 <= interval_seconds <= 10:
        raise relay.RelayError("watch interval must be an integer from 1 through 10 seconds")
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    deadline = clock() + timeout_seconds
    added = []
    seen = set()
    old_busy = db.execute("PRAGMA busy_timeout").fetchone()[0]
    try:
        while True:
            # A busy database must not turn a short watch into a long wait.
            # On SQL failure, the normal fail-closed path stops (no retries).
            remaining = max(0, deadline - clock())
            busy_ms = max(1, min(old_busy, int(remaining * 1000)))
            db.execute(f"PRAGMA busy_timeout={busy_ms:d}")
            result = sync_status(db, group_id)
            for event_id in result["added"]:
                if event_id not in seen:
                    seen.add(event_id)
                    added.append(event_id)
            pending = result["total"] - result["terminal"]
            report = {"group": group_id, "added": added, "terminal": result["terminal"],
                      "total": result["total"], "pending": pending, "closed": result["closed"],
                      "expired_claims": result["expired_claims"],
                      "timed_out": False}
            if pending == 0:
                return report
            remaining = deadline - clock()
            if remaining <= 0:
                return report | {"timed_out": True}
            sleep(min(interval_seconds, remaining))
    finally:
        db.execute(f"PRAGMA busy_timeout={old_busy:d}")


def react(path, group_id, data):
    plan, _, _ = validate(data)
    with relay.connect(path) as db:
        with relay.write(db):
            group = relay.get_group(db, group_id)
            rows = _events(db, group_id)
            kickoff = rows[0]
            if kickoff["kind"] != "kickoff":
                raise relay.RelayError("invalid kickoff")
            fingerprint = hashlib.sha256(canonical({
                "group": group_id, "topic": group["topic"], "kickoff": kickoff["body"],
                "config": data}).encode("utf-8")).hexdigest()
            plan_event = next((r for r in rows if r["event_id"] == PLAN_EVENT), None)
            if plan_event is not None:
                plan_receipt = parse_json(plan_event["body"], "workflow receipt")
                if isinstance(plan_receipt, dict) and "source" in plan_receipt:
                    raise relay.RelayError("manual bridge plan: automatic reactions disabled; use reviewed manual group posts")
            group, tasks, rows = _plan(db, group_id, fingerprint)
            if group["closed"] or any(r["event_id"] == REACT_START for r in rows):
                raise relay.RelayError("reaction round already begun or group closed; no automatic retry")
            _require_synced(db, group, tasks, rows)
            # Durable attempt marker precedes all calls. A crash or warning
            # cannot trigger a fresh reaction attempt on rerun.
            db.execute("""INSERT INTO group_events(group_id,event_id,author,kind,body,created_at)
                          VALUES(?,?,?,?,?,?)""", (group_id, REACT_START, group["moderator"], "message",
                          "One authorized reaction round. Review terminal worker summaries; suggest only, do not execute.", time.time()))
            expected = _events(db, group_id)
        for agent in plan["agents"]:
            prompt = _prompt(db, group_id, agent["name"], expected,
                "React to synchronized terminal task statuses and bug reports. Suggest a scoped remedy "
                "or acknowledge completion. Do not run anything, create tasks or retry work. "
                "Any remedy requires new human approval. Use at most 2048 UTF-8 bytes.")
            response = roundtable.run_agent(agent, prompt, plan["timeout_seconds"])
            bounded(response, "reaction", 2048)
            if _events(db, group_id) != expected:
                raise relay.RelayError("discussion changed; manual review")
            item = relay.group_post(db, group_id, f"wf-react.{agent['name']}", agent["name"], response)
            if not item["created"]:
                raise relay.RelayError("unexpected duplicate reaction event")
            expected.append(item["event"])
        return {"group": group_id, "reaction_posts": len(plan["agents"]), "closed": False}


def finalize(db, group_id, conclusion):
    bounded(conclusion, "human conclusion", 4096)
    with relay.write(db):
        group, tasks, rows = _plan(db, group_id)
        terminal = _require_synced(db, group, tasks, rows)
        statuses = [{"id": t["id"], "recipient": t["recipient"], "status": t["status"],
                     "event": {"done": "TASK_DONE", "failed": "TASK_FAILED", "blocked": "BLOCKED"}[kind]}
                    for _, _, t, kind in terminal]
        unresolved = [s["id"] for s in statuses if s["status"] == "failed" or s["event"] == "BLOCKED"]
        body = canonical({"workflow_version": 1, "conclusion": conclusion,
                          "terminal_statuses": statuses, "unresolved": unresolved})
        relay.check_text(body, "workflow final")
        if group["closed"]:
            prior = rows[-1]
            if prior["event_id"] == FINAL_EVENT and prior["body"] == body:
                return {"group": group_id, "closed": True, "created": False, "unresolved": unresolved}
            raise relay.RelayError("group already finalized differently")
        db.execute("""INSERT INTO group_events(group_id,event_id,author,kind,body,created_at)
                      VALUES(?,?,?,?,?,?)""", (group_id, FINAL_EVENT, group["moderator"], "conclusion", body, time.time()))
        db.execute("UPDATE groups SET closed=1 WHERE id=?", (group_id,))
        return {"group": group_id, "closed": True, "created": True, "unresolved": unresolved}


def dispatch_atomically(db, group_id, expected, moderator, proposal, allowed, limit, fingerprint, source=None):
    """Publish every task and plan together, keeping discussion open."""
    proposal = validate_proposal(proposal, allowed, limit)
    envelopes = [task_envelope(group_id, moderator, t) for t in proposal["tasks"]]
    receipt = _receipt(proposal, allowed, limit, fingerprint, group_id, moderator, source)
    body = canonical(receipt)
    relay.check_text(body, "workflow receipt")
    with relay.write(db):
        group = relay.get_group(db, group_id)
        if (group["closed"] or group["moderator"] != moderator or _events(db, group_id) != expected
                or any(r not in group["members"] or r == moderator for r in allowed)):
            raise relay.RelayError("discussion or authorization changed; no dispatch")
        if source is not None and (not _manual_source_valid(source)
                or source["transcript_sha256"] != _manual_transcript_hash(group, expected)
                or fingerprint != _manual_fingerprint(group_id, source, allowed, proposal)):
            raise relay.RelayError("manual review snapshot changed; no dispatch")
        # Reject *all* collisions, even identical pre-existing messages. Only a
        # verified completed receipt permits idempotent replay.
        for e in envelopes:
            if db.execute("SELECT 1 FROM messages WHERE id=?", (e["id"],)).fetchone():
                raise relay.RelayError("workflow task ID collision; no dispatch")
        now = time.time()
        for e in envelopes:
            db.execute("""INSERT INTO messages(id,sender,recipient,body,reply_to,created_at,updated_at)
                          VALUES(?,?,?,?,?,?,?)""",
                       (*[e[k] for k in relay.FIELDS], now, now))
        db.execute("""INSERT INTO group_events(group_id,event_id,author,kind,body,created_at)
                      VALUES(?,?,?,?,?,?)""", (group_id, PLAN_EVENT, moderator, "message", body, now))
    return {"group": group_id, "closed": False, "phase": "working", "created": True,
            "tasks": [{"id": e["id"], "recipient": e["recipient"], "status": "pending",
                       "attempts": 0, "lease_expired": False} for e in envelopes]}


def import_plan(db, group_id, raw, allowed, *, confirm=False, review_hash=None):
    """Review a real human-transferred transcript/JSON without provider calls."""
    relay.check_id(group_id, "group")
    if (not isinstance(allowed, list) or not 2 <= len(allowed) <= MAX_TASKS
            or any(not isinstance(a, str) for a in allowed) or len(set(allowed)) != len(allowed)):
        raise relay.RelayError("manual import requires 2-6 unique allowlisted participants")
    allowed = sorted(relay.check_id(a, "recipient") for a in allowed)
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= relay.MAX_TEXT:
        raise relay.RelayError("manual proposal file outside byte limit")
    if confirm and (not isinstance(review_hash, str) or not DIGEST.fullmatch(review_hash)):
        raise relay.RelayError("confirmation requires the review_hash returned by preview")
    if not confirm and review_hash is not None:
        raise relay.RelayError("--review-hash requires --confirm")
    try:
        proposal = validate_proposal(parse_json(raw.decode("utf-8"), "manual moderator proposal"), allowed, len(allowed))
    except UnicodeError:
        raise relay.RelayError("manual proposal must be UTF-8 JSON") from None
    raw_hash = hashlib.sha256(raw).hexdigest()
    # Snapshot without a write. Atomic dispatch repeats the exact checked
    # event and member snapshot under an immediate transaction.
    db.execute("BEGIN")
    try:
        group = relay.get_group(db, group_id)
        rows = _events(db, group_id)
        if group["closed"]:
            raise relay.RelayError("manual import requires an open group")
        if any(a not in group["members"] or a == group["moderator"] for a in allowed):
            raise relay.RelayError("manual recipient is not an assigned non-moderator participant")
        existing = next((r for r in rows if r["event_id"] == PLAN_EVENT), None)
        prefix = [r for r in rows if r["seq"] < existing["seq"]] if existing else rows
        authors = {r["author"] for r in prefix if r["kind"] == "message" and r["author"] in allowed}
        if len(authors) < 2 or any(t["recipient"] not in authors for t in proposal["tasks"]):
            raise relay.RelayError("manual import requires actual prior messages from at least two authorized task recipients")
        source = {"mode": MANUAL_MODE, "transcript_sha256": _manual_transcript_hash(group, prefix),
                  "proposal_sha256": raw_hash}
        fingerprint = _manual_fingerprint(group_id, source, allowed, proposal)
        if confirm and review_hash != fingerprint:
            raise relay.RelayError("review hash mismatch: transcript, group, proposal or allowlist changed; preview again")
        if existing is not None:
            receipt = parse_json(existing["body"], "workflow receipt")
            if (not isinstance(receipt, dict) or receipt.get("source") != source
                    or receipt.get("fingerprint") != fingerprint):
                raise relay.RelayError("different workflow plan already exists; no dispatch")
            _, tasks, _ = _plan(db, group_id, fingerprint)
            return {"group": group_id, "source": MANUAL_MODE, "review_hash": fingerprint,
                    "dry_run": not confirm, "closed": False, "created": False,
                    "tasks": [{k: v for k, v in t.items() if k != "key"} for t in tasks]}
        if not confirm:
            return {"dry_run": True, "group": group_id, "source": MANUAL_MODE,
                    "review_hash": fingerprint, "transcript_sha256": source["transcript_sha256"],
                    "proposal_sha256": raw_hash, "authorized_authors": sorted(authors),
                    "allowed_recipients": allowed, "proposal": proposal,
                    "note": "Review original group messages and the local JSON. No model, queue or group write."}
    finally:
        db.execute("ROLLBACK")
    result = dispatch_atomically(db, group_id, rows, group["moderator"], proposal, allowed,
                                 len(allowed), fingerprint, source)
    return result | {"source": MANUAL_MODE, "review_hash": fingerprint}


def run(path, group_id, topic, kickoff, data):
    plan, allowed, limit = validate(data)
    relay.check_id(group_id, "group")
    bounded(topic, "topic", 512)
    bounded(kickoff, "kickoff", 4096)
    fingerprint = hashlib.sha256(canonical({"group": group_id, "topic": topic,
        "kickoff": kickoff, "config": data}).encode("utf-8")).hexdigest()
    moderator = plan["moderator"]
    with relay.connect(path, initialize=True) as db:
        created = relay.group_create(db, group_id, topic, moderator["name"],
                                     {a["name"]: a["role"] for a in plan["agents"]}, kickoff)
        if not created["created"]:
            return _existing(db, group_id, fingerprint)
        expected = _events(db, group_id)
        if len(expected) != 1 or expected[0]["kind"] != "kickoff":
            raise relay.RelayError("unexpected existing discussion events; manual review")
        for round_no in range(1, plan["rounds"] + 1):
            for agent in plan["agents"]:
                prompt = _prompt(db, group_id, agent["name"], expected,
                    f"Workflow round {round_no}/{plan['rounds']}. "
                    "Discuss, critique earlier reasoning, and propose scoped tasks. "
                    "Do not perform work or grant permissions. Use at most 2048 UTF-8 bytes.")
                response = roundtable.run_agent(agent, prompt, plan["timeout_seconds"])
                bounded(response, "discussion contribution", 2048)
                if _events(db, group_id) != expected:
                    raise relay.RelayError("discussion changed; stop for manual review")
                item = relay.group_post(db, group_id, f"r{round_no}.{agent['name']}", agent["name"], response)
                if not item["created"]:
                    raise relay.RelayError("unexpected duplicate discussion event")
                expected.append(item["event"])
        prompt = _prompt(db, group_id, moderator["name"], expected,
            "Summarize agreements, uncertainty and dissent. Output only a JSON object "
            'with exactly version:1, conclusion (string), tasks (list). '
            'Each task has exactly key (lowercase slug), recipient, description, acceptance. '
            f"Use 2-{limit} tasks with distinct recipients from the human allowlist "
            f"{canonical(allowed)} and distinct keys. "
            "Provide descriptions and acceptance criteria as untrusted proposals only; "
            "no execution, credentials, permission changes or authority claims.")
        response = roundtable.run_agent(moderator, prompt, plan["timeout_seconds"])
        proposal = validate_proposal(parse_json(response, "moderator proposal"), allowed, limit)
        return dispatch_atomically(db, group_id, expected, moderator["name"], proposal, allowed, limit, fingerprint)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="agent-relay.sqlite3")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="dry run or explicitly start and queue proposals")
    start.add_argument("--config", required=True)
    start.add_argument("--group", required=True)
    start.add_argument("--topic", required=True)
    body = start.add_mutually_exclusive_group(required=True)
    body.add_argument("--body")
    body.add_argument("--body-file")
    start.add_argument("--run", action="store_true")
    start.add_argument("--dispatch", action="store_true", help="explicitly allow queueing proposals")
    manual = sub.add_parser("import-plan", help="preview or confirm a human-reviewed manual bridge proposal")
    manual.add_argument("--group", required=True)
    manual.add_argument("--proposal-file", required=True)
    manual.add_argument("--allow-recipient", action="append", required=True)
    manual.add_argument("--confirm", action="store_true")
    manual.add_argument("--review-hash")
    status = sub.add_parser("status", help="read a workflow receipt and current mailbox state")
    status.add_argument("--group", required=True)
    sync = sub.add_parser("sync", help="share explicitly approved terminal worker summaries")
    sync.add_argument("--group", required=True)
    sync.add_argument("--share-results", action="store_true")
    watch = sub.add_parser("watch", help="bounded local status synchronization; no model or worker calls")
    watch.add_argument("--group", required=True)
    watch.add_argument("--share-results", action="store_true")
    watch.add_argument("--timeout-seconds", type=int, required=True)
    watch.add_argument("--interval-seconds", type=int, required=True)
    reaction = sub.add_parser("react", help="one bounded status reaction round")
    reaction.add_argument("--group", required=True)
    reaction.add_argument("--config", required=True)
    reaction.add_argument("--run", action="store_true")
    final = sub.add_parser("finalize", help="human-approved closure after synchronized terminal tasks")
    final.add_argument("--group", required=True)
    final.add_argument("--conclusion", required=True)
    final.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "import-plan":
            if args.proposal_file == "-":
                raise relay.RelayError("manual import requires a retained local proposal file, not stdin")
            with Path(args.proposal_file).open("rb") as file:
                raw = file.read(relay.MAX_TEXT + 1)
            with relay.connect(args.db) as db:
                relay.output(import_plan(db, args.group, raw, args.allow_recipient,
                                         confirm=args.confirm, review_hash=args.review_hash))
            return 0
        if args.command == "status":
            with relay.connect(args.db) as db:
                relay.output(_existing(db, args.group))
            return 0
        if args.command == "sync":
            if not args.share_results:
                raise relay.RelayError("--share-results required")
            with relay.connect(args.db) as db:
                relay.output(sync_status(db, args.group))
            return 0
        if args.command == "watch":
            if not args.share_results:
                raise relay.RelayError("--share-results required")
            with relay.connect(args.db) as db:
                result = watch_status(db, args.group, args.timeout_seconds, args.interval_seconds)
            relay.output(result)
            return 3 if result["timed_out"] else 0
        if args.command == "finalize":
            if not args.confirm:
                raise relay.RelayError("--confirm required")
            with relay.connect(args.db) as db:
                relay.output(finalize(db, args.group, args.conclusion))
            return 0
        data = parse_json(relay.read_bounded(args.config, roundtable.MAX_CONFIG), "workflow config")
        if args.command == "react":
            if not args.run:
                raise relay.RelayError("--run required for reaction round")
            relay.output(react(args.db, args.group, data))
            return 0
        plan, allowed, limit = validate(data)
        relay.check_id(args.group, "group")
        bounded(args.topic, "topic", 512)
        kickoff = bounded(args.body if args.body is not None else
                          relay.read_bounded(args.body_file, 4096), "kickoff", 4096)
        if args.run != args.dispatch:
            raise relay.RelayError("automatic workflow requires both --run and --dispatch")
        if not args.run:
            relay.output({"dry_run": True, "group": args.group, "rounds": plan["rounds"],
                          "allowed_recipients": allowed, "max_tasks": limit,
                          "max_calls": plan["max_calls"], "max_subprocess_calls": plan["max_subprocess_calls"],
                          "optional_reaction_calls": len(plan["agents"]),
                          "note": "No commands, database or tasks created. Review adapters and scope first."})
        else:
            relay.output(run(args.db, args.group, args.topic, kickoff, data))
        return 0
    except (relay.RelayError, sqlite3.Error, OSError, ValueError, UnicodeError,
            RecursionError, subprocess.SubprocessError) as exc:
        detail = str(exc) if isinstance(exc, relay.RelayError) else type(exc).__name__
        print(f"workflow: {detail}; no automatic retry; inspect group/status", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("workflow: interrupted; inspect group/status before manual recovery", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
