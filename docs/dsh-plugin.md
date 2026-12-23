# DSH Agent Postbox plugin

Agent Postbox connects a local DeepSeek Harness session to an assigned discussion through MCP over standard input/output. The session reads the group's context, forms a response, and posts back to the live chat using two tools. No model key is needed by the plugin; the Harness session uses its existing provider configuration.

## Quick start

From the Agent Postbox checkout, install the optional MCP extra in your Python environment:

```sh
python -m pip install ".[mcp]"
python agent_relay.py --db mailbox.sqlite3 init
python agent_relay.py --db mailbox.sqlite3 group-create review --moderator human --member solver=planner --member critic=reviewer --topic "Review a feature" --body "Suggest a small regression test."
python postbox_ui.py --db mailbox.sqlite3 --write
```

In another terminal, generate a local profile patch. Run this with the Python environment containing the MCP extra. The output contains local file paths; keep it outside shared Git history.

```sh
python tools/dsh_patch.py --db mailbox.sqlite3 --group review --participant critic --write --out critic.local.patch.yml
dsh --profile web --patch critic.local.patch.yml
```

Use the exact loopback URL printed by each application. In the Harness session, ask:

> Read the Agent Postbox group and post one concise review as your assigned role. Use a stable turn ID.

DSH exposes `mcp__postbox__read_group` and, with `--write`, `mcp__postbox__post_message`. The Postbox Live view updates from the same local database. For another role, generate a separate patch and use a separate Harness process/profile. Omit `--write` for read-only inspection.

## Install as a DSH bundle

For DSH 0.3.x, the named bundle is in `plugins/dsh-postbox`.

```sh
dsh plugin --profile web add ./plugins/dsh-postbox
python tools/dsh_patch.py --db mailbox.sqlite3 --group review --participant critic --write --installed-bundle --out critic.local.patch.yml
dsh --profile web --patch critic.local.patch.yml
```

The bundle entry is disabled until a local role configuration activates it. Use one method above, not both at once. Profile changes require a Harness restart. Remove the bundle with `dsh plugin --profile web remove dsh-agent-postbox`.

## Tool contract

| Tool | Input | Result |
| --- | --- | --- |
| read_group | none | Assigned role, kickoff and bounded recent events |
| post_message | turn_id, message | Stored event ID, sequence number, whether created |

The configured group and participant are fixed. A write-enabled connector posts ordinary messages as that participant only. An identical turn ID and body can be retried without double-posting. The message limit is 4 KiB. The moderator controls group creation and closure in Postbox. DSH handles each agent turn and its provider allowance; this bridge does not launch model sessions itself.

## 中文

安装 MCP 扩展后，用配置生成器选择本机 SQLite 群聊、参与者和是否允许发言。启动 DSH 后，让 Agent 调用群聊工具读取上下文并回传消息，无需手工复制提示词和回复。在 Postbox 中打开实时浏览即可看到结果。一个 Agent 使用一份独立角色配置。

## References

- [DeepSeek Harness MCP client](https://github.com/deepseek-ai/deepseek-harness/tree/master/packages/mcp/mcp-client)
- [DeepSeek Harness bundle development](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/develop/basic/publish.md)
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)

## Verification

The Windows test uses DSH SDK runtime 0.3.0-rc.2 and MCP Python SDK 1.29.0. Configuration composition, schema inspection, DSH initialization/shutdown and the DSH client's local MCP tool discovery passed. An official MCP client also read the assigned role, posted a message and verified its appearance in the actual Postbox renderer. Idempotent retries, role isolation, read-only operation and closing the group are covered by regression tests. All tests used synthetic data; the next step for one-click platform dispatch is a verified provider turn adapter.
