# 架构

## 状态

公共实现涵盖本地合成清单、离线 CSL JSON、指定 Zotero 个人库条目的实时核对、附件副本导入和 Vault 外 Markdown 的生成与核验。P0-WRITE 的固定合成网关另有隔离演练记录。 [P0-WRITE](docs/P0_PLAN.md#p0-write-隔离合成演练) · [离线 CSL 核对](docs/CSL_INTAKE.md) · [Zotero 接入](docs/ZOTERO_LOCAL.md) · [核对单与生成笔记](docs/RECORD_REVIEW.md)

P1 在隔离合成工作区内增加认证回环服务，以及由同机服务提供书目快照和任务状态的 Obsidian 界面。 [工作台接口](docs/WORKBENCH.md) · [ADR-0010](docs/adr/0010-isolated-workbench.md)

P2 提供离线候选和可恢复导入的合成库演练。候选记录来源、字段建议、发表版本及分类线索，写入以单项冻结计划为单位。 [导入用法](docs/INTAKE.md) · [ADR-0011](docs/adr/0011-recoverable-intake.md)

P3 从明确选定的 PDF 和离线页文本定位原文，接收人工译文并交付可重建核验的本机产物。 [页文本与译文](docs/PAPER_TEXT.md) · [ADR-0012](docs/adr/0012-offline-paper-text.md)

P4 读取选定的论文、页文本、旁证和人工裁定，交付可重建的只读科研证据核对报告。 [核对契约](docs/RESEARCH_REVIEW.md) · [ADR-0013](docs/adr/0013-offline-research-review.md)

P5 的 `workflow-observation` 从显式选定的 14 天 JSON 台账计算覆盖、指标和人工声明限值，并以原始字节核验重建报告。它仅交付 stdout，不读取工作流状态或调用任何外部服务。 [台账契约](docs/WORKFLOW_OBSERVATION.md) · [ADR-0015](docs/adr/0015-offline-workflow-observations.md)

P5 的 `recovery-readiness` 顺序只读观察显式选定的 P1、P2、检查点及可选触发账本、保留计划和工作流观测证据，并报告已核实的身份关系。每个 SQLite 组件分别在只读事务中读取；组件之间不共享事务或恢复点。报告可按重建字节核验，但不批准或执行恢复、清理、队列继续或任何写入。 [操作契约](docs/RECOVERY_READINESS.md) · [ADR-0017](docs/adr/0017-offline-recovery-readiness.md)

## 当前交付结构

~~~mermaid
flowchart TD
    root["E:/RLA 正式项目根"]
    root --> docs["根级指令、README、架构、贡献指南、变更记录"]
    root --> guides["docs：规格、环境决策、P0 计划、参考索引、兼容性、P5 手册、ADR"]
    root --> audits["docs/audits：审计、交付报告、测试验证与参考基线"]
    root --> package["pyproject.toml、requirements 锁、src/rla、根测试和开发 wheel"]
    root --> tools["本地解释器、venv、wheelhouse 与执行日志"]
    root --> ref["Research-Library-Automation-Integrated：只读参考树"]
    ref -. "不属于根实现；不编辑、不迁移" .-> boundary["边界"]
~~~

`docs/audits/` 保存起点审计、交付报告、tester 验证记录和参考指纹基线。`src/rla` 提供核对和导入入口，`tests/` 提供根项目合成验收用例。`0.0.0.dev0` wheel 是 P0-ENV 的历史开发工件。 [命令行接口](API.md)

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

内部合成组合入口读取夹具显式声明的附件样本，记录关系声明和字节观察。根测试将带出处的预览交由固定合成网关在独立临时目录冻结、备份、恢复、提交和对账。 [ADR-0006](docs/adr/0006-synthetic-review-composition.md) · [组合测试](tests/test_synthetic_review.py)

## Zotero 本机接入与附件导入

~~~mermaid
flowchart LR
    zotero["指定 Zotero 实例和条目键"] --> read["回环 GET 核验实例、库、版本及关系"]
    read --> preview["核对选定原件位置、字节和目标"]
    source["调用者选定的本机原件"] --> preview
    preview --> plan["计划及 SHA-256"]
    plan --> approve["用户确认计划摘要"]
    approve --> gateway["网关复核并排他预留目标"]
    gateway --> backup["备份及独立恢复核验"]
    backup --> target["复核前置条件并创建副本"]
    target --> verify["独立回读和完成记录"]
~~~

`_zotero_local` 提供有界的个人库读取，固定走 IPv4 回环。`_zotero_cli` 接收调用者的范围和批准摘要。`_attachment_import` 将 Zotero 的 `/file` 位置与用户选定的本机路径匹配，使用独立文件摘要核对版本之外的字节变化。附件写操作统一经导入网关，目标限于调用者控制的新 RLA 包。`verify` 从磁盘检查意图、完成状态及三份副本，可独立运行。 [实现决定](docs/adr/0007-zotero-local-attachment-import.md) · [接口](docs/ZOTERO_LOCAL.md)

## 离线文献核对单

`_record_review` 复用 CSL 解码、字段展示及排他输出。它用原始字节摘要和索引定位一条记录。选定的附件包经 `_attachment_import` 离线核验，身份和版本取自同一次已对账的计划。调用者声明两类证据的对应，报告分别记录出处、导入时的关系和当次副本核验结果，交付到包外的本机目录。 [接口](docs/RECORD_REVIEW.md) · [ADR-0008](docs/adr/0008-offline-record-review.md)

核对单和生成笔记使用同一套来源核验与字段投影。两种视图都通过现有文件层在 Vault 外排他交付。只读核验用相同渲染逻辑重建期望字节，再经文件层读取所选普通文件的有界字节并直接比较。候选文件匹配表示本次读取与期望字节一致。生成 Markdown 由 RLA 派生，用户手写内容另页保存。 [ADR-0009](docs/adr/0009-generated-note-verification.md)

## 产品架构扩展

### P1 隔离文献工作台

~~~mermaid
flowchart LR
    source["选定合成 CSL 与清单"] --> catalog["书目投影与本地附件核验"]
    catalog --> service["认证回环服务"]
    vault["Obsidian 薄界面"] <-->|"快照、阅读确认、任务"| service
    service --> state["RLA SQLite 快照与任务日志"]
    state --> plan["冻结计划、批准、执行意图与目录租约"]
    plan --> publish["单一生成器"]
    publish --> restore["写前备份与独立恢复"]
    restore --> batch["新生成批次与清单"]
    batch -->|"逐项回读后登记活动批次"| state
    manual["人工回传的本地产物"] -->|"任务、尝试、输入摘要及独立核验"| service
    state -->|"人工批准的自动计划与租约"| bridge["workbench drive-once"]
    bridge -->|"五字段绑定与单篇元数据"| worker["固定受限 stdio worker"]
    worker -->|"规范产物摘要"| bridge
    bridge -->|"绑定结果"| service
    service -->|"独立重建、排他写入与读回"| result["results/<task>/<attempt>"]
    result --> state
~~~

合成样本的书目使用 CSL 投影，分类、附件和手写页使用显式选择清单。服务持久保存最近成功快照和读取时间，来源不可用时继续交付该快照。用户阅读状态来自确认事件。插件只导航至匹配 Vault 中已有的文件。生成页位于独立的 `Generated/` 批次，遇到外部修改时展示差异。

状态库只由 `init-demo` 新建并建表。`serve` 重开时先通过只读连接核对标记身份、版本文本 `1` 以及 v1 必需的表和列，再启用 WAL、补齐同版本旧列并执行重启对账。必需表和列由固定静态映射核对，视图不算表。重开不执行建表，只补齐 `idempotency` 的三个兼容列。只读连接读取已提交状态，包括尚在 `-wal` 日志中未并入主库的已提交数据。拒绝路径在重启对账、刷新来源和监听之前结束。SQLite 可能为这次检查创建或保留 `-wal` 日志和 `-shm` 索引旁文件，RLA 不删除它们，保全现场时连同主库保留。 [工作台用法与接口](docs/WORKBENCH.md)

自动审计复用现有任务、执行意图、租约和幂等表。`drive-once` 通过固定回环协议读取获批冻结输入，只把选定论文投影交给受限 worker。worker 不写目标文件；唯一写入路径仍在服务端，按批准摘要重建字节后排他创建并读回。人工审计沿用原结果提交路径。文件写入和数据库终态之间的中断由 `needs_review` 与启动对账保留，不尝试覆盖现场。 [ADR-0018](docs/adr/0018-restricted-workbench-bridge.md)

### P2 可恢复导入

工作台可将获得认证的导入请求交给启动时选定的独立 P2 合成库。服务绑定 P1 工作区和 P2 合成库身份。Obsidian 分页选择 P2 活动记录，发送修订、摘要及选中的候选或 Inbox 文件名，由同机服务调用 P2 候选模块和网关。新建、更新与附件关联各自冻结。候选、计划、批准、执行及回执存于 P2。查询原键时只读核验对应意图、修订和实际文件，附件效果还核验原网关创建的附件包。执行和可能补写效果的对账分别触发。 [工作台导入接口](API.md#工作台导入接口) · [ADR-0011](docs/adr/0011-recoverable-intake.md)

`category-eval` 从同一明确目录内的规则表和独立合成标注集生成报告。CLI 层准入并复核根及直属文件身份，评估模块把四项书目文本投给纯打分器，再将预测与金标比较。`verify` 在重建全部报告后读取候选原始字节。报告和回执经 stdout 交付给人工复核，数据流止于此处，与候选队列、SQLite 和写入网关隔离。 [分类评估契约](docs/INTAKE_CATEGORY_EVAL.md) · [ADR-0020](docs/adr/0020-offline-intake-category-evaluation.md)

~~~mermaid
flowchart LR
    source["选定 PDF 或 DOI 与可选 CSL 记录"] --> scan["候选与字段差异"]
    categories["选定 P1 清单内的已有分类"] --> scan
    scan --> inbox["候选队列"]
    inbox --> plan["单项冻结计划"]
    plan --> gateway["批准、版本与租约复核"]
    gateway --> backup["写前备份与独立恢复"]
    backup --> revisions["新增书目修订"]
    backup --> packages["现有附件副本网关"]
    packages --> revisions
    revisions -->|"读回对账"| state["RLA 活动版本与回执"]
    state --> checkpoint["记录、关系和完整附件检查点"]
    checkpoint --> verify["只读核验摘要、布局和附件字节"]
    checkpoint --> retention["选择单列出的多代检查点"]
    retention --> retention_plan["同一只读加载链计量与保留建议"]
    retention_plan --> retention_candidate["计划候选原始字节核验"]
    checkpoint --> restore["恢复到暂停的新库"]
    clock["手工 UTC 时刻或有限窗口投递"] --> trigger["绑定文件与共用触发账本"]
    checkpoint --> trigger
    trigger -->|"到期时只读核验"| verify
    state --> compatibility["固定 v1 结构指纹、身份与版本"]
    trigger -->|"tick/due 锁内先核对"| compatibility
~~~

合成库有独立的 Inbox、记录、附件包和流程状态。版本化书目文件保存逻辑关系，物理副本经现有附件网关核验。SQLite 持久化计划、批准、执行意图、库级租约和活动版本。新库恢复重新构建包的本机证据，保留记录关系和文件摘要。`verify-checkpoint` 复用恢复的只读加载器，在选定位置核验摘要、版本、布局、附件字节和逻辑关系。它不打开网关，也不创建恢复根，回执不含目录位置。`checkpoint-trigger` 把选定检查点绑定到独立控制目录的 `binding.json` 和 SQLite 账本，由外部调度方按显式 UTC 时刻逐次调用。重开先核对控制目录、保留位置、绑定文件和路径隔离，再打开既有普通主库。每个请求键至多提交一份回执。已提交的键重放原回执，提交前中止的调用可以在同一键上重新核验。固定核验失败在同一事务中暂停触发器，重试须引用当前失败回执摘要。该入口不包含定时器、服务或队列。 [P2 接口](API.md#p2-可恢复导入) · [恢复流程](docs/INTAKE.md#检查点与新库恢复)

`checkpoint-retention` 对调用者列出的代次逐个调用恢复加载器，并从同一次核验的实际字节生成计量；不扫描 ROOT 来发现检查点，不读取 SQLite，也不访问附件网关。选择单摘要、工作区、代号集合和每个检查点摘要均须匹配。累计预算限制本次只读核验工作量。计划中的 `cleanup_candidate` 仅说明该代位于最低保留后缀之外，不构成删除授权或实际磁盘空间估算。`verify` 在全部检查点通过后才读取计划候选，并按原始字节比较。 [保留契约](docs/CHECKPOINT_RETENTION.md) · [ADR-0016](docs/adr/0016-offline-checkpoint-retention.md)

`intake check-compat` 对 P2 工作区或触发账本提供独立只读核验。共享兼容模块只保存冻结的 v1 SQLite 结构投影和有限行数指纹算法；每种存储仍在自己的模块检查身份、版本和路径边界。探针以 `mode=ro` 打开固定主库，在同一只读事务快照中核对 `sqlite_schema` 与 `meta`。它包含自动索引，因而能发现主键或唯一约束变化；通过普通 SQLite 只读快照读取已提交 WAL 状态，不使用 `immutable=1`，不迁移、不修复，也不创建缺失主库。`--state` 只检查绑定和账本，不访问绑定的检查点。

P2 业务入口在重开时先经过只读兼容准入；每个写阶段取得 `BEGIN IMMEDIATE` 后，在第一项业务 SQL 或文件写入前再次核对结构和身份/版本。这样，探针与获取写锁之间完成的并发升级仍会在写入前被拒绝。`checkpoint` 在预留输出目录之前核验源库，`restore` 在检查或冻结附件包之前核验恢复目标。`tick` 与 `due` 在账本事务内先通过同一结构基线，再查询历史尝试或读取检查点。升级不兼容会保留现有文件和账本，交给调用者处理，不自动做结构迁移。 [兼容性命令与结果](API.md#p2-可恢复导入) · [操作说明](docs/INTAKE.md#检查状态版本兼容性)

有限窗口入口 `due` 把显式投递对齐到计划时段，在同一事务内核对最近一次尝试、该时段的历史回执和本机时钟。到期时段经同一个提交函数核验并追加回执。漏跑的旧时段只返回即时状态。重启沿用原控制目录和窗口，返回当前失败凭据或该时段的最新尝试。 [有限窗口调度](docs/INTAKE.md#有限窗口检查点调度)

### P3 离线页文本与译文

~~~mermaid
flowchart LR
    source["选定 PDF、页文本和范围请求"] --> plan["核对原件与页内位置，冻结计划"]
    plan --> approve["调用者确认计划摘要"]
    manual["带段摘要的本机译文回传"] --> submit["核对范围、回传、额度及原件"]
    approve --> submit
    submit --> artifact["排他创建独立 JSON"]
    source --> verify["只读重建并比对字节"]
    manual --> verify
    artifact --> verify
~~~

P3 使用现有文件层读取显式的本机文件。页文本来源提供页面及解析器版本，操作者在请求中独立给出预期页数。产物记录请求范围、缺口、已定位文本和单独的译文。核验用适用的同一组本机证据重建字节。工作台的阅读状态继续由用户确认事件提供。 [公共命令](API.md#p3-文献页文本与译文) · [契约](docs/PAPER_TEXT.md)

仓库的 Windows 工程脚本从选定的 PDF 产生同一页文本格式，再交给安装后的 `paper-text` 和 `research-review`。PDFium 渲染、文本层读取及 Tesseract 英文 OCR 在独立工具环境中运行。调用者可以提供与 PDF 摘要绑定的版面清单，按页眉、左栏、右栏、页脚交付有可核对顺序的原生文本。dev21 增加可选的自动单栏/双栏判定：纯标准库模块 `src/rla/_paper_layout.py` 由脚本按固定仓库相对路径加载，不进入产品依赖；`--page-range` 可限制物理页范围。自动模式把逐页分类、整数基点区域、几何指标和按已交付文本重算的摘要写入诊断，stdout 继续遵循原页文本格式。两种版面路径都保留页级失败和截断状态。 [PDF 与 OCR 补验](docs/audits/2026-11-25-p3-pdf-ocr.md) · [显式双栏版面](CONTRIBUTING.md#p3-显式双栏版面) · [自动版面决策](docs/adr/0019-offline-auto-paper-layout.md)

### Zotero 插件结果

`plugin-result` 从调用者选定的本机快照和文件读取。译件核对以 zotero-pdf2zh 回执和实读文件为输入，保留来源声明与指纹。Jasminum 使用标准 Zotero 条目的前后快照交付差异，单条 CSL 投影可进入 P2。P3 继续用原文页段与计划核验逐段译文。 [接入契约](docs/ZOTERO_PLUGIN_RESULTS.md) · [ADR-0014](docs/adr/0014-zotero-plugin-results.md)

### P4 离线科研证据核对

~~~mermaid
flowchart LR
    article["选定 PDF 和 P3 页文本"] --> bind["核对实读输入摘要"]
    sources["选定快照和核对案卷"] --> bind
    bind --> claims["复查引文区间、关系和适用时间"]
    review["绑定案卷摘要的人工裁定"] --> claims
    claims --> report["stdout 报告与页覆盖"]
    report --> verify["重建并只读比对候选报告"]
~~~

单篇论文的作者顺序和关系来自案卷。适用日期、来源观察日期、原样引文与人工裁定可分别复查。催化实验与 DFT 计算字段独立于作者关系。命令沿用显式本机文件读取，通过 stdout 交付，便于复跑和核对。 [公共命令](API.md#p4-离线科研证据核对) · [证据关系与字段](docs/RESEARCH_REVIEW.md)

### P5 离线工作流观测

~~~mermaid
flowchart LR
    selected["操作者选定的一份 14 天 JSON 台账"] --> bounded["直属文件、UTF-8、大小与稳定性核验"]
    bounded --> contract["精确键集与日期、整数、来源规则"]
    contract --> coverage["覆盖、已知格与缺口汇总"]
    coverage --> evaluate["人工阈值的整数评估"]
    evaluate --> render["确定性报告 stdout"]
    render --> verify["可选：重建并逐字节核验候选"]
~~~

模块只读取调用者选定的台账和（核验时）一个候选报告。未知指标、漏日、未结算日不会按零填充。失败或已知超成本可在数据不完整时提示复核；时间和修正率只在完整数据与足够样本时比较。`within_limits` 和匹配回执只表达离线计算结果，不连到审批、调度或写入路径。 [命令与完整 v1 规则](API.md#p5-两周工作流观测)

### P5 跨存储恢复就绪检查

~~~mermaid
flowchart LR
    selected["显式选择的 P1、P2、检查点及可选证据"] --> admit["本机路径、实体与直属 JSON 准入"]
    admit --> p1["P1：单次 SQLite 只读观察"]
    p1 --> p2["P2：单次 SQLite 只读观察"]
    p2 --> checkpoint["检查点：完整恢复核验"]
    checkpoint --> optional["可选触发、保留和观测证据"]
    optional --> links["投影身份关系与阻塞"]
    links --> report["确定性报告 stdout"]
    report --> verify["可选：重建并逐字节核验候选"]
~~~

检查顺序明确，不提供跨组件事务快照；组件之间运行时可以发生状态变化。P1、P2 和触发器探针使用普通 SQLite `mode=ro` 连接，不使用 `immutable=1`。WAL 模式下 SQLite 引擎可能创建或保留 `-wal`/`-shm` 旁文件；该例外仅限 SQLite 旁文件，RLA 应用不写入或修复主库 `.sqlite3` 或其他应用文件，也不删除或清理旁文件。需要回滚但无法只读打开时返回固定失败分类。P1 探针不启动工作台、不启用 WAL 或补兼容列；P2 和触发器探针复用只读布局与绑定核验。报告只表达各组件当次观察、证据摘要和身份关系。`ready` 不等于恢复演练通过，也不构成恢复、清理、继续队列或写入授权。 [接口与阻塞码](API.md#p5-跨存储恢复就绪检查)

### 后续组件

~~~mermaid
flowchart LR
    sources["用户指定的文献来源、文件与笔记"]
    read["只读适配器"]
    contract["领域契约与来源追踪"]
    plan["计划与策略检查"]
    approve["用户对精确变更计划的确认"]
    gateway["RLA 自动写入网关"]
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

图中模块和连线描述从当前只读适配器及附件网关扩展到其他来源与目标的方向。各新系统需要自己的权限、身份、并发和恢复证据。

内部合成网关为固定对象保留 `r1` 并排他创建 `r2`。演练根分别保存目标、备份、恢复副本和状态。状态记录关联冻结计划、用户确认及租约，并与写入前保存的执行意图区分。 [ADR-0004](docs/adr/0004-synthetic-write-rehearsal.md)

## 组件边界与依赖方向

| 组件 | 当前状态 | 规划职责与边界 |
| --- | --- | --- |
| 控制界面与编排 | P1 隔离 Obsidian 界面、本地服务与固定 `drive-once` 桥接器 | 说明用户请求、精确计划、确认和执行状态；桥接器只消费获批单篇任务。 |
| 领域契约 | 合成清单 v1、离线导出出处、Zotero 实例与附件导入计划、单记录核对单、生成笔记、P2 导入候选、P3 页文本、P4 科研证据及 P5 工作流观测与跨存储恢复就绪报告 | 进一步定义手写笔记、任务及其他来源的校验规则。 |
| 产品只读适配器 | 离线 CSL JSON、Zotero Local API 和本机插件结果 | 按获准范围核验对象身份并保留字段出处。 |
| 写入网关 | 单附件副本导入、合成工作台生成批次及 P2 合成库逐项写入 | 核对批准、对象版本、租约和数据边界。 |
| 目标适配器 | RLA 新附件包、合成 Vault 生成目录和 P2 合成书目修订 | 其他目标只接受经网关批准的计划。 |
| 状态、审计和备份 | 附件包证据、隔离工作台状态库、P2 可移植检查点、只读核验、检查点触发账本及跨存储就绪观察 | 分别记录批准与执行状态，支持可检查的恢复和写后对账；联合报告不生成共享恢复点。 |
| 研究库与笔记集成 | Zotero 个人库限定读取及 Obsidian 合成 Vault | 正式 Vault 及其他应用接口按各自目标验证。 |

规划的依赖方向是：控制与编排依赖领域契约；读写适配器依赖稳定契约；目标写入只接受网关交付的精确计划。适配器不得自行解释批准或扩大写入范围。技术、模块目录及接口在 P0 后续工作中决定。

## 业务流与数据流

1. 用户指定输入和允许的范围；读取适配器只按批准的边界获取必要信息。
2. 规范化与来源追踪生成候选数据和差异计划，清楚显示目标对象、预期改动与现有版本。
3. 用户对该精确计划作出确认。Agent 的“开始/完成/失败”状态独立存储，不构成用户确认。
4. 写入前由网关再次检查确认、目标版本、租约、隔离路径与备份结果。
5. 网关调用唯一目标适配器路径，包括附件写入；写后读取结果并逐项对账。
6. RLA 生成内容与用户手写内容使用不同所有权边界。冲突时保留原内容并要求人工处理。

现有附件网关覆盖向新 RLA 目录新增副本的流程。附件去重、更多目标的事务边界和恢复保留期限仍待决。

P5 恢复就绪检查以操作者选定的目录和证据文件作为输入，依次观察 P1、P2、检查点及所选可选组件，再比较明确的身份绑定。JSON 中未选路径只作路径文本比较，绝不据此打开目标。报告和核验均只向 stdout 交付，不触发写入路径。

## 外部系统与安全约束

离线接入流程从单份 Zotero CSL JSON 导出开始，在 Vault 外生成报告并保留字段出处。实时接入通过显式范围确认 Zotero 条目身份和附件关联，实际文件另行核对。 [接入边界与字段归属](docs/adr/0005-offline-integration-intake.md) · [实时读取与附件数据流](#zotero-本机接入与附件导入)

Zotero 个人库读取和专用本机目录的附件副本导入均按已验收组合使用。Obsidian Vault、用户笔记编辑和 Zotero 写入各自有独立的授权、版本兼容、并发与恢复条件。 [验收与后续范围](docs/P0_PLAN.md#zotero-本机接入与附件导入)

原始 PDF、SI 和用户笔记必须保留；不直接操作 Zotero SQLite；不得静默切换到云服务或外发私人内容与凭据。未来任何写入需先完成隔离的备份与恢复演练、精确计划授权、版本/租约核验和写后对账。删除、覆盖、迁移、权限扩大、部署与高成本操作需要另行具体授权。

## 扩展方式与未决项

仅在某个真实模块形成独立职责、工具链或风险后，才添加其目录和局部指令。首次出现公共 API 时同步建立 API 文档、版本策略和测试。未来架构决策须在根 ADR 记录，并同步 README、变更记录及相关规格。

### 独立 Rust 桌面工作台演进方向

围绕“以 RLA 为独立主软件连接 Zotero、Obsidian 与 Notion”的产品定位，根目录已落地 `rust/` 无头 8-crate Workspace 核心（M1，`rla-domain` 至 `rla-cli`，无头测试 17/17 通过）、阶段一 `rust/apps/desktop`（M2，Tauri 2 + 显式 Typed IPC + 离线 `pdfjs-dist`）及直接基于同一无头核心（零 `crates/` 改动）构建的纯原生 `rust/apps/gpui-future`（`gpui-kit 1.0.0` + 纯 Rust `hayro 0.10.0` GPU 渲染与高亮，`cargo test` 2/2 与 `clippy -D warnings` 通过并产出零控制台黑框 `rla-gpui.exe`；GUI 窗口实机视觉交互待启动核验），后续按 M3 接入真实适配器。`rla-ai` 在依赖图中仅依赖 `rla-domain` 实现编译期防越权，写入经由前轻后重快照网关并支持一键撤销与多格式导出。现有 `src/rla/` 与 `obsidian/rla-workbench/` 原位保留，待 Rust 等价验收与迁移授权后再行收口。 [独立 Rust 工作台设计](docs/RUST_WORKBENCH_DESIGN.md) · [ADR-0021](docs/adr/0021-standalone-rust-workbench.md) · [Rust 工作区](rust/README.md) · [GPUI 原生端](rust/apps/gpui-future/README.md) · [Tauri 桌面端](rust/apps/desktop/README.md)

后续仍需决定真实来源的接入方式、领域模型、状态存储、支持平台、部署、CI、授权粒度、备份恢复策略及外部接口版本。 [环境决策](docs/ENVIRONMENT.md) · [项目规格](docs/PROJECT_SPEC.md) · [P0 计划](docs/P0_PLAN.md)
