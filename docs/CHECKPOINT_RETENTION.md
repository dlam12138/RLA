# 多代检查点保留计划与核验

`intake checkpoint-retention` 读取一份显式选择单和逐个指定的 P2 检查点目录，先复用恢复流程的只读加载器核验每代，再生成确定性的保留建议。`verify` 重建同一计划，并将已保存候选与预期原始字节逐字节比较。本功能不执行清理：`cleanup_candidate` 只是逻辑候选，不代表安全删除许可、可释放的实际磁盘空间或已完成操作。

两条命令只把结果写到 stdout。它们不创建或修改文件，不扫描 ROOT 来发现检查点，不打开 SQLite，不调用写网关，也没有删除、覆盖或迁移权限。核验显式选中的检查点时，会检查其固定目录布局并流式核对所有载荷。

## 命令

```text
python -m rla intake checkpoint-retention plan
    --root ROOT --selection NAME --checkpoint GEN DIR [--checkpoint GEN DIR ...]

python -m rla intake checkpoint-retention verify
    --root ROOT --selection NAME --checkpoint GEN DIR [--checkpoint GEN DIR ...]
    --candidate NAME
```

`--checkpoint` 必须至少出现一次，可以重复；`--root`、`--selection` 和 `verify` 的 `--candidate` 各只能出现一次。参数缩写关闭。`--selection` 与 `--candidate` 是 ROOT 的直属 `.json` 普通文件名，不接受目录、子路径或通配符。

ROOT 必须是可信本机盘符上的非根目录。每个 DIR 都由调用者显式给出，可以位于不同的普通本机盘符。拒绝 UNC、设备路径、映射远程盘、备用数据流、通配符、`.`、`..`、保留名、尾点或尾空格，以及链接或其他 reparse 实体。所有路径分量都逐级核验；P1/P2 保留标记仍是边界。

检查点目录必须互不相同、互不嵌套；检查规范路径和目录实体身份，因此大小写、短名等路径别名也不能重复选中。ROOT 不能等于任何检查点目录，也不能位于其内部；ROOT 可以是这些检查点的共同父目录。选择单和候选不能同名、大小写别名或指向同一文件实体。语法、路径和别名错误在打开选择单前返回 `usage_error`。

CLI 中的 GEN 必须是无前导零的 ASCII 正十进制数，范围为 `1..2_147_483_647`，且在命令行中唯一。选择单中的代号集合必须与 CLI 集合完全相同。输入列表可以乱序；核验及计划始终按代号升序处理。

## 选择单 v1

选择单最多 1 MiB，必须是无 BOM 的 UTF-8 严格 JSON。重复键（包括转义后重复键）、非法 UTF-8、代理项、非有限数值和 BOM 均拒绝。顶层和每个代次对象都使用精确键集：

```json
{
  "kind": "rla_checkpoint_retention_selection",
  "schema_version": 1,
  "workspace_id": "0123456789abcdef0123456789abcdef",
  "min_keep": 2,
  "generations": [
    {
      "generation": 10,
      "checkpoint_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "hold": false
    },
    {
      "generation": 20,
      "checkpoint_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "hold": true
    }
  ]
}
```

| 字段 | 规则 |
| --- | --- |
| `kind` | 固定为 `rla_checkpoint_retention_selection`。 |
| `schema_version` | 严格整数 `1`；布尔、浮点和字符串都无效。 |
| `workspace_id` | 1–128 个字符；不含未配对代理项、C0 控制字符或 DEL。 |
| `min_keep` | 严格整数 `1..32`。可大于所选代数，此时策略阻塞。 |
| `generations` | 长度 `1..32`；每项恰含 `generation`、`checkpoint_sha256`、`hold`。 |
| `generation` | 严格整数 `1..2_147_483_647`，在选择单内唯一。允许跳号。 |
| `checkpoint_sha256` | 小写的 64 位十六进制检查点清单摘要。 |
| `hold` | 严格 JSON 布尔值。`true` 会保护该代。 |

每代还必须通过恢复流程的完整只读核验：清单摘要、版本、规范编码、目录布局、普通文件身份、快照、附件字节、关系及计数都必须一致。检查点清单摘要不符返回 `checkpoint_changed`；内容或结构无效返回 `checkpoint_invalid`；实读工作区标识与选择单不符返回 `checkpoint_workspace_mismatch`。较新的损坏检查点不会被静默排除，也不会产出缩小后的计划。

## 读取预算与计量

