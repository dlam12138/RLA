# P5 检查点单次核验触发验收

dev14 增加 `intake checkpoint-trigger init|tick`。调用者选择一份本机合成检查点、预期清单摘要和独立控制目录，再为每次调用给出明确的 UTC 整秒时刻。到期的新时刻实读检查点。已提交的请求可按原字节和原退出码取回历史回执。核验失败会暂停该触发器，重试引用最新失败回执的摘要。 [用法](../INTAKE.md#单次检查点触发与重试) · [命令接口](../../API.md#p2-可恢复导入)

## 实现与审查

触发器在一个 SQLite 写事务内处理一次请求。按请求键读取已有回执，按最新已提交的尝试判断暂停。锁等待有上限，提交前中止可重送，提交后依照同一键取回回执。失败和重试状态留在独立控制目录。检查点核验沿用 `verify-checkpoint`，恢复库的队列由既有独立入口管理。 [设计决定](../adr/0011-recoverable-intake.md)

首轮 reviewer 指出三处缺口，涉及控制目录重开时的路径、损坏失败回执的固定诊断及事务启动错误的分类。coder 加入排他创建的 `binding.json`。重开先核对控制目录、保留标记和绑定文件，再打开既有 SQLite 主库并核对绑定摘要。损坏回执与账本写入失败有对应的回归。 [审查记录](lody://session/4763a154-5a67-4055-883a-1bba2a8032f7?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现记录](lody://session/2118afac-02a0-4b95-bd92-b2f3b1fe4a5b?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

## 离线构建与安装

tester 从正式根运行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，使用 Windows x64、CPython 3.14.10 和本机哈希锁定的构建依赖。实际安装的 dev14 wheel 为 221,666 字节，SHA-256 为 `cbd3419e4a39219a7664f7fcc5041b166c26f0fc6b9207d0c8bd2236a7d470d8`。主会话复算六个冻结的源码、测试和版本文件摘要，逐字节比对源码、构建快照、wheel 和安装目录中的 30 个模块，并核对解释器导入路径和安装来源记录。 [本机 wheel](../../.tools/verify-p0-test-20261125T082246Z-8da0bd457e6b/dist/rla-0.0.0.dev14-py3-none-any.whl) · [命令账本](../../.tools/verify-p0-test-20261125T082246Z-8da0bd457e6b/logs/commands.jsonl)

离线入口于 2026-11-25 16:22:46–16:29:27（UTC+08:00）执行，退出 `0`，九个子命令全部通过。安装后的根套件发现 862 项，848 项通过，14 项因本机符号链接权限跳过。 [构建摘要](../../.tools/verify-p0-test-20261125T082246Z-8da0bd457e6b/summary.json) · [测试原始输出](../../.tools/verify-p0-test-20261125T082246Z-8da0bd457e6b/logs/unittest.stderr.txt)

## 独立合成验收

tester 用同一已安装 wheel 在独立合成目录执行 14 组验收，首轮与定向补验完成于 16:29:53–16:35:55（UTC+08:00），各组最终均通过。主会话逐组对照原始记录与 wheel 摘要，并复核关键退出码、回执字节和账本计数。 [最终汇总](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/artifacts/final-summary.json) · [首轮记录](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/artifacts/order-run.first-round.json)

- 同一时刻并发启动三个 CLI 进程，输出字节一致且账本只增加一次尝试。另测两个不同时刻并发、未到期与过期判定，以及检查点变更后暂停、失败重试与修复后恢复。 [并发记录](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083013811157Z-O08/order.json) · [暂停与重试](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083003923859Z-O05/order.json)
- 提交前分别在实际 CLI 持有账本写锁时和验收驱动在已安装核验函数入口挂起时终止进程。两个正控都在重发前查到零条尝试，重发后查到一条。关闭 stdout 的演练在提交后得到退出 `4` 和 `output_error`，同键重发取回已存回执。 [提交前进程终止](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083015864560Z-O10/blackbox-probe.json) · [挂起探针](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083016562503Z-O11/hybrid-probe.json) · [关闭输出](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083015110457Z-O09/order.json)
- 11 个异常账本或文件案例和 5 个保留路径或控制目录复制案例均以退出 `3`、空 stdout 和固定诊断拒绝。输出审计检查 185 条捕获及 28 组已提交回执的重放，账本审计检查 15 个有效控制目录内的 27 条尝试，均通过。 [账本负例](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083536804842Z-O07/ledger-cases.json) · [路径负例](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083512908694Z-O12/reserved-location-cases.json) · [输出审计](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083542663958Z-O13/output-audit.json) · [账本审计](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/orders/20261125T083555197580Z-O14/ledger-audit.json)

首轮有三组因验收脚本问题未通过。复制已绑定路径的账本会提前触发路径拒绝，一个路径快照调用不存在，输出审计也误纳入驱动自身输出和未入账的即时状态。随后在各测试路径独立初始化，修正快照调用，仅用已提交回执核对重放。补验时又从有效账本汇总排除了有意篡改的旧轮样本。补验沿用原 wheel，保留每次运行的记录。 [各轮结果](../../.tools/p5-checkpoint-trigger-tester-20261125T075301Z-3144c88a/artifacts/final-summary.json)

## 手册复跑

PowerShell 7.6.4 首轮演练将回执的 UTC 时刻解析为日期对象，传回 CLI 时退出 `2`。coder 修正解析示例，保留原字符串。主会话将初始化、每次触发、查看失败回执与修复后重试分开，逐段执行手册最终的四个代码块。在同一控制目录先核验成功，再对新建合成检查点副本中的 SI 注入损坏，收到 `checkpoint_invalid`。还原副本并核对 SI 的 SHA-256 后，重试返回同一失败时刻第 2 次尝试的 `verified` 回执，退出 `0`。 [解析修正后的实跑](../../.tools/p5-checkpoint-trigger-guide-9a0cc782bae2/guide-summary.json) · [最终手册实跑](../../.tools/p5-checkpoint-trigger-guide-final-6f795a8bc69d/guide-summary.json)

## 验收范围

本轮验收使用隔离的本机合成检查点和触发账本。独立运行中的符号链接案例因当前 Windows 权限跳过。正式调度、长期账本保留、真实 Zotero 或 Vault、同步、异地恢复、托管 CI 和部署均待相应目标验收。 [P5 实施计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)

## 改动文件

- 运行时为 `src/rla/_checkpoint_trigger.py`、`src/rla/_intake_cli.py`。开发版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 回归用例位于 `tests/test_checkpoint_trigger.py`。
- 文档为 `API.md`、`ARCHITECTURE.md`、`README.md`、`CHANGELOG.md`、`docs/INTAKE.md`、`docs/adr/0011-recoverable-intake.md`、`docs/IMPLEMENTATION_PLAN.md` 和本记录。
