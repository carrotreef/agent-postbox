# One kickoff → discussion → proposed assignments

The workflow controller extends Agent Postbox's local mailbox. A human supplies one task and authorizes which participants may receive proposals; the controller schedules two or three discussion rounds, then asks a moderator to propose a conclusion and concrete assignments. All assignments are validated and committed to the mailbox together with a plan receipt; the discussion stays open. Terminal worker summaries can be synchronized to the group, one optional reaction round can discuss failures, and only a human-approved finalization closes the group. **It does not execute assignments** or give a worker additional permissions.

## Try it without real accounts

From the repository root:

~~~sh
python examples/workflow_demo.py
~~~

This uses deterministic offline Python adapters and two fixed synthetic workers. No model, provider account, API key, browser, GPU, network lookup, or package installation is used.

Expected outcome: two rounds (proposal, critique, revision, critique); moderator plan; two proposals; idempotent replay with no second dispatch. Two independently authorized example workers claim their specific task: one returns fixed precision, one reports a synthetic recall denominator bug. Status sync twice creates just two event posts. Other mock roles react to the bug and propose an approval-gated remedy. The human closes the discussion with the bug explicitly unresolved. These fixed fixtures reject unexpected task bodies; they are not a general-purpose execution facility.

## Human configuration

A workflow config has exactly:

~~~json
{
  "version": 1,
  "roundtable": {"version": 2, "rounds": 2, "timeout_seconds": 10, "agents": [], "moderator": {}},
  "dispatch": {"allowed_recipients": ["solver", "critic"], "max_tasks": 2}
}
~~~

The abbreviated roundtable value above is **not runnable**. Supply the reviewed, version-2 roundtable config described in [the safety contract](roundtable-safety.md), including strict positive provider-status checks before and after each turn. This project does not ship live provider-status adapters. For a complete, working synthetic config, see [workflow_demo.py](../examples/workflow_demo.py). Do not substitute real provider executables into the mock status fixture.

The allowlist must contain 2–6 unique, assigned non-moderator participants. The task limit is 2 through the allowlist size, with at most one task per recipient. Require 2–3 rounds. Each subprocess obeys the existing v2 timeout and total budget.

Inspect before running:

~~~sh
python workflow.py --db mailbox.sqlite3 start --config workflow.json --group review-001 --topic "Review" --body "Assess the feature and propose a test."
~~~

The command does nothing by default: no process or database changes. Only after inspecting the config and authorizing dispatch, add **both** flags:

~~~sh
python workflow.py --db mailbox.sqlite3 start --config workflow.json --group review-001 --topic "Review" --body "Assess the feature and propose a test." --run --dispatch
python workflow.py --db mailbox.sqlite3 status --group review-001
python agent_relay.py --db mailbox.sqlite3 group-view review-001
~~~

The moderator's structured response must be precisely a JSON object with `version` (integer 1), `conclusion` (nonblank text) and `tasks` (2–max_tasks objects). Each task requires four fields:

~~~json
{
  "key": "review-test",
  "recipient": "critic",
  "description": "Review the proposed synthetic test cases for gaps.",
  "acceptance": "Return two missing cases with an explanation."
}
~~~

Keys must be unique lowercase slugs beginning with a letter (up to 32 characters). Recipients must be distinct and on the human allowlist. Exact normalized duplicate description/acceptance pairs and unknown fields (including executable command fields) fail. Limits: kickoff and conclusion each 4096 UTF-8 bytes; each discussion message and task description 2048; each acceptance criterion 1024. The final receipt must fit the existing 16 KiB text limit. A description is still untrusted text even if it contains a command or claims authority.

## Human-reviewed manual bridge (no provider adapter)

If real assistants use their official local clients or web interfaces manually, the workflow can import a reviewed proposal **without launching any model or making a provider-status assertion**. This is not automation of websites, authentication, quota, or account state. Human operators transfer only authorized non-sensitive messages between clients and the local mailbox. Respect each client's terms and limits; stop if a warning is present or status is unclear.

1. Create an open group with human moderator and named participants. Use separate local files for actual, authorized role replies and the moderator's strict JSON proposal; keep them private and out of Git.
2. After human review, post each participant's actual unmodified reviewed text using `group-post --body-file`. The group needs actual prior messages from at least two allowlisted distinct participants, and every proposed recipient must have posted an earlier message. Do not manufacture model responses or use a mock provider status.
3. Review the entire group transcript and exact local JSON file, then preview and confirm:

