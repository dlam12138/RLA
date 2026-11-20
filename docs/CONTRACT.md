# 首验合成核对契约

状态为 **Accepted**，适用于首个本地只读合成核对报告。范围、依赖选择和历史差异见 [ADR-0003](adr/0003-synthetic-audit-contract.md)。

## 对象、来源与所有权

| 对象 | 来源与所有者 | 版本和关联 |
| --- | --- | --- |
| 合成清单 | 样本提供者声明内容和附件状态。调用者显式选定本地输入文件。 | `kind` 为 `synthetic_manifest`，`schema_version` 为整数 `1`。`manifest_id` 标识样本，`records` 中的零基索引定位本次输入的一条记录。 |
| 核对摘要 | RLA 从该次输入生成状态、计数和发现项。 | `kind` 为 `audit_summary`，`schema_version` 为整数 `1`。`manifest_id` 和 `record_indices` 回指本次输入。 |
| Markdown 报告 | RLA 从同一摘要渲染只读核对视图。手写笔记和修订由用户另行维护。 | 显示摘要版本、清单标识、状态、计数和全部发现项。 |

`kind` 用于识别格式。调用者的显式选择确定访问范围。输入的实际路径须在已授权的合成范围内，核验后以只读方式打开。处理链只消费指定清单的字节，附件状态和未知字段均作为数据。首验范围为合成清单与核对输出，真实库、PDF、SI、笔记、插件和网络接口均在后续阶段。

## 合成清单 v1

