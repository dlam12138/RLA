# P5 跨存储只读联合恢复就绪检查

`recovery-readiness` 并列观察显式选定的 P1 工作台、P2 导入库和检查点，并可加入检查点触发账本、多代保留计划及 P5 工作流观测。它报告各组件当次读到的状态与可验证关系，帮助人工发现阻塞和需要复核的证据。

报告使用 `independent_component_observations`，`shared_recovery_point` 固定为 `false`。组件按顺序逐个读取，各自的 SQLite 只读事务不会形成跨数据库原子快照。报告不批准恢复、清理、继续队列或任何写操作；`ready` 也不表示故障恢复已实际演练。

### SQLite 只读连接与旁文件

P1、P2 和触发器探针始终使用普通 SQLite `mode=ro` 连接及只读事务，不使用 `immutable=1`，以便读取旁文件准入检查后并发提交到 WAL 的状态。WAL 模式下，SQLite 引擎可能创建或保留 `-wal`、`-shm` 旁文件；这是严格限于 SQLite 旁文件的引擎行为。RLA 应用本身不写入或修复主库 `.sqlite3` 或其他应用文件，也不删除或清理 `-wal`、`-shm`、`-journal`。若 SQLite 需要回滚但无法以只读方式打开，探针按固定错误分类交付：锁忙为 `busy`，损坏为 `state_invalid`，其他读取或回滚失败为 `state_unavailable`。

## 命令

```text
python -m rla recovery-readiness report
    --workbench P1 --intake P2 --checkpoint CHECKPOINT --checkpoint-sha256 SHA256
    [--checkpoint-trigger TRIGGER_STATE] [--root ROOT]
    [--retention GENERATION SELECTION.json PLAN.json]
    [--generation GENERATION DIRECTORY ...]
    [--observation LEDGER.json OBSERVATION.json]

python -m rla recovery-readiness verify
    --workbench P1 --intake P2 --checkpoint CHECKPOINT --checkpoint-sha256 SHA256
    --root ROOT --candidate REPORT.json
    [--checkpoint-trigger TRIGGER_STATE]
    [--retention GENERATION SELECTION.json PLAN.json]
    [--generation GENERATION DIRECTORY ...]
    [--observation LEDGER.json OBSERVATION.json]
```

`--workbench`、`--intake`、`--checkpoint` 和 `--checkpoint-sha256` 必填。SHA-256 必须是 64 位小写十六进制。目录必须是已存在、可核验身份的本机非根目录；不接受 UNC、远程盘、设备路径、备用数据流、点段、通配符、Windows 保留名、尾点、尾空格、符号链接、junction 或其他 reparse 路径。所有所选目录互不别名且互不嵌套；普通兄弟目录可以共用父目录。P1 或 P2 标记只允许位于各自被选根本身。

`--root` 是直属 JSON 证据目录。`verify`、`--retention` 和 `--observation` 任一被选中时必须提供它。`--candidate` 只适用于 `verify` 且必填。选择单、保留计划、观测台账、观测报告和候选都必须是 ROOT 的直属、单硬链接普通 `.json` 文件；名称及文件实体均须唯一。选择单和台账最多 1 MiB。保留计划与观测报告按重建结果做有界稳定读取；`verify` 候选只在完整报告重建后读取，读取上限为预期报告长度加一字节。标量选项至多出现一次（包括 `--option=value` 形式），选项缩写关闭。

`--retention G SELECTION PLAN` 将主代 `G` 绑定到 `--checkpoint`。`--generation G2 DIR2` 可追加至多 31 个唯一代次。读到有效选择单后，其代号集合必须与命令行完全一致，主代摘要必须等于 `--checkpoint-sha256`；矛盾属于用法错误。计划按 dev18 规则重建，再和所选计划逐字节比较。`--observation LEDGER OBSERVATION` 按 dev17 契约从所选台账重建报告并逐字节核对。两组文件通过相同的 ROOT 直属文件边界检查。

## 组件和关系

必选组件按 `workbench`、`intake`、`checkpoint` 顺序读取。可选组件按 `checkpoint_trigger`、`checkpoint_retention`、`workflow_observation` 顺序追加。

