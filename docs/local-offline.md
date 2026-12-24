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

A closed conversation means all its turns finished, not that the answer was independently verified. Review the original task and final claims; several roles using the same weights can reinforce the same mistake.

This is an offline model path, not the subscription-client adapter: existing roundtable v2 provider-status requirements and human-mediated external clients are unchanged.

## 中文

输入一次任务，控制器将预设的方案、审查角色自动分派；两轮讨论中各角色读取已完成的共享消息，最后由主持人总结。失败会在群内发 `@user` 状态；复核后按相同参数加 `--run --resume`，已经完成的轮次不重跑。当前是同一个本机权重的独立角色提示，不代表多个不同厂商客户端已经同步接入。
