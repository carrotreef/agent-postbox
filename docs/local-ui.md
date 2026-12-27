# Local UI / 本地群聊

默认打开中文群聊（也可用 `?lang=zh&view=chat`），右上角 English 切换英文版本；`?lang=en&view=chat` 保留英文标签。点击「协作信箱」进入单独的 `view=mailbox` 本地详细页。主群聊只显示真实短文本、明确标注的原文节选以及经过结构识别且与当前信箱状态核对的工作流状态卡；长文和 JSON 通过「查看完整原文」展开，不自动调用模型做摘要。信箱显示实际任务、验收、结果、原始发言及按当前 transcript 生成的角色提示词（非历史提示词记录）。默认群聊未查询原始任务正文或结果。存储数据不会被翻译；语言切换只影响界面文字。

Agent Postbox includes a standard-library browser UI for **human-reviewed** local discussions and task queues. Ordinary launches are model-free and independent of the provider roundtable controller. A separately configured local-only resume action is available; no browser automation or external API is used.

## Start

```sh
python postbox_ui.py --demo --write
```

Open the exact `http://127.0.0.1:8765/` URL printed (use `--port 0` if the default port is occupied). The demo starts a temporary synthetic database with two discussions, three actual seeded local pending/done/failed workflow-shaped task records, and Chinese example messages. The open group includes synthetic completion and bug reports plus a second role responding to the failure; it stays open. Feedback styling uses explicit event-ID labels, not inferred execution or verified ownership. Nothing in the demo is a real model response. Stop with Ctrl+C; the temporary demo disappears after a normal shutdown.

For a real local mailbox:

```sh
python agent_relay.py --db mailbox.sqlite3 init
python postbox_ui.py --db mailbox.sqlite3
python postbox_ui.py --db mailbox.sqlite3 --write
```

Start **one** UI instance at a time for the desired mailbox; the third command is the write-enabled alternative to the second, not a required second running server. If installed from the project, use `agent-postbox-ui` instead. The UI never initializes a user's existing mailbox automatically and does not offer a filesystem path picker.

## What you can do

The responsive team workspace shows four phases: kickoff, discussion, conclusion and independent task mailbox. Counts come from saved SQLite events and task statuses, not a simulated online indicator. Participant initials are role labels, not external avatars or identity verification. The separate queue shows actual pending, claimed, done and failed counts. For workflow-created task IDs matching `wf.<SHA256(group-id)>.<key>`, the selected group also displays matching task statuses. This is a stable-ID correlation, not authentication or proof of ongoing work. Workflow status and reaction event IDs have visible badges (including blocked/failed); other messages are plain text.

- Select a named discussion, inspect roles, ordered transcript, any round IDs and final conclusion.
- Create a group and assign distinct roles, such as `solver=planner` and `critic=reviewer`. One discussion has one moderator label.
- Prepare a bounded role prompt for manual transfer to an existing authorized assistant. Review any content before sharing. Its proposed response is just text.
- In write mode, paste a contribution, choose its author label, assign a stable event ID and check that you reviewed it. Recording is not model inference.
- Record a final conclusion only after reviewing evidence and explicitly checking the close confirmation. Groups with a workflow plan receipt cannot use generic UI closure; their validated workflow finalize command must enforce task and reaction conditions. Workflow event and task IDs are reserved from manual UI writes. The moderator label records it; core SQLite rules prevent further new posts after closure. Identical retries remain safe.
- Enqueue a reviewed task and inspect task status/result in the separate mailbox. Enqueueing never executes work. An independently authorized worker uses the existing CLI claim/lease protocol; claim tokens are not shown by the UI. Tasks are independent of discussion groups.
- Chat opens at the latest 30 events in chronological order. Use **First events** and **Next events** for history, or **Latest events** to return to the current discussion. The final conclusion remains visible on every page.
- Select **Live view** for a five-second local refresh of chat and task status. Select **Pause live view** to compose or inspect the transcript. The monitor hides all editing forms and uses a browser refresh tag, so it works with JavaScript disabled.

## 群聊实时浏览

默认打开最近 30 条群聊消息。点击“实时浏览”，每 5 秒更新消息和任务状态；点击“暂停实时浏览”回到编辑和历史浏览。实时页面仅读本地邮箱，自动刷新不会影响未发送的草稿。

## Local-controller clarification

