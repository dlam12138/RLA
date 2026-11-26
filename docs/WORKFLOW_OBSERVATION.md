# 两周工作流观测

`workflow-observation` 从调用者明确选定的一份本机 JSON 台账生成只读报告，或从同一台账重建报告并逐字节核验候选文件。首轮用于人工整理两周使用观测及评估后续自动化范围。它不创建定时任务，不连接 Zotero、Obsidian、同步提供方、模型或其他服务，也不写入用户资料。

本指南的 PowerShell 操作只使用明确标注的合成示例。合成数据用于演练格式和核验流程，不能替代真实的两周人工观测，也不构成真实工作流的收益、质量或成本证据。`operator_declared` 仅表示台账记录由操作者声明；程序不会独立验证其真实性。

## 命令

```text
python -m rla workflow-observation report --root ROOT --ledger NAME.json
python -m rla workflow-observation verify --root ROOT --ledger NAME.json --candidate REPORT.json
```

`ROOT` 必须是本机盘符下已存在的可信目录。`ledger` 和 `candidate` 必须是该目录中的直属普通 `.json` 文件名；扩展名按 Windows 大小写不敏感规则检查。命令只读取这两个被明确选定的文件，并只向 stdout 交付结果。不会递归枚举目录或打开 SQLite 数据库。

| 退出码 | 含义 |
| --- | --- |
| `0` | 完整报告已交付，或完整报告候选逐字节匹配。 |
| `1` | 部分报告已交付，或部分报告候选逐字节匹配。 |
| `2` | 命令、参数、路径或文件名错误；stdout 为空。 |
| `3` | 台账不可读、JSON/契约无效、版本不支持、候选不可读或候选字节不匹配；stdout 为空。 |
| `4` | stdout 写入或刷新失败。 |

`verify` 先稳定读取并完整验证台账，确定性重建报告，再读取候选文件并比较原始字节。候选 JSON 即使解析后结构相同，只要空格、BOM、换行、截断或尾随字节不同就不匹配。匹配回执的 `status: matched` 只说明字节相同；报告中的 `within_limits` 只表示已声明阈值的计算结果。两者都不是审批，不会启用或触发业务写入。

诊断只在 stderr 输出单个固定代码和 LF：`usage_error`、`ledger_unreadable`、`invalid_json`、`unsupported_version`、`ledger_invalid`、`candidate_unreadable`、`candidate_mismatch` 或 `output_error`。诊断不包含路径、台账内容或底层异常文本。

## 台账契约 v1

输入为 UTF-8、无 BOM、最多 1 MiB 的严格 JSON。重复键（包括转义后重名）、非法 UTF-8、孤立代理项、`NaN`/`Infinity` 和非法 JSON 被拒绝。整数格严格接受 JSON 整数字面量：布尔值、浮点数和指数形式（例如 `true`、`1.0`、`1e2`、`1e999`）都不能充当整数。

所有对象必须恰好包含表列出的键。未知键和缺少键均使台账无效。

### 顶层对象

| 键 | 规则 |
| --- | --- |
| `kind` | 固定为 `rla_workflow_observation_ledger`。 |
| `schema_version` | 严格整数 `1`。正确 `kind` 搭配其他严格整数版本返回 `unsupported_version`；非整数返回 `ledger_invalid`。 |
| `evidence_kind` | `synthetic` 或 `operator_declared`。 |
| `currency` | `CNY` 或 `USD`。 |
| `start_date` | ASCII `YYYY-MM-DD` 有效公历日期。 |
| `closed_before` | 同样格式，满足 `start_date <= closed_before <= start_date + 14 天`。 |
| `workflows` | 1–6 个声明对象；每个工作流名称全局唯一。 |
| `observations` | 0–`14 × 工作流数量` 条日记录。 |

14 天窗口记作 `[S, E)`，其中 `S = start_date`、`E = S + 14 天`。若计算 `E` 超出公历范围，台账无效。

### 工作流与限值

工作流对象恰含 `workflow` 和 `limits`：

- `workflow` 必须是以下之一：`workbench_review`、`intake_review`、`paper_text_review`、`research_review`、`plugin_result_review`、`checkpoint_review`。
- `limits` 为 `null`（仅观察）或恰含以下四个严格整数：

