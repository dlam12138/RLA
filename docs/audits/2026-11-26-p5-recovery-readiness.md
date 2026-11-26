# P5 跨存储只读联合恢复就绪检查验收

dev19 增加只读子命令 `recovery-readiness report` 与 `recovery-readiness verify`。两条命令仅输出至 stdout，按调用者显式给出的 P1 工作台目录、P2 源库目录、带可信清单摘要的 v1 检查点目录以及可选的检查点触发账本、多代保留计划和 14 天工作流观测证据，在同一进程内依次通过普通 SQLite `mode=ro`（`query_only=ON`、`BEGIN DEFERRED`，禁用 `immutable=1`）和既有只读核验链独立观测各组件，核对四条跨存储身份与绑定关系，并支持对已保存报告执行有界逐字节核验。报告固定声明 `consistency="independent_component_observations"` 与 `shared_recovery_point=false`，明确不声称跨存储原子一致、P1 全量备份或已验证实际恢复。 [恢复就绪手册](../RECOVERY_READINESS.md) · [命令接口](../../API.md#p5-跨存储恢复就绪检查) · [ADR-0017](../adr/0017-offline-recovery-readiness.md)

## 实现与独立审查

本轮从 `a38498a` 开始。planner 在 CPython 3.14.10 / SQLite 3.50.4 内存环境中独立核算 7 项固定字节真值对象（P1 必需表列映射 `J` 822 字节、`ready` 报告 2,224 字节 / 匹配回执 240 字节、缺 `owner` 的 `attention_required` 报告 2,317 字节 / 匹配回执 253 字节、清单字节改变的 `not_ready` 报告 1,781 字节 / 匹配回执 244 字节），明确了独立 P1 只读探针与 `prepare()`/`reconcile()` 解耦、不跟随 JSON 内路径、跨目录身份链防嵌套防别名以及错误优先级规则。本轮全部为本地标准库契约，未调用 researcher。 [规划](lody://session/7ce24815-e788-4a9d-980e-12cb42449b97?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/16d1a5a7-cc0f-47ac-a285-df87eb3875e4?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/baf0409e-53b9-42e7-bc72-a100256125ac?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立验收](lody://session/9ec197a7-0389-4fc8-8a67-1e25f39f7b85?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

首轮独立 reviewer 审查指出两项问题：P1 只读探针在检测无非空 WAL/journal 时切用了禁用的 SQLite `immutable=1`（存在并发写入者在检查后提交 WAL 导致漏读误报 `ready` 的窗口），以及文档未明确说明普通 SQLite `mode=ro` 在 WAL 模式库上可能创建或保留 `-wal`/`-shm` 旁文件。coder 移除 `immutable=1` 分支、统一使用普通 `mode=ro` + `query_only=ON` + 单一 `BEGIN DEFERRED` 事务，补充覆盖 P1/P2/触发器的无 `immutable=1` URI 断言及旁文件检查后并发 WAL 提交回归测试，并在手册、ADR-0017、API 与架构说明中将 SQLite 旁文件例外严格限定于 `-wal`/`-shm`。独立 reviewer 对冻结的 v2 29 文件候选给出 **Approve**。 [v2 候选摘要](../../.tools/p5-readiness-dev19/candidate-v2-sha256.json)

## 离线构建与根套件

独立 tester 于 2026-11-26 直接从 `E:\RLA` 执行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，退出 `0`（用时 487.602 秒）。安装后的根套件发现并运行 **1,005 项**：**990 项通过、15 项跳过、0 项失败、0 项错误**（含 `test_attachment_import.py`、`test_record_review.py`、`test_workbench_http.py`、`test_zotero_local.py` 中的既有合成回环 HTTP 测试）。15 项跳过均为符号链接相关用例，逐项原文原因核对为：11 项记录 `WinError 1314` 权限不足（含新增 `test_recovery_readiness.AdmissionAndObservationTests.test_symlink_directory_is_rejected_when_platform_allows_creation`），其余 4 项分别记录 `symbolic links unavailable`（2 项）、`directory symbolic links are not available`（1 项）和 `symbolic links are not available`（1 项）。 [构建摘要](../../.tools/verify-p0-test-20261126T071527Z-0d18cd7e25ca/summary.json) · [命令账本](../../.tools/verify-p0-test-20261126T071527Z-0d18cd7e25ca/logs/commands.jsonl) · [P0 证据与跳过明细](../../.tools/p5-readiness-dev19/tester-run/p0-evidence.json)

最终 dev19 wheel 为 **250,838 字节**，SHA-256 为 `5f91eaab9907d26ff40b438304c2a366d76802e4018716343a12b06df5aafad4`。`direct_url.json` 哈希、解释器导入来源（已安装 `venv-run\Lib\site-packages\rla\__init__.py`）以及源码、wheel 与安装目录中的 **36 个模块**均逐字节核对一致。主会话已独立重算 wheel 字节数与 SHA-256 并复核全部原始汇总记录。 [本机 wheel](../../.tools/verify-p0-test-20261126T071527Z-0d18cd7e25ca/dist/rla-0.0.0.dev19-py3-none-any.whl)

## 独立黑盒、跨版与手册验收

独立 tester 使用新装 dev19 `run_python`（从仓库外临时目录调用）与本机留存的 dev12–dev18 七份历史 wheel，于 2026-11-26 15:40:55（UTC+08:00）前完成全部黑盒、手册与跨版验收。 [总验收摘要](../../.tools/p5-readiness-dev19/tester-run/summary.json) · [黑盒摘要](../../.tools/p5-readiness-dev19/tester-run/blackbox-20261126T153410-2f5f27f2/blackbox-summary.json) · [跨版摘要](../../.tools/p5-readiness-dev19/tester-run/cross-version-20261126T153353-6a5b1d5a/cross-version-summary.json)

| 验收维度 | 实测结果 |
| --- | --- |
| 7 项固定真值与状态矩阵 | 安装后黑盒 **22 组场景、51 次 CLI 调用、31 组文件对账**全部通过。P1 必需表列映射（822 字节 `bbb92617…26a5`）、`ready` 报告（2,224 字节 `cdcbfc1a…8041`）与回执（240 字节 `932936bb…8768`）、缺 `owner` 报告（2,317 字节 `d5593252…345d`）与回执（253 字节 `cf5decb4…34ad`）、清单变更 `not_ready` 报告（1,781 字节 `cd41ed10…8c5b`）与回执（244 字节 `5ef2624e…3714`）均逐字节命中。覆盖 `shared_recovery_point=false`、四项 `links`（`matched`/`mismatch`/`unverified`/`not_selected`）以及 `checkpoint_trigger`、`checkpoint_retention`、`workflow_observation` 全部可选组组合。 |
| 候选篡改、路径安全与文件对账 | 覆盖 5 类候选字节篡改（空白、BOM、CRLF、截断、尾随字节 -> `candidate_mismatch/3`）、候选不可读（`candidate_unreadable/3`）、超长候选有界读取、`usage_error/2`（重复标量、非法参数、目录重叠/嵌套/别名、选择单与 CLI 矛盾）及真实子进程 stdout 断管（`output_error/4`）。31 组文件对账确认全部应用文件及 3 份 SQLite 主库 `.sqlite3` 前后字节数与 SHA-256 不变；SQLite 引擎普通 `mode=ro` 打开 WAL 库时共记录到 9 次 `-wal`（0 字节）/`-shm`（32,768 字节）旁文件状态变化（8 次由不存在变为存在，1 次已有 `-shm` 摘要变化，见 `golden-missing-owner-report`），均单独记录，应用未清理或修改现场。 |
| PowerShell 7.6.4 原样手册 | 直接提取 `docs/RECOVERY_READINESS.md` 代码块（SHA-256 `2d0468e7…3319`）在仓库外临时目录以 dev19 `run_python` 原样执行：退出 `0`，报告状态 `ready`（2,224 字节），核验回执 `matched`，重复 `FileMode.CreateNew` 被拒绝且首个候选文件保持不变。 [手册证据](../../.tools/p5-readiness-dev19/tester-run/powershell-manual/summary.json) |
| dev12–dev18 七版跨版回归 | **7/7 版本、162 次命令**全部通过。七版各自生成 P1、P2 与 v1 检查点，dev19 `recovery-readiness report|verify` 均返回 `ready/0` 与 `matched/0`；49 组跨版 `verify-checkpoint` 五字段回执原始字节一致；dev16–dev19 两类七字段 `check-compat`、dev17–dev19 `workflow-observation`（2,532 / 337 字节）与 dev18 `checkpoint-retention`（1,137 / 328 字节）原始字节无回归。注：本次派发清单中 dev12 摘要误少写一位 `e`（实测档案为 `92c5f21d913f11030fc91cbe4c54d6441c04e827ecba36c6f85f19c1dee21f2f`），tester 已对照 dev12 官方构建摘要与 dev18 跨版记录双重核验后完成安装与矩阵验收。 |
| 文档与基线检查 | 补齐本记录与实施计划后，主会话复跑贡献指南文档检查（62 份根 Markdown、1,240 个本地链接、332 个片段，零跳过）、`CLAUDE.md` 导入检查、只读参考树 37 项指纹核对及 `git diff --check` 均通过。 |

## 验收范围与改动文件

- 新增运行时为 `src/rla/_recovery_readiness.py` 与 `src/rla/_recovery_readiness_cli.py`；修改 `src/rla/_workbench_state.py`、`src/rla/_intake_gateway.py`、`src/rla/_checkpoint_trigger.py`、`src/rla/_files.py`、`src/rla/_checkpoint_retention.py`、`src/rla/__main__.py`。版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 新增根测试为 `tests/test_recovery_readiness.py` 与 `tests/test_recovery_readiness_cli.py`；修改 `tests/test_workbench_state.py`、`tests/test_intake_gateway.py`、`tests/test_checkpoint_trigger.py`、`tests/test_checkpoint_retention.py`。
- 新增文档为 `docs/RECOVERY_READINESS.md`、`docs/adr/0017-offline-recovery-readiness.md` 和本记录；修改 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/WORKBENCH.md`、`docs/INTAKE.md`、`docs/CHECKPOINT_RETENTION.md`、`docs/WORKFLOW_OBSERVATION.md`、`docs/adr/README.md` 和 `docs/IMPLEMENTATION_PLAN.md`。

本轮仅验证 Windows x64、CPython 3.14.10 / SQLite 3.50.4 上的跨存储只读联合恢复就绪检查。该报告不构成实际恢复演练、P1 全量备份或跨存储原子一致点证明。15 项符号链接跳过用例、跨 SQLite 版本复核、真实 P1/P2/异地恢复演练、实际历史检查点删除清理、真实两周观测、正式持续运行、真实 Zotero/Obsidian、Kopia/OSS 异地端点、托管 CI、部署及参考树离线契约测试均列为 `Not run`。 [P5 实施计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)
