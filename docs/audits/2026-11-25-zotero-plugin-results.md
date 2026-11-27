# 2026-11-25 Zotero 插件结果适配验收

## 来源与范围

本轮交付 `0.0.0.dev11` 的 `plugin-result`。历史规格将 Jasminum（茉莉花）登记为标准 Zotero 字段的结果读取对象，所登记的翻译插件是 Translate for Zotero。`zotero-pdf2zh` 在本轮加入 P3 外部翻译结果路径。 [历史规格](../../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_INTEGRATION_SPEC.md) · [操作指南](../ZOTERO_PLUGIN_RESULTS.md)

2026-11-25 核对 zotero-pdf2zh v4.1.8 的成功回执、Jasminum v1.1.45 的元数据保存路径与 Zotero 10 的 Local API 对象版本。译件报告记录选定文件与回执匹配情况。条目快照按同实例、同个人库、同条目键及版本核对。 [译件回执源码](https://github.com/guaguastandup/zotero-pdf2zh/blob/5dd2eaf019f71266764c269bbd2104b559ae95cf/server/server.py#L291-L301) · [元数据保存源码](https://github.com/l0o0/jasminum/blob/v1.1.45/src/modules/metadata/apply.ts) · [对象版本](https://www.zotero.org/support/dev/web_api/v3/local_api#object_versions)

## 本机验证

使用 Windows x64、CPython 3.14.10 和锁定构建依赖。`scripts/verify_p0_test.py` 在新目录离线构建、安装并探测实际导入位置。29 个源模块的字节在源码快照、wheel 和安装目录中一致。 [复跑入口](../../CONTRIBUTING.md#工程环境与构建)

根套件退出 `0`，共 791 项，779 项通过、12 项因 Windows 符号链接权限跳过。新增插件结果回归 13 项全部通过。实际使用的 wheel SHA-256 为 `b7943080178d6395b947e0a3b3606025cf9496e4b3a4a8df4f4641538baa0fc7`。 [构建和测试摘要](../../.tools/verify-p0-test-20261125T054952Z-5598352c2f50/summary.json) · [unittest 原始日志](../../.tools/verify-p0-test-20261125T054952Z-5598352c2f50/logs/unittest.stderr.txt)

合成快照以 `1e999` 表示无效标题，初次验证出现报告与 CSL 视图的处理不一致。修复后用安装包各运行一次，两个视图均退出 `3`，stderr 为 `snapshot_invalid`，stdout 为空。

另用该安装包在新合成目录完成 Jasminum 到 P2 的命令交接。报告、CSL 输出、P1 工作区初始化、P2 库初始化和 `intake scan` 五条命令均退出 `0`。候选为 `ready`，标题、DOI、作者顺序和机构作者与样本一致。两份快照的前后摘要相同。 [交接摘要](../../.tools/plugin-result-p2-handoff-1hx9abz6/summary.json) · [命令记录](../../.tools/plugin-result-p2-handoff-1hx9abz6/commands.json)

独立 tester 使用同一 wheel 和另建的合成目录。12 条命令符合预期，包括译件报告的字节重放、拒绝错误选择与原件自选、快照差异及拒绝实例错配与同版本字段变更。回执引用预设缺失的合成路径。CSL 交接产生 `ready` 候选。主会话复算了 24 份原始输出、选定输入及回执摘要，并核对退出码、诊断和候选字段。委派结果回传超时，实际验收结果取自已落盘的命令记录和原始输出。 [独立验收摘要](../../.tools/plugin-result-tester-20261125T055735Z-a9f4862e/evidence/summary.json) · [原始命令记录](../../.tools/plugin-result-tester-20261125T055735Z-a9f4862e/evidence/commands.jsonl)

独立 reviewer 核对回执路径、快照身份、作者和日期投影及下游说明，未发现交付阻断项。两份入口实现和回归文件的 SHA-256 在审查前后一致。

## 交付文件

- 实现与版本更新在 `src/rla/_plugin_results.py`、`src/rla/_plugin_results_cli.py`、`src/rla/__main__.py`、`src/rla/__init__.py` 和 `pyproject.toml`。
- 回归覆盖见 `tests/test_plugin_results.py` 和 `tests/test_audit.py`。
- 指南、接口与计划更新见 `README.md`、`API.md`、`CONTRIBUTING.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`docs/ZOTERO_PLUGIN_RESULTS.md`、`docs/INTAKE.md`、`docs/PAPER_TEXT.md` 和 `docs/IMPLEMENTATION_PLAN.md`。
- 决策与验收见 `docs/adr/0014-zotero-plugin-results.md`、`docs/adr/README.md` 和本记录。

## 实际接入边界

实际插件调用、真实库快照采集、在线翻译、译件挂接及书目写回均为 `Not run`。候选译文的覆盖、质量和原译页段对应有独立的 P3 验收条件。茉莉花前后快照的插件归因仍为 `unverified`。 [后续验收边界](../adr/0014-zotero-plugin-results.md#后续条件)
