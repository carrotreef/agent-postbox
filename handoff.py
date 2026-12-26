"""Bounded three-role handoff with independently checked scoped MCP writes."""
from __future__ import annotations
import argparse
from contextlib import closing
import hashlib
import json
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path

import agent_relay as relay
import evidence_gate as evidence
import local_offline as local
import roundtable as rt

PLAN = "handoff-plan-v1"
MODERATOR = "controller"
ROLES = {"solver": "planner", "critic": "reviewer", "synthesizer": "synthesizer"}
PROVIDERS = {"dsh":"DeepSeek Harness","antigravity":"Antigravity","codex":"Codex CLI"}
MAX_SELECTIONS = 8
HEX = re.compile(r"[0-9a-f]{64}\Z")
SEMANTIC = {"acceptance_ref": evidence.ACCEPTANCE, "verifier_version": "synthetic-quantity-v1"}
VERDICT = "handoff-verdict.semantic"
TURN = re.compile(r"handoff-turn\.(solver|critic|synthesizer)\.([0-9a-f]{32})\Z")


def validate_config(config):
    required = {"version", "timeout_seconds", "catalog", "roles", "adapter_sha256"}
    if not isinstance(config, dict) or set(config) not in (required, required | {"semantic_acceptance"}):
        raise relay.RelayError("invalid handoff configuration")
    if type(config["version"]) is not int or config["version"] != 1:
        raise relay.RelayError("unsupported handoff version")
    if type(config["timeout_seconds"]) is not int or not 1 <= config["timeout_seconds"] <= 120:
        raise relay.RelayError("handoff timeout must be 1-120 seconds")
    catalog = config["catalog"]
    if not isinstance(catalog, dict) or not catalog or not set(catalog) <= set(PROVIDERS):
        raise relay.RelayError("unknown provider")
    for provider, models in catalog.items():
        if (not isinstance(models, dict) or not 1 <= len(models) <= 16
                or any(not isinstance(m,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",m)
                       or not isinstance(label,str) or not re.fullmatch(r"[A-Za-z0-9 ._()/+-]{1,64}",label)
                       for m,label in models.items())):
            raise relay.RelayError("invalid locally approved model catalog")
    hashes = config["adapter_sha256"]
    if not isinstance(hashes, dict) or set(hashes) != set(catalog) or any(not isinstance(v,str) or not HEX.fullmatch(v) for v in hashes.values()):
        raise relay.RelayError("one trusted adapter fingerprint required per approved provider")
    check_choices(config, config["roles"])
    if "semantic_acceptance" in config and config["semantic_acceptance"] != SEMANTIC:
        raise relay.RelayError("unsupported semantic acceptance contract")
    return config


def check_choices(config, choices):
    if not isinstance(choices, dict) or set(choices) != set(ROLES):
        raise relay.RelayError("choose a model for each role")
    for pair in choices.values():
        if not isinstance(pair, dict) or set(pair) != {"provider", "model"}:
            raise relay.RelayError("invalid provider/model selection")
        provider, model = pair["provider"], pair["model"]
        if not isinstance(provider,str) or not isinstance(model,str) or model not in config["catalog"].get(provider, {}):
            raise relay.RelayError("provider/model not approved in this group")
    return choices


def plan(db, group_id):
    group = relay.get_group(db, group_id)
    rows = local.snapshot(db, group_id)
    if group["moderator"] != MODERATOR or group["members"] != ROLES | {MODERATOR:"moderator"} or len(rows) < 2:
        raise relay.RelayError("not a prepared handoff group")
    local.marker(rows[0], "kickoff", MODERATOR, "kickoff")
    local.marker(rows[1], PLAN, MODERATOR, "message")
    try:
        config = validate_config(json.loads(rows[1]["body"], object_pairs_hook=relay.unique_pairs))
        if local.canonical(config) != rows[1]["body"]:
            raise ValueError
        if "semantic_acceptance" in config and rows[0]["body"] != evidence.KICKOFF:
            raise ValueError
        choices = config["roles"]
        n = 2
        while n < len(rows) and rows[n]["event_id"].startswith("handoff-selection."):
            local.marker(rows[n], f"handoff-selection.{n-1}", MODERATOR, "message")
            choices = check_choices(config, json.loads(rows[n]["body"], object_pairs_hook=relay.unique_pairs))
            if local.canonical(choices) != rows[n]["body"] or n-1 > MAX_SELECTIONS:
                raise ValueError
            n += 1
    except (ValueError,TypeError,KeyError,relay.RelayError):
        raise relay.RelayError("invalid handoff plan or selection") from None
    return group, rows, config, choices, n


def prepare(db, group_id, topic, body, config):
    config = validate_config(config)
    if "semantic_acceptance" in config and body != evidence.KICKOFF:
        raise relay.RelayError("semantic acceptance is limited to the fixed synthetic task")
    if len(body.encode("utf8")) > 4096:
        raise relay.RelayError("handoff kickoff exceeds byte limit")
    if not relay.group_create(db,group_id,topic,MODERATOR,ROLES,body)["created"]:
        raise relay.RelayError("handoff group already exists; not recreated")
    rows = local.snapshot(db,group_id)
    local.append_checked(db,group_id,rows,PLAN,MODERATOR,"message",local.canonical(config))


def selection_view(db, group_id):
    group, rows, config, choices, n = plan(db,group_id)
    state = {"choices": choices, "catalog": {provider:[{"id":m,"label":PROVIDERS[provider]+" / "+label} for m,label in models.items()]
             for provider,models in config["catalog"].items()},
            "editable": not group["closed"] and len(rows)==n and n-2<MAX_SELECTIONS,
            "proof": hashlib.sha256(local.canonical(rows).encode()).hexdigest()}
    if "semantic_acceptance" in config:
        # Do not trust a stored verdict alone; re-evaluate the exact prefix.
        state["semantic_status"] = "pending" if len(rows) < n+3*len(ROLES) and not any(
            r["event_id"].startswith("handoff-error.") for r in rows) else "blocked"
        end = len(rows)-1 if group["closed"] else len(rows)
        if end == n+3*len(ROLES)+1 and rows[end-1]["event_id"] == VERDICT:
            try:
                prefix=rows[:end-1]
                validate_transport_prefix(prefix,config,choices,n,prefix[-2]["body"])
                actual=semantic_receipt(group_id,prefix,prefix[-2]["body"])
                local.marker(rows[end-1],VERDICT,MODERATOR,"message",local.canonical(actual))
                if actual["passed"] and group["closed"]:
                    local.marker(rows[-1],"handoff-conclusion",MODERATOR,"conclusion",prefix[-2]["body"])
                    state["semantic_status"]="verified"
            except Exception:
                pass
        state["transport_complete"] = False
        prefix=rows[:n+3*len(ROLES)]
        if len(prefix)==n+3*len(ROLES):
            try:
                validate_transport_prefix(prefix,config,choices,n,prefix[-2]["body"])
                state["transport_complete"]=True
            except relay.RelayError:
                pass
    return state


def select(db, group_id, choices, proof):
    group, rows, config, existing, n = plan(db,group_id)
    choices = check_choices(config, choices)
    if group["closed"] or len(rows)!=n or n-2>=MAX_SELECTIONS:
        raise relay.RelayError("model selection is locked after dispatch or limit reached")
    if not secrets.compare_digest(hashlib.sha256(local.canonical(rows).encode()).hexdigest(),proof):
        raise relay.RelayError("handoff selection changed; reload first")
    if choices == existing:
        return False
    local.append_checked(db,group_id,rows,f"handoff-selection.{n-1}",MODERATOR,"message",local.canonical(choices))
    return True


def reservation(row, role, turn_id):
    local.marker(row, f"handoff-reserve.{role}", MODERATOR, "message")
    try:
        data = json.loads(row["body"], object_pairs_hook=relay.unique_pairs)
        if data["turn_id"] != turn_id or data["role"] != role or set(data) != {"turn_id","role","provider","model"}:
            raise ValueError
    except (ValueError,TypeError,KeyError):
        raise relay.RelayError("invalid handoff reservation") from None


def scoped_post(db, group, role, turn_id, message):
    m=TURN.fullmatch(turn_id)
    if not m or m.group(1)!=role:
        raise relay.RelayError("turn ID outside assigned scope")
    event_id="handoff-post."+role+"."+m.group(2)
    with relay.write(db):
        g=relay.get_group(db,group)
        rows=local.snapshot(db,group)
        if not any(r["event_id"]==PLAN for r in rows):
            raise relay.RelayError("not a prepared handoff group")
        if role not in g["members"]:
            raise relay.RelayError("participant outside assigned scope")
        old=next((r for r in rows if r["event_id"]==event_id),None)
        if old is not None:
            local.marker(old,event_id,role,"message",message)
            return {"created":False,"event":old}
        if g["closed"]:
            raise relay.RelayError("handoff group closed")
        reservation(rows[-1],role,turn_id)
        cursor=db.execute("INSERT INTO group_events(group_id,event_id,author,kind,body,created_at) VALUES(?,?,?,?,?,?)",
                          (group,event_id,role,"message",message,time.time()))
        return {"created":True,"event":dict(db.execute("SELECT * FROM group_events WHERE seq=?",(cursor.lastrowid,)).fetchone())}


def trusted_adapter(directory, provider, expected):
    # No argv or executable chosen by a browser, agent, or task.
    path=Path(directory).resolve()/f"{provider}.py"
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 128*1024 or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        raise relay.RelayError("trusted adapter missing or changed")
    return path


def adapter_turn(directory, config, choice, request):
    provider, model=choice["provider"], choice["model"]
    fingerprint=config["adapter_sha256"][provider]
    def invoke(stage, payload=None):
        path=trusted_adapter(directory,provider,fingerprint)
        return rt._adapter_json([sys.executable,str(path),stage,model],prompt=payload,
                                timeout_seconds=config["timeout_seconds"],stage="handoff "+stage)
    before=invoke("status")
    if not rt._ready(before):
        raise relay.RelayError("provider allowance/billing status not confirmed")
    outcome=invoke("turn",local.canonical(request))
    if (not isinstance(outcome,dict) or set(outcome)!={"version","status","context","warnings"}
            or type(outcome["version"]) is not int or outcome["version"]!=1 or outcome["status"]!="completed"
            or outcome["warnings"]!=[] or outcome["context"]!=before["context"]):
        raise relay.RelayError("provider completion not confirmed")
    after=invoke("status")
    if not rt._ready(after) or after["context"]!=before["context"]:
        raise relay.RelayError("provider status changed")


def semantic_receipt(group_id, prefix, contribution):
    """Independent fixed predicate, exact bytes and unique run/transcript identity."""
    raw = contribution.encode("utf8")
    outcome = evidence.verify_bytes(raw)
    if (not isinstance(outcome, dict) or set(outcome) != {"passed", "checks"}
            or type(outcome["passed"]) is not bool or not isinstance(outcome["checks"], dict)
            or set(outcome["checks"]) != {"fields", "quantity_is_11", "expected_matches_rule"}
            or any(type(v) is not bool for v in outcome["checks"].values())
            or outcome["passed"] != all(outcome["checks"].values())):
        raise relay.RelayError("semantic verifier result unconfirmed")
    return {**SEMANTIC, "group": group_id,
            "run_sha256": hashlib.sha256(local.canonical(prefix).encode("utf8")).hexdigest(),
            "artifact_sha256": hashlib.sha256(raw).hexdigest(), **outcome}


def validate_transport_prefix(prefix, config, choices, n, contribution):
    if len(prefix)!=n+3*len(ROLES):
        raise relay.RelayError("handoff transcript changed or unfinished")
    for i,role in enumerate(ROLES):
        reserve,post,accepted=prefix[n+i*3:n+i*3+3]
        try:
            data=json.loads(reserve["body"],object_pairs_hook=relay.unique_pairs)
            turn_id=data["turn_id"]
            match=TURN.fullmatch(turn_id)
            if (not match or match.group(1)!=role or data!={"role":role,"turn_id":turn_id,**choices[role]}
                    or reserve["body"]!=local.canonical(data)):
                raise ValueError
        except (ValueError,TypeError,KeyError):
            raise relay.RelayError("invalid ordered handoff reservation") from None
        reservation(reserve,role,turn_id)
        local.marker(post,turn_id.replace("handoff-turn.","handoff-post.",1),role,"message")
        relay.check_text(post["body"],"handoff contribution")
        if len(post["body"].encode("utf8"))>4096:
            raise relay.RelayError("handoff contribution exceeds byte limit")
        local.marker(accepted,f"handoff-accepted.{role}",MODERATOR,"message",
                     f"{role}: verified one scoped contribution.")
    if contribution!=post["body"]:
        raise relay.RelayError("handoff conclusion differs from verified synthesizer contribution")


def finalize(db, group_id, expected, contribution, *, verdict=None):
    """Verify the exact ordered three-role prefix and close atomically."""
    relay.check_text(contribution,"handoff conclusion")
    with relay.write(db):
        group,rows,config,choices,n=plan(db,group_id)
        semantic = "semantic_acceptance" in config
        if group["closed"]:
            local.marker(rows[-1],"handoff-conclusion",MODERATOR,"conclusion",contribution)
            prefix=rows[:-1]
        else:
            prefix=rows
        stored = None
        if semantic and prefix and prefix[-1]["event_id"] == VERDICT:
            stored = prefix[-1]
            prefix = prefix[:-1]
        if prefix!=expected or len(prefix)!=n+3*len(ROLES):
            raise relay.RelayError("handoff transcript changed or unfinished")
        validate_transport_prefix(prefix, config, choices, n, contribution)
        if semantic:
            actual = semantic_receipt(group_id, prefix, contribution)
            if verdict is None or local.canonical(verdict) != local.canonical(actual):
                raise relay.RelayError("semantic verdict missing or mismatched")
            body = local.canonical(actual)
            if stored is not None:
                local.marker(stored, VERDICT, MODERATOR, "message", body)
            elif group["closed"]:
                raise relay.RelayError("closed semantic handoff lacks verdict")
            else:
                relay._message_locked(db, group_id, VERDICT, MODERATOR, body)
            if not actual["passed"]:
                if group["closed"]:
                    raise relay.RelayError("closed semantic handoff has rejected verdict")
                return {"group": group_id, "closed": False, "created": stored is None,
                        "transport_complete": True, "semantic_status": "blocked"}
        elif verdict is not None:
            raise relay.RelayError("semantic acceptance not enabled")
        result=relay._conclude_locked(db,group_id,"handoff-conclusion",MODERATOR,contribution,managed_plan=PLAN)
        output = {"group":group_id,"closed":True,"created":result["created"]}
        if semantic:
            output.update(transport_complete=True, semantic_status="verified")
        return output


def run(path, group_id, directory, *, runner=adapter_turn):
    # A previously reserved turn is never re-launched, even if no worker remains.
    with relay.connect(path) as db:
        g, rows, config, choices, n=plan(db,group_id)
        if g["closed"] or len(rows)!=n:
            raise relay.RelayError("handoff already dispatched; review existing transcript")
        if runner is adapter_turn:
            # Verify every chosen adapter before dispatching any role. Missing
            # adapters leave the prepared group editable and never launch models.
            for choice in choices.values():
                try:
                    trusted_adapter(directory,choice["provider"],config["adapter_sha256"][choice["provider"]])
                except (OSError,relay.RelayError):
                    raise relay.RelayError("blocked: trusted provider adapter missing or changed") from None
        for role in ROLES:
            choice=choices[role]
            turn_id=f"handoff-turn.{role}.{secrets.token_hex(16)}"
            reserved={"role":role,"turn_id":turn_id,**choice}
            rows=local.append_checked(db,group_id,rows,f"handoff-reserve.{role}",MODERATOR,"message",local.canonical(reserved))
            request={"version":1,"provider":choice["provider"],"model":choice["model"],"group":group_id,
                     "participant":role,"turn_id":turn_id,"mcp":{"command":sys.executable,
                     "args":[str(Path(__file__).with_name("postbox_mcp.py").resolve()),"--db",str(Path(path).resolve()),
                             "--group",group_id,"--participant",role,"--handoff-turn",turn_id,"--write"]},
                     "prompt":f"Use only the assigned MCP read_group and post_message tools. Read the shared task and prior approved contributions. As {role}, post exactly one concise response with turn_id {turn_id}. Do not execute commands or access unrelated data. For synthesizer, summarize the evidence, dissent and conclusion."}
            try:
                runner(directory,config,choice,request)
                # Read-only independently: provider envelope/exit 0 cannot create success.
                with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as audit:
                    audit.row_factory=sqlite3.Row
                    current=local.snapshot(audit,group_id)
                if len(current)!=len(rows)+1 or current[:-1]!=rows:
                    raise relay.RelayError("expected exactly one new scoped contribution")
                post_id=turn_id.replace("handoff-turn.","handoff-post.",1)
                try:
                    local.marker(current[-1],post_id,role,"message")
                except relay.RelayError:
                    raise relay.RelayError("wrong contribution identity") from None
                relay.check_text(current[-1]["body"],"contribution")
                if len(current[-1]["body"].encode())>4096:
                    raise relay.RelayError("contribution exceeds byte limit")
                contribution=current[-1]["body"]
                rows=local.append_checked(db,group_id,current,f"handoff-accepted.{role}",MODERATOR,"message",f"{role}: verified one scoped contribution.")
            except Exception as exc:
                reason="provider handoff unconfirmed"
                if isinstance(exc,relay.RelayError):
                    if str(exc) in {"expected exactly one new scoped contribution","wrong contribution identity",
                                    "contribution exceeds byte limit","provider allowance/billing status not confirmed",
                                    "provider completion not confirmed","provider status changed","trusted adapter missing or changed"}:
                        reason=str(exc)
                    elif str(exc).endswith(": command timed out"):
                        reason="provider command timed out"
                current=local.snapshot(db,group_id)
                local.append_checked(db,group_id,current,f"handoff-error.{role}",MODERATOR,"message",
                                     f"@user {role}: {reason}; inspect the transcript before proceeding. No automatic retry.")
                raise relay.RelayError("handoff paused; inspect the group") from None
        if "semantic_acceptance" in config:
            try:
                verdict = semantic_receipt(group_id, rows, contribution)
                result = finalize(db, group_id, rows, contribution, verdict=verdict)
                if result["semantic_status"] == "blocked":
                    raise relay.RelayError("semantic acceptance rejected")
            except Exception:
                current = local.snapshot(db,group_id)
                # Preserve a bound negative verdict; a missing/unconfirmed verdict
                # receives a fixed error, only if the transport prefix is unchanged.
                if current == rows:
                    local.append_checked(db, group_id, rows, "handoff-error.semantic", MODERATOR, "message",
                                         "@user semantic acceptance unconfirmed; inspect the transcript. No automatic retry.")
                raise relay.RelayError("semantic acceptance blocked; inspect the group") from None
            return {"group":group_id,"closed":True,"verified_contributions":3,
                    "transport_complete":True,"semantic_status":"verified"}
        finalize(db,group_id,rows,contribution)
        return {"group":group_id,"closed":True,"verified_contributions":3}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("preview","prepare","run"))
    parser.add_argument("--db",type=Path)
    parser.add_argument("--group")
    parser.add_argument("--config",type=Path)
    parser.add_argument("--topic")
    parser.add_argument("--body")
    parser.add_argument("--adapter-dir",type=Path)
    parser.add_argument("--allow-provider-calls",action="store_true")
    args=parser.parse_args(argv)
    try:
        if args.action in ("preview","prepare"):
            if args.config is None:
                raise relay.RelayError("configuration required")
            config=validate_config(json.loads(relay.read_bounded(str(args.config),rt.MAX_CONFIG),object_pairs_hook=relay.unique_pairs))
            if args.action=="preview":
                relay.output({"dry_run":True,"roles":config["roles"],"max_turns":3,"max_subprocesses":9})
                return 0
            if not all((args.db,args.group,args.topic,args.body)):
                raise relay.RelayError("prepare requires db, group, topic, body")
            with relay.connect(args.db,initialize=True) as db:
                prepare(db,args.group,args.topic,args.body,config)
            relay.output({"group":args.group,"prepared":True,"provider_calls":0})
        else:
            if not all((args.db,args.group,args.adapter_dir,args.allow_provider_calls)):
                raise relay.RelayError("run requires db, group, adapter-dir and explicit --allow-provider-calls")
            relay.output(run(args.db,args.group,args.adapter_dir))
        return 0
    except (OSError,ValueError,sqlite3.Error,relay.RelayError) as exc:
        if isinstance(exc,relay.RelayError) and str(exc)=="blocked: trusted provider adapter missing or changed":
            print("Handoff blocked: trusted provider adapter missing or changed. No model calls.",file=sys.stderr)
        else:
            print("Handoff stopped; review configuration or local group state.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
