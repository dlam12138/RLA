# P2 工作台导入验收

## 范围

基线提交为 `da59b282e4cd96304188b0159ad381f06e32f46c`。本轮把新建合成书目的流程接入 Windows Obsidian 工作台。服务启动时绑定 RLA 初始化的 P1 工作区和独立 P2 合成库，使用认证 IPv4 回环接口。选定的 Inbox PDF 可作为书目来源，PDF 和 SI 的附件关联及已有书目修订继续使用各自的 CLI 计划。 [工作台用法](../WORKBENCH.md#导入合成书目) · [回环接口](../../API.md#工作台导入接口) · [导入与恢复](../INTAKE.md)

## 试跑发现与修复

| 场景 | 修复与验收条件 |
| --- | --- |
| 选择中文 PDF 和 CSL，再复扫已写入的来源 | 以 Inbox 普通文件的稳定证据读取输入。复扫使用当前记录核对重复证据，保留已存候选及其计划绑定。 |
| 取消选用 CSL 后按 DOI 生成候选 | 清空并禁用 CSL 序号。选定 CSL 时恢复编辑。 |
| 审阅长作者列表 | 完整计划须可逐项核对。无法完整呈现时停在审阅阶段。 |
| 计划响应缺少目标文件或备份目录，或给出 Windows 保留路径 | 两个路径均须为有效的库内相对路径。空白片段、尾随点或空格、设备名及文件流路径会在确认和发送前阻止批准、执行和对账。 |
| 书目修订已提交但写后读取失败 | 原键保持待核验，继续只读查询。成功结案须匹配双库身份、请求意图、冻结摘要、修订和实际文件。 |
| 书目文件已写入但事务中断 | 只读检查保留当前状态。显式对账另行确认，经匹配后结算同一计划的原执行请求。 |
| 用新键提交已有执行意图的计划 | 按意图绑定拒绝新键。原键可继续查询，重启后其他导入请求仍可处理。 |
| 对账带回嵌套的历史执行回执 | POST 和 GET 回执中的目标与备份路径均为绑定库内的相对路径。 |

第二次原生试跑走通中文文件选择、批准、执行和重复证据核对，随后复现仅 DOI 模式残留旧 CSL 序号。该记录对应修复前的插件。 [原生试跑记录](../../.tools/rla-workbench-intake-20261201/render-bjsCNr/native-render.json)

## 定版验证

独立 tester 使用 CPython 3.14.10 运行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`。离线构建、安装、依赖检查和导入来源核验均通过，42 个源码模块与 wheel 及安装副本的字节一致。根套件运行 1,101 项，1,086 项通过，15 项因 Windows 文件或目录符号链接不可用而跳过，退出码为 0。wheel `rla-0.0.0.dev23-py3-none-any.whl` 的 SHA-256 为 `464e27a3e765e2d40100b0a95fed8bce1c512fc698926e6474d9f3fcdbf72e2b`。 [独立摘要](../../.tools/p2-wheel-tester-20261201T120051Z-6ea5163ae965416680a0587b04cd6fda/evidence.json) · [构建摘要](../../.tools/verify-p0-test-20261201T120052Z-b2def96a62e4/summary.json) · [命令账本](../../.tools/verify-p0-test-20261201T120052Z-b2def96a62e4/logs/commands.jsonl) · [测试日志](../../.tools/verify-p0-test-20261201T120052Z-b2def96a62e4/logs/unittest.stderr.txt)

独立插件验收使用 Node.js v24.15.0。主文件语法检查退出码为 0，Obsidian API 替身套件 150/150 项通过。写入门禁的定向用例覆盖缺失、空值、绝对路径、路径穿越和 Windows 保留路径。中文名称和名称中间的空格通过正例。 [独立摘要](../../.tools/p2-workbench-final-node-TtTqhE/evidence.json) · [测试日志](../../.tools/p2-workbench-final-node-TtTqhE/test.stdout)

| Windows Obsidian 1.15.1 场景 | 结果与证据 |
| --- | --- |
| P2 合成书目导入 | 24/24 项通过。验证中文 Inbox PDF 和 CSL、DOI、重复证据、仅记录批准、单独执行、断连后的原键查询及中断后的单独对账。432px 窄叶片无横向溢出。 [原生记录](../../.tools/rla-workbench-intake-20261201/render-6ARG3Q/native-render.json) · [运行日志](../../.tools/rla-workbench-intake-20261201/windows-final-delivery-path-gates-70980424241b40799858ebc1e4350d57.log) |
| P1 工作台回归 | 加入诊断记录后两次各 46/46 项通过。验证分类搜索、阅读确认、差异与焦点、两批发布、自动审计及重启对账。 [独立运行记录](../../.tools/rla-workbench-20261130-readiness/render-tOzVRN/native-render.json) · [运行日志](../../.tools/rla-workbench-20261130-readiness/shutdown-repeat-76d6e2ea084e4fbcbc927cc625d8d206.log) · [另一次原生记录](../../.tools/rla-workbench-20261130-readiness/render-9dMrzw/native-render.json) |

通过的桌面运行均使用独立 profile 和合成 Vault，关闭 Sync。故障注入演练只作用于新建 P2 合成库。选定 PDF、CSL 和每个 Vault 的 42 份合成笔记及附件经前后 SHA-256 核对保持一致。所有这些运行的监听均已关闭。独立测试、桌面副本与工作树的插件字节相符，桌面 P2 服务模块与离线安装版相符。Edge 加载 10 张图并实际打开首张原图，图集的 PNG 摘要与原生记录一致。 [浏览器图集](../../.tools/rla-workbench-intake-20261201/render-6ARG3Q/index.html) · [图集浏览器验证](../../.tools/rla-workbench-intake-20261201/render-6ARG3Q/gallery-browser.json)

P1 的前两次定版运行各通过 45 项，关闭 Obsidian 时各记录三条无描述和堆栈的渲染器异常，均在监听关闭后退出 1。诊断脚本保留原断言并补充异常字段监听，随后两次完整运行未再出现异常。关闭异常的原因尚未确定。使用较早插件的对照在阅读取消按钮处超时，未走完关闭前的业务流程。 [首次失败记录](../../.tools/rla-workbench-20261130-readiness/render-wsZYIS/native-render.json) · [单独复现](../../.tools/rla-workbench-20261130-readiness/render-UBLUqe/native-render.json) · [诊断脚本](../../.tools/rla-workbench-20261130-readiness/workflow-native-intake-shutdown-diagnostic.cjs) · [对照记录](../../.tools/rla-workbench-20261130-readiness/render-TtrEQY/native-render.json)

## 交付文件

- 服务增加导入回环接口并复用原网关。 [pyproject.toml](../../pyproject.toml) · [包版本](../../src/rla/__init__.py) · [导入网关](../../src/rla/_intake_gateway.py) · [回环入口](../../src/rla/_workbench_http.py) · [导入接口](../../src/rla/_workbench_intake.py) · [版本回归](../../tests/test_audit.py) · [导入 HTTP 回归](../../tests/test_workbench_intake_http.py)
- 桌面插件增加导入页面、审核和恢复操作。 [main.js](../../obsidian/rla-workbench/main.js) · [styles.css](../../obsidian/rla-workbench/styles.css) · [插件回归](../../tests/obsidian/workbench.test.cjs)
- 同步更新用法、接口、架构与阶段进度。 [README](../../README.md) · [CHANGELOG](../../CHANGELOG.md) · [API](../../API.md) · [ARCHITECTURE](../../ARCHITECTURE.md) · [实施计划](../IMPLEMENTATION_PLAN.md) · [工作台](../WORKBENCH.md) · [导入](../INTAKE.md) · [ADR-0010](../adr/0010-isolated-workbench.md) · [ADR-0011](../adr/0011-recoverable-intake.md)

## 剩余验收

现有 CLI 提供书目修订和 PDF/SI 关联的冻结计划，工作台入口待接入。在工作台中按原键恢复依赖当前插件会话，退出或重载后的请求续接仍待补。正式 Vault、真实 Zotero 写入与同步、托管 CI 及部署均待按具体目标验收。本机符号链接跳过项仍需在支持创建链接的 Windows 环境验证。 [实施计划](../IMPLEMENTATION_PLAN.md#p2-可恢复导入清洗与分类候选)