| 限值键 | 允许范围 |
| --- | ---: |
| `min_completed` | 1–14,000,000 |
| `max_human_seconds_per_completed` | 0–1,209,600 |
| `max_corrections_per_100_completed` | 0–1,400,000,000 |
| `max_model_cost_micros` | 0–14,000,000,000,000 |

模型成本以台账的 `currency` 计价，单位为百万分之一货币单位。限值由操作者提供；软件不会推断、调整或审批限值。

### 日观察

每条记录恰含 `date`、`workflow`、`completed`、`failed`、`human_seconds`、`corrections`、`cost_basis` 和 `model_cost_micros`：

- `date` 是 ASCII `YYYY-MM-DD`，且满足 `S <= date < closed_before`。尚未关闭的日期不得提前登记。
- `workflow` 必须在顶层 `workflows` 中声明。相同 `(date, workflow)` 最多一行。
- `completed`、`failed`、`corrections` 为 `null` 或严格整数 `0..1,000,000`。允许修正次数大于完成数。
- `human_seconds` 为 `null` 或严格整数 `0..86,400`。同一日期跨全部工作流的已知秒数之和不得超过 86,400。
- `cost_basis` 为 `no_model`、`reported` 或 `unknown`，且对应 `model_cost_micros` 必须满足：

| `cost_basis` | `model_cost_micros` |
| --- | --- |
| `no_model` | 严格整数 `0`。 |
| `reported` | 严格整数 `0..1,000,000,000,000`。 |
| `unknown` | `null`。 |

## 报告、汇总与评估

报告使用 UTF-8、无 BOM、排序键、两空格缩进和单个末尾 LF。顶层恰含：`kind`（`rla_workflow_observation_report`）、`schema_version`（`1`）、`evidence_kind`、`ledger_sha256`、`currency`、`start_date`、`end_exclusive`、`closed_before`、`status`、`workflows` 和 `totals`。`ledger_sha256` 针对读入的原始台账字节计算。工作流列表按名称 ASCII 升序。

每项工作流恰含 `workflow`、`limits`、`coverage`、`metrics`、`assessment` 和 `reasons`。`coverage` 恰含：

- `observed_days`：该流程有登记行的日期，升序。
- `missing_days`：`[S, closed_before)` 内没有登记行的日期，升序。
- `pending_days`：`[closed_before, E)` 内的日期，升序。
- `unknown_metrics`：按日期升序列出有 `null` 指标的登记日；每项恰含 `date` 与 `fields`，字段名按 ASCII 升序。

以上三类日期互不相交，并分割完整的 14 天窗口。漏日、未结算日和未知值不补零。

`metrics` 与顶层 `totals` 都恰含 `completed`、`failed`、`human_seconds`、`corrections` 和 `model_cost_micros`。每个指标恰含 `expected_cells`、`known_cells`、`known_sum` 和 `total`：

- 单个工作流 `expected_cells` 固定为 14；总计为 `14 × 工作流数量`。
- `known_cells` 只数实际登记且非 `null` 的格子。
- 无已知格时 `known_sum` 为 `null`，否则为已知值的整数和。
- 只有 `known_cells == expected_cells` 时 `total = known_sum`；否则 `total` 为 `null`。
- 所有流程的五个指标都完整时，报告 `status` 为 `complete`；否则为 `partial`。

每个流程的 `reasons` 去重并按 ASCII 升序排列：

| 条件 | 原因 |
| --- | --- |
| 有未结算日 | `pending_days` |
| 有漏日 | `missing_days` |
| 有 `null` 指标 | `unknown_metrics` |
| `limits` 为 `null` | `limits_missing` |
| 已知失败数之和大于 0 | `failed_cases` |
| 有已知成本和且超过成本门槛 | `cost_over_limit`，即使窗口仍有缺口也报告 |
| 14 天完整完成数低于 `min_completed` | `sample_too_small` |
| 全部五项指标完整且样本数达到门槛，秒数严格超过整数乘积 | `time_over_limit` |
| 全部五项指标完整且样本数达到门槛，`100 × corrections` 严格超过整数乘积 | `corrections_over_limit` |

