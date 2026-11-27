# 第二篇公开论文的复杂版面与引文核对

2026-11-27 选用 Iborra-Torres 等的论文 DOI `10.1039/D2MA01076C`。验收使用伦敦南岸大学公开馆藏提供的出版版 PDF，文件为 1,734,768 字节，SHA-256 为 `a406a0ec35ad923e78ba7dd3badc593ae890e7c474252566558668d596fba501`。采用出版者标示的 CC BY 3.0 Unported。两个独立 PDF 库均读出 12 个物理页。 [出版方记录](https://pubs.rsc.org/en/content/articlelanding/2023/ma/d2ma01076c) · [馆藏副本](https://researchportal.lsbu.ac.uk/ws/portalfiles/portal/11017272/3D%20printed%20SrNbO2N%20photocatalyst.pdf) · [冻前锚点](../../.tools/p4-public-b-20261127T022305Z-41725742/frozen-anchors.md)

## P3 版面

物理第 4 页的计算方法横跨两栏，右栏还有 XRD 图。第 6 页有短表和两张图，第 8 页双栏各有一张表，表下分别有图。锁定工具环境两次运行 `--page-count 12 --auto-layout`，均以 `1` 退出，交付相同页文本字节，SHA-256 为 `72a5594557fcf149f3be8100833d109dd7a685a22e14fae62cc4763d1a02505d`。12 页均为 `failed`，诊断均为 `mixed_text_image`，没有成功页可作阅读顺序核对。另行读取 PDFium 文本层时，第 6 页表格与正文、第 8 页两张表与图注的先后次序和目读版面不同。冻前抽查的表内数值仍与其行对应。 [逐页检查](../../.tools/p4-public-b-20261127T022305Z-41725742/independent-page-inspection.json) · [版面对照](../../.tools/p4-public-b-20261127T022305Z-41725742/anchor-comparison.md) · [自动模式诊断](../../.tools/p4-public-b-20261127T022305Z-41725742/p3-stderr.json)

首轮字节比较辅助命令因本机 PowerShell 不支持 `Byte[].AsSpan()` 中断。之后用 Python 比较两次已保存的 stdout，字节一致。 [复验记录](../../.tools/p4-public-b-20261127T022305Z-41725742/helper-note.md)

## P4 引文

使用已安装的 dev22 wheel，保留 P3 的 12 个缺口。两份快照引自同一出版版的 PDFium 文本层，使用同一 DOI 归并旁证出处。选段覆盖发表时的单位关系、通讯作者、催化剂、PBE、HSE06 及截断能。复杂表格的数值仅用于版面目读对照。 [案卷与输入指纹](../../.tools/p4-public-b-20261127T022305Z-41725742/case-input-fingerprints.json) · [报告分析](../../.tools/p4-public-b-20261127T022305Z-41725742/p4-analysis.json)

组合案卷故意加入同一计算的 400 eV 反例，使其与原文 500 eV 形成竞争值。结果为 7 项待人工裁定和 2 项冲突，13 条引文均可定位。两次报告逐字节一致，重建返回 `matched`、退出 `1`，修改候选的末尾字节后返回 `candidate_mismatch`、退出 `3`。报告 SHA-256 为 `2e3385e3d7293809a7c3180403bc8161cbe350cfd6e18dbfe32a59c7b84e386a`。 [命令账本](../../.tools/p4-public-b-20261127T022305Z-41725742/p4-commands.jsonl) · [核验回执](../../.tools/p4-public-b-20261127T022305Z-41725742/p4-verify-receipt.json)

正对照仅从案卷副本移除上述 400 eV 断言及其引文。500 eV 与其余七项均进入待裁定状态，冲突为零，12 条引文均可定位。报告和重建均退出 `1`，重建返回 `matched`，原 12 页缺口保留。报告 SHA-256 为 `12f18faaa86bfed944795b820046a01deccc4155a1ad333cde7bd44b28b4f17d`。 [正对照分析](../../.tools/p4-public-b-20261127T022305Z-41725742/p4-positive-control-analysis.json) · [验收摘要](../../.tools/p4-public-b-20261127T022305Z-41725742/qa-summary.json)

P4 的 42 项定向回归通过。具名人工裁定、实际翻译和复杂表格恢复仍待验。 [定向测试](../../.tools/p4-public-b-20261127T022305Z-41725742/p4-unit-tests.txt)

## 公开机构旁证

观察日为 2026-11-27。两位作者的机构旁证仅作为本节的来源观察保存。上节 P4 CLI 案卷及报告的证据限于同篇出版版。 [观察记录与响应指纹](../../.tools/p4-two-author-evidence-d52460b72cff/observations.json)

- KI 的 J2-70085 项目页明示 Matej Huš 为该项目的 PI，资助自 2026-03-01 起三年。ZVKDS 的 J1-70020 名单将他列入该项目团队。KI 研究组页面另列组长，但页面无更新日期。观察日的正式任职与常设课题组 PI 仍待核实。 [KI 项目](https://www.ki.si/en/departments/department-of-catalysis-and-chemical-reaction-engineering/aris-j2-70085/) · [KI 研究组](https://www.ki.si/en/departments/department-of-catalysis-and-chemical-reaction-engineering/research-fields-1/) · [ZVKDS 名单](https://www.zvkds.si/projekti/projekt-aris-j1-70020-raziskave-historicnega-pergamenta-in-umetniskih-sredstev-na-podrocju-dediscinske-znanosti/)
- VITO 的专家页面列出 Vesna Middelkoop，页面无更新日期。主办方的 2026 年 2 月活动记录列她为 VITO 讲者，日期依据限于该次活动。观察日的正式任职和常设课题组 PI 仍待核实。 [VITO 专家页面](https://nano.vito.be/en/solutions/design-and-synthesis/shaping-materials) · [活动记录](https://www.1cube.eu/3ed-winter-school-on-gasification-and-membrane-reactors-2/)
