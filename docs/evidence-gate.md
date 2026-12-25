# Fixed evidence acceptance fixture

Use a disposable local mailbox to run one deterministic test of evidence-gated
collaboration. The controller creates the group and protected plan in one
transaction. It does not invoke providers, read arbitrary files, execute artifact
content or accept self-reported verdicts.

Task: quantity is an integer in the inclusive range 1–10. A proposed JSON test
for quantity 11 has exactly `id`, `quantity`, and `expected`. The independent
checker requires `expected: "invalid"`. The artifact is exact UTF-8 JSON text
of at most 1024 bytes; the record captures the byte length, SHA-256, revision,
artifact ID, content type, task reference and acceptance reference.

Commands (substitute the installed `agent-postbox-evidence` or
`python evidence_gate.py`):

```sh
agent-postbox-evidence --db fixture.sqlite3 --group boundary init
agent-postbox-evidence --db fixture.sqlite3 --group boundary submit --revision 1 --content '{"id":"upper","quantity":11,"expected":"valid"}'
agent-postbox-evidence --db fixture.sqlite3 --group boundary verify --revision 1 --sha256 <A_SHA>
agent-postbox-evidence --db fixture.sqlite3 --group boundary submit --revision 2 --previous-sha <A_SHA> --content '{"id":"upper","quantity":11,"expected":"invalid"}'
agent-postbox-evidence --db fixture.sqlite3 --group boundary verify --revision 2 --sha256 <B_SHA>
agent-postbox-evidence --db fixture.sqlite3 --group boundary close --revision 2 --sha256 <B_SHA>
```

Copy the displayed SHA-256 from each submission into its next command. The
first check returns failed evidence and an objection bound to its revision and
digest. The revision must refer to that exact predecessor. The verifier sees
only current bytes and the fixed rule, not an earlier verdict. Closing needs
independent acceptance and no unresolved objections. Exact retries of current
verification/closing are idempotent; stale revisions, conflicting content and
changed transcripts stop. A second rejected revision remains blocked.

Inspect the durable artifact, objection, revision, verdict and conclusion in
`agent-postbox --db fixture.sqlite3 group-view boundary`, the local chat's
expandable message details, or `group-html`. The fixture reuses the existing
protected local-plan and controller event namespace. Older v3 local controllers
reject this different plan/role contract, and the ordinary close route is
disabled. An external ordinary chat message may invalidate the verified prefix;
the fixture then stays open for review. This is a synthetic acceptance example,
not a general artifact verifier or an authentication boundary against direct
SQLite manipulation.
