# 根项目 ADR

ADR（架构决策记录）记录正式项目根 `E:\RLA` 的重要边界和架构选择。每条记录应包含状态、背景、决定、后果、依据与待解决事项；业务技术选择必须先有证据和审查。

## 状态约定

- **Proposed**：候选方案，尚未批准或实施。
- **Accepted**：只接受记录所述范围内的决定；不表示相关代码或验证已经存在。
- **Superseded**：被后续 ADR 取代；保留旧记录和替代关系。

编号只在根 `docs/adr/` 内递增。旧项目 `docs/DECISIONS.md` 的 ADR-001 至 ADR-016 留在原位置，编号和状态各自独立，不自动成为根 ADR。

## 决策索引

| ADR | 标题 | 状态 |
| --- | --- | --- |
| [0001：项目根与参考边界](0001-project-root-and-reference-boundary.md) | 正式根、参考树保留和共享规则主来源治理 | Accepted（仅限文档及边界） |
| [0002：本地离线核对报告的工程环境](0002-offline-cli-environment.md) | Windows x64、CPython 3.14.x 工程验证目标与依赖策略 | Accepted（工程验收通过，业务兼容性待验证） |
| [0003：首验合成核对契约](0003-synthetic-audit-contract.md) | 合成清单、核对摘要、Markdown 报告和校验依赖 | Accepted（限首验合成 v1） |
| [0004：隔离合成写入演练](0004-synthetic-write-rehearsal.md) | 合成对象新增版本的批准、备份恢复和对账验收设计 | Accepted（限本地合成，首轮隔离演练通过） |
| [0005：离线文献导出接入评估](0005-offline-integration-intake.md) | 导出文件、字段归属、访问范围和集成验收门槛 | Accepted（显式单份离线导出和 Vault 外报告） |
| [0006：合成资料预览与恢复组合](0006-synthetic-review-composition.md) | 导出观察、显式附件样本、生成笔记预览与现有网关的组合 | Accepted（内部合成组合验收） |
| [0007 Zotero 本机接入与附件副本导入](0007-zotero-local-attachment-import.md) | 个人库限定读取、附件来源和新增本机副本的提交与对账 | Accepted（Zotero Local API 及 RLA 新目录范围） |
| [0008 离线文献核对单](0008-offline-record-review.md) | CSL 记录定位与已有附件包的离线组合核验 | Accepted（单记录及最多两份包，报告位于 Vault 外） |
| [0009 Vault 外生成笔记与字节核验](0009-generated-note-verification.md) | 两种 Markdown 视图、派生内容所有权与只读重建比较 | Accepted（Vault 外本机目录） |
| [0010 隔离文献工作台](0010-isolated-workbench.md) | 合成工作区、认证回环服务、任务与生成批次 | Accepted（限 P1 隔离首轮） |
| [0011 可恢复导入与分类候选](0011-recoverable-intake.md) | 离线候选、逐操作写入授权和可移植恢复 | Accepted（限 P2 本机合成库） |
| [0012 离线页文本与译文核验](0012-offline-paper-text.md) | 明确选定的页证据、计划批准、译文回传和独立核验 | Accepted（限 P3 本机离线首轮） |
| [0013 离线科研证据核对](0013-offline-research-review.md) | 多来源关系、页内引文、具名裁定与领域字段 | Accepted（限 P4 本机合成首轮） |
| [0014 Zotero 插件结果适配](0014-zotero-plugin-results.md) | 明确选定的译件回执、条目前后快照和 CSL 投影 | Accepted（限本机已生成结果） |
| [0015 离线工作流观测](0015-offline-workflow-observations.md) | 单份 14 天台账、缺口保留、整数阈值和报告字节核验 | Accepted（限 P5 本机离线观测） |
| [0016 多代检查点保留计划与核验](0016-offline-checkpoint-retention.md) | 显式代次、共享只读核验、累计预算和候选逐字节比较 | Accepted（限 P2 本机只读计划，不授权删除） |
| [0017 离线跨存储恢复就绪检查](0017-offline-recovery-readiness.md) | 显式选择的 P1/P2/检查点与可选证据的顺序只读观察及关系投影 | Accepted（只报告独立观察，不形成共享恢复点） |
| [0018 P1 受限工作台桥接器](0018-restricted-workbench-bridge.md) | 经批准的单篇审计计划、固定 stdio worker、租约监督和排他结果写入 | Accepted（限 P1 合成工作区与固定 worker） |
| [0019 P3 离线自动版面检测](0019-offline-auto-paper-layout.md) | 独立 PDF 工具环境中的纯标准库几何分类、选页提取与证据核验 | Accepted（限 P3 工程脚本和已验证版面） |
| [0020 P2 离线分类候选评估](0020-offline-intake-category-evaluation.md) | 独立合成标注、规则打分、门禁和报告字节核验 | Accepted（限本机只读评估，要求人工复核） |
| [0021 独立 Rust 科研文献工作台](0021-standalone-rust-workbench.md) | 独立桌面工作台、Tauri 2→GPUI 演进、8-crate 解耦、防碎片化 AI 分类、前轻后重网关与多格式笔记导出 | Accepted（M1 无头 Rust 核心在 Windows x64 MSVC 验收通过；M2–M5 待后续推进） |

首验工程环境已验收，合成核对 v1 契约已审定。各应用组合的支持范围及数据存储、可执行 Schema、插件和部署方案仍待决定。 [隔离导出证据](../P0_PLAN.md#隔离-zotero-导出验收)
