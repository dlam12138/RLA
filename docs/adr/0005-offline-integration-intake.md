# ADR-0005：从离线文献导出开始评估集成

## 状态

**Accepted（显式单文件离线 CSL JSON 核对与 Vault 外报告）**。应用验收覆盖 Zotero 10.0.8 Linux x64 的隔离合成导出。后续 Zotero 本机库读取和附件副本导入由 ADR-0007 记录。 [P0-INTEGRATION](../P0_PLAN.md#p0-integration-接口与访问评估) · [应用验收](../P0_PLAN.md#隔离-zotero-导出验收) · [ADR-0007](0007-zotero-local-attachment-import.md)

## 背景

根项目已有合成 v1 核对入口和隔离合成写入演练。将外部资料接入核对流程，需要明确可见数据、对象身份、字段归属和实际访问范围。首次集成优先检验从受限输入生成可追溯报告的价值。 [ADR-0003](0003-synthetic-audit-contract.md) · [ADR-0004](0004-synthetic-write-rehearsal.md)

## 接口与访问评估

下表依据 2026-11-21 核对的官方文档及固定源码。应用及插件的本机支持版本须通过隔离验收确定。

| 候选路径 | 上游能力及版本证据 | 访问边界与取舍 |
| --- | --- | --- |
| Zotero 手动导出的 CSL JSON | Zotero 支持将所选条目导出为 CSL JSON。导出可能省略字段，备份需采用独立流程。固定转换器源码把记录写成数组，并可用引用键填入 `id`。 [选择性导出](https://www.zotero.org/support/kb/exporting) · [格式说明](https://www.zotero.org/support/dev/data_formats#csl_json) · [转换器源码](https://github.com/zotero/translators/blob/14ab2b615f70c3d6bbfae4e84e6f50d88c640e6a/CSL%20JSON.js#L154-L168) | 首选单文件输入。由用户自行导出和选定文件，RLA 离线核对其中可见的字段，无需应用设置或凭据。 |
| Zotero Local API | Zotero 7 的版本历史已列出本机 HTTP API。当前 v3 文档要求启用桌面首选项，读请求无认证。Zotero 10+ 的 Local API 使用 `Zotero-Server-ID` 和实例本地对象版本，写入需用户授予本机 API key。较早版本返回的同步版本可能漏掉本地修改，不能单独作为写前并发证明。 [Zotero 7 版本历史](https://www.zotero.org/support/7.0_changelog) · [Local API](https://www.zotero.org/support/dev/web_api/v3/local_api) | 换取实时身份和条目关系会扩大可读范围。本机监听可被其他本机进程访问。仅在导出不足以满足已证实的需求时，评估按库和条目限定的读取。 |
| Zotero Web API | Web API 对非公开库要求 API key。其对象版本与 Zotero 10+ Local API 的实例本地版本分属不同范围。 [认证](https://www.zotero.org/support/dev/web_api/v3/basics#authentication) · [对象版本](https://www.zotero.org/support/dev/web_api/v3/local_api#object_versions) | 远端请求和凭据都增加访问范围。留待独立场景评估，Local API 不可用时不回退。 |
| 附件元数据与原文件 | Zotero 区分数据同步与文件同步。存储型附件由 Zotero 管理，链接型附件指向原文件。可见的条目记录与本机字节可用性可能不同。 [附件类型](https://www.zotero.org/support/attaching_files#stored_files_and_linked_files) · [文件同步](https://www.zotero.org/support/sync#file_syncing) | 附件关系和原文件读取各有范围。首次报告只说明附件未核查，独立附件验证需指定来源、关联与允许的根。 |
| Obsidian Vault 外的 Markdown 报告 | Obsidian Vault 的笔记是本地 Markdown。无需连接 Obsidian 即可在独立目录生成 Markdown。 [Obsidian 数据存储](https://obsidian.md/help/data-storage) | 首选独立目录中的新报告。Vault 发布涉及生成目录所有权、同步和并发编辑，留待单独验证。 |
| Obsidian Vault API 与社区插件 | Vault API 文档区分磁盘读取 `read` 和展示用 `cachedRead`。`create` 遇已有文件报错。`process` 接收同步回调处理单篇笔记。社区插件继承 Obsidian 的访问权限。 [Vault 指南](https://docs.obsidian.md/Plugins/Vault) · [新建文件声明](https://github.com/obsidianmd/obsidian-api/blob/737629a51f6b4d30f8336fa3d38f3df006e322d4/obsidian.d.ts#L10276-L10284) · [单文件处理声明](https://github.com/obsidianmd/obsidian-api/blob/737629a51f6b4d30f8336fa3d38f3df006e322d4/obsidian.d.ts#L10397-L10412) · [插件安全](https://obsidian.md/help/plugin-security) | 这些方法提供文件操作能力。多对象一致性、恢复、并发条件和权限隔离需单独验证。首期延后应用内接入与第三方插件调用。 |

## 决定

采用离线开发 wheel 和 `python -m rla csl-report` 交付核对。调用者选择可信本机目录中的一份导出，指定 Vault 外的新报告文件名。RLA 从该文件读取字节，在该目录排他创建报告。导出中的 URL、附件路径和其他引用作为数据处理。字段投影、输入界限与报告版本由 CSL 契约定义。 [离线导出契约](../CSL_INTAKE.md) · [合成清单 v1 契约](../CONTRACT.md)

报告头记录所读文件字节的 SHA-256，保留空数组的快照出处。每条记录以同一 SHA-256 和从零开始的数组索引定位。重新导出相同字节时沿用同一快照定位。`id`、引用键、DOI 和标题用于候选匹配，重复线索保留各条记录和位置。绑定实时条目需要从获准接口核验实例、库类型与 ID、条目键及适用的对象版本。身份或版本缺失时保持未知，并阻断对应的写入计划。

产品写入须经隔离验收，证明提交时能拒绝目标在读取后发生变更的计划。Zotero 10+ 的对象版本须绑定已核验的实例、库与条目。较早 Local API 的同步版本可能漏记本地变更，无法单独提供所需证明。缺少已验证的提交条件时阻断写入。RLA 租约仅协调遵循网关协议的执行者。

### 字段所有权

所有权指哪个来源有权解释和更新该信息。报告只呈现支持的字段和必要诊断，未识别的原值留在输入中。

| 数据 | 权威来源 | RLA 的处理 |
| --- | --- | --- |
| 标题、作者及其顺序、日期、类型、DOI 等书目信息 | Zotero 中由用户管理的源记录 | 记录导出中看见的值和快照位置。缺值或冲突应明确呈现，等待人工核对。 |
| 导出 `id`、引用键、插件产生的标签、阅读和翻译结果 | 原字段或产生结果的插件 | 作为观察值，已知时记来源及版本。来源不明、错配或不支持的格式保留为未知或需复核。 |
| 附件关系与 PDF/SI 字节 | Zotero 的附件记录，以及用户拥有的链接原件或 Zotero 管理的存储副本 | 分别记录关联与文件可用性。未检查时标为未知。保留原始字节。 |
| 手写笔记、阅读确认、用户对精确计划的批准 | 用户 | 保留手写内容和独立的用户确认。标签、阅读插件状态和 Agent 运行状态均不能替代确认。 |
| 派生报告、生成内容和执行记录 | RLA | 对报告保留输入出处。未来生成目录由一个生产者管理，手写目录由用户管理。执行记录与批准分别保存。 |

### 与历史参考的差异

- 旧插件矩阵的版本、安装状态和样本来自历史调查。首期沿用元数据归源、插件值为观察、手写内容独立和附件单一执行者的思路。Better BibTeX 引用键与旧 Extra、多个阅读状态来源、Better Notes 与 Obsidian Zotero Integration 的生成目录、Attanger 与 ZotMoov 的附件操作仍需按具体版本复核。 [参考设计与历史证据](../REFERENCES.md#参考设计)
- 旧采集器的默认路径会读 profile/Vault，输出可覆盖已有文件。首期将输入收束到明确选定的一份导出，报告采用排他创建。旧 Schema 的差异已在合成 v1 决策中记录。 [Phase 1 审计](../audits/2026-11-17-phase1-audit.md#文档缺口差异与风险) · [ADR-0003](0003-synthetic-audit-contract.md)

## 分阶段验收

1. **合成文件原型。** 用手写夹具覆盖有效数组、无效 UTF-8、非法 JSON、错误顶层结构、重复属性名及输入超限。原型契约明确字节与记录数上限，用等于上限和刚超限的夹具验收。无效或超限时给出固定诊断，报告目标保持原状。验证报告对输入字符串进行 Markdown 转义，并以纯文本呈现导出中的链接。
2. **来源与输出。** 同 DOI 或引用键的记录仍有独立位置，缺失的身份、版本与附件信息呈现为未知。相同字节和原型版本产生相同报告。断网运行并核对数据读取限定到所选文件，覆盖路径越界、链接以及嵌入 URL 或附件路径的情况。测试已有输出及输入输出指向同一文件时拒绝交付，核对原文件字节。报告写入或关闭失败时给出固定诊断，并使已写出的部分内容可识别。
3. **隔离应用验证。** 如需确认应用生成的导出，先为指定 Zotero 版本建立独立合成 profile。记录应用版本、转换器版本或摘要、导出选项、文件摘要和实际字段映射。若后续选择 Local API，以明确的库和条目范围验证只读回环请求，覆盖禁用、重定向、实例变更和超时。先核验响应的 `Zotero-API-Version`，遇缺失或不支持的版本时终止读取。若选择 Vault 接入，在指定 Obsidian 版本及隔离合成 Vault 中检查同名、外部编辑、同步边界和独立回读。
4. **产品写入与部署。** 隔离验收先核实可恢复备份、精确计划批准、实例与版本、有效租约和附件唯一执行路径。上游写入许可和用户对 RLA 精确计划的批准均须有效。版本漂移、权限不足或所有权冲突时停止提交。模拟应用、用户或其他插件在计划冻结后改动目标，确认网关拒绝提交。执行后须独立回读并逐项对账，再确认结果。部署另行评估。 [ADR-0004](0004-synthetic-write-rehearsal.md) · [后续阶段门禁](../P0_PLAN.md#后续阶段门禁)

## 后果与待决事项

单文件易于复核输入范围和报告出处。刷新需要用户重新导出。记录索引只在该快照内有效，附件与实时关系保留为未知。Windows 原生 Zotero ZIP 的免安装特性与 profile 隔离是独立条件。Obsidian 的 Vault 配置与全局配置各有存放位置。两种应用的进一步操作都须先明确可访问的数据和隔离方式。 [合成阶段证据](../P0_PLAN.md#合成导出原型) · [Zotero ZIP](https://www.zotero.org/support/kb/portable_zotero) · [Obsidian 数据存储](https://obsidian.md/help/data-storage)
