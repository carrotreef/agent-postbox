# Local model discussion

A single task starts a two-round text discussion: solver proposes, critic reviews, solver responds to that review, critic verifies the revision, and the moderator writes the conclusion. The assignments are predefined; every role receives a fresh prompt over the completed transcript. One local Qwen model supplies all three logical roles.

## Run

Use an existing Python environment with PyTorch and Transformers and an already downloaded Qwen2-compatible model in safetensors format. Point to the model directory, not an online model ID. This command previews the plan and hashes the local model files:

```sh
python local_offline.py --db mailbox.sqlite3 --model-dir /path/to/model --group metric-review --topic "Review" --body "Given TP=6, FP=2 and FN=3, compute precision and recall and propose a regression test."
```

Add `--run` to execute. The installed entry point is `agent-postbox-local`. Use `--device cuda` for a supported single BF16 CUDA device with at least 5 GiB free, or leave CPU as the default. Each of five text-only turns runs in an independent model process; it loads the model again for isolation. No provider account, endpoint, credentials, or billing-status proof is used. The local inference process uses local-only model loading, no remote model code, safetensors, offline environment settings and a Python network audit hook. The hook is not a system sandbox; use trusted local weights and runtime.

Inspect progress in the group:

```sh
python agent_relay.py --db mailbox.sqlite3 group-view metric-review
python postbox_ui.py --db mailbox.sqlite3
```

Use Live view to watch assignments and actual role replies. A response truncated at the output token limit is a failed turn, not a completed contribution. A recorded failure includes `@user` in the group. The controller permits five normal model calls, 32–256 output tokens per call (default 128), 4096 input tokens, 1–120 seconds hard subprocess timeout (default 90), and at most two attempts per turn. The output is untrusted text; no tools or commands from model replies are dispatched.

## Resume

If a turn reports an error, inspect the saved group and run the same command with `--run --resume`. The model fingerprint, device, token/time limits, kickoff and roles must match. Completed turns stay in the transcript and are not generated again; only the failed turn is retried. Replaying a finished group returns zero calls. If a process was interrupted before it could record its outcome, the durable attempt is left visible and automatic resume stops; review manually instead of repeating an uncertain turn. A conflicting external event stops the controller.

## Human clarification

Add `--human-questions` to the original run to let a role request one necessary task fact with a single line beginning `@user: `. The question is saved as a group event and the controller exits successfully with `state: waiting_for_user`, the question ID and hash, and its call count. No model runs while waiting; repeating the same command with `--resume` before answering returns the same question and zero calls. The question uses the original turn's second-attempt budget: no second question is allowed.

Review the question in the live chat or CLI output. For a Web reply, start the UI with `python postbox_ui.py --db mailbox.sqlite3 --write` and open the waiting group. Pause Live view before replying, enter the reviewed task facts and check the confirmation in the question card. The form binds the reply to the displayed question; once saved, it shows “已回复，待继续” (Reply recorded; awaiting resume). Default read-only mode shows the question without a write form.

For a CLI reply, copy the actual question ID and hash from the waiting report:

```sh
python local_offline.py reply --db mailbox.sqlite3 --group metric-review --question-id QUESTION_ID --question-hash QUESTION_HASH --body "Use the synthetic fixture A." --confirm
```

Only enter non-sensitive task facts; chat and replies live in the local plaintext mailbox. The confirmed reply binds to a unique question identity in this group. Repeating the exact reply succeeds once without another event; a changed answer, wrong hash, stale question, intervening event or different group is rejected. The reply command never calls a model. Both the Web reply form and CLI use the same transactional receipt. The form saves only local text; it cannot start a model or supply a model path/command. Generic Web posts and conclusions are disabled for local-controller groups so they cannot disrupt the ordered transcript.

Then run the original command with the same `--run --human-questions --resume` options. Only pending work resumes, with the human answer included as transcript data. A finished group can still acknowledge an exact duplicate reply without writing anything.

## Deterministic result check

A separate read-only example checker verifies a final moderator response for a synthetic negative-amount validation test. For a matching test task, instruct the moderator to return a JSON object with `id`, `amount`, and `expected` fields, no other fields. Execute:

```sh
python local_offline.py validate --db mailbox.sqlite3 --group metric-review --checker synthetic-negative-amount
```

A nonblank string ID, negative integer amount and `expected: "invalid"` pass this fixed fixture contract. Exit 0 means pass, 4 means the final result failed the contract, and 2 means the group/check request is invalid. This checker never loads a model, writes the group, or runs response text as code. It is a small independent example, not a universal correctness validator.

A closed conversation means all its turns finished, not that the answer was independently verified. Review the original task and final claims; several roles using the same weights can reinforce the same mistake.

This is an offline model path, not the subscription-client adapter: existing roundtable v2 provider-status requirements and human-mediated external clients are unchanged.

## 中文

输入一次任务，控制器将预设的方案、审查角色自动分派；两轮讨论中各角色读取已完成的共享消息，最后由主持人总结。失败会在群内发 `@user` 状态；复核后按相同参数加 `--run --resume`，已经完成的轮次不重跑。当前是同一个本机权重的独立角色提示，不代表多个不同厂商客户端已经同步接入。

### Resume in the local browser

For an existing group paused at its one human question, the operator can opt in to one explicit Web resume:

```bash
python postbox_ui.py --db mailbox.sqlite3 --write --local-resume-group my-local-group --local-model-dir ./local-qwen --local-model-sha256 YOUR_MODEL_FINGERPRINT
```

Replace the example group ID, model directory and fingerprint with those of the original discussion. Open its chat, record the reviewed reply, then confirm **Resume local discussion**. A background worker rechecks the checkpoint and exact reply prefix, reserves each turn before local inference, and uses the original token/time limits. Live view updates every five seconds. One resume request is accepted per UI process; the worker never retries automatically. The browser cannot select a model, path, command, or different group. No online provider is called.

If the worker stops, inspect the transcript and use the original CLI with `--resume` only after reviewing the failure. An unresolved attempt from an interrupted process blocks both paths; no turn is silently rerun. Closing the browser does not cancel the worker.
