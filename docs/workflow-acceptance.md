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

## Independent platform checks / 跨平台独立验收

These records cover individual PR snapshots. They do not exercise the
optional operator scenario above or certify a combined release. Use fresh
disposable directories and synthetic mailboxes. Stop if the checkout is
dirty or the commit differs from the recorded pin.

### Windows independent acceptance / Windows 独立验收

Use a new disposable checkout for each PR, with Python 3.12 in an isolated environment. Fetch the corresponding PR ref, detach at its exact SHA below, and compare `git rev-parse HEAD` against the pin. Check `git status --porcelain` before running. Do not use a working project checkout or existing mailbox.

```powershell
git clone https://github.com/carrotreef/agent-postbox.git postbox-acceptance-17
Set-Location postbox-acceptance-17
git fetch origin refs/pull/17/head
git checkout --detach cff12e79c4d982d35666709900e180c16494b49b
git rev-parse HEAD
git status --porcelain
python --version
# In the isolated environment, only if the MCP extra is missing:
python -m pip install ".[mcp]"
python -m unittest discover -s tests -v
python -m unittest discover -s tests -p test_reviewed_adapters.py -v
```

The optional MCP dependency installation is a setup step. The test executions themselves require no provider account, inference or external mailbox. For #20 and #21, use separate fresh checkouts and the same fetch/check procedure with their respective PR numbers and pins, then run `python examples/workflow_acceptance.py`. Record stdout JSON plus exit code; expected `offline_status=pass` and all five lanes passing, with no missing/skipped test masquerading as PASS. Do not use the synthetic lanes to infer real client readiness.

| Frozen candidate | Independent Windows result | Evidence / boundary |
|---|---|---|
| #17 `cff12e79c4d982d35666709900e180c16494b49b` | 172/172 tests (70.495s), reviewed-adapter subset rerun 4/4 (6.292s) | [Recorded Windows run](https://github.com/carrotreef/agent-postbox/pull/17#issuecomment-8086741019). Actual local MCP stdio and extracted Skill CLI, parallel bridges, invalid/stale proof rejection, exact receipt replay and legacy behavior; not a WorkBuddy desktop runtime test. |
| #20 `66264d5d0bb45b3b44515ff843e1483dac14048c` (tree `67a32fcdb177f9c21070574f58439be00553a449`) | Two serial runs, each 5/5 lanes, 41/41 named/unit cases including HTTP UI 33/33, CLI demo PASS, exit 0 | [Recorded Windows runs](https://github.com/carrotreef/agent-postbox/pull/20#issuecomment-8120255492). Earlier [WinError 10053](https://github.com/carrotreef/agent-postbox/pull/20#issuecomment-8118287417) remains in the history. It did not recur in these two runs. |
| #21 `e7d19cc469a82431f64847c44902297a25c84a24` (tree `5ac0fdce5d29895bea23b3d84e7e68d721ed47fa`) | Windows Python 3.12.10, 5/5 lanes, 44/44 cases including HTTP UI 36/36 (25.409s), CLI demo PASS, exit 0 | [Recorded Windows run](https://github.com/carrotreef/agent-postbox/pull/21#issuecomment-8125180330). Validated local relative return navigation, UTF-8 byte limit (1026/1028 rejected, 1024 retry), original group/language recovery and zero logical writes on rejected negatives. |