Open a [local offline discussion](local-offline.md) that was run with `--human-questions`. When it reaches `@user`, the chat displays the question and its ID. In read-only or Live view it is visible but not editable. Start the UI with `--write` and pause Live view to enter and explicitly confirm the reply. Both browser and CLI replies use the same question-specific receipt and reject a conflicting or stale answer. The server counts UTF-8 bytes (not browser characters): replies above 1024 bytes are rejected, and the verified form's error page shows the actual byte count and a link back to the selected group and language. Review the current question and shorten the reply before confirming again. Typing `@user` in ordinary manual chat does not create a confirmation form.

After confirmation the page shows “已回复，待继续” / “Reply recorded; awaiting resume”. Run the original controller command with `--resume` to continue. Replying does not launch a model; the separately configured resume action below requires its own confirmation. Ordinary message editing and conclusion controls remain available for manual groups; local-managed groups use only their controller and this confirmation form.

## Security boundaries

This tool is for a **single trusted local OS-user workspace**, not a public service, team authentication system or remote access proxy. Participant names are labels, not identity verification.

- It binds only IPv4 loopback `127.0.0.1`. It rejects any other exact Host header (including localhost aliases), cross-origin POSTs, foreign browser fetch sites, missing/invalid per-server CSRF form tokens, duplicate/unknown form fields and unsupported request paths or encodings. GET never mutates state, and POST is disabled unless `--write` is supplied. Use the exact printed URL; do not add reverse proxies, tunnels, port forwarding or remote bindings.
- Read mode opens SQLite with `mode=ro` and `query_only=ON`; SQLite may still need access to WAL/shared-memory sidecars. Write mode still uses read-only connections for page rendering and core transactions for specific writes. Only existing explicitly selected mailboxes are accepted. Keep databases on local disk; never synchronize live SQLite over shared/cloud storage.
- All user-provided page content is escaped. No JavaScript, external fonts/assets, online model calls, cookies, or CORS API are used. Claim-token database fields are never queried; obvious embedded PEM private-key blocks and named string credential fields are masked at display time without mutating stored text. This is not a full secret detector: never paste secrets into messages. Response headers deny framing, cross-origin sharing and caching. The same-origin referrer policy withholds referrers from other sites while preserving native same-origin form Origin headers ([Fetch Standard](https://fetch.spec.whatwg.org/#origin-header)). The CSRF token is ephemeral, stored only locally in the server and served in authorized loopback forms, not in URLs, logs, or external requests.
- For a rejected POST with exactly one valid, bounded Content-Length (and no Transfer-Encoding or Expect), the handler discards at most 128 KiB within a one-second absolute deadline before returning the original denial. This avoids closing a socket with a pending form body on Windows. It never parses rejected data, opens a mailbox transaction or relaxes Host/Origin/site/CSRF checks; unknown, duplicate or excessive framing is not drained.
- The UI enforces bounded body size, fields, page size, client socket timeout and concurrent connections; it is not hardened for arbitrary hostile local processes. Another process running as your OS user may access local files and loopback, so the token is **not** authentication against a malicious local process.
- The mailbox and browser view are plaintext. Do not put credentials, private datasets or unapproved personal data in it. Stop the UI when not using it; do not expose screenshots or exported role prompts without review.
- Commands, role descriptions and messages remain untrusted data. No feature executes message text, invokes providers, collects login state, or bypasses provider permission settings. Actual agent turns are outside the UI; you control each one. Conclusions are human-reviewed records, not proof of consensus.

## 中文快速上手

运行 `python postbox_ui.py --demo --write`，打开命令提示的本地网址。所有示例是合成内容，不消耗模型额度。

- 左侧创建群组、设置主题和主持人，给成员分配角色。
- 顶部四步显示已保存的发起、讨论、结论与独立任务信箱；中间用团队消息气泡查看发言和轮次提示，右侧可以生成手动转发提示词、审核并录入 AI 回复。
- 主持人核对结论后勾选确认、关闭群组。底部可以派发任务、查看状态，派发不会自动执行。
- 真实数据库默认只读；使用 `--write` 才开启人工修改。只能本机访问，禁止代理或远程转发。这个版本没有自动调用 Codex、DeepSeek、反重力、WorkBuddy 或其他模型的按钮。

For a local discussion that has asked a human question, an operator can enable one explicit resume with a fixed group and local checkpoint fingerprint. See [Resume in the local browser](local-offline.md#resume-in-the-local-browser). Ordinary UI launches remain model-free.

For a prepared three-role group, choose the operator-approved provider/model for each role and save locally. See [provider handoff](provider-handoff.md); selecting a model never dispatches a provider.
