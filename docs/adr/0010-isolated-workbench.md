# ADR-0010 隔离文献工作台

## 状态

P1 首轮采用此设计，适用于 RLA 初始化的隔离合成工作区。发布和读取范围以启动时明确选择的工作区为界。 [实施计划](../IMPLEMENTATION_PLAN.md#p1-本地服务与可视化文献工作台)

## 背景

P0 已验证 CSL 字段观察、原始导出摘要与索引、Vault 外派生笔记，以及隔离目录中的版本确认和恢复。P1 需要同时浏览多篇记录，并让用户在同一界面看到书目来源、手写笔记、一项任务的执行状态和另行记录的批准。现有 CLI 文件层使用进程工作目录，服务的文件操作采用受限绝对路径。 [ADR-0004](0004-synthetic-write-rehearsal.md) · [ADR-0008](0008-offline-record-review.md) · [ADR-0009](0009-generated-note-verification.md)

## 决定

- 初始化新根时生成固定的 24 篇合成样本、独立 CSL 快照、选取清单和隔离 Vault。书目复用 P0 的 CSL 字段观察。附件与笔记路径由样本清单声明，可用性和字节摘要来自当次本地读取。工作区身份由启动端与 Vault 标记共同校验。
- 本地服务显式绑定 IPv4 回环，只接受带令牌的版本化 JSON 接口。RLA 自有 SQLite 保存最近成功快照、阅读确认、任务输入、事件、批准、执行意图与活动批次。用户确认阅读与任务执行的记录分别查询。
- 状态库只由初始化命令排他新建并建表。服务重开已有工作区时先通过普通只读连接核对标记身份、库内版本文本 `1` 以及 v1 必需的表和列，再启用 WAL 和应用写入。缺失、未知版本、身份不符、必需表或列缺失（含以视图代替表）或不可读的库在监听和重启对账前拒绝。重开不执行建表。同版本旧列补齐只覆盖 `idempotency` 的 `owner`、`task_id` 和 `attempt_id`，并在单个写事务中完成。
- Obsidian 桌面插件通过回环 API 浏览快照、打开 Vault 内已有文件并发出用户动作。采用 Node HTTP 直接请求，凭据存于插件内存。插件工件随仓库交付，Python 服务随开发 wheel 交付。
- 生成器经固定生成目录发布新批次。冻结计划绑定来源版本、写前摘要、拟写字节和恢复方案。批准绑定计划 SHA-256。执行核验目录租约与当前版本。首批使用空基线，有前批时备份活动批次的生成页与清单，并在独立位置恢复和复核其字节。随后排他创建新批次，经读回与清单对账后记录活动版本。发现外部编辑时展示实读与基线差异并保留现场。恢复副本供复核及后续获准的恢复操作使用。
- 人工交接绑定任务、尝试和输入摘要。结果文件在该次尝试的隔离位置独立核验。具体 ACP 运行端须先验证协议、文件与工具权限、隔离方式及回传证据，再接入任务中心。
- 自动论文审计仅在调用者明确选择 `synthetic-stdio-v1` 时启用。它沿用相同冻结输入和批准流程，使用受限 `drive-once` 桥接固定包内 worker；计划还绑定结果策略及产物摘要。服务以现有 `leases` 表锁定尝试，并在 `/result` 的 `BEGIN IMMEDIATE` 事务中独立重建、排他创建和读回核验产物。人工四字段结果接口保留原样，服务按批准计划拒绝跨模式提交。worker 仅接收所选单篇元数据和五字段绑定，执行器不能由用户提供路径或命令。见 [ADR-0018](0018-restricted-workbench-bridge.md)。

## 取舍与后续条件

标准库实现适用于可信本机低频客户端。SQLite 在一个工作区内持久化流程，批次清单与执行意图用于文件和数据库之间的重启对账。新的生成批次以及备份和恢复件消耗本机空间，保留期限待后续决定。正式 Vault 发布及实际同步提供方各有目标、权限、并发和恢复门禁。

自动审计把文件系统与 SQLite 的提交窗口作为可见恢复状态：结果路径若在最终提交前已出现，启动对账及后续结果、取消和重试会保留该文件并标记 `needs_review`，不依据字节相同自动认领。此流程复用 P1 v1 六表，不增加或迁移 SQLite 表结构。

启动检查使用普通只读连接和紧凑静态映射，读取已提交状态并核对必需表及列，不执行全库校验或迁移。读取范围包括尚在 `-wal` 日志中未并入主库的已提交数据。检查不使用 `immutable` 参数。SQLite 可能为本次检查创建或保留 `-wal` 日志和 `-shm` 索引旁文件。RLA 不删除这些旁文件，保全现场时连同主库一起保留。上述范围只约束本次启动检查，不对 WAL 的其他行为作保证。 [SQLite WAL 只读数据库](https://www.sqlite.org/wal.html#read_only_databases) · [验收与用法](../WORKBENCH.md) · [后续验收条件](../P0_PLAN.md#剩余依赖与验收条件)

2026-11-23 核对官方资料。Obsidian 的开发流程要求在独立 Vault 中验证插件。Python 标准库 HTTP 服务器只提供基本安全检查。ACP v1 协商协议能力，运行进程的文件和命令权限由具体隔离环境落实。 [Obsidian 插件开发](https://docs.obsidian.md/Plugins/Getting%20started/Build%20a%20plugin) · [Python http.server](https://docs.python.org/3.14/library/http.server.html) · [Python sqlite3](https://docs.python.org/3.14/library/sqlite3.html) · [ACP 会话建立](https://agentclientprotocol.com/protocol/v1/session-setup) · [ACP 传输](https://agentclientprotocol.com/protocol/v1/transports)
