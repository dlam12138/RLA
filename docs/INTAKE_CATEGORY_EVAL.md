# P2 离线分类候选评估

`intake category-eval` 用人工标注的独立合成样本评估本机规则表。报告保留低分线索、未归类样本、重叠项和预测差异，供人复核。报告与核验回执都固定包含 `decision_boundary: "human_review_required"` 和 `auto_write_authorized: false`。真实资料上的分类质量需要按实际来源与标注流程另行验证。 [分类评估决策](adr/0020-offline-intake-category-evaluation.md)

## 调用和文件边界

~~~text
python -I -B -m rla intake category-eval report --root ROOT --rules RULES.json --benchmark BENCHMARK.json
python -I -B -m rla intake category-eval verify --root ROOT --rules RULES.json --benchmark BENCHMARK.json --candidate REPORT.json
~~~

指定可信的本机盘符绝对目录（卷根以下）和各角色的直属普通 `.json` 文件名。后缀比较忽略大小写，各名称忽略大小写后须不同，且须对应不同物理文件。拒绝链接、重解析点和多硬链接文件。命令只读取点名文件，每份上限 1,048,576 字节。ROOT 身份在整个调用中复核。目录扫描、SQLite、网络和写入网关均在此入口之外。

使用严格 UTF-8 JSON。拒绝 BOM、重复键、`NaN` 和正负 `Infinity` 字面量、非法 Unicode 和额外字段。版本字段为整数 `1`。分类键、词条键和样本 ID 各自唯一，并匹配 ASCII `[a-z][a-z0-9_]{0,31}`。

| 对象 | 精确字段与约束 |
| --- | --- |
| 规则表 | `kind` 固定为 `rla_intake_category_rules`，另有 `schema_version` 和 `categories`。包含 1–16 类。 |
| 分类 | `key`、`p2_name`、`terms`。名称 1–256 码点，按 NFKC、大小写折叠和空白折叠后非空且唯一。每类 1–8 个词条，全表至多 64 个。 |
| 词条 | `key`、`phrase`。词条键全表唯一，短语 1–64 码点，规范化后含 1–4 个词元。同类拒绝重复的规范短语，跨类可用不同词条键定义相同短语。 |
| 标注集 | `kind` 固定为 `rla_intake_category_benchmark`，另有 `schema_version`、`evidence_kind: "synthetic"`、`split: "held_out"`、`rules_sha256` 和 `samples`。摘要为规则表原始字节的 64 位小写十六进制 SHA-256。包含 0–128 条样本。 |
| 样本 | `id`、`title`、`abstract`、`keywords`、`journal`、`gold`。标题、摘要、期刊各至多 256、2,048、128 码点，允许空字符串。关键词为 0–16 项，每项 1–64 码点并含至少一个词元。`gold` 是无重复的已声明分类键数组，允许空数组。 |

文本拒绝 Unicode 类别 `Cc`、`Cf`、`Cs`、`Zl` 和 `Zp`。样本书目文本容许 TAB、CR 和 LF 作为分隔符。单次标注集合计至多 65,536 个词元、2,048 条去重命中证据，规范报告至多 1,048,576 字节。超预算时整份拒绝。

## 打分和核验

打分器只接收标题、摘要、关键词和期刊。先做 NFKC 与大小写折叠，字母和数字组成词元，组合标记只能延续已有词元。短语匹配同一字段内连续的完整词元，各关键词单独处理。每个分类、词条与字段的组合最多计一次。标题、关键词、摘要、期刊权重依次为 4、3、2、1。候选保留所有正分，按降分再按分类键排序，命中按字段名再按词条键排序。

按达到 4 分的分类数决定样本状态。0 类为 `abstain`，1 类为 `suggested`，至少 2 类为 `overlap_review`。预测数组按分类键排序。计算逐类 TP、FP、FN、TN，并用各类计数之和计算微平均精确率、召回率和 F1。预测集合与金标集合完全相等时计一次精确匹配，包括两者皆空。比例显示为 `10000 * 分子 // 分母`，分母为零输出 `null`。门禁比较整数乘积，等于阈值时通过。

| 门禁 | `gates` 字段 | 阈值 | 未达标代码 |
| --- | --- | --- | --- |
| 标注样本数 | `min_samples` | 至少 4 | `sample_too_small` |
| 每类金标数 | `min_gold_per_category` | 至少 1 | `category_without_gold` |
| 微平均精确率 | `min_precision_bp` | 至少 8,000 基点 | `precision_low` |
| 微平均召回率 | `min_recall_bp` | 至少 8,000 基点 | `recall_low` |
| 精确匹配率 | `min_exact_bp` | 至少 7,500 基点 | `exact_low` |
| 未归类率 | `max_abstain_bp` | 至多 2,500 基点 | `abstain_high` |
| 重叠复核率 | `max_overlap_bp` | 至多 5,000 基点 | `overlap_high` |

