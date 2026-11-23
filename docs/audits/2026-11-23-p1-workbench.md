# P1 隔离文献工作台验收

日期为 2026-11-23，基线为 `ac8f12164ea813e45f8711578d7c36f6cb34c76e` 的 P0 dev5。P1 首轮交付 dev6 开发 wheel 与 Obsidian 插件 0.1.0。对象为 RLA 创建的隔离合成工作区，包含 24 篇唯一论文、3 个各有 9 个成员的交叉分类、12 份手写笔记和 30 份 PDF 附件。 [实施计划](../IMPLEMENTATION_PLAN.md#p1-本地服务与可视化文献工作台) · [工作台用法](../WORKBENCH.md)

## 交付范围

- CLI 和服务提供独立工作区初始化、IPv4 回环认证、基于 CSL 投影的来源快照、阅读确认和持久任务。插件用同一工作区标记核对连接，支持分类、Paper 和附件导航、任务预览及明确的用户动作。 [命令行接口](../../API.md#p1-隔离文献工作台) · [架构](../../ARCHITECTURE.md#p1-隔离文献工作台)
- 发布只在合成 Vault 的 `Generated/` 中排他创建新批次。服务分别核验计划摘要、批准、来源和活动批次版本及租约。首批核对空基线，后续批次备份并独立恢复此前活动批次的 28 个生成页和清单。读回验证后登记活动版本。 [ADR-0010](../adr/0010-isolated-workbench.md)
- 人工审计使用冻结输入、任务与尝试标识和实际产物摘要。独立读取并验证本地产物内容之后才记录成功。该路径覆盖缺件和部分结果。 [人工交接与接口](../WORKBENCH.md#审批发布与人工交接)

## 改动文件

- Python 入口与开发版本为 `pyproject.toml`、`src/rla/__init__.py` 和 `src/rla/__main__.py`。目录、回环接口、任务和发布实现在 `src/rla/_workbench_catalog.py`、`src/rla/_workbench_http.py`、`src/rla/_workbench_state.py` 和 `src/rla/_workbench_publish.py`。
- Obsidian 插件工件为 `obsidian/rla-workbench/main.js`、`manifest.json` 和 `styles.css`。测试涉及 `tests/test_audit.py`、`tests/test_workbench_catalog.py`、`tests/test_workbench_http.py`、`tests/test_workbench_state.py`、`tests/test_workbench_publish.py` 和 `tests/obsidian/workbench.test.cjs`。
- 文档涉及 `README.md`、`AGENTS.md`、`API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`docs/IMPLEMENTATION_PLAN.md`、`docs/P0_PLAN.md`、`docs/PROJECT_SPEC.md`、`docs/WORKBENCH.md`、`docs/adr/README.md`、`docs/adr/0010-isolated-workbench.md` 和本验收报告。

## 验证结果

| 检查 | 状态与证据 |
| --- | --- |
| Windows x64 离线构建与安装 | CPython 3.14.10 按锁定的本地 wheelhouse 构建和安装两次，全部阶段退出 `0`。两次均执行 555 项，543 项通过，12 项因本机缺少符号链接创建权限而跳过。安装的 17 个模块与根源码逐字节相符。 [工程环境与构建](../../CONTRIBUTING.md#工程环境与构建) · [独立运行摘要](../../.tools/verify-p0-test-20261123T133058Z-316c328b6ce6/summary.json) · [命令日志](../../.tools/verify-p0-test-20261123T133058Z-316c328b6ce6/logs/commands.jsonl) · [unittest 原始输出](../../.tools/verify-p0-test-20261123T133058Z-316c328b6ce6/logs/unittest.stderr.txt) |
| 插件单元测试 | Windows Node v24.15.0 执行 `node --check obsidian/rla-workbench/main.js` 和 `node --test tests/obsidian/workbench.test.cjs`，均退出 `0`，64 项通过，0 跳过。 [本机测试输出](../../.tools/p1-node-final-20261123.log) |
| 独立 HTTP 与文件核对 | Windows x64 CPython 3.14.10 的候选迭代共通过 778 项。读取、认证和快照断连 74/74，审批、逐文件读回、前批恢复和取消 218/218，人工交接和产物核验 107/107，双实例执行与重试 152/152，丢失回执及中止后的重启对账 165/165，同键竞态与执行中探测 62/62。 [本机原始记录](../../.tools/p1-tester-windows-20261123T125134Z/evidence/) |
| Obsidian 桌面隔离验收 | Obsidian 1.15.1 Linux x64 经 WSL2 Ubuntu 24.04、Bubblewrap 和 Xvfb 运行，服务使用 Ubuntu CPython 3.12.3。工作台 38 项和环境隔离 14 项均通过，进程退出 `0`。17 个 Python 模块和 3 个插件工件的 SHA-256 与根目录匹配。 [桌面记录](../../.tools/p1-obsidian-isolated-20261123/runs/app-LLClurmEyTyF/work/evidence/app/workbench.json) · [隔离记录](../../.tools/p1-obsidian-isolated-20261123/runs/app-LLClurmEyTyF/work/evidence/app/net-probe.json) · [输入指纹](../../.tools/p1-obsidian-isolated-20261123/runs/app-LLClurmEyTyF/work/evidence/source-and-plugin.sha256) |
| P1 符号链接补测 | WSL2 Ubuntu 24.04、CPython 3.12.3 运行四项工作台符号链接用例，全部通过。Windows 跳过状态仍以安装轮记录为准。 [本机补测输出](../../.tools/p1-linux-workbench-symlinks-20261123.log) |
| 文档与参考树 | 33 份根 Markdown 的 676 个本地链接和 176 个标题片段通过。Claude 单一导入、37 项参考基线及暂存差异空白检查均通过。 [文档验证](../../CONTRIBUTING.md#文档验证) |

独立验收 wheel 为 `rla-0.0.0.dev6-py3-none-any.whl`，SHA-256 为 `188223290c6b2939fde8e7ce04ba581d2ad8e60fa44bcfbf4bc71db3ddd122aa`。另一轮离线构建的 ZIP 条目时间戳不同，模块内容一致。 [本机 wheel](../../.tools/verify-p0-test-20261123T133058Z-316c328b6ce6/dist/rla-0.0.0.dev6-py3-none-any.whl) · [两轮对比](../../.tools/p1-tester-windows-20261123T125134Z/evidence/dev6-acceptance-summary.json)

桌面实测从分类打开 Paper、手写笔记及三种 PDF，并独立记录已读与精读。两轮发布均在批准后单独执行。第二轮核对了前批的 28 个生成页和清单，恢复目录与备份目录的 31 个文件逐项匹配。外部编辑可在界面查看且字节保留。来源和服务短暂不可用时均可查看最后成功快照，服务重启后读回阅读状态及活动批次。演练前后 12 份手写笔记和 30 份附件的 SHA-256 逐项匹配。 [文献总览](../../.tools/p1-obsidian-isolated-20261123/runs/app-LLClurmEyTyF/work/evidence/app/dashboard.png) · [漂移差异](../../.tools/p1-obsidian-isolated-20261123/runs/app-LLClurmEyTyF/work/evidence/app/conflict.png)

模拟创建响应丢失后，重连仍显示待核对操作，文献页可直接点按两个恢复按钮。只读查询和再次走普通创建入口均无额外 POST。用户确认后按原键发送相同字节，HTTP 状态码和 JSON 回执与初次处理相同，任务总数只增加一项。 [待核对界面](../../.tools/p1-obsidian-isolated-20261123/runs/app-LLClurmEyTyF/work/evidence/app/pending.png)

## 复核与修正

planner 明确了样本、隔离方式和验收条件。researcher 于 2026-11-23 核对了 Obsidian 和 ACP 的官方文档。coder 按目录、发布、服务与插件边界实现。独立 tester 从公开命令、HTTP 回执和文件字节核验业务行为。配置的 reviewer 角色两次在 Lody 角色目录同步时超时，使用同一 Codex 配置和模型的独立 Lody 会话继续只读审查。 [来源与设计记录](../adr/0010-isolated-workbench.md#取舍与后续条件)

初审定位了三处风险。发布使用缓存来源判断审批有效性，并发重试可覆盖旧尝试的后续状态，插件在响应丢失或服务仍在执行时可能无法查回原回执。实现增加了审批、执行和中断对账时的实际文件版本复核，并要求重试核对原状态、尝试和摘要。插件为未确认的请求保留原键，重连同一工作区时可以查询记录。复审发现普通操作可绕过显式重放确认，且键环容量可能导致生成替代键。共享发送入口现在拦截相同的普通请求，由待核对记录保留原键以供确认后重放。补充复核还检查了旧租约到期后活动版本的保护。

独立测试早期的记录序列化和并发竞赛断言经调整后复验。并发用例接受任一写者取得租约，以产生的批次集合和另一个请求的状态核对结果。WSL2 的第一轮跨模块符号链接补测遇到 P0 的 Windows 路径约束和隔离解释器的导入限制，随后按工作台范围复验。桌面验收发现确认弹窗关闭后焦点丢失、第二批发布接近原请求时限、外部编辑被差异摘要截断，以及文献页上的待核对按钮被布局裁切。插件恢复焦点，为发布执行及其原键重放使用 60 秒请求预算，在差异摘录中保留变更行，并把待核对操作放进可滚动区域。

## 后续验收边界

Windows 原生 Obsidian、正式 Vault、真实 Zotero 数据、实际同步提供方、具体 ACP 运行端、托管 CI 和部署留待对应范围授权与验证。真实 Vault 的自动发布和恢复需要先验证文件所有权、并发协调和目标恢复，再取得绑定具体计划的授权。参考树的离线合成契约测试本轮未运行。 [后续门禁](../P0_PLAN.md#剩余依赖与验收条件)
