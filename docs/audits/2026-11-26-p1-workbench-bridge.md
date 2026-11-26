# P1 受限本地桥接与隔离智能体闭环验收

dev20 为隔离文献工作台增加受限本机桥接入口 `python -m rla workbench drive-once`、封闭 JSON-RPC 2.0 stdio 执行器 `synthetic-stdio-v1`、服务端双模式 `/result`（保留既有 4 字段人工提交并新增由服务重建与排他落盘的 `bridge-success-v1` / `bridge-failure-v1`）以及 Obsidian 薄界面 `0.2.0`。自动审计任务在冻结计划中显式绑定 `executor`、`result_policy="create-exclusive-v1"` 与期望 `artifact_sha256`，经人工预览、批准并启动后，桥接器仅能接手该次获准尝试；worker 在脱敏环境与 Windows 单进程关闭即终止 Job 中仅接收选定单篇论文数据并返回摘要，所有文件落盘仍集中在服务端 `BEGIN IMMEDIATE` 写事务内完成，不改变 P1 SQLite v1 六表结构。 [工作台用法](../WORKBENCH.md) · [命令接口](../../API.md#p1-隔离文献工作台) · [ADR-0018](../adr/0018-restricted-workbench-bridge.md)

## 实现、多轮独立审查与根因修复

本轮从 `02511aa`（`0.0.0.dev19`）开始。planner 独立核对 P1 服务与插件状态机，指出既有 `/handoff` 在取消后仍可返回旧交接以及人工 `_reject_result()` 写事务未复查终态两项隐患，并在 CPython 3.14.10 / SQLite 3.50.4 上两次核算 4 项固定字节真值（快照版本 `b23e720d…5278` 下 `p01`/`p05`/`p21` 26,815 字节冻结输入与 1,333 / 1,263 / 974 字节产物摘要及 `p01` 自动计划摘要）。本轮全部为 RLA 本机受限 JSON-RPC 子集契约，未调用 researcher。 [规划](lody://session/4d694e7c-cf88-47ba-93ce-4f3a590afab0?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/d4ec906a-d05b-4ebb-8e80-09336909d442?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/b6a9a8d6-7cda-4681-bcbd-d156a3f0f4d5?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立验收](lody://session/8083b294-e01e-4bfb-a131-328accc8efb8?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

- **v1 → v2 审查修复**：首轮独立 reviewer 指出部分 worker 响应 ID/绑定/摘要校验失败未进入受绑定 `bridge-failure-v1` 终态提交，且缺少针对真实 `_run_worker()` 的 Windows 进程强杀/管道超限/环境脱敏测试与丢回执幂等恢复测试。coder 修复并补齐回归后，v2 获 reviewer 静态 **Approve**。
- **v2 独立验收拦截与 v3 → v4 根因修复**：首轮独立 tester 在官方全量根套件中发现 `test_workbench_http.IdempotencyWindowTests.test_lost_response_create_replays_one_task` 并发轮询 `GET /v1/tasks` 偶发 HTTP 500，同时在黑盒中观察到已取消任务调用 `drive-once` 返回 `invalid_state` 而非 `task_cancelled`。主会话稳定复现并定位根因：`_workbench_state._validate_state_files()` 在并发关闭 SQLite WAL 连接删除 `-wal`/`-shm` 旁文件时存在 `lexists -> lstat`（以及 Windows 删除态 `winerror in {5,32}` 与 `st_nlink==0`）瞬态竞态。coder 改为直接 `lstat` 并对指定 Windows SQLite 旁文件瞬态在 40ms 预算内有界复查（持续不可读、非普通文件、重解析点或多硬链接仍拒绝），并在 `/handoff` 拒绝后先按任务自身可用绑定字段与状态执行只读诊断（正确透传 `task_cancelled`、`attempt_mismatch`、`artifact_conflict`、`artifact_unverified`）。独立 reviewer 对冻结的 v4 23 文件候选给出 **Approve**。 [v4 候选摘要](../../.tools/p1-bridge-dev20/candidate-v4-sha256.json)

## 离线构建、全量根套件与插件测试

独立 tester 于 2026-11-26 基于 v4 冻结清单直接从 `E:\RLA` 执行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，退出 `0`（根套件用时 486.121 秒）。安装后的根套件发现并运行 **1,043 项**：**1,028 项通过、15 项跳过、0 项失败、0 项错误**（含既有合成回环 HTTP 测试）。15 项跳过均为符号链接相关用例，逐项原文原因核对为：11 项记录 `WinError 1314` 权限不足，其余 4 项分别记录 `symbolic links unavailable`（2 项）、`directory symbolic links are not available`（1 项）和 `symbolic links are not available`（1 项）。对本次安装的 v4 wheel 额外连续重复运行 5 次 `test_lost_response_create_replays_one_task`，**5/5 全部通过**。 [构建摘要](../../.tools/verify-p0-test-20261126T112700Z-a4db57ccdc70/summary.json) · [命令账本](../../.tools/verify-p0-test-20261126T112700Z-a4db57ccdc70/logs/commands.jsonl) · [v4 总验收摘要](../../.tools/p1-bridge-dev20/tester-v4/summary.json)

最终 dev20 wheel 为 **267,907 字节**，SHA-256 为 `26deadf804346991196a90d31c129829a1e2fc4712433503e042adf627211360`。`direct_url.json` 哈希、解释器导入来源（`venv-run\Lib\site-packages\rla\__init__.py`）以及源码、wheel 与安装目录中的 **38 个 Python 模块**均逐字节核对一致。主会话已独立重算 wheel 字节数与 SHA-256。Node 插件检查 `node --check obsidian/rla-workbench/main.js` 退出 `0`，`node --test tests/obsidian/workbench.test.cjs` **66/66 全部通过**。 [本机 wheel](../../.tools/verify-p0-test-20261126T112700Z-a4db57ccdc70/dist/rla-0.0.0.dev20-py3-none-any.whl)

## 独立黑盒、P5 联合就绪与八版跨版验收

| 验收维度 | 实测结果 |
| --- | --- |
| 固定真值与真实回环/stdio 闭环 | 使用新装 dev20 `run_python` 从仓库外临时工作目录执行 **12 项黑盒检查、17 条真实子进程命令**全部通过。独立命中 4 项固定字节真值（`p01` 1,333 字节 `e0f9bd08…5b48` 与 `plan_sha256` `d28f6f84…ccc8`、`p05` 1,263 字节 `d58a1606…b71f`、`p21` 974 字节 `56f8a5c9…44eb6`）。以独立进程启动 `workbench serve --port 0`，客户端创建、预览、批准并运行后由另一进程执行 `drive-once`，落盘产物字节、11 键规范回执、任务事件与效果逐项匹配；手写笔记、附件、阅读确认与活动批次前后指纹不变。 |
| 隔离、取消、过期、重启与断管 | 验证自动计划拒绝人工 4 字段提交（`409 result_mode_mismatch`）、既有人工 4 字段流程继续通过、桥接结果键原始 HTTP 重放字节一致、已取消自动任务返回 `task_cancelled`（退出 `1`）、过期租约重启对账记为 `needs_review`（`lease_expired`）以及真实子进程 stdout 断管返回 `output_error`（退出 `4`）。服务进程退出与端口关闭均已实测核对。 |
| P5 `recovery-readiness` 联合就绪 | 基于已执行过 `drive-once` 的合成 P1 工作台建立绑定合成 P2 与独立检查点，实跑 `recovery-readiness report`（`ready/0`, `shared_recovery_point=false`）与 `verify`（`matched/0`, `report_status=ready`），P1 主库字节不变；既有 dev19 固定报告（2,224 字节）与回执（240 字节）及 P5 `required_schema_sha256`（`bbb92617…26a5`）零漂移。 |
| dev12–dev19 八版跨版回归 | **8/8 历史版本、246 条命令**全部通过。八份历史 wheel 均核对 SHA-256 与元数据后在独立临时 venv 离线安装，覆盖 dev12 检查点五字段回执、dev13 旧列兼容与 WAL 未来版本拒绝、dev14 `tick`、dev15 `due`、dev16 两类七字段 `check-compat`、dev17 `workflow-observation`、dev18 `checkpoint-retention` 与 dev19 `recovery-readiness` 报告/回执，dev20 与各历史版本输出保持逐字节一致。 |
| 文档与基线检查 | 补齐本记录与实施计划后，主会话复跑贡献指南文档检查（64 份根 Markdown、1,263 个本地链接、335 个片段，零跳过）、`CLAUDE.md` 导入检查、只读参考树 37 项指纹核对及 `git diff --check` 均通过。 |

## 验收范围与改动文件

- 新增运行时为 `src/rla/_workbench_bridge.py` 与 `src/rla/_workbench_worker.py`；修改 `src/rla/_workbench_state.py`、`src/rla/_workbench_http.py`。插件与版本同步于 `obsidian/rla-workbench/main.js`、`obsidian/rla-workbench/manifest.json`（`0.2.0`）、`tests/obsidian/workbench.test.cjs`、`pyproject.toml`、`src/rla/__init__.py`、`tests/test_audit.py`。
- 新增根测试为 `tests/test_workbench_bridge.py` 与 `tests/test_workbench_bridge_e2e.py`；修改 `tests/test_workbench_state.py`、`tests/test_workbench_http.py`。
- 新增文档为 `docs/adr/0018-restricted-workbench-bridge.md` 和本记录；修改 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/WORKBENCH.md`、`docs/adr/0010-isolated-workbench.md`、`docs/adr/README.md`、`docs/IMPLEMENTATION_PLAN.md`。

本轮仅验证 Windows x64、CPython 3.14.10 / SQLite 3.50.4 上随 wheel 交付的封闭内置执行器 `synthetic-stdio-v1` 与合成回环服务联调。该边界不构成面向任意第三方 ACP 可执行文件的操作系统级文件系统/网络沙箱；15 项符号链接跳过用例、Obsidian 桌面 UI 手动点击交互、正式个人 Vault 发布、实际同步提供方、第三方 ACP 客户端/代理运行时、真实 Zotero/外网/托管 CI 及参考树离线契约测试均列为 `Not run`。 [P1 实施计划](../IMPLEMENTATION_PLAN.md#p1-本地服务与可视化文献工作台)
