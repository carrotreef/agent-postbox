# Three-role provider handoff

A group starts with one task, then the solver proposes, critic checks it, and synthesizer summarizes. Each role uses the operator's approved provider/model pair and reads the same local discussion. The controller checks the database independently before moving to the next role. The third verified contribution becomes the conclusion; conversation closure is not a correctness score. Generic group-conclude calls cannot finalize a managed group. The controller checks the exact three-role reservation, contribution and acceptance order under the same write transaction that closes the group; a changed prefix or different final text is rejected, while an identical controller retry is idempotent. Reserved handoff events cannot be created through ordinary group-post. Local filesystem/SQLite access is not a role-authentication boundary.

## Prepare and choose models

Create a private local JSON file with version 1, timeout_seconds (1–120 per adapter process), catalog, roles, and adapter_sha256. The catalog maps supported provider IDs (dsh, antigravity, codex) to approved model IDs and readable labels. The roles map solver, critic, synthesizer to objects with provider and model. The adapter_sha256 map contains the exact SHA-256 of each trusted provider adapter. The operator obtains available model IDs and billing/allowance facts through the official client, not a guessed list. Keep this config local.

    python handoff.py preview --config local-handoff.json
    python handoff.py prepare --config local-handoff.json --db mailbox.sqlite3 --group sample --topic Review --body "A synthetic test task"

Preview has no writes or provider calls. Prepare writes only the local task and plan. Open the group with:

    python postbox_ui.py --db mailbox.sqlite3 --write

The three dropdowns allow different models per role from the group's approved catalog. Save the reviewed selections; this writes a local event only, with no execution. Reload shows saved choices. They lock after dispatch begins. A read-only or Live view cannot submit the form.

## Adapter contract and dispatch

An operator must independently review each real adapter and expressly authorize actual provider calls. No production adapter is supplied. [Official CLI evidence probes](official-cli-probes.md) provide a separately invoked read-only diagnostic and blocked status/turn entries; they never authorize model execution. Until the adapter is present, verified, and authorized, launch is blocked. Offline test fixtures are not real status adapters.

Use a local trusted directory containing only reviewed provider files named dsh.py, antigravity.py, and/or codex.py. The supervisor invokes the selected file with the current Python executable, a fixed status or turn argument, and the approved model ID. The source file must match the configured fingerprint; no shell or arbitrary command supplied by a model, group or browser is accepted. Do not use a provider session with unrestricted shell or unrelated file access.

For each role:

1. status receives no stdin and must return the strict positive [version 2 status contract](roundtable-safety.md#version-2), using current official authentication, included allowance and provider-enforced no-extra-billing facts for the selected model.
2. turn receives one UTF-8 JSON request with version, provider, model, group, participant, turn_id, mcp and prompt. The mcp object contains the exact local stdio command and args for the assigned group, participant and single reserved turn. Configure only this one role-scoped MCP endpoint in an isolated workspace, run the authorized official CLI once with the fixed prompt, and inspect its structured completion and warnings. The successful adapter returns exactly version=1, status=completed, matching context and warnings=[]; its stdout never substitutes for a database contribution. It must not log private paths, account details or credentials.
3. The same status check runs again and must still match. The supervisor then reads the SQLite database independently: exactly one new event, exact turn identity, role and valid body are required. The same exact MCP post retry is idempotent; another turn ID is rejected.

Only after independent review and explicit approval of the three provider calls, run:

    python handoff.py run --db mailbox.sqlite3 --group sample --adapter-dir ./trusted-adapters --allow-provider-calls

A missing or changed adapter blocks before any role. Unknown status, timeout, provider failure, missing/extra/wrong event or changed transcript stops at that role with a visible @user message; any unconfirmed contribution remains in the local history but is not passed to a subsequent role. An existing reservation blocks rerun after an interruption. Review the stopped group manually rather than launching it again. No automatic retries or fallback. The selection preview is not a live account/availability check.

Supported adapter IDs identify the official local CLI families DeepSeek Harness, Antigravity and Codex. To adapt one, use its supported headless interface, isolated per-role MCP settings, text-only permissions and documented structured status/completion; do not alter an account's global configuration. When positive allowance/billing evidence is unavailable, keep its use manual. Bridge scoping limits the MCP tools; it is not a sandbox for arbitrary third-party code.

## Tests

The offline regression tests use synthetic adapter subprocesses, actual SQLite writes, actual local MCP stdio sessions and loopback Web forms. They verify sequencing, exactly-one-event acceptance, scope, stale requests, failure pauses, and no execution on model selection. They do not prove unattended live provider operation or online quota availability.
