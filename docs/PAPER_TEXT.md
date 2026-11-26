# 文献页文本与离线译文

`paper-text` 处理一份明确选定的 PDF、一份离线页文本和一份处理请求。先预览指定区域，再以计划摘要批准新建产物。译文可由人工或已获准的独立工具按选段回传。RLA 核对 PDF 字节、提交的页文本和译文的对应关系。真实 PDF 的页数、版面提取、OCR 与翻译质量需要独立对照。 [命令接口](../API.md#p3-文献页文本与译文) · [设计决定](adr/0012-offline-paper-text.md)

## 准备文件和请求

使用可信的本机盘符目录，位于 Vault、Zotero 存储和手写笔记目录之外。PDF、页文本、请求、译文回传和产物分别使用该目录直属文件名。JSON 使用 UTF-8 无 BOM。调用者选择并保留使用的输入文件，以便以后重建核验。

仓库的 Windows 工程脚本在独立工具环境中生成页文本 JSON。`--layout` 可对指定物理页提供页眉、左栏、右栏和页脚的位置；`--auto-layout` 使用 `rla-p3-auto-layout-v1` 对可验证的单栏或双栏文本几何进行分类，可用 `--page-range FIRST[-LAST]` 选择物理页子集。自动模式仍须声明独立核实的总页数，页范围不能超出总页数且最多 100 页。它与 `--layout`、`--ocr-model-dir` 互斥；自动模式不执行 OCR。

两种模式都在同一独立 PDF 工具环境运行，`src/rla` 的自动几何模块仅依赖 Python 标准库。stdout 保持 `rla-paper-pages-v1`；自动模式的解析器名标明所用规则和页范围，stderr 另含逐页版面状态、缺口原因、整数基点区域、几何指标及文本摘要核验结果。旋转、图文混排、不安全图形、无法确认的顺序和不支持的版面留下页级缺口。没有可用文字层默认标为 `no_text_layer`；只有原有对象、注释和白页渲染检查均证明无内容时才标记 `blank`。请保存 PDF、页文本及 stderr 报告，并按独立版面对照复核提取结果。 [补验与命令](../CONTRIBUTING.md#p3-windows-pdf-与-ocr-补验) · [显式双栏版面](../CONTRIBUTING.md#p3-显式双栏版面) · [自动版面决策](adr/0019-offline-auto-paper-layout.md)

已有 zotero-pdf2zh 译件时，`plugin-result pdf2zh` 可以核对所选文件及回执，保存原件和译件指纹。用于本流程的译文仍需按下面的回传契约绑定到原文选段。 [译件结果接入](ZOTERO_PLUGIN_RESULTS.md#zotero-pdf2zh-译件)

PDF 大小上限为 256 MiB，页文本、请求和译文回传文件各自上限为 1 MiB。PDF 类型预检检查 `%PDF-` 文件头，字节摘要覆盖整个选定文件。 [文件与数据边界](../API.md#文件与数据边界)

页文本以 `rla-paper-pages-v1` 标识。`source_sha256` 和 `source_bytes` 来自选定 PDF，`parser` 记录提交的页文本来源和版本。`pages` 中用从 1 起算的物理页码。状态 `ok` 表示回传了该页文本，`blank` 表示明确声明为空白，`truncated` 保留可核对的文本前缀，`failed` 表示该页提取失败。提交时缺席的预期页记为 `missing`。

请求以 `rla-paper-text-request-v1` 标识。`page_count` 由操作人按独立页数依据填写。`abstract` 和 `excerpt` 使用 `spans` 中明确选定的页码及页内区间，`fulltext` 使用 `1..page_count`。`start` 从 0 起算，`end` 为排除边界。索引按 JSON 解码后的原样 Unicode 码点计数，保留换行与空白。相同文句在一页内重复出现时，各自的区间可以独立复查。

请求记录原文和译文字数上限及本机处理期限。需要译文时同时记录目标语言、生产者、版本及术语依据。接收端按实际参与处理的字符数及本机执行时间核对限制。真实生产者的外部运行时间和计费额度须在采用时按对应执行环境验收。

| 文件 | 字段 |
| --- | --- |
| 页文本 | `schema`、`source_sha256`、`source_bytes`、`parser` 和 `pages`。`parser` 含 `name` 与 `version`。页面按页码升序且互异。`ok`、`truncated` 提供非空 `text`，`blank` 仅提供页码和状态。`failed` 可带原因 `corrupt`、`encrypted`、`no_text_layer`、`parse_error`、`timeout` 或 `unsupported`。 |
| 范围请求 | `schema`、`scope`、`page_count`、`spans`、`limits` 和 `translation`。`page_count` 为 1–2,000。选段按页码及 `start` 升序排列，同页区间不能重叠。摘要或选段接受 1–512 个区间，全文使用空 `spans`。 |
| 限制 | `limits` 含 `max_source_chars`、`max_translation_chars`、`timeout_ms`。两个长度上限取 1–1,000,000，按码点计数。本机处理期限取 1–600,000 毫秒。 |
| 翻译设置 | 纯提取用 `translation: null`。需翻译时用含 `target_language`、`producer`、`version`、`glossary_sha256` 的对象。示例使用空术语表的 SHA-256。 |
| 翻译回传 | `schema` 为 `rla-paper-translation-v1`，字段为 `plan_sha256` 和 `segments`。每项含 `id`、`source_sha256` 及 `text` 或 `error`。如回传额外提供 `translation`，其字段须与冻结设置相同。 |

摘要和选段仅向回传方提供本次选中的证据。回传 `error` 接受以小写 ASCII 字母开始、由小写字母、数字或下划线组成的 1–64 字符原因码。少交条目会留下对应的缺口。文件和文本的 SHA-256 均由 64 个小写十六进制字符表示。JSON 对象字段按契约校验，遇到重复键或无法解码的内容会拒绝输入。

## 预览、批准与核验

1. 用 `plan` 读取精确范围、证据和目标，保存返回的 `plan_sha256`。按选段准备译文回传。回传绑定同一计划和每个已选段的原文摘要。
2. 核对计划后用 `submit --approve` 指定该摘要。RLA 复核选定输入与回传，在指定的新路径生成产物，读回文件并再次核对输入。已有完整产物只有在重建字节相同时才能复用。
3. 用 `verify` 和同一组选定证据重建产物。核验结果证明文件字节与本次重建一致。若前次写入中断，可先核验现有文件，再为新文件名生成和批准新计划。

计划绑定本机目录身份、文件名和输入摘要。改动输入字节或目标文件名后，需要用新计划准备匹配的回传并重新批准。产物 `rla-paper-text-artifact-v1` 包含已选的原文片段、页码、区间、译文、摘要、覆盖情况和声明的生产版本。回执中的 `artifact_sha256` 可独立核对实读文件。

RLA 在文件写入前后检查本机处理期限，最后一次检查在 stdout 回执交付前。系统调用返回后才能进入下一检查点。提交若报告 `partial_output_possible`，先用 `verify` 对账。回执丢失而文件完整时可复用，输入漂移时保留现场并用稳定输入与新目标重新预览。

`partial` 保留可核对的内容并指出缺口。选段齐全可以完成本次摘要或选段任务。全文范围从独立声明的页数核对页文本接收情况，明确标注页文本覆盖的依据。原文和手写内容由各自的所有者保留，阅读确认仍由用户记录。 [P3 验收条件](IMPLEMENTATION_PLAN.md#p3-按需翻译与结构提取)

全文中明确声明为空白的页计入覆盖。缺页、失败页、截断页及译文未交都会保留对应位置与状态。部分产物可以按原证据再次核验，另选新目标后可提交完整结果。 [退出码和回执](../API.md#p3-文献页文本与译文)

## 合成示例

先取得本次开发 wheel 的运行解释器 `$rlaRunPython`。下例从新建的合成工作台取一页 PDF，复制到本次专用的 Vault 外目录。页文本对应演示件中的一行文字。 [本机离线构建](../CONTRIBUTING.md#工程环境与构建)

~~~powershell
$rlaP3Fixture = Join-Path ([IO.Path]::GetTempPath()) ('rla-p3-fixture-' + [guid]::NewGuid().ToString('N'))
$rlaP3Root = Join-Path ([IO.Path]::GetTempPath()) ('rla-p3-output-' + [guid]::NewGuid().ToString('N'))
& $rlaRunPython -I -B -m rla workbench init-demo --workspace $rlaP3Fixture
if ($LASTEXITCODE -ne 0) { throw '合成 PDF 初始化失败' }
New-Item -ItemType Directory -Path $rlaP3Root -ErrorAction Stop | Out-Null
$rlaP3Pdf = Join-Path $rlaP3Root 'paper.pdf'
Copy-Item -LiteralPath (Join-Path $rlaP3Fixture 'vault/Assets/p01-original.pdf') -Destination $rlaP3Pdf -ErrorAction Stop
$rlaP3PageText = 'RLA synthetic original p01'
$rlaP3SourceHash = (Get-FileHash -LiteralPath $rlaP3Pdf -Algorithm SHA256).Hash.ToLowerInvariant()
~~~

为该页的一行文字新建页文本与摘要请求。以下示例请求中文译文。

~~~powershell
$rlaP3Pages = @{
    schema = 'rla-paper-pages-v1'
    source_sha256 = $rlaP3SourceHash
    source_bytes = (Get-Item -LiteralPath $rlaP3Pdf).Length
    parser = @{ name = 'synthetic-page-text'; version = '1' }
    pages = @(@{ page = 1; status = 'ok'; text = $rlaP3PageText })
}
$rlaP3Pages | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $rlaP3Root 'pages.json') -Encoding utf8NoBOM
$rlaP3Request = @{
    schema = 'rla-paper-text-request-v1'
    scope = 'abstract'
    page_count = 1
    spans = @(@{ page = 1; start = 0; end = $rlaP3PageText.Length })
    limits = @{ max_source_chars = 1000; max_translation_chars = 1000; timeout_ms = 10000 }
    translation = @{
        target_language = 'zh-CN'; producer = 'manual'; version = '1'
        glossary_sha256 = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
    }
}
$rlaP3Request | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $rlaP3Root 'request.json') -Encoding utf8NoBOM
$rlaP3Args = @('--root', $rlaP3Root, '--pdf', 'paper.pdf', '--pages', 'pages.json', '--request', 'request.json', '--output', 'artifact.json')
$rlaP3Preview = & $rlaRunPython -I -B -m rla paper-text plan @rlaP3Args
if ($LASTEXITCODE -ne 0) { throw 'P3 计划预览失败' }
$rlaP3Preview
$rlaP3Plan = ConvertFrom-Json -InputObject ($rlaP3Preview -join "`n")
~~~

审核这份合成计划中的原文位置、范围、额度和目标，再为这个选段保存回传。

~~~powershell
$rlaP3Segment = $rlaP3Plan.segments[0]
$rlaP3Return = @{
    schema = 'rla-paper-translation-v1'
    plan_sha256 = $rlaP3Plan.plan_sha256
    segments = @(@{
        id = $rlaP3Segment.id
        source_sha256 = $rlaP3Segment.source_sha256
        text = 'RLA 合成原文 p01'
    })
}
$rlaP3Return | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $rlaP3Root 'return.json') -Encoding utf8NoBOM
& $rlaRunPython -I -B -m rla paper-text submit @rlaP3Args --approve $rlaP3Plan.plan_sha256 --translation return.json
if ($LASTEXITCODE -ne 0) { throw 'P3 产物提交失败' }
& $rlaRunPython -I -B -m rla paper-text verify @rlaP3Args --translation return.json
if ($LASTEXITCODE -ne 0) { throw 'P3 产物核验失败' }
~~~

同样的已批准提交可核验并复用现有完整产物。可以对新目标准备全文范围请求，声明 `scope: "fulltext"`、独立页数和空 `spans`，再按新计划准备回传。纯提取将 `translation` 设为 `null`，提交和核验时省略 `--translation`。