| 组件 | 核验与阻塞 |
| --- | --- |
| `workbench` | 核对双标记、固定目录、主库和旁文件；在单个只读事务中核对 P1 身份、版本及六张必需表。缺少 `idempotency` 的 `attempt_id`、`owner` 或 `task_id` 时为 `attention_required`，不会补列。 |
| `intake` | 核对 P2 标记、v1 布局指纹及元数据，并在同一只读事务投影 P1 来源、暂停与恢复状态和未完成写入。来源未绑定、恢复处于 `staged`、`in_progress` 或 `partial`，或存在 `claimed`/`partial` 意图及 `applying` 计划时为 `not_ready`。恢复完成且队列暂停是预期状态。 |
| `checkpoint` | 调用恢复流程的检查点核验，检查清单摘要、快照、附件字节、关系和八项计数。摘要改变、内容无效或工作区不匹配时为 `not_ready`；`missing_references` 大于零时为 `attention_required`。 |
| `checkpoint_trigger` | 核对绑定文件、六行布局指纹和账本元数据；绑定通过后在同一只读事务核验最新回执。无回执为 `trigger_unexercised`；最新失败为 `trigger_paused`；回执损坏或工作区、检查点摘要及绑定路径不匹配为 `trigger_checkpoint_mismatch`。历史失败后最新有效回执成功时通过。 |
| `checkpoint_retention` | 用同一份稳定读取的选择单重建保留计划，并逐字节核对选定计划。选择、代次、检查点、预算或候选失配为 `not_ready`；整体计划 `hold` 或主代为 `cleanup_candidate` 时为 `attention_required`。不会执行清理。 |
| `workflow_observation` | 从显式台账重建并逐字节核对观测报告，保留 `synthetic` 或 `operator_declared`。`workspace_binding` 固定为 `none`；部分报告为 `observation_partial`。耗时、成本和 `within_limits` 不参与恢复判定。 |

报告 `links` 固定含 `intake_catalog_workbench`、`checkpoint_intake`、`trigger_checkpoint` 和 `retention_checkpoint`。已选两端的可信身份相同时为 `matched`，不同时为 `mismatch`；缺少一端可靠证据时为 `unverified`；未选择可选组件时为 `not_selected`。关系不符会记在对应组件行中。

组件 `status` 为 `ready`、`attention_required` 或 `not_ready`。任何 `not_ready` 使顶层状态为 `not_ready`；否则任何 `attention_required` 使顶层状态为 `attention_required`。成功结构证据按规范 JSON 计算 `evidence_sha256`；原始核验失败时身份和证据均为 `null`。报告固定记录预期检查点摘要，即使检查点核验失败也不省略。

### 报告键集

顶层恰含 `kind`、`schema_version`、`consistency`、`shared_recovery_point`、`expected_checkpoint_sha256`、`status`、`links`、`components` 八个键。组件行恰含 `store`、`store_id`、`status`、`blockers`、`evidence`、`evidence_sha256` 六个键；阻塞码按 ASCII 升序去重。`J(x)` 是 UTF-8 编码的 `json.dumps(x, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n"`，成功结构证据的摘要为 `SHA-256(J(evidence))`。

| 组件 | `store_id` | `evidence` 键及含义 |
| --- | --- | --- |
| `workbench` | 已核对的 P1 UUID | `store_schema_version`、`required_schema_sha256`、`missing_compat_columns`。必需表列映射对表名和列名排序后按 `J` 求摘要。 |
| `intake` | 已核对的 P2 UUID | `store_schema_version`、`layout_sha256`、`catalog_workspace_id`、`catalog_source_sha256`、`paused`、`restore_state`、`pending_writes`。 |
| `checkpoint` | 经核验的清单 SHA-256 | `store_schema_version`、`workspace_id`、`counts`；计数恰含 `records`、`record_versions`、`active_records`、`candidates`、`attachments`、`attachment_files`、`categories`、`missing_references`。非 UUID 旧工作区身份投影为 `null`。 |
| `checkpoint_trigger` | 已核对的触发器 UUID | `store_schema_version`、`layout_sha256`、`binding_sha256`、`workspace_id`、`checkpoint_sha256`、`latest_status`、`latest_receipt_sha256`。 |
| `checkpoint_retention` | 已匹配计划的 `plan_sha256` | `workspace_id`、`selection_sha256`、`document_sha256`、`plan_status`、`primary_generation`、`primary_decision`、`blockers`。 |
| `workflow_observation` | 重建时的 `ledger_sha256` | `report_sha256`、`report_status`、`evidence_kind`、`workspace_binding`、`assessments`；评估枚举去重并排序。 |

