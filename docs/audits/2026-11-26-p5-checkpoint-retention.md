# P5 多代检查点保留计划与核验验收

dev18 增加只读子命令 `intake checkpoint-retention plan` 与 `intake checkpoint-retention verify`。两条命令仅输出至 stdout，按调用者显式给出的选择单与各代检查点目录，复用既有 v1 只读检查点加载链逐代核验完整载荷、按同遍实读字节计量逻辑大小与有符号增量、按不同已验证清单摘要计数保护最低保留后缀，并支持逐字节核验已保存计划。命令不扫描 `ROOT` 或外部目录以发现检查点、不打开 SQLite 数据库、不写入磁盘、也不具备删除或清理执行权限。 [保留计划手册](../CHECKPOINT_RETENTION.md) · [命令接口](../../API.md#p2-可恢复导入) · [ADR-0016](../adr/0016-offline-checkpoint-retention.md)

## 实现与独立审查

本轮从 `58a9c33` 开始。planner 在 CPython 3.14.10 上预先独立核算 4 个固定字节真值对象（选择单 624 字节、规范 `J(plan)` 1,747 字节、计划 stdout 2,034 字节、匹配回执 328 字节）及带附件两代对照（`11053` / `13628` / `+2575` 字节），冻结单次累计预算（32 代、4,096 普通文件、1 GiB 已验证逻辑字节）、错误优先级与全保留阻塞规则。本轮全部为本地标准库契约，未调用 researcher。 [规划](lody://session/dc133a16-c5c2-4dfc-8957-128f9acc968a?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/3336a015-213f-4fd3-a819-4afd5a4474f6?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/f7266be1-b0ff-436b-9c53-ab58c6f96f58?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立验收](lody://session/7002ec33-23c5-46b9-833c-b393d30b4174?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

首轮独立 reviewer 审查指出两项问题：`verify()` 离开 `ROOT` 后二次解析并重新进入 `ROOT` 未比对首次目录实体身份，以及测试未显式断言带附件两代的绝对字节真值 `11053`、`13628`、`+2575`。coder 在同一目录生命周期内完成重建与候选读取并增加 `_verify_root_identity()` 核对，补齐 `ROOT` 替换竞态、软链接别名优先级及带附件绝对真值测试。独立 reviewer 对冻结的 v2 19 文件候选给出 **Approve**。 [v2 候选摘要](../../.tools/p5-retention-dev18/candidate-v2-sha256.json)

## 离线构建与根套件

独立 tester 于 2026-11-26 12:17:22–12:24:45（UTC+08:00）直接从 `E:\RLA` 执行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，退出 `0`。安装后的根套件发现并运行 **973 项**：**959 项通过、14 项跳过、0 项失败、0 项错误**。14 项跳过均为符号链接相关用例（10 项记录 `WinError 1314` 权限不足，4 项记录符号链接或目录符号链接不可用）。 [构建摘要](../../.tools/verify-p0-test-20261126T041722Z-69ad6947319e/summary.json) · [命令账本](../../.tools/verify-p0-test-20261126T041722Z-69ad6947319e/logs/commands.jsonl) · [跳过明细](../../.tools/p5-retention-dev18/tester/p0-skip-details.json)

最终 dev18 wheel 为 **239,285 字节**，SHA-256 为 `bb6ae02883944db2a6d93895268189b63d7494bd707b92e1be8c392e0baf4dfe`。`direct_url.json` 哈希、解释器导入身份（`rla.__version__ == 0.0.0.dev18`）以及源码、wheel 与安装目录中的 **34 个模块**均逐字节核对一致。主会话已独立复核 18 个未改动代码/测试/文档文件、构建摘要与 wheel 实际摘要。 [本机 wheel](../../.tools/verify-p0-test-20261126T041722Z-69ad6947319e/dist/rla-0.0.0.dev18-py3-none-any.whl) · [模块比对](../../.tools/p5-retention-dev18/tester/p0-module-byte-comparison.json)

## 独立黑盒、跨版与手册验收

独立 tester 使用新装 dev18 `run_python` 与本机留存并核验 METADATA/SHA-256 的 dev12–dev17 六份历史 wheel，于 2026-11-26 12:17:10–12:55:39（UTC+08:00）完成全部黑盒与跨版验收（统一命令账本 249 条记录）。 [验收摘要](../../.tools/p5-retention-dev18/tester/acceptance-summary.json) · [统一命令账本](../../.tools/p5-retention-dev18/tester/acceptance-command-ledger.jsonl) · [黑盒摘要](../../.tools/p5-retention-dev18/tester/blackbox-summary.json) · [跨版摘要](../../.tools/p5-retention-dev18/tester/cross-version-summary.json)

| 验收维度 | 实测结果 |
| --- | --- |
| 4 组手算真值与保留策略 | 黑盒 **13/13 组通过**（39 条 CLI 命令）。选择单（624 字节 `6db17201…240`）、`J(plan)`（1,747 字节 `b2a5ea9e…977`）、`plan` stdout（2,034 字节 `e816a03b…713`）与 `verify` 匹配回执（328 字节 `c34e7daf…3a8`）均逐字节一致。覆盖乱序/跳号、正负零增量、`Z,A,B,B` 重复摘要后缀保护、`hold=true` 保护、两类 blocker 单独与同时触发（`plan`/`verify` 均退出 `1`），以及两代 PDF/SI 计量（不双计快照、不跨代去重 PDF、计入 SI）。 |
| 完整性、优先级、并发与零写入 | 覆盖错摘要、同长度 SI 篡改、快照篡改、多余/缺失成员、未来版本、混合工作区（`checkpoint_workspace_mismatch/3`）、最新代损坏（空 stdout 退出 `3`）、检查点损坏优先于候选损坏、5 类候选字节篡改（`candidate_mismatch/3`）、中文路径/嵌套/别名/硬链接、四进程并发一致、终止重跑一致与外部 stdout 断管（`output_error/4`）。受保护目录与旁置旧工件变更文件数为 0，无新建 WAL/SHM 或恢复根。 |
| dev12–dev17 跨版回归 | **10/10 组通过**（182 条命令）。六版在同一合成工作区生成 12 份多代 v1 检查点，dev18 `checkpoint-retention` 及旧 `verify-checkpoint` 72 次比对五字段回执逐字节一致，混入异库拒绝，六版旧代在独立新根完成恢复、重放并保持暂停。dev14–dev17 `tick`、dev15–dev17 `due`、dev16–dev17 `check-compat` 与 dev17 `workflow-observation`（2,532 字节完整报告、部分退出 `1` 与候选失配）均保持逐字节一致。 |
| PowerShell 手册缺陷修复与复跑 | tester 发现 `docs/CHECKPOINT_RETENTION.md` 第 146 行从 `intake checkpoint` 回执读取不存在的 `workspace_id`，导致 PowerShell 7.6.4 原样流程退出 `1`。主会话仅修正该手册代码块（改为经 `intake verify-checkpoint` 回执读取 `workspace_id` 并以 `FileMode.CreateNew` 排他保存候选，不改动任何 Python 代码或 wheel），随后以同一 dev18 `run_python` 在 PowerShell 7.6.4 下原样重跑手册代码块：退出 `0`，输出 `ready` 与 `matched`，重复 `CreateNew` 被拒且 `candidate.json` SHA-256 保持不变（`d7a6112c…1eaaac`）。 [手册失败记录](../../.tools/p5-retention-dev18/tester/retention-powershell-summary.json) · [修正后原样重跑](../../.tools/p5-retention-dev18/handbook-rerun/summary.json) |
| 文档与基线检查 | 补齐本记录与实施计划后，主会话复跑贡献指南文档检查（59 份根 Markdown、1,201 个本地链接、321 个片段，零跳过）、`CLAUDE.md` 导入检查及只读参考树 37 项指纹核对均通过。 |

## 验收范围与改动文件

- 新增运行时为 `src/rla/_checkpoint_retention.py`；修改 `src/rla/_intake_recovery.py`、`src/rla/_intake_cli.py`。版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 新增根测试为 `tests/test_checkpoint_retention.py` 和 `tests/test_checkpoint_retention_cli.py`；修改 `tests/test_intake_recovery.py`。
- 新增文档为 `docs/CHECKPOINT_RETENTION.md`、`docs/adr/0016-offline-checkpoint-retention.md` 和本记录；修改 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/INTAKE.md`、`docs/adr/0011-recoverable-intake.md`、`docs/adr/README.md` 和 `docs/IMPLEMENTATION_PLAN.md`。

本轮仅验证 Windows x64、CPython 3.14.10 上的只读合成多代保留计划与核验。`cleanup_candidate` 与 `candidate_bytes` 仅为审阅建议与逻辑文件字节和，不代表删除授权或实际可释放磁盘空间。14 项符号链接跳过用例、实际历史检查点删除或清理、真实保留期限决策、真实两周观测、系统级常驻调度、真实 Zotero/Obsidian、跨机同步、Kopia/OSS 异地端点、托管 CI、部署及参考树离线契约测试均列为 `Not run`。 [P5 实施计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)
