# P4 单篇公开论文补验

2026-11-25 从 `e9b2d1b` 开始，用一篇开放获取论文补验 P4，并在 `0.0.0.dev10` 修复这篇论文暴露的数值单位匹配问题。样本范围为出版方 PDF 和同版本的 JATS 存档。 [P4 实施计划](../IMPLEMENTATION_PLAN.md#p4-高级科研信息与领域能力) · [dev9 合成首验](2026-11-25-p4-research-review.md)

## 样本与逐页对照

选用 Xiao-Jue Bai、Caoyu Yang 与 Zhiyong Tang 发表于 *Nature Communications* 的论文（15:6263，2024-07-24，DOI `10.1038/s41467-024-50706-1`）。PDF 和 Europe PMC 收录的出版方 JATS 存档的标题、DOI、发表日期与 CC BY 4.0 许可一致。PDF 为 2,903,967 字节，SHA-256 为 `89fbc82fb26ba9383f257f8f67b0dd2fce5844f17a8221f1039320c7b57a5508`。 [出版方 PDF](https://www.nature.com/articles/s41467-024-50706-1.pdf) · [Europe PMC JATS 存档](https://www.ebi.ac.uk/europepmc/webservices/rest/PMC11269641/fullTextXML)

`pypdf 7.1.1` 独立确认共 10 页。Tester 先按渲染页标注作者、署名单位、通讯作者、DFT、部分催化字段和版面，再对照报告。冻结标注早于 P3 两次提取，SHA-256 为 `f4bdf23def6328fc1271317fdc84075bc14b4ef4db595342e7c6c58ebc3cdf88`。这份对照由独立 Agent 目读完成，具名人工裁定待验。主会话复看了第 1、8、10 页与全页缩览。pypdf 辅助文本出现 CFF 字体警告，版面和内容定位以渲染页为准。 [独立页数](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/independent-count.json) · [冻结标注](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/tester-ground-truth.json)

按贡献指南用 P3 脚本和锁定的 PDFium 159.0.8149.0、pypdfium2 5.15.2 提取选定 PDF，OCR 关闭。两次退出均为 `1`，页 JSON 字节相同。原生 PDF 文本覆盖 **0/10 页**。第 1–7 页诊断为 `mixed_text_image`，第 8–10 页为 `parallel_text_blocks`，报告逐页保留 `failed/unsupported`。 [P3 命令](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/p3-commands.json) · [解析诊断](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/p3-parser.json)

## 同篇 JATS 存档证据

从 JATS 生成本机快照，统一使用 `paper:bai-2024-6263` 作为出处。每项引文记录快照、片段、Unicode 码点区间及引文摘要。首轮署名引文只有机构引用编号，机构定义需另查索引。按独立 tester 的发现，在最终快照中引用包含作者引用与机构定义的完整 `contrib-group`，案卷使用两项完整署名单位。两轮快照均为同一论文来源，PDF 的逐页覆盖仍为 0/10。 [首轮片段索引](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/final-snapshot-index.json) · [最终快照](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/publisher-snapshot-affiliations.json)

| 断言 | dev10 结果与出处 |
| --- | --- |
| 发表时署名单位 | 3 位作者、2 个单位、5 条关系均有可定位支持。Bai 对应单位 1，Yang 和 Tang 各对应单位 1、2。PDF 第 1 页供目读对照。 |
| 通讯作者 | Tang 有可定位支持。PDF 第 1、10 页有通讯标记及说明。 |
| DFT 字段 | `PBE` 和 `520 eV` 均可在计算方法片段定位。PDF 第 8 页右栏供目读对照。 |
| 催化字段 | 可定位摘要设计名 `MOFs@Pt@MOFs` 和 5-氯喹啉选择性加氢的 `100 °C`。Tester 在冻结标注后补看 PDF 第 1、8 页核对这两项。 |
| 当前任职与 PI | 两项均为 `unverified`。发表时署名和项目监督表述未给出指定日期的任职或指定课题组 PI 的直接证据。 |

首次案卷把两个非数值字段的 `unit` 填为 `null`，命令返回 `invalid_case`。分别改用非空标签 `functional` 和 `material`。第一次复跑使用 `public-case-ready.json`，最终案卷为 `public-case-affiliations.json`，增加完整署名单位及对应的引文。 [首次诊断](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/dev9-public-report.stderr.txt) · [最终案卷](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/public-case-affiliations.json)

## 数值修复与报告重放

JATS 中的 `520 eV` 与 `100 °C` 都含 U+2009 细空格。dev9 找到数值，遗漏单位。dev10 接受同一行数值与单位间的制表符或 Unicode `Zs` 字符，数值和单位仍须原样匹配。回归用例覆盖细空格、不换行空格及 Unicode 行和段分隔符，也覆盖带负号、更长数值和不同单位。 [dev9 复现](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/dev9-numeric-reproduction.json) · [P4 回归](../../tests/test_research_review.py)

首轮用分别安装的两个 wheel 执行七条真实样本命令，输入及哨兵的七项前后指纹一致。dev9 有 8 项 `review_pending` 和 4 项 `unverified`。修复后温度、截断能转为 `review_pending`，合计 10 项待裁定、2 项未核实。 [首轮命令](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/public-cli-commands.json) · [首轮摘要](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/public-validation-summary.json)

补齐五条署名引文后再执行相同的七项检查，轮次内九项输入指纹一致，断言状态和页缺口相同。两个版本均能匹配各自生成的部分报告并返回 `1`，dev10 的两次报告字节一致。将 dev10 候选末尾的换行改成一个空格，或选用 dev9 候选，均返回 `candidate_mismatch`、退出 `3`。dev10 最终报告 SHA-256 为 `a5f2ddeed5d2507a3f8ec5afa4f4f4aadc8e5417f3ac39f1a91aa29fe028a5e8`。 [最终命令](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/affiliation-replay-commands.json) · [最终核验回执](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/dev10-affiliations-verify.json) · [引文区间与指纹](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/affiliation-replay-summary.json)

## 绑定规则与跨版复核

数值匹配规则变更采用 `rla-research-review-binding-v2`，JSON 契约和命令参数沿用 v1。已保存的报告用其生成版本核验。升级后重建报告，再以 dev10 的 `case_sha256` 提交新裁定。 [报告与重建](../RESEARCH_REVIEW.md#报告与重建)

实际跨版回放用 dev9 和 dev10 的已安装 wheel。dev9 使用已绑定的合成裁定匹配原完整报告，退出 `0`。选定同一组输入和旧裁定时，dev10 退出 `3`，诊断为 `adjudication_mismatch`。dev10 对先前由 dev8 创建的 P3 合成产物返回 `matched`，退出 `0`。13 项合成文件前后 SHA-256 一致。 [跨版命令及回执](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/dev10-cross-version-replay.json)

## 本机离线构建与回归

11:54:10–12:01:17（UTC+08:00），在 Windows x64、CPython 3.14.10 运行贡献指南的 `scripts/verify_p0_test.py`。九条子命令均退出 `0`，两次 `pip check` 通过，27 个模块在源码、构建快照、wheel 和安装位置的字节一致。wheel 为 201,887 字节，SHA-256 为 `368abbc7ce9a3a2b13a891b35f6de7310598d30bfc4a5323b4819fb00451b39d`。真实样本与跨版回放使用同一 dev10 安装。 [运行摘要](../../.tools/verify-p0-test-20261125T035410Z-8d71fa3a1ba9/summary.json) · [命令及退出码](../../.tools/verify-p0-test-20261125T035410Z-8d71fa3a1ba9/logs/commands.jsonl)

根套件执行 768 项，通过 756 项，12 项因本机符号链接权限跳过。P3 的 39 项和 P4 的 42 项通过。dev9 首轮出现 HTTP 500 的工作台用例在本次通过。审查后在既有 P4 用例中补入真实 dev9 摘要的裁定重放断言。使用同一已安装 dev10 wheel 重跑 P4 的 42 项全部通过，主会话另核对了新增断言所在用例的原始输出和最终测试文件摘要。 [根套件日志](../../.tools/verify-p0-test-20261125T035410Z-8d71fa3a1ba9/logs/unittest.stderr.txt) · [绑定回归日志](../../.tools/p4-public-paper-20261125T034400Z-c7308b1e/dev10-binding-regression.json)

## 交付文件

- `src/rla/_research_review.py` 修改数值与单位间的空格规则和绑定版本。开发版本在 `src/rla/__init__.py`、`pyproject.toml` 及 `tests/test_audit.py` 同步。
- `tests/test_research_review.py` 覆盖出版排版空格、字面单位边界及案卷裁定绑定。
- `API.md`、`docs/RESEARCH_REVIEW.md` 和 ADR-0013 记录新规则与重建方式。实施计划、变更记录和本报告记录补验。

## 适用范围与后续验收

本机的同篇 JATS 引文、数值匹配及确定性重放通过。实际 PDF 文本提取为 `Partial`。其他论文和语言的版面覆盖、多来源身份消歧及具名人工裁定仍待验。正式 Zotero 或 Vault、DSH 只读复核、托管 CI、定时运行、同步、异地恢复、部署和参考树离线契约套件均为 `Not run`。PDF、JATS、快照、报告、wheel 和运行记录留在本机。