与门槛相等视为通过。时间及修正比例使用严格整数比较，不做浮点除法。评估优先级：存在 `failed_cases`、`cost_over_limit`、`time_over_limit` 或 `corrections_over_limit` 时为 `review_required`；否则有任一原因时为 `insufficient_evidence`；无原因时为 `within_limits`。

`verify` 匹配回执恰含 `kind`（`rla_workflow_observation_verification`）、`schema_version`（`1`）、`status`（`matched`）、`evidence_kind`、`ledger_sha256`、`report_sha256` 和 `report_status`。报告摘要对完整报告字节计算，包含末尾 LF。部分报告匹配时仍返回 `matched` 回执并以退出码 `1` 交付。

## PowerShell 合成演练：排他保存并核验

下例创建一个全新的临时合成目录，用 `CreateNew` 分别排他保存台账与报告副本。若目标已存在，写入失败且不会覆盖。请先将 `$rlaPython` 指向已安装本项目 wheel 的 CPython 3.14 解释器；运行示例不会读取任何真实文献或用户资料。

```powershell
$rlaPython = 'C:\path\to\installed-rla-venv\Scripts\python.exe'
$root = Join-Path ([IO.Path]::GetTempPath()) ('rla-workflow-observation-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $root)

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
    $info.FileName = $rlaPython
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

$observations = [Collections.Generic.List[object]]::new()
for ($index = 0; $index -lt 14; $index++) {
    $day = ([datetime]'2026-11-01').AddDays($index).ToString('yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture)
    if ($index -eq 0) {
        $observations.Add([ordered]@{
            date = $day; workflow = 'intake_review'; completed = 2; failed = 0
            human_seconds = 240; corrections = 1; cost_basis = 'reported'
            model_cost_micros = 250000
        })
    } else {
        $observations.Add([ordered]@{
            date = $day; workflow = 'intake_review'; completed = 0; failed = 0
            human_seconds = 0; corrections = 0; cost_basis = 'no_model'
            model_cost_micros = 0
        })
    }
}
$ledger = [ordered]@{
    kind = 'rla_workflow_observation_ledger'
    schema_version = 1
    evidence_kind = 'synthetic'
    currency = 'CNY'
    start_date = '2026-11-01'
    closed_before = '2026-11-15'
    workflows = @([ordered]@{
        workflow = 'intake_review'
        limits = [ordered]@{
            min_completed = 2
            max_human_seconds_per_completed = 120
            max_corrections_per_100_completed = 50
            max_model_cost_micros = 250000
        }
    })
    observations = $observations.ToArray()
}
$ledgerText = ConvertTo-Json -InputObject $ledger -Depth 8
Write-ExclusiveUtf8 (Join-Path $root 'ledger.json') ($ledgerText + "`n")

$reportResult = Invoke-Rla @('workflow-observation', 'report', '--root', $root, '--ledger', 'ledger.json')
if ($reportResult.ExitCode -notin @(0, 1) -or $reportResult.Stderr -ne '') { throw '报告命令失败' }
Write-ExclusiveUtf8 (Join-Path $root 'report.json') $reportResult.Stdout

$verifyResult = Invoke-Rla @('workflow-observation', 'verify', '--root', $root, '--ledger', 'ledger.json', '--candidate', 'report.json')
if ($verifyResult.ExitCode -notin @(0, 1) -or $verifyResult.Stderr -ne '') { throw '核验命令失败' }
$verifyResult.Stdout | ConvertFrom-Json
```

该示例的阈值恰好相等，预期报告为 `complete`、评估为 `within_limits`、原因列表为空，核验回执为 `matched`。它只验证序列化、排他保存与字节核验流程，不代表已观察到两周实际使用，也不批准自动化或任何业务写入。

## P5 跨存储就绪报告中的观测证据

`recovery-readiness --observation LEDGER.json OBSERVATION.json` 可把显式台账及其已生成报告一并作为可选证据。命令依本契约从台账重建报告并核对报告原始字节，保留 `synthetic` 或 `operator_declared` 来源类别；此关系不会把观测绑定到 P1 或 P2 工作区，`workspace_binding` 固定为 `none`。`partial` 观测会要求人工注意；耗时、成本和 `within_limits` 不改变恢复就绪判断。 [跨存储操作手册](RECOVERY_READINESS.md) · [命令接口](../API.md#p5-跨存储恢复就绪检查)