任一有门禁的比例分母为零时记录 `undefined_metric`。有阻塞项时报告为 `attention_required`，否则为 `ready`。阻塞码去重后按 ASCII 升序输出。

报告为 `rla_intake_category_eval_report` v1，交付规范 JSON（UTF-8、无 BOM、键排序、两空格缩进、保留 Unicode、单个 LF）。字段为 `kind`、`schema_version`、`evidence_kind`、`split`、`rules_sha256`、`benchmark_sha256`、`decision_boundary`、`auto_write_authorized`、`status`、`blockers`、`gates`、`metrics`、`per_category`、`samples` 和 `errors`。

- `metrics` 包含 `samples`、`exact`、`abstain`、`overlap_review`、`tp`、`fp`、`fn`、`precision_bp`、`recall_bp`、`f1_bp`、`exact_bp`、`abstain_bp`、`overlap_bp`。
- `per_category` 按分类键排序，每项包含 `category`、`tp`、`fp`、`fn`、`tn`。
- `samples` 按 ID 排序，每项包含 `id`、`state`、`predicted`、`candidates`。候选包含 `category`、`score`、`hits`，命中只列 `field` 与 `term` 键。
- `errors` 只列预测与金标不一致的样本，按 ID 排序。每项为 `id`、`missing`、`extra`，后两个数组按分类键排序。

输出省略路径、书目原文与命中片段。调用者可自行保存报告 stdout 的原始字节。`verify` 完整重建报告后，限量读取候选并逐字节比对。匹配时输出 `rla_intake_category_eval_verification` v1 回执，字段为 `kind`、`schema_version`、`status: "matched"`、`report_status`、`report_sha256`、`candidate_bytes`、`decision_boundary`、`auto_write_authorized`。任何字节差异都拒绝匹配，包括增减空白、改变换行或添加 BOM。

| 退出码 | 结果 |
| --- | --- |
| 0 | `ready` 报告、匹配的 `ready` 回执，或帮助。 |
| 1 | `attention_required` 报告或对应的匹配回执，stderr 为空。 |
| 2 | 参数、路径绑定或根身份错误，stderr 为 `usage_error`。 |
| 3 | 文件、契约、预算或候选错误，仅交付固定 stderr 代码。 |
| 4 | stdout 交付失败，stderr 为 `output_error`。 |

先检查参数、根与文件角色重绑定。然后依次核对规则表、标注集、规则摘要、派生预算与候选。规则与标注集内部先判断 `rules_unreadable` 或 `benchmark_unreadable`，再判断 `invalid_json`、`unsupported_version`、`rules_invalid` 或 `benchmark_invalid`。正确的 `kind` 搭配非 `1` 的整数版本返回 `unsupported_version`。后续拒绝码依次为 `rules_digest_mismatch`、`evaluation_limit`、`candidate_unreadable`、`candidate_mismatch`。退出 `2` 或 `3` 时 stdout 为空，固定诊断以 LF 结束。

## PowerShell 合成演练

