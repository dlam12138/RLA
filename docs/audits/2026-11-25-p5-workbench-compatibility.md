# P5 工作台启动兼容性验收

本轮交付 dev13 的 P1 工作台状态库启动检查。dev12 在重开时先执行建表和补列，再对账。dev13 在重启对账、刷新来源和绑定回环端口前，核对已有状态库的身份、版本和必需表列。有效版本为文本 `1`，身份须与工作区标记相符。状态库缺失、结构或版本不兼容、身份不符时，本次启动以 `workspace_error` 和退出码 `1` 结束。已有 v1 库的 `idempotency` 表若缺少兼容列，在通过检查后用一个事务补齐 `owner`、`task_id` 和 `attempt_id`。 [操作指南](../WORKBENCH.md#启动兼容性) · [命令接口](../../API.md#p1-隔离文献工作台)

## 状态库读取

初次核对使用 SQLite 的普通只读连接，读取包含已提交 WAL 内容的有效状态。主会话在 Windows x64 的 CPython 3.14.10 与 SQLite 3.50.4 上使用新建临时库对照。普通只读连接读到 WAL 中尚未并入主库的版本值 `999`，使用 `immutable=1` 的对照读到主库旧值 `1`。在一个已关闭的 WAL 库上，普通只读连接创建并保留了 `-wal` 和 `-shm`，主库摘要一致。现场保全时把主库与 SQLite 旁文件一同保存。 [SQLite WAL 只读条件](https://www.sqlite.org/wal.html#read_only_databases) · [Python SQLite URI](https://docs.python.org/3.14/library/sqlite3.html#how-to-work-with-sqlite-uris)

## 审查与修正

独立审查发现，首个候选仅检查身份和版本，可能为空缺的 v1 任务表重建空表，也可能在对账时因缺列输出异常堆栈。身份不符的回归场景也需要独立于缺版本场景验证。coder 增加必需表列检查和固定启动异常映射，把建表留在初始化入口，并修正结构与身份回归。独立复审确认三项问题已关闭。首个候选的全量套件在运行中停止，已完成的针对性结果保存在本机，交付证据采用修订后的候选。 [独立审查与复审](lody://session/1e25f25c-7f78-41e1-8acd-86411dfd7327?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [首个候选记录](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/acceptance/SUPERSEDED.md)

## 离线构建与根套件

tester 于 2026-11-25 15:18:21–15:25:03（UTC+08:00）从正式根执行 `E:\RLA\.tools\cpython-3.14.10\python.exe -I -B E:\RLA\scripts\verify_p0_test.py`，退出 `0`。九个子命令全部通过。安装后的根套件发现 811 项，799 项通过，12 项因本机符号链接不可用跳过。 [构建摘要](../../.tools/verify-p0-test-20261125T071821Z-26b8fa9ea66b/summary.json) · [命令记录](../../.tools/verify-p0-test-20261125T071821Z-26b8fa9ea66b/logs/commands.jsonl) · [测试原始输出](../../.tools/verify-p0-test-20261125T071821Z-26b8fa9ea66b/logs/unittest.stderr.txt)

本次 dev13 wheel 为 210,819 字节，SHA-256 为 `d7e49ff9919ee7a5012f21c9c4f00bd344e205cd4fa8130dc2dce90d37fc4bcf`。主会话逐一比对工作区、wheel 与安装目录中的 29 个模块。根套件启动后新增了一项 CLI 缺表缺列测试，主会话用同一个已安装 wheel 单独运行 `test_workbench_http.py` 的两项 `StartupCompatibilityTests`，两项通过，包含新增用例和一项已在根套件通过的用例。 [本机 wheel](../../.tools/verify-p0-test-20261125T071821Z-26b8fa9ea66b/dist/rla-0.0.0.dev13-py3-none-any.whl) · [CLI 补验命令](../../.tools/p5-dev13-primary-qgd6g0_u/startup.json) · [CLI 补验原始输出](../../.tools/p5-dev13-primary-qgd6g0_u/startup.stderr.txt)

## 跨版启动验收

tester 用已安装的 dev12 建立合成 v1 工作区，记录一项阅读确认、一项等待审批的发布任务及各自的原请求回执。2026-11-25 15:20:11–15:20:57（UTC+08:00）用 dev13 从公开 CLI 验收九个独立副本，110 项断言全部通过，退出 `0`。 [dev12 基线](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/baseline/evidence/facts.json) · [验收状态](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/acceptance/final-matrix-20261125T0724Z/status.txt) · [独立证据](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/acceptance/final-matrix-20261125T0724Z/run-summary.json)

| 场景 | 实测结果 |
| --- | --- |
| 正常 v1 和缺兼容列的 v1 | 通过实际回环接口读回原阅读确认、任务和回执。两份副本的两条原键回执均与 dev12 逐字节相同，任务和阅读记录各一项。旧列副本补齐 `owner`。 |
| 未知版本、缺版本、身份不符、缺主库、v1 缺表或缺列 | 六组均以 `workspace_error` 退出 `1`，stdout 为空。原应用文件和现有主库字节对账一致，缺主库副本的文件集合一致。五个有主库的副本各新增两份 SQLite 旁文件。 |
| 未来版本留在已提交 WAL | 独立对照读取仅主库时得到 `1`，结合 WAL 得到 `999`。dev13 以 `workspace_error` 退出 `1`，stdout 为空。主库、原 WAL 日志和应用文件的字节对账一致，新增一份 SHM 索引。 |

主会话核对七组负控的 stdout、stderr、退出码及文件账本，并逐字节比对两组正控与 dev12 的四份原键回执。定向 CLI 测试同时核对拒绝发生在调用对账、刷新及创建监听服务之前。 [验收命令账本](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/logs/commands.jsonl) · [WAL 组原始回执](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/acceptance/final-matrix-20261125T0724Z/wal-committed-version-999/serve.json) · [WAL 组文件差异](../../.tools/verify-dev13-p5-20261125T070546Z-a953b869/acceptance/final-matrix-20261125T0724Z/wal-committed-version-999/static-diff.json)

## 改动文件与适用范围

- 状态库启动检查位于 `src/rla/_workbench_state.py`。回归用例位于 `tests/test_workbench_state.py` 和 `tests/test_workbench_http.py`。
- 开发版本和断言同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 文档改动为 `API.md`、`ARCHITECTURE.md`、`README.md`、`CHANGELOG.md`、`docs/WORKBENCH.md`、`docs/adr/0010-isolated-workbench.md`、`docs/IMPLEMENTATION_PLAN.md` 和本记录。

贡献指南的文档检查通过，覆盖 50 份 Markdown、1,049 个本地链接和 279 个标题片段，零跳过。`CLAUDE.md` 导入检查及只读参考树 37 项指纹核对通过。

证据范围为 Windows x64 上的本机合成工作区与回环服务。启动检查覆盖版本、身份和必需表列。全库数据校验、真实 Vault 和 Obsidian 插件操作、持久调度、同步、异地备份、部署、托管 CI 以及参考树离线契约测试列为 `Not run`。 [P5 计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)
