# Official CLI evidence probes

Run an explicit, read-only status check for an existing, normally authenticated CLI. No provider turn is executed, no login is initiated, and no account identifiers or raw diagnostics are returned. The operator supplies a private local configuration (not a repository file):

```json
{
  "version": 1,
  "executable": "/absolute/path/to/official-executable",
  "sha256": "REPLACE_WITH_THE_EXECUTABLE_SHA256",
  "workspace": "/absolute/path/to/private-local-probe-parent",
  "approved_models": ["REPLACE_WITH_OFFICIAL_MODEL_ID"]
}
```

Use an existing local directory reserved for temporary probes. Verify the executable and select a model through the provider's official client. The probe rechecks the executable hash before each invocation, uses a fresh temporary working directory, and does not modify the user's global client settings. The official client may maintain its own normal caches.

    python official_cli.py antigravity --config private-probe.json --model MODEL_ID
    python official_cli.py codex --config private-probe.json --model MODEL_ID

Installed entry: `agent-postbox-provider-probe`. The returned evidence is deliberately separate from the handoff status contract:

| Provider | Read-only evidence | Remaining gate |
| --- | --- | --- |
| Antigravity CLI | login status command exit, listed model, quota windows and positive selected Gemini family windows when present | Official session `useG1Credits:false` disables automatic AI-credit fallback. The probe does not run or attest an actual session; account binding, effective tool isolation, and an enforceable bound on one model turn remain unconfirmed. |
| Codex CLI | App-server ChatGPT account type, matching subscription plan, positive included quota windows, no current credit balance and listed nonhidden model, where returned | A snapshot of zero extra credits is useful but is not an enforced per-turn maximum or a reservation of included allowance. We have not independently established a hard bound and effective no-overage policy for the exact selected model and session. |
| DeepSeek Harness | Disabled in this adapter | Paid-balance use requires its own explicitly approved budget mechanism before automation. |

