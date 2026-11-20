# ADR-0003 首验合成核对契约

- 状态为 **Accepted**，范围限于首验合成核对。
- 日期为 2026-11-18。
- 决策范围为本地只读合成核对的输入、摘要、报告与校验依赖。

## 背景

项目规格已确定显式选定的合成清单输入和两种报告输出。工程环境为 Windows x64、CPython 3.14.x。草案经独立文档核验和静态复核后，按用户继续推进的请求审定首验 v1，实施范围限于本地合成数据。 [项目规格](../PROJECT_SPEC.md) · [ADR-0002](0002-offline-cli-environment.md) · [草案核验](../P0_PLAN.md#p0-contract-首验契约状态)

## 决定

1. 输入与摘要采用无 BOM 的 UTF-8 JSON。两种对象各有类型标识和版本，首验使用 v1。Markdown 从同一摘要渲染，便于逐项对账。字段表和示例见 [首验合成核对契约](../CONTRACT.md)。
2. 使用显式合成标识在单份清单内精确判重。位置定位由清单标识和数组索引提供。标题缺失、身份未知、附件缺失、附件未知及额外字段各有发现代码。附件按 PDF、SI 类别声明状态，首验无需逐文件身份、路径或探测。
3. 用已核对和跳过的记录数定义完成度。缺项和未知项写入发现列表。这样可以同时表达“全部记录已检查”和“部分元数据仍未知”。无法读取、解析或接受清单以及全部记录无效时返回错误状态。输出交付失败单独反馈。
4. 首验采用标准库 `json`、显式字段校验与跨记录核对。利用 `object_pairs_hook` 检查解码后的重复键，用 `parse_constant` 拒绝非标准非有限数字面量，另验顶层对象、UTF-8、BOM 和 Unicode 标量值。判重、计数和输出边界各有相应验证。PyYAML、jsonschema 与机器可读 Schema 留待有具体依赖需求时评估。
5. 输入与原始合成值由提供者掌握，摘要和报告由 RLA 生成。报告只显示经过校验的定位和派生信息。CLI 使用显式的可信本地合成目录及其直接子文件，输入限 1 MiB 和 10,000 条，文件输出用排他创建保护已有内容。路径与打开的文件句柄需核验。该机制覆盖受控首验目录，面向不可信进程的目录篡改防护需另行设计和验证。

## 历史兼容性调查

对照 [参考索引](../REFERENCES.md)、[参考 Schema 说明](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/README.md) 和七份 Schema 的对象类型及必填字段。本轮采用独立类型标识和版本，对历史形状的兼容评估限于静态对照。批准迁移前须另核来源、权限和转化规则。

| 参考对象 | 静态差异和首验取舍 |
| --- | --- |
| [Paper v2](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/paper.schema.json) | 已导入文献投影包含 Zotero 实例、库、条目版本、阅读、Agent 状态、附件和证据。首验只用清单内合成标识与位置，真实文献身份及逐字段来源保留为后续领域设计。 |
| [Ingestion Candidate v1](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/ingestion-candidate.schema.json) | 候选对象包含来源种类、值、入库状态、摘要和关联 Paper。首验沿用可追溯原则，通过显式清单及零基索引定位记录。候选入库与来源验证留待后续。 |
| [Task v2](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/task.schema.json) | 引入任务类型、输入摘要、审批、租约、步骤和结果。首验 `status` 仅描述核对覆盖范围。任务执行语义等待编排设计。 |
| [Reading Event v1](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/reading-event.schema.json) | 用户阅读确认事件含用户、论文、状态及时间。确认归属继续遵循根安全边界，首验数据仅描述合成输入及 RLA 发现。 |
| [Change Plan v1](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/change-plan.schema.json) | 既有条目精确变更涉及目标版本、计划、策略与备份摘要。首验发现供审阅，精确计划与写入接入留待 P0-WRITE。 |
| [Plugins v1](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/plugins.schema.json) | 参考登记定义读取、附件、Markdown 和桥接策略。首验输入和摘要均为本地数据，插件能力登记留待 P0-INTEGRATION。 |
| [Plugins Lock v1](../../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/plugins-lock.schema.json) | 参考锁记录宿主、发现版本、示例标记和桥接观测。真实接口和运行权限需分别核验。 |

参考校验器使用 `Draft202012Validator`、`FormatChecker` 与 YAML。它服务于旧对象和测试夹具。首验的结构小、字段固定，标准库足以表达明确的规则，跨记录校验在两种实现策略中都需要专门逻辑。来源见 [参考校验器](../../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/contracts.py) 和 [参考测试依赖](../../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/requirements-dev.txt)。

参考的阅读确认、唯一附件执行者和手写/生成目录归属是后续设计输入。外部接口的版本、许可、归属与冲突需在各自接入阶段核验。旧验收仅对应当时有限样本和接口，首验范围为本地合成清单。来源见 [字段归属](../../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_FIELD_OWNERSHIP.md)、[集成边界](../../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_INTEGRATION_SPEC.md)、[能力矩阵](../../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_CAPABILITY_MATRIX.md) 和 [历史验收](../../Research-Library-Automation-Integrated/Research-Library-Automation/docs/audits/2026-11-17-plugin-integration-acceptance.md)。

## 依据

- RFC 8259 推荐对象成员名唯一，禁止 `NaN` 等字面量，并规定跨开放系统交换使用 UTF-8。语法允许顶层任意 JSON 值，对输入 BOM 的处理留给解析器。顶层对象、拒绝 BOM、拒绝重复键和未配对代理项是 RLA 的首验约束。公开资料核对日期为 2026-11-18。 [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259.html)
- Python 3.14 默认 JSON 解码会接受重复键及非标准非有限数字面量，需要显式校验。排他文件创建使用 `open()` 的 `x` 模式，已存在时失败。公开资料核对日期为 2026-11-18，页面版本为 3.14.10。 [Python JSON 文档](https://docs.python.org/3.14/library/json.html#standard-compliance-and-interoperability) · [Python open 文档](https://docs.python.org/3.14/builtins/functions.html#open)
- Windows 运行进程会锁定其当前目录。Python 的 `isreserved` 近似识别 Windows 保留路径，路径元数据与打开句柄的身份可通过 `lstat`、`fstat` 和 `samestat` 复核。公开资料核对日期为 2026-11-18。 [Windows 当前目录](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setcurrentdirectory) · [Python 路径文档](https://docs.python.org/3.14/library/os.path.html#os.path.samestat)

## 后果与待决事项

- 对象字段、诊断和版本策略限定于合成 v1。 [实现验收对照](../CONTRACT.md#实现验收对照)
- P0-READ 实施并验证受限 CLI，根契约测试随入口交付。P0-TEST 跟踪更广的测试和 CI 方案。
- 新数据来源、真实接口或兼容旧对象时，记录适用对象、字段所有权、版本和隔离验证方案。后续阶段状态见 [P0 计划](../P0_PLAN.md#后续阶段门禁)。
