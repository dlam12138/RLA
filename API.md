# 核对命令行接口

使用已安装开发 wheel 的 CPython 3.14.10。入口提供合成清单核对、离线 CSL JSON 核对、Zotero 本机条目核对和附件导入、单记录离线核对、P1 隔离文献工作台、P2 可恢复导入及多代检查点保留核对、P3 页文本与译文核验、P4 科研证据核对、Zotero 插件结果接入及 P5 两周工作流观测和跨存储恢复就绪检查。 [构建和测试](CONTRIBUTING.md#工程环境与构建) · [合成契约](docs/CONTRACT.md) · [CSL 契约](docs/CSL_INTAKE.md) · [Zotero 和附件](docs/ZOTERO_LOCAL.md)

## 调用

~~~text
python -m rla --root ROOT --input INPUT [--format json|markdown] [--output OUTPUT]
~~~

| 参数 | 含义 |
| --- | --- |
| `--root` | 必填。专用于本次合成核对的可信本地绝对目录。 |
| `--input` | 必填。该目录直属普通文件的文件名。清单上限为 1 MiB、10,000 条记录。 |
| `--format` | 默认 `json`，可选 `markdown`。一次调用输出一种视图。 |
| `--output` | 可选。该目录直属新文件的文件名。省略时写入 stdout。 |
| `--help` | 显示用法。 |

将契约中的合成清单保存为 `E:\synthetic\manifest.json`。运行本地离线验收入口，将成功输出中的 `run_python:` 路径赋给 `$rlaRunPython`，再运行下面的命令。示例中的 `report.md` 应是新文件。 [本地离线验收入口](CONTRIBUTING.md#工程环境与构建)

~~~powershell
& $rlaRunPython -I -B -m rla --root 'E:\synthetic' --input manifest.json
& $rlaRunPython -I -B -m rla --root 'E:\synthetic' --input manifest.json --format markdown --output report.md
~~~

## 结果与退出码

| 退出码 | 结果 |
| --- | --- |
| `0` | 已交付 `complete` 结果，全部记录均已核对。发现项可包含确定的缺失和未知。 |
| `1` | 已交付 `partial` 结果，部分无效记录被跳过。 |
| `2` | 命令行用法错误，包括根目录不可用或文件名违反参数约束。stderr 可写时报告 `usage_error`。 |
| `3` | 已交付 `error` 结果，包含清单级错误或全部记录无效的诊断。 |
| `4` | 输出无法交付。stderr 可写时报告 `output_error`。已创建目标的写入或关闭失败时，另提示 `partial_output_possible`。 |

调用者应读取退出码并结合相应视图处理。`--help` 成功时返回 `0`。帮助和报告使用 UTF-8、无 BOM 和 LF 换行。文件输出采用排他创建，若交付失败则以退出码 `4` 为准。检查可能部分写入的文件后，重试时选择新的文件名。

## 文件与数据边界

`--root` 使用普通盘符路径。CLI 检查本地盘、目录链和所打开输入的身份；输入限直属单硬链接普通文件。文件名采用普通 Windows 单级名称。路径分隔符、设备名、数据流及保留名称不属于支持范围，目录和输入不得是链接或可见重解析点。

合成清单中的附件状态和额外字段仅作为数据。结果使用经校验的清单标识、记录索引及固定诊断。调用者负责提供可信目录。针对恶意进程并发替换目录的防护留待单独设计。包内 Python 函数和模块属于实现细节。 [架构与数据流](ARCHITECTURE.md#工程环境与首验边界)

## 离线 CSL JSON 核对

~~~text
python -m rla csl-report --root ROOT --input EXPORT --output REPORT
~~~

三个参数均为必填。根目录由调用者选定，位于 Vault 外。导出和报告使用该目录的直属文件名，遵循上述文件边界。单次接收一个 UTF-8 JSON 数组，上限为 1 MiB 和 1,000 条。输出是一份新建的 Markdown 文件，包含源字节 SHA-256、记录位置、字段观察和重复线索。 [字段、报告与固定诊断](docs/CSL_INTAKE.md)

退出码 `0` 表示报告交付成功，`2` 表示参数或目录错误，`3` 表示输入不可读或不符合导出契约，`4` 表示无法交付报告。正常报告调用的 stdout 为空。使用 `python -m rla csl-report --help` 查看用法。

## Zotero 本机库与附件导入

~~~text
python -m rla zotero probe [--port PORT]
python -m rla zotero inspect --server-id ID --item KEY [--attachment KEY] [--port PORT]
python -m rla zotero plan --server-id ID --item KEY --attachment KEY --source FILE --output-root ROOT --name NAME --role pdf|si [--port PORT]
python -m rla zotero import --server-id ID --item KEY --attachment KEY --source FILE --output-root ROOT --name NAME --role pdf|si --approve SHA256 [--port PORT]
python -m rla zotero verify --output-root ROOT --name NAME
~~~

入口仅连接 IPv4 回环上的 Zotero 10 Local API，限定到个人库的指定键。`plan` 校验附属关系、本机文件和新目标并输出精确计划。`import` 接收经审阅的计划摘要并新增附件包。`verify` 只读取目标包和本机证据，可在关闭 Zotero 后运行。用法、路径约束和输出契约见 [Zotero 本机接入与附件导入](docs/ZOTERO_LOCAL.md)。

## 离线文献核对单

~~~text
python -m rla review-record --root ROOT --input EXPORT --input-sha256 HASH --record INDEX
    [--package-root ROOT --package NAME [--package NAME]]
    [--view review|note] (--output NAME | --check NAME)
~~~

用原始导出 SHA-256 和零基索引选定一条 CSL 记录，可附上一至两份原位通过核验的附件包。调用者声明 CSL 与附件包的对应，输出记录各自出处。`review` 保留默认核对单格式，`note` 提供书目优先的生成笔记。两种视图都可在同一可信本机目录排他创建，或只读比较已有文件与重建的期望字节。

退出码 `0` 表示交付或匹配成功。生成的 stdout 为空，匹配时输出 `match` 和换行。`2` 表示用法错误，`3` 表示选定证据或候选核验失败，`4` 表示输出失败。 [使用步骤与结果契约](docs/RECORD_REVIEW.md)

## P1 隔离文献工作台

~~~text
python -m rla workbench init-demo --workspace ROOT
python -m rla workbench serve --workspace ROOT [--port PORT] [--intake-root P2]
python -m rla workbench drive-once --port PORT --workspace-id W --task-id T --attempt-id A
    --input-sha256 I --plan-sha256 P --executor synthetic-stdio-v1 [--timeout-ms MS]
~~~

`init-demo` 排他创建含 24 篇合成文献的工作区，也是唯一新建状态库的命令。`serve` 只重开该命令建立的状态库，从环境读取 `RLA_WORKBENCH_TOKEN`，仅绑定 `127.0.0.1`。默认端口为 `18765`，`--port 0` 由系统分配。启动行的 JSON 包含 `host`、`port` 和 `workspace_id`。Obsidian 插件读入同一工作区的 Vault 标记后建立连接。 [工作台用法与接口](docs/WORKBENCH.md)

`serve` 在启用 WAL、执行应用 DDL 或 DML、重启对账、刷新来源和监听之前，通过只读连接核对标记身份、库内版本文本 `1` 以及 v1 必需的表和列。主库缺失、元数据表或版本缺失、必需表或列缺失（含以视图代替表）、未知版本、身份不符及不可读或非数据库文件均以固定 `workspace_error` 拒绝。重开不执行建表，只对缺失的 `idempotency` 兼容列 `owner`、`task_id` 和 `attempt_id` 在单个写事务中补列。只读连接读取已提交状态，包括尚在 `-wal` 日志中未并入主库的已提交数据。SQLite 可能为这次检查创建或保留 `-wal` 日志和 `-shm` 索引旁文件，RLA 不删除它们，保全现场时连同主库一起保留。上述拒绝只约束本次启动的应用写入、刷新和监听。 [SQLite WAL 只读数据库](https://www.sqlite.org/wal.html#read_only_databases)

### `drive-once` 固定 worker

自动审计必须由任务创建请求显式选 `executor="synthetic-stdio-v1"`，经预览和人工批准后再开始。`drive-once` 不创建、预览、批准、开始、重试或取消任务；它只执行当前传入绑定的已批准等待任务。

| 选项 | 约束 |
| --- | --- |
| `--port` | 十进制整数，1–65535。 |
| `--workspace-id`、`--task-id`、`--attempt-id` | 各为 32 位小写十六进制。 |
| `--input-sha256`、`--plan-sha256` | 各为 64 位小写十六进制。 |
| `--executor` | 唯一允许值 `synthetic-stdio-v1`。 |
| `--timeout-ms` | 1000–30000，默认 10000。 |

每个选项最多出现一次，不支持缩写。令牌只从 `RLA_WORKBENCH_TOKEN` 读取；连接固定为 IPv4 `127.0.0.1`，请求使用精确 Host 和 Bearer，不跟随重定向、不读取代理配置。接口没有工作区路径、URL、可执行路径或任意命令参数。插件可复制绑定当前已批准尝试的命令。

桥接器重放交接后另行 GET 当前任务，校验工作区、任务、尝试、输入、批准计划、快照和产物路径，再将五字段绑定与所选单篇论文序列化为一个规范 JSON-RPC stdio 帧。固定 worker 只返回规范产物 SHA-256。服务端按批准模式在 `BEGIN IMMEDIATE` 内再次核验计划、执行意图、来源及租约，从冻结输入重建产物，排他创建 `results/<task>/<attempt>/paper-audit.json` 并稳定读回。自动模式拒绝原四字段人工结果；人工模式仍按原四字段处理。SQLite 表结构不变。

worker 请求上限 64 KiB、stdout/stderr 各 4 KiB、HTTP 响应 4 MiB、HTTP POST 64 KiB。worker 全程受单调时钟时限和服务状态轮询监督，Windows 使用关闭即终止的单进程 Job。回执精确含 `kind`、`executor`、五字段绑定、`status`、`artifact_path`、`artifact_sha256`、`error` 共 11 键。只有 `succeeded` 且绑定、摘要、效果一致时才以规范 JSON + LF 写 stdout。

| 退出码 | 行为 |
| --- | --- |
| `0` | 输出已核验的成功回执。 |
| `1` | 连接、服务、状态、worker、文件或结果不确定；stdout 为空，stderr 为固定单行诊断。 |
| `2` | 参数或令牌错误；先校验参数，再检查令牌，均发生在连接前。 |
| `4` | 回执或 `--help` 无法写入 stdout，stderr 为 `output_error`。 |

固定诊断覆盖 `service_unavailable`、`service_denied`、`invalid_response`，绑定不符，`task_cancelled`、`lease_expired`、`invalid_state`，worker 启动、超时、输出、执行、协议、绑定和摘要错误，`artifact_conflict`、`artifact_unverified` 及 `outcome_unknown`。错误响应不带任意 worker 文本或文件路径。服务取消、尝试变化或租约失效优先于并发 worker 故障。结果 POST 回执不确定时，桥接器先 GET 对账，再以原幂等键和完全相同请求字节最多重投一次；仍无法确定时报告 `outcome_unknown`。

写入文件后、SQLite 终态提交前中断会保留文件并标记 `needs_review`。不能仅凭现有文件字节相同就认领。完整操作与隔离边界见 [P1 工作台手册](docs/WORKBENCH.md#审批发布与人工交接) · [ADR-0018](docs/adr/0018-restricted-workbench-bridge.md)。

`init-demo` 和 `serve` 的退出码 `0` 表示初始化成功或服务正常停止，`1` 表示工作区或服务启动失败，`2` 表示参数或令牌错误，`4` 表示命令输出失败。命令行诊断使用固定错误代码。启动拒绝时 stdout 为空。 [回环 JSON 接口](docs/WORKBENCH.md#回环-json-接口)

### 工作台导入接口

`--intake-root` 接受已从当前 P1 样本工作区初始化的独立 P2 合成库。服务启动时固定两库身份。接口沿用认证回环、64 KiB JSON 请求上限和 POST 的 `Idempotency-Key`。未绑定时 `GET /v1/intake` 返回 404。成功响应含 `workspace_id` 和 `intake_id`。除绑定查询外，下列路径以 `/v1/intake/{intake_id}` 开头。POST 请求体含 `workspace_id`。

| 方法和路径 | 请求与结果 |
| --- | --- |
| `GET /v1/intake` | 查询双库身份、分类、暂停和恢复状态。`plan_operations` 列出可用计划类型。缺少此字段的旧服务支持新建。 |
| `GET /inputs` | 列出 Inbox 直属普通文件的 `pdf_names`、`csl_names` 与 `attachment_names`，超出显示上限时返回 `truncated`。 |
| `GET /records`、`GET /records/after/{record_id}` | 按记录 ID 升序读取活动书目，每页至多 100 条。`records` 每行含 `record_id`、`revision`、`record_sha256`、`title`、`doi`、`version`、`category` 与 `attachment_count`。`next_after` 为本页最后一条记录的 ID，下一页从该 ID 之后开始，末页为 `null`。 |
| `GET /records/{record_id}` | 核对一条记录的当前修订，附完整书目字段及附件关系。 |
| `POST /scan` | `pdf_name` 与 `doi` 二选一。`csl_name` 与从 0 开始的 `index` 成对出现。可提供 `version`、`edition`、`category_hints`。结果含字段、出处、差异、重复与分类线索、`can_freeze` 与 `blocking_reasons`。`can_update` 和 `update_blocking_reasons` 说明候选是否可用于更新。已准入且可更新的候选含 `candidate_evidence_sha256`。 |
| `POST /plans`，`operation: "create"` | 提供 `candidate_id` 和 `category`，冻结新建书目计划。 |
| `POST /plans`，`operation: "update"` | 提供 `record_id`、`expected_revision`、`expected_record_sha256`、`candidate_id`、`candidate_evidence_sha256` 和 `category`。`category: null` 保留当前分类。 |
| `POST /plans`，`operation: "link-attachment"` | 提供 `record_id`、`expected_revision`、`expected_record_sha256`、`file_name` 和 `role`。角色为 `pdf` 或 `si`，原文角色使用 `.pdf` 文件名。 |
| `GET /plans`、`GET /plans/{plan_id}` | 读取绑定库的计划列表或详情，分别提供冻结、批准及执行状态。 |
| `POST /plans/{plan_id}/approve`、`POST /plans/{plan_id}/apply` | 各自提交 `plan_sha256`，分别记录批准和执行。执行使用该请求的原键，回执记录结果与目标修订。 |
| `GET /requests/{key}` | 按原键查看 `request_status` 与已记录的操作和结果。仍在处理时可返回 `recovery_action` 与 `plan_status`。 |
| `POST /plans/{plan_id}/reconcile` | 提交 `plan_sha256`，调用 P2 对账。恢复时可能补写修订。 |

三个冻结入口返回完整计划摘要、目标记录、修订和字段变更。`target` 与 `backup` 是绑定库内的相对路径。已有记录计划附 `fields_before`、`category_before`、`record_sha256_before`。更新附候选证据摘要及来源。附件计划附 `attachment`，含角色、文件名、字节数、源 SHA-256、`package_path` 和子计划 `plan_sha256`。冻结回执的 `operation` 分别为 `plan.create`、`plan.update` 和 `plan.link-attachment`，计划自身的 `operation` 省略 `plan.` 前缀。

已有记录的 `expected_revision` 为正整数，`expected_record_sha256` 为 64 位小写十六进制。计划冻结时核对所选活动记录和实际文件，目标已推进或变更返回 `409 target_changed`。新建与更新使用导入接口准入的持久候选。复扫时准入摘要仍绑定已保存的候选证据，`review_projection` 提供本次的状态、重复与分类线索、复核理由和阻断原因。更新允许选中相同身份的记录，仍检查与其他记录的冲突。重复关联相同角色和内容，或更新没有字段变更，返回 `changed: false` 和 `no_op`。无变更计划可读取完整详情，批准、执行和对账均禁用。

命令行已保存的候选可通过显式 `POST /scan` 取得工作台准入。该次扫描需按绑定库的 Inbox 文件或离线 DOI 重新生成一致的候选和完整证据。准入与原键回执在同一事务提交，后续计划按当前记录版本另行冻结。旧命令行计划仍由命令行处理。

GET 查询只读。执行结果不确定时先查询原键。成功回执须由绑定的执行意图、冻结计划、目标修订和实际文件摘要共同证明。附件关联经实读核验后，回执及计划详情的 `execution` 提供 `link_effect.payload_sha256` 与 `link_effect.package_path`。原键回执可在后续修订后复查，前提是修订链和对应附件包仍可核验。`verify_effect` 表示提交后的效果还待核验，继续查询原键可复查。收到 `unknown` 或 `retry_same_request` 后，可另行确认以原键、原路径及原请求体重试。`reconcile_plan` 指向可单独确认的对账操作。`inspect_plan` 表示可读取计划证据，确切回执仍以原键查询为准。`409 intent_key_mismatch` 表示该计划的执行意图已绑定另一请求键，其结果可经原键查询。 [工作台操作](docs/WORKBENCH.md#导入合成书目) · [P2 网关决定](docs/adr/0011-recoverable-intake.md)

## P2 可恢复导入

~~~text
python -m rla intake init --root NEW --catalog-workspace P1
python -m rla intake scan --root ROOT (--pdf FILE | --doi DOI)
    [--csl FILE --index INDEX] [--version KIND] [--edition TEXT] [--category-hint LABEL ...]
python -m rla intake category-eval report --root ROOT --rules RULES.json --benchmark BENCHMARK.json
python -m rla intake category-eval verify --root ROOT --rules RULES.json --benchmark BENCHMARK.json --candidate REPORT.json
python -m rla intake plan --root ROOT create --candidate ID [--category NAME]
python -m rla intake plan --root ROOT update --candidate ID --target RECORD [--category NAME]
python -m rla intake plan --root ROOT link-attachment --target RECORD --file FILE --role pdf|si
python -m rla intake approve --root ROOT --plan ID --approve SHA256
python -m rla intake apply --root ROOT --plan ID --request-key KEY
python -m rla intake reconcile --root ROOT --plan ID
python -m rla intake status --root ROOT
python -m rla intake check-compat (--root ROOT | --state STATE)
python -m rla intake checkpoint --root ROOT --output NEW
python -m rla intake verify-checkpoint --checkpoint DIR --checkpoint-sha256 SHA256
python -m rla intake checkpoint-retention plan --root ROOT --selection NAME
    --checkpoint GEN DIR [--checkpoint GEN DIR ...]
python -m rla intake checkpoint-retention verify --root ROOT --selection NAME
    --checkpoint GEN DIR [--checkpoint GEN DIR ...] --candidate NAME
python -m rla intake checkpoint-trigger init --state NEW --checkpoint DIR --checkpoint-sha256 SHA256
python -m rla intake checkpoint-trigger tick --state STATE --slot YYYY-MM-DDTHH:MM:SSZ [--retry-of FAILED_RECEIPT_SHA256]
python -m rla intake checkpoint-trigger due --state STATE --start YYYY-MM-DDTHH:MM:SSZ
    --every-seconds SECONDS --slots COUNT --wake YYYY-MM-DDTHH:MM:SSZ
python -m rla intake restore-plan --checkpoint DIR --checkpoint-sha256 SHA256 --root NEW
python -m rla intake restore --root ROOT --approve PLAN_SHA256
python -m rla intake resume --root ROOT
~~~

`--version` 取 `unknown`、`preprint`、`accepted_manuscript` 或 `published`。用于筛选和演练的路径是明确选取的普通本机路径。新库从选定的 P1 合成清单读取已有分类，可扫描选定 PDF 或 DOI。附件关联使用合成库 Inbox 中单份明确选择的文件。每个计划仅包括一项操作，绑定当前版本、出处、目标差异与恢复位置。响应以 UTF-8 JSON 交付。

扫描返回候选标识、书目差异、版本证据、文件指纹和分类匹配。DOI 可传裸标识或 `doi.org` 的 HTTP(S) URL，扫描在本地解析。分类有多个候选时，创建计划需要 `--category` 选定已有分类。预览返回 `plan_id` 和 `plan_sha256`。批准后提交使用调用者保存的请求键。回执丢失时先运行 `reconcile`，再按对账结果决定是否按原键重发。恢复预览预留一个暂停的新库，将检查点 SHA-256、记录和附件数量及新目标计划交给调用者核对。 [合成演练步骤](docs/INTAKE.md)

已标记的 P2 合成库由 `intake` 管理附件写入。直接对其目录调用 `zotero import` 会收到 `reserved_root`。对账通过 JSON `status` 报告实际效果，进程退出成功也可能交付部分效果或漂移的结果。

`check-compat` 必须且只能选择一个目标。`--root` 只读核对 P2 工作区的 `RLA-Intake.json`、固定主库 `state/intake.sqlite3`、v1 SQLite 结构指纹及库内身份和版本；`--state` 只读核对触发账本的 `binding.json`、固定主库 `trigger.sqlite3`、v1 结构指纹及绑定摘要。两种模式都不创建或迁移数据库、不读取任意数据库路径或文献文件。`--state` 不要求检查点在线，也不读取检查点或历史回执。

成功时 stdout 是规范 UTF-8 JSON（无 BOM、键排序、两空格缩进、ASCII 转义和单个 LF），且恰含以下七个字段：

~~~json
{
  "kind": "rla_intake_state_check",
  "layout_sha256": "<64-hex>",
  "schema_version": 1,
  "status": "compatible",
  "store": "intake",
  "store_id": "<32-hex>",
  "store_schema_version": 1
}
~~~

账本目标的 `store` 为 `checkpoint_trigger`，`store_id` 为触发器标识。`busy` 表示有界只读等待遇到 SQLite `BUSY` 或 `LOCKED`，以仅含 `status` 的 JSON 退出 `1`，可安全重试。无效参数或路径文本退出 `2` 并写 `usage_error`；缺少标记、绑定或主库退出 `3` 并写 `state_missing`；存在但不兼容或不安全的状态退出 `3` 并写 `state_invalid`；其他读取或一致性错误退出 `3` 并写 `state_unavailable`。这些拒绝的 stdout 为空。stdout 交付失败退出 `4` 并写 `output_error`。P2 后续重开和写操作也会执行兼容性准入；每个写事务取得锁后会在首项业务操作前再次核对，拒绝不兼容的并发升级。

`verify-checkpoint` 复用恢复流程的同一只读加载器，核对预期摘要、清单与快照结构、目录布局、附件字节和记录关系。它不打开网关、不读取原库，也不创建恢复根。成功文档只含 `status`（`verified`）、`workspace_id`、`checkpoint_schema_version`、`checkpoint_sha256` 和 `counts`，不含目录位置，因此同一检查点在不同副本位置得到相同回执。摘要不符时退出 `3` 并报告 `checkpoint_changed`。内容、版本或布局不符时退出 `3` 并报告 `checkpoint_invalid`。

### 离线分类候选评估

`category-eval report` 对显式选定的规则表与独立合成标注集计算候选、逐类计数与门禁结果。`verify` 重建规范报告并与点名的候选逐字节比较。所有输入使用同一本机绝对 ROOT 下不同的直属普通 `.json` 文件。结果固定要求人工复核，`auto_write_authorized` 为 `false`。

报告为 `ready` 时退出 `0`，为 `attention_required` 时退出 `1`。匹配回执沿用对应报告退出码。路径或用法错误退出 `2`，输入、预算或候选错误退出 `3`，stdout 交付失败退出 `4`。 [分类评估契约和原始字节保存示例](docs/INTAKE_CATEGORY_EVAL.md)

### 多代检查点保留计划与核验

`checkpoint-retention plan` 和 `verify` 只处理选择单及逐个显式给出的检查点目录。选择单是 1 MiB 以内的严格 UTF-8 v1 JSON，绑定一个 `workspace_id`、`min_keep` 和 1–32 个代次、清单 SHA-256 与 `hold` 标志。命令行代号必须与选择单集合完全相等。ROOT 是可信本机盘符非根目录；选择单和候选使用直属 `.json` 名称。目录别名、嵌套关系、链接、reparse 点和 P1/P2 保留边界均按路径准入拒绝。详细输入键集、预算、策略、输出字段和可复跑的 PowerShell 合成演练见[多代保留契约](docs/CHECKPOINT_RETENTION.md) · [ADR-0016](docs/adr/0016-offline-checkpoint-retention.md)。

每次最多核验 32 代、4,096 个普通文件和 1 GiB 的已验证逻辑字节。`plan` 按代号升序使用恢复的同一只读加载链计量清单、快照与附件。不同摘要不足 `min_keep` 或有未解决引用时，状态为 `hold` 并保留全部代；否则保护包含最新代的连续后缀，使其中覆盖至少 `min_keep` 个不同摘要。逐代 `cleanup_candidate` 仅是一条逻辑审阅建议；`candidate_bytes` 不表示可安全删除的文件或实际可释放的磁盘空间。两条命令均不删除、覆盖、迁移或写入检查点，也不打开 SQLite 或写入网关。

计划和匹配回执的 `ready` 状态退出 `0`，`hold` 状态退出 `1`；参数或路径错误退出 `2`，选择单、检查点、预算或候选错误退出 `3`，stdout 失败退出 `4`。错误时 stdout 为空，stderr 只有固定诊断。`verify` 在所有检查点通过后才读取候选，并按原始字节逐字节比较；候选格式或空白差异也返回 `candidate_mismatch`。

`checkpoint-trigger init` 先复用 `verify_checkpoint` 核验指定检查点，再排他新建独立控制目录、`binding.json` 和 `trigger.sqlite3`，是该账本唯一的创建入口。`binding.json` 保存控制目录与检查点的绝对路径、清单 SHA-256、`workspace_id`、触发器标识和绑定版本。SQLite 的 `meta` 只保存账本类型、版本及绑定文件的 SHA-256。控制目录已存在时保留其字节，换绑检查点须使用新的控制目录。重开时先核对控制目录、保留位置、绑定文件和路径隔离，再打开既有普通主库。搬动后的控制目录固定拒绝。缺失、异常、未知版本和链接均按固定代码拒绝。

`checkpoint-trigger tick` 每次只处理一个显式 UTC 整秒时刻。同一控制目录以 `(slot, retry-of)` 为唯一键。已提交请求按原回执字节和原退出码重放，不再读取检查点，即使触发器已暂停或已进入下一时刻。每个请求键至多提交一份回执。提交前中止的调用没有该键的回执，按原命令重发时可以再次核验检查点。已提交的键不会再次核验。未来时刻返回 `not_due`，早于最新已提交时刻的未处理时刻返回 `obsolete`，两者都不入账。新时刻首次执行须已到期且晚于最新提交。对当前失败回执的有效重试会再次核验同一失败时刻。`checkpoint_changed` 或 `checkpoint_invalid` 会在同一个 `BEGIN IMMEDIATE` 事务中写入失败回执并暂停触发器。此后新的到期时刻返回 `paused`，不读取检查点也不入账。只有 `--retry-of` 精确指向当前失败时刻的最新失败回执摘要时才执行重试。重试成功解除暂停，失败追加新尝试和新摘要。已用过的 `--retry-of` 只重放其原尝试，不能作为新的执行凭据。

成功和失败回执都含 `trigger_id`、`slot`、`attempt`、`checkpoint_sha256`、`status`，以及核验结果或固定诊断。`receipt_sha256` 是去除该字段后的规范 JSON 正文（UTF-8、键排序、两空格缩进、ASCII 转义、LF 结尾）的 SHA-256，调用者原样转抄即可。回执先提交后输出。固定检查点失败以 `failed` 回执写入 stdout 并退出 `3`。其他拒绝只把固定代码写入 stderr，stdout 为空。`paused` 和 `busy` 退出 `1`，后者表示有界锁等待超时，可按原命令安全重发。提交后输出失败退出 `4`，此时回执已保存，重发同一命令可取回原回执。该命令不启动服务、循环或定时器，也不打开原库。

`checkpoint-trigger due` 将一次投递映射到从 `--start` 起等间隔排列的有限时段。起点和 `--wake` 均使用 UTC 整秒，`--every-seconds` 为 1–86400 秒，`--slots` 为 1–64。窗口包含起点，结束于起点加间隔乘时段数，结束时刻本身在窗口外。无效参数或窗口超出可表示的日期范围时退出 `2`。调度方逐次调用，重复投递保留原参数和原 `--wake`。本机 UTC 在取得账本写锁后读取。

`due` 在同一账本事务内优先检查全局最新尝试。最新尝试为失败时，按原字节和退出码交付该回执，包括计划外 `tick` 的失败。否则，窗口内的投递按起点对齐到该时段的开始时刻。该时段已有尝试时，按原字节和退出码交付其最新回执，包含成功的显式重试。用 `tick` 和原请求键取回指定尝试。首次核验共用 `tick` 的提交路径、绑定文件和账本。 [有限窗口调度手册](docs/INTAKE.md#有限窗口检查点调度)

在需要判断新尝试时，按以下顺序返回首个匹配状态。即时 JSON 含 `status`、`trigger_id` 和 `slot`。投递在窗口外时 `slot` 为 `null`。即时状态不读取检查点，也不入账。锁超时沿用 `busy` 响应。

| 状态 | 退出码 | 条件 |
| --- | --- | --- |
| `clock_behind` | `1` | 全局最新已提交时刻晚于锁内读取的本机 UTC。 |
| `not_due` | `0` | 投递时刻晚于本机 UTC，或早于窗口起点。 |
| `window_closed` | `0` | 本机 UTC 已到达窗口结束时刻。 |
| `missed` | `0` | 投递落在本机 UTC 所在时段之前。 |
| `obsolete` | `0` | 投递所在时段的起点早于账本最新时刻。 |

其余投递提交该时段的一次首次核验。提交前中断后在同一时段内可重送，跨时段后按上表处理。提交后丢失输出时，重送原 `--wake` 可核对该时段，仍优先报告当前暂停。检查点失败后使用原 `tick --slot … --retry-of …` 入口显式重试。

重复冲突或恢复包状态不明时，stdout 可附带 `status: "failed"`、`error`、`partial` 和 `evidence`。证据限定为冲突书目的标识与修订号，或待检查的生成包名与原因。失败的退出码及 stderr 诊断仍适用。用同一摘要复跑已完成的恢复时，`replayed` 为 `true`，并再次核验文件。

| 退出码 | 含义 |
| --- | --- |
| `0` | 交付结果。扫描的候选状态为 `ready`。触发器 `init` 成功及 `verified`、`not_due`、`obsolete`、`missed`、`window_closed` 也返回 `0`。 |
| `1` | 扫描已保存候选，状态为 `needs_review`。触发器为 `paused`、`busy` 或 `clock_behind`。 |
| `2` | 参数用法错误。 |
| `3` | 输入、计划前置条件或工作区校验失败。扫描也可用此退出码交付 `missing` 候选，需读取 JSON 状态。触发器以该码交付存储的失败回执，或拒绝检查点、控制状态及重试前置条件。 |
| `4` | 输出失败、账本失败或操作报告部分效果。发生部分效果时，stderr 含 `partial_output_possible`，可用计划号对账。 |

## P3 文献页文本与译文

~~~text
python -m rla paper-text plan --root ROOT --pdf PDF --pages PAGES --request REQUEST --output ARTIFACT
python -m rla paper-text submit --root ROOT --pdf PDF --pages PAGES --request REQUEST --output ARTIFACT
    --approve PLAN_SHA256 [--translation RETURN]
python -m rla paper-text verify --root ROOT --pdf PDF --pages PAGES --request REQUEST --output ARTIFACT
    [--translation RETURN]
~~~

`plan` 输出冻结范围、原件与输入摘要以及 `plan_sha256`。`submit` 依据经审阅的摘要核对回传，并在 Vault 外可信本机目录内新建独立产物。`verify` 用选定输入重建期望字节并只读核对已有文件。请求可选摘要、选段或全文，产物保存页码、区间、覆盖情况与版本。 [输入契约与合成示例](docs/PAPER_TEXT.md)

| 退出码 | 含义 |
| --- | --- |
| `0` | 预览的提取覆盖完整，或已创建、复用、核验完整产物。 |
| `1` | 交付部分覆盖的计划，或已创建、核验部分产物。 |
| `2` | 用法、目录或文件名错误。 |
| `3` | 输入、摘要绑定、已有产物核验、字符额度或本机处理期限检查失败。 |
| `4` | 产物或 stdout 交付失败，包括与已有目标冲突。已创建目标后发生写入、读回、输入复核或回执失败时附 `partial_output_possible`，可运行 `verify` 对账。 |

成功生成的计划、产物和回执均为 UTF-8 JSON。`submit` 的回执用 `created` 或 `reused` 报告交付动作，`verify` 匹配时用 `matched` 报告核验结果。两种回执均带产物 SHA-256 和 `artifact_status`。 [产物与状态](docs/PAPER_TEXT.md#预览批准与核验)

### P3 PDF/OCR 工程提取脚本

~~~text
python scripts/verify_p3_pdf_ocr.py --pdf ABS_PDF --page-count N
python scripts/verify_p3_pdf_ocr.py --pdf ABS_PDF --page-count N --auto-layout
    [--page-range FIRST[-LAST]]
~~~

该 Windows 工程脚本须由独立 PDF 工具 venv 的 Python 以 `-I -B` 启动。`--page-count` 是调用者独立核实的物理页数，取 1–100。自动模式可选 `--page-range`，只提取范围内页面；范围必须是无前导零的正整数并位于总页数内。它与 `--layout`、`--ocr-model-dir` 互斥，且不运行 OCR。自动模式的 `parser.name` 为 `rla-p3-pdf-ocr-auto-v1-pFIRST-LAST`，`parser.version` 保留工具链版本。stdout 仍为 `rla-paper-pages-v1`；stderr 增加 `auto_layout` 决策、`layout_metrics` 和按区交付文本摘要核验。退出码沿用 PDF 补验脚本的 `0` 完整、`1` 有页级缺口或截断、`2` 参数错误、`3` 前置条件失败、`4` stdout 交付失败。运行限制及逐页复核步骤见 [贡献指南](CONTRIBUTING.md#p3-自动版面检测与多页提取)。

## P4 离线科研证据核对

~~~text
python -m rla research-review report --root ROOT --pdf PDF --pages PAGES --case CASE
    [--source SNAPSHOT ...] [--review REVIEW]
python -m rla research-review verify --root ROOT --pdf PDF --pages PAGES --case CASE
    [--source SNAPSHOT ...] [--review REVIEW] --candidate REPORT
~~~

`report` 以确定性 UTF-8 JSON 交付一篇论文的证据核对结果。`verify` 从同组选定输入重建报告，逐字节比较已保存的候选，交付含报告摘要的匹配回执。`--source` 可重复使用，每项显式选定一份旁证快照。调用者也可选定绑定案卷摘要的人工裁定。所有输入均为可信本机盘符目录中的直属文件。 [案卷、快照及核对结果](docs/RESEARCH_REVIEW.md)

dev10 的报告使用 `rla-research-review-binding-v2`，原案卷与报告格式沿用 v1。用生成报告的版本做字节核验，升级后的裁定绑定重建后的案卷摘要。 [报告重建与绑定](docs/RESEARCH_REVIEW.md#报告与重建)

| 退出码 | 含义 |
| --- | --- |
| `0` | 已交付或匹配完整核对报告。 |
| `1` | 已交付或匹配保留待裁定、未核实断言、分歧或证据缺口的报告。 |
| `2` | 命令用法、目录或文件名错误。 |
| `3` | 输入、摘要、证据契约或候选比较失败。 |
| `4` | stdout 交付失败。 |

## Zotero 插件结果接入

~~~text
python -m rla plugin-result pdf2zh --root ROOT --original PDF [--reply REPLY]
    [--mono PDF] [--dual PDF]
python -m rla plugin-result jasminum --root ROOT --before BEFORE --after AFTER --item KEY
    [--view report|csl]
~~~

两条命令以 UTF-8 JSON 交付结果。输入为可信本机盘符目录中的直属文件名。`pdf2zh` 要求至少选一份译件，记录原件和译件的 SHA-256 及大小。可选的 v4.1.8 成功回执只用于核对文件清单。`jasminum` 核对同一实例、个人库和条目的前后快照，保留受核字段差异。`--view csl` 从后一份快照交付单条 CSL 数组，可用于 `intake scan --csl FILE --index 0`。 [参数与证据范围](docs/ZOTERO_PLUGIN_RESULTS.md)

| 退出码 | 含义 |
| --- | --- |
| `0` | 已交付结果报告或 CSL 数组。 |
| `2` | 命令用法、目录或文件名错误。 |
| `3` | 输入读取或契约核对失败。 |
| `4` | stdout 交付失败。 |

## P5 跨存储恢复就绪检查

```text
python -m rla recovery-readiness report --workbench P1 --intake P2
    --checkpoint CHECKPOINT --checkpoint-sha256 SHA256
    [--checkpoint-trigger TRIGGER_STATE] [--root ROOT]
    [--retention GENERATION SELECTION.json PLAN.json]
    [--generation GENERATION DIRECTORY ...]
    [--observation LEDGER.json OBSERVATION.json]

python -m rla recovery-readiness verify --workbench P1 --intake P2
    --checkpoint CHECKPOINT --checkpoint-sha256 SHA256 --root ROOT
    --candidate REPORT.json [--checkpoint-trigger TRIGGER_STATE]
    [--retention GENERATION SELECTION.json PLAN.json]
    [--generation GENERATION DIRECTORY ...]
    [--observation LEDGER.json OBSERVATION.json]
```

`--workbench`、`--intake`、`--checkpoint` 和小写 64 位 `--checkpoint-sha256` 必填。`--root` 在 `verify`、`--retention` 或 `--observation` 时必填。`--candidate` 仅用于 `verify`。`--retention` 的主代绑定到检查点目录；最多追加 31 个唯一 `--generation`。直属 JSON 文件由调用者按名称选定，不扫描目录。

命令按 `workbench`、`intake`、`checkpoint`、`checkpoint_trigger`、`checkpoint_retention`、`workflow_observation` 的顺序检查已选组件。SQLite 检查各自使用普通 `mode=ro` 只读连接和事务，不使用 `immutable=1`；WAL 模式下 SQLite 引擎可能创建或保留 `-wal`/`-shm` 旁文件。该引擎例外仅限 SQLite 旁文件；RLA 应用不写入或修复主库 `.sqlite3` 或应用文件，也不删除或清理旁文件。需要回滚但无法只读打开时按 `busy`、`state_invalid` 或 `state_unavailable` 固定分类。整个报告不是跨库原子快照，`shared_recovery_point` 固定为 `false`。报告输出到 stdout；`verify` 先重建报告，再与直属候选文件逐字节比较。退出 `0` 表示 `ready`，`1` 表示 `attention_required`，`3` 表示组件未就绪或候选无法匹配，`2` 表示参数或路径准入失败，`4` 表示 stdout 交付失败。完整的路径约束、字段、阻塞码和合成演练见[恢复就绪手册](docs/RECOVERY_READINESS.md) · [ADR-0017](docs/adr/0017-offline-recovery-readiness.md)。

## P5 两周工作流观测

```text
python -m rla workflow-observation report --root ROOT --ledger NAME.json
python -m rla workflow-observation verify --root ROOT --ledger NAME.json --candidate REPORT.json
```

两条命令读取显式选定的直属 JSON 文件，报告和回执只写到 stdout。`report` 输出确定性两周汇总。`verify` 稳定读取台账、重建报告并与候选文件做原始字节比较；匹配回执带台账及报告 SHA-256。输入上限 1 MiB。不会扫描目录、打开 SQLite、连接外部服务或写入文件。`complete`/`partial` 表示指标覆盖情况；`within_limits` 仅反映操作者声明阈值的离线计算，不是写入或自动化授权。 [v1 台账、报告和 PowerShell 合成演练](docs/WORKFLOW_OBSERVATION.md) · [ADR-0015](docs/adr/0015-offline-workflow-observations.md)

| 退出码 | 含义 |
| --- | --- |
| `0` | 完整报告已交付或匹配。 |
| `1` | 部分报告已交付或匹配。 |
| `2` | 用法、路径或文件名错误。 |
| `3` | 台账、契约或候选失败。 |
| `4` | stdout 交付失败。 |