每次命令合计最多核验 32 代、4,096 个普通文件和 1 GiB（`1_073_741_824` 字节）的已验证逻辑内容；恰好达到上限允许通过。每代文件数是清单 1 个加 `manifest.files` 中全部成员，快照在 `manifest.files` 中只计一次。每代的清单和载荷都会独立计入；不同代的相同文件字节不跨代去重。

预算先在清单摘要和描述符核验后、读取载荷前按声明文件数和字节数预检。流式读取时再按实际长度和打开身份累计核对，因此错误声明不能让超预算内容得到计划。超过预算返回 `retention_limit`。

每代报告的计量来自该次实际核验：

- `manifest_bytes`：实际读取的清单字节数。
- `snapshot_bytes`：已核实快照的实读字节数。
- `attachment_files`、`attachment_bytes`：只统计 `manifest.files` 中除快照以外的附件成员；同一修订重复引用同一成员时按清单成员计一次，PDF 与 SI 即使字节相同仍分别计数。
- `logical_bytes`：`manifest_bytes + snapshot_bytes + attachment_bytes`。
- `delta_bytes`：升序第一代为 `null`；之后是本代逻辑字节数减去上一代，可为正、负或零。
- `missing_references`：该代已核验快照中的同名计数。

## 保留策略

`distinct_checkpoints` 是所选代次中不同 `checkpoint_sha256` 的个数。阻塞项按以下固定顺序报告：

1. 不同检查点摘要少于 `min_keep`：`insufficient_distinct_generations`。
2. 任一代 `missing_references > 0`：`unresolved_references`。

有任一阻塞时，计划 `status` 为 `hold`，所有代均保留，不产出清理候选，`candidate_bytes` 为 0。没有阻塞时为 `ready`，即使最终没有候选也仍为 `ready`。

没有阻塞时，从最新代向旧遍历不同摘要；当覆盖 `min_keep` 个不同摘要时，保护该代到最新代的整个连续后缀。例如摘要顺序 `Z, A, B, B` 且 `min_keep=2`，保护 `A, B, B`。重复的最新摘要不会挤掉必须保留的旧恢复点。

每代只采用优先级最高的一个理由：

| 优先级 | 条件 | `decision` | `reason` |
| --- | --- | --- | --- |
| 1 | 最大代号 | `retain` | `latest_verified` |
| 2 | 选择单的 `hold` 为 `true` | `retain` | `declared_hold` |
| 3 | 计划 `status` 为 `hold` | `retain` | `policy_blocked` |
| 4 | 位于最低保留连续后缀 | `retain` | `minimum_keep` |
| 5 | 以上都不适用 | `cleanup_candidate` | `outside_minimum` |

## 输出与退出码

JSON 使用 UTF-8、无 BOM、ASCII 转义、键排序、两空格缩进和单个 LF。令 `J(x)` 为该规范编码，`H(b)` 为 SHA-256 十六进制摘要。计划外层恰含 `kind`、`schema_version`、`plan`、`plan_sha256` 四键；`plan_sha256 = H(J(plan))`。

`plan` 恰含 `workspace_id`、`selection_sha256`、`selection_bytes`、`min_keep`、`latest_verified_generation`、`status`、`blockers`、`generations`、`summary` 九键。`generations` 按代号升序，每项恰含 `generation`、`checkpoint_sha256`、`hold`、`manifest_bytes`、`snapshot_bytes`、`attachment_files`、`attachment_bytes`、`logical_bytes`、`delta_bytes`、`missing_references`、`decision`、`reason` 十二键。`summary` 恰含 `generations`、`distinct_checkpoints`、`retained`、`cleanup_candidates`、`logical_bytes`、`retained_bytes`、`candidate_bytes` 七键。选择单摘要和字节数绑定选择单的原始字节。

`verify` 仅在所有检查点核验完毕后读取候选。候选必须与重建计划的原始字节完全相同，包括键序、空白、行尾和末尾 LF。匹配回执恰含 `kind`、`schema_version`、`status`、`plan_status`、`plan_sha256`、`candidate_sha256`、`candidate_bytes` 七键；其中 `status` 固定为 `matched`，`candidate_sha256 = H(预期计划字节)`。

| 退出码 | stderr | 条件 |
| --- | --- | --- |
| `0` | 空 | `ready` 计划或其匹配回执；帮助也返回 `0`。 |
| `1` | 空 | `hold` 计划或其匹配回执。 |
| `2` | `usage_error\n` | 参数、重复参数、路径、名字/实体别名或代号集合不符。stdout 为空。 |
| `3` | 固定诊断加 LF | 选择单不可读、JSON 或契约无效、检查点失败、预算超限，或候选不可读/不匹配。stdout 为空。 |
| `4` | `output_error\n` | stdout 写入失败。 |