`links` 恰含 `intake_catalog_workbench`、`checkpoint_intake`、`trigger_checkpoint`、`retention_checkpoint`。取值为 `matched`、`mismatch`、`unverified`、`not_selected`；最后一项只用于未选择的可选组件。`verify` 匹配时回执恰含 `kind`、`schema_version`、`status`、`report_status`、`report_sha256`、`candidate_bytes` 六个键。

## `verify` 与退出码

`verify` 先重建完整报告，然后稳定读取候选并比较完整字节。匹配时 stdout 为恰含 `kind`、`schema_version`、`status`、`report_status`、`report_sha256` 和 `candidate_bytes` 的核验回执；返回码沿用报告状态。

| 退出码 | 含义 |
| --- | --- |
| `0` | 报告 `ready`，或匹配回执的报告状态为 `ready`。 |
| `1` | 报告 `attention_required`，或匹配回执对应此状态。 |
| `2` | 参数、目录、实体别名、文件名或选择单与命令行关系错误；stdout 为空，stderr 为 `usage_error`。 |
| `3` | 报告 `not_ready`；`verify` 候选不可读或字节不匹配时 stdout 为空，stderr 为固定诊断。 |
| `4` | stdout 写入或刷新失败，stderr 为 `output_error`。 |

固定组件诊断包括 `busy`、`legacy_columns_missing`、`unresolved_references`、`state_missing`、`state_invalid`、`state_unavailable`、`restore_incomplete`、`write_pending`、`catalog_unbound`、`catalog_workspace_mismatch`、`checkpoint_changed`、`checkpoint_invalid`、`checkpoint_workspace_mismatch`、`trigger_unexercised`、`trigger_paused`、`trigger_checkpoint_mismatch`、`retention_hold`、`primary_cleanup_candidate`、`retention_checkpoint_mismatch` 和 `observation_partial`。保留与观测证据另报告固定的读取、契约和候选诊断。输出不包含底层异常文本或未选路径内容。

保留证据诊断为 `selection_unreadable`、`invalid_json`、`selection_invalid`、`checkpoint_changed`、`checkpoint_invalid`、`checkpoint_workspace_mismatch`、`retention_limit`、`retention_plan_unreadable`、`retention_plan_mismatch`；观测证据诊断为 `ledger_unreadable`、`invalid_json`、`unsupported_version`、`ledger_invalid`、`observation_unreadable`、`observation_mismatch`。这些输入证据失败记在对应可选组件行，并使其状态为 `not_ready`。

## PowerShell 合成演练：报告与排他核验

