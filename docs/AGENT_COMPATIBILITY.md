# Agent 指令与兼容性

核对日期：2026-11-17。官方机制会随产品版本和设置变化；以下网页记录当日查询结果。官方支持不代表本机实际会话已经加载根指令。

## 当前策略

- `E:\RLA\AGENTS.md` 是全项目共享规则的唯一主来源；局部 `AGENTS.md` 仅补充模块独有约束，不能重复父级规则或弱化根安全要求。
- 根 `CLAUDE.md` 只包含 `@AGENTS.md`，用 Claude Code 文档支持的导入方式兼容会话仅读取 `CLAUDE.md` 的配置。
- 合成核对模块与根测试沿用根指令。局部指令的设置依据是模块独有的约束。
- 当前会话和新建文件是否自动加载，均须通过会话证据验证。没有执行自动加载探针。

## Codex

[Codex 官方 AGENTS.md 文档](https://learn.chatgpt.com/docs/agent-configuration/agents-md)说明：项目文档从项目根（通常为 Git 根）向下查找到当前工作目录；无法找到项目根时只检查当前目录。每个目录最多选择一份，优先 `AGENTS.override.md`、再 `AGENTS.md`、再配置的 fallback；默认合并限制为 32 KiB。

`E:\RLA` 是当前 Git 根目录。工作应从该目录启动，并显式确认当前会话读取了根 `AGENTS.md`。本机 Codex CLI 记录为 `codex-cli 0.169.0`。当前对根加载、嵌套查找、fallback 或热加载均为 **未验证**。 [Git 协作](../AGENTS.md#git-协作)

## Claude Code

[Claude Code memory 文档](https://code.claude.com/docs/en/memory)说明，读取 `AGENTS.md` 受 Claude Code 版本、内置读取插件及 Project instructions 设置影响；文档记载 AGENTS 支持从 v2.1.277 起提供，但某些设置/会话仍只读取 `CLAUDE.md`。`CLAUDE.md` 可用 `@AGENTS.md` 显式导入规范文件。

本机 Claude Code 记录为 `2.1.321`。根导入文件已创建，但没有启动新会话来验证导入展开；实际配置、内置插件状态及自动加载均为 **未验证**。未来增加子模块指令时，应单独从对应子目录检查加载来源，不假定根导入自动证明所有嵌套层级。

## Lody 与 DSH

本任务期间实际调度了 Lody planner、researcher、coder、tester 和 reviewer 角色会话，并注册指向 `E:\RLA` 的本地项目；这证明发生了角色协作，不证明会话自动加载 `AGENTS.md`。Lody 版本、指令层级、热加载和独立外部 Python ACP 控制接口均未核实。不要把会话内角色工具误称为独立 ACP API。执行任何 Lody 命令前必须按主指令先完整读取对应的 `lody_help` 成功响应。

2026-11-27 在 Windows x64 核对本机 `dsh` 的包名为 `@deepseek-ai/dsh`，`dsh --version` 报告 `0.2.2-rc.1`。在专用工作目录、DSH 数据目录及指令目录，用 stdio 启动 `acp` profile。实际 `initialize` 返回协议版本 1，`session/new` 与 `session/close` 成功，进程在 stdin 关闭后退出 `0`。创建前和创建后的两次 `session/list` 都返回空列表。首轮探针曾期待新空会话立即列出，实际响应已保留。 [原始响应](../.tools/b-dsh-acp-lifecycle-5d8a8b95/stdout.jsonl) · [首次探针](../.tools/b-dsh-acp-lifecycle-6b34e55f/summary.json) · [复验摘要](../.tools/b-dsh-acp-lifecycle-5d8a8b95/summary.json)

探针关闭遥测，使用仅拒绝请求的回环 HTTP 代理。代理未收到请求，无模型提示词、凭据或用户资料传入。运行证据限于 ACP stdio 控制调用。DSH 指令层级、会话恢复、模型执行和科研只读复核仍待验。 [探针](../.tools/b-dsh-acp-lifecycle-5d8a8b95/probe.py)

## Skill 发现

官方文档给出的 Codex 仓库级 Skill 位置是 `.agents/skills/`；Claude Code 项目级位置是 `.claude/skills/<name>/SKILL.md`。详见 [Codex Build Skills](https://learn.chatgpt.com/docs/build-skills) 与 [Claude Code Skills](https://code.claude.com/docs/en/skills)。目录、启用方式和会话类型可能不同；不得假设 DSH、Lody 或所有 Agent 都会发现相同文件。本轮未创建项目 Skill。

## 后续人工验证步骤

新建或重启会话时，由人工按当前工具版本重复以下检查，并记录工具版本、启动目录、配置及原始会话证据：

1. 在 Codex CLI 从 `E:\RLA` 启动，要求列出加载的指令来源并引用根 `AGENTS.md` 中一条规则；确认路径和引用准确。
2. 在 Claude Code 从 `E:\RLA` 启动，检查会话加载记录或 memory/instructions 视图，确认 `@AGENTS.md` 展开且内容只加载一次。
3. 将来新增嵌套 `AGENTS.md` 后，再从该子目录启动 Codex 和 Claude Code，确认局部指令被发现，且未忽略同目录覆盖规则。
4. 对 Lody 与 DSH 分别记录其自身版本、项目根、指令加载报告和子目录行为；没有可观察证据就继续标记未验证。

本轮未运行上述自动加载端到端探针，也未为该验证另起探针会话；任务执行期间的 Lody 角色会话用于实际分工，不能替代加载验证。本轮未变更用户设置。当前结论仅是文档文件可读、官方网页描述了相关机制；不能据此声称任何 Agent 已自动加载或通过端到端验证。
