# P5 有限窗口检查点调度验收

dev15 增加 `intake checkpoint-trigger due`。调用方保存有限 UTC 窗口和投递时刻，重启后继续同一控制目录。每次只核验一个当前时段，漏跑时段按即时状态报告。暂停时先交付当前失败回执，人工处理后沿用 `tick` 的显式重试。调度和单次触发共用一个账本及首次核验提交路径。 [调度手册](../INTAKE.md#有限窗口检查点调度) · [命令接口](../../API.md#p2-可恢复导入) · [ADR-0011](../adr/0011-recoverable-intake.md)

## 实现与审查

本轮从 `b533f4e` 开始。planner 核对原请求重放与最新尝试的差异，选择有限窗口投递。配置的 coder 与 tester 均遇到 WorkBuddy 配额错误，由两个独立 Lody Codex 会话分别执行实现与验收。coder 的首次开发检查使用系统 Python 3.13，在既有 CLI 的 `argparse` 参数上失败，切换到项目指定的 CPython 3.14.10 后通过定向测试。 [规划](lody://session/e6316c45-c0fc-42b0-a64e-c953bf159eea?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/63acc460-8a3f-4c1b-907d-65bf6cf3ceea?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/e325d068-d2d0-4194-a64e-71be44999e95?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

首轮审查指出两处回归覆盖缺口。coder 新增真实 SQLite 锁等待跨时段及旧时段回执损坏用例。主会话比对摘要，确认补验只改了测试。tester 从同一安装版运行最终触发器套件，发现 58 项，56 项通过，2 项因本机符号链接权限跳过，两项新增用例均通过。 [测试文件摘要](../../.tools/p5-due-dev15-cdc8337f/candidate-reviewed-tests-sha256.json) · [安装版补验元数据](../../.tools/p5-due-dev15-cdc8337f/tester/discover-meta.json) · [原始输出](../../.tools/p5-due-dev15-cdc8337f/tester/discover-stderr.txt)

## 离线构建与安装

主会话核对候选运行时和 `pyproject.toml` 的摘要，逐字节比对源码、构建快照、wheel 和安装目录的 30 个模块，并比对安装来源与解释器导入路径。实际安装的 wheel 为 222,643 字节，SHA-256 为 `e83a5e2b5bb2c78f5ba535e49992a4b106c2459c53a60ab122780bafca34eaa5`。 [本机 wheel](../../.tools/verify-p0-test-20261125T091940Z-770a2d8c9992/dist/rla-0.0.0.dev15-py3-none-any.whl) · [校验记录](../../.tools/p5-due-dev15-cdc8337f/wheel-identity.json)

tester 在 Windows x64 使用 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`。离线构建与测试于 17:19:40 至 17:27:43（UTC+08:00）完成，退出 `0`，九个子命令全部通过。根套件发现 868 项，854 项通过、14 项因本机符号链接权限跳过。两项审查后新增的回归在根套件启动后落盘，使用同一 wheel 单独补验通过。 [构建摘要](../../.tools/verify-p0-test-20261125T091940Z-770a2d8c9992/summary.json) · [命令账本](../../.tools/verify-p0-test-20261125T091940Z-770a2d8c9992/logs/commands.jsonl) · [根测试输出](../../.tools/verify-p0-test-20261125T091940Z-770a2d8c9992/logs/unittest.stderr.txt)

## 独立合成验收

- 同一时段四个实际 CLI 进程取得相同回执，账本只入账一次。持有写锁时得到 `busy`，释放后重送原投递取得已提交回执。失败、再次失败、修复后的第三次尝试依次入账，`due` 取得当前失败和最新成功，dev14 `tick` 仍可取回首次失败。首轮的一秒时段在子进程到达时已过期。第二轮起点前探针的模拟时钟落后于账本最新时刻，先命中 `clock_behind`。随后增加时段宽度并调整探针时钟，第三轮通过。 [命令与结果](../../.tools/p5-due-dev15-cdc8337f/tester/run3/result.json)
- 安装版时钟探针覆盖起点前、未来投递、时钟回拨、漏跑及窗口结束。这些即时状态均不读取检查点。手工 `tick` 穿插后，计划仍按原起点对齐。故意损坏旧时段回执后，`due` 返回 `state_invalid` 和退出码 `3`。 [时钟与并发记录](../../.tools/p5-due-dev15-cdc8337f/tester/run3/result.json) · [手工投递与损坏回执](../../.tools/p5-due-dev15-cdc8337f/tester/manual-result.json)
- 安装版在真实 SQLite 事务中注入提交前异常，账本仍为零行。注入提交后输出丢失得到 `output_error`、退出 `4` 和一条已提交记录。重送同一投递逐字节取回回执。 [故障注入记录](../../.tools/p5-due-dev15-cdc8337f/tester/fault-result.json)
- 主会话补做真实进程时序。第一时段核验后进程退出，空过两个时段，在第四时段由新进程重开。两次迟到投递均返回 `missed`，账本只有第一和第四时段的回执，重送第一时段仍逐字节匹配。另在安装版子进程进入检查点读取器并持有写锁时终止该进程，账本为零行，原投递重送后为一行。关闭另一实际 CLI 进程的 stdout 管道得到退出 `4`，已提交回执可按原投递取回。合成检查点摘要前后一致。 [实进程记录](../../.tools/p5-due-dev15-cdc8337f/process-4e3cce2c9c0a/summary.json) · [探针](../../.tools/p5-due-dev15-cdc8337f/process-probe.py)

## 手册实跑与跨版核对

主会话用 dev14 安装版新建合成检查点和控制目录。随后用 dev15 安装版在 PowerShell 7.6 执行手册原代码块，从 17:22:06 至 17:22:27（UTC+08:00）三次投递均返回 `verified`，间隔 10 秒，退出码为 `0`。账本版本为 `1`。dev14 对同一账本的三次单次触发各返回与账本逐字节一致的回执和原退出码。绑定与检查点的文件摘要一致。 [初始化证据](../../.tools/p5-due-guide-26421823e2584d708fd6936f68f8ba6d/setup.json) · [手册输出](../../.tools/p5-due-guide-26421823e2584d708fd6936f68f8ba6d/guide.stdout.txt) · [核对摘要](../../.tools/p5-due-guide-26421823e2584d708fd6936f68f8ba6d/guide-summary.json)

该样本每份回执为 718 字节。账本在空表和三条回执时均为 28,672 字节。长期保留期限需结合更多写入次数、实际增长和恢复窗口评估。 [账本](../../.tools/p5-due-guide-26421823e2584d708fd6936f68f8ba6d/trigger/trigger.sqlite3)

## 验收范围

本轮验证 Windows x64 下显式启动的本机进程、合成检查点和独立账本。时序探针使用无关联附件的小型检查点。符号链接跳过项、系统调度及长时间运行、账本保留、实际 Zotero 或 Vault、同步、异地恢复、托管 CI、部署和 Agent 指令自动加载均待各自验收。参考树仅核对文件集合和摘要。 [P5 实施计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)

## 改动文件

- 运行时为 `src/rla/_checkpoint_trigger.py`、`src/rla/_intake_cli.py`。开发版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 回归用例位于 `tests/test_checkpoint_trigger.py`。
- 文档为 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`README.md`、`docs/IMPLEMENTATION_PLAN.md`、`docs/INTAKE.md`、`docs/adr/0011-recoverable-intake.md` 和本记录。