失败顺序是：参数和路径准入；读取并严格解码选择单；检查选择单契约；比较代号集合；按升序核验全部检查点；最后才读取并比较候选。选择单损坏或任一检查点失败时，候选不能改变首个诊断。

## PowerShell 合成自动演练

此脚本新建独立 P1/P2 合成工作区、三代检查点、选择单和计划候选。两个 DOI 是纯合成输入，由本机离线解析。脚本保留生成的目录供检查，不删除任何文件。先按[本地离线验收入口](../CONTRIBUTING.md#工程环境与构建)准备 `$rlaRunPython`。

```powershell
$rlaRetentionBase = Join-Path ([IO.Path]::GetTempPath()) ('rla-retention-' + [guid]::NewGuid().ToString('N'))
$rlaRetentionCatalog = Join-Path $rlaRetentionBase 'catalog'
$rlaRetentionWorkspace = Join-Path $rlaRetentionBase 'intake'
$rlaRetentionRoot = Join-Path $rlaRetentionBase '审阅输入'
$rlaRetentionCheckpointRoot = Join-Path $rlaRetentionBase 'checkpoints'
$null = New-Item -ItemType Directory -Path $rlaRetentionBase
$null = New-Item -ItemType Directory -Path $rlaRetentionRoot
$null = New-Item -ItemType Directory -Path $rlaRetentionCheckpointRoot

$null = & $rlaRunPython -I -B -m rla workbench init-demo --workspace $rlaRetentionCatalog
if ($LASTEXITCODE -ne 0) { throw 'P1 合成目录初始化失败' }
$null = & $rlaRunPython -I -B -m rla intake init --root $rlaRetentionWorkspace --catalog-workspace $rlaRetentionCatalog
if ($LASTEXITCODE -ne 0) { throw 'P2 合成目录初始化失败' }

function New-RlaRetentionCheckpoint([int]$Generation) {
  $directory = Join-Path $rlaRetentionCheckpointRoot ('gen-' + $Generation)
  $lines = & $rlaRunPython -I -B -m rla intake checkpoint --root $rlaRetentionWorkspace --output $directory
  if ($LASTEXITCODE -ne 0) { throw "第 $Generation 代检查点生成失败" }
  $receipt = ($lines -join "`n") | ConvertFrom-Json
  $verifyLines = & $rlaRunPython -I -B -m rla intake verify-checkpoint --checkpoint $directory --checkpoint-sha256 $receipt.checkpoint_sha256
  if ($LASTEXITCODE -ne 0) { throw "第 $Generation 代检查点核验失败" }
  $verified = ($verifyLines -join "`n") | ConvertFrom-Json
  [pscustomobject]@{
    Generation = $Generation
    Directory = $directory
    Sha256 = $verified.checkpoint_sha256
    WorkspaceId = $verified.workspace_id
  }
}

$rlaGeneration10 = New-RlaRetentionCheckpoint 10
foreach ($doi in @('10.5555/rla.retention.alpha', '10.5555/rla.retention.beta')) {
  $scanLines = & $rlaRunPython -I -B -m rla intake scan --root $rlaRetentionWorkspace --doi $doi
  $scanExit = $LASTEXITCODE
  if ($scanExit -notin @(0, 1, 3)) { $scanLines; throw "合成 DOI 扫描失败：$doi" }
  $scan = ($scanLines -join "`n") | ConvertFrom-Json
  if ($scan.status -notin @('ready', 'needs_review', 'missing')) { throw "未预期的扫描状态：$($scan.status)" }
  if ($doi.EndsWith('alpha')) { $rlaGeneration20 = New-RlaRetentionCheckpoint 20 }
}
$rlaGeneration30 = New-RlaRetentionCheckpoint 30

