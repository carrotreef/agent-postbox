"""Read-only official CLI evidence probes. Provider turns remain blocked."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time

import agent_relay as relay
import roundtable as rt
import handoff

PROVIDERS = {"antigravity", "codex", "dsh"}
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
MAX_OUTPUT = 256 * 1024
TIMEOUT = 20
BLOCKED = "per-turn allowance and billing bound not independently confirmed"
DSH_DISABLED = "paid-balance provider requires a separately approved budget policy"


def parse_json(raw):
    try:
        return json.loads(raw.decode("utf8"), object_pairs_hook=relay.unique_pairs,
                          parse_constant=rt._reject_json_constant)
    except (ValueError, UnicodeError, relay.RelayError, RecursionError):
        raise relay.RelayError("invalid official CLI response") from None


def validate_config(config, provider, model):
    if provider not in PROVIDERS or provider == "dsh":
        raise relay.RelayError(DSH_DISABLED)
    if (not isinstance(config, dict) or set(config) != {"version","executable","sha256","workspace","approved_models"}
            or type(config["version"]) is not int or config["version"] != 1
            or not isinstance(config["sha256"],str) or not SHA.fullmatch(config["sha256"])):
        raise relay.RelayError("invalid local probe configuration")
    models=config["approved_models"]
    if (not isinstance(models,list) or not 1<=len(models)<=32 or
            any(not isinstance(m,str) or not MODEL.fullmatch(m) for m in models) or
            len(models)!=len(set(models)) or model not in models):
        raise relay.RelayError("model not in operator-approved catalog")
    for key in ("executable","workspace"):
        if not isinstance(config[key],str) or not Path(config[key]).is_absolute():
            raise relay.RelayError("probe paths must be absolute local paths")
    executable=Path(config["executable"])
    workspace=Path(config["workspace"])
    if (not executable.is_file() or executable.is_symlink() or
            executable.suffix.lower() in {".cmd",".bat",".ps1"} or
            not workspace.is_dir() or workspace.is_symlink()):
        raise relay.RelayError("invalid local executable or workspace")
    executable=executable.resolve()
    workspace=workspace.resolve()
    # A configured directory is solely the parent for a fresh, empty workspace.
    # Never borrow a project or alter its existing files.
    return executable, workspace


def check_binary(executable, expected):
    digest=hashlib.sha256()
    with executable.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
    if digest.hexdigest()!=expected:
        raise relay.RelayError("official executable fingerprint differs")


def child_env():
    # No API-key fallback from this process. The official client keeps its
    # own existing account authentication; never inspect or export its files.
    return {k:v for k,v in os.environ.items() if k.upper() not in {
        "OPENAI_API_KEY","AZURE_OPENAI_API_KEY","GEMINI_API_KEY","GOOGLE_API_KEY",
        "DEEPSEEK_API_KEY","ANTHROPIC_API_KEY","OPENAI_ACCESS_TOKEN"}}


def bounded_command(executable, expected, args, cwd):
    check_binary(executable,expected)
    # Only the fixed Antigravity model-list operation emits this observed
    # informational line. Bound its length while running and compare bytes
    # after exit; every other diagnostic remains a blocking condition.
    allowed_stderr = (b"", b"Fetching available models...\n", b"Fetching available models...\r\n") if args == ["models"] else (b"",)
    stderr_limit = max(map(len, allowed_stderr))
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc=subprocess.Popen([str(executable),*args],stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
                              cwd=str(cwd),env=child_env(),shell=False,start_new_session=os.name=="posix")
        deadline=time.monotonic()+TIMEOUT
        try:
            while proc.poll() is None:
                if (time.monotonic()>=deadline or os.fstat(stdout.fileno()).st_size>MAX_OUTPUT or
                        os.fstat(stderr.fileno()).st_size>stderr_limit):
                    raise relay.RelayError("official read-only command unconfirmed")
                time.sleep(.025)
            if proc.returncode or os.fstat(stderr.fileno()).st_size>stderr_limit or os.fstat(stdout.fileno()).st_size>MAX_OUTPUT:
                raise relay.RelayError("official read-only command unconfirmed")
            stderr.seek(0)
            if stderr.read(stderr_limit+1) not in allowed_stderr:
                raise relay.RelayError("official read-only command unconfirmed")
            stdout.seek(0)
            return stdout.read(MAX_OUTPUT+1)
        finally:
            rt.stop_child(proc)


def parse_agy_usage(raw):
    envelope=parse_json(raw)
    if (not isinstance(envelope,dict) or envelope.get("status")!="SUCCESS"
            or not isinstance(envelope.get("response"),str) or envelope.get("error")
            or not isinstance(envelope.get("command"),dict) or envelope["command"].get("name")!="usage"):
        raise relay.RelayError("Antigravity quota response unconfirmed")
    windows={}
    for line in envelope["response"].splitlines():
        fields=line.split("\t")
        if len(fields)!=4:
            raise relay.RelayError("unexpected Antigravity quota row")
        family,window,percent,_reset=fields
        if (family not in {"Gemini Models","Claude and GPT models"} or
                window not in {"Weekly Limit Remaining","Five Hour Limit Remaining"} or
                not re.fullmatch(r"(?:100|[0-9]{1,2})%",percent) or (family,window) in windows):
            raise relay.RelayError("unexpected Antigravity quota row")
        windows[(family,window)]=int(percent[:-1])
    if not windows:
        raise relay.RelayError("Antigravity quota windows absent")
    return windows


def parse_agy_models(raw, model):
    try:
        pairs=[line.split("\t") for line in raw.decode("utf8").splitlines()]
        if not pairs or any(len(row)!=2 or not MODEL.fullmatch(row[0]) or not row[1] for row in pairs):
            raise ValueError
        ids=[row[0] for row in pairs]
        if len(ids)!=len(set(ids)):
            raise ValueError
        return model in ids
    except (ValueError,UnicodeError):
        raise relay.RelayError("Antigravity model list unconfirmed") from None


def agy_probe(executable, digest, workspace, model, command=bounded_command):
    # login --status is a status query, not a login attempt.
    command(executable,digest,["login","--status"],workspace)
    windows=parse_agy_usage(command(executable,digest,["usage","--json"],workspace))
    visible=parse_agy_models(command(executable,digest,["models"],workspace),model)
    # Do not infer that a family window belongs to an arbitrary approved slug.
    family="Gemini Models" if model.startswith("gemini-") else None
    selected=[windows.get((family,w)) for w in ("Weekly Limit Remaining","Five Hour Limit Remaining")]
    return {"login_status_exit_ok":True,"model_listed":visible,
            "quota_windows_observed":len(windows),
            "selected_family_positive_windows":all(type(v) is int and v>0 for v in selected),
            "session_credit_fallback_setting_available":True,
            "session_credit_fallback_applied":False}


def rpc_exchange(executable, digest, workspace):
    """Only initialize + three documented status/catalog requests; never start a thread/turn."""
    check_binary(executable,digest)
    messages=queue.Queue(maxsize=16)
    stopped=threading.Event()
    # Documented log verbosity for this read-only app-server process only.
    # Warnings/errors still reach stderr and block; do not alter the parent
    # or the provider's stored configuration.
    env = {k:v for k,v in child_env().items() if k.upper() != "RUST_LOG"}
    env["RUST_LOG"] = "warn"
    with tempfile.TemporaryFile() as stderr:
        proc=subprocess.Popen([str(executable),"app-server"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=stderr,cwd=str(workspace),env=env,shell=False,
                              start_new_session=os.name=="posix")
        def reader():
            total=0
            try:
                while not stopped.is_set():
                    raw=proc.stdout.readline(MAX_OUTPUT+1)
                    total+=len(raw)
                    value=None if not raw or total>MAX_OUTPUT else raw
                    messages.put(value,timeout=1)
                    if value is None:
                        return
            except (OSError,ValueError,queue.Full):
                return
        worker=threading.Thread(target=reader,daemon=True)
        worker.start()
        deadline=time.monotonic()+TIMEOUT
        def send(msg):
            proc.stdin.write((json.dumps(msg,separators=(",",":"))+"\n").encode("utf8"));proc.stdin.flush()
        startup_remote_disabled = False
        def receive(id):
            nonlocal startup_remote_disabled
            while time.monotonic()<deadline:
                if os.fstat(stderr.fileno()).st_size:
                    raise relay.RelayError("Codex app-server diagnostic observed")
                try: raw=messages.get(timeout=.05)
                except queue.Empty:
                    if proc.poll() is not None: break
                    continue
                if raw is None:
                    break
                value=parse_json(raw)
                # Official v0.180.0 ServerNotificationEnvelope includes an
                # optional emission timestamp (legacy envelopes omit it).
                # Only exact notification shapes and nonnegative integer
                # timestamps qualify; the existing method allowlist still
                # applies. A request or response can never use this exception.
                notification = (isinstance(value,dict) and isinstance(value.get("method"),str)
                    and isinstance(value.get("params"),dict)
                    and (set(value)=={"method","params"} or
                         (set(value)=={"method","params","emittedAtMs"}
                          and type(value["emittedAtMs"]) is int and value["emittedAtMs"]>=0)))
                # Notifications cannot authorize any action. Unexpected
                # messages including approval or login requests stop the probe.
                # v0.180.0 queues this snapshot after initialize. Accept
                # only one disabled, unenrolled snapshot before the first
                # account response. Identity fields are type-checked, never
                # retained in evidence or used to send a remote-control RPC.
                if notification and value["method"]=="remoteControl/status/changed":
                    params=value["params"]
                    if (id!=1 or startup_remote_disabled or not isinstance(params,dict)
                            or set(params)!={"status","serverName","installationId","environmentId"}
                            or params["status"]!="disabled" or params["environmentId"] is not None
                            or not isinstance(params["serverName"],str)
                            or not isinstance(params["installationId"],str)):
                        raise relay.RelayError("Codex remote-control startup state unconfirmed")
                    startup_remote_disabled=True
                    continue
                if notification and value["method"] in {"account/updated","account/rateLimits/updated"}:
                    continue
                if (not isinstance(value,dict) or set(value)!={"id","result"} or
                        type(value["id"]) is not int or value["id"]!=id or not isinstance(value["result"],dict)):
                    raise relay.RelayError("unexpected Codex app-server response")
                return value["result"]
            raise relay.RelayError("Codex read-only request unconfirmed")
        try:
            send({"id":0,"method":"initialize","params":{"clientInfo":{"name":"postbox-probe","version":"1"}}})
            receive(0)
            send({"method":"initialized","params":{}})
            result=[]
            for id,method,params in ((1,"account/read",{"refreshToken":False}),
                    (2,"account/rateLimits/read",{}),(3,"model/list",{"limit":100,"includeHidden":False})):
                send({"id":id,"method":method,"params":params})
                result.append(receive(id))
            if os.fstat(stderr.fileno()).st_size:
                raise relay.RelayError("Codex app-server diagnostic observed")
            return result
        finally:
            stopped.set()
            rt.stop_child(proc)
            proc.stdin.close();proc.stdout.close()
            worker.join(timeout=2)


def parse_codex(account_result, limits_result, models_result, model):
    account=account_result.get("account") if isinstance(account_result,dict) else None
    limits=limits_result.get("rateLimits") if isinstance(limits_result,dict) else None
    available=models_result.get("data") if isinstance(models_result,dict) else None
    if not isinstance(available,list) or not isinstance(limits,dict):
        raise relay.RelayError("Codex status or model list unconfirmed")
    ids=[]
    for entry in available:
        if (not isinstance(entry,dict) or not isinstance(entry.get("id"),str) or
                not MODEL.fullmatch(entry["id"]) or type(entry.get("hidden")) is not bool):
            raise relay.RelayError("Codex model record unconfirmed")
        if entry["id"] in ids:
            raise relay.RelayError("duplicate Codex model record")
        ids.append(entry["id"])
    plan=account.get("planType") if isinstance(account,dict) else None
    is_chatgpt=isinstance(account,dict) and account.get("type")=="chatgpt" and account_result.get("requiresOpenaiAuth") is True
    def positive(window):
        return (isinstance(window,dict) and type(window.get("usedPercent")) in (int,float)
                and 0<=window["usedPercent"]<100)
    credits=limits.get("credits")
    return {"chatgpt_account_observed":is_chatgpt,
            "plan_matches_rate_limit_plan":is_chatgpt and isinstance(plan,str) and plan==limits.get("planType"),
            "both_included_windows_positive":positive(limits.get("primary")) and positive(limits.get("secondary"))
                    and "rateLimitReachedType" in limits and limits["rateLimitReachedType"] is None,
            "no_credit_balance_observed":isinstance(credits,dict) and credits.get("hasCredits") is False
                    and credits.get("balance") in ("0","0.0","0.00"),
            "model_listed":any(entry["id"]==model and entry["hidden"] is False for entry in available),
            "model_list_complete":models_result.get("nextCursor") is None and "nextCursor" in models_result}


def probe(config,provider,model):
    executable,parent=validate_config(config,provider,model)
    # Private transient directory; do not touch the approved workspace's files.
    with tempfile.TemporaryDirectory(prefix="postbox-probe-",dir=parent) as directory:
        workspace=Path(directory)
        if provider=="antigravity":
            evidence=agy_probe(executable,config["sha256"],workspace,model)
        else:
            evidence=parse_codex(*rpc_exchange(executable,config["sha256"],workspace),model)
    return {"provider":provider,"model":model,"status":"blocked","evidence":evidence,
            "reason":BLOCKED,"provider_turns":0}


def scoped_preview(provider, config, model, db, group, role, turn_id):
    """Pure command/config construction for review, never executes or saves.

    Reconstruct the MCP endpoint from known package code and require the
    exact active local reservation. Do not accept caller-provided prompt/argv.
    """
    executable,_parent=validate_config(config,provider,model)
    relay.check_id(group,"group")
    match=handoff.TURN.fullmatch(turn_id)
    if role not in handoff.ROLES or not match or match.group(1)!=role:
        raise relay.RelayError("invalid scoped turn")
    path=Path(db)
    if not path.is_absolute() or not path.is_file():
        raise relay.RelayError("invalid local mailbox")
    from postbox_ui import readonly
    with readonly(path) as conn:
        g,rows,plan,choices,_=handoff.plan(conn,group)
        if g["closed"] or choices[role]!={"provider":provider,"model":model}:
            raise relay.RelayError("provider/model does not match local plan")
        handoff.reservation(rows[-1],role,turn_id)
        data=json.loads(rows[-1]["body"],object_pairs_hook=relay.unique_pairs)
        if data["provider"]!=provider or data["model"]!=model:
            raise relay.RelayError("provider/model does not match local reservation")
    mcp={"command":sys.executable,"args":[str(Path(__file__).with_name("postbox_mcp.py").resolve()),
         "--db",str(path.resolve()),"--group",group,"--participant",role,"--handoff-turn",turn_id,"--write"]}
    prompt=(f"Use only the assigned MCP read_group and post_message tools. "
            f"Read the shared task and prior approved contributions. As {role}, post exactly one concise "
            f"response with turn_id {turn_id}. Do not execute commands or access unrelated data. "
            "For synthesizer, summarize the evidence, dissent and conclusion.")
    if provider=="antigravity":
        return {"blocked":True,"reason":BLOCKED,
          "argv":[str(executable),"--settings","postbox-session.json","--model",model,"--sandbox",
                  "--print-timeout","90s","--output-format","stream-json","--print",prompt],
          "settings":{"permissions":{"allow":["mcp(postbox/read_group)","mcp(postbox/post_message)"],
                    "deny":["command(*)","write_file(*)","read_url(*)"]},
                    "agentMode":"","allowNonWorkspaceAccess":False,"useG1Credits":False,
                    "disableSlashCommands":True,"modelProvider":""},
          "workspace_mcp":{"mcpServers":{"postbox":mcp}}}
    # Do not construct a runnable Codex turn until workspace/global MCP
    # isolation and provider-enforced per-turn bounds have been verified.
    return {"blocked":True,"reason":BLOCKED,"mcp_servers":{"postbox":mcp},
            "model":model,"prompt":prompt}


def parse_agy_completion(raw):
    """Parse a synthetic or captured terminal event without returning response text."""
    rows=[parse_json(line) for line in raw.splitlines() if line.strip()]
    if (len(rows)<2 or not all(isinstance(r,dict) for r in rows)
            or rows[0].get("event")!="init" or rows[-1].get("event")!="result"
            or any(r.get("event")!="step_update" for r in rows[1:-1])):
        raise relay.RelayError("Antigravity completion sequence unconfirmed")
    result=rows[-1].get("result")
    conversation=rows[0].get("conversation_id")
    if (not isinstance(conversation,str) or not conversation or
            any(not isinstance(r.get("step_update"),dict) or r["step_update"].get("conversation_id")!=conversation
                or r["step_update"].get("state") not in {"ACTIVE","DONE"} for r in rows[1:-1])
            or not isinstance(result,dict) or result.get("conversation_id")!=conversation or result.get("status")!="SUCCESS"
            or result.get("error") or type(result.get("num_turns")) is not int or result["num_turns"]!=1
            or not isinstance(result.get("response"),str)):
        raise relay.RelayError("Antigravity terminal result unconfirmed")
    return {"terminal_success_observed":True,"verified_contribution":False}


def parse_codex_completion(raw):
    """A completion notification alone is not a verified Postbox contribution."""
    value=parse_json(raw)
    params=value.get("params") if isinstance(value,dict) else None
    turn=params.get("turn") if isinstance(params,dict) else None
    if (not isinstance(value,dict) or value.get("method")!="turn/completed"
            or not isinstance(turn,dict) or turn.get("status")!="completed" or turn.get("error")):
        raise relay.RelayError("Codex terminal result unconfirmed")
    return {"terminal_success_observed":True,"verified_contribution":False}


def blocked_status(reason):
    # Strict v2 _ready() rejects this. Never guess missing account evidence.
    return {"version":1,"status":"blocked","authenticated":False,"allowance_only":False,
            "billing_disabled":False,"context":None,"warnings":[reason]}


def read_config(path):
    return parse_json(relay.read_bounded(str(path),rt.MAX_CONFIG).encode("utf8"))


def adapter_main(provider, config_path, argv=None):
    args=sys.argv[1:] if argv is None else argv
    if len(args)!=2 or args[0] not in {"status","turn"} or not MODEL.fullmatch(args[1]):
        return 2
    operation,model=args
    if operation=="turn":
        # No provider turn entry point until independently verified hard bounds.
        relay.output({"version":1,"status":"blocked","context":None,"warnings":[BLOCKED]})
        return 2
    reason=DSH_DISABLED if provider=="dsh" else BLOCKED
    # Status interfaces are deliberately NOT_READY. A separate explicit probe
    # reports evidence without consuming model allowance or changing auth state.
    relay.output(blocked_status(reason))
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider",choices=sorted(PROVIDERS))
    parser.add_argument("--config",type=Path)
    parser.add_argument("--model",required=True)
    args=parser.parse_args(argv)
    if args.provider=="dsh":
        relay.output({"provider":"dsh","status":"blocked","reason":DSH_DISABLED,"provider_turns":0})
        return 2
    try:
        if args.config is None:
            raise relay.RelayError("private local probe config required")
        relay.output(probe(read_config(args.config),args.provider,args.model))
        return 0
    except (OSError,ValueError,TypeError,relay.RelayError):
        print("Official status probe blocked; inspect configuration and provider locally.",file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
