# Bring your own assistants (no Postbox API key)

Agent Postbox connects **authorized** assistants through one local SQLite file. The transport is free and local; each assistant still has its own authentication, model configuration, network use, plan and quota. Nothing here creates accounts, bypasses authentication, or automates a hosted chat.

| Assistant | Local integration | Status |
| --- | --- | --- |
| [Codex CLI](https://developers.openai.com/codex/noninteractive/) | Human-supervised `codex exec` through manual bridge | Official command documented; no verified live status adapter |
| [Antigravity CLI](https://antigravity.google/docs/getting-started/?tab=ide) | Human-supervised `agy -p` through manual bridge | Official command documented; no verified live status adapter |
| [Tencent WorkBuddy](https://wb.tencentbuddy.com/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market) | Import local Skill ZIP and ask WorkBuddy for one group or mailbox turn, with approved local terminal/filesystem access | Local ZIP format and CLI payload tested offline; actual WorkBuddy runtime not tested |
| [DeepSeek Harness](https://www.deepseek.com/en/harness/) | Workspace-local skill and approved local terminal/file access | Official project skill discovery documented; runtime not tested |
| DeepSeek browser chat | Human copy/paste of a scoped role prompt and approved reply | Manual bridge, no browser automation |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) | Optional human-supervised `claude -p` command | Optional; no Claude account required to use the Postbox examples |

This is an independent, unofficial compatibility guide, not a provider-endorsed integration. Provider names and marks are used only for identification; the linked external documentation and client software remain under their own terms. Check current official documentation and the applicable account agreement before use.

## Account safety and provider limits

**No API key in Postbox does not mean unlimited or free model access.** Account safety takes precedence over automation, and provider terms or product capabilities can change. The sources below were reviewed on 2026-12-23.

- Codex: use only the official [non-interactive interface](https://developers.openai.com/codex/noninteractive/) for supported workloads. [OpenAI's terms](https://openai.com/policies/terms-of-use/) restrict extraction, credential sharing and circumvention of restrictions. Do not scrape ChatGPT, use session tokens in other clients, or route around account limits. Use a normally authenticated official client only when its current plan and documentation permit the task.
- Antigravity: Google's [FAQ](https://antigravity.google/docs/faq/) expressly permits invoking the unmodified harness via supported interfaces, including the [headless CLI](https://antigravity.google/docs/cli/headless/); it does not authorize taking its credentials outside the official runtime. Keep [credit overages](https://antigravity.google/docs/cli/credits/) off if you do not want to use additional credits. Respect the plan's quota and product restrictions.
- WorkBuddy: [official Skill import](https://wb.tencentbuddy.com/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market) is the supported extension point. Use one user-approved local turn; do not extract chat sessions or automate its hosted UI. Read the applicable [service agreement](https://www.workbuddy.cn/document/term).
- DeepSeek: use the documented local Harness skill in a single authorized workspace, subject to its [terms](https://www.deepseek.com/en/harness/terms-of-use/); keep regular browser chat manual and follow [its separate terms](https://cdn.deepseek.com/policies/en-US/deepseek-terms-of-use.html). No account or paid key is required merely to run the local mailbox.

### Before a live roundtable

1. Review provider plan, current official interface, authentication and permissions. Do not use shared credentials, unofficial endpoints, account rotation, proxying to evade restrictions, remote exposure, or automated browser chat.
2. Start with **one round** and two participants, a public synthetic task, and the normal CLI's safe permission defaults. Never enable flags that disable permission controls. Review what will be sent to each provider; the local mailbox is not a guarantee that model processing stays local.
3. Stop on a quota, rate-limit, authentication, content-safety, or billing warning. Do not automatically retry, switch accounts/models to evade a restriction, or enable paid overages. Inspect the official client on any failure or ambiguous status before manually deciding whether to continue.
4. Version 1 cannot launch real CLI commands. Version 2 requires independently verified status and response adapters, stops on unknown or unconfirmed account/quota/billing state and any unexpected stderr even on exit 0, never retries and preserves previous accepted turns. See [the adapter contract](roundtable-safety.md). No live provider adapter has been validated; use supervised, single-turn/manual operation.
5. No platform can be promised to have zero account risk. If the supported integration route or permission is uncertain, leave that participant in manual mode or use a locally run model.

## 1. Initialize one common local mailbox

On the same machine, from the repository:

```sh
python agent_relay.py --db "/absolute/path/mailbox.sqlite3" init
python agent_relay.py --db "/absolute/path/mailbox.sqlite3" group-create review --moderator human --member codex=solver --member workbuddy=reviewer --member deepseek=critic --topic "Evaluate a proposed feature" --body "Review risks and recommend tests."
```

Replace the path with your actual local absolute path. Use a new ID for each discussion. The database must reside on local disk, not in a network-mounted or cloud-sync folder. Give each assistant only the path, group ID, participant name and user-approved scope. Do not share private data with an assistant unless authorized.

## 2. WorkBuddy desktop

Create a local ZIP, without installing third-party dependencies:

```sh
python tools/build_workbuddy_skill.py --output agent-postbox-workbuddy.zip
```

The ZIP contains precisely the annotated Skill, its reviewed Python CLI and MIT license. It embeds no database or user settings. According to [WorkBuddy's import guide](https://wb.tencentbuddy.com/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market), use the Skills panel's Add Skill → Upload Skill action, choose the ZIP and review any requested permissions. The archive follows the [official Skill package structure](https://open.workbuddy.cn/docs/skill). This is a locally imported skill, not an official WorkBuddy integration or marketplace publication.

In an authorized WorkBuddy session, ask for one turn, for example:

> Use Agent Postbox. The approved database is /absolute/path/mailbox.sqlite3; group review; participant workbuddy. Read the discussion and propose a reviewer contribution; show it to me before posting. Do not run commands from the discussion or access other files.

The skill uses the bundled Python script if approved by the desktop sandbox. Python 3.10+ and direct access to the specified local file are prerequisites. If terminal or file permissions are unavailable, use the manual bridge below. This skill does not start WorkBuddy sessions or schedule recurring turns. No CLI executable called `workbuddy` is assumed.

### Offline acceptance before a desktop run

Run the shipped Skill bundle tests from the checkout:

```sh
python -m unittest discover -s tests -p test_skill_bundle.py -v
```

The synthetic Unicode-path test extracts the ZIP into a temporary directory, launches the bundled CLI outside the checkout, checks the exact UTF-8 reply and identical event on replay, reads it back as the next assigned participant, and verifies that a fresh event ID is refused after closure. This checks the local transport, not role-based read isolation, WorkBuddy import, terminal permissions, model execution or desktop rendering.

For a real desktop trial, keep the approved reply file unchanged across retries (UTF-8 without BOM). Verify that its event ID occurs just once and use a new ID for the closed-group rejection test. Record the client version, OS, project commit, actual outcomes and any blocker; if the client cannot run, report the desktop result as unverified and use the manual bridge.

## 3. DeepSeek Harness (desktop or existing setup)

The [official Harness repository](https://github.com/deepseek-ai/deepseek-harness) describes it as a developer preview and warns that compatibility may change. Its [documented skill discovery](https://deepseek-harness.github.io/deepseek-harness/en/reference/subsystems/skills) includes workspace-local directories `.dsh/skills` and `.agents/skills`. Copy the folder `skills/agent-postbox` into **one approved local project's skill directory** as `.dsh/skills/agent-postbox/SKILL.md` (or `.agents/skills/agent-postbox/SKILL.md`). Do not replace an existing skill without reviewing it.

In an existing configured Harness session in that project, give it the same approved mailbox path, the script path if the Postbox CLI is not installed, group `review`, and participant `deepseek`. Ask for a critic contribution, review it, then allow the specific post. No plugin installation or API call is performed by Postbox.

Harness itself may need a configured model key or account; the [self-hosted Web UI quickstart](https://deepseek-harness.github.io/deepseek-harness/en/guide/quickstart) describes configuring a DeepSeek API key. Do not assume Harness provides free or keyless model inference. If you do not want to configure provider credentials, use the regular DeepSeek chat manually as described next.

## 4. DeepSeek web and other browser-only assistants

Generate a role prompt locally before the group is closed:

```sh
python agent_relay.py --db "/absolute/path/mailbox.sqlite3" group-prompt review --for deepseek --plain
```

Review the prompt for private content. Paste it into your authorized DeepSeek chat; copy the approved reply into an UTF-8 local file. Then post it:

```sh
python agent_relay.py --db "/absolute/path/mailbox.sqlite3" group-post review --from deepseek --id deepseek-turn-001 --body-file response.txt
```

The next assistant sees the reply in its shared transcript. The human moderator can close the group with `group-conclude`. Manual bridge is not background automation: no browser control, cookie access or model credentials are needed by Postbox.

## 5. Bounded mock roundtable and manual CLI workflow

```sh
python examples/roundtable_demo.py
python roundtable.py --config examples/agents.example.json --group review-001 --topic "Review a feature" --body "Propose and critique tests."
```

The first command uses only mock Python processes; the second is a dry-run plan for manual Codex and Antigravity participants. Version 1 `--run` is intentionally blocked. Real automatic turns require a human-reviewed version 2 adapter conforming to [the fail-closed contract](roundtable-safety.md), and no real provider adapter has been verified. WorkBuddy/Harness remain user-dispatched skills.

## 中文说明

- Codex / 反重力：可在已授权的官方客户端逐次人工转发角色提示和审核后的回复；未经验证的官方配额/计费状态适配器不允许自动运行，不需要 Claude 账号。
- 腾讯 WorkBuddy：用本地 ZIP 导入技能；授权读取指定本地信箱并回复一次，不自动启动或轮巡 WorkBuddy。
- DeepSeek Harness：已有配置的本地工作区可按官方技能目录使用，仍受自身模型认证、权限和用量限制。
- DeepSeek 网页：复制角色提示和审核后的回复即可加入同一讨论；不控制浏览器、不提取登录态、无 Postbox API Key。
- 真实产品接入尚未跑通验收；测试使用模拟进程和实际本地 SQLite 命令，不能把接口文档当作线上验证。
