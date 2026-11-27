# Zotero 插件结果接入

`plugin-result` 读取调用者选定的本机文件，核对已经生成的译件或书目快照。输出为 UTF-8 JSON。每份 PDF 上限为 256 MiB，每份 JSON 上限为 1 MiB。 [命令接口](../API.md#zotero-插件结果接入) · [ADR-0014](adr/0014-zotero-plugin-results.md)

早期规格已登记 Jasminum（茉莉花），将 Zotero 标准字段作为首选读取路径。旧名单的翻译插件是 Translate for Zotero。当前 P3 支持外部译文按原文页段回传，`zotero-pdf2zh` 是在这一基础上增加的接入对象。 [历史插件能力矩阵](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_CAPABILITY_MATRIX.md) · [P3 计划](IMPLEMENTATION_PLAN.md#p3-按需翻译与结构提取)

## zotero-pdf2zh 译件

在 Vault 和 Zotero 存储之外选定一个可信本机目录。原 PDF、明确选中的译件和可选的成功回执都使用该目录的直属文件名。至少选择一个译件，用 `--mono` 或 `--dual` 声明角色。 [文件边界](../API.md#文件与数据边界)

~~~text
python -m rla plugin-result pdf2zh --root ROOT --original paper.pdf --reply translated.json --mono paper-mono.pdf --dual paper-dual.pdf
~~~

选用回执时，使用 v4.1.8 服务的最终成功结果，其中包含 `status: "success"`、`fileList`、`filePaths` 和 `outputDir`。适配器核对选中译件的文件名是否出现在 `fileList`，按命令选择的本机文件检查 PDF 文件头，复算原件、译件和回执的字节数及 SHA-256。回执中的输出目录和路径只作为输入数据读取。没有回执时，可以省略 `--reply` 取得包括原件和译件指纹的报告。 [v4.1.8 成功回执源码](https://github.com/guaguastandup/zotero-pdf2zh/blob/5dd2eaf019f71266764c269bbd2104b559ae95cf/server/server.py#L291-L301)

报告的 `schema` 为 `rla-plugin-result-pdf2zh-v1`。`manifest_match` 在匹配时为 `all_selected_names_present`，省略回执时为 `not_applicable`。`original`、`translations` 和适用的 `reply` 各带文件名、大小与 SHA-256。原译关系由调用者声明，实际译文、覆盖和页段对齐仍待核实。供 P3 使用的逐段译文需要显式对应原 PDF 的选段和计划摘要。 [P3 回传契约](PAPER_TEXT.md#预览批准与核验)

2026-11-27，固定并校验 zotero-pdf2zh 4.1.8、PDFMathTranslate Next 2.10.2、BabelDOC 0.7.1 及随附版面资源。CPU 后端使用 llama.cpp b12753 和 Qwen2.5-1.5B-Instruct Q4_K_M。在独立回环预检中，模型成功将说明文本译为中文，进程退出后监听已关闭。在线试验需要明确授权选定文本的外发范围及适用额度。 [工件指纹](../.tools/pdf2zh-cpu-preflight-20261127/verified-artifacts.json) · [本机模型预检](../.tools/pdf2zh-cpu-preflight-20261127/model-probe.json)

同日，隔离 Zotero 10.0.8 通过插件翻译入口将一页 CC0 样本从英文译为简体中文。只读复核确认同一书目下恰有原 PDF 和一份单语译件。原 PDF 摘要匹配固定输入，译件与服务生成件 SHA-256 一致，安装版 dev22 的回执检查退出 0。已渲染并核对译件的一页、六段正文及页边信息，另记录译文措辞偏差。 [单页验收](audits/2026-11-27-p3-pdf2zh-public.md)

## Jasminum 元数据

选取同一个 Zotero 10 实例及个人库条目的前后快照。每份文件的 `item` 保存所选条目的标准 Zotero Local API JSON 响应体，`server_id` 取自同一响应的 `Zotero-Server-ID`。下面是合成快照示例。 [Zotero 实例与对象版本](https://www.zotero.org/support/dev/web_api/v3/local_api#server_id)

~~~json
{
  "schema": "rla-zotero-item-snapshot-v1",
  "server_id": "SYNTHETIC123",
  "item": {
    "key": "ABCD2345",
    "version": 5,
    "library": {"type": "user", "id": 0},
    "data": {
      "key": "ABCD2345",
      "version": 5,
      "itemType": "journalArticle",
      "title": "中文合成论文",
      "publicationTitle": "合成期刊",
      "date": "2024-07-24",
      "DOI": "10.5555/rla.synthetic",
      "language": "zh-CN",
      "creators": [
        {"creatorType": "author", "firstName": "小明", "lastName": "张"},
        {"creatorType": "author", "name": "合成研究组"}
      ]
    }
  }
}
~~~

~~~text
python -m rla plugin-result jasminum --root ROOT --before before.json --after after.json --item ABCD2345
python -m rla plugin-result jasminum --root ROOT --before before.json --after after.json --item ABCD2345 --view csl
~~~

差异报告的 `schema` 为 `rla-plugin-result-jasminum-v1`。`fields` 比较条目类型、标题、DOI、刊名、日期、创作者及语言，`changed_fields` 列出发生变化的字段名。前后快照须为同一实例、库和条目键，版本不得倒退。同一版本的受核字段应一致。即使字段发生变化，其插件归因仍为 `unverified`。茉莉花所保存的字段可能经过用户选择或其他写入。 [v1.1.45 元数据保存源码](https://github.com/l0o0/jasminum/blob/v1.1.45/src/modules/metadata/apply.ts)

`--view csl` 保留作者顺序及机构作者。日期投影支持 `YYYY`、`YYYY-MM` 和 `YYYY-MM-DD`，原值和日期处理结果保存在差异报告中。将单条数组保存为新的 CSL JSON 文件，再用 `intake scan --csl FILE --index 0` 配合选定 PDF 或 DOI 生成候选。候选进入现有的 P2 计划、批准和恢复流程。 [P2 候选用法](INTAKE.md#检查候选)

## 运行接入

当前接口读取已生成的本机结果。触发实际翻译、启动茉莉花抓取、挂接译件或写回书目各有独立的验收条件。实际翻译需明确后端、外发范围和额度。正式资料库的写入需核定目标、字段归属、备份恢复和执行网关。 [后续条件](adr/0014-zotero-plugin-results.md#后续条件)