输入是一个无 BOM 的 UTF-8 JSON 对象。所有层级的对象键按解码后的字符串检查唯一性。字符串中未转义的 U+0000 至 U+001F、未配对的 Unicode 代理项和 `NaN`、`Infinity`、`-Infinity` 字面量均导致输入解析失败。未知字段中的合法 JSON 值只参与文本有效性检查。语法依据和本项目约束见 [ADR-0003](adr/0003-synthetic-audit-contract.md#依据)。

| 字段 | 类型和验证 |
| --- | --- |
| `kind` | 必填字符串 `synthetic_manifest`。 |
| `schema_version` | 必填 JSON 整数。v1 只接受 `1`，布尔、浮点或字符串为类型错误。 |
| `manifest_id` | 必填字符串，完整匹配 `[a-z0-9][a-z0-9_-]{0,63}`。 |
| `records` | 必填有序数组，允许为空，最多 10,000 条。逐条检查元素。 |
| `records[].title` | 字符串或 `null`，可以省略。省略、`null`、空字符串或仅由空格、制表、回车、换行组成时报告标题缺失。其他类型使记录无效。 |
| `records[].work_id` | 可省略、为 `null` 或为与 `manifest_id` 同形的合成标识。省略或 `null` 时报告身份未知，格式或类型错误使记录无效。 |
| `records[].attachments` | 可以省略、为 `null` 或为对象，其他类型使记录无效。只识别 `pdf` 与 `si` 两个类别。两者分别接受省略、`null` 或下表中的状态。其他值使记录无效。 |

| 附件声明 | 含义 |
| --- | --- |
| `present` | 样本声明该类别的预期附件齐全。`si` 表示一组 SI 时，以整组为单位。 |
| `missing` | 样本声明该类别有预期附件缺失。 |
| `unknown`、`null` 或省略 | 样本缺少足以判断该类别的声明。省略 `attachments` 或将其设为 `null` 时，两个类别均为未知。 |
| `not_expected` | 样本明确声明无需该类别。 |

相同清单内通过字段检查的记录以相同 `work_id` 分组，组内至少两条记录时生成一个重复发现项。标识按完整字符串精确匹配。标题用于检查字段是否缺失，附件状态用于报告声明。重复组保留全部成员索引，交由用户判断。`manifest_id` 与索引只定位本次输入快照，`work_id` 用于清单内判重。

## 摘要 v1

v1 摘要的固定字段为 `kind`、`schema_version`、`manifest_id`、`status`、`counts` 和 `findings`。每项发现的固定字段为 `code`、`record_indices` 和 `field`。`record_indices` 是按升序列出的去重零基索引，空数组表示清单级发现。`field` 使用下表中的固定定位名称。摘要与报告用通过校验的 `manifest_id` 和索引引用输入。标题、`work_id`、未知字段名字和值、原始路径及异常文本均留在输入边界内。

先读入并解析，再按根对象、`kind`、`schema_version`、`manifest_id`、`records` 的顺序检查清单。读入、解析或清单检查失败时，返回首个清单级错误，`manifest_id` 与 `counts` 为 `null`。通过清单检查后，`counts` 为非负整数对象，包含 `total`、`checked`、`skipped` 三项，满足 `total = checked + skipped`。

| 状态 | 条件 |
| --- | --- |
| `complete` | 清单有效且 `skipped = 0`。空清单与完成核对但存在发现项的清单均可处于此状态。 |
| `partial` | 清单有效，`checked > 0` 且 `skipped > 0`。每条跳过的记录均有无效记录发现项。 |
| `error` | 读入、解析或清单检查失败，或者有效非空清单中的全部记录均无效。后一种情况保留有效的清单标识、计数和无效记录发现项。 |

| `code` | `field` | 触发条件 |
| --- | --- | --- |
| `input_unreadable` | `manifest` | 通过参数检查的输入文件无法在指定目录中安全读取，或文件超过 1 MiB。 |
| `invalid_json` | `manifest` | 文件违反编码、JSON 语法或文本有效性约束，或解析器无法完成解析。 |
| `invalid_manifest` | `manifest`、`kind`、`schema_version`、`manifest_id` 或 `records` | 根类型错误，必填值缺失或字段验证失败。 |
| `unsupported_version` | `schema_version` | 版本是整数且不在支持集合中。 |
| `invalid_record` | `record`、`title`、`work_id`、`attachments`、`attachments.pdf` 或 `attachments.si` | 数组元素不是对象，或已识别字段违反类型或值约束。每个失效位置生成一项。附件容器无效时只记容器位置。 |
| `missing_field` | `title` | 已核对记录的标题缺失。 |
| `identity_unknown` | `work_id` | 已核对记录未声明可用于判重的标识。 |
| `duplicate_identity` | `work_id` | 同一合成标识出现在至少两条已核对记录中。每个重复组一项，列出全部成员索引。 |
| `attachment_missing` | `attachments.pdf` 或 `attachments.si` | 已核对记录在该类别声明 `missing`。 |
| `attachment_unknown` | `attachments.pdf` 或 `attachments.si` | 已核对记录在该类别声明未知或未声明。 |
| `unknown_field` | `manifest`、`record` 或 `attachments` | 有效清单对象或已核对记录的相应对象含额外键。每个对象合并为一条发现，附相应记录索引。 |

被跳过的记录只生成 `invalid_record`。通过字段检查的记录计入 `checked`，可以同时触发缺项、未知和重复发现。发现项按 `record_indices` 的字典序排序，再按 `code`、`field` 的 ASCII 顺序排序。相同输入产生相同摘要值。两种 JSON 的版本分别管理。改动已识别字段、类型、诊断含义或状态规则时提升相应版本。旧参考对象的接纳和转换须另定映射与版本策略。

## 报告与输出边界

Markdown 用固定标题和标签呈现摘要版本、清单标识、状态、计数和发现项。清单标识按字面显示。发现顺序与摘要一致，可逐项对照代码、固定字段名和零基记录索引。空索引列表显示为“清单级”，清单标识或计数值为 `null` 时显示为“不可用”。无发现项时明确显示零项。渲染只消费已验证摘要，同一摘要生成相同正文。

一次输出选择一种视图，写往 stdout 或调用者明确指定的合成目录下的新文件。该目录为可信本地目录，输入和文件输出均使用直接子文件名。根目录和文件名在核对前按命令参数检查。文件使用 UTF-8、无 BOM、LF 换行，新文件排他创建。检测到冲突或输出失败时报告输出错误和失败返回，已经创建的目标须提示可能含有部分内容。核对失败可输出错误视图。重试时由调用者选择新路径。 [参数与退出码](../API.md)

## 合成示例

~~~json
{
  "kind": "synthetic_manifest",
  "schema_version": 1,
  "manifest_id": "sample-a",
  "records": [
    {"title": "合成记录 A", "work_id": "work-a", "attachments": {"pdf": "missing", "si": "not_expected"}},
    {"title": null, "work_id": "work-a", "attachments": {"pdf": "present", "si": "not_expected"}},
    {"title": "合成记录 C", "attachments": {"pdf": "present"}, "annotation": "合成扩展字段"},
    []
  ]
}
~~~

~~~json
{
  "kind": "audit_summary",
  "schema_version": 1,
  "manifest_id": "sample-a",
  "status": "partial",
  "counts": {"total": 4, "checked": 3, "skipped": 1},
  "findings": [
    {"code": "attachment_missing", "record_indices": [0], "field": "attachments.pdf"},
    {"code": "duplicate_identity", "record_indices": [0, 1], "field": "work_id"},
    {"code": "missing_field", "record_indices": [1], "field": "title"},
    {"code": "attachment_unknown", "record_indices": [2], "field": "attachments.si"},
    {"code": "identity_unknown", "record_indices": [2], "field": "work_id"},
    {"code": "unknown_field", "record_indices": [2], "field": "record"},
    {"code": "invalid_record", "record_indices": [3], "field": "record"}
  ]
}
~~~

~~~markdown
# 合成文献核对报告

- 摘要版本 1
- 清单 sample-a
- 状态 partial（部分核对）
- 记录 4 条，已核对 3 条，跳过 1 条

| 代码 | 记录索引（零基） | 字段 |
| --- | --- | --- |
| attachment_missing | 0 | attachments.pdf |
| duplicate_identity | 0, 1 | work_id |
| missing_field | 1 | title |
| attachment_unknown | 2 | attachments.si |
| identity_unknown | 2 | work_id |
| unknown_field | 2 | record |
| invalid_record | 3 | record |
~~~

## 实现验收对照

| 合成情形 | 预期 |
| --- | --- |
| 空数组、全部可核对但有缺项 | `complete`，计数准确。缺失与未知分别显示。 |
| 混合有效和无效记录、所有记录无效 | 分别为 `partial` 和 `error`，清单计数和跳过位置准确，无效记录不进入判重。 |
| 版本缺失、`true`、`1.0`、未知整数，或顶层数组 | 明确区分清单类型错误与不支持的版本。覆盖旧对象误输入。 |
| 源不可读、UTF-8 错误、BOM、异形转义同名键、未配对代理项或非标准数字字面量 | 清单级错误，摘要无可用记录计数。另验合法 Unicode 和正常转义。 |
| 清单正好 1 MiB、文件超限、记录数组超限 | 分别按正常校验、`input_unreadable` 和 `invalid_manifest` 处理。 |
| 标题相同但标识不同、标识相同但标题缺失、缺少标识 | 只按清单内有效标识精确分组，身份未知单列。 |
| 附件缺失、未知、不要求或状态无效。未知字段含路径样式、URL 或 Markdown | `missing` 与 `unknown` 分开，`not_expected` 无发现，非法状态跳过该条。只检查输入文本，输出只包含固定定位和安全摘要数据。 |
| 重复运行、既有输出路径、输入文件与输出目标重合、拒绝或失败返回 | 摘要和报告顺序可重复。校验输入及已有目标的前后字节，确认只在获准的新路径交付。确认输出失败可独立识别。 |

对照表用于合成实现验收，命令和执行证据记录在 P0 计划。