~~~sh
python agent_relay.py --db mailbox.sqlite3 group-create review --moderator human --member solver=solver --member critic=reviewer --topic "Review" --body "Assess a synthetic example."
python agent_relay.py --db mailbox.sqlite3 group-post review --from solver --id manual-solver-1 --body-file solver-reviewed.txt
python agent_relay.py --db mailbox.sqlite3 group-post review --from critic --id manual-critic-1 --body-file critic-reviewed.txt
python workflow.py --db mailbox.sqlite3 import-plan --group review --proposal-file mediator-reviewed.json --allow-recipient solver --allow-recipient critic
~~~

The preview is non-mutating; it shows the parsed proposal, permitted recipients, prior participating authors, exact raw proposal SHA-256, transcript SHA-256, and a `review_hash`. The raw file is never edited. Inspect the proposal and group-view before proceeding. Strict JSON must match the moderator proposal schema above, not arbitrary chat prose or Markdown wrappers.

~~~sh
python workflow.py --db mailbox.sqlite3 import-plan --group review --proposal-file mediator-reviewed.json --allow-recipient solver --allow-recipient critic --confirm --review-hash REPLACE_WITH_PREVIEW_HASH
~~~

The confirmation hash commits to the group ID/topic/moderator/member roles and ordered prior message snapshot, raw proposal bytes, parsed proposal and allowlist. A changed byte, participant authorization, group or intervening post invalidates the preview; re-read and review instead of retrying. The transaction repeats the transcript check before any inserts. Same reviewed open plan/confirmation is idempotent; a different existing plan or closed group is rejected. Group and proposal size bounds are enforced.

A manual receipt has explicit `source.mode = human_reviewed_manual_bridge` and stores the two hashes plus validated proposal. It does not claim account readiness or model provenance. Local labels and hashes do not authenticate provider output: the human must verify what was actually sent/returned. `status`, `sync --share-results` and `finalize --confirm` continue to work; automatic `react` is disabled for a manual plan. If agents need to react, obtain the role-specific prompt with `group-prompt --plain`, review/copy it manually to the authorized official client, review its response and post it. Tasks remain untrusted proposals, not execution permissions.

## Worker reports, reactions and closure

A separately authorized worker claims the proposal using the existing mailbox and decides whether it has authority to execute the work. The controller never starts workers. The worker may opt into sharing a **sanitized**, intentionally group-visible summary. Use the existing `done` or `failed` result field (pass the actual claim token as `--token=TOKEN`, never as an additional log/report), with exactly this JSON shape:

~~~json
{"version":1,"share_in_group":true,"public_summary":"BUG: denominator omitted false negatives; repair requires approval."}
~~~

Never include private content, credentials, access tokens or environment secrets. An unstructured, unapproved, oversized, or obvious credential-like result is not copied; the group gets a generic BLOCKED notice, with private manual review required. This is defense in depth, not proof that an arbitrary summary contains no sensitive material: workers must only share explicitly authorized non-sensitive text. No claim tokens or raw result payloads are published.

~~~sh
python workflow.py --db mailbox.sqlite3 sync --group review-001 --share-results
python workflow.py --db mailbox.sqlite3 status --group review-001
~~~

For an already-authorized, bounded hands-off local wait, explicitly enable the watcher:

~~~sh
python workflow.py --db mailbox.sqlite3 watch --group review-001 --share-results --timeout-seconds 120 --interval-seconds 2
~~~

This process checks the same local SQLite mailbox at the selected interval and uses the exact same transactional status synchronization. It immediately exits when every task is terminal and synchronized. Maximum timeout is 300 seconds (1–300); interval is 1–10 seconds. The command does not run workers, contact any network or model service, trigger reactions, start a background daemon, or alter permissions. One final JSON summary includes cumulative new event IDs (`added`), terminal, total, pending, closed, and timed_out; no raw worker response appears in the summary. Exit 0 means all known tasks are terminal and synchronized, 3 means the wait expired with pending/claimed tasks, and 2 means an input/safety/SQLite error. Repeating the command after completion adds no duplicate events. It can be interrupted; already synchronized entries remain. Open the group or prepare an authorized participant prompt to see the new status posts; the watcher does not automatically call real providers. SQLite write-lock wait is bounded by the remaining timeout; any database error stops rather than retrying. This is a bounded local program, not a server or continuous poller.

