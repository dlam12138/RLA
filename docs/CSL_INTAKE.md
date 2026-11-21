# 离线 CSL JSON 导出核对

公共命令 `python -m rla csl-report` 核对一份显式选定的 CSL JSON 文件。已验收的 RLA 运行环境为 Windows x64 和 CPython 3.14.10，操作范围为调用者控制的 Vault 外本机目录。用户可在 Zotero 选择条目并导出 CSL JSON，然后在本地指定文件。隔离应用证据来自 Zotero 10.0.8 Linux x64 的合成导出。 [ADR-0005](adr/0005-offline-integration-intake.md) · [Zotero 选择性导出](https://www.zotero.org/support/kb/exporting)

## 运行手写夹具

从 `E:\RLA` 运行以下命令。`$rlaRunPython` 使用本轮本地离线验收输出的 `run_python` 路径。命令为合成夹具和报告新建独立目录。 [离线构建与安装](../CONTRIBUTING.md#工程环境与构建) · [手写夹具](../tests/fixtures/csl-synthetic.json)

~~~powershell
$rlaIntakeRoot = Join-Path (Get-Location).Path ('.tools/csl-intake-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $rlaIntakeRoot -ErrorAction Stop | Out-Null
Copy-Item -LiteralPath 'tests/fixtures/csl-synthetic.json' -Destination $rlaIntakeRoot -ErrorAction Stop
& $rlaRunPython -I -B -m rla csl-report --root $rlaIntakeRoot --input 'csl-synthetic.json' --output 'intake.md'
if ($LASTEXITCODE -ne 0) { throw "离线 CSL 核对退出 $LASTEXITCODE" }
Get-Content -LiteralPath (Join-Path $rlaIntakeRoot 'intake.md') -Encoding utf8
~~~

三个参数均为必填。`--root` 指向可信本机盘符目录，`--input` 和 `--output` 使用该目录的直属文件名。输入须为普通单硬链接文件，输出采用排他创建。目录链、路径和打开的输入句柄沿用首验文件层检查。调用者负责选择导出，确保目录位于 Vault 外且运行期间由可信方控制。导出和报告可能包含私人书目信息，包括 URL 和引用键。 [文件边界](../API.md#文件与数据边界)

## 文件和字段

命令接受无 BOM 的 UTF-8 JSON 数组，最多 1,048,576 字节和 1,000 条记录。允许空数组和空对象记录，各元素须为对象。对象键在每层按解码后的字符串检查唯一。编码错误、未配对 Unicode 代理项及 `NaN`、`Infinity`、`-Infinity` 字面量都会使解析失败。 [既有严格解码规则](adr/0003-synthetic-audit-contract.md#依据)

报告版本为 `rla-csl-intake-v2`。报告头记录实际读取的原始字节 SHA-256，空数组也保留快照出处。每条记录仍以 SHA-256 和数组零基索引定位，顺序与输入一致。相同字节和版本产生相同报告。导出中的身份线索供人工核对，每条记录的实时身份、对象版本、附件关系和本机文件可用性均为 `未知（未核查）`。

| 字段 | 可显示的观察值 |
| --- | --- |
| `id` | 非空文本或 JSON 整数。数值和字符串保持各自的类型。 |
| `citation-key`、`title`、`type`、`DOI`、`URL` | 非空文本。`citation-key` 来自该显式字段。`URL` 以纯文本显示。 |
| `author` | 有序对象数组，只显示 `literal`、`family`、`given` 三个姓名分量。 |
| `issued.date-parts` | 外层只含一行，依次为年及可选的月、日。年可为 JSON 整数或只含 ASCII 数字 `0`–`9` 的非空字符串，月、日须为 JSON 整数。保留分量类型和精度。 |

省略值、`null`、仅有 ASCII 空白的文本与空作者数组显示为 `未提供`。空的 `issued` 对象或 `date-parts: null` 也视为缺值。若非空 `issued` 对象仅使用其他日期表示，或字段类型及结构超出支持范围，则显示 `需复核`。已提供的姓名分量须为文本，且每位作者至少有一个非空白的受支持分量。其他字段留在输入内，包括附件路径、笔记、来源版本或库标识。报告中的观察值使用缩进代码块和单行 JSON 字面量显示。控制字符与 Unicode 换行和格式符采用可见转义。

重复线索按 `DOI`、`citation-key`、`id`、`title` 的字段顺序输出。每个字段内按组首记录的序号排序，包含该组全部零基序号。同 DOI 文本比较时去掉首尾 ASCII 空格、制表、回车、换行，并把 ASCII 大写字母转换为小写。其余值按原类型和解码原文比较。仅出现一次的值、缺失值和需复核值不成组。标题相同仅作为弱线索，记录各自保留。

## 交付结果

报告以 UTF-8、无 BOM、LF 写入指定的新文件，末行为 `<!-- rla-csl-intake-v2:end -->`。命令先完整校验并渲染，再尝试创建文件。报告调用的 stdout 为空。stderr 可写时使用以下固定诊断，每项占一行。`--help` 单独输出用法，成功时退出 `0`。

| 退出码 | 结果或固定诊断 |
| --- | --- |
| `0` | 报告完整写入且关闭成功。缺字段、未知和重复线索可同时出现在报告中。 |
| `2` | `usage_error` 表示参数、根目录或子文件名校验失败。 |
| `3` | `input_unreadable` 表示安全读取失败或字节超限。`invalid_json` 表示编码或解码失败。`invalid_export` 表示顶层或元素类型错误。`too_many_records` 表示数组超限。 |
| `4` | `output_error` 表示输入输出同名、目标已存在或无法交付。已创建目标后的写异常、短写或关闭失败会另报 `partial_output_possible`。 |

输入输出仅大小写不同也会在读取前被拒绝。不同名的既有目标由排他创建保护。退出码 `3` 时没有创建新的报告，已有输出仍保留原字节。若交付失败并提示部分内容，检查残留文件并在重试时选择新路径。结束行仅用于帮助识别截断，关闭失败仍以退出码 `4` 为准。

## 验收覆盖

手写夹具包含四条可独立定位的记录，分别展示同 DOI、引用键、导出 `id` 和标题的线索。测试覆盖同字节重复交付、不可激活的 Markdown 文本、文件与记录上限、坏输入、路径及既有目标拒绝，以及创建后的短写与关闭失败。Zotero 10.0.8 Linux x64 的隔离合成导出覆盖了作者顺序和内置转换器的字符串年份。其他应用组合、目录受其他进程篡改和断电耐久性需后续验收。 [原型测试](../tests/test_csl_intake.py) · [应用验收](P0_PLAN.md#隔离-zotero-导出验收)
