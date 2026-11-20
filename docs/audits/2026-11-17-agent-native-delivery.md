# RLA Agent-Native 文档建设报告

日期：2026-11-17。项目根：`E:\RLA`。状态：Phase 1 至 Phase 5 文档建设交付已完成，P0-DOC 已完成。整体 P0 仍进行中，业务实现尚未开始。

## 审计结论与交付范围

[Phase 1 审计](2026-11-17-phase1-audit.md) 记录了初始根目录为空项目、无 Git 仓库、参考树真实实现与文档差异。用户要求根目录作为项目起点，旧子树仅供参考。因此本轮只新增根项目文档和证据清单，保留旧树，不迁移代码、Schema 或历史成绩。

原有材料包含较详细的目标规格、工作流、插件约束、16 条历史架构决策、7 份 Schema 和离线参考实现；缺失的是根项目独立入口、读取矩阵、当前/规划/历史事实分层、P0 交接和兼容性验证口径。

已配置 Lody planner 已复核根目录更正后的建设白名单，确认不增加 API、模块指令或业务实现。researcher 负责官方兼容性研究；coder 负责指定文档落盘；验证与独立审查分配给 tester、reviewer。主 Agent 检查实际文件与证据，未把子角色声明直接作验收结果。

## 新建文件与职责

已实际核对下列 16 个新文件：12 份主体 Markdown、2 份审计/交付 Markdown、2 份 JSON 证据。没有根业务实现文件。

| 文件 | 职责 |
|---|---|
| [AGENTS.md](../../AGENTS.md) | 根指令、角色调度、任务阅读矩阵、安全底线和长期维护 |
| [README.md](../../README.md) | 项目介绍、根目录起步、当前交付与验证入口 |
| [ARCHITECTURE.md](../../ARCHITECTURE.md) | 当前组成、拟建组件、依赖与数据流，区分实现状态 |
| [CONTRIBUTING.md](../../CONTRIBUTING.md) | 开发流程、只读文档检查、参考测试与证据分级 |
| [CHANGELOG.md](../../CHANGELOG.md) | 本轮根项目未发布文档变更 |
| [CLAUDE.md](../../CLAUDE.md) | 对 AGENTS 的薄导入入口 |
| [docs/PROJECT_SPEC.md](../PROJECT_SPEC.md) | 根项目目标、首版边界与待确认事项 |
| [docs/P0_PLAN.md](../P0_PLAN.md) | P0 任务、依赖、验收证据、门禁和交接 |
| [docs/REFERENCES.md](../REFERENCES.md) | 参考材料索引与使用边界 |
| [docs/AGENT_COMPATIBILITY.md](../AGENT_COMPATIBILITY.md) | Agent 发现机制、官方证据、本机观察和未验证项 |
| [docs/adr/README.md](../adr/README.md) | 新根 ADR 索引与状态、追加和替代规范 |
| [根起点与参考边界 ADR](../adr/0001-project-root-and-reference-boundary.md) | 追溯用户确认的项目根和文档治理选择 |
| [Phase 1 审计](2026-11-17-phase1-audit.md) | 原始状态、代码依据、缺口及建设计划 |
| [参考文件指纹](2026-11-17-reference-baseline.json) | 37 个参考文件的路径、字节数和 SHA-256 |
| [验证证据](2026-11-17-verification.json) | tester 实际执行命令、原始输出、计时和前后指纹对比 |
| 本报告 | 汇总文件职责、验证、审查与遗留风险 |

既有文件修改清单：空。参考文件的修改、删除、移动和覆盖均为 0：tester 两批及主 Agent 最终检查的 37 项集合、大小和 SHA-256 均相同。主 Agent 同时确认基线文件本身未变、参考树之外恰有上述 16 个文件。根初始没有直接文件，因此不存在被覆盖的根级旧文档。主 Agent 与 coder 的编辑范围相互分离；tester 只写指定验证证据 JSON，reviewer 只读；coder 完成后主 Agent 接手 P0、CHANGELOG 和报告的结论状态收口。

## 指令层级与文档发现

只建立根 L1。根没有业务模块，因而没有可合理分配的 L2/L3；不为文档目录或尚未实现的服务预造局部 AGENTS。未来模块出现独立接口、工作流或风险时，才新增局部补充，并检查父子冲突。