$rlaWorkspaceIds = @(@($rlaGeneration10.WorkspaceId, $rlaGeneration20.WorkspaceId, $rlaGeneration30.WorkspaceId) | Select-Object -Unique)
if ($rlaWorkspaceIds.Count -ne 1) {
  throw '检查点工作区标识不一致'
}
$rlaSelection = [ordered]@{
  kind = 'rla_checkpoint_retention_selection'
  schema_version = 1
  workspace_id = $rlaGeneration10.WorkspaceId
  min_keep = 2
  generations = @(
    [ordered]@{ generation = 30; checkpoint_sha256 = $rlaGeneration30.Sha256; hold = $false }
    [ordered]@{ generation = 10; checkpoint_sha256 = $rlaGeneration10.Sha256; hold = $false }
    [ordered]@{ generation = 20; checkpoint_sha256 = $rlaGeneration20.Sha256; hold = $false }
  )
}
$rlaUtf8NoBom = [Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText((Join-Path $rlaRetentionRoot 'selection.json'), ($rlaSelection | ConvertTo-Json -Depth 8), $rlaUtf8NoBom)

$rlaSelected = @($rlaGeneration10, $rlaGeneration20, $rlaGeneration30)
$rlaPlanArgs = @('-I', '-B', '-m', 'rla', 'intake', 'checkpoint-retention', 'plan', '--root', $rlaRetentionRoot, '--selection', 'selection.json')
foreach ($item in $rlaSelected) { $rlaPlanArgs += @('--checkpoint', [string]$item.Generation, $item.Directory) }
$rlaPlanLines = & $rlaRunPython @rlaPlanArgs
if ($LASTEXITCODE -ne 0) { $rlaPlanLines; throw '保留计划未得到 ready 结果' }
$rlaPlanText = ($rlaPlanLines -join "`n") + "`n"
$rlaPlan = $rlaPlanText | ConvertFrom-Json
if ($rlaPlan.plan.status -ne 'ready') { throw '计划不是 ready' }
$rlaOldest = $rlaPlan.plan.generations | Where-Object generation -eq 10
if ($null -eq $rlaOldest -or $rlaOldest.decision -ne 'cleanup_candidate') { throw '最旧代没有成为预期的逻辑候选' }
$rlaCandidatePath = Join-Path $rlaRetentionRoot 'candidate.json'
$rlaPlanBytes = $rlaUtf8NoBom.GetBytes($rlaPlanText)
$rlaStream = [IO.FileStream]::new($rlaCandidatePath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try { $rlaStream.Write($rlaPlanBytes, 0, $rlaPlanBytes.Length) } finally { $rlaStream.Dispose() }

$rlaVerifyArgs = @('-I', '-B', '-m', 'rla', 'intake', 'checkpoint-retention', 'verify', '--root', $rlaRetentionRoot, '--selection', 'selection.json', '--candidate', 'candidate.json')
foreach ($item in $rlaSelected) { $rlaVerifyArgs += @('--checkpoint', [string]$item.Generation, $item.Directory) }
$rlaVerifyLines = & $rlaRunPython @rlaVerifyArgs
if ($LASTEXITCODE -ne 0) { $rlaVerifyLines; throw '候选逐字节核验失败' }
$rlaVerification = ($rlaVerifyLines -join "`n") | ConvertFrom-Json
if ($rlaVerification.status -ne 'matched' -or $rlaVerification.plan_sha256 -ne $rlaPlan.plan_sha256) { throw '匹配回执与计划摘要不一致' }
[pscustomobject]@{ status = $rlaPlan.plan.status; decisions = $rlaPlan.plan.generations | Select-Object generation, decision, reason; verification = $rlaVerification.status; plan_sha256 = $rlaPlan.plan_sha256 } | ConvertTo-Json -Depth 6
```

脚本结束时，计划仍然只是审阅材料。`candidate_bytes` 和 `retained_bytes` 按已核验逻辑字节相加，不会估算文件系统去重、压缩、硬链接或磁盘分配，也不授权删除检查点。若计划状态为 `hold`，应检查阻塞项并保留全部代次。

## 固定字节回归样本

根测试 `tests/test_checkpoint_retention.py` 固定核对选择单、`J(plan)`、完整计划 stdout 和匹配回执的长度与 SHA-256，并覆盖重复摘要后缀、附件计量、预算边界和检查点篡改。CLI 回归另测候选优先级、路径隔离、空 stdout 和输出断管。运行入口见[贡献指南](../CONTRIBUTING.md#p2-可恢复导入测试)。

## P5 跨存储就绪报告中的保留证据

`recovery-readiness --retention` 接收相同契约的选择单和计划候选，并从一次稳定读取的选择单重新构造计划，再按完整字节核对计划文件。检查点主代必须与报告的 `--checkpoint` 和摘要相符；计划 `hold` 或主代 `cleanup_candidate` 作为需人工复核状态报告。该组合只验证保留证据与检查点之间的声明关系，不执行删除或改变本手册的保留策略。 [完整用法](RECOVERY_READINESS.md) · [命令接口](../API.md#p5-跨存储恢复就绪检查)
