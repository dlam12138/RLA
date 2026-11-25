# P4 离线科研证据核对验收

本轮从 `7f5a92d` 开始，按单篇论文范围交付开发版本 `0.0.0.dev9`。合成案卷使用明确选定的 PDF、页文本、旁证和人工裁定。运行环境为 Windows x64、CPython 3.14.10。 [实施计划](../IMPLEMENTATION_PLAN.md#p4-高级科研信息与领域能力) · [输入契约](../RESEARCH_REVIEW.md) · [ADR-0013](../adr/0013-offline-research-review.md)

## 交付文件

- `src/rla/_research_review.py` 处理角色、时间、引文、领域字段与裁定。`src/rla/_research_review_cli.py` 和 `src/rla/__main__.py` 提供只读命令和报告重建。
- `src/rla/_pdf_bytes.py` 和 `src/rla/_strict_json.py` 分别复用 PDF 字节检查和确定性 JSON 渲染。`src/rla/_paper_text.py`、`src/rla/_paper_text_cli.py` 接入共享实现。`pyproject.toml` 与 `src/rla/__init__.py` 同步开发版本。
- `tests/test_research_review.py` 覆盖科研关系、时间与文件证据。`tests/test_audit.py` 同步开发版本断言。
- 文档新增 `docs/RESEARCH_REVIEW.md`、ADR-0013 和本记录。同步 `AGENTS.md`、`API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、实施计划、项目规格和 ADR 索引。

## Windows 本机离线构建与根测试

2026-11-25 11:14:11–11:21:01（UTC+08:00），按贡献指南运行 `scripts/verify_p0_test.py`。从本机 wheelhouse 安装锁定构建依赖，九个子命令均退出 `0`，两个 `pip check` 均通过。源码、构建源快照、wheel 与安装内容的 27 个模块逐字节匹配。wheel 为 201,670 字节，SHA-256 为 `a14c90d74f401e692b9809051346e9026d433217a4006df28ce34e0bbac8a0e5`。根套件发现 766 项，通过 754 项，12 项因本机符号链接权限跳过。其中 P4 的 40 项和 P3 的 39 项全部通过。 [运行摘要](../../.tools/verify-p0-test-20261125T031411Z-1730c86dc7e9/summary.json) · [命令及退出码](../../.tools/verify-p0-test-20261125T031411Z-1730c86dc7e9/logs/commands.jsonl) · [最终 unittest 输出](../../.tools/verify-p0-test-20261125T031411Z-1730c86dc7e9/logs/unittest.stderr.txt)

初版 dev9 的根套件退出 `1`。工作台用例 `test_lost_response_create_replays_one_task` 在轮询任务列表时收到 HTTP 500。dev8 基线及最终 dev9 的根套件均通过该用例。对照 wheel 确认工作台模块字节相同，初次 500 的原因仍未确定。 [初次失败日志](../../.tools/verify-p0-test-20261125T030710Z-5b3694883773/logs/unittest.stderr.txt) · [dev8 基线日志](../../.tools/verify-p0-test-20261125T004925Z-5ca48fec037a/logs/unittest.stderr.txt)

## 独立合成验收

Tester 用最终 wheel 执行九组预先标注的合成案卷，共 52 条命令和 1,408 条断言，全部匹配预期。覆盖同名作者、多单位与组、通讯作者与 PI、时间错配、Unicode 位置、复杂页缺口、相反证据、竞争值、输入替换和报告篡改。补验确认同名反证仍待消歧，`195 %`、`−95 %` 及错位单位均无法支持 `95 %`。主会话复核了实际与预期退出码、104 份 stdout 和 stderr 的字节摘要、断言结果，以及每次调用前后的合成输入与手写哨兵指纹。Tester 记录的 51 项项目文件指纹也逐项匹配。 [预先标注的真值](../../.tools/p4-tester-20261125T031636Z-805a2f48/evidence/truth-table-pre.md) · [独立摘要](../../.tools/p4-tester-20261125T031636Z-805a2f48/evidence/summary.json) · [原始命令及指纹](../../.tools/p4-tester-20261125T031636Z-805a2f48/evidence/commands.jsonl) · [逐项断言](../../.tools/p4-tester-20261125T031636Z-805a2f48/evidence/assertions.jsonl)

## 独立审查与修正

reviewer 首轮发现，已定位但身份待消歧的同名反证，以及分别检查数值和单位的子串匹配，都可能错误升级具名确认。最终实现将身份待消歧的反证留作待审。数值须为完整字面值并与同一行中的原样单位相邻。对负号、相似术语和错位单位补充用例，文档中的身份种类也与解析器同步。reviewer 独立复查了修法及新增用例。 [独立审查与复查](lody://session/4f66e3bb-1f0b-40c6-89d9-43b1d593ab43?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [回归用例](../../tests/test_research_review.py)

## 操作指南复跑

用最终 wheel 的运行解释器执行指南示例。未裁定的报告返回 `1`，加入合成裁定后返回 `0` 且报告为 `complete`。候选报告重建返回 `matched`，回执 SHA-256 与示例保存的原字节一致。 [合成示例](../RESEARCH_REVIEW.md#合成示例) · [回执](../../.tools/verify-p0-test-20261125T031411Z-1730c86dc7e9/guide-receipt.json)

## P5 跨版兼容预演

以两个分别安装的开发 wheel 运行合成回放。dev8 的 12 条命令生成一份 P3 产物和一份含 PDF 副本的 P2 检查点。dev9 的 5 条命令核对 P3 产物，恢复出一条书目的修订 2、一个附件包和一份附件。预览、恢复结果和回读相符，重试返回 `replayed: true`，恢复库保持 `paused: true`。源 PDF、页文本、请求、产物、原检查点和手写哨兵与预演前的 SHA-256 各自一致。 [dev8 摘要](../../.tools/p5-dev8-dev9-final-20261125/before.json) · [dev8 原始命令](../../.tools/p5-dev8-dev9-final-20261125/before-commands.jsonl) · [dev9 摘要](../../.tools/p5-dev8-dev9-final-20261125/after.json) · [dev9 原始命令](../../.tools/p5-dev8-dev9-final-20261125/after-commands.jsonl)

在合成副本中将检查点格式版本改为 `999`，以该副本的新摘要请求恢复预览。命令退出 `3`，返回 `checkpoint_invalid`，目标目录没有创建。原检查点文件的 SHA-256 逐项一致。 [不兼容版本回执](../../.tools/p5-dev8-dev9-final-20261125/incompatible.json)

## 文档与参考树

贡献指南的文档检查通过。43 份根 Markdown 的 902 个本地链接和 236 个标题片段均通过，零跳过。`CLAUDE.md` 的 `@AGENTS.md` 导入声明通过静态检查，37 项参考树文件的集合、大小和 SHA-256 与基线一致。

## 适用范围

本机验收使用合成材料。真实科研资料、联网采集、DSH、复杂版面泛化、正式 Vault、托管 CI、定时运行、实际同步、异地恢复、部署和参考树离线契约套件均为 `Not run`。真实引文的语义、来源独立性和 PDF 提取完整性需要各自的对照。