根 AGENTS 负责强制发现：识别影响范围 → 检查适用指令 → 按任务读取关联章节和实现/测试 → 调查差异及迁移状态 → 修改与验证 → 文档同步 → 交付记录实际阅读。项目说明、架构、计划、ADR 和参考索引分别承担知识职责；CLAUDE 不保存第二套规范。

读取矩阵覆盖文档修正、普通 bug、新功能、跨模块/迁移、公共接口/数据契约、安全与用户数据、部署发布、Agent 兼容和交付交接。它明确标出尚不存在的 API、模块及业务测试入口，避免把未来要求写成现成功能。长期规则要求同步架构/ADR、公共 API、用户入口和发布记录；只将已验证且可复用的经验固化到合适层级，所有文档改动须审查。

主 Agent 实际查阅了根 AGENTS、README、ARCHITECTURE、CONTRIBUTING、CHANGELOG、PROJECT_SPEC、P0_PLAN、REFERENCES、AGENT_COMPATIBILITY、ADR 索引及 ADR-0001，并核对 Phase 1 审计、原始验证 JSON 和参考基线。参考源代码、测试及历史材料的详细阅读清单保留在 Phase 1 审计中。

## 验证结果

| 项目 | 状态 | 证据与限制 |
|---|---|---|
| 根/参考范围静态审计 | Pass | 根初始无直接文件；参考实现已核对源代码与 AST |
| 本机版本只读命令 | Pass | PowerShell 7.6.4、Python 3.13.9、Codex CLI 0.169.0、Claude Code 2.1.321；CLI 不代表 Lody 内置运行时版本 |
| 文档链接、导航与命令 | Pass | tester 第二批及主 Agent 最终轻检均为 14 份 Markdown、91 个本地链接、2 个标题片段，exit 0；Claude 导入文本检查 exit 0；数字对应检查快照 |
| 参考树文件集合及摘要 | Pass | tester 两批及主 Agent 最终检查均确认 37 文件不变，基线含已有缓存，added/removed/changed 均为空；基线未重生成 |
| 参考离线契约测试 | Pass（本轮实际执行） | 58 项通过，exit_code=0，测试计时 5.361 秒；仅合成输入/mock/系统临时文件 |
| 根业务单元/集成/真实环境测试 | 未实现 / Not run | 根没有业务实现；不运行 Zotero、插件或用户 Vault 测试 |
| 独立审查 | Pass（窄范围静态复核） | 首轮两项 P2、一项 P3及白名单口径均已关闭；最终复核未发现剩余实质问题；未重跑测试、链接或完整性检查 |
| 根/嵌套指令自动加载 | Not run | 文件能读取与运行时自动注入不同 |
| Claude 导入端到端、DSH 指令发现 | Not run | 薄入口与官方机制不代替本机交互验证 |
| Lody 角色调度 | Pass（仅角色分工） | 实际使用 planner、researcher、coder、tester、reviewer 五类角色；不证明根指令自动加载或 Python 外部 ACP 控制 |
| 数据写入、备份恢复、部署 | Not run | 文档任务范围外 |

本轮未添加新的检查脚本、业务测试、CI、公开 API 或 Schema。只读文档检查命令写入 CONTRIBUTING；根业务依赖边界、审批真实性、OS 路径及恢复强制检查需在未来实现中完成，P0_PLAN 记录对应门禁。

tester 第二批于 `2026-11-17T02:14:31Z` 至 `02:14:36Z` 实际执行 CONTRIBUTING 中的环境/导航、链接/片段、Claude 导入及完整性检查，原始命令、输出和文档快照摘要已保存。单独 Git 命令返回 128，原因是当前不是 Git 仓库；这是预期环境状态，不能掩盖为 Git 检查通过。没有据此初始化 Git。链接检查仅验证当前文档使用的本地链接及标题片段，不验证外部网页可用性或运行时加载。

主 Agent 于 `2026-11-17T02:27:02Z` 直接执行 CONTRIBUTING 中的三个原文 PowerShell 检查块，分别得到以下结果；三项退出码均为 0，Claude 文本检查成功时无输出。另核对根清单为 16 个文件。此批没有重跑参考 unittest。

