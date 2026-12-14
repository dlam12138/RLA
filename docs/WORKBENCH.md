# P1 隔离文献工作台

工作台在 Obsidian 中浏览 24 篇合成文献，将阅读确认、任务和生成目录管理交给同机 RLA 服务。示例使用新建的隔离 Vault。请以工作区为单位保留任务数据库、生成批次、备份和恢复记录。 [阶段目标](IMPLEMENTATION_PLAN.md#p1-本地服务与可视化文献工作台) · [ADR-0010](adr/0010-isolated-workbench.md)

## 创建演练工作区

按离线构建说明取得本次开发 wheel 的运行解释器，从项目根初始化新的工作区。 [本地离线构建](../CONTRIBUTING.md#工程环境与构建)

~~~powershell
$rlaP1Root = Join-Path ([IO.Path]::GetTempPath()) ('rla-p1-' + [guid]::NewGuid().ToString('N'))
& $rlaRunPython -I -B -m rla workbench init-demo --workspace $rlaP1Root
if ($LASTEXITCODE -ne 0) { throw '合成工作区初始化失败' }
$rlaP1Plugin = Join-Path $rlaP1Root 'vault/.obsidian/plugins/rla-workbench'
New-Item -ItemType Directory -Path $rlaP1Plugin -ErrorAction Stop
Copy-Item -LiteralPath @(
    'obsidian/rla-workbench/manifest.json',
    'obsidian/rla-workbench/main.js',
    'obsidian/rla-workbench/styles.css'
) -Destination $rlaP1Plugin -ErrorAction Stop
~~~

用新生成的本机随机令牌连接服务。服务接受由 ASCII 字母、数字、`_` 和 `-` 组成的 32–512 个字符，其中至少有 8 个不同字符。可用下面的命令或本机密码管理器生成令牌。 [命令行接口](../API.md#p1-隔离文献工作台)

~~~powershell
& $rlaRunPython -I -B -c 'import secrets; print(secrets.token_urlsafe(32))'
~~~

在当前 PowerShell 中输入令牌并保持服务前台运行。动态端口由启动输出给出，重连时使用当前端口。

~~~powershell
$env:RLA_WORKBENCH_TOKEN = Read-Host '本次服务令牌' -MaskInput
& $rlaRunPython -I -B -m rla workbench serve --workspace $rlaP1Root --port 0
~~~

插件清单要求桌面 Obsidian 1.15.1 或更新版本。打开本次工作区的 `vault`，在该隔离 Vault 的社区插件设置里启用 RLA Workbench。通过功能区或命令面板打开工作台，填写服务端口及这次令牌。插件在内存中保留连接信息，应用或插件重启后重新连接。 [插件清单](../obsidian/rla-workbench/manifest.json) · [Obsidian 插件开发文档](https://docs.obsidian.md/Plugins/Getting%20started/Build%20a%20plugin)

## 启动兼容性

只有 `init-demo` 新建 `state/` 中的状态库并建表。`serve` 只重开该命令建立的工作区，先通过只读连接核对库内工作区身份、版本文本 `1` 以及 v1 必需的表和列。核对通过后才启用 WAL、补齐同版本旧列并开始重启对账。主库缺失、元数据表或版本缺失、必需表或列缺失（含以视图代替表）、未知版本、身份不符、库不可读或不是数据库文件时，命令输出固定 `workspace_error`，退出码为 `1`，stdout 为空，并且不执行重启对账、不刷新来源、不监听端口。

重开不执行建表。同版本兼容只允许 `idempotency` 的 `owner`、`task_id` 和 `attempt_id` 三列缺失，并在单个写事务中补齐。

只读连接读取已提交状态，包括尚在 `-wal` 日志中未并入主库的已提交数据。SQLite 可能为这次检查创建或保留 `-wal` 日志和 `-shm` 索引旁文件。RLA 不删除这些旁文件，保全现场时连同主库一起保留。拒绝路径只约束本次启动的应用写入、刷新和监听，不对 SQLite 自身的 WAL 文件行为作额外保证。 [命令行接口](../API.md#p1-隔离文献工作台) · [ADR-0010](adr/0010-isolated-workbench.md) · [SQLite WAL 只读数据库](https://www.sqlite.org/wal.html#read_only_databases)

## 浏览、确认阅读与刷新

- 工作台跟随 Obsidian 的外观。页头显示连接、来源状态和快照短码。展开 **连接信息** 可核对工作区标识、回环端口和标记文件。
- 在 **文献** 浏览论文、阅读进度、可读手写笔记和可用附件。分类成员可重叠。总览筛选只作用于总览列表，进入分类后显示完整成员，返回总览时恢复筛选。窄叶片将列表排成卡片，可直接从标题进入 Paper。
- 顶部 **菜单** 提供分类和任务操作。鼠标悬停在分组上可展开子菜单。使用键盘时，按上下方向键选择项目，按右方向键进入子菜单，按左方向键或 Esc 返回上一级。次要操作会在鼠标经过、控件获得焦点或滚动到附近时显示。
- Paper 顶部集中显示题名、作者、年份、分类和阅读状态。选择 **已读** 或 **精读** 后按提示确认。文件行显示原文、译文、补充材料和手写笔记的状态，可用文件从当前 Vault 打开。展开 **来源与出处** 可核对来源、快照和索引。后台刷新同一篇论文时保留展开状态，以及该区折叠控件和对应摘要复制按钮的焦点。
- 文献列表和 Paper 页显示相关任务状态。**任务中心** 的时间线列出任务类型、尝试、状态和最近活动。
- **刷新数据**读取服务内的快照与任务。**刷新来源**重新检查指定 CSL 文件和样本清单。来源暂时不可用时，界面显示最近一次成功的快照、时间及当前来源状态。

本机浏览器图集记录了默认深浅主题、窄叶片、Paper 和任务审批的实机界面。 [实拍图集](../.tools/rla-ui-20261129-theme-a/render-wpHa3T/index.html) · [主题改版验收](audits/2026-11-29-p1-workbench-theme.md)

## 审批、发布与人工交接

在任务中心新建生成发布任务。预览显示活动批次与拟发布内容、来源版本、逐文件前后摘要、差异和恢复位置。展开文件查看差异，较长时可继续展开服务返回的全文。文件和冲突较多时可分批显示后续项目。点按摘要短码复制完整值，也可展开原始数据核对计划。同一份计划后台刷新时会保留已加载页和展开状态。键盘焦点留在可以对应到同一计划的折叠控件或摘要复制按钮上。总览和任务中心的冲突证据相同时，刷新也会保留各自的冲突审阅进度。批准确认窗口显示实际目标目录、文件数和完整计划摘要。检查并批准后，再执行同一计划。

首批核对空基线和计划证据。已有活动批次时，先备份其生成页与清单，在独立恢复目录中逐项核验，再排他创建新批次。新批次通过读回对账后登记为活动版本。工作台在发布成功后读取活动批次，供下一次创建任务时核对基线。回执中断时，可用 **查询回执** 对账。工作台确认同一次发布成功后，读取当前批次。若批次未能核对，工作台保留成功回执并提示 **活动批次待核对**。可用 **只读刷新批次** 再读快照。重连时如已确认发布成功、当前批次尚未读回，连接页会按最近读取的 Vault 标记显示对应工作区的成功回执。

当前 Obsidian 会话中，工作台为每个工作区保留最近一次确认成功的发布回执，退出应用或重新加载插件后清空。重连、后台刷新与 **刷新任务** 先依据服务返回的任务核对待处理回执，再在 500 项上限内保留最近确认的成功任务。批次核对完成后提示消失，切回原工作区可继续查看该工作区的回执。

成功任务提供 **打开生成总览**。当前 Vault 已索引页面的 SHA-256 与计划记录一致时，工作台打开该页，再由用户点按其中的论文内链。服务重启后对账成功的任务也可使用此入口。恢复副本供检查和获准的恢复操作使用。涉及删除、覆盖或移动的恢复需要针对相应计划另行批准。遇到来源或目标变化，重新预览当前状态。取消回执记录已观测的文件和状态。

本机流程图集覆盖查看论文与附件、批准和执行确认、已发布的生成总览，以及回执核对、服务重启恢复和审计交接。 [流程图集](../.tools/rla-workbench-20261130-readiness/render-hPIWcH/index.html) · [流程验收](audits/2026-11-30-p1-workbench-workflow.md)

Paper 审计任务批准并开始后会提供人工交接。展开交接输入，依照 `required_artifact` 和冻结书目准备一份 UTF-8 JSON，保存到当前尝试的工作区相对路径。可用 `Get-FileHash -Algorithm SHA256 -LiteralPath <产物路径>` 计算实际文件摘要。在任务页提交摘要，插件同时附上已显示的任务标识、尝试标识和输入摘要。服务独立读取文件并核对摘要和冻结输入中的对应字段。具体 ACP 运行环境需单独选定和验收。 [ACP v1 规范](https://agentclientprotocol.com/protocol/v1/session-setup)

需要本机固定 worker 执行时，选择 **新建自动审计任务**。自动模式写入精确请求 `{ "kind": "paper_audit", "paper_id": "p01", "executor": "synthetic-stdio-v1" }`（将示例论文 ID 换成当前选中项）。随后仍需预览完整计划并批准其摘要；计划绑定执行器、`create-exclusive-v1` 结果策略和规范产物摘要。重新预览或重试会生成新尝试并清除旧批准，必须再次审阅和批准。

批准并开始后，服务为当前尝试建立最长 300 秒的租约。自动交接会显示固定产物路径及租约截止时间；重放交接不会延长租约。保持服务和插件连接后，在任务区复制 **受限本机 worker 命令**。在另一个 PowerShell 窗口输入同一服务令牌并执行复制的命令：

~~~powershell
$env:RLA_WORKBENCH_TOKEN = Read-Host '本次服务令牌' -MaskInput
~~~

命令只带端口和已批准绑定，不含令牌、路径或任意命令。`drive-once` 只连 `127.0.0.1`，核对最新任务、冻结输入、批准计划和快照摘要，再启动包内固定 worker。worker 通过一帧有界 JSON-RPC stdio 请求接收所选单篇论文，不接收整库快照、预期产物摘要、目标路径或凭据。Windows worker 受单进程 Job 限制；服务取消、尝试变化、租约到期、失联或 worker 超时会终止进程。

worker 只返回规范产物摘要。服务在同一写事务中重新核对批准、来源、执行意图和租约，独立重建产物，并通过排他创建和稳定读回写入 `results/<task>/<attempt>/paper-audit.json`。即使文件已存在且内容相同，也不会覆盖；写入与终态提交之间发生中断时保留文件并将任务置为 `needs_review`。自动任务拒绝人工四字段结果；人工任务继续使用原四字段结果。重试自动任务时会重新预览并批准新尝试。

写入响应中断时，关闭确认窗口并恢复工作区连接。在 **待核对操作** 中选 **查询回执**，读取当前快照和任务记录。新建任务的同类记录可能来自另一个客户端，只会显示为候选线索。需要确切回执时，选 **使用原键重放**，检查原请求内容后确认 **重放原请求**。服务已处理的请求会返回原回执。插件在同一次 Obsidian 会话中重连同一工作区时保留该请求，退出应用或重新加载插件会清空内存中的请求键。 [回环接口](#回环-json-接口)

## 导入合成书目

使用本次开发 wheel，从已初始化的 P1 样本工作区取得分类，为导入创建一个独立 P2 根。

~~~powershell
$rlaP2Root = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-' + [guid]::NewGuid().ToString('N'))
& $rlaRunPython -I -B -m rla intake init --root $rlaP2Root --catalog-workspace $rlaP1Root
if ($LASTEXITCODE -ne 0) { throw '合成导入库初始化失败' }
~~~

将明确选定的 PDF 和可选 CSL JSON 放入该库的 `Inbox`。启动前生成并在本机保留本次令牌，使用同一令牌启动服务和连接工作台。连接端口由启动输出给出。 [合成输入准备](INTAKE.md#准备合成库) · [生成令牌](#创建演练工作区)

~~~powershell
$env:RLA_WORKBENCH_TOKEN = Read-Host '本次服务令牌' -MaskInput
& $rlaRunPython -I -B -m rla workbench serve --workspace $rlaP1Root --intake-root $rlaP2Root --port 0
~~~

1. 连接工作台后打开 **导入**，选择 Inbox PDF 或填写离线 DOI。选用 CSL JSON 时同时指定该文件中从 0 开始的记录序号。取消选用 CSL 时会清空该序号。
2. 生成候选，查看来源摘要、书目字段、重复线索和待复核项。选定分类后冻结新建计划，核对目标库、目标文件、备份路径、书目字段、修订和完整计划摘要。缺少有效的目标或备份路径，或计划内容无法完整呈现时，批准、执行和对账入口均不可用。
3. 在各自的确认窗口批准和执行。批准先记录计划摘要。执行完成后，核对回执里的书目和修订。此流程创建书目，PDF 作为来源证据。关联原文或 SI 使用各自的附件计划。
4. 执行回执中断时，选择 **查询原键**，核对原请求与计划的状态。已提交效果待核验时，可以再次查询原键复查。服务允许同键重试时，工作台会显示独立确认入口。服务要求对账时，查看同一计划的记录文件和活动修订，单独确认 **对账执行状态**。重连只读取状态。退出 Obsidian 或重载插件会清空该次会话在内存中保留的请求键，已保存的计划和回执仍在导入库中。

[接口与请求约束](../API.md#工作台导入接口) · [附件关联与恢复](INTAKE.md#预览并逐项执行) · [Windows 验收](audits/2026-12-01-p2-workbench-intake.md) · [本机浏览器图集](../.tools/rla-workbench-intake-20261201/render-6ARG3Q/index.html)

### 更新书目与关联附件

连接支持这两个操作的服务后，在 **导入** 中选择已有书目。可按页查找记录，核对标题、记录 ID、分类和当前修订。选中记录的修订和 SHA-256 随请求校验。如果记录在审阅期间更新，刷新列表并核对新修订后重新冻结计划。

1. **更新书目。** 为同一文献生成候选，核对重复线索和取用的来源。复扫的当前线索有独立入口，更新计划继续绑定准入时保存的候选摘要。选中原记录可用候选补全或修订字段，缺失字段和未改选的分类继续沿用当前记录。冻结后审阅字段前后值、证据摘要、目标修订和备份路径。
2. **关联附件。** 为选中记录明确选择一份 Inbox 文件及其角色。原文使用 PDF，补充材料可选择普通文件。计划显示源文件名称、大小和摘要、附件包路径与子计划摘要。原文与补充材料各有自己的计划，每次执行后都以当前修订为下一项的基线。
3. **批准与执行。** 分开核对两个确认窗口的完整计划摘要。完成后查阅新修订和文件回执。附件关联的副本 SHA-256 可从执行回执或刷新后的计划详情复查。重复关联同一文件内容与角色、或更新内容相同时，界面提供只读的无变更计划详情。回执未到达时沿用上节的原键查询和单独对账。

接续命令行候选时，在工作台明确选中同一份 Inbox 输入或离线 DOI 并生成候选。工作台核对持久来源和证据后准入，随后从当前记录冻结新计划。 [候选准入契约](../API.md#工作台导入接口)

Inbox 原件由操作者保管。附件关联在独立 P2 合成库的 RLA 附件包内排他创建副本。 [导入网关与恢复](INTAKE.md#预览并逐项执行) · [调用契约](../API.md#工作台导入接口)

## 工作区布局

| 路径 | 所有者及用途 |
| --- | --- |
| `source.csl.json`、`catalog.json` | 合成源和显式选取清单 |
| `vault/Handwritten/`、`vault/Assets/` | 手写笔记样本与已存在的附件样本 |
| `vault/Generated/` | RLA 单一生成者交付的版本化目录 |
| `state/` | RLA 快照、任务状态与有序事件 |
| `backups/`、`restores/` | 写入前证据与独立恢复副本 |
| `results/` | 人工或自动审计按尝试排他的产物位置 |

工作区和 Vault 各保存一份 `RLA-Workbench.json`。两者记录同一工作区身份。对于服务端输出的 Vault 相对路径，`Generated/`、`Handwritten/` 和 `Assets/` 是插件的导航范围。发布恢复位置和任务效果用工作区相对路径表示。 [架构](../ARCHITECTURE.md#p1-隔离文献工作台)

## 回环 JSON 接口

所有请求使用 `Host: 127.0.0.1:<port>` 和 `Authorization: Bearer <token>`。服务接收可信同机桌面客户端的请求，拒绝带 `Origin` 的请求。POST 使用 `Content-Type: application/json`、明确的字节长度和 `Idempotency-Key`，JSON 请求体上限为 64 KiB。同一次操作重试使用相同的键、路径和请求字节。失败响应以 `error` 字段提供诊断。

| 方法和路径 | 请求与结果 |
| --- | --- |
| `GET /v1/snapshot` | 查询工作区身份、最近成功快照、刷新尝试时间、来源状态、当前阅读状态、活动批次和生成目录冲突。 |
| `POST /v1/refresh` | 请求为 `{}`。读取指定合成源并返回同一快照接口。 |
| `POST /v1/reading-events` | 请求含 `paper_id`、`status`，状态为 `read` 或 `deep_read`。 |
| `GET /v1/tasks`、`GET /v1/tasks/{id}` | 查询任务列表或单任务，包含输入摘要、执行尝试、计划、批准、事件和已发生的效果。人工审计交接就绪后，`handoff.input` 提供完整冻结输入。 |
| `POST /v1/tasks` | 请求含 `kind`，为 `publish` 或 `paper_audit`。后者要求 `paper_id`；可选 `executor="synthetic-stdio-v1"` 只为自动审计选择固定 worker。省略时沿用人工模式。 |
| `POST /v1/tasks/{id}/preview` | 请求为 `{}`。冻结当前发布计划，返回变更、冲突和恢复位置。 |
| `POST /v1/tasks/{id}/approve`、`POST /v1/tasks/{id}/run` | 请求含 `plan_sha256`。前者记录同一冻结计划的批准，后者复核批准后执行。 |
| `POST /v1/tasks/{id}/retry`、`POST /v1/tasks/{id}/cancel` | 请求为 `{}`。重试开启新尝试，取消返回实际效果。 |
| `POST /v1/tasks/{id}/handoff` | 请求为 `{}`。提供 Paper 审计的冻结输入和预留产物路径。 |
| `POST /v1/tasks/{id}/result` | 人工任务使用兼容的 `task_id`、`attempt_id`、`input_sha256`、`artifact_sha256` 四字段。自动任务只接受绑定 `workspace_id`、计划摘要和 `bridge-success-v1` 摘要或固定错误码的结果。服务按已批准计划选择模式，并独立核验和写入。 |

## P5 跨存储只读探针

`recovery-readiness` 可把此工作台目录作为 `--workbench`，只读投影经过核对的 P1 UUID、版本、必需表结构摘要和 `idempotency` 兼容列缺口。探针不会调用 `serve` 的状态准备流程，不启动服务、启用 WAL 或补列；已有 SQLite 旁文件按其状态只读核验。旧状态缺少兼容列时，组件状态为 `attention_required`，不会自动迁移。完整组件顺序和报告语义见[跨存储恢复就绪手册](RECOVERY_READINESS.md) · [API](../API.md#p5-跨存储恢复就绪检查)。

快照的 `source_status` 为 `fresh`、`stale` 或 `unavailable`。`fresh` 表示上次刷新读到可用源，样本中仍可存在缺件。`stale` 保留此前成功的快照及 `refreshed_at`。`unavailable` 表示暂时没有可用快照。`snapshot.version` 绑定当次书目投影与文件观察。论文以 ID 计一次，分类以成员列表统计。书目、笔记和附件分别保留声明和观察证据。
