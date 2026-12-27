"""Explicit zero-inference Codex app-server diagnostic; never a dispatch adapter."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time

import agent_relay as relay
import official_cli as cli
import roundtable as rt

METHODS = ("initialize", "initialized", "thread/start")
# Diagnostic labels only. This catalog does NOT authorize receiving or sending
# any of these methods. Unknown arbitrary method strings are never exported.
# Official Rust v0.180.0 checked-in schemas. Labels only, NOT acceptance.
# ServerNotification.json Git blob a7b091c3a7c68aea8aeec67bbff97e2659361d30
# ServerRequest.json Git blob 18ee8b0df62bb8fc681abc763142eb69bf6fffff
SERVER_NOTIFICATION_METHODS_V0180 = frozenset({
    'account/gatewayOAuth/changed',
    'account/login/completed',
    'account/rateLimits/updated',
    'account/updated',
    'app/list/updated',
    'autoApprovalReview/strictReviewRequired',
    'command/exec/outputDelta',
    'configWarning',
    'deprecationNotice',
    'error',
    'externalAgentConfig/import/completed',
    'externalAgentConfig/import/progress',
    'fs/changed',
    'fuzzyFileSearch/sessionCompleted',
    'fuzzyFileSearch/sessionUpdated',
    'guardianWarning',
    'hook/completed',
    'hook/started',
    'item/agentMessage/delta',
    'item/autoApprovalReview/completed',
    'item/autoApprovalReview/started',
    'item/commandExecution/outputDelta',
    'item/commandExecution/terminalInteraction',
    'item/completed',
    'item/fileChange/outputDelta',
    'item/fileChange/patchUpdated',
    'item/mcpToolCall/progress',
    'item/plan/delta',
    'item/reasoning/summaryPartAdded',
    'item/reasoning/summaryTextDelta',
    'item/reasoning/textDelta',
    'item/started',
    'mcpServer/event/stream/notification',
    'mcpServer/oauthLogin/completed',
    'mcpServer/startupStatus/updated',
    'model/rerouted',
    'model/safetyBuffering/updated',
    'model/verification',
    'modelProvider/authRecoveryCompleted',
    'modelProvider/authRecoveryStarted',
    'process/exited',
    'process/outputDelta',
    'project/changed',
    'remoteControl/status/changed',
    'serverRequest/resolved',
    'skills/changed',
    'thread/archived',
    'thread/attachment/updated',
    'thread/closed',
    'thread/compacted',
    'thread/deleted',
    'thread/environment/connected',
    'thread/environment/disconnected',
    'thread/goal/cleared',
    'thread/goal/updated',
    'thread/name/updated',
    'thread/prediction/updated',
    'thread/project/updated',
    'thread/queue/changed',
    'thread/readState/changed',
    'thread/realtime/closed',
    'thread/realtime/error',
    'thread/realtime/item/completed',
    'thread/realtime/item/started',
    'thread/realtime/item/transcript/delta',
    'thread/realtime/itemAdded',
    'thread/realtime/outputAudio/delta',
    'thread/realtime/sdp',
    'thread/realtime/started',
    'thread/realtime/transcript/delta',
    'thread/realtime/transcript/done',
    'thread/reverted',
    'thread/sample/textDelta',
    'thread/search/partial',
    'thread/section/changed',
    'thread/settings/updated',
    'thread/started',
    'thread/status/changed',
    'thread/tokenUsage/updated',
    'thread/unarchived',
    'turn/completed',
    'turn/diff/updated',
    'turn/moderationMetadata',
    'turn/plan/updated',
    'turn/started',
    'warning',
    'windows/worldWritableWarning',
    'windowsSandbox/setupCompleted',
})
SERVER_REQUEST_METHODS_V0180 = frozenset({
    'account/chatgptAuthTokens/refresh',
    'applyPatchApproval',
    'attestation/generate',
    'execCommandApproval',
    'item/commandExecution/requestApproval',
    'item/fileChange/requestApproval',
    'item/permissions/requestApproval',
    'item/tool/call',
    'item/tool/requestUserInput',
    'mcpServer/elicitation/request',
})
DIAGNOSTIC_METHODS = SERVER_NOTIFICATION_METHODS_V0180 | SERVER_REQUEST_METHODS_V0180


class Blocked(Exception):
    """Only fixed, sanitized categories may enter the report."""


def field_type(value, name):
    if name not in value:
        return "missing"
    return {type(None): "null", bool: "boolean", str: "string",
            int: "integer", list: "array", dict: "object"}.get(type(value[name]), "other")


class Writer:
    """The only STDIN write boundary; exact payloads and phases, no generic RPC."""
    def __init__(self, stream, workspace, model):
        self.stream = stream
        self.workspace = str(workspace)
        self.model = model
        self.phase = 0
        self.attempts = 0
        self.writes = 0
        self.confirmed_initialize = False

    @property
    def requests(self):
        return (
            {"id": 0, "method": "initialize", "params": {
                "clientInfo": {"name": "postbox-thread-probe", "version": "1"}}},
            {"method": "initialized", "params": {}},
            {"id": 1, "method": "thread/start", "params": {
                "cwd": self.workspace, "model": self.model, "ephemeral": True,
                "sandbox": "read-only", "approvalPolicy": "never"}},
        )

    def send(self, message):
        # Validate before serialization or write. Responses cannot choose messages.
        if (self.phase >= len(METHODS) or not isinstance(message, dict)
                or message.get("method") != METHODS[self.phase] or message != self.requests[self.phase]
                or (self.phase > 0 and not self.confirmed_initialize)):
            raise Blocked("send_policy")
        raw = (json.dumps(self.requests[self.phase], separators=(",", ":")) + "\n").encode("utf8")
        self.attempts += 1
        if self.stream.write(raw) != len(raw):
            raise Blocked("partial_write")
        self.stream.flush()
        self.writes += 1
        self.phase += 1


def rejection_shape(value, expected):
    """Fixed categories, never an additional acceptance path or raw values."""
    if not isinstance(value, dict):
        return "envelope_not_object", None
    if "method" in value:
        method = value["method"]
        label = method if isinstance(method, str) and method in DIAGNOSTIC_METHODS else "unknown"
        if not isinstance(method, str):
            return "method_type", label
        if "id" in value:
            return "server_request", label
        return "unexpected_notification", label
    if "id" not in value:
        return "response_id_missing", None
    if type(value["id"]) is not int:
        return "response_id_type", None
    if value["id"] != expected:
        return "response_id_mismatch", None
    if set(value) == {"id", "result"}:
        return "result_type", None
    if set(value) == {"id", "error"}:
        return "error_type", None
    return "response_fields", None


# Pin nullable enum shapes from AccountUpdatedNotification.json v0.180.0,
# blob 04d74731eda2ac0b6750964aede29f6504adc897. No account value is logged.
STARTUP_AUTH_MODES = frozenset({
    "apikey", "chatgpt", "chatgptAuthTokens", "headers", "agentIdentity",
    "personalAccessToken", "bedrockApiKey", "bedrockAccessKeys",
})
STARTUP_PLAN_TYPES = frozenset({
    "free", "go", "plus", "pro", "prolite", "promax", "team",
    "self_serve_business_prolite", "self_serve_business_usage_based", "business",
    "ent26", "hc_consumption", "law", "finserv", "enterprise_cbp_automation",
    "enterprise_cbp_usage_based", "enterprise", "edu", "edu_plus", "edu_pro",
    "sci", "sci_plus", "unknown",
})


def notification_envelope(value):
    return (set(value) in ({"method", "params"}, {"method", "params", "emittedAtMs"})
            and ("emittedAtMs" not in value or
                 (type(value["emittedAtMs"]) is int and value["emittedAtMs"] >= 0)))


def routing_ready_notice(value):
    """Check only the exact documented initial-routing shape; discard payload."""
    if not notification_envelope(value):
        return False
    params = value.get("params")
    if (not isinstance(params, dict) or not set(params) <= {"reason", "authMode", "planType"}
            or params.get("reason") != "workspaceRoutingReady"):
        return False
    for key, allowed in (("authMode", STARTUP_AUTH_MODES), ("planType", STARTUP_PLAN_TYPES)):
        item = params.get(key)
        if item is not None and (type(item) is not str or item not in allowed):
            return False
    return True


def disabled_remote_snapshot(value):
    p = value.get("params")
    return (notification_envelope(value) and isinstance(p, dict)
            and set(p) == {"status", "serverName", "installationId", "environmentId"}
            and p["status"] == "disabled" and p["environmentId"] is None
            and isinstance(p["serverName"], str) and isinstance(p["installationId"], str))


class StartupWindow:
    """Narrow 0.180.0 thread-response phase; no send or dispatch authority.

    Startup queues warnings + remote snapshot, then account routing and
    broadcasts. Skills invalidation is independent; notices can arrive in any
    order, and none replaces the correlated response. One of each at most.
    """
    MAX_NOTICES = 3

    def __init__(self):
        self.seen = set()

    def consume(self, value, expected, report):
        method = value.get("method")
        if not isinstance(method, str):
            return False
        if method == "account/updated" and "id" not in value:
            category = "routing_notice_rejected"
            valid = routing_ready_notice(value)
            flag = "routing_ready_notice_observed"
        elif method == "remoteControl/status/changed" and expected == 1:
            category = "remote_snapshot_rejected"
            valid = disabled_remote_snapshot(value)
            flag = "disabled_remote_snapshot_observed"
        elif method == "skills/changed" and "id" not in value:
            category = "skills_notice_rejected"
            valid = notification_envelope(value) and type(value.get("params")) is dict and value["params"] == {}
            flag = "skills_notice_observed"
        else:
            return False
        if expected != 1 or not valid or method in self.seen or len(self.seen) >= self.MAX_NOTICES:
            report["method"] = method
            raise Blocked(category)
        self.seen.add(method)
        report[flag] = True
        return True


def inspect_thread(result, workspace, model):
    names = ("approvalPolicy", "approvalsReviewer", "cwd", "model", "modelProvider",
             "sandbox", "serviceTier", "instructionSources", "thread")
    types = {name: field_type(result, name) for name in names}
    thread = result.get("thread")
    sandbox = result.get("sandbox")
    checks = {
        "model_matches": result.get("model") == model,
        "cwd_matches": result.get("cwd") == str(workspace),
        "approval_never": result.get("approvalPolicy") == "never",
        "read_only_no_network": isinstance(sandbox, dict) and sandbox.get("type") == "readOnly"
            and set(sandbox) <= {"type", "networkAccess"} and sandbox.get("networkAccess", False) is False,
        "ephemeral": isinstance(thread, dict) and thread.get("ephemeral") is True,
        "thread_id_present": isinstance(thread, dict) and isinstance(thread.get("id"), str)
            and bool(thread["id"]),
        "nullable_tier_shape": types["serviceTier"] in {"missing", "null", "string"},
        "reviewer_shape": types["approvalsReviewer"] == "string",
        "provider_shape": types["modelProvider"] == "string",
        "instruction_sources_shape": types["instructionSources"] in {"missing", "array"},
    }
    return {"field_types": types, "checks": checks}


def start_thread_only(executable, digest, workspace, model):
    # This diagnostic never establishes a billing or live-tool readiness claim.
    report = {"status": "blocked", "phase": "binary", "category": "unconfirmed",
              "write_attempts": 0, "writes": 0, "turn_start_writes": 0,
              "provider_turns": 0}
    proc = writer = worker = None
    stopped = threading.Event()
    messages = queue.Queue(maxsize=16)
    try:
        cli.check_binary(executable, digest)
        report["phase"] = "startup"
        env = {k: v for k, v in cli.child_env().items() if k.upper() != "RUST_LOG"}
        env["RUST_LOG"] = "warn"
        with tempfile.TemporaryFile() as stderr:
            proc = subprocess.Popen([str(executable), "app-server"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=stderr, cwd=str(workspace),
                                    env=env, shell=False, start_new_session=os.name == "posix")
            def reader():
                total = 0
                try:
                    while not stopped.is_set():
                        raw = proc.stdout.readline(cli.MAX_OUTPUT + 1)
                        total += len(raw)
                        item = raw if raw and total <= cli.MAX_OUTPUT else None
                        messages.put(item, timeout=1)
                        if item is None:
                            return
                except (OSError, ValueError, queue.Full):
                    return
            worker = threading.Thread(target=reader, daemon=True)
            worker.start()
            writer = Writer(proc.stdin, workspace, model)
            deadline = time.monotonic() + cli.TIMEOUT
            startup = StartupWindow()

            def receive(expected):
                while time.monotonic() < deadline:
                    if os.fstat(stderr.fileno()).st_size:
                        raise Blocked("stderr")
                    try:
                        raw = messages.get(timeout=.05)
                    except queue.Empty:
                        if proc.poll() is not None:
                            raise Blocked("child_exit")
                        continue
                    if raw is None:
                        raise Blocked("eof_or_output_bound")
                    try:
                        value = cli.parse_json(raw)
                    except relay.RelayError:
                        raise Blocked("invalid_json") from None
                    def reject():
                        category, method = rejection_shape(value, expected)
                        if method is not None:
                            report["method"] = method
                        raise Blocked(category)
                    if not isinstance(value, dict):
                        reject()
                    if startup.consume(value, expected, report):
                        del value, raw
                        continue
                    if type(value.get("id")) is not int or value["id"] != expected:
                        reject()
                    if set(value) == {"id", "error"} and isinstance(value["error"], dict):
                        raise Blocked("rpc_error")
                    if set(value) != {"id", "result"} or not isinstance(value["result"], dict):
                        reject()
                    return value["result"]
                raise Blocked("timeout")

            report["phase"] = "initialize"
            writer.send(writer.requests[0])
            receive(0)
            writer.confirmed_initialize = True
            writer.send(writer.requests[1])
            report["phase"] = "thread_start"
            writer.send(writer.requests[2])
            result = receive(1)
            report["phase"] = "thread_response"
            report.update(inspect_thread(result, workspace, model))
            if os.fstat(stderr.fileno()).st_size:
                raise Blocked("stderr")
            if not all(report["checks"].values()):
                raise Blocked("field_check")
            report["category"] = "thread_observed_no_turn"
    except Blocked as exc:
        report["category"] = str(exc)
    except (OSError, ValueError, TypeError, relay.RelayError):
        report["category"] = "local_error"
    finally:
        stopped.set()
        if writer is not None:
            report["write_attempts"], report["writes"] = writer.attempts, writer.writes
        if proc is not None:
            rt.stop_child(proc)
            proc.stdin.close()
            proc.stdout.close()
        if worker is not None:
            worker.join(timeout=2)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args(argv)
    try:
        config = cli.read_config(args.config)
        executable, parent = cli.validate_config(config, "codex", args.model)
        with tempfile.TemporaryDirectory(prefix="postbox-thread-only-", dir=parent) as temp:
            result = start_thread_only(executable, config["sha256"], Path(temp), args.model)
    except (OSError, ValueError, TypeError, relay.RelayError):
        result = {"status": "blocked", "phase": "config", "category": "local_error",
                  "write_attempts": 0, "writes": 0, "turn_start_writes": 0, "provider_turns": 0}
    relay.output(result)
    return 0 if result["category"] == "thread_observed_no_turn" else 2


if __name__ == "__main__":
    raise SystemExit(main())
