# P2 工作台书目更新与附件关联验收

## 范围

基线为 `918ff998b368f34b07e58b5e699e86c87de7a859` 的 dev23。dev24 将已有合成书目修订、原文 PDF 关联和补充材料关联接入与 P1 绑定的 P2 合成库。三个流程以显式选择、冻结计划、分开的批准与执行、读回核验及原键恢复为入口。附件包由原 P2 网关调用既有副本网关排他生成。 [工作台操作](../WORKBENCH.md#更新书目与关联附件) · [回环接口](../../API.md#工作台导入接口) · [存储与网关](../adr/0011-recoverable-intake.md)

## 验收结果

待记录定版测试和原生桌面证据。

## 交付文件

- 导入回环接口扩展记录读取和计划类型，网关校验目标版本、候选证据与附件效果。 [回环](../../src/rla/_workbench_http.py) · [导入接口](../../src/rla/_workbench_intake.py) · [网关](../../src/rla/_intake_gateway.py) · [HTTP 回归](../../tests/test_workbench_intake_http.py)
- 桌面工作台增加已有记录选择、更新、关联与审阅。 [插件](../../obsidian/rla-workbench/main.js) · [样式](../../obsidian/rla-workbench/styles.css) · [Node 回归](../../tests/obsidian/workbench.test.cjs)
- 同步接口、用法、架构、决策与路线图。 [README](../../README.md) · [CHANGELOG](../../CHANGELOG.md) · [API](../../API.md) · [架构](../../ARCHITECTURE.md) · [工作台](../WORKBENCH.md) · [导入](../INTAKE.md) · [实施计划](../IMPLEMENTATION_PLAN.md) · [ADR-0010](../adr/0010-isolated-workbench.md) · [ADR-0011](../adr/0011-recoverable-intake.md)

## 后续验收

插件退出或重载后的原键续接是下一项交付。正式 Vault、真实 Zotero 写入和 Sync、托管 CI、部署各按其目标验收。 [实施计划](../IMPLEMENTATION_PLAN.md)
