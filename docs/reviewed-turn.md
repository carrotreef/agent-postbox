# Ordinary group reviewed turns

These optional core functions support a participant who reads a particular
group, considers its untrusted transcript, then submits one reviewed message.

- `group_read_reviewed(db, group_id, participant, *, limit=100)` returns
  `context`, `read_proof`, and `earlier_messages_omitted` (integer count).
  Context matches the inner group-prompt structure: topic, members, participant,
  role, events (sequence, author, kind, body), and a boolean omission flag.
  It includes kickoff plus at most 1–100 recent non-kickoff messages, with
  a 48 KiB body budget. The proof is independent of this display window.
- Read proof: exact object `{version:1, group, participant, last_seq, digest}`.
  Digest is SHA-256 over framed canonical UTF-8 JSON: complete group metadata
  and participant, followed by all complete events in sequence order. Each frame
  has an eight-byte big-endian length; the prefix is
  `agent-postbox-reviewed-turn-v1\x00`. Canonical JSON uses sorted keys, no
  extra separators, and no NaN.
- `group_compare_and_post(db, group_id, event_id, author, body, read_proof)`
  returns `{created, event, read_proof, receipt_id}`. Event is the original
  stored event dictionary. Within one write transaction, a new ID requires
  the exact current snapshot and records the event and receipt together.
  A successful receipt is stable across exact retries, even after new events
  or group closure; reuse the original ID, bytes and proof after a lost ACK.

`ReviewedTurnError.code` is `STALE` (snapshot changed or closed),
`CONFLICT` (ID already used without matching reviewed receipt, or differing
body/proof), or `INVALID_PROOF` (malformed request, group/role mismatch,
reserved ID or unsupported managed group). Rejections create no event or
receipt. An ordinary legacy post remains valid and invalidates pending proofs
for that group only. The additive v3 receipt table is created on first
successful reviewed post; old ordinary clients continue working.

This API excludes controller-managed groups. Read proof is a freshness binding,
not role authentication or evidence that a participant actually read the
context. The caller must present the reviewed context and obtain its own human
authorization. Use separate connections and no outer transaction when invoking
these functions.

## Optional MCP / bundled Skill interface

For an ordinary open group, add `--reviewed` to the usual local MCP
`postbox_mcp.py --db PATH --group GROUP --participant NAME --write` command.
Do not combine it with `--handoff-turn`. Omit `--write` for read-only
inspection. In reviewed mode the existing `read_group` tool returns the
context, exact read proof and omission count. The `post_message` tool requires
`turn_id`, `message`, and `read_proof`. Its successful response includes
`created`, `seq`, `event_id`, `participant`, `read_proof`, and
`receipt_id`. STALE, CONFLICT, INVALID_PROOF are MCP tool errors; an
uncertain write needs an exact replay, not a new ID.

For a local Skill, use the installed CLI or the bundled standalone Python:

```sh
agent-postbox --db fixture.sqlite3 group-read-reviewed review --for solver
agent-postbox --db fixture.sqlite3 group-post-reviewed review --from solver --id turn-001 --proof-file proof.json --body-file approved-response.txt
```

Save only the returned read_proof object in proof.json (UTF-8 JSON).
Review context and count of omitted messages, and get human approval before
posting. On STALE reread, reconsider and get approval of the new proposed
text with a fresh attempt ID. On an uncertain response retry exactly the
original ID, proof and UTF-8 body. Do not fall back to ordinary posting.
Read proof freshness does not authenticate a role or establish that the
agent read omitted context. Older ordinary clients are not forced to use
reviewed mode.

The regression suite exercises real extracted Skill CLI and separate MCP
stdio processes with a synthetic mailbox; it does not attest that a vendor
desktop client imported the bundle or performed model inference.
