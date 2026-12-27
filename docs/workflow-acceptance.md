# User workflow acceptance matrix

Run from a clean checkout with Python 3.10+:

```sh
python examples/workflow_acceptance.py
```

No model, API, credentials, actual client, external mailbox or network
operation is needed. The runner invokes the existing CLI demo and selected
existing unittest cases on disposable synthetic databases, plus the local
HTTP UI suite; it emits a machine-readable status matrix to stdout and
unittest diagnostics to stderr. A skip, failure or missing named case is
not a pass. No live-gate status is inferred from offline tests.

| User step | Offline proof | Current boundary |
|---|---|---|
| Kickoff → two roles discuss and moderator assigns | Real workflow demo CLI, two fake subprocess roles; atomic plan, exact replay | Not real provider inference |
| Two workers claim, report done/failed | Scoped claims, terminal status, repeated sync, feedback on known recall bug | Worker execution is human-authorized, not automatic repair |
| Reassign interrupted work | Lease expiration, replacement worker for same recipient, former claim token fenced | No dynamic reassignment across agents or automatic repair of terminal failures |
| Other roles critique failure, human concludes | Demo reaction and unresolved issue recorded; reviewed manual bridge uses exact proposal/transcript receipt | A suggestion is not an executed fix; human-reviewed fixture is not real human/vendor provenance |
| @user → confirmed reply → resume | Separate local-controller fixture, exact replay, changed reply rejected, completed turns not repeated | Fake local generator; not the same group as the assignment demo |
| Failure/interruption recovery | Local failure broadcast, pending retry, unresolved attempt stops automatic continuation | Unknown side effects require independent human review |
| UI reads and mutates permitted state | Local HTTP tests incl. question/reply/resume, status and security checks | Not a manual desktop walkthrough |
| Real vendor preflight and thread | Official CLI evidence must be reported separately at fixed build/SHA | Zero-turn readiness is not successful inference; #18 remains separate |
| Real multiple independent vendor roles and one full closed loop | Not run | Not verified |

## Optional operator-run acceptance (not executed by this runner)

Use **only** the following synthetic task: TP=3, FP=1, FN=2; calculate
precision and recall, identify a denominator error, and obtain independently
checked precision=0.75 and recall=0.60.

1. Start one fresh group and record recipient/role labels. Kick off with the
   fixed task. For manually bridged real clients, follow
   [manual proposal import](workflow.md#human-reviewed-manual-bridge-no-provider-adapter);
   review each message and proposal independently. Preserve the exact receipt.
2. Claim the two tasks and intentionally simulate one worker failure. Verify
   the failure is visible, another role reads it, and the task state remains
   failed. Test an interrupted claim separately with a replacement worker:
   no old-token completion. Do not equate recovery with automatic reassignment.
3. Ask a necessary synthetic clarification (e.g. confirm FN=2). Use the
   [local question/reply workflow](local-offline.md#human-clarification) for
   the supported separate local-controller path. Confirm the exact question,
   replay safely, inspect the pending-only resume and the final transcript.
4. Independently check the final arithmetic and unresolved issues. Only
   finalize when the human decides; if a stage is unavailable or a task fails,
   mark that stage blocked rather than inventing a model reply.

For real-client acceptance, distinguish (a) human-reviewed transfer, (b)
official CLI **non-inference** result, and (c) separately authorized live
model inference. Record exact public commit SHA, OS/client version, mode,
stage status, number of actual calls (not role labels), redacted error
category and whether human intervention was required. Do not include raw
conversations, identifiers, tokens, account information, local paths or
credentials in a public report. A zero-turn probe must not call inference.
Real inference is outside the scope of this executable and must not be
started without existing authorization, supported entitlement and safety gates.