For Antigravity, the fixed operations are `login --status`, `usage --json`, and `models`. For Codex, the stdio app-server sends only initialize/initialized and the three read-only account, limit, and model-list methods; no authentication or thread/turn method is sent. A successful snapshot still returns status=blocked. Missing/unknown responses, executable changes, unexpected diagnostics or timeouts stop the probe. Only the exact Antigravity model-list progress line (LF or CRLF) is accepted. The Codex read-only app-server child uses the [documented RUST_LOG=warn setting](https://learn.chatgpt.com/docs/config-file/environment-variables); any emitted stderr still blocks. Neither adjustment changes global client configuration or permits dispatch. [Codex v0.180.0 startup](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/message_processor.rs) emits a [remote-control status snapshot](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server-protocol/src/protocol/v2/remote_control.rs). One exact disabled snapshot with null environment ID is accepted only between initialization and the first account response; its identity strings are not exported. Other states, duplicate/late snapshots and interactive remote-control requests stop the probe. No remote-control operation is sent. The same version's [generated notification envelope](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server-protocol/schema/typescript/ServerNotificationEnvelope.ts) adds optional emittedAtMs; for the three already recognized status notifications, only an exact nonnegative integer timestamp is accepted. It is not retained. Extra fields, unknown methods, malformed timestamps and timestamped responses remain rejected. Account names, email, diagnostics and raw model outputs stay out of its summary.

## Handoff adapter entry points

The three files in `providers/` are compatible with the two-argument status/turn interface in [provider handoff](provider-handoff.md). After installing this version of the Python package, an operator may copy the reviewed scripts to their private adapter directory and calculate the expected file hashes. Their status always returns BLOCKED; their turn always refuses execution. They are not live provider adapters. Use the explicit probe above to examine availability evidence separately.

`official_cli.scoped_preview` is an offline construction function, not a dispatch command. It reconstructs the known Postbox MCP executable/arguments from an active, exact role reservation. For Antigravity it constructs the scoped workspace MCP settings and reviewed fixed session command with credit fallback off; for Codex it returns an MCP configuration fragment, not a runnable turn command. No files are written or processes started by this function. Both previews are blocked until the live policy gates are independently established. Structured completion parsers report terminal evidence only; they intentionally never assert a verified contribution. The supervisor must independently confirm the exact SQLite event.

## Verification

The tests use a synthetic local Python executable to exercise real subprocess boundaries, fixed status commands, the stdio JSON-RPC sequence, timeout and unexpected-message handling. They also exercise model/path allowlists, preview scope, actual blocked command entry points and response parsers. No real account is queried or model invoked by these tests.

Official interface references:
- [Antigravity CLI headless](https://antigravity.google/docs/cli/headless/)
- [Antigravity CLI model quotas](https://antigravity.google/docs/cli/commands/usage/)
- [Antigravity credit controls](https://antigravity.google/docs/cli/credits/)
- [Antigravity MCP workspace configuration](https://antigravity.google/docs/mcp/)
- [Codex app-server protocol](https://learn.chatgpt.com/docs/app-server)

## Explicit Codex thread-only diagnostic (no inference)

On a local machine with a verified official Codex executable and the private
configuration above, optionally run:

    python codex_thread_probe.py --config private-probe.json --model MODEL_ID

This separately authorized diagnostic starts an ephemeral read-only thread in a
fresh workspace with approvalPolicy=never. Its only stdin writes are initialize,
initialized, and thread/start, in that order after a matched initialize
response. It never sends turn/start, model prompts, approval replies, or MCP
calls. Do not use the script as an execution adapter. Status is always blocked
for dispatch, even when the thread is observed; exit 0 only denotes a matched
thread response with the diagnostic field checks. Exit 2 indicates a blocker.

The JSON report contains fixed phase/category names, known field names, types,
boolean checks and counts (no raw responses, IDs, paths, account values or raw
stderr). The nullable serviceTier shape accepts null and omission; that is not
evidence of a no-extra-billing policy. A missing networkAccess on readOnly is
treated as the documented false default. This is not runtime permission
attestation. Missing, mismatched or unexpected RPC responses, stderr, or a
timeout block the diagnostic. Do not relax the sandbox or approval policy to
make an environmental failure pass. An operator must separately inspect the
official client locally for any failing phase.

The blocked response classifier distinguishes non-object envelopes, unknown or
unexpected notifications, server requests, invalid method types, missing,
wrong-type or mismatched response IDs, unexpected field sets, invalid
result/error types, and rejected remote-control snapshots. Only fixed known
method labels or `unknown` appear in reports; IDs and arbitrary method names
are never emitted. These labels do not change the receive or send allowlists.

The diagnostic vocabulary is pinned to official Codex
[rust-v0.180.0 ServerNotification.json](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server-protocol/schema/json/ServerNotification.json)
(88 methods) and
[ServerRequest.json](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server-protocol/schema/json/ServerRequest.json)
(10 methods). The fixed sets were extracted from each `oneOf` member's
single `properties.method.enum` string. Schema blob IDs are recorded in
source; tests pin the sorted-list digest and counts. Known-but-disallowed
notifications and requests remain blocked. Client-only methods and unknown
strings are labeled `unknown`; no dynamic schema loading or raw response
logging is used at runtime.

For official v0.180.0 only the documented initial workspace-routing notification
shape is additionally recognized while waiting for the thread/start result.
The [pinned app-server routing documentation](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/README.md#L964-L970)
distinguishes the positive `workspaceRoutingReady` reason from login/logout
or workspace switch (null reason). The exact
[AccountUpdatedNotification schema](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server-protocol/schema/json/v2/AccountUpdatedNotification.json)
provides nullable fixed enum shapes. At most one such no-ID notice is consumed,
with only documented fields and a valid optional timestamp; it is discarded
immediately and the correlated thread result is still required. Missing/null
or other reasons, malformed params, duplicate or out-of-phase notices and
server requests fail closed. The report may signal a boolean notice observed;
it never includes account values or payload. No account/read, extra writes,
turn/start, billing assertion, or dispatch authorization follows.

### Bounded startup notification window

The [pinned initialization implementation](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/message_processor.rs#L886-L918)
queues config warnings and the remote snapshot before joining broadcasts.
The account-routing readiness and [skills watcher](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/skills_watcher.rs#L134-L168)
may arrive asynchronously. The latter clears the skill cache and emits an
empty notification; the probe neither reads nor caches skills.

One centralized thread-response window recognizes three optional, independent
one-use notices: exact disabled remote snapshot, exact positive routing
readiness, and strictly empty `skills/changed` params. The common envelope
has no ID and permits only a valid optional timestamp. Any order is allowed
but no more than three accepted notices in total, inside the existing time,
queue and byte bounds; the correlated thread response remains mandatory.
No warnings, unknown notifications, interactive requests or additional
outbound operations are authorized. This is a deliberately narrow policy,
not a claim to enumerate all possible server startup events.


### Bounded stderr diagnosis (still a blocking condition)

Official [app-server v0.180.0 logging initialization](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/lib.rs#L748-L773)
supports `LOG_FORMAT=json` alongside `RUST_LOG=warn`. Only the probe child
gets these settings. No logging suppression, global configuration edit, or
new RPC is involved. A separate reader captures at most 16 KiB plus one
overflow-detection byte in memory; no stderr file is written. On stderr
observation the diagnostic stops, terminates the direct child (POSIX process
group), and reports only fixed severity/category counts, partial-record and
truncation flags. A pending reader is bounded by the cleanup timeout; an
incomplete capture is labeled truncated. At most 16 complete LF/CRLF JSON
records, with a 2 KiB per-record parsing bound, are inspected. Counts describe
the captured prefix, not an exhaustive log of a terminated process.

The fixed producer table below is pinned to rust-v0.180.0. Thread/start
loads configuration ([thread processor L1657–1663](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/request_processors/thread_processor.rs#L1657-L1663))
before starting the thread. All rows require WARN, exact target and exact
static message. For a site without event.name the field must be absent (not
null). These are candidate producers, not a finding about the observed
unknown WARN. The default targets derive from the Rust module and crate name
([core Cargo.toml](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/Cargo.toml)).

| Category | Target | Exact message | event.name | Pinned site |
|---|---|---|---|---|
| diagnostic_database_unavailable | codex_app_server::log_dir | diagnostic database unavailable | diagnostic_database_unavailable | [lib.rs L792–798](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/lib.rs#L792-L798) |
| legacy_permission_read_only_fallback | codex_core::config | derived permission profile cannot be represented as a legacy sandbox policy; falling back to read-only | absent | [config/mod.rs L4212–4217](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/config/mod.rs#L4212-L4217) |
| approval_policy_required_default | codex_core::config | default approval policy is disallowed by requirements; falling back to required default | absent | [config/mod.rs L4312–4317](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/config/mod.rs#L4312-L4317) |
| approvals_reviewer_required_default | codex_core::config | default approvals reviewer is disallowed by requirements; falling back to required default | absent | [config/mod.rs L4805–4810](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/config/mod.rs#L4805-L4810) |
| guardian_policy_startup_failed | codex_core::thread_manager | could not load Guardian policy for startup | absent | [thread_manager.rs L3059–3073](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/thread_manager.rs#L3059-L3073) |
| analytics_selectors_failed | codex_core::thread_manager | failed to resolve analytics resource selectors | absent | [thread_manager.rs L3257–3267](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/thread_manager.rs#L3257-L3267) |

No wildcard, substring, arbitrary event name or dynamic-message pattern is used.
Unrecognized structured, malformed, overlong, duplicate, partial or oversized
diagnostics remain blocked. Even named producers remain blocked; the
classifier is not an allowlist. If a config/Guardian fallback is observed,
review the official managed requirements and effective configuration locally;
do not override requirements, switch reviewer, weaken isolation or auto-retry.
Only another explicit zero-turn diagnostic with unchanged gates can verify a
locally corrected configuration. Analytics warning alone is not proof of
a thread-start root cause. Arbitrary targets, field values, raw text, timestamps,
identifiers, paths, account/configuration details and message hashes are
never exported. The summary may contain warn/error/unknown counts, six fixed
producer categories plus unknown/malformed/oversize counts, duplicate count and
bounds flags. A valid thread response accompanied by stderr is not success.
The send allowlist, read-only sandbox, never-approval policy and zero-turn
boundary are unchanged.

Cleanup also rechecks stderr after a correlated response. Unconfirmed child or
stdout-reader cleanup cannot produce a successful diagnostic; bounded reader
joins avoid blocking on a pipe still held by a reader. Neither the cleanup
result nor the stderr categories authorize dispatch.
