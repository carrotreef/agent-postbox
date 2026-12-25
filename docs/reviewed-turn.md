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
