# 离线文献核对单

在 Windows x64 上使用已安装开发 wheel 的 CPython 3.14.10。`python -m rla review-record` 为一条选定的 CSL JSON 记录生成 Markdown 核对单。可带上已在本机导入并留在原位的附件包，例如一份 PDF 和一份补充材料。报告目录由调用者选在 Vault 和应用数据目录外。 [架构决定](adr/0008-offline-record-review.md)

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

## 输入与输出契约

| 参数 | 约定 |
| --- | --- |
| `--root` | 必填。调用者控制的可信本机绝对盘符目录，位于所选包之外。 |
| `--input`、`--output` | 必填。根目录下的直属文件名，按现有 CSL 输入文件和排他输出规则检查。同名比较含大小写折叠。 |
| `--input-sha256`、`--record` | 必填。导出原始字节的 64 位小写十六进制 SHA-256 和选定记录的零基整数索引。 |
| `--package-root`、`--package` | 可一起省略，或指定一个本机绝对包根和一至两个不同的直属包名。包须在原位通过独立核验。 |

原始导出遵循 CSL 契约中的 UTF-8 JSON、文件大小和记录数限制。命令先核对所选快照及索引，再读取明确选定的包。两个包须指向同一 Zotero 实例、个人库、父条目键和父条目版本，且附件键各异。包核对沿用 `zotero verify` 的完整结果条件，包括意图、回执和三份副本。 [CSL 文件规则](CSL_INTAKE.md#文件和字段) · [附件包结果](ZOTERO_LOCAL.md#结果约定)

报告版本为 `rla-record-review-v1`，以 UTF-8、无 BOM 和 LF 排他创建。结尾为 `<!-- rla-record-review-v1:end -->`。同一快照、记录和按相同顺序选定的完整包生成相同报告字节。报告只呈现选定记录的受支持书目字段、出处和已选包的证据。动态值按纯文本显示。

- CSL 出处记录摘要及索引，字段含值、未提供或需复核三类观察。实时身份显示为未核查。
- CSL 和包的对应依据为调用者指定。包内父子条目关系取自导入时的 Zotero 核对记录。
- 每份包的证据包括包名、实例及个人库、父条目和附件各自的键及版本、声明角色、导入计划摘要，以及三份副本共同的字节数与 SHA-256。路径信息仅显示包名。零包时显示未指定附件包。

命令只读所选导出和包内证据，可在 Zotero 退出、原件离线时运行。生成的报告可能含私人书目信息及本机库标识，由调用者在本机保管和审阅。 [后续试用条件](P0_PLAN.md#剩余依赖与验收条件)

## 退出码

正常核对的 stdout 为空。`--help` 单独输出用法，成功退出 `0`。stderr 可写时输出固定诊断。

| 退出码 | 结果 |
| --- | --- |
| `0` | 报告完整写入并关闭成功。 |
| `2` | `usage_error` 表示参数、名称或路径范围不符合约定。 |
| `3` | `input_unreadable`、`invalid_json`、`invalid_export`、`too_many_records` 沿用 CSL 诊断。`input_digest_mismatch` 表示导出摘要变化，`record_out_of_range` 表示索引越界。`package_unverified` 表示包证据无法通过，`package_mismatch` 表示两包的父条目证据不一致或重复选择同一附件。此时不创建报告。 |
| `4` | `output_error` 表示输入输出同名、目标已存在或交付失败。已创建目标后写入或关闭失败，还会报告 `partial_output_possible`。核对残留文件后选择新的报告名。 |
