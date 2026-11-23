# 参考资料索引

## 使用边界

完整历史项目原位保留为 `E:\RLA` 中的只读参考，链接在具备参考树的工作区使用。Git 仓库包含根项目与下方的文件指纹基线。阅读时从根项目开始，再按需打开 [本机参考树](../Research-Library-Automation-Integrated/) 中的链接。

旧资料里部分命令、配置、接口和验收结论基于旧项目状态；不可直接照抄为根项目操作。开始改动前先比较现状和证据，并将根项目的新决定记录到 `docs/adr/`。

## 参考设计

| 材料 | 类别 | 主题与使用范围 |
| --- | --- | --- |
| [旧 README](../Research-Library-Automation-Integrated/Research-Library-Automation/README.md) | 设计 | 旧项目定位、结构和入口，仅作历史背景 |
| [旧 PROJECT_SPEC](../Research-Library-Automation-Integrated/Research-Library-Automation/PROJECT_SPEC.md) | 设计 | 旧版产品需求与阶段设想；不能替代根项目规格 |
| [旧实施计划](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/IMPLEMENTATION_PLAN.md) | 设计 | 历史阶段与门禁已整合到根项目的 [实施计划](IMPLEMENTATION_PLAN.md)。首验证据见 [P0 计划](P0_PLAN.md)。 |
| [WORKFLOWS](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/WORKFLOWS.md) | 设计 | 旧工作流草案 |
| [旧 DECISIONS](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/DECISIONS.md) | 设计 / 历史决策 | 保留旧 ADR-001 至 ADR-016 原编号与语境；不自动成为根 ADR |
| [插件集成规格](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_INTEGRATION_SPEC.md) | 设计 | 旧插件边界、能力与预期集成 |
| [字段所有权矩阵](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_FIELD_OWNERSHIP.md) | 设计 | 旧字段来源与冲突处理方案 |
| [插件能力矩阵](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PLUGIN_CAPABILITY_MATRIX.md) | 设计 | 旧插件能力分类与验证情况 |
| [Obsidian UX 规格](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/OBSIDIAN_UX_SPEC.md) | 设计 | 旧 UI/插件交互设想 |
| [Schema 说明](../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/README.md) 与 [Schema 目录](../Research-Library-Automation-Integrated/Research-Library-Automation/schemas/) | 设计 / 契约候选 | 7 份旧 JSON Schema 与分类示例；根项目尚未采纳 |
| [旧 AGENTS.md](../Research-Library-Automation-Integrated/Research-Library-Automation/AGENTS.md) | 历史指令 | 只适用于旧上下文；不是根项目指令，亦不可覆盖本根 AGENTS.md |

## 参考代码与测试

| 材料 | 类别 | 主题与限制 |
| --- | --- | --- |
| [contracts.py](../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/contracts.py) | 参考代码 | 离线 Schema/写入计划校验器，不是生产鉴权或写入网关 |
| [fixtures.py](../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/fixtures.py) | 参考代码 | 合成测试数据 |
| [audit_readonly.py](../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/audit_readonly.py) | 参考代码 | 本机只读审计器；默认路径也会读取本机 profile/Vault，不作为普通离线测试运行 |
| [参考测试说明](../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/README.md) 与 [test_contracts.py](../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/test_contracts.py) | 参考代码 / 合成测试 | 旧契约测试；方法静态计数不等于执行通过，准确命令见 [CONTRIBUTING](../CONTRIBUTING.md#参考树离线合成契约测试) |
| [旧测试依赖](../Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins/requirements-dev.txt) | 参考配置 | 仅属于参考树；不据此为根项目安装依赖 |

## 历史证据与基线

| 材料 | 类别 | 主题与使用范围 |
| --- | --- | --- |
| [PREDEVELOPMENT_REVIEW](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/PREDEVELOPMENT_REVIEW.md) | 历史审查 | 旧审查问题与修订过程；遇到过时结论需回到当前文件核实 |
| [插件集成验收报告](../Research-Library-Automation-Integrated/Research-Library-Automation/docs/audits/2026-11-17-plugin-integration-acceptance.md) | 历史证据 | 旧验收记录，不是本根项目验收 |
| [Phase 1 根目录审计](audits/2026-11-17-phase1-audit.md) | 根项目审计证据 | 记录建立文档前的只读清点与范围 |
| [37 项 SHA-256 基线](audits/2026-11-17-reference-baseline.json) | 根项目完整性证据 | 固定参考树初始文件集合、大小和哈希；不得修改基线文件 |

旧审计或脱敏样本中的结果只代表历史现场。不得描述为本轮重新采集或新根项目的验收结果。