先按[贡献指南](../CONTRIBUTING.md#日志退出码与运行解释器)将 `$rlaRunPython` 指向本地已安装 RLA wheel 的 CPython 3.14 运行解释器。以下脚本在系统临时目录创建互不嵌套的 P1、P2、检查点和证据目录，排他保存报告候选，重建并核验回执，最后清理自己创建的临时目录。

```powershell
$rlaRecoveryReadinessDemo = Join-Path ([IO.Path]::GetTempPath()) ('rla-recovery-readiness-' + [guid]::NewGuid().ToString('N'))
$rlaP1 = Join-Path $rlaRecoveryReadinessDemo 'workbench'
$rlaP2 = Join-Path $rlaRecoveryReadinessDemo 'intake'
$rlaCheckpoint = Join-Path $rlaRecoveryReadinessDemo 'checkpoint'
$rlaEvidence = Join-Path $rlaRecoveryReadinessDemo 'evidence'

function Write-ExclusiveUtf8([string]$Path, [string]$Text) {
    $encoding = [Text.UTF8Encoding]::new($false, $true)
    $bytes = $encoding.GetBytes($Text)
    $stream = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
}

function Invoke-Rla([string[]]$Arguments) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $rlaRunPython
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = [Text.UTF8Encoding]::new($false, $true)
    $info.StandardErrorEncoding = [Text.UTF8Encoding]::new($false, $true)
    foreach ($argument in @('-I', '-B', '-m', 'rla') + $Arguments) {
        [void]$info.ArgumentList.Add($argument)
    }
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $info
    [void]$process.Start()
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    $result = [pscustomobject]@{
        ExitCode = $process.ExitCode
        Stdout = $stdoutTask.GetAwaiter().GetResult()
        Stderr = $stderrTask.GetAwaiter().GetResult()
    }
    $process.Dispose()
    return $result
}

try {
    [void](New-Item -ItemType Directory -Path $rlaRecoveryReadinessDemo -ErrorAction Stop)
    [void](New-Item -ItemType Directory -Path $rlaEvidence -ErrorAction Stop)

    $p1Result = Invoke-Rla @('workbench', 'init-demo', '--workspace', $rlaP1)
    if ($p1Result.ExitCode -ne 0 -or $p1Result.Stderr -ne '') { throw 'P1 合成工作区初始化失败' }

    $p2Result = Invoke-Rla @('intake', 'init', '--root', $rlaP2, '--catalog-workspace', $rlaP1)
    if ($p2Result.ExitCode -ne 0 -or $p2Result.Stderr -ne '') { throw 'P2 合成库初始化失败' }

    $checkpointResult = Invoke-Rla @('intake', 'checkpoint', '--root', $rlaP2, '--output', $rlaCheckpoint)
    if ($checkpointResult.ExitCode -ne 0 -or $checkpointResult.Stderr -ne '') { throw '合成检查点创建失败' }
    $checkpointSha = ($checkpointResult.Stdout | ConvertFrom-Json).checkpoint_sha256

    $reportArgs = @(
        'recovery-readiness', 'report', '--workbench', $rlaP1,
        '--intake', $rlaP2, '--checkpoint', $rlaCheckpoint,
        '--checkpoint-sha256', $checkpointSha
    )
    $reportResult = Invoke-Rla $reportArgs
    if ($reportResult.ExitCode -ne 0 -or $reportResult.Stderr -ne '') { throw '联合报告未达到 ready' }
    $report = $reportResult.Stdout | ConvertFrom-Json
    if ($report.status -ne 'ready' -or $report.shared_recovery_point -ne $false) { throw '联合报告状态不符合预期' }

    $candidateName = 'recovery-report.json'
    $candidatePath = Join-Path $rlaEvidence $candidateName
    Write-ExclusiveUtf8 $candidatePath $reportResult.Stdout
    $savedSha = (Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash
    $exclusiveRejected = $false
    try {
        Write-ExclusiveUtf8 $candidatePath $reportResult.Stdout
    } catch [IO.IOException] {
        $exclusiveRejected = $true
    }
    if (-not $exclusiveRejected) { throw '候选文件未执行排他创建' }
    if ((Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash -ne $savedSha) { throw '排他创建失败后候选字节发生变化' }

    $verifyArgs = @(
        'recovery-readiness', 'verify', '--workbench', $rlaP1,
        '--intake', $rlaP2, '--checkpoint', $rlaCheckpoint,
        '--checkpoint-sha256', $checkpointSha, '--root', $rlaEvidence,
        '--candidate', $candidateName
    )
    $verifyResult = Invoke-Rla $verifyArgs
    if ($verifyResult.ExitCode -ne 0 -or $verifyResult.Stderr -ne '') { throw '候选核验失败' }
    $receipt = $verifyResult.Stdout | ConvertFrom-Json
    if ($receipt.status -ne 'matched' -or $receipt.report_status -ne 'ready') { throw '核验回执状态不符合预期' }
    $receipt
} finally {
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    $demoFullPath = [IO.Path]::GetFullPath($rlaRecoveryReadinessDemo)
    if (-not $demoFullPath.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw '拒绝清理系统临时目录之外的路径'
    }
    if (Test-Path -LiteralPath $demoFullPath) {
        Remove-Item -LiteralPath $demoFullPath -Recurse -Force
    }
}
```

预期报告和核验回执均为 `ready`/`matched`，两条命令退出 `0`。该脚本只用 RLA 新建的合成工作区与检查点，不连接 Zotero、Obsidian、网络或凭据服务。真实工作区须由具体任务明确选定后再核验。