在 PowerShell 7.6.4 中，将 `$rlaRunPython` 设置为已离线安装 dev22 wheel 的解释器绝对路径，然后运行整个代码块。脚本用独立临时目录生成两套标注，排他保存报告并验证两份回执，随后检查已有报告无法被重复保存。演练目录留在本机，供检查报告与回执。 [本机离线构建](../CONTRIBUTING.md#工程环境与构建)

~~~powershell
if (-not $rlaRunPython -or -not [IO.Path]::IsPathFullyQualified($rlaRunPython)) {
    throw 'Set $rlaRunPython to the absolute path of the installed dev22 interpreter.'
}
$categoryEvalRoot = [IO.Directory]::CreateTempSubdirectory('rla-category-eval-').FullName

function Save-CategoryEvalFile([string]$Name, [byte[]]$Bytes) {
    $path = Join-Path $categoryEvalRoot $Name
    $file = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try { $file.Write($Bytes, 0, $Bytes.Length) } finally { $file.Dispose() }
}

function Invoke-CategoryEval(
    [string]$Action, [string]$Benchmark, [string]$Candidate, [int]$ExpectedExit
) {
    $start = [Diagnostics.ProcessStartInfo]::new($rlaRunPython)
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $arguments = @('-I', '-B', '-m', 'rla', 'intake', 'category-eval', $Action,
        '--root', $categoryEvalRoot, '--rules', 'rules.json', '--benchmark', $Benchmark)
    if ($Action -eq 'verify') { $arguments += @('--candidate', $Candidate) }
    foreach ($argument in $arguments) { $start.ArgumentList.Add($argument) }
    $process = [Diagnostics.Process]::Start($start)
    $buffer = [IO.MemoryStream]::new()
    try {
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $process.StandardOutput.BaseStream.CopyTo($buffer)
        $process.WaitForExit()
        $stderr = $stderrTask.GetAwaiter().GetResult()
        if ($process.ExitCode -ne $ExpectedExit -or $stderr) {
            throw "Unexpected exit $($process.ExitCode) for $Action, stderr=$stderr"
        }
        return ,($buffer.ToArray())
    } finally {
        $buffer.Dispose()
        $process.Dispose()
    }
}

$rules = @'
{"kind":"rla_intake_category_rules","schema_version":1,"categories":[{"key":"method","p2_name":"Method","terms":[{"key":"cat","phrase":"cat"}]},{"key":"evidence","p2_name":"Evidence","terms":[{"key":"probe","phrase":"probe"}]}]}
'@
$rulesBytes = [Text.Encoding]::UTF8.GetBytes($rules)
Save-CategoryEvalFile 'rules.json' $rulesBytes
$digest = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($rulesBytes)).ToLowerInvariant()
$benchmark = @{
    kind = 'rla_intake_category_benchmark'
    schema_version = 1
    evidence_kind = 'synthetic'
    split = 'held_out'
    rules_sha256 = $digest
    samples = @(
        @{ id = 'a1'; title = 'Cat'; abstract = ''; keywords = @(); journal = ''; gold = @('method') }
        @{ id = 'a2'; title = 'Probe'; abstract = ''; keywords = @(); journal = ''; gold = @('evidence') }
        @{ id = 'a3'; title = 'Cat and Probe'; abstract = ''; keywords = @(); journal = ''; gold = @('method', 'evidence') }
        @{ id = 'a4'; title = 'Catalysis'; abstract = ''; keywords = @(); journal = ''; gold = @() }
    )
}
Save-CategoryEvalFile 'ready.json' ([Text.Encoding]::UTF8.GetBytes(($benchmark | ConvertTo-Json -Depth 8)))
$benchmark.samples[0].gold = @('evidence')
Save-CategoryEvalFile 'attention_required.json' ([Text.Encoding]::UTF8.GetBytes(($benchmark | ConvertTo-Json -Depth 8)))

foreach ($case in @(@{ Status = 'ready'; Exit = 0 }, @{ Status = 'attention_required'; Exit = 1 })) {
    $benchmarkName = "$($case.Status).json"
    $candidateName = "$($case.Status)-report.json"
    [byte[]]$report = Invoke-CategoryEval 'report' $benchmarkName '' $case.Exit
    Save-CategoryEvalFile $candidateName $report
    [byte[]]$receiptBytes = Invoke-CategoryEval 'verify' $benchmarkName $candidateName $case.Exit
    $reportValue = [Text.Encoding]::UTF8.GetString($report) | ConvertFrom-Json
    $receipt = [Text.Encoding]::UTF8.GetString($receiptBytes) | ConvertFrom-Json
    $reportDigest = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($report)).ToLowerInvariant()
    if ($reportValue.status -ne $case.Status -or $receipt.status -ne 'matched' -or
        $receipt.report_status -ne $case.Status -or $receipt.candidate_bytes -ne $report.Length -or
        $receipt.report_sha256 -cne $reportDigest -or
        $reportValue.decision_boundary -ne 'human_review_required' -or
        $receipt.decision_boundary -ne 'human_review_required' -or
        $reportValue.auto_write_authorized -ne $false -or $receipt.auto_write_authorized -ne $false) {
        throw "Unexpected report or receipt for $($case.Status)"
    }
    Save-CategoryEvalFile "$($case.Status)-receipt.json" $receiptBytes
    $candidatePath = Join-Path $categoryEvalRoot $candidateName
    $before = (Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash
    $duplicateRejected = $false
    try {
        Save-CategoryEvalFile $candidateName $report
    } catch [IO.IOException] {
        $duplicateRejected = $true
    }
    if (-not $duplicateRejected -or $before -cne (Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash) {
        throw "Exclusive save check failed for $candidateName"
    }
    Write-Output "$($case.Status): report and verify exit $($case.Exit), exclusive save checked."
}
Write-Output $categoryEvalRoot
~~~
