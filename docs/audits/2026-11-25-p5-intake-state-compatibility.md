# P5 导入状态与触发账本兼容性验收

dev16 增加只读子命令 `intake check-compat`，并让 P2 网关、恢复入口和检查点触发器统一执行固定 v1 结构指纹、身份和版本准入。两个存储均以代码内冻结的 `main.sqlite_schema` 投影摘要（含自动索引与原始 DDL）作为基线，不自动迁移，也不从待测库自学习结构。 [状态检查手册](../INTAKE.md#检查状态版本兼容性) · [命令接口](../../API.md#p2-可恢复导入) · [ADR-0011](../adr/0011-recoverable-intake.md)

## 实现与独立审查

本轮从 `ac97728` 开始。planner 核对四个历史 wheel（dev12–dev15）建库语句和留存触发账本，冻结 P2 18 行基线（`53c0c93f6f353676dba031e35b44342fd8e65bfeb290881702f9c88c048bf04c`）和触发器 6 行基线（`4d3658ad2446b081c6e7e9cb4eb85dfaac97ce9693d9fe72e27fe5202f3f355e`）。researcher 独立核对 SQLite 3.50.4 与 CPython 3.14.10 官方文档，确认 `sqlite_schema` 规范化与自动索引边界、Windows `mode=ro` 的 WAL/SHM/hot journal 行为以及 `sqlite_errorcode & 0xff` 主码提取规则，相关结论与出处已记入 ADR-0011。 [规划](lody://session/a1b7bad4-776a-4f99-a9ad-29f0760dcd69?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [外部事实核对](lody://session/00091914-fea1-4ff1-a6d0-b2c1f12fe0cf?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/aa3f796b-998a-485d-bb02-fd85198cab2d?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/60862dba-d2cd-406a-be4a-c92a3d85893e?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立验收](lody://session/5021e3fe-dad4-48a6-833f-d0591d543a48?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

主会话与独立 reviewer 在多轮复审中共发现并推动修复以下边界：

- 网关 `check_compatibility()` 修正 `workspace_uninitialized` 到 `state_missing` 的映射；`_check_database_compatibility()` 和 `_open()` 二次核验改为按 `sqlite_errorcode & 0xff` 区分 `CORRUPT`/`NOTADB` 与 `BUSY`/`LOCKED`/I/O 错误；`reconcile` 将修订文件创建移入锁内兼容复核之后。
- 触发器 `_is_busy()` 改为存在整型 `sqlite_errorcode` 时直接依据主码判断，不再对有效非锁错误码回退消息文本匹配。
- 恢复层 `restore()` 将目标库兼容核验移至 `_load_checkpoint` 遍历检查点附件之前，并将来自网关的 `state_invalid` 规范映射为 `state_mismatch`。
- 恢复网关 `restore_snapshot()` 以 `_claim_restore` 提交为精确 `partial` 分界线：只读内存冻结后、首次写锁前变版保持 `partial=False`（退出 `3`，无 `partial_output_possible`）；认领提交后直至提交后读回完成期间的网关错误统一标记 `partial=True`（退出 `4`）。

独立 reviewer 最终核对 19 个候选文件的 v4 冻结摘要（与工作区逐字节一致）并给出 **Approve**。 [v4 候选摘要](../../.tools/p5-compat-dev16/candidate-v4-sha256.json)

## 离线构建与根套件

独立 tester 于 2026-11-25 22:20:13–22:27:28（UTC+08:00）直接从 `E:\RLA` 执行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，退出 `0`。安装后的根套件发现并运行 **910 项**：**896 项通过、14 项跳过、0 项失败**（耗时 409.237 秒）。14 项跳过均为符号链接相关用例（10 项记录 `WinError 1314` 权限不足，4 项记录符号链接或目录符号链接不可用）。 [构建摘要](../../.tools/verify-p0-test-20261125T142013Z-f977c137895e/summary.json) · [命令账本](../../.tools/verify-p0-test-20261125T142013Z-f977c137895e/logs/commands.jsonl) · [根套件输出](../../.tools/verify-p0-test-20261125T142013Z-f977c137895e/logs/unittest.stderr.txt) · [跳过明细](../../.tools/p5-compat-dev16/tester/final-v4/root-unittest-summary.json)

最终 dev16 wheel 为 **227,205 字节**，SHA-256 为 `2efc7d9ae40d256fc1731cf20afc6992214f97c9ec01718315e1d58378e84c66`。`direct_url.json` 哈希、解释器导入路径（`rla.__version__ == 0.0.0.dev16`）以及源码、wheel 与安装目录中的 **31 个模块**均逐字节核对一致。主会话已独立复核 19 个候选文件、构建摘要与 wheel 实际摘要。 [本机 wheel](../../.tools/verify-p0-test-20261125T142013Z-f977c137895e/dist/rla-0.0.0.dev16-py3-none-any.whl) · [模块比对](../../.tools/p5-compat-dev16/tester/final-v4/root-build-identity.json)

## 独立跨版与黑盒验收

tester 使用新装 dev16 `run_python`（从 `%TEMP%` 外部目录启动 CLI）以及本机留存的 dev12–dev15 历史 wheel，于 2026-11-25 22:32:08–22:33:39（UTC+08:00）完成最终黑盒矩阵：**217/217 项检查通过、0 项失败，共 175 条命令**。首轮黑盒曾有 1 项脚本断言因把 SQLite `-wal`/`-shm` 旁文件计入整树相等而报 216/217；原始记录已留存，修正为分别核对应用文件/主库与旁文件后全量重跑通过，期间未改动候选代码。 [最终验收汇总](../../.tools/p5-compat-dev16/tester/final-v4/final-v4-summary.json) · [最终报告](../../.tools/p5-compat-dev16/tester/final-v4/run-20261125T143208Z-9e8e876c/acceptance-report.json) · [命令清单](../../.tools/p5-compat-dev16/tester/final-v4/run-20261125T143208Z-9e8e876c/commands.jsonl) · [首轮诊断记录](../../.tools/p5-compat-dev16/tester/final-v4/run-20261125T142854Z-d54eb69a/acceptance-report.json)

| 验收维度 | 实测结果 |
| --- | --- |
| dev12–dev15 的 P2 库与 v1 检查点 | 四版分别用隔离安装的历史 wheel 建合成库并生成检查点。dev16 `check-compat --root` 均以退出码 `0` 输出精确七字段规范 JSON，结构指纹均为 `53c0c93f…bf04c`。状态、活动修订、批准与请求键可回读；旧检查点经 `verify-checkpoint`、`restore-plan`、`restore`（首轮 `replayed=false`、重放 `replayed=true`）恢复到暂停新库，效果数量逐项匹配。 |
| dev14、dev15 的触发账本 | dev16 `check-compat --state` 均返回 `4d3658ad…f355e`。覆盖首次成功、损坏检查点暂停（退出 `3`）、显式重试恢复和 `due` 取最新尝试；dev14 与 dev15 旧版 `tick` 均逐字节重放 dev16 提交的原回执及退出码。dev12、dev13 记为 N/A。 |
| 不兼容与越界矩阵 | 覆盖未来版本（`2`/`999`）、缺 P2 业务表、视图替表、同名列缺唯一自动索引、错误标记/绑定摘要、缺主库、控制目录搬动与参数错误（退出 `2`）。缺主库时未新建同名文件，拒绝时不产生检查点输出目录或恢复包；目标不兼容且计划检查点已删除时，`restore` 先返回 `state_mismatch`（退出 `3`，无 `partial_output_possible`），受保护文件与主库字节不变，SQLite 旁文件单独登记。 |
| WAL、锁竞态、离线检查点与断管 | 保持未 checkpoint 的真实写连接使未来版本/结构变更仅存在于已提交 `-wal` 中，P2 与触发账本的探针和业务入口均拒绝。持锁超时时 `check-compat` 返回 `{"status":"busy"}`（退出 `1`、空 stderr），P2 业务入口返回 `state_error`（不误报 `state_mismatch`）。锁等待期间变版使审批以 `state_mismatch` 拒绝且新增审批数为 0。删除绑定检查点后，`check-compat --state` 仍返回 `compatible`，已提交原键仍逐字节重放；损坏已存回执时业务入口以 `state_invalid`（退出 `3`）拒绝。断开 stdout 管道返回 `output_error`（退出 `4`）。 |
| 手册示例与基线校验 | PowerShell 下实跑 `docs/INTAKE.md` 的 `check-compat` 示例退出 `0`。补齐本记录与实施计划后，主会话复跑贡献指南文档检查（53 份根 Markdown、1,129 个本地链接、305 个片段，零跳过）、`CLAUDE.md` 导入检查及只读参考树 37 项指纹核对均通过。 |

## 验收范围与改动文件

- 运行时为新增 `src/rla/_intake_state_compat.py` 及修改 `src/rla/_intake_gateway.py`、`src/rla/_checkpoint_trigger.py`、`src/rla/_intake_cli.py`、`src/rla/_intake_recovery.py`。版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 回归用例位于 `tests/test_intake_gateway.py`、`tests/test_checkpoint_trigger.py`、`tests/test_intake_cli.py`、`tests/test_intake_recovery.py`、`tests/test_intake_e2e.py`。
- 文档为 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`README.md`、`docs/INTAKE.md`、`docs/adr/0011-recoverable-intake.md`、`docs/IMPLEMENTATION_PLAN.md` 和本记录。

本轮验证范围限于 Windows x64、CPython 3.14.10（SQLite 3.50.4）上的隔离合成 P2 工作区与检查点触发账本。14 项 Windows 符号链接测试跳过未登记为通过；跨 SQLite 版本升级后的指纹复核、自动数据迁移、长期账本保留、系统级常驻调度、真实 Zotero/Obsidian、同步、异地恢复、托管 CI、部署及参考树离线契约测试均列为 `Not run`。 [P5 实施计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)
