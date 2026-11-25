# RLA 项目指令

## 目标与范围

- 正式项目根为 `E:\RLA`。从该目录开始工作；不要把嵌套的参考项目当作根项目。
- RLA 的目标是在人类控制下，安全地整理研究文献、附件、笔记和任务。公共实现覆盖本地合成清单核对、显式 CSL JSON 导出报告、Zotero 10 个人库限定读取、向 RLA 本机目录导入一份附件副本，以及由已有离线证据生成与核验的文献核对单和笔记。固定合成对象使用独立的内部演练网关。 [ADR-0004](docs/adr/0004-synthetic-write-rehearsal.md) · [ADR-0005](docs/adr/0005-offline-integration-intake.md) · [ADR-0007](docs/adr/0007-zotero-local-attachment-import.md) · [ADR-0008](docs/adr/0008-offline-record-review.md) · [ADR-0009](docs/adr/0009-generated-note-verification.md)
- 当前授权范围由用户任务决定。不得把未来计划、参考材料或本地工具可用性视为实现或操作授权。

## 当前事实与环境

- 根目录包含 `src/rla`、`pyproject.toml`、构建依赖锁和 `tests/`。公共入口为 `python -m rla`，运行时使用标准库。Zotero 本机读取限定到调用者选定的个人库条目与附件。dev5 已通过 GitHub Actions 的 Windows x64 手动验收，后续托管运行须另行授权。 [命令行接口](API.md) · [P0 计划](docs/P0_PLAN.md)
- P1 隔离文献工作台使用 RLA 初始化的合成工作区、认证 IPv4 回环服务和仓库内 Obsidian 桌面插件。生成批次只发布到该工作区的专用目录。正式 Vault、实际同步提供方和具体 ACP 运行端按各自权限及验收门禁接入。 [工作台用法](docs/WORKBENCH.md) · [ADR-0010](docs/adr/0010-isolated-workbench.md)
- P2 使用明确选定的本机输入生成可审阅候选，审批、书目修订、附件关联与恢复演练使用独立的 RLA 合成库。真实 Zotero 写入按具体目标逐操作验收。 [导入用法](docs/INTAKE.md) · [ADR-0011](docs/adr/0011-recoverable-intake.md)
- P3 从选定 PDF、离线页文本和范围请求冻结本机计划。经摘要批准后，核验人工回传并新建可复查的独立产物。真实解析器和翻译服务按具体版本、数据范围与额度验收。 [页文本与译文用法](docs/PAPER_TEXT.md) · [ADR-0012](docs/adr/0012-offline-paper-text.md)
- P4 在本机只读核对选定论文的页文本、旁证、角色和领域断言。人工裁定绑定选定证据的摘要。真实来源和复杂版面各按对应样本验收。 [科研证据核对](docs/RESEARCH_REVIEW.md) · [ADR-0013](docs/adr/0013-offline-research-review.md)
- `Research-Library-Automation-Integrated/` 原位保留为本机只读参考树。不得编辑、移动、复制或提交其中任何文件，不得把旧文档、Schema、代码或测试描述成根项目实现。
- 根项目使用 Git，`origin` 指向 GitHub 私有仓库，默认分支为 `main`。 [dlam12138/RLA](https://github.com/dlam12138/RLA)
- 首验工程方向为 Windows x64、CPython 3.14.x、标准 venv、`src/rla` 与本地 wheel。CPython 3.14.10、锁定构建依赖、离线安装和锁重建已有 P0-ENV 验收证据。P0-CONTRACT 已审定合成 v1，采用标准库 JSON 和显式校验。 [P0-ENV 执行报告](docs/audits/2026-11-17-p0-env-execution.md) · [ADR-0003](docs/adr/0003-synthetic-audit-contract.md)
- 2026-11-17 记录的本机版本：PowerShell 7.6.4、Python 3.13.9、Codex CLI 0.169.0、Claude Code 2.1.321。它们是环境快照，不是项目支持范围；CLI 版本也不等于 Lody 内置运行时版本。

## 根目录入口与文档

- 入口：[README.md](README.md)；主指令为本文件；Claude 兼容导入见 [CLAUDE.md](CLAUDE.md)。
- 分阶段交付与验收条件见 [实施计划](docs/IMPLEMENTATION_PLAN.md)。产品目标、首验证据及历史设计见 [项目规格](docs/PROJECT_SPEC.md) · [P0 计划](docs/P0_PLAN.md) · [参考资料索引](docs/REFERENCES.md)。
- 合成首验：[命令行接口](API.md)、[输入与报告契约](docs/CONTRACT.md)、[根项目测试](CONTRIBUTING.md#根项目合成测试)。
- 工程环境、依赖策略与只读身份核对：[环境决策](docs/ENVIRONMENT.md)、[ADR-0002](docs/adr/0002-offline-cli-environment.md)。
- Agent 加载、版本和手动探针：[Agent 兼容性](docs/AGENT_COMPATIBILITY.md)。
- 设计：[架构](ARCHITECTURE.md)、[ADR 索引](docs/adr/README.md)。
- 贡献与验证：[CONTRIBUTING.md](CONTRIBUTING.md)；变更记录：[CHANGELOG.md](CHANGELOG.md)。
- Phase 1 起点：[审计](docs/audits/2026-11-17-phase1-audit.md)；历史参考完整性：[37 项基线](docs/audits/2026-11-17-reference-baseline.json)。
- 环境决策及本机观察见 [环境决策](docs/ENVIRONMENT.md) 和本机保留的 [环境验证记录](docs/audits/2026-11-17-p0-env-verification.json)。
- P0-ENV 工程执行：[环境执行报告](docs/audits/2026-11-17-p0-env-execution.md)；命令日志位于 `.tools/logs/`。
- 交付证据见 [建设报告](docs/audits/2026-11-17-agent-native-delivery.md) 和本机保留的 [tester 验证记录](docs/audits/2026-11-17-verification.json)。
- `docs/audits/` 中的 JSON 用于保存证据。合成输入和报告字段以首验契约为准。
- 开始任务时从 `E:\RLA` 启动 Agent，并显式读取本文件。当前会话不会因为新文件创建而被证明已自动加载它。

## 规划中的模块边界

下列为产品模块边界。当前实现及其验证范围见 [架构](ARCHITECTURE.md) 和 [P0 计划](docs/P0_PLAN.md)。

- 控制与任务编排：呈现用户意图、计划和执行状态。
- 领域契约：整理文献、附件、笔记、任务和来源信息的数据约束。
- 读取适配器：离线读取显式指定的 CSL JSON 文件，或通过 Zotero Local API 核对指定的实时条目与附件关系。
- 写入网关：附件副本经唯一入口新建到 RLA 输出目录。其他自动化写入目标需要各自的权限、并发和恢复验证。
- 备份、审计与恢复：为每个获准写入保留可检查的计划、备份和结果证据。
- Obsidian：P1 在合成工作区浏览和审批。正式库与其他集成目标须先明确契约、所有权和权限。

根 `AGENTS.md` 是全项目共享规则的唯一主来源；嵌套 `AGENTS.md` 只能补充模块独有约束，不重复父级规则，也不得弱化根安全要求。合成 CLI 和根测试沿用根指令。未来模块只有在存在独特规则或风险时才添加局部指令。

## 必须遵守的数据与安全约束

- 保留原始 PDF、SI 文件和用户笔记。不得静默覆盖、移动或删除用户资料。
- 不读写 Zotero SQLite 数据库；不得静默回退到云端服务。
- 不把私人文献内容、笔记、附件或凭据外发给未获准的服务或人员。
- 文档或工程工作本身不自动授权真实文献采集、会读写用户资料的业务插件/服务、用户设置修改或文献库写入。任务可明确授权范围受限的本地工程构建和公开包来源下载；这不授权读取或外发私人内容、笔记、附件或凭据。不得向未获准的外部服务或人员发送这些资料。
- 写操作必须先隔离演练备份与恢复，生成精确变更计划，取得针对该计划的明确授权，核验版本与租约，并在写后逐项对账。现有附件网关的授权绑定计划摘要，写入范围限于专用目标中的新附件包。
- 用户确认与 Agent 执行状态必须分开表示；附件必须只有一条执行写入路径；自动生成内容与手写内容必须有清楚、独立的所有权。
- 删除、覆盖、迁移、扩大权限、部署或高成本操作须另行取得具体授权；不得由本文件或 P0 计划推定授权。

## 任务阅读与协作流程

每次修改前，先读本文件和相关项目规范，并按下节核对 Git。识别影响模块并阅读对应文档及适用的嵌套 `AGENTS.md`；参考树中的旧 `AGENTS.md` 不约束根项目。若发现冲突，特别是迁移未完成或职责不清，先查证现有证据，不得猜测。

| 任务类型 | 工作方式 |
| --- | --- |
| 简单直接的修复 | 按既有规则完成并核对影响范围 |
| 复杂任务 | 先由 planner 拆解依赖、风险和验收条件 |
| 需要外部事实 | 由 researcher 查找当前一手资料；记录来源和核实日期 |
| 实际代码变更 | 由 coder 执行；文档任务仅处理项目文档及指定审计/验证证据，不扩大到业务实现 |
| 重要变更 | tester 与 reviewer 分别独立检查；主 Agent 核对原始证据。失败项交 coder 修复，作者与 reviewer 不并写同一文件 |

开始执行前明确范围、影响文件、授权边界和验证入口。每条 Lody 命令执行前先调用 `lody_help({command: TOOL_NAME})` 并阅读成功返回的完整命令帮助；若帮助遗失则重新获取，不得以摘要代替。会话内角色工具不等于独立 Python ACP 接口。

### Git 协作

1. 改动前运行 `git status --short --branch` 检查分支和工作区，再运行 `git fetch origin` 并确认成功。用 `git diff --name-status 'HEAD...@{upstream}'` 查看上游自共同基线以来变更的文件，并用 `git diff 'HEAD...@{upstream}' -- <路径>` 核对本任务涉及的内容。仅落后且工作区干净时可用 `git merge --ff-only '@{upstream}'` 同步。存在分叉或本地修改时，保留双方工作，核对冲突后再继续。
2. 分支尚无上游时，先核对预期远端分支及其基线。首次推送空仓库时，以 `git ls-remote origin` 成功且没有引用作为核对依据，执行 `git push -u origin main` 建立跟踪关系。
3. 完成相关验证后，核对 `git diff --cached`，只提交本任务文件。检查将推送的提交范围，及时用普通推送更新对应远端分支，并对照 `git rev-parse HEAD` 和 `git ls-remote origin refs/heads/<分支>` 核验远端提交。推送因远端有新提交被拒绝时，重新拉取并核对差异，处理后复验再推送。参考树、本机配置、原始运行记录、凭据和用户资料保留在本机。

### 任务类型到必读文档的路由

先读下表列出的章节全文，再读适用的模块指令、实现、契约和测试；不得只看文件名、目录名或旧报告标题。尚不存在的模块或 API 标为未建立，不得假定其规则已实现。每项都先检查适用的嵌套 `AGENTS.md`。表中 PROJECT_SPEC、P0_PLAN、REFERENCES、AGENT_COMPATIBILITY、CONTRIBUTING、README、CHANGELOG 分别指向 `docs/PROJECT_SPEC.md`、`docs/P0_PLAN.md`、`docs/REFERENCES.md`、`docs/AGENT_COMPATIBILITY.md`、`CONTRIBUTING.md`、`README.md`、`CHANGELOG.md`。交付与 tester 证据见 P0_PLAN 的相应阶段。

| 任务类型 | 必读文档与章节（按顺序） |
| --- | --- |
| 文档编辑、链接/事实修正 | 本文件“当前事实与环境”“必须遵守的数据与安全约束”“验证、交付与维护”；目标文档相关章节全文；CONTRIBUTING“文档验证”“报告要求”；若涉及状态/交接，读 P0_PLAN“总体状态”和相应阶段证据；涉及环境读 ENVIRONMENT 全文及 ADR-0002，涉及 Agent 规则时读 AGENT_COMPATIBILITY 全文。查来源事实时读 Phase 1 审计及建设报告的对应证据。 |
| 普通 bug | 本文件全文及适用模块指令；PROJECT_SPEC“产品目标”“产品原则”“非目标”；ARCHITECTURE 中受影响组件、依赖方向、业务流/数据流和安全约束；环境或依赖变更时读 ENVIRONMENT 全文、ADR-0002 与 P0_PLAN 对应阶段；对应实现、契约、测试；相关 ADR；CONTRIBUTING“根项目合成测试”“文档验证”“报告要求”。 |
| 新功能 | 本文件全文及适用模块指令；PROJECT_SPEC“首个验收方向”“后续首版目标”“非目标”“待决事项”；ARCHITECTURE 对应组件、依赖方向、业务流/数据流、外部系统；涉及运行环境或依赖时读 ENVIRONMENT 全文、ADR-0002；P0_PLAN 对应阶段依赖与门禁；相关 ADR；REFERENCES 对应设计/代码类别。 |
| 跨模块架构或迁移 | ARCHITECTURE 全文（当前组成、拟议组件、依赖、数据/业务流、外部系统、安全、扩展）；PROJECT_SPEC“待决事项”；P0_PLAN“总体状态”“P0-ENV 工程验收状态”“后续阶段门禁”；ENVIRONMENT 与所有受影响 ADR；REFERENCES“使用边界”“历史证据”；Phase 1 审计的差异与风险。迁移状态不清时先核对现有证据。 |
| 环境、依赖、打包或构建 | ENVIRONMENT 全文；ADR-0002 的范围、决定、替代方案、后果与限制；PROJECT_SPEC“首个验收方向”“待决事项”；ARCHITECTURE“工程环境与首验边界”；P0_PLAN“P0-ENV 工程验收状态”“后续阶段门禁”；CONTRIBUTING“当前环境快照”“工程环境与构建”“文档验证”；P0-ENV 执行报告。 |
| 公共接口或数据契约 | PROJECT_SPEC“首个验收方向”“后续首版目标”“待决事项”；ARCHITECTURE“组件边界与依赖方向”“业务流与数据流”“外部系统与安全约束”；ENVIRONMENT“范围与首个验收方向”及“已接受的工程验证目标”表中的“契约依赖”行；P0_PLAN 的 P0-CONTRACT 行与阶段门禁；API.md、CONTRACT.md、相关 ADR 和根测试；REFERENCES 中 Schema、插件能力和字段所有权材料。 |
| 安全、用户数据读取/写入 | 本文件“必须遵守的数据与安全约束”；PROJECT_SPEC“产品原则”“非目标”；ARCHITECTURE“业务流与数据流”“外部系统与安全约束”；P0_PLAN 的 P0-READ、P0-WRITE 验收与后续门禁；REFERENCES 中插件集成、字段所有权、能力矩阵及审计证据；相关 ADR 与 CONTRIBUTING“根项目合成测试”。未来涉及真实用户数据的实现须新增对应隔离测试。核对具体授权、对象版本、备份/恢复和写后对账范围。 |
| 部署、发布或升级 | ENVIRONMENT“已接受的工程验证目标”“主要选项与取舍”“尚未运行与后续验收”；PROJECT_SPEC“待决事项”；ARCHITECTURE“外部系统与安全约束”“扩展方式与未决项”；P0_PLAN 的 P0-ENV 与 P0-INTEGRATION 依赖/验收；工具或 Agent 加载变化时读 AGENT_COMPATIBILITY 全文；README 的当前状态和用户入口；CHANGELOG Unreleased 规则；相关 ADR。部署/发布目前未建立。 |
| Agent、工具或指令兼容 | AGENT_COMPATIBILITY 全文，尤其各工具条件、版本、人工验证步骤；本文件角色流程、Lody 帮助要求、验证与维护；CONTRIBUTING“报告要求”；建设报告“指令层级与文档发现”“兼容性与来源”；验证 JSON 中的原始命令与状态。公开事实按 researcher 流程核对。 |
| 重要变更交付与跨会话交接 | P0_PLAN“总体状态”、相应阶段证据和“后续阶段门禁”；CONTRIBUTING“报告要求”；建设报告的验证、未完成事项；对应 tester 验证记录的命令、输出、时间、退出码和指纹对比。Reviewer 独立记录结论，主 Agent 对照原始证据。 |

## 验证、交付与维护

- 只运行当前存在且与改动相关的安全检查。准确命令见 [贡献指南的验证章节](CONTRIBUTING.md#文档验证)。文档检查覆盖参考树之外的全部根项目 Markdown，包括审计和交付报告；详细范围与片段规则见 CONTRIBUTING。不要编造 lint、类型检查、构建、测试或 CI 入口。
- 参考树的离线合成契约测试必须从根目录按贡献指南所列精确命令单独运行和报告；它们不是根项目业务测试。不得运行 `audit_readonly.py` 来冒充离线验证。
- 交付时列出改动文件、实际执行的检查及结果、未运行事项和剩余风险；对未验证的自动加载或集成行为明确标记未验证。
- 发现错误、重复误解或稳定风险时，先报告证据并评估是否应固化为规则；一次性问题保留在任务记录，不机械升级为长期规则。
- 将规则写在最合适、最窄的规范层级；子模块只补充独有约束，不重复父级规则。不得仅因目录存在就机械新增 `AGENTS.md`。
- 修改重要安全、授权或数据保护规则时，交付中说明修改原因、影响范围及同步更新的文档；不得静默删除或弱化重要规则。
- 架构/数据流变化同步更新 ARCHITECTURE 与相关 ADR；公共接口变化同步 API.md、契约和测试；用户用法或入口变化同步更新 README；在 CHANGELOG 的 Unreleased 记录根项目变更，实际发布时再更新发布版本。
- 所有文档变更列入交付清单并由独立 reviewer 检查。按任务所在阶段更新 [实施计划](docs/IMPLEMENTATION_PLAN.md) 和相应验收记录，保存状态、依赖、证据与下一步。