The 4/4 reviewed tests are a subset rerun already included in 172. 41 and 44 include HTTP UI counts. The CLI demo is a separate lane, not an extra unittest. See [#17 CI commands](https://github.com/carrotreef/agent-postbox/blob/cff12e79c4d982d35666709900e180c16494b49b/.github/workflows/ci.yml), [#21 acceptance runner](https://github.com/carrotreef/agent-postbox/blob/e7d19cc469a82431f64847c44902297a25c84a24/examples/workflow_acceptance.py). #20 and #21 independent runs used reconstructed Git trees matching the pins; the fresh-checkout commands above are the reproducible equivalent.

These Windows tests did not cover desktop Skill import, discovery or vendor inference. See the macOS section for human transfer. WorkBuddy actual runtime execution remains `not_verified`, autonomous write/continuation `not_run`, multi-vendor automatic closed loop not verified. #18 zero-inference diagnostic remains separate and blocked. Final integrated release candidate, formal human approval and CI are still required.

### macOS independent acceptance / macOS 独立验收

Chloe-nly checked [#17](https://github.com/carrotreef/agent-postbox/pull/17)
on macOS 27 (arm64) with Python 3.12.16 and WorkBuddy Desktop 5.2.6.
The [import and offline checks](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8140719208)
and [human handoff](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8213327441)
were separate observations.

#### Build and inspect the archive

Use a disposable checkout with Python 3.12.16 active. Run the following
shell blocks in the same session. Confirm the pin and clean status before
building.

```sh
git clone https://github.com/carrotreef/agent-postbox.git postbox-macos-17
cd postbox-macos-17
git fetch origin refs/pull/17/head
git checkout --detach cff12e79c4d982d35666709900e180c16494b49b
git rev-parse HEAD
git status --porcelain
python --version
```

```sh
tmp=$(mktemp -d)
archive="$tmp/agent-postbox-workbuddy-v3.zip"
python tools/build_workbuddy_skill.py --output "$archive"
shasum -a 256 "$archive"
unzip "$archive" -d "$tmp"
shasum -a 256 "$tmp/agent-postbox/scripts/agent_relay.py"
```

Compare with the [corrected v3 archive record](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8141353790)
for Skill 0.2.0. The archive contains `LICENSE`, `SKILL.md` and
`scripts/agent_relay.py` under `agent-postbox/`.

| Artifact | Recorded SHA-256 |
|---|---|
| v3 ZIP | `b93c4b37bc48b089faad52948a241207a4f00e7aae645b3c9eec9e9a7bc57ec4` |
| Relay script (also checked after installation) | `699afd3362f2782f88883635403850b6fac0617fb8f18435d21294d0155d4979` |

#### Desktop import and human handoff

1. In a fresh test profile, choose Skills → 添加技能 → 上传技能 and select
   the verified ZIP. Leave automatic installation unchecked and keep
   scanning enabled. Check 我安装的 for `agent-postbox` and its description.
   The recorded count rose from one to two. The final scan rating was
   not captured. In-place upgrades were not tested.
2. For the recorded single turn, the user copied WorkBuddy's review and
   read proof into Codex. Codex compared `version`, `group`, `participant`,
   `last_seq` and `digest` against an independent reviewed read at sequence 2.
   Stop on any mismatch. If stale, read again and review the new context
   before requesting approval. Never substitute a fresh proof for an old
   review or fall back to an unreviewed post.
3. After approval, Codex posted the checked summary **on behalf of**
   `workbuddy` with the returned proof. The post appeared at sequence 3.
   Exact replay returned the same receipt without adding a message, and
   Codex read back the review. See the [follow-up verification](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8213444427).

The matching proof and installed script hash do not establish which tool
WorkBuddy executed. Direct runtime execution remains `not_verified`.
No provider inference was independently verified. Autonomous posting and
continuation were `not_run`.

#### Offline reproduction of the receipt check

This local substitute uses the extracted CLI for both roles. It requires
no desktop session. It generates its own proof solely for this synthetic
example and does not reproduce the human transfer.

```sh
postbox_check() {
  python "$tmp/agent-postbox/scripts/agent_relay.py" --db "$tmp/mail.sqlite3" "$@"
}
postbox_check init
postbox_check group-create review-01 --moderator human --member codex=author \
  --member workbuddy=reviewer --topic 'Packing' --body 'Check the full-box boundary.'
postbox_check group-post review-01 --from codex --id sample-01 \
  --body 'For positive n and capacity six, check boxes(n) = n // 6 + 1.'
postbox_check group-read-reviewed review-01 --for workbuddy > "$tmp/read.json"
cat "$tmp/read.json"
python -c 'import json,sys; json.dump(json.load(sys.stdin)["read_proof"],sys.stdout)' \
  < "$tmp/read.json" > "$tmp/proof.json"
```

Check the two messages and proof before posting the synthetic review.
Run the same reviewed command twice to check deduplication.

```sh
for attempt in 1 2; do
  postbox_check group-post-reviewed review-01 --from workbuddy --id wb-review-01 \
    --proof-file "$tmp/proof.json" \
    --body 'Six items need one box, not two. Use (n + 5) // 6.'
done
postbox_check group-read-reviewed review-01 --for codex
postbox_check group-view review-01
```

Expect `created` to change from `true` to `false` with the same `receipt_id`
and a single review at sequence 3. The separate offline stale-proof check
rejected an intervening context change with `STALE` and left the group
unchanged.
