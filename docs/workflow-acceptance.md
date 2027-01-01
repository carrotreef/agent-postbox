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

These are historical results for specific commits. They do not certify a combined
release. Use a fresh checkout and a disposable mailbox for each run. Keep proof
files, client data and raw transcripts local.

### macOS import and handoff / macOS 导入与人工交接

**Baseline.** [PR #17](https://github.com/carrotreef/agent-postbox/pull/17)
at `cff12e79c4d982d35666709900e180c16494b49b`. The import check used macOS 27
on Apple silicon, Python 3.12.16 and WorkBuddy Desktop 5.2.6. The Skill version
is 0.2.0. Use the commit and package contents to distinguish builds with the same
version.

**Build the package.** Use a fresh Bash or zsh session with Python 3.12.
Stop if a command fails, the checkout differs from the pin, or the worktree contains changes.

```sh
set -eu
tmp=$(mktemp -d)
git clone https://github.com/carrotreef/agent-postbox.git "$tmp/src"
cd "$tmp/src"
git fetch origin refs/pull/17/head
pin=cff12e79c4d982d35666709900e180c16494b49b
git checkout --detach "$pin"
test "$(git rev-parse HEAD)" = "$pin"
test -z "$(git status --porcelain)"
python3 --version
python3 tools/build_workbuddy_skill.py --output "$tmp/skill.zip"
shasum -a 256 "$tmp/skill.zip"
unzip -Z1 "$tmp/skill.zip"
```

The [recorded import](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8140719208)
and [independent package check](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8141353790)
agree on these values.

| Artifact | Recorded SHA-256 |
| --- | --- |
| ZIP | `b93c4b37bc48b089faad52948a241207a4f00e7aae645b3c9eec9e9a7bc57ec4` |
| Bundled agent_relay.py | `699afd3362f2782f88883635403850b6fac0617fb8f18435d21294d0155d4979` |

Check that the archive contains only `LICENSE`, `SKILL.md` and
`scripts/agent_relay.py` under `agent-postbox/`. Investigate any mismatch
before importing or running it. The desktop check and offline replay are
independent. Skip the desktop step if you only need to run the CLI example.

**Desktop discovery — PASS.** In an authorized test workspace, check that
Agent Postbox is absent from 技能 → 我安装的. Choose 添加技能 → 上传技能,
select the local ZIP and let the client run its checks. Confirm a new
`agent-postbox` entry in the installed list. The original run observed the
list grow from one to two entries. It did not capture the final safety rating
or test an in-place upgrade.

**Offline replay — PASS.** Continue in the same shell. This small example
uses fixed replies and the extracted CLI. It requires no desktop client or
model. Check the script hash against the table before proceeding.

```sh
unzip -q "$tmp/skill.zip" -d "$tmp/unpacked"
cli="$tmp/unpacked/agent-postbox/scripts/agent_relay.py"
shasum -a 256 "$cli"
```

```sh
postbox_demo() {
  python3 "$cli" --db "$tmp/demo.sqlite3" "$@"
}
postbox_demo init
postbox_demo group-create demo --moderator human --member solver=solver \
  --member reviewer=reviewer --topic arithmetic --body 'Check 2+2.'
postbox_demo group-post demo --from solver --id answer --body '2+2=4'
postbox_demo group-prompt demo --for reviewer --plain
read_demo_proof() {
  postbox_demo group-read-reviewed demo --for reviewer > "$tmp/view.json"
  python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["read_proof"]))' \
    < "$tmp/view.json" > "$tmp/proof.json"
}
post_demo_review() {
  postbox_demo group-post-reviewed demo --from reviewer --id check \
    --proof-file "$tmp/proof.json" --body 'Verified 2+2=4.'
}
read_demo_proof
postbox_demo group-post demo --from human --id update --body 'Verify the sum.'
postbox_demo group-view demo > "$tmp/before.json"
stale_rc=0
post_demo_review 2>"$tmp/error" || stale_rc=$?
test "$stale_rc" -eq 2
grep -F STALE "$tmp/error"
postbox_demo group-view demo > "$tmp/after.json"
cmp "$tmp/before.json" "$tmp/after.json"
read_demo_proof
postbox_demo group-prompt demo --for reviewer --plain
```

The first prompt should contain the solver's answer. The stale write must
exit 2 with `STALE` and leave the transcript unchanged. Read the updated
prompt and confirm the reply is still appropriate before posting it twice.

```sh
post_demo_review > "$tmp/first.json"
post_demo_review > "$tmp/replay.json"
python3 - "$tmp/first.json" "$tmp/replay.json" <<'PYTHON'
import json, pathlib, sys
first, replay = [json.loads(pathlib.Path(p).read_text()) for p in sys.argv[1:]]
assert first["created"] is True and replay["created"] is False
assert first["event"] == replay["event"]
assert first["receipt_id"] == replay["receipt_id"]
PYTHON
postbox_demo group-prompt demo --for solver --plain
```

The solver should see the review once in the transcript. An identical retry returns the same
event and receipt. Dispose of the temporary checkout and mailbox after use.

**Human transfer — PASS for one supervised turn.** The
[handoff report](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8213327441)
and [independent review](https://github.com/carrotreef/agent-postbox/issues/1#issuecomment-8213444427)
cover a separate run. To repeat it, use a new synthetic group and authorized
clients. Stop if client access or model use has not been approved.

1. Have Codex post a synthetic review task after the kickoff. Have the operator
   relay the WorkBuddy review and its `read_proof` to Codex without posting yet.
2. Re-read the group for the same participant. Compare all five proof fields
   (`version`, `group`, `participant`, `last_seq`, `digest`). On any mismatch,
   stop and review the new context.
3. After human review, have Codex post the approved summary on behalf of the
   WorkBuddy role. Read it back as Codex and retry the identical write.
   In the recorded run, the sequence advanced from 2 to 3 and stayed at 3
   after replay. The event and receipt matched.

**Limits.** The installed script matched the package. WorkBuddy's runtime
script identity and model calls were `not_verified`. Autonomous posting and
continuation were `not_run`. The operator transferred the result and Codex
wrote the summary.

### Windows independent acceptance / Windows 独立验收

Use Python 3.12 in an isolated environment and a new disposable checkout
for each candidate. Start with #17. Check that HEAD matches the pin below
and that `git status --porcelain` is empty before installing dependencies.
Stop on any failed command or unexpected output.

```powershell
git clone https://github.com/carrotreef/agent-postbox.git postbox-acceptance-17
Set-Location postbox-acceptance-17
git fetch origin refs/pull/17/head
git checkout --detach cff12e79c4d982d35666709900e180c16494b49b
git rev-parse HEAD
git status --porcelain
python --version
python -m pip install ".[mcp]"
python -c "from importlib.metadata import version; print(version('mcp'))"
python -m unittest discover -s tests -v
python -m unittest discover -s tests -p test_reviewed_adapters.py -v
```

Only setup may require downloading dependencies. Test execution requires
no provider account, inference or external mailbox.

**Check #17 before recording a pass.** Use the same Python interpreter
for installation and both runs. Confirm the version printed above matches
the [pinned MCP extra](https://github.com/carrotreef/agent-postbox/blob/cff12e79c4d982d35666709900e180c16494b49b/pyproject.toml#L16)
(`mcp==1.29.0`). Without MCP, unittest can exit 0 while skipping the
stdio checks. Require 172/172 passes in the full run and 4/4 in the
reviewed-adapter rerun, with zero skips in both. Verify that the verbose
full run reports `ok` for each of these tests.

- `test_real_stdio_stale_commit_reconnect_replay` (also in the 4-test rerun)
- `test_real_mcp_stdio_roundtrip`
- `test_actual_scoped_mcp_stdio`

For #20 and #21, repeat the checkout steps in separate directories with
the corresponding PR number and commit from the table. After setup, run
`python examples/workflow_acceptance.py` and record the JSON on stdout
and PowerShell's `$LASTEXITCODE`. Expect exit 0, `offline_status=pass` and
all five lanes passing. A missing or skipped test does not count as a pass.

| Frozen candidate | Independent Windows result | Evidence / boundary |
|---|---|---|
| #17 `cff12e79c4d982d35666709900e180c16494b49b` | 172/172 tests (70.495s). Reviewed-adapter subset rerun 4/4 (6.292s) | [Recorded Windows run](https://github.com/carrotreef/agent-postbox/pull/17#issuecomment-8086741019). Actual local MCP stdio and extracted Skill CLI, parallel bridges, invalid/stale proof rejection, exact receipt replay and legacy behavior. |
| #20 `66264d5d0bb45b3b44515ff843e1483dac14048c` (tree `67a32fcdb177f9c21070574f58439be00553a449`) | Two serial runs, each 5/5 lanes, 41/41 named/unit cases including HTTP UI 33/33, CLI demo PASS, exit 0 | [Recorded Windows runs](https://github.com/carrotreef/agent-postbox/pull/20#issuecomment-8120255492). Earlier [WinError 10053](https://github.com/carrotreef/agent-postbox/pull/20#issuecomment-8118287417) remains in the history. Neither fixed-version run reproduced it. |
| #21 `e7d19cc469a82431f64847c44902297a25c84a24` (tree `5ac0fdce5d29895bea23b3d84e7e68d721ed47fa`) | Windows Python 3.12.10, 5/5 lanes, 44/44 cases including HTTP UI 36/36 (25.409s), CLI demo PASS, exit 0 | [Recorded Windows run](https://github.com/carrotreef/agent-postbox/pull/21#issuecomment-8125180330). Validated local relative return navigation, UTF-8 byte limit (1026/1028 rejected, 1024 retry), original group/language recovery and zero logical writes on rejected negatives. |

The four reviewed-adapter cases are part of the 172 tests. The 41 and 44
totals include the HTTP UI cases. The CLI demo is a separate lane.
The original #20 and #21 checks used reconstructed trees matching the
recorded tree IDs. The checkout steps above reproduce those source trees.
See the [#17 CI commands](https://github.com/carrotreef/agent-postbox/blob/cff12e79c4d982d35666709900e180c16494b49b/.github/workflows/ci.yml)
and [#21 acceptance runner](https://github.com/carrotreef/agent-postbox/blob/e7d19cc469a82431f64847c44902297a25c84a24/examples/workflow_acceptance.py).

**Limits.** These Windows checks did not exercise desktop Skill import,
vendor inference or automatic cross-vendor handoff. The #18 diagnostic
remained blocked at the time of the reports. The combined release candidate
still needs its own checks, CI and human review.
