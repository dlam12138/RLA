# 架构

## 状态

公共实现涵盖本地合成清单核对和显式单份 CSL JSON 导出报告。P0-WRITE 的内部合成网关已通过首轮隔离演练。 [P0-WRITE](docs/P0_PLAN.md#p0-write-隔离合成演练) · [离线 CSL 核对](docs/CSL_INTAKE.md)

## 当前交付结构

~~~mermaid
flowchart TD
    root["E:/RLA 正式项目根"]
    root --> docs["根级指令、README、架构、贡献指南、变更记录"]
    root --> guides["docs：规格、环境决策、P0 计划、参考索引、兼容性、ADR"]
    root --> audits["docs/audits：审计、交付报告、测试验证与参考基线"]
    root --> package["pyproject.toml、requirements 锁、src/rla、根测试和开发 wheel"]
    root --> tools["本地解释器、venv、wheelhouse 与执行日志"]
    root --> ref["Research-Library-Automation-Integrated：只读参考树"]
    ref -. "不属于根实现；不编辑、不迁移" .-> boundary["边界"]
~~~

`docs/audits/` 保存起点审计、交付报告、tester 验证记录和参考指纹基线。`src/rla` 提供两条本地核对路径，`tests/` 提供根项目合成验收用例。`0.0.0.dev0` wheel 是 P0-ENV 的历史开发工件。 [命令行接口](API.md)

## 工程环境与首验边界

本地 CLI 在 Windows x64、CPython 3.14.10 上以显式合成清单为输入。运行时使用 Python 标准库，开发 wheel 沿用 `src/rla` 布局和哈希锁定的构建依赖。环境执行与安装证据见 [环境决策](docs/ENVIRONMENT.md) 和 [P0 计划](docs/P0_PLAN.md)。

~~~mermaid
flowchart LR
    synthetic["用户明确指定的合成文献清单"] --> read["CLI 验证路径后读取清单"]
    read --> audit["解析、校验与逐记录核对"]
    audit --> summary["合成核对摘要 v1"]
    summary --> json["JSON 序列化"]
    summary --> markdown["Markdown 渲染"]
    json --> output["stdout 或排他创建的新文件"]
    markdown --> output
~~~

CLI 负责参数、退出码和交付。文件处理限定于经检查的可信本地目录，固定当前目录后用直属文件名读取输入或排他创建输出。核对逻辑消费清单字节，附件状态和额外字段参与数据判断。摘要和报告使用经校验的清单标识、记录索引及固定诊断。目录受恶意进程并发篡改的场景需要另行设计。 [命令行接口](API.md) · [首验合成核对契约](docs/CONTRACT.md) · [ADR-0003](docs/adr/0003-synthetic-audit-contract.md)

| 代码 | 职责 |
| --- | --- |
| [CLI](src/rla/__main__.py) | 调用文件访问、核对和渲染模块，按交付结果返回退出码。 |
| [文件访问](src/rla/_files.py) | 检查目录和输入身份，读取有限字节并排他创建报告文件。 |
| [核对逻辑](src/rla/_audit.py) | 从清单字节生成摘要，执行结构和记录规则。 |
| [视图渲染](src/rla/_report.py) | 从摘要生成 JSON 或 Markdown 字节。 |

## 离线导出核对

`csl-report` 读取一份显式选定的 CSL JSON 文件，复用本机文件检查与严格 JSON 解码。读取后计算输入字节摘要，逐条投影已支持的字段并保留记录位置。校验和渲染完成后排他创建 Markdown 文件。调用者指定根目录、导出与目标，并负责将根设在 Vault 外。 [导出核对实现](src/rla/_csl_intake.py) · [报告契约](docs/CSL_INTAKE.md)

内部合成组合入口读取夹具显式声明的附件样本，记录关系声明和字节观察。根测试将带出处的预览交由现有合成网关在独立临时目录冻结、备份、恢复、提交和对账。真实附件接入及 Vault 目标适配依后续阶段验证。 [ADR-0006](docs/adr/0006-synthetic-review-composition.md) · [组合测试](tests/test_synthetic_review.py)

## 拟议产品架构（尚未实现）

~~~mermaid
flowchart LR
    sources["用户指定的文献来源、文件与笔记"]
    read["只读适配器<br/>访问方式待核验"]
    contract["领域契约与来源追踪<br/>技术待选"]
    plan["计划与策略检查"]
    approve["用户对精确变更计划的确认"]
    gateway["唯一 RLA 自动写入网关<br/>尚未实现"]
    adapters["目标适配器<br/>受支持接口待选"]
    targets["经批准的目标存储"]
    backups["隔离备份、恢复与写后对账"]
    userstate["用户批准状态"]
    agentstate["Agent 执行状态"]
    attachments["单一附件处理/写入路径"]
    generated["RLA 生成内容的独立所有权"]
    manual["用户手写内容的独立所有权"]
    sources --> read --> contract --> plan
    plan --> approve --> gateway --> adapters --> targets
    gateway --> backups
    userstate --> approve
    agentstate -. "单独记录，不代替用户批准" .-> plan
    contract --> attachments --> gateway
    targets --> generated
    targets --> manual
~~~

图中模块和连线描述后续产品方案。真实来源接入、存储、接口与身份验证仍待决定。

内部合成网关为固定对象保留 `r1` 并排他创建 `r2`。演练根分别保存目标、备份、恢复副本和状态。状态记录关联冻结计划、用户确认及租约，并与写入前保存的执行意图区分。 [ADR-0004](docs/adr/0004-synthetic-write-rehearsal.md)

## 组件边界与依赖方向

| 组件 | 当前状态 | 规划职责与边界 |
| --- | --- | --- |
| 控制界面与编排 | 未创建 | 说明用户请求、精确计划、确认和执行状态 |
| 领域契约 | 合成清单 v1、离线导出观察及出处已定义 | 进一步定义实时身份、附件、笔记、任务和计划的校验规则。 |
| 产品只读适配器 | 单份离线导出核对 | 在隔离验收后接入获准的实时来源，核验对象身份并保留字段出处。 |
| 写入网关 | 未创建 | RLA 自动化未来唯一写入入口；集中核对批准、对象版本、租约与边界 |
| 目标适配器 | 未创建 | 只执行网关交付的最小计划；不得绕过网关直接写入 |
| 状态、审计和备份 | 未创建 | 分别记录用户批准与 Agent 执行状态；支持隔离恢复及写后对账 |
| 研究库/笔记集成 | 未创建 | Zotero 实时接入、Obsidian 和附件的应用接口及支持版本按隔离验证决定 |

规划的依赖方向是：控制与编排依赖领域契约；读写适配器依赖稳定契约；目标写入只接受网关交付的精确计划。适配器不得自行解释批准或扩大写入范围。技术、模块目录及接口在 P0 后续工作中决定。

## 业务流与数据流

1. 用户指定输入和允许的范围；读取适配器只按批准的边界获取必要信息。
2. 规范化与来源追踪生成候选数据和差异计划，清楚显示目标对象、预期改动与现有版本。
3. 用户对该精确计划作出确认。Agent 的“开始/完成/失败”状态独立存储，不构成用户确认。
4. 写入前由网关再次检查确认、目标版本、租约、隔离路径与备份结果。
5. 网关调用唯一目标适配器路径，包括附件写入；写后读取结果并逐项对账。
6. RLA 生成内容与用户手写内容使用不同所有权边界。冲突时保留原内容并要求人工处理。

以上业务流是候选方案，不构成当前功能、接口或执行许可。附件的具体临时目录、去重方式、事务边界和恢复保留期限仍待决。

## 外部系统与安全约束

离线接入流程从单份 Zotero CSL JSON 导出开始，在 Vault 外生成报告并保留字段出处。实时条目身份与实际附件可用性需具备获准的来源和独立证据。 [接入边界与字段归属](docs/adr/0005-offline-integration-intake.md)

Zotero、Obsidian Vault、本地 PDF/SI 文件及用户笔记是拟议的外部边界。应用接入的授权效果、版本兼容、并发与恢复待隔离验收。

原始 PDF、SI 和用户笔记必须保留；不直接操作 Zotero SQLite；不得静默切换到云服务或外发私人内容与凭据。未来任何写入需先完成隔离的备份与恢复演练、精确计划授权、版本/租约核验和写后对账。删除、覆盖、迁移、权限扩大、部署与高成本操作需要另行具体授权。

## 扩展方式与未决项

仅在某个真实模块形成独立职责、工具链或风险后，才添加其目录和局部指令。首次出现公共 API 时同步建立 API 文档、版本策略和测试。未来架构决策须在根 ADR 记录，并同步 README、变更记录及相关规格。

后续仍需决定真实来源的接入方式、领域模型、状态存储、支持平台、部署、CI、授权粒度、备份恢复策略及外部接口版本。 [环境决策](docs/ENVIRONMENT.md) · [项目规格](docs/PROJECT_SPEC.md) · [P0 计划](docs/P0_PLAN.md)
