# 可恢复导入、清洗与分类候选

P2 的本机命令读取显式选定的 PDF 或 DOI，可用一条本机 CSL 记录补充书目信息。RLA 保存候选，列出原值、建议值、出处、文件指纹和待复核项。新建、更新和附件关联在单独的 RLA 合成库演练，每项操作有自己的预览、批准和执行记录。 [命令接口](../API.md#p2-可恢复导入) · [ADR-0011](adr/0011-recoverable-intake.md)

Obsidian 工作台也可新建书目、选择已有记录更新，或给该记录关联单份原文与补充材料。服务启动时绑定已初始化的 P2 合成库。桌面和命令行共用 P2 的审批、执行和对账网关，每次更新或关联各自冻结计划。 [工作台导入](WORKBENCH.md#导入合成书目) · [更新与附件](WORKBENCH.md#更新书目与关联附件)

## 准备合成库

使用安装了本轮开发 wheel 的解释器。示例创建两个新目录，将 P1 合成清单中的分类作为 P2 已有分类，并从示例 Vault 选取一份原文和一份 SI。后续操作使用 P2 根下的 Inbox。 [本机构建和安装](../CONTRIBUTING.md#工程环境与构建)

~~~powershell
$rlaCatalog = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-catalog-' + [guid]::NewGuid().ToString('N'))
$rlaIntake = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-intake-' + [guid]::NewGuid().ToString('N'))
& $rlaRunPython -I -B -m rla workbench init-demo --workspace $rlaCatalog
& $rlaRunPython -I -B -m rla intake init --root $rlaIntake --catalog-workspace $rlaCatalog
$rlaPdf = Join-Path $rlaIntake 'Inbox\合成原文.pdf'
$rlaSi = Join-Path $rlaIntake 'Inbox\合成补充.pdf'
[IO.File]::Copy((Join-Path $rlaCatalog 'vault\Assets\p01-original.pdf'), $rlaPdf, $false)
[IO.File]::Copy((Join-Path $rlaCatalog 'vault\Assets\p01-supplement.pdf'), $rlaSi, $false)
~~~

## 检查候选

~~~powershell
& $rlaRunPython -I -B -m rla intake scan --root $rlaIntake --pdf $rlaPdf `
  --csl (Join-Path $rlaCatalog 'source.csl.json') --index 0 `
  --version published --category-hint '理论与方法'
~~~

选 PDF 时保存原文件路径、字节数和 SHA-256。可换用 `--doi DOI` 构建离线候选。补充 CSL 时用 `--csl` 和零基 `--index` 指定一条记录。PDF 无 DOI 时，原文摘要仍可提供重复线索。缺失文件、未知版次和书目不齐会出现在候选证据中。正文与在线元数据留给单独的后续输入。

已有茉莉花辅助整理的条目可以保存前后标准 Zotero 快照。用 `plugin-result jasminum` 核对所选字段，再将新快照的单条 CSL 投影交给 `intake scan`。 [快照与投影用法](ZOTERO_PLUGIN_RESULTS.md#jasminum-元数据)

检查返回的 `candidate_id`、字段差异、版本和重复线索。同一 DOI 或原文摘要可提示重复，预印本、作者终稿和期刊版保留各自身份。可重复传入 `--category-hint` 核对多个分类。创建时若匹配多个分类，用 `--category` 选定其中一个已有分类。未填字段在更新时保留当前值。 [候选与授权设计](adr/0011-recoverable-intake.md)

如本地证据已声明关系，可在所选 CSL 项的 `relations` 数组中提供 `type`、`target` 和可选 `source`。例如 `{"type":"is-preprint-of","target":"10.5555/rla.demo.journal","source":"合成样本声明"}` 会作为版本关系证据。候选里的 `blocking_reasons` 标出必须先处理的输入问题，例如两个 DOI 不一致、原文缺少 PDF 文件头或 CSL 无法解析。

## 离线分类候选评估

`intake category-eval report` 用调用者选定的本机规则表和独立合成标注集评估分类候选。`verify` 可复算同一报告并核对已保存的原始字节。人工可查看候选、重叠和误差，写入仍按下节流程独立预览和批准。 [输入、门禁与演练](INTAKE_CATEGORY_EVAL.md)

## 预览并逐项执行

将读到的候选 ID 赋给 `$rlaCandidateId` 后预览新建。预览中核对目标、写前版本、变更和恢复位置。也可对已确认的记录单独预览更新或附件关系。附件关联需要选择父记录、Inbox 文件和 `pdf` 或 `si` 角色。

~~~powershell
& $rlaRunPython -I -B -m rla intake plan --root $rlaIntake create `
  --candidate $rlaCandidateId --category '理论与方法'
~~~

把获确认的 `plan_id` 和 `plan_sha256` 分别赋给 `$rlaPlanId` 和 `$rlaPlanSha`。执行请求的键由调用者保存，失去响应时先用计划号对账。需要重发同一请求时沿用原键。

~~~powershell
& $rlaRunPython -I -B -m rla intake approve --root $rlaIntake --plan $rlaPlanId --approve $rlaPlanSha
$rlaRequestKey = [guid]::NewGuid().ToString('N')
& $rlaRunPython -I -B -m rla intake apply --root $rlaIntake --plan $rlaPlanId --request-key $rlaRequestKey
& $rlaRunPython -I -B -m rla intake reconcile --root $rlaIntake --plan $rlaPlanId
~~~

用执行记录中的 `record_id` 作为 `$rlaRecordId`。先处理原文。新增关联会推进父记录修订，随后用新的修订预览 SI 计划。

~~~powershell
& $rlaRunPython -I -B -m rla intake plan --root $rlaIntake link-attachment `
  --target $rlaRecordId --file $rlaPdf --role pdf
~~~

将原文预览返回的 `plan_id` 和 `plan_sha256` 赋给 `$rlaPdfPlanId` 和 `$rlaPdfPlanSha`，再单独批准，用独立请求键执行并立即对账。

~~~powershell
& $rlaRunPython -I -B -m rla intake approve --root $rlaIntake --plan $rlaPdfPlanId --approve $rlaPdfPlanSha
$rlaPdfRequestKey = [guid]::NewGuid().ToString('N')
& $rlaRunPython -I -B -m rla intake apply --root $rlaIntake --plan $rlaPdfPlanId --request-key $rlaPdfRequestKey
& $rlaRunPython -I -B -m rla intake reconcile --root $rlaIntake --plan $rlaPdfPlanId
~~~

确认原文关联的执行记录成功且对账无漂移后，建立第一代检查点。使用尚不存在的新目录，并另行保存成功回执和 `checkpoint_sha256`。两代检查点的核验与恢复见[后文](#两代检查点核验与恢复)。

~~~powershell
$rlaCheckpointOne = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-checkpoint-1-' + [guid]::NewGuid().ToString('N'))
$rlaReceiptOne = & $rlaRunPython -I -B -m rla intake checkpoint --root $rlaIntake --output $rlaCheckpointOne
if ($LASTEXITCODE -ne 0) { throw '第一代检查点生成失败' }
# 从 $rlaReceiptOne 读取 checkpoint_sha256，赋给 $rlaCheckpointShaOne，并连同回执保存到库外。
~~~

完成第一代检查点后，再为 SI 单独预览。

~~~powershell
& $rlaRunPython -I -B -m rla intake plan --root $rlaIntake link-attachment `
  --target $rlaRecordId --file $rlaSi --role si
~~~

将 SI 预览返回的 `plan_id` 和 `plan_sha256` 赋给 `$rlaSiPlanId` 和 `$rlaSiPlanSha`，用另一个独立请求键单独批准、执行并对账。

~~~powershell
& $rlaRunPython -I -B -m rla intake approve --root $rlaIntake --plan $rlaSiPlanId --approve $rlaSiPlanSha
$rlaSiRequestKey = [guid]::NewGuid().ToString('N')
& $rlaRunPython -I -B -m rla intake apply --root $rlaIntake --plan $rlaSiPlanId --request-key $rlaSiRequestKey
& $rlaRunPython -I -B -m rla intake reconcile --root $rlaIntake --plan $rlaSiPlanId
~~~

输入字节或目标版本变化后重新扫描、预览和批准。对账按计划检查修订、附件包及执行记录，也可补记已核实的效果。根据 JSON 中的 `status` 和 `retry` 决定后续操作。显示部分效果或漂移时保留文件和证据。`status --root` 显示合成库的活动修订与流程状态。

## 检查状态版本兼容性

重开前可用 `check-compat` 单独检查 P2 合成库或检查点触发账本。每次调用只选择一个固定目标：

~~~powershell
& $rlaRunPython -I -B -m rla intake check-compat --root $rlaIntake
& $rlaRunPython -I -B -m rla intake check-compat --state $rlaTrigger
~~~

`--root` 核对 P2 标记、`state/intake.sqlite3` 的 v1 结构和库身份；`--state` 核对 `binding.json`、`trigger.sqlite3` 的 v1 结构和绑定摘要。兼容性依据包含自动索引在内的固定 SQLite 结构指纹，不会从待检查数据库学习新基线。两种模式均用只读连接，在同一 SQLite 快照中读取结构和身份/版本；不会创建主库、修补或迁移状态。只访问约定名称的标记、绑定和主库及受限 SQLite 旁文件，不读取 stdin、任意数据库路径、PDF、SI 或凭据。

成功时交付 `status: "compatible"` 以及存储类型、32 个十六进制字符的身份、版本和结构 SHA-256。`--state` 不检查绑定路径所指的检查点是否在线，也不读取检查点或历史回执，因此可用于检查点离线时核对账本本身。SQLite `BUSY` 或 `LOCKED` 在有界等待结束后以退出码 `1` 交付 `{"status":"busy"}`；参数或路径文本错误以 `usage_error` 和退出码 `2` 返回；缺少选定目录、标记/绑定或主库以 `state_missing` 和退出码 `3` 返回；存在但身份、版本、布局、文件类型或路径边界不符以 `state_invalid` 和退出码 `3` 返回；其他读取或快照错误以 `state_unavailable` 和退出码 `3` 返回。固定失败的 stdout 为空，stderr 只有一个错误代码和 LF。stdout 写入失败以 `output_error` 和退出码 `4` 返回。

正常的 P2 重开入口在业务读取前执行同一兼容性准入。每个 P2 写阶段还会在取得 `BEGIN IMMEDIATE` 锁后、第一项业务 SQL 或文件写入前再次核对布局及身份/版本。`checkpoint` 在创建输出目录前核对源库；`restore` 在检查或冻结目标附件包前核对已预留的恢复库。触发账本的 `tick`（含显式重试）和 `due` 在账本事务内先核对结构和绑定，再访问历史尝试或检查点。结构或版本不兼容时保留现场，不自动升级或修复；触发账本固定返回 `state_invalid`。

## 检查点与新库恢复

选择可信本机目录下尚不存在的检查点和恢复根。检查点保存书目修订、关联、候选及已关联附件的完整字节。先读取 `checkpoint` 返回的摘要，再用该摘要预览恢复到新根。

~~~powershell
$rlaCheckpoint = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-checkpoint-' + [guid]::NewGuid().ToString('N'))
$rlaRestored = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-restored-' + [guid]::NewGuid().ToString('N'))
& $rlaRunPython -I -B -m rla intake checkpoint --root $rlaIntake --output $rlaCheckpoint
& $rlaRunPython -I -B -m rla intake restore-plan --checkpoint $rlaCheckpoint `
  --checkpoint-sha256 $rlaCheckpointSha --root $rlaRestored
~~~

确认恢复预览中的版本、关系、附件和目标，将恢复计划 SHA-256 赋给 `$rlaRestoreSha`，再执行。新库保持暂停，旧计划的批准和租约留在原库。决定继续处理待办时显式运行 `resume --root`，重新核对候选涉及的来源路径和字节，再创建新计划。

~~~powershell
& $rlaRunPython -I -B -m rla intake restore --root $rlaRestored --approve $rlaRestoreSha
& $rlaRunPython -I -B -m rla intake status --root $rlaRestored
~~~

### 两代检查点核验与恢复

第一代检查点已在原文关联完成后建立。按“预览并逐项执行”完成 SI 的冻结、批准、执行和对账，确认 SI 执行记录成功且对账无漂移后，建立第二代检查点。第二代使用独立的新目录，并另行保存回执和摘要。

~~~powershell
$rlaCheckpointTwo = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-checkpoint-2-' + [guid]::NewGuid().ToString('N'))
$rlaReceiptTwo = & $rlaRunPython -I -B -m rla intake checkpoint --root $rlaIntake --output $rlaCheckpointTwo
if ($LASTEXITCODE -ne 0) { throw '第二代检查点生成失败' }
# 从 $rlaReceiptTwo 读取 checkpoint_sha256，赋给 $rlaCheckpointShaTwo，并连同回执保存到库外。
~~~

恢复前先核验选定代次。检查点摘要用于核验检查点，恢复计划摘要用于单独批准恢复计划。默认核验第二代。

~~~powershell
# 第二代核验失败时，人工核验第一代，再把下面两行换成第一代的目录与摘要并重跑本块。
$rlaSelectedCheckpoint = $rlaCheckpointTwo
$rlaSelectedCheckpointSha = $rlaCheckpointShaTwo
& $rlaRunPython -I -B -m rla intake verify-checkpoint --checkpoint $rlaSelectedCheckpoint --checkpoint-sha256 $rlaSelectedCheckpointSha
if ($LASTEXITCODE -ne 0) { throw '选定代次核验失败。人工核验第一代并替换选定变量后重试' }
~~~

成功回执的 `status` 为 `verified`，并给出工作区标识、检查点版本、摘要和数量，不含目录位置。把同一检查点复制到另一个可信目录后，用原摘要仍得到相同回执。摘要不符时报告 `checkpoint_changed`，内容、版本或布局不符时报告 `checkpoint_invalid`，两者都以退出码 `3` 结束，不修改检查点，也不创建恢复根。

选定代次通过核验后，为它建立独立的新恢复根并冻结预览。预览返回本次的 `plan_sha256` 和逐项 `review`。

~~~powershell
$rlaRestoredSelected = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-restored-selected-' + [guid]::NewGuid().ToString('N'))
$rlaRestorePreviewJson = & $rlaRunPython -I -B -m rla intake restore-plan --checkpoint $rlaSelectedCheckpoint --checkpoint-sha256 $rlaSelectedCheckpointSha --root $rlaRestoredSelected
if ($LASTEXITCODE -ne 0) { $rlaRestorePreviewJson; throw '恢复预览失败' }
$rlaRestorePreview = ($rlaRestorePreviewJson -join "`n") | ConvertFrom-Json
$rlaRestorePreview | ConvertTo-Json -Depth 20
$rlaReviewCount = @($rlaRestorePreview.review).Count
if ($rlaReviewCount -ne $rlaRestorePreview.packages) { throw '预览附件数量不一致' }
$rlaReviewKeys = 'record_id','revision','relation','role','sha256','source_name','target'
foreach ($rlaItem in $rlaRestorePreview.review) {
  $rlaMissing = @($rlaReviewKeys | Where-Object { $null -eq $rlaItem.PSObject.Properties[$_].Value })
  if ($rlaMissing.Count -ne 0) { throw "预览缺少字段 $($rlaMissing -join ', ')" }
}
~~~

只把本次预览返回的 `plan_sha256` 用于当前批准。把它赋给 `$rlaRestorePlanSha`，不要沿用上文或其他计划的 `$rlaRestoreSha`。

~~~powershell
$rlaRestorePlanSha = $rlaRestorePreview.plan_sha256
$rlaRestoreResultJson = & $rlaRunPython -I -B -m rla intake restore --root $rlaRestoredSelected --approve $rlaRestorePlanSha
if ($LASTEXITCODE -ne 0) { $rlaRestoreResultJson; throw '恢复执行失败' }
$rlaRestoreResult = ($rlaRestoreResultJson -join "`n") | ConvertFrom-Json
$rlaRestoreResult | ConvertTo-Json -Depth 20
if ($rlaRestoreResult.status -ne 'complete' -or $rlaRestoreResult.plan_sha256 -ne $rlaRestorePlanSha -or $rlaRestoreResult.paused -ne $true -or $rlaRestoreResult.verification.snapshot -ne 'match' -or $rlaRestoreResult.verification.packages -ne $rlaReviewCount -or $rlaRestoreResult.verification.attachments -ne $rlaReviewCount) { throw '恢复结果与预览不一致' }
~~~

恢复完成后读取状态。预览的 `plan.snapshot` 是文件描述。按其中的 `path` 从选定检查点读取 `snapshot.json`，用 `sha256` 核对文件。再把快照中的 `active_revisions` 和活动记录数对照状态。

~~~powershell
$rlaSnapshotPath = Join-Path $rlaSelectedCheckpoint $rlaRestorePreview.plan.snapshot.path
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $rlaSnapshotPath).Hash.ToLowerInvariant() -ne $rlaRestorePreview.plan.snapshot.sha256) { throw '快照摘要不一致' }
$rlaSnapshot = Get-Content -Raw -LiteralPath $rlaSnapshotPath | ConvertFrom-Json
$rlaActiveCount = @($rlaSnapshot.active_revisions.PSObject.Properties).Count
if ($rlaActiveCount -ne $rlaRestorePreview.counts.active_records) { throw '快照活动记录数量不一致' }
$rlaRestoreStatusJson = & $rlaRunPython -I -B -m rla intake status --root $rlaRestoredSelected
if ($LASTEXITCODE -ne 0) { throw '恢复库状态读取失败' }
$rlaRestoreStatus = ($rlaRestoreStatusJson -join "`n") | ConvertFrom-Json
$rlaRestoreStatus | ConvertTo-Json -Depth 20
if ($rlaRestoreStatus.paused -ne $true) { throw '恢复库未保持暂停' }
if (@($rlaRestoreStatus.active_revisions.PSObject.Properties).Count -ne $rlaActiveCount) { throw '恢复库活动记录数量不一致' }
foreach ($rlaExpected in $rlaSnapshot.active_revisions.PSObject.Properties) {
  $rlaActual = $rlaRestoreStatus.active_revisions.PSObject.Properties[$rlaExpected.Name]
  if ($null -eq $rlaActual -or $rlaActual.Value -ne $rlaExpected.Value) { throw "活动修订不一致 $($rlaExpected.Name)" }
}
~~~

按本次预览的 `review` 只读回读新根。记录文件核对关系，附件文件核对 SHA-256。

~~~powershell
foreach ($rlaItem in $rlaRestorePreview.review) {
  $rlaRecordPath = Join-Path $rlaRestoredSelected "library\records\$($rlaItem.record_id)\r$($rlaItem.revision).json"
  $rlaRecord = Get-Content -Raw -LiteralPath $rlaRecordPath | ConvertFrom-Json
  if ($rlaRecord.record_id -ne $rlaItem.record_id -or $rlaRecord.revision -ne $rlaItem.revision) { throw "记录版本不一致 $rlaRecordPath" }
  $rlaMember = $rlaRecord.attachments | Where-Object {
    $rlaMemberRelation = if ($null -ne $_.PSObject.Properties['relation']) { $_.relation } else { $_.attachment_id }
    $rlaMemberRelation -eq $rlaItem.relation
  }
  if ($null -eq $rlaMember -or $rlaMember.role -ne $rlaItem.role -or $rlaMember.sha256 -ne $rlaItem.sha256 -or $rlaMember.source_name -ne $rlaItem.source_name -or $rlaMember.bytes -ne $rlaItem.bytes) { throw "记录关系不一致 $($rlaItem.record_id)" }
  $rlaAttachment = Join-Path $rlaItem.target (Join-Path 'attachment' $rlaItem.source_name)
  if (-not (Test-Path -LiteralPath $rlaAttachment -PathType Leaf)) { throw "附件缺失 $rlaAttachment" }
  if ((Get-FileHash -Algorithm SHA256 -LiteralPath $rlaAttachment).Hash.ToLowerInvariant() -ne $rlaItem.sha256) { throw "附件摘要不一致 $rlaAttachment" }
}
~~~

恢复不会自动 `resume`。需要继续处理时显式运行 `resume --root $rlaRestoredSelected`，重新核对候选涉及的来源路径和字节，再创建新计划。

恢复中断或需要复盘时，保留恢复根和证据。完整目标可用原计划摘要重放 `restore`。它会只读核对并复用已有目标。目标状态不明时不要删除或覆盖，保留现场交后续核对。

人工选择第一代时，把 `$rlaSelectedCheckpoint` 和 `$rlaSelectedCheckpointSha` 换成第一代的目录与可信摘要，核验通过后重新执行上面的预览、批准、恢复和回读。第一代恢复后列出两代之间已知的变更缺口，例如第二代中已记录的书目修订、附件关系或候选。按缺口重新扫描、预览和批准。

两代都无法核验或恢复时，保留两代检查点、恢复根、摘要、回执和失败输出。不要删除或改写现场，交由后续核对。

### 多代检查点保留计划与核验

需要比较多代检查点时，单独准备一份选择单 v1，写入每代的代号、可信清单 SHA-256 和 `hold` 标志，再通过 `checkpoint-retention plan` 显式列出全部检查点目录。命令会逐代完成恢复流程的只读核验，再按不同清单摘要、未解决引用和最低连续后缀生成保留理由。不会扫描目录发现检查点，也不会删除或改写任何文件。

保存 `plan` 的 stdout 后，可用 `checkpoint-retention verify` 对同一选择单、同一组检查点和候选文件重建计划并逐字节核对。`cleanup_candidate` 只标记待人工审阅的代次，不表示安全删除或可释放的磁盘空间。参数、选择单键集、预算、固定输出和可复跑的 PowerShell 合成演练见[多代检查点保留契约](CHECKPOINT_RETENTION.md) · [命令接口](../API.md#多代检查点保留计划与核验) · [ADR-0016](adr/0016-offline-checkpoint-retention.md)。

### 单次检查点触发与重试

`checkpoint-trigger` 供外部调度方在自有报时下逐次调用，不创建服务、循环或定时器。`init` 先复用 `verify_checkpoint` 核验选定检查点，再排他新建控制目录、`binding.json` 和 `trigger.sqlite3`，是该账本唯一的创建入口。`binding.json` 保存控制目录与检查点的绝对路径、清单摘要、`workspace_id`、触发器标识和绑定版本。SQLite 的 `meta` 只保存账本类型、版本及绑定文件的 SHA-256。已存在的控制目录保持原字节，需要换绑另一份检查点时使用新的控制目录。控制目录必须位于检查点之外，也不能位于 P1/P2 合成工作区等保留位置。重开时先核对控制目录、保留位置和绑定文件，再打开既有普通主库，搬动后的控制目录固定拒绝。

下例在 PowerShell 7.6 实测。先初始化一次控制目录，再在该目录上逐次触发。解析回执使用 `ConvertFrom-Json -DateKind String`，保留 `slot` 的原 UTC 文本。

~~~powershell
$rlaTrigger = Join-Path ([IO.Path]::GetTempPath()) ('rla-p2-trigger-' + [guid]::NewGuid().ToString('N'))
& $rlaRunPython -I -B -m rla intake checkpoint-trigger init --state $rlaTrigger `
  --checkpoint $rlaSelectedCheckpoint --checkpoint-sha256 $rlaSelectedCheckpointSha
if ($LASTEXITCODE -ne 0) { throw '触发器初始化失败' }
~~~

在同一控制目录下，每次运行本块取当前 UTC 整秒时刻。要取回某次回执，使用该次调用的原时刻和重试参数重发。

~~~powershell
$rlaTriggerSlot = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", [Globalization.CultureInfo]::InvariantCulture)
$rlaTickJson = & $rlaRunPython -I -B -m rla intake checkpoint-trigger tick --state $rlaTrigger --slot $rlaTriggerSlot
$rlaTickCode = $LASTEXITCODE
if ($rlaTickJson) {
    $rlaTickJson -join "`n" | ConvertFrom-Json -DateKind String | ConvertTo-Json -Depth 20
}
~~~

每次 `tick` 只处理一个显式 UTC 整秒时刻，并在一个 `BEGIN IMMEDIATE` 事务内完成判断与至多一次检查点读取。结果按 `status` 区分。

| 状态 | 退出码 | 含义 |
| --- | --- | --- |
| `verified` | `0` | 检查点通过只读核验，回执已保存。 |
| `not_due` | `0` | 该时刻尚未到期，不读取检查点，也不入账。 |
| `obsolete` | `0` | 该时刻早于最新已提交时刻且未处理过，不读取检查点，也不入账。 |
| `failed` | `3` | 固定报告 `checkpoint_changed` 或 `checkpoint_invalid`，失败回执已保存并暂停触发器。 |
| `paused` | `1` | 触发器中存在未解除的失败，新的到期时刻不读取检查点，也不入账。 |
| `busy` | `1` | 有界锁等待超时，数据库未变更，可按原命令安全重发。 |

同一控制目录以 `(slot, retry-of)` 为唯一键。已提交的请求按原回执字节和原退出码重放，不重新读取检查点，即使触发器已暂停或已进入下一时刻。每个请求键至多提交一份回执。提交前中止的调用没有该键的回执，按原命令重发时可以再次核验检查点。已提交的键不会再次核验。首次尝试使用固定空 `retry-of`，不要为新的时刻自行填写该参数。

失败后先核对失败回执的 `status`、`diagnostic`、`slot`、`attempt` 和退出码，确认检查点字节或清单变化的原因已经处理。只有已经取得并交付的失败回执才可作为重试依据。把 `--retry-of` 设为该回执中的 `receipt_sha256` 后才会重试。不要手工重算摘要。成功的重试解除暂停，失败的重试追加新尝试和新摘要。已用过的摘要只重放对应尝试，不能再次触发执行。其他摘要、错误时刻或没有失败记录的重试请求以固定代码拒绝，且不读取检查点。

~~~powershell
$rlaTickText = $rlaTickJson -join "`n"
if ($rlaTickCode -ne 3 -or -not $rlaTickText) {
    throw '没有已交付的失败回执'
}
$rlaTickReceipt = $rlaTickText | ConvertFrom-Json -DateKind String
if ($rlaTickReceipt.status -ne 'failed' -or -not $rlaTickReceipt.receipt_sha256) {
    throw '没有已交付的失败回执'
}
$rlaTickReceipt | Select-Object status, diagnostic, slot, attempt, receipt_sha256
~~~

核对诊断并修复检查点后，在同一个 PowerShell 会话中单独运行重试。

~~~powershell
& $rlaRunPython -I -B -m rla intake checkpoint-trigger tick --state $rlaTrigger `
  --slot $rlaTickReceipt.slot --retry-of $rlaTickReceipt.receipt_sha256
~~~

成功、失败、`not_due`、`obsolete`、`paused` 和 `busy` 结果都以规范 JSON 写入 stdout。成功和失败回执都含 `trigger_id`、`slot`、`attempt`、`checkpoint_sha256`、`status` 和 `receipt_sha256`，另带核验结果或固定诊断。回执先提交后输出。固定检查点失败以 `failed` 回执写入 stdout 并退出 `3`。其他固定拒绝只把代码写入 stderr，stdout 为空。若 `tick` 在提交后无法写出结果而退出 `4`，回执已经保存。重发同一命令即可取回原回执，不要更换时刻或摘要。状态异常、回执损坏或账本无法读取时按固定代码失败，不自动修复、覆盖或删除账本。

本手册只覆盖显式合成库中由 RLA 管理的书目修订、候选、关系和已关联附件。未链接的 Inbox 原件、手写文件以及批准、请求键、租约和回执等运行权证不在检查点核验或恢复承诺内，继续留在各代工作区和计划记录中。

本机合成验收的范围和证据见实施记录。真实 Zotero 新建、更新和关联、正式 Vault 及同步目标分别需要对应的实测与授权。 [阶段验收](IMPLEMENTATION_PLAN.md#p2-可恢复导入清洗与分类候选) · [目标验收条件](P0_PLAN.md#剩余依赖与验收条件)

### 有限窗口检查点调度

`checkpoint-trigger due` 用显式起点、间隔和时段数核对一次投递。它由本机前台进程逐次启动，共用 `init` 建立的控制目录，也可重开 dev14 建立的目录。安排一轮演练时保存 `--start`、`--every-seconds`、`--slots` 和 `--state`，每次唤醒另外记录 `--wake`。`--start` 和 `--wake` 都使用 UTC 整秒。命令用取得写锁后的本机 UTC 判断是否到期。 [参数和判定顺序](../API.md#p2-可恢复导入)

下例沿用上面的 `$rlaRunPython` 和 `$rlaTrigger`。从一个独立初始化的合成触发器开始，在一个 40 秒窗口内做三次前台投递。每次输出都包含相应状态，只有已提交的核验会产生回执。

~~~powershell
$rlaDueFormat = "yyyy-MM-ddTHH:mm:ssZ"
$rlaDueCulture = [Globalization.CultureInfo]::InvariantCulture
$rlaDueStart = [DateTime]::UtcNow.ToString($rlaDueFormat, $rlaDueCulture)
$rlaDuePeriod = 10
$rlaDueSlots = 4

foreach ($rlaDueDelay in 0, 10, 10) {
    if ($rlaDueDelay -gt 0) { Start-Sleep -Seconds $rlaDueDelay }
    $rlaDueWake = [DateTime]::UtcNow.ToString($rlaDueFormat, $rlaDueCulture)
    & $rlaRunPython -I -B -m rla intake checkpoint-trigger due --state $rlaTrigger `
      --start $rlaDueStart --every-seconds $rlaDuePeriod --slots $rlaDueSlots --wake $rlaDueWake
    if ($LASTEXITCODE -ne 0) { break }
}
~~~

重启后继续原窗口。新唤醒取新的 UTC 投递时刻，漏跑的旧时段跳过。补送或核对单次投递时保留原 `--wake`，只重发循环中的 `due` 命令。同一时段重复投递会取得该时段的最新回执。历史投递缺少回执时，根据当前时间报告 `missed` 或 `window_closed`。`busy` 可重送原投递。`clock_behind` 说明账本中有晚于当前本机时钟的尝试，核对时钟后再投递。

触发器暂停时，`due` 优先输出当前失败回执。核对并处理诊断后，用该回执的 `slot` 与 `receipt_sha256` 按上文显式重试。成功后可继续调度。同一时段的 `due` 可取得成功重试的回执，按原请求键执行 `tick` 可取回首次失败的回执。固定窗口到期后保留账本，供结果核对。 [P5 实施进度](IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)

### P5 跨存储只读恢复就绪检查

`recovery-readiness` 可将这里的 P2 合成库、一个经摘要选定的检查点，以及对应的 P1 工作台作为必选输入。P2 探针在单个只读事务内核对布局指纹、目录标记和元数据，并投影来源工作区、暂停状态、恢复阶段和未完成写入。检查点恢复验证成功且目标库的导入队列保持暂停，是预期的就绪观察；存在 `claimed`/`partial` 意图、`applying` 计划或未完成恢复阶段会阻塞。可选的触发账本需与同一检查点绑定。此命令不恢复库、不继续队列，也不执行保留计划清理。 [操作手册](RECOVERY_READINESS.md) · [命令接口](../API.md#p5-跨存储恢复就绪检查)
