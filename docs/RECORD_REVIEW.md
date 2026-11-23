# 离线文献核对单与生成笔记

在 Windows x64 上使用已安装开发 wheel 的 CPython 3.14.10。`python -m rla review-record` 为一条选定的 CSL JSON 记录生成 Markdown 核对单。可带上已在本机导入并留在原位的附件包，例如一份 PDF 和一份补充材料。dev5 增加生成笔记视图及两种视图的只读核验。工作目录由调用者选在 Vault 和应用数据目录外。 [核对单决定](adr/0008-offline-record-review.md) · [生成与核验决定](adr/0009-generated-note-verification.md)

## 选定记录并生成报告

先用 `csl-report` 查看导出，从报告取得所选记录的原始字节 SHA-256 和零基索引。下面使用已安装开发 wheel 的 `$rlaRunPython`。将 `$rlaExportDigest` 设为报告中的 64 位小写十六进制摘要，并按所选记录修改索引。核对单的目标文件名应尚未使用。 [运行解释器](../CONTRIBUTING.md#日志退出码与运行解释器) · [CSL 核对报告](CSL_INTAKE.md)

~~~powershell
$rlaReviewArgs = @(
    '--root', 'E:\intake', '--input', 'export.json',
    '--input-sha256', $rlaExportDigest, '--record', '0'
)
& $rlaRunPython -I -B -m rla review-record @rlaReviewArgs --output 'paper-review.md'
~~~

要附上已经导入的包，在同一次调用中传入包根及包名。 [导入与核验步骤](ZOTERO_LOCAL.md#预览导入与核对结果)

~~~powershell
& $rlaRunPython -I -B -m rla review-record @rlaReviewArgs --output 'paper-with-attachments.md' `
    --package-root 'E:\RLA-Library' --package paper-pdf --package paper-si
~~~

## 生成及核验笔记

选择 `--view note` 获取书目信息在前、附件证据和出处在后的 Markdown。整份文件是 RLA 的派生产物。手写内容由用户另页保存。

~~~powershell
& $rlaRunPython -I -B -m rla review-record @rlaReviewArgs --view note --output 'paper-note.md'
& $rlaRunPython -I -B -m rla review-record @rlaReviewArgs --view note --check 'paper-note.md'
~~~

生成时若选择了附件包，核验时使用同一包根和相同的包顺序。用 `--view review --check` 也可核验已有的 dev4 核对单。核验重读所选来源并在内存重建期望内容，再比较指定文件的原始字节。匹配时输出 `match` 和换行。该结果描述本次读取的文件及来源。

修改内容、增减字节及改变换行都会导致不匹配。发生部分输出时，可用核验确认残留文件的状态，再选一个新文件名重新生成。生成和核验始终保留已存在的文件。

## 输入与输出契约

| 参数 | 约定 |
| --- | --- |
| `--root` | 必填。调用者控制的可信本机绝对盘符目录，位于所选包之外。 |
| `--input` | 必填。根目录下的直属 CSL JSON 文件名。 |
| `--view` | `review` 为默认核对单视图，`note` 为生成笔记视图。 |
| `--output`、`--check` | 必须二选一，使用根目录下与导出不同的直属文件名。名称按大小写折叠比较。`--output` 排他新建。`--check` 只读核验普通单硬链接文件，从打开的句柄确认候选与导出是不同文件。 |
| `--input-sha256`、`--record` | 必填。导出原始字节的 64 位小写十六进制 SHA-256 和选定记录的零基整数索引。 |
| `--package-root`、`--package` | 可一起省略，或指定一个本机绝对包根和一至两个不同的直属包名。包须在原位通过独立核验。 |

原始导出遵循 CSL 契约中的 UTF-8 JSON、文件大小和记录数限制。命令先核对所选快照及索引，再读取明确选定的包。两个包须指向同一 Zotero 实例、个人库、父条目键和父条目版本，且附件键各异。包核对沿用 `zotero verify` 的完整结果条件，包括意图、回执和三份副本。 [CSL 文件规则](CSL_INTAKE.md#文件和字段) · [附件包结果](ZOTERO_LOCAL.md#结果约定)

报告版本为 `rla-record-review-v1`，以 UTF-8、无 BOM 和 LF 排他创建。结尾为 `<!-- rla-record-review-v1:end -->`。同一快照、记录和按相同顺序选定的完整包生成相同报告字节。报告只呈现选定记录的受支持书目字段、出处和已选包的证据。动态值按纯文本显示。

- CSL 出处记录摘要及索引，字段含值、未提供或需复核三类观察。实时身份显示为未核查。
- CSL 和包的对应依据为调用者指定。包内父子条目关系取自导入时的 Zotero 核对记录。
- 每份包的证据包括包名、实例及个人库、父条目和附件各自的键及版本、声明角色、导入计划摘要，以及三份副本共同的字节数与 SHA-256。路径信息仅显示包名。零包时显示未指定附件包。

笔记版本为 `rla-generated-note-v1`，使用相同编码和换行，以 `<!-- rla-generated-note-v1:end -->` 作为末行。八个书目字段复用原 CSL 投影，保留作者顺序、日期精度以及未提供和需复核状态。笔记的出处包含导出摘要、字节数、记录数和零基索引。实时条目身份显示为未核查。附件证据沿用核对单，各动态值均置于缩进代码块中。

核验在所选导出及附件包验证完成后才读取候选文件，读取量以期望输出的字节数加一为限。导出仍适用 1 MiB 输入上限。导出、包和候选文件均只读，可在 Zotero 退出、原件离线时运行。输出可能含私人书目信息及本机库标识，由调用者在本机保管和审阅。 [后续试用条件](P0_PLAN.md#剩余依赖与验收条件)

## 退出码

生成成功的 stdout 为空，核验成功的 stdout 为 `match` 加换行。`--help` 单独输出用法，成功退出 `0`。stderr 可写时输出固定诊断。

| 退出码 | 结果 |
| --- | --- |
| `0` | 文件完整写入并关闭成功，或候选文件与重建的字节一致且匹配结果已输出。 |
| `2` | `usage_error` 表示参数、名称或路径范围不符合约定，包括对导出文件本身使用 `--check`。 |
| `3` | `input_unreadable`、`invalid_json`、`invalid_export`、`too_many_records` 沿用 CSL 诊断。`input_digest_mismatch` 表示导出摘要变化，`record_out_of_range` 表示索引越界。`package_unverified` 表示包证据无法通过，`package_mismatch` 表示两包的父条目证据不一致或重复选择同一附件。此时不创建报告。 |
| `3` | `candidate_unreadable` 表示候选文件缺失或未通过读取检查。`candidate_mismatch` 表示已读字节与期望内容有差异。 |
| `4` | `output_error` 表示输入输出同名、目标已存在、文件交付失败或无法输出匹配结果。已创建目标后写入或关闭失败，还会报告 `partial_output_possible`。 |
