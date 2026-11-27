# P3 自动分栏到 P4 引文核对

2026-11-27 在 Windows x64 上，以提交 `2d14d6788d50f3e958a1fff4ce86f82a9813d9e3` 的工程脚本和已安装的 RLA dev22 wheel 核验自动分栏到 P4 的交接。样本沿用 DOI `10.1038/s41467-024-50706-1` 的 10 页出版方 PDF 与同篇 JATS 快照。运行前后，历史 PDF、案卷、快照、报告和自动页文本的 SHA-256 均一致。 [样本与许可](2026-11-25-p4-public-paper.md#样本与逐页对照) · [自动分栏验收](2026-11-26-p3-auto-layout.md) · [本次证据](../../.tools/b-p3-p4-auto-handoff-107f4e02/summary.json)

| 检查 | 实际结果 |
| --- | --- |
| P3 自动提取 | 锁定工具环境以 `--page-count 10 --auto-layout` 提取，退出 `1`。第 8–10 页交付文本，第 1–7 页保留缺口。输出 18,603 字节，与 dev21 自动提取结果逐字节一致。 |
| 原生引文 | 对案卷副本只更新 `pages_sha256`。温度、PBE、截断能和通讯作者四条原生引文均在原页码、原区间唯一定位，切片摘要一致。八条 JATS 引文的定位摘要也一致。 |
| P4 报告 | 两次 `research-review report` 均退出 `1`，输出逐字节一致，SHA-256 为 `9b06c6e9c6e3a0ff64193767278802e47e5cc293f97e8925dcb44ea63ef3256a`。12 项断言中 10 项等待人工裁定，当前任职与 PI 两项未核实。 |
| P4 重建核验 | 原候选返回 `matched`、退出 `1`。将候选末尾换行改为空格后，返回 `candidate_mismatch`、退出 `3`，stdout 为空。 |

全部五条命令的参数、退出码和 stdout/stderr 指纹已在本机保存。原始内容和运行产物保留在 `.tools/`。本轮范围为同一论文从自动提取到报告重建的交接。第 1–7 页的图文混排、具名人工裁定和实际翻译仍待验收。 [核验脚本](../../.tools/b-p3-p4-auto-handoff-107f4e02/verify-handoff.py) · [命令账本](../../.tools/b-p3-p4-auto-handoff-107f4e02/commands.jsonl) · [逐页诊断](../../.tools/b-p3-p4-auto-handoff-107f4e02/pages.stderr) · [核验回执](../../.tools/b-p3-p4-auto-handoff-107f4e02/verify.json)
