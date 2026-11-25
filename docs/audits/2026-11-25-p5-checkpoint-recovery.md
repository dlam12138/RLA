# P5 本机检查点核验与两代恢复验收

本轮在 Windows x64、CPython 3.14.10 上为 dev12 交付 `intake verify-checkpoint` 和两代备份恢复手册。核验读取显式选定的 RLA 合成检查点，按留存的清单摘要复查目录布局、书目快照、关系和附件字节。副本在不同可信本机目录中可得到同一回执。 [命令接口](../../API.md#p2-可恢复导入) · [恢复手册](../INTAKE.md#两代检查点核验与恢复) · [设计决定](../adr/0011-recoverable-intake.md)

## 离线安装与根套件

tester 于 2026-11-25 14:32:51–14:39:19（UTC+08:00）实际运行 `E:\RLA\.tools\cpython-3.14.10\python.exe -I -B E:\RLA\scripts\verify_p0_test.py`。九个子命令全部退出 `0`，包括哈希锁离线安装、构建、安装来源核验和根套件。根套件共 797 项，785 项通过，12 项因本机符号链接权限跳过。新增的六项核验命令及检查点回归用例全部通过。 [构建摘要](../../.tools/verify-p0-test-20261125T063251Z-e786d7c8f04f/summary.json) · [命令记录](../../.tools/verify-p0-test-20261125T063251Z-e786d7c8f04f/logs/commands.jsonl) · [测试原始输出](../../.tools/verify-p0-test-20261125T063251Z-e786d7c8f04f/logs/unittest.stderr.txt)

实际安装的 dev12 wheel 为 209,838 字节，SHA-256 为 `92c5f21d913f11030fc91cbe4c54d6441c04e827ecba36c6f85f19c1dee21f2f`。主会话核实运行解释器的 `rla` 导入位置，逐一比对 29 个模块在工作区、wheel 和安装目录中的字节。coder 的早期源码全量运行报告一次 HTTP 连接中断，管道截断了用例名，相关两个模块单独复跑通过。交付以 tester 上述安装后结果为准。 [本机 wheel](../../.tools/verify-p0-test-20261125T063251Z-e786d7c8f04f/dist/rla-0.0.0.dev12-py3-none-any.whl) · [coder 记录](lody://session/2a233024-accf-4450-8800-c82442c8a363?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

## 两代合成检查点

独立演练用 dev11 依次生成两代 v1 检查点。第一代包含一条书目的修订 2 和一份 PDF，第二代包含修订 3、同一 PDF 和新关联的 SI。演练用另一个安装环境中的 dev12 核验并恢复。恢复时旧合成库和 Inbox 的原路径不可用。 [第一代真值](../../.tools/p5-checkpoint-tester-20261125T063228Z-b82d8eb6/artifacts/summary-gen1.json) · [第二代真值](../../.tools/p5-checkpoint-tester-20261125T063228Z-b82d8eb6/artifacts/summary-gen2.json) · [tester 证据索引](../../.tools/p5-checkpoint-tester-20261125T063228Z-b82d8eb6/INDEX.md)

| 验收项 | 实测结果 |
| --- | --- |
| 原位置与副本核验 | 两代各自返回 `verified` 并退出 `0`。同一代在两处的回执逐字节相同。 |
| 摘要误用与损坏 | 以第二代摘要核验第一代返回 `checkpoint_changed`。只改动第二代副本的 SI 字节后，该副本返回 `checkpoint_invalid`。两项均退出 `3`，stdout 为空。 |
| 核验副作用 | 核验前后的两代检查点、核验副本以及暂存的合成源库路径与指纹记录分别一致。恢复根由后续独立的恢复预览创建。 |
| 选择旧代恢复 | 用本次恢复计划摘要模拟批准后，重建一条书目的修订 2、一个 PDF 关系和一个附件包。包中导入件、备份件和恢复件的 SHA-256 均匹配。第二代独有的 SI 和修订 3 留在第二代。 |
| 暂停及重放 | `status` 确认队列暂停。以同一恢复计划摘要再执行，回执为 `replayed: true`，快照和附件回读仍匹配。 |

主会话复算 88 条完成命令的 176 份原始输出字节数和 SHA-256，核对退出码、诊断、核验前后指纹、活动修订及 PDF 三份副本。演练中的路径展开、控制台编码和文件列表比对问题经调整后重跑，原始账本保留失败及重跑记录。 [独立命令记录](../../.tools/p5-checkpoint-tester-20261125T063228Z-b82d8eb6/logs/commands.jsonl) · [恢复原始回执](../../.tools/p5-checkpoint-tester-20261125T063228Z-b82d8eb6/logs/063655-restore-gen1-apply.stdout.txt) · [恢复后状态](../../.tools/p5-checkpoint-tester-20261125T063228Z-b82d8eb6/logs/063659-restored-status.stdout.txt)

## 独立审查与修正

reviewer 核对了只读调用链、固定诊断、回执与 v1 兼容，要求手册明确恢复批准的停顿及逐项回读的入口。coder 将预览与执行分为独立代码块，并用选定检查点的快照摘要、实际活动修订、记录关系和物理文件核验恢复结果。coder 使用独立演练已保留的第一代文件、预览及回执执行回读片段，退出 `0`。 [审查记录](lody://session/aa0a8fa6-c4e1-4dd3-a3b4-1fa9a714c9a9?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [修正记录](lody://session/2a233024-accf-4450-8800-c82442c8a363?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

## 改动文件与适用范围

- 命令和校验实现位于 `src/rla/_intake_cli.py`、`src/rla/_intake_recovery.py`，开发版本同步于 `pyproject.toml` 和 `src/rla/__init__.py`。
- 回归用例及版本断言位于 `tests/test_intake_cli.py`、`tests/test_intake_recovery.py` 和 `tests/test_audit.py`。
- 文档改动为 `API.md`、`ARCHITECTURE.md`、`README.md`、`CHANGELOG.md`、`docs/INTAKE.md`、`docs/IMPLEMENTATION_PLAN.md`、`docs/adr/0011-recoverable-intake.md` 和本记录。

演练使用本机合成库和自建备份副本。恢复范围包括 RLA 管理的书目修订、候选、关系与关联附件。未关联 Inbox 文件、手写笔记和旧执行权限仍由其原持有者保管。真实人工批准交互、真实文库、正式 Vault、调度、同步、异地备份、部署、托管 CI 和参考树离线契约测试均为 `Not run`。正式备份的端点、权限、保留期和恢复验收依选定目标确定。 [P5 计划](../IMPLEMENTATION_PLAN.md#p5-持续运行与异地恢复)
