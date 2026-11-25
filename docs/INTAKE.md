# 可恢复导入、清洗与分类候选

P2 的本机命令读取显式选定的 PDF 或 DOI，可用一条本机 CSL 记录补充书目信息。RLA 保存候选，列出原值、建议值、出处、文件指纹和待复核项。新建、更新和附件关联在单独的 RLA 合成库演练，每项操作有自己的预览、批准和执行记录。 [命令接口](../API.md#p2-可恢复导入) · [ADR-0011](adr/0011-recoverable-intake.md)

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

确认原文关联的执行记录成功且对账无漂移后，再为 SI 单独预览。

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

本机合成验收的范围和证据见实施记录。真实 Zotero 新建、更新和关联、正式 Vault 及同步目标分别需要对应的实测与授权。 [阶段验收](IMPLEMENTATION_PLAN.md#p2-可恢复导入清洗与分类候选) · [目标验收条件](P0_PLAN.md#剩余依赖与验收条件)
