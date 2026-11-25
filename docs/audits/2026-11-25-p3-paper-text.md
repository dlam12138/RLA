# P3 离线页文本与译文验收

本轮以 `a1e3d86e80789623c1e071884e960d3cfbc67a38` 为基线，在 Windows x64 和 CPython 3.14.10 上验收 `0.0.0.dev8`。本机首轮用合成 PDF、预先准备的页文本和人工译文验证 RLA 的交接、页级覆盖与产物核验。 [实施计划](../IMPLEMENTATION_PLAN.md#p3-按需翻译与结构提取) · [操作指南](../PAPER_TEXT.md) · [ADR-0012](../adr/0012-offline-paper-text.md)

## 交付文件

- 新增 `src/rla/_paper_text.py` 和 `src/rla/_paper_text_cli.py`，从 `src/rla/__main__.py` 接入 `paper-text plan|submit|verify`。`pyproject.toml` 和 `src/rla/__init__.py` 使用开发版本 `0.0.0.dev8`。
- 新增 `tests/test_paper_text.py`，覆盖字节绑定、完整和部分结果、Unicode 区间、批准、额度、超时、重复提交、故障检测和真实 CLI 往返。更新 `tests/test_audit.py` 的版本断言。
- 新增 `docs/PAPER_TEXT.md`、ADR-0012 与本报告，更新 `AGENTS.md`、`API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、实施计划、项目规格和 ADR 索引。 [公共接口](../../API.md#p3-文献页文本与译文)

## Windows 本机离线构建与根测试

2026-11-25 08:49:25–08:54:24（UTC+08:00）运行贡献指南中的 `scripts/verify_p0_test.py`。本机编译检查覆盖 23 个源码模块和 19 个 Python 测试文件。构建依赖从本机 wheelhouse 按锁安装，独立环境安装本次 wheel，两个 `pip check` 均通过。九个子命令均退出 `0`。从隔离解释器导入后核对 `site-packages`、pip 安装来源和四处模块字节，根源码、构建快照、wheel 与安装内容的 23 个模块逐字节匹配。版本为 `0.0.0.dev8`，运行依赖为空。 [运行摘要](../../.tools/verify-p0-test-20261125T004925Z-5ca48fec037a/summary.json) · [命令记录](../../.tools/verify-p0-test-20261125T004925Z-5ca48fec037a/logs/commands.jsonl)

最终 wheel 为 186,637 字节，SHA-256 为 `6c582be5b4e245a0428d8a960340ec0c3eb3e701667ee9faef06562b19c0e0f7`。根套件发现 726 项，714 项通过，12 项因本机符号链接权限跳过。39 项 P3 测试全部通过。独立 tester 的前一轮构建在写后边界修复前通过 709 项、跳过 12 项，保留为初版记录。 [本机 wheel](../../.tools/verify-p0-test-20261125T004925Z-5ca48fec037a/dist/rla-0.0.0.dev8-py3-none-any.whl) · [最终 unittest 输出](../../.tools/verify-p0-test-20261125T004925Z-5ca48fec037a/logs/unittest.stderr.txt) · [初版摘要](../../.tools/verify-p0-test-20261125T004321Z-ed81080f43ba/summary.json)

## 独立多页验收

Tester 从最终 wheel 的安装环境执行 101 条命令，四页合成真值包含空白页和一页内的重复文句。645 条断言全部通过。范围覆盖包括摘要、选段、全文提取和全文人工翻译。缺中页、截断、错绑或漏交译文、额度恰满和超限均有独立结果。完整结果反复提交时实读文件字节和修改时间一致。两进程同时提交同一目标时，两个命令均退出 `0`，一个创建，另一个读回复用。对合成输入和交付件的篡改检查给出固定诊断，原文和手写笔记的前后摘要各自一致。 [独立摘要](../../.tools/p3-tester-final2-20261125T005609Z/evidence/summary.json) · [命令记录](../../.tools/p3-tester-final2-20261125T005609Z/evidence/commands.jsonl) · [逐项断言](../../.tools/p3-tester-final2-20261125T005609Z/evidence/assertions.jsonl)

另外六个进程内注入场景通过。模拟写后页文本、PDF 或译文回传漂移，创建后的超时与回执丢失都保留目标并报告文件效果。复用后超时退出 `3`，现有产物字节保持一致。主会话对照最终 wheel 摘要、101 条命令的序号与 202 份 stdout、stderr 文件的 SHA-256，并核对独立注入的六条结果。 [注入场景](../../.tools/p3-tester-final2-20261125T005609Z/probe-evidence/summary.json)

先前运行保留了验收脚本的未绑定变量、跨目标沿用批准摘要和错误预期。Tester 根据原始 stdout、stderr 修正探针，随后在同一 wheel 上用新合成目录完成复跑。 [探针初次记录](../../.tools/p3-tester-final-20261125T005202Z/attempt1-evidence/summary.json) · [跨目标批准记录](../../.tools/p3-tester-final-20261125T005202Z/attempt2-evidence/summary.json) · [修正前完整运行](../../.tools/p3-tester-final-20261125T005202Z/evidence/summary.json)

## 操作指南复跑

2026-11-25 08:50:46–08:50:47（UTC+08:00），主会话用最终 wheel 在新合成目录执行指南的三个 PowerShell 示例块。`workbench init-demo` 和 `paper-text plan`、`submit`、`verify` 均退出 `0`。独立读回产物为 `complete`，包含第 1 页的 `[0,26)` 原文和中文译文。输入 PDF 和合成手写笔记的前后 SHA-256 各自一致。 [示例结果](../../.tools/p3-guide-final-20261125T005046Z-f129ca35/summary.json) · [原始输出](../../.tools/p3-guide-final-20261125T005046Z-f129ca35/guide-output.txt)

## 独立审查与修正

首轮审查指出提交后的期限核对、写入期间原文漂移和回执丢失三个边界。最终实现将相同的有界输入核对用于写入前后，并在新建目标已经发生时报告可能的文件效果，保留可核对现场。根测试对写后期限、输入漂移和 stdout 故障做了进程内注入，并检查已有产物的处理结果。独立复审确认三个问题已解决。 [审查与复审](lody://session/0fac1b02-eee1-4deb-ae0e-4fa3b89547d9?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [最终回归用例](../../tests/test_paper_text.py)

## 文档与参考树

运行贡献指南的文档检查，39 份根 Markdown 的 806 个本地链接和 214 个标题片段通过，零跳过。`CLAUDE.md` 仅包含 `@AGENTS.md` 导入，37 个参考文件的大小和 SHA-256 均与基线一致。

## 后续验收边界

真实 PDF 解析、OCR、翻译服务、实际端点费用、工作台任务接入、Zotero 链接附件、正式 Vault、托管 CI、部署和参考树离线契约套件均为 `Not run`。合成测试证明范围和文件证据能够核对。实际提取与译文质量需按选定工具和独立真值验证。 [后续验收条件](../adr/0012-offline-paper-text.md#取舍与后续条件)