```text
PASS: 91 local links and 2 fragments in 14 root Markdown files
CLAUDE import text: exit 0, output empty
PASS: 37 reference files match baseline
PASS: exact root inventory = 16 files; frozen baseline SHA-256 unchanged
```

冻结基线文件 SHA-256 为 `58de5270fa761fd81860a9b384f6969e8731e296b510d605329752eaf00eab90`；原 tester 验证 JSON 保持不改，交付时摘要为 `bb4a47bef8e93ebc4609ab8b986b10ecbbe49eddf31331a788e466e3d61e6253`。最终结论状态更新后仅再执行轻量文档检查，不将它描述为新增业务测试。

第一批测试于 `2026-11-17T01:50:23Z` 在 `E:\RLA` 启动，实际命令如下。unittest 输出位于 stderr，stdout 为空。主 Agent 已查读原始输出、退出码和文件对比列表，并核对测试源码与 58 个测试方法的静态计数，未重复运行已通过的测试。

```powershell
python -B -m unittest discover -s Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins -p "test_*.py" -q
```

```text
Ran 58 tests in 5.361s
OK
```

`-B` 避免写入参考树的字节码缓存；测试仍使用系统临时文件，不能称为完全无文件写入。

## 审查修正

首轮 reviewer 发现共享规则与局部补充关系含糊、实际角色会话与加载探针口径冲突、ADR 缺少替代方案；另指出验收白名单没有清楚涵盖审计证据。coder 已明确共享规则主来源及局部约束、区分角色协作与加载验证、补充指令治理取舍，并列明 16 文件交付范围。

主 Agent 另检查了任务到章节的读取矩阵、修复后的验证锚点、全根 Markdown 与片段覆盖、安全授权表述和长期维护要求；最后将 Markdown-only 与 JSON 证据的冲突、未建立的隔离测试入口及过时 Pending 状态交 coder 修正，已核对落盘内容。

reviewer 会话 `35aa7203-2893-497b-8e89-e44507f8dacb` 的最终窄复核确认上述首轮问题全部关闭，读取矩阵、验证章节、P0 和交付报告没有剩余实质冲突。主 Agent 已逐项对照修正文档和原始验证 JSON。审查只覆盖静态内容，未运行测试或真实集成；后续由主 Agent 归档的完成状态和检查输出仍由主 Agent 负责核对。

## 兼容性与来源

researcher 查阅官方资料，主 Agent 重新打开相关页面并复核本机版本。Codex 的启动发现机制参见 [OpenAI 官方说明](https://learn.chatgpt.com/docs/agent-configuration/agents-md)；Claude 的条件化 AGENTS 支持和导入机制参见 [Claude 官方说明](https://code.claude.com/docs/en/memory)。完整证据与人工验证步骤见兼容性文档。

自动发现、嵌套加载和产品配置未实际验证的项目都保持未验证；不修改用户全局 Agent 配置，不为验证启动额外付费模型运行。未创建项目 Skill：根项目尚无已验证、可复用的专业执行流程，且不同平台发现目录并不统一。

## 未完成事项、恢复与后续

当前推进的是 P0-DOC 文档基线，不表示 P0a/P0b 或产品功能整体通过。下一阶段先完成 P0-ENV：确定首版用户场景、平台、运行时版本、依赖与交付入口，并用 ADR 记录证据和取舍；之后再审查领域契约、实现受限只读适配器及对应根级测试。公共接口实际出现时建立 API.md；真实模块出现独有约束时建立局部 AGENTS；发布时按实际版本维护 CHANGELOG。

参考采集器的偏好读取范围、报告覆盖、结构化失败和配置强制执行问题已标注，不在本轮修改。真实写入、隔离备份恢复、外发、插件调用及部署仍须各自具体授权和验收。

当前根文档没有已知且未标注的重大实现冲突。尚未验证的 Agent 自动发现、嵌套加载及 Claude 导入端到端均有明确记录和人工核对步骤；这仍是兼容性风险，不能视为通过。未来需要通过代码/CI 强制的架构边界、真实审批、路径隔离、数据完整性及恢复检查已列入后续 P0 门禁，本轮没有扩大实现范围。

根项目没有 Git 提交或发布。本轮新增文档可按上表清单逐个保留或撤回；撤回前需确认后续用户编辑，不自动删除任何文件。参考树不参与迁移或回滚，最终以指纹检查确认其字节未变。