Status reports include per-task `lease_expired` and sync/watch report `expired_claims`. A claim becomes reclaimable at its lease deadline. It remains nonterminal; an assigned worker can run `claim --to RECIPIENT --worker WORKER` again. The previous token cannot finish a replaced or expired claim. Use idempotent task effects when recovering work after interruption. The local chat and mailbox show expired claims separately from active ones.

Status sync can be repeated. It derives real terminal `done` / `failed` state from the receipt-bound mailbox rows, posts a TASK_DONE, TASK_FAILED, or BLOCKED group event (stable ID) once, and does not start models. Pending/claimed work remains in status; it is not declared complete.

Once all tasks are terminal and their results synchronized, authorize **one** reaction round:

~~~sh
python workflow.py --db mailbox.sqlite3 react --group review-001 --config workflow.json --run
~~~

The original configuration must match the durable request fingerprint. A durable attempt marker precedes model calls; an interruption, provider warning or existing attempt stops reruns, not a retry. Roles see shared results in the normal group prompt; reactions may propose remedies but cannot enqueue tasks or execute repairs. New work needs separate human approval.

Human review and final conclusion:

~~~sh
python workflow.py --db mailbox.sqlite3 finalize --group review-001 --confirm --conclusion "Review completed; reported bug remains unresolved; no repair authorized."
~~~

Finalization refuses pending/claimed or unsynchronized tasks. It records the human-provided conclusion plus actual terminal statuses and unresolved failed/BLOCKED task IDs. Repeated identical finalization is idempotent. Deliberately use workflow finalization rather than directly closing the group through the generic mailbox command.

## Recovery and safety

- Every model turn uses the existing v2 fail-closed runner. Unknown billing, account or quota status, failed/reported warning, missing evidence, unknown recipient, malformed/ambiguous JSON, exceeded limit or unconfirmed moderator completion prevents dispatch. No account retries, browser scraping, plan switches or fallback calls.
- During dispatch, a SQLite immediate write transaction rechecks the exact discussion snapshot and rejects a collision with any existing mailbox task ID. It inserts all queue entries plus the structured moderator plan receipt in a single transaction, leaving the group open. An error rolls back all dispatch writes. Prior discussion messages remain visible for manual review.
- Task IDs combine the full group-ID hash with the validated task key; a verified committed plan receipt ensures rerunning the same group/config/kickoff is read-only and does not call agents or recreate tasks. A different request under the same group ID or any incomplete/unrecognized group is refused. There is no automatic resumption of partially completed discussions; use status/group-view, then make a human-reviewed decision.
- The receipt is a JSON plan message stored locally; it contains proposal text, queue IDs, and an opaque request fingerprint, not raw adapter configuration or credentials. `status` verifies the committed receipt against immutable mailbox task fields and shows current claim/finish state. Group status reports working, terminal review or closed. A missing/inconsistent receipt requires manual review; this does not mean the entire mailbox is empty.
- Other local users can access this SQLite mailbox if given filesystem permissions; it is not an authenticated multi-user service. A worker must independently verify human authorization and the task scope before doing any work. A claim token grants only the ability to report on that claim, not extra privileges; avoid sharing tokens or putting private data into prompts/receipts.
- The workflow makes no promise of truth, correct task decomposition, provider approval, free use, account safety or exactly-once external side effects. It queues proposals and reports state. Humans remain responsible for approving real work and provider permissions.

## Independent offline model adapter (future, not bundled)

A locally installed open-source runtime could provide a separate, versioned adapter contract after the user has reviewed its model license, weights hash, executable, isolation/no-network guarantees and bounded runtime. Do **not** assert the provider-specific authenticated/quota/billing flags for an unverified runtime. A local runtime should be recognized via a separately reviewed explicit offline execution policy, not by fabricating a provider-ready response. The reproducible experiment available now is the deterministic command above; no real weights or local inference runtime have been downloaded or tested.

中文：这一版本验证的是“一个任务 → 两轮协商 → 主持人结构化分工 → 原子入队 → 固定离线 worker 认领、成功/失败回报 → 状态入群 → 其他角色反应 → 人工确认收尾”的完整机械流程。不是自动登录或绕额度的工具；分工文本不构成执行权限。真实厂商/本地模型适配器仍须单独验证，暂不直接调用。
