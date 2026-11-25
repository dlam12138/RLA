# P3 原生双栏页与 P4 引文补验

2026-11-25 从 `e9986f0` 开始，用已留存的单篇 CC BY 4.0 论文补验显式双栏提取及 P3、P4 交接。样本为 DOI `10.1038/s41467-024-50706-1` 的出版方 PDF，共 10 个物理页，文件 SHA-256 为 `89fbc82fb26ba9383f257f8f67b0dd2fce5844f17a8221f1039320c7b57a5508`。本次沿用 Windows x64、CPython 3.14.10、`pypdfium2 5.15.2` 和 PDFium `159.0.8149.0`，以及已安装的 RLA dev10 wheel。 [样本与许可](2026-11-25-p4-public-paper.md#样本与逐页对照) · [工具锁](../../requirements/pdf-ocr-win-py314.lock)

## 版面与页文本

清单绑定原件、物理页数和第 8–10 页的画布坐标。三页的画布相同，栏线 `x=297.63800048828125`，页脚和页眉分界分别为 `y=33`、`y=752`。脚本按页眉、左栏、右栏、页脚提取，核对文字几何、字符及顺序。对可能遮挡文字的绘图、显式裁切和无法证实的区域，留下逐页缺口。版面清单和规则版本进入页文本的解析器名称，逐区坐标及 Unicode 区间随诊断保存。 [清单](../../.tools/p3-public-layout-20261125T042732Z-4983816f/layout.json) · [操作指南](../../CONTRIBUTING.md#p3-显式双栏版面)

同一脚本且未传版面清单时，页文本字节与首轮 0/10 的输出相同。传入清单后，两次命令均退出 `1`，第 8、9、10 页为 `ok`，分别交付 7,259、7,180、2,858 个 Unicode 码点。第 1–7 页仍为 `failed/unsupported`，诊断为 `mixed_text_image`。两次页文本 SHA-256 均为 `27ca26aec632809b5e2c7a01fc075f6e4cb004f58ea14c313fec15577d0a0eba`。12 个区间首尾相接，实读切片的摘要与诊断相符。 [逐页诊断](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/pages.stderr.txt) · [两次输出及哈希](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/commands.json)

Tester 在读取新输出前根据三页渲染冻结 46 个版面锚点。该 JSON 的 SHA-256 为 `9d28fdf923a931e2b64ea0cc06b04461c87cf76fcda936a61a9dcb8e2c3eefc9`。第 8 页的催化温度与计算方法均位于右栏。第 9 页的参考文献从左栏 4–26 接到右栏 27–49。第 10 页由左栏作者贡献进入右栏通讯说明。 [冻前版面对照](../../.tools/p3-layout-tester-20261125/reading-order-truth.json)

首轮字面对照匹配 39/46。测试程序额外要求整词边界，漏掉了段末紧接上标 `48` 的泛函锚点。按冻结规则改用规范化后的字面子串后，40/46 匹配，匹配项的相对顺序一致，严格验收结果为 `fail`。六处差异包括第 8 页选段标题中的 U+0002 断词标记、三页页脚在年份后各多一个空格，以及冻结转录中的两处错误。PDF 第 3 条参考文献在 `M.` 后有逗号，第 50 条中的姓氏为 `Jonsson`。 [首轮报告](../../.tools/p3-layout-tester-20261125/final-20261125T044721Z/accept-report.json) · [最终严格对照](../../.tools/p3-layout-tester-20261125/final-20261125T044721Z/public-literal/accept-report.json) · [差异诊断](../../.tools/p3-layout-tester-20261125/final-20261125T044721Z/public-literal/anchor-diagnostics.json)

阅读顺序诊断允许六处观察到的文本形式，46 个锚点均按预期顺序定位。最终验收依据上述严格字面对照。 [顺序诊断](../../.tools/p3-layout-tester-20261125/final-20261125T044721Z/public-literal/relaxed-order.json)

## 交给 P3 与 P4

在已安装的 dev10 上，`paper-text plan` 的全文预览退出 `1`，10 个段中保留 7 个页缺口。选段预览退出 `0`，四段文字和摘要均与页文本对应区间一致。预览保存在独立验收目录，未提交真实论文产物。 [全文计划](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/fulltext-plan.json) · [选段计划](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/excerpt-plan.json)

| P4 断言 | 原生页内定位 |
| --- | --- |
| 5-氯喹啉选择性加氢温度 `100 °C` | 物理第 8 页右栏，`[5191,5221)` |
| DFT 泛函 `PBE` | 物理第 8 页右栏，`[5806,5884)` |
| DFT 截断能 `520 eV` | 物理第 8 页右栏，`[5904,5943)` |
| 通讯作者 Zhiyong Tang | 物理第 10 页右栏，`[1477,1555)` |

这四条引文的字节摘要和原样跨度均与页文本一致。其余八条引文保留原同篇 JATS 快照。报告状态为 `partial`，12 项中 10 项 `review_pending`，当前任职和 PI 两项 `unverified`。PDF 和 JATS 属于同一论文。 [证据和输入指纹](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/summary.json)

两次 P4 报告字节相同，SHA-256 为 `6911c40b73fb57f387f90dfd9e86f9324364e5d8aa6f85f11d3a4be767403e99`。重建回执返回 `matched`、退出 `1`。把候选末尾换行换成一个空格后，核验退出 `3` 并给出 `candidate_mismatch`。选用原来绑定 0/10 页文本的案卷时，报告退出 `3` 并给出 `source_mismatch`。十条命令前后，原 PDF、原案卷、原快照、冻前对照、哨兵及本次输入的哈希一致。 [原始命令及退出码](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/commands.json) · [核验回执](../../.tools/p3-public-layout-20261125T042732Z-4983816f/replay-20261125T044511Z-defce8d6/verify.json)

## 验证范围

脚本运行时 SHA-256 为 `368add5e939ebe09c48b3426fcf670c0faed538f436439e788b29706b547e2a3`。无版面清单的既有合成验收执行 30 条命令，216 条断言通过，含 OCR、截断及超时。主会话对照复算 60 份 stdout 和 stderr 文件摘要。贡献指南中的 PowerShell 示例实际退出 `1`，交付同样的 3 个选定页。 [既有验收重放](../../.tools/p3-public-layout-20261125T042732Z-4983816f/legacy-368add5e/parser-acceptance-report.json) · [使用指南复跑](../../.tools/p3-layout-ff2f3be2ede74a5c9ef1286df197f044/parser-report.json)

四个独立合成夹具中，三项符合冻结预期。标准双栏成功，跨切线和图文混排各留下缺口。逆序夹具预期重排并交付，实际退出 `1`，返回 `layout_reading_order` 并留下缺口，该用例按冻结预期判为失败。当前版面规则在栏内阅读顺序无法核实时保留页级缺口。另三个带绘图遮挡、显式裁切或会裁切的文本绘制模式的对照均按预期留下缺口。 [版面夹具记录](../../.tools/p3-layout-tester-20261125/final-20261125T044721Z/fixtures-final/fixture-final-report.json) · [遮挡与裁切记录](../../.tools/p3-layout-tester-20261125/final-20261125T044721Z/occlusion/summary.json)

同一已安装 dev10 运行 P3 的 39 项及 P4 的 42 项专项回归，均通过。新增版面回归 10 项通过，覆盖清单严格性、同一字符集合的逆序、区域核验及截断前缀。该开发 wheel 的 SHA-256 为 `368abbc7ce9a3a2b13a891b35f6de7310598d30bfc4a5323b4819fb00451b39d`。 [版面回归](../../tests/test_p3_pdf_layout.py)

本轮实证限于已标注的版面、固定工具版本及上述四条可定位的原生页引文。PDFium 原样交付断词等排版字符，并可能将脚注或上标引文与正文相邻数字拼接。例如第 8 页网格末位和上标引文 49 在文本中相邻，该字段未作为可核对的计算断言。图文混排页、其他论文版式和实际翻译质量仍需样本验收。实际翻译、具名人工裁定、正式资料库写入、托管 CI、全根套件和参考树离线契约套件未运行。

## 交付文件

- 解析脚本增加显式版面清单、逐页几何核对和诊断。 [脚本](../../scripts/verify_p3_pdf_ocr.py)
- 根测试增加独立于 PDF 工具环境的标准库版面回归。 [测试](../../tests/test_p3_pdf_layout.py)
- 贡献指南、P3 用法、ADR、架构和 README 同步工具入口和适用范围。 [贡献指南](../../CONTRIBUTING.md#p3-显式双栏版面) · [P3 用法](../PAPER_TEXT.md) · [ADR-0012](../adr/0012-offline-paper-text.md) · [架构](../../ARCHITECTURE.md) · [README](../../README.md)
- 实施计划、变更记录和本验收记录保存阶段结果。原始 PDF、清单、页文本、诊断和运行记录在本机 `.tools/`。 [实施计划](../IMPLEMENTATION_PLAN.md) · [变更记录](../../CHANGELOG.md)
