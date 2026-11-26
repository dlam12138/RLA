# P5 两周工作流观测与范围评估验收

dev17 增加离线只读子命令 `workflow-observation report` 与 `workflow-observation verify`，从明确选定的 14 天逐日 JSON 台账汇总人工耗时、修正次数和模型成本，按工作流给出纯整数门槛评估，并允许从同一输入逐字节重建和核验报告。命令仅输出至 stdout，不扫描目录、不打开 SQLite 数据库、不写入文件，也不触发批准或业务写入。 [观测手册](../WORKFLOW_OBSERVATION.md) · [命令接口](../../API.md) · [ADR-0015](../adr/0015-offline-workflow-observations.md)

## 实现与独立审查

本轮从 `0255e37` 开始。planner 在 CPython 3.14.10 上预先独立核算字节级合成真值样本（台账 3,670 字节 `0bba22f5db1f6b9827853c794e3636f0f7045dc409016fb6b482ce951a610f09`，报告 2,532 字节 `763ab53d7c69d264f9b6bbbcf17aea6f5b695c16df8fc5da1e5cac67d5c29de4`），冻结 v1 精确键集、四种数据状态（明确零值、已结算缺日、未结算日、已知行空值）、纯整数交叉乘法门槛、退出码与共享文件层稳定性扩展。本轮全部为纯标准库本地契约，无外部事实依赖，未调用 researcher。 [规划](lody://session/b4e50765-670d-48a6-ab01-a01520d423d3?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/0b3cba56-1b36-4ec8-90e0-55c671befce9?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/58642bce-8af5-4062-8fb4-27eaa76a2e66?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立验收](lody://session/d0a89d9e-4dcb-46e6-841f-6733d735bd82?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

独立 reviewer 对冻结的 17 个 v1 候选文件执行只读静态审查，核对精确键集、严格整数与成本配对、漏日/未知不补零、失败与超费不隐藏、纯整数门槛、候选原始字节比较、`_files.py` 对旧调用者的向后兼容性及合成/真实边界表述，未发现阻塞项并给出 **Approve**。 [v1 候选摘要](../../.tools/p5-obs-dev17/candidate-v1-sha256.json)

## 离线构建与根套件

独立 tester 于 2026-11-26 09:49:13–09:55:59（UTC+08:00）直接从 `E:\RLA` 执行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，退出 `0`。安装后的根套件发现并运行 **944 项**：**930 项通过、14 项跳过、0 项失败**（耗时 388.713 秒）。14 项跳过均为符号链接相关用例（10 项记录 `WinError 1314` 权限不足，4 项记录符号链接或目录符号链接不可用）。 [构建摘要](../../.tools/verify-p0-test-20261126T014913Z-38c5beb02475/summary.json) · [命令账本](../../.tools/verify-p0-test-20261126T014913Z-38c5beb02475/logs/commands.jsonl) · [根套件输出](../../.tools/verify-p0-test-20261126T014913Z-38c5beb02475/logs/unittest.stderr.txt) · [跳过明细](../../.tools/p5-obs-dev17/tester/official-root-test-summary.json)

最终 dev17 wheel 为 **232,944 字节**，SHA-256 为 `b38ec2f43a95c4a11013e98bb6e711e3338e768d3f331d6a731d58e981bf3fcf`。`direct_url.json` 哈希、解释器导入身份（`rla.__version__ == 0.0.0.dev17`）以及源码、wheel 与安装目录中的 **33 个模块**均逐字节核对一致。主会话已独立复核 17 个候选文件、构建摘要与 wheel 实际摘要。 [本机 wheel](../../.tools/verify-p0-test-20261126T014913Z-38c5beb02475/dist/rla-0.0.0.dev17-py3-none-any.whl)

## 独立黑盒、跨版与手册验收

tester 使用新装 dev17 `run_python`（从 `%TEMP%` 外部目录启动 CLI）以及本机留存并核验 METADATA/SHA-256 的 dev12–dev16 历史 wheel，于 2026-11-26 10:03:17–10:08:02（UTC+08:00）完成黑盒矩阵（**95/95 断言通过、0 失败，85 条外部 CLI 命令**）及 PowerShell 7.6.4 手册实跑。验收过程中测试器辅助脚本曾出现四次脚本自身解析/日志缺陷（CRLF、并发夹具、空 stderr 缓冲、`HashData` 重载），修正测试器脚本后全量重跑通过，期间未改动候选代码，过程记录均保存在本机 tester 目录。 [验收汇总](../../.tools/p5-obs-dev17/tester/acceptance-summary.json) · [聚合命令账本](../../.tools/p5-obs-dev17/tester/acceptance-commands.jsonl) · [最终复核](../../.tools/p5-obs-dev17/tester/final-postflight.json)

| 验收维度 | 实测结果 |
| --- | --- |
| 手算真值与字节核验 | 独立构造的合成台账为 3,670 字节（`0bba22f5…610f09`），`report` 输出 2,532 字节（`763ab53d…c29de4`）、退出 `0`、`within_limits`；`verify` 返回精确 7 字段 `matched` 回执（退出 `0`）。移除一个零日得到 `partial`（退出 `1`），保留已知小计、完整总计为 `null`。对候选加空格、BOM、CRLF、截断或附尾均返回 `candidate_mismatch`（退出 `3`、空 stdout）。 |
| dev12–dev16 跨版回归 | 五版各自建立 P2 合成库与 v1 检查点，dev17 `verify-checkpoint` 回执与原版本逐字节一致。dev14–dev16 已提交 `tick` 请求键在 dev17 重放字节与退出码一致（dev12/dev13 记 `N/A`）。dev16 与 dev17 的 `check-compat --root`/`--state` 七字段输出逐字节一致（dev12–dev15 记 `N/A`）。旧触发回执误作台账返回 `ledger_invalid`（退出 `3`）。旁置旧工件共 265 个文件在仅运行观测命令前后文件集合与 SHA-256 零变化。 |
| 文件边界、并发与中断 | 覆盖中文目录/文件名、UNC、相对路径、`CON.json`、ADS 数据流、大小写别名、重复参数、硬链接同文件别名（`usage_error/2`）与单硬链接违规台账（`ledger_unreadable/3`）。四进程外部 CLI 并发读取输出逐字节一致；外部断管返回 `output_error`（退出 `4`）；交付前终止后重跑得到相同基准字节。 |
| PowerShell 手册与基线检查 | PowerShell 7.6.4 下实跑手册完整流程通过，重复 `CreateNew` 排他保存保留原报告字节（SHA-256 `74e1440c…5bf464`）。补齐本记录与实施计划后，主会话复跑贡献指南文档检查（56 份根 Markdown、1,161 个本地链接、311 个片段，零跳过）、`CLAUDE.md` 导入检查及只读参考树 37 项指纹核对均通过。 |

## 验收范围与改动文件

- 新增运行时为 `src/rla/_workflow_observation.py` 与 `src/rla/_workflow_observation_cli.py`；修改 `src/rla/__main__.py`、`src/rla/_files.py`。版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 新增根测试为 `tests/test_workflow_observation.py` 和 `tests/test_workflow_observation_cli.py`。
- 新增文档为 `docs/WORKFLOW_OBSERVATION.md`、`docs/adr/0015-offline-workflow-observations.md` 和本记录；修改 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/adr/README.md` 和 `docs/IMPLEMENTATION_PLAN.md`。

本轮仅验证 Windows x64、CPython 3.14.10 上的合成日汇总台账、计算规则、只读边界与跨版无回归。**真实连续两周的使用观测与自动化范围结论尚未执行，登记为 `Not run`**；14 项符号链接跳过用例、跨 SQLite 版本复核、系统级常驻调度、真实 Zotero/Obsidian、跨机同步、真实模型调用与费用、Kopia/OSS 异地端点、托管 CI、部署及参考树离线契约测试均列为 `Not run`。 [P5 实施计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)
