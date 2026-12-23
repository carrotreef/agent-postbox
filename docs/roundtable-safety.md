# Fail-closed roundtable adapter contract

Agent Postbox does not own provider accounts, transfer credentials, purchase credits, automate web chats, or make inference requests. It can run a sequence of **trusted, human-reviewed local adapters** only after positive status checks. When the account, included allowance, billing or completion is unconfirmed, it stops. There is no automatic retry, fallback model, account rotation, quota circumvention, or payment.

## What works today

- The offline demo and all tests use synthetic Python commands. They do not authenticate, read credentials, query provider usage, or invoke a real model.
- Version 1 configurations, including `examples/agents.example.json`, are **dry-run/manual only**. `--run` refuses them without starting any subprocess or creating a group. An exit code of 0 or some plain response text is not evidence of safe account state.
- Version 2 supports the strict adapter interface below; this repository ships **no live provider-specific status adapter**. Codex, Antigravity, Claude, and any other CLI remain manual unless the user independently reviews and validates a supported adapter. Never use the synthetic fixture as a live account check.
- Web-only assistants: review the generated prompt, pass it manually to the official client, review the response and account status, and post the approved contribution. Do not automate the browser or extract chat history or session material.

## Version 2

Each participant and moderator must provide a trusted `preflight_argv` array in addition to the existing turn `argv`. It must invoke a read-only status command; it receives empty stdin and no prompt. Commands are not sourced from agent messages. The runner calls the same command before each model turn **and** after successful completion, before storing or sending that response onward. Timeout applies per subprocess; `max_subprocess_calls` is three times `max_calls` for v2 and the total configured subprocess budget is at most 3600 seconds.

A status adapter must return exactly one UTF-8 JSON object with these fields:

~~~json
{
  "version": 1,
  "status": "ready",
  "authenticated": true,
  "allowance_only": true,
  "billing_disabled": true,
  "context": "<64 lowercase hex characters>",
  "warnings": []
}
~~~

**This is an interface specification, not a sample status you can hard-code.** Positive values must come from current, documented official provider data. The adapter must confirm the intended account and workspace, availability of enough included allowance for the proposed bounded turn, and provider-enforced prevention of paid billing (including consumption of purchased credits, automatic credit reload, optional overages, pay-as-you-go and API-key billing). If the provider cannot attest all conditions, do not emit a ready status. `context` is an adapter-defined SHA-256 fingerprint of the verified provider/account/workspace/model/plan context, not a credential; never derive it from OAuth tokens, cookies or API keys. It must be stable between checks for a turn and bound to the actual turn. It is checked for equality only, not persisted or printed; it is not proof of integrity/authentication by itself.

The turn adapter consumes the prompt once and invokes only the official, permission-respecting provider runtime, without external fallback or retries. It should inspect documented structured events for explicit successful completion and any non-success, warnings, unknown schema, provider limits, login/billing/credit prompts, policy/safety issues or failed approval. **Never ask a model to attest account status or wrap arbitrary text/exit 0 in a successful envelope.** Treat unconfirmed events as failure. On confirmed success it returns exactly one UTF-8 JSON object, again with the same context:

~~~json
{
  "version": 1,
  "status": "completed",
  "response": "Reviewed, approved-to-share agent response.",
  "context": "<same 64 lowercase hex characters>",
  "warnings": []
}
~~~

Use documented product interfaces only. Adapter-specific implementation and verification are intentionally not supplied. A human must review the executable, its configuration (including provider permission scope and billing settings), and each provider's current terms before authorizing any real use. A provider that lacks a stable, documented machine-readable status or enforceable no-overage mode is **not supported for unattended rounds**. A status snapshot is not a reservation; parallel activity and variable model usage can consume allowance before the next turn. Do not share account entitlements.

## Stop conditions

All of these stop the group, suppress the failed turn, and leave prior verified contributions and the group open:

- missing or unrecognized status (including account, quota or billing unknown);
- a nonempty warning list, unexpected JSON field, false or non-boolean confirmation, wrong context, duplicate JSON keys, malformed output, empty output, invalid UTF-8, invalid or oversized response;
- any bytes written to stderr, even when the process exits 0 (official CLIs may put progress here; a reviewed adapter must distinguish and validate official structured outcomes rather than discarding warnings);
- nonzero exit, timeout, oversized raw output, unavailable executable, interruption, or a postflight that is no longer confirmed.

The runner does not print raw subprocess stdout, stderr, or status fingerprint, and does not post failed envelopes. Accepted response text is intentionally stored in the local conversation and may be passed to later assistants; **this is not a secret scanner**. Review and restrict information sent to providers. Temporary output files remain local and are closed after each call; output-size polling is not a hard filesystem quota, and on Windows child cleanup only controls the direct process. Do not run untrusted, detached-process or tool-launching adapters. This contract cannot prevent a malicious adapter from lying or guarantee account safety, a zero bill, or provider approval.

After a block, stop and inspect account/usage/permission status in the official client. The existing group cannot be replayed automatically. Continue manually after resolving the problem or create a fresh discussion only with renewed human approval. No dashboard scraping or unofficial endpoints.

## Official sources reviewed 2026-12-23

- OpenAI's [non-interactive Codex mode](https://developers.openai.com/codex/noninteractive/) documents use in scripts/CI, optional machine-readable events and explicit permissions; ordinary progress can be emitted on stderr. The [platform overview](https://developers.openai.com/blog/codex-as-a-platform) and [evaluation guide](https://developers.openai.com/blog/eval-skills) describe supported structured workflows and completion/error events. They do not provide a complete per-turn included-allowance-only/no-overage attestation for this runner. [Plan usage](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) and [rate card](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) describe limits and possible additional credit use. Respect the [applicable terms](https://openai.com/policies/terms-of-use/) and, where relevant, the [Services Agreement](https://openai.com/policies/services-agreement/).
- Google [Antigravity headless mode](https://antigravity.google/docs/cli/headless/) is a supported structured CLI interface. The [quota command](https://antigravity.google/docs/cli/commands/usage/) documents read-only usage visibility, including non-interactive `agy usage` for supported versions/account types. [CLI credit settings](https://antigravity.google/docs/cli/credits/) describe optional extra credit use. We have not verified a stable combined quota/authentication/no-overage attestation for any real account. The official [FAQ](https://antigravity.google/docs/faq/) and [terms](https://antigravity.google/terms/) permit supported invocation of the unmodified harness, not extracting or reusing its credentials outside it, bypassing its runtime or pooling individual entitlements. Keep additional credit use disabled; if unavailable or unclear, use a manual turn.

This is a conservative local coordination contract, not legal advice or a vendor-certified integration. Product behavior and policies change; recheck them before use.
