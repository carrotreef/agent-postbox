"""Bounded evidence gate for one fixed synthetic quantity test, with no model calls."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import agent_relay as relay
import local_offline as local

MODERATOR="evidence-controller"
BUILDER="builder"
VERIFIER="verifier"
ROLES={BUILDER:"builder",VERIFIER:"independent-verifier"}
TOPIC="Synthetic evidence acceptance"
KICKOFF="For integer quantity allowed from 1 through 10, inspect a JSON test for quantity 11 and its expected validity."
TASK="synthetic-quantity-11"
ACCEPTANCE="quantity-inclusive-1-10-v1"
ARTIFACT="quantity-boundary-case"
PLAN={"evidence_version":1,"task_ref":TASK,"acceptance_ref":ACCEPTANCE,
      "artifact_id":ARTIFACT,"content_type":"application/json","max_revisions":2}
MAX_BYTES=1024
PREFIX="local-turn.evidence."
FINAL="local-turn.final"


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify_bytes(raw):
    """Blind first pass: only bytes plus the fixed acceptance contract, no prior verdict."""
    fields=False; quantity=False; expected=False
    try:
        if not isinstance(raw,bytes) or not 1<=len(raw)<=MAX_BYTES:raise ValueError
        item=json.loads(raw.decode("utf-8"),object_pairs_hook=relay.unique_pairs)
        fields=(isinstance(item,dict) and set(item)=={"id","quantity","expected"}
                and isinstance(item["id"],str) and bool(relay.IDENTIFIER.fullmatch(item["id"]))
                and type(item["quantity"]) is int and item["expected"] in ("valid","invalid"))
        if fields:
            quantity=item["quantity"]==11
            expected=item["expected"]==("valid" if 1<=item["quantity"]<=10 else "invalid")
    except (UnicodeError,ValueError,TypeError,relay.RelayError):
        pass
    passed=fields and quantity and expected
    return {"passed":passed,"checks":{"fields":fields,"quantity_is_11":quantity,"expected_matches_rule":expected}}


def artifact(content,revision,previous=None):
    if type(revision) is not int or revision not in (1,2):
        raise relay.RelayError("revision must be 1 or 2")
    relay.check_text(content,"artifact content")
    raw=content.encode("utf-8")
    if len(raw)>MAX_BYTES:raise relay.RelayError("artifact exceeds 1024 UTF-8 bytes")
    if (revision==1 and previous is not None) or (revision==2 and not isinstance(previous,dict)):
        raise relay.RelayError("revision needs its exact predecessor")
    return {"artifact_id":ARTIFACT,"revision":revision,"sha256":digest(raw),"byte_length":len(raw),
            "content_type":"application/json","task_ref":TASK,"acceptance_ref":ACCEPTANCE,
            "content_utf8":content,"supersedes":previous}


def verdict_for(item):
    return {"artifact_id":ARTIFACT,"revision":item["revision"],"sha256":item["sha256"],
            "acceptance_ref":ACCEPTANCE,**verify_bytes(item["content_utf8"].encode("utf-8"))}


def objection_for(item):
    return {"artifact_id":ARTIFACT,"revision":item["revision"],"sha256":item["sha256"],
            "objection_id":PREFIX+"objection."+str(item["revision"]),"reason":"Acceptance check failed"}


def final_for(item):
    return {"artifact_id":ARTIFACT,"revision":item["revision"],"sha256":item["sha256"],
            "acceptance_ref":ACCEPTANCE,"verdict":"accepted","resolved_objection":item["supersedes"]}


def parse_artifact(row,revision,previous):
    try:
        decoded=json.loads(row["body"],object_pairs_hook=relay.unique_pairs)
        item=artifact(decoded["content_utf8"],revision,previous)
        local.marker(row,PREFIX+"artifact."+str(revision),BUILDER,"message",canonical(item))
        return item
    except (KeyError,TypeError,ValueError,relay.RelayError):
        raise relay.RelayError("artifact record or digest invalid") from None


def read_state(db,group_id):
    """Replay bounded transcript; verify digest and independent verdict at every step."""
    group=relay.get_group(db,group_id);rows=local.snapshot(db,group_id)
    if group["moderator"]!=MODERATOR or group["members"]!=ROLES|{MODERATOR:"moderator"} or group["topic"]!=TOPIC or len(rows)<2:
        raise relay.RelayError("not the supported evidence fixture")
    local.marker(rows[0],"kickoff",MODERATOR,"kickoff",KICKOFF)
    local.marker(rows[1],local.PLAN_ID,MODERATOR,"message",canonical(PLAN))
    i=2;previous=None;item=None;verdict=None;objection=None;unresolved=[];closed=False;phase="waiting_artifact"
    for revision in (1,2):
        if i==len(rows):break
        item=parse_artifact(rows[i],revision,previous);i+=1
        verdict=None;objection=None;phase="waiting_verification"
        if i==len(rows):break
        verdict=verdict_for(item)
        local.marker(rows[i],PREFIX+"verdict."+str(revision),VERIFIER,"message",canonical(verdict));i+=1
        if verdict["passed"]:
            unresolved.clear()
            phase="accepted"
            if i<len(rows):
                local.marker(rows[i],FINAL,MODERATOR,"conclusion",canonical(final_for(item)));i+=1
                closed=True;phase="closed"
            break
        objection=objection_for(item)
        if i>=len(rows):raise relay.RelayError("rejected verdict lacks bound objection")
        local.marker(rows[i],objection["objection_id"],VERIFIER,"message",canonical(objection));i+=1
        unresolved.append(objection)
        previous={"revision":revision,"sha256":item["sha256"],"objection_id":objection["objection_id"]}
        phase="revision_required" if revision==1 else "blocked"
    if i!=len(rows) or bool(group["closed"])!=closed:
        raise relay.RelayError("evidence transcript changed; review manually")
    return {"group":group_id,"phase":phase,"closed":closed,"artifact":item,"verdict":verdict,"objection":objection,"unresolved_objections":unresolved}


def prepare(db,group_id):
    with relay.write(db):
        result=relay._group_create_locked(db,group_id,TOPIC,MODERATOR,ROLES,KICKOFF)
        if result["created"]:
            relay._message_locked(db,group_id,local.PLAN_ID,MODERATOR,canonical(PLAN))
        state=read_state(db,group_id)
        return {"created":result["created"],**state}


def submit(db,group_id,revision,content,previous_sha=None):
    with relay.write(db):
        state=read_state(db,group_id);latest=state["artifact"]
        if revision==2:
            if latest is None:raise relay.RelayError("no predecessor")
            if latest["revision"]==1:
                objection=state["objection"]
                if state["phase"]!="revision_required" or objection is None or previous_sha!=latest["sha256"]:
                    raise relay.RelayError("revision requires the exact rejected predecessor")
                predecessor={"revision":1,"sha256":latest["sha256"],"objection_id":objection["objection_id"]}
            else:
                predecessor=latest["supersedes"]
                if previous_sha!=predecessor["sha256"]:raise relay.RelayError("predecessor mismatch")
        elif previous_sha is None:predecessor=None
        else:raise relay.RelayError("first revision has no predecessor")
        item=artifact(content,revision,predecessor)
        if latest is not None and latest["revision"]==revision:
            if latest!=item:raise relay.RelayError("revision already exists with different bytes")
            return {"created":False,**state}
        if (revision==1 and state["phase"]!="waiting_artifact") or (revision==2 and state["phase"]!="revision_required"):
            raise relay.RelayError("revision is not next")
        relay._message_locked(db,group_id,PREFIX+"artifact."+str(revision),BUILDER,canonical(item))
        return {"created":True,**read_state(db,group_id)}


def require_current(state,revision,sha):
    item=state["artifact"]
    if item is None or type(revision) is not int or item["revision"]!=revision or item["sha256"]!=sha:
        raise relay.RelayError("artifact revision or digest differs")
    return item


def verify(db,group_id,revision,sha):
    with relay.write(db):
        state=read_state(db,group_id);item=require_current(state,revision,sha)
        if state["verdict"] is not None:return {"created":False,**state}
        if state["phase"]!="waiting_verification":raise relay.RelayError("evidence is not awaiting verification")
        result=verdict_for(item)
        relay._message_locked(db,group_id,PREFIX+"verdict."+str(revision),VERIFIER,canonical(result))
        if not result["passed"]:
            objection=objection_for(item)
            relay._message_locked(db,group_id,objection["objection_id"],VERIFIER,canonical(objection))
        return {"created":True,**read_state(db,group_id)}


def close(db,group_id,revision,sha):
    with relay.write(db):
        state=read_state(db,group_id);item=require_current(state,revision,sha)
        if state["phase"] not in ("accepted","closed") or not state["verdict"]["passed"] or state["unresolved_objections"]:
            raise relay.RelayError("independent acceptance required; unresolved objection blocks conclusion")
        result=relay._conclude_locked(db,group_id,FINAL,MODERATOR,canonical(final_for(item)),managed_plan=local.PLAN_ID)
        return {"created":result["created"],**read_state(db,group_id)}


def status(db,group_id):
    db.execute("BEGIN")
    try:return read_state(db,group_id)
    finally:db.execute("ROLLBACK")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",type=Path,required=True)
    parser.add_argument("--group",required=True)
    commands=parser.add_subparsers(dest="command",required=True)
    for name in ("init","status"):commands.add_parser(name)
    submit_p=commands.add_parser("submit");submit_p.add_argument("--revision",type=int,required=True)
    submit_p.add_argument("--content",required=True);submit_p.add_argument("--previous-sha")
    for name in ("verify","close"):
        cmd=commands.add_parser(name);cmd.add_argument("--revision",type=int,required=True);cmd.add_argument("--sha256",required=True)
    args=parser.parse_args(argv)
    try:
        relay.check_id(args.group,"group")
        with relay.connect(args.db,initialize=args.command=="init") as db:
            if args.command=="init":report=prepare(db,args.group)
            elif args.command=="status":report=status(db,args.group)
            elif args.command=="submit":report=submit(db,args.group,args.revision,args.content,args.previous_sha)
            elif args.command=="verify":report=verify(db,args.group,args.revision,args.sha256)
            else:report=close(db,args.group,args.revision,args.sha256)
        relay.output(report);return 0
    except (relay.RelayError,OSError,sqlite3.Error,ValueError,UnicodeError) as exc:
        print("evidence: "+(str(exc) if isinstance(exc,relay.RelayError) else type(exc).__name__),file=sys.stderr)
        return 2


if __name__=="__main__":raise SystemExit(main())
