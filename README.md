# Research Library Automation（RLA）

RLA 旨在帮助研究者在人类控制下整理文献、附件、笔记和研究任务。现有命令能核对本地合成清单和 CSL JSON 导出，也能连接本机 Zotero 10 的个人库，核对指定文献及其附件。用户确认导入计划后，RLA 将指定附件复制到新目录并核验结果。已导入的附件包可与选定书目记录一起生成离线核对单。正式项目根为 `E:\RLA`。

## 当前状态

- Windows x64 本机离线包包含 dev3 安装包、中文操作说明、SHA-256 清单和 Zotero 合成回放脚本。使用 CPython 3.14.10 可在解压后演练附件预览、导入和结果核对。 [离线 ZIP](dist/rla-0.0.0.dev3-offline-windows-x64.zip) · [交付验收](docs/P0_PLAN.md#dev3-本机离线交付包)
- P0 首验与 P1 隔离工作台首轮已完成。P1 提供 24 篇合成样本、认证回环服务和 Obsidian 桌面插件，覆盖文献浏览、阅读确认、任务审批和隔离发布。插件随 Obsidian 切换深浅主题，窄叶片以卡片浏览文献，可在批准前逐文件核对差异。dev20 增加经批准计划驱动的固定 `synthetic-stdio-v1` 自动审计桥接器，服务端独立核验并排他写入单篇产物，保留原人工结果接口和六表结构。 [工作台用法](docs/WORKBENCH.md) · [桥接器决策](docs/adr/0018-restricted-workbench-bridge.md) · [P1 验收](docs/audits/2026-11-23-p1-workbench.md) · [实施计划](docs/IMPLEMENTATION_PLAN.md) · [P0 验收](docs/P0_PLAN.md)
- 改版后的 Windows 工作台验收覆盖从分类查找和打开论文，到分别批准并执行发布，再从任务打开生成总览的流程。验收记录另列两批发布与恢复、自动审计及服务重启对账。 [工作台流程验收](docs/audits/2026-11-30-p1-workbench-workflow.md)
- 工作台可绑定独立的 P2 合成库。**导入**支持从 PDF 或 DOI 生成候选、新建或更新书目，以及给选定记录分别关联原文和补充材料。每项操作可审阅冻结计划、独立批准和执行，并在重连后按原请求核验回执。 [工作台导入](docs/WORKBENCH.md#导入合成书目) · [更新与附件](docs/WORKBENCH.md#更新书目与关联附件)
- P2 提供离线 PDF 或 DOI 候选、字段清洗和版本敏感的重复提示。RLA 合成库可以逐项演练新建、更新、附件关联及新库恢复，并可在恢复前只读核验检查点。`intake check-compat` 可只读检查 P2 状态库或触发账本的固定 v1 结构、身份和版本；不兼容时业务入口拒绝继续，不自动迁移。调度方可用 `checkpoint-trigger due` 在有限窗口内逐次投递，重启后从同一账本取回回执并跳过漏跑时段。dev18 增加显式多代检查点保留计划与候选逐字节核验，计划不会删除检查点。 [导入操作](docs/INTAKE.md) · [状态兼容性](docs/INTAKE.md#检查状态版本兼容性) · [多代保留手册](docs/CHECKPOINT_RETENTION.md)
- P3 的 Windows 本机离线首验已通过。选定页文本可按摘要、选段或全文范围核对，人工译文随页码和出处生成独立产物。dev21 为 Windows 工程脚本增加纯标准库自动单栏/双栏检测和多页范围提取；旧默认模式与显式版面路径继续保留，未证明版面的页面报告缺口。PDF/OCR 第三方库仍限独立工具环境。 [文献页文本与译文](docs/PAPER_TEXT.md) · [自动版面决策](docs/adr/0019-offline-auto-paper-layout.md) · [PDF 补验入口](CONTRIBUTING.md#p3-windows-pdf-与-ocr-补验)
- P4 从选定 PDF、页文本和旁证快照核对作者与科研关系，并定位人工标注的催化和 DFT 字段。未核实断言、来源分歧和复杂页缺口随报告交付。 [科研证据核对](docs/RESEARCH_REVIEW.md)
- `plugin-result` 核对已生成的 zotero-pdf2zh 译件，或比较茉莉花辅助整理前后的 Zotero 条目快照并生成 P2 可用的 CSL 输入。 [插件结果接入](docs/ZOTERO_PLUGIN_RESULTS.md)
- P5 `workflow-observation` 从一份显式选定的本机 14 天台账生成可重建报告，保留缺失、未知和未结算数据，并按人工声明限值计算评估结果。此只读入口不采集真实观测、不访问外部服务，也不授权自动化或写入。 [台账与合成演练](docs/WORKFLOW_OBSERVATION.md)
- `recovery-readiness` 并列核对显式选定的 P1 工作台、P2 导入库与检查点，可加入触发账本、保留计划和工作流观测证据。报告记录独立观察，不构成跨库原子快照、恢复批准或恢复演练。 [操作手册](docs/RECOVERY_READINESS.md) · [命令接口](API.md#p5-跨存储恢复就绪检查)
- 合成 CLI 的首验环境为 Windows x64、CPython 3.14.10，运行时使用标准库。使用开发 wheel 安装，以 `python -m rla` 调用。 [接口](API.md) · [贡献与验证](CONTRIBUTING.md)
- 根项目源码与文档由 Git 管理，默认分支为 `main`。本机保留只读参考树、工具环境及原始验证记录。 [GitHub 私有仓库](https://github.com/dlam12138/RLA) · [参考资料索引](docs/REFERENCES.md)
- 开发版本 `0.0.0.dev5` 通过 GitHub Actions 的 Windows x64 手动验收，424 项合成测试全部通过，零跳过。 [托管验收](CONTRIBUTING.md#github-actions-托管验收) · [dev5 运行](https://github.com/dlam12138/RLA/actions/runs/45149386863)
- P0-WRITE 的内部合成网关已通过本地离线验收及首轮隔离演练。演练验证了备份恢复、排他创建合成新版本和独立回读对账。 [演练结果](docs/P0_PLAN.md#首轮独立演练结果)
- P0-INTEGRATION 提供 `csl-report`，在 Obsidian Vault 外生成本地报告。已核对 Zotero 10.0.8 Linux x64 在隔离环境中生成的合成导出。 [手写夹具示例](docs/CSL_INTAKE.md#运行手写夹具) · [应用验收](docs/P0_PLAN.md#隔离-zotero-导出验收)
- `0.0.0.dev3` 提供 Zotero 实时只读核对及附件副本导入。导入保存备份、恢复件和执行证据。 [本机 wheel](dist/rla-0.0.0.dev3-py3-none-any.whl) · [安装与用法](docs/ZOTERO_LOCAL.md) · [验收范围](docs/P0_PLAN.md#zotero-本机接入与附件导入)
- `0.0.0.dev4` 提供单记录离线文献核对单，已通过 Windows x64 本地离线验收。 [本机 wheel](dist/rla-0.0.0.dev4-py3-none-any.whl) · [命令指南](docs/RECORD_REVIEW.md) · [验收记录](docs/P0_PLAN.md#离线文献核对单)
- `0.0.0.dev5` 提供 Vault 外的生成笔记和只读字节核验，已通过 Windows x64 本地离线验收。 [本机复验 wheel](dist/dev5-3ae5749d/rla-0.0.0.dev5-py3-none-any.whl) · [验收记录](docs/P0_PLAN.md#vault-外生成笔记与只读核验)
- `0.0.0.dev5` 已在本机获批导入一份 Zotero 个人库 PDF，独立核验三份副本，并生成和核验带包核对单及笔记。用户确认书目与该 PDF 对应。 [单附件试用](docs/P0_PLAN.md#个人库单附件试用)
- Obsidian 1.15.1 Linux x64 已在隔离合成 Vault 中验证笔记渲染、内链和已有页的外部变更回读，另有独立的排他写入与备份恢复演练。 [应用验收](docs/P0_PLAN.md#obsidian-合成-vault-演练)
- 独立桌面演进路线：已在 `rust/` 完成 **M1 无头 8-crate 核心**（无头测试 17/17 通过）、**M2 Tauri 2 + 离线 PDF.js 桌面端**（`cargo test` 2/2、`clippy -D warnings` 零警告，产出 `rla-desktop.exe`），以及零改动核心复用的 **纯原生 GPUI + `hayro 0.10` 桌面端**（`rust/apps/gpui-future`，`gpui-kit 1.0` + 纯 Rust PDF 渲染与归一化文本高亮 + 无控制台黑框，`cargo test` 5/5、`clippy -D warnings` 零警告并产出 `rla-gpui.exe`）；**2026-12-14 已选定路线 1（Rust 无头核心 + Tauri 2 无边框桌面 + 离线 PDF.js + 原生 WebGL 首页氛围）为桌面端主线**（保留 `rust/apps/gpui-future` 作纯原生实验分支），同步修缮 Incipit 风格 v3 交互原型并增补暖陶土高亮配色、Living-ASCII 主题槽位与 ACP/MCP Agent 接入设计，待用户审定后接入 `rust/apps/desktop`，外部真实连接器（M3）按阶段推进，现有 Python/Obsidian 代码原位保留。 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md) · [ADR-0021](docs/adr/0021-standalone-rust-workbench.md) · [Rust 工作区](rust/README.md) · [GPUI 原生端](rust/apps/gpui-future/README.md) · [Tauri 桌面端](rust/apps/desktop/README.md) · [首页原型 v3](docs/prototypes/rla-home-v3.html)

## 从项目根开始

将工作目录设为正式项目根 `E:\RLA`，按根指令核对远端变化并同步已验证的改动。[AGENTS.md](AGENTS.md) 是主指令，[CLAUDE.md](CLAUDE.md) 导入该文件。 [Git 协作](AGENTS.md#git-协作)

## 运行首个合成核对

先运行本地离线验收入口。成功后，将 `run_python:` 输出中的路径赋给 `$rlaRunPython`。将合成示例保存为可信本地目录中的 UTF-8 无 BOM 文件，再将路径和文件名换成自己的合成样本。默认交付 JSON 到 stdout。 [构建与安装](CONTRIBUTING.md#工程环境与构建) · [合成示例](docs/CONTRACT.md#合成示例)

~~~powershell
& $rlaRunPython -I -B -m rla --root 'E:\synthetic' --input manifest.json
~~~

使用 `--format markdown` 查看报告，或加 `--output report.md` 将所选视图写到同一合成目录的新文件。示例清单含一条无效记录，返回 `1` 并交付部分结果。 [参数和退出码](API.md#结果与退出码)

## 核对一份离线 CSL JSON 导出

在 Zotero 中选中需要核对的条目，导出为 CSL JSON。将导出存放在自己控制的 Vault 外本机目录，并为报告选择一个新文件名。下面的示例使用已安装开发 wheel 的运行解释器。 [Zotero 选择性导出](https://www.zotero.org/support/kb/exporting) · [CSL 输入与报告契约](docs/CSL_INTAKE.md)

~~~powershell
& $rlaRunPython -I -B -m rla csl-report --root 'E:\intake' --input export.json --output csl-report.md
~~~

完成后可在本地打开报告，按导出 SHA-256 与记录位置核对字段和重复线索。实时条目身份、版本及附件状态显示为未知。导出和报告都可能包含私人书目信息。

## 连接 Zotero 并导入一份附件

启动启用了 Local API 的 Zotero 10。用已安装 dev3 的解释器探测本机实例。

~~~powershell
& $rlaRunPython -I -B -m rla zotero probe
~~~

在 Zotero 选择个人库中的文件附件，按指南取得父条目键、附件键和本机文件。运行 `zotero plan` 审阅副本位置与 SHA-256，确认后用 `zotero import --approve` 提交，最后用 `zotero verify` 核对。 [选取文件和完整命令](docs/ZOTERO_LOCAL.md)

## 生成离线文献核对单

从 CSL 报告取得导出摘要和记录索引，用 `review-record` 为这条文献生成一份新 Markdown。可附上已经导入的 PDF 和补充材料包。命令在离线核对后记录 CSL 出处、调用者指定的对应关系及副本完整性。 [命令示例与退出码](docs/RECORD_REVIEW.md)

dev5 可用 `--view note --output paper-note.md` 在 Vault 外创建书目优先的派生笔记。选定同一导出、记录和附件包后，用 `--view note --check paper-note.md` 检查该文件是否与重建的字节一致。手写内容另页保存。 [生成及核验笔记](docs/RECORD_REVIEW.md#生成及核验笔记)

## 演练可恢复导入

`intake category-eval report|verify` 可用独立合成标注集离线检查分类规则，输出候选、误差与门禁结果，再逐字节核验保存的报告。评估结果由人复核，自动写入授权恒为 `false`。 [分类评估和 PowerShell 演练](docs/INTAKE_CATEGORY_EVAL.md)

用 `intake init` 从 P1 合成清单读取分类并新建 RLA 合成库。重开前可用 `intake check-compat --root` 核验其标记、SQLite v1 结构、身份和版本；对触发账本可用 `--state` 检查绑定及固定账本，不要求检查点在线。选定 PDF 或 DOI 后可以核对清洗差异及重复线索，再分项预览、批准和执行。检查点可将书目和已关联附件恢复到暂停的新库，并可在原位置或复制位置只读核验。用 `checkpoint-trigger tick` 按显式 UTC 时刻触发核验，或用 `due` 在有限窗口逐次投递。失败会暂停触发器，只有当前失败回执摘要可以显式重试。 [逐步示例](docs/INTAKE.md) · [命令接口](API.md#p2-可恢复导入)

## 生成多代检查点保留建议

将选择单、各代摘要和显式检查点目录交给 `intake checkpoint-retention plan`。命令核验所有选定代次后报告保留理由；`verify` 可逐字节核对已保存的计划候选。`cleanup_candidate` 是人工审阅项，不会删除文件，也不估算实际可释放空间。 [v1 契约与 PowerShell 合成演练](docs/CHECKPOINT_RETENTION.md) · [接口](API.md#多代检查点保留计划与核验)

## 核对页文本与离线译文

在 Vault 外的可信本机目录准备选定的 PDF、页文本回传和处理请求。用 `paper-text plan` 预览页码范围与产物目标，用 `paper-text submit` 提交批准摘要及所选译文，再用 `paper-text verify` 重建并核验产物。指南提供可复跑的合成示例。 [使用步骤](docs/PAPER_TEXT.md) · [命令接口](API.md#p3-文献页文本与译文)

## 核对科研证据

在可信本机目录选定 PDF、页文本和核对案卷，并按需选定旁证快照或人工裁定。用 `research-review report` 查看作者关系、领域值及其出处。用 `research-review verify` 重建报告并核对已有副本。 [输入与合成示例](docs/RESEARCH_REVIEW.md) · [命令接口](API.md#p4-离线科研证据核对)

## 评估两周工作流观测

在可信本机目录手动准备一份严格 JSON 台账，用 `workflow-observation report` 生成两周汇总，再用 `workflow-observation verify` 对已保存报告副本做逐字节核验。指南中的 PowerShell 样本仅用于合成契约演练，不能替代真实人工观测。 [字段、计算与命令](docs/WORKFLOW_OBSERVATION.md) · [命令接口](API.md#p5-两周工作流观测)

## 核对跨存储恢复就绪状态

将明确选定的 P1、P2 和检查点目录交给 `recovery-readiness report`。命令逐个只读核验组件并比较可验证的身份关系；可选加入检查点触发账本、保留选择单与计划，或工作流观测台账与报告。保存报告后，可用 `verify` 从同一组选定证据重建并逐字节核验候选。`ready` 只表示这些独立观察未发现阻塞，不证明它们来自同一时刻或已完成恢复演练，也不授权继续队列、清理或写入。 [完整命令和合成演练](docs/RECOVERY_READINESS.md) · [命令接口](API.md#p5-跨存储恢复就绪检查)

## 设计致谢与字体许可

- **界面灵感致谢**：RLA 独立工作台的暖纸静谧书房美学、居中留白主舞台（大写 `RLA` + 副标）、左右边缘折叠展开的「书桌 / 托盘」浮动小窗，以及西文 + 中文的编辑级衬线排版配对，借鉴自开源原生写作工作台 [caelyreth/incipit](https://github.com/caelyreth/incipit) 的交互哲学。 [首页原型 v3](docs/prototypes/rla-home-v3.html) · [首页规范登记](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型)
- **源码与品牌边界**：`caelyreth/incipit` 源码采用 AGPL-3.0 协议，其官方图标、图形资产及品牌标识（`BRAND.md`、`assets/`）保留全部权利（All Rights Reserved）。RLA 未复制 Incipit 任何源码、图标或品牌素材；全部界面代码、SVG 图标与文档均独立编写。
- **全视口动态字符主题致谢**：`草丝微风（ascii-grass）` 与 `潮涌海洋（ascii-ocean）` 的草浪风带与海浪流体动力学灵感致谢开源项目 [yusen-dev/living-ascii](https://github.com/yusen-dev/living-ascii)（MIT 许可）；三套 Living-ASCII 主题（`草丝微风`、`潮涌海洋`、`墨池游鲤`）共同采用的发光圆角方格字符矩阵、`24×24` 高清细等宽字符图集与 3 级 Dual Kawase Bloom 光学解耦管线致谢 **Kailash（`@kail_designs` · ASCII Magic）**（原型默认内置程序化多 Pass 光源，Pass 2–6 后处理滤镜与输入源解耦，后续 Tauri 2 桌面端可无痛兼容本地自定义视频/图片输入）。全部主题均支持日间/暗夜双极性并在子视图/阅读工作台平滑柔化降速，兼顾氛围感与阅读清晰度。
- **晴日草地全局主题灵感致谢**：`晴日草地 / 月下草坡` 全局主题致谢 **Koshish Shrestha**（开源仓库 [`Desmosy/ranch-component`](https://github.com/Desmosy/ranch-component)（MIT 许可）、[`koshish.dev/ranch/leaf-shadow`](https://koshish.dev/ranch/leaf-shadow) 的 `Crayon` 实例化弧形笔触/纸纹着色与弹簧风场思路，以及 [`garden.koshish.dev`](https://garden.koshish.dev) 的拂草割字体验）及 **Jony（`@JonyChen95`）** 将草地割字视觉融入界面首屏的创意（RLA 为该主题单独加入微幅上拱的 `RLA` 割字主标）；RLA 原型中的全视口 WebGL2 实例化彩铅草地引擎、程序化林荫/草丝/海浪贴图、游鲤样条着色器、粉笔割字层与日/夜整套 CSS 令牌均独立编写，未复用外部摄影贴图（`art.js`）或逐字复制外部源码。
- **开放字体许可（SIL OFL-1.1）**：为避免回退到操作系统默认字体，首页交互原型与规划中的独立桌面端离线字体资源打包方案统一选用 SIL Open Font License 1.1（OFL-1.1）开放字体族：西文主展示与正文衬线选用 `Source Serif 4`（[OFL-1.1](https://fonts.google.com/specimen/Source+Serif+4/license)），中文衬线配对选用 `Noto Serif SC`（思源宋体，[OFL-1.1](https://fonts.google.com/specimen/Noto+Serif+SC/license)），无衬线备选采用 `Geist`（[OFL-1.1](https://vercel.com/font)）与 `Noto Sans SC`（思源黑体，[OFL-1.1](https://fonts.google.com/specimen/Noto+Sans+SC/license)），等宽标识采用 `JetBrains Mono`（[OFL-1.1](https://fonts.google.com/specimen/JetBrains+Mono/license)）。

## 文档导航

- [完整前端交互原型 v3（Incipit 风格）](docs/prototypes/rla-home-v3.html)：覆盖静谧首页、可收纳底部 Agent 对话台、全屏 PDF 阅读/双语工作台、5 栏完整设置中心、多格式导出与操作历史（单文件交互样例）

- [项目规格](docs/PROJECT_SPEC.md)：目标、首版边界和待决事项
- [架构](ARCHITECTURE.md)：合成核对数据流、实现边界和拟议产品架构
- [实施计划](docs/IMPLEMENTATION_PLAN.md) 记录 P0–P5 的阶段交付、依赖和验收条件。
- [P0 验收记录](docs/P0_PLAN.md) 保存首验范围、实测结果和原始证据索引。
- [P1 隔离工作台](docs/WORKBENCH.md) 提供合成 Vault 的启动方法、文献与菜单操作以及任务审批流程。
- [ADR-0018](docs/adr/0018-restricted-workbench-bridge.md) 记录 P1 固定 worker 桥接、租约与结果写入边界。
- [首验合成核对契约](docs/CONTRACT.md)：已审定的合成清单、核对摘要和 Markdown 报告 v1
- [命令行接口](API.md)：调用、退出码和文件边界
- [环境与依赖决策](docs/ENVIRONMENT.md)：工程目标、本机证据和验证范围
- [ADR-0002](docs/adr/0002-offline-cli-environment.md)：本地离线核对报告的环境决策
- [贡献与验证](CONTRIBUTING.md)：离线构建、根测试、文档和参考完整性检查
- [参考资料](docs/REFERENCES.md)：旧项目材料的类别、主题和具体链接
- [P5 工作流观测](docs/WORKFLOW_OBSERVATION.md)：14 天台账、缺口处理、评估规则和合成核验步骤
- [P5 跨存储恢复就绪检查](docs/RECOVERY_READINESS.md)：显式组件选择、跨库关系、固定状态与候选字节核验
- [P2 多代检查点保留](docs/CHECKPOINT_RETENTION.md)：选择单 v1、累计计量、保留策略和 PowerShell 合成演练
- [独立 Rust 工作台工程设计](docs/RUST_WORKBENCH_DESIGN.md)：独立软件演进、8-crate 解耦、防碎片化 AI 分类、前轻后重网关与笔记导出（[ADR-0021](docs/adr/0021-standalone-rust-workbench.md) · [rust/README.md](rust/README.md)）
- [Agent 兼容性](docs/AGENT_COMPATIBILITY.md)：指令文件与 Skill 的官方机制、本机版本和未验证项
- [ADR 索引](docs/adr/README.md)：根项目决策记录
- [CHANGELOG](CHANGELOG.md)：根项目变更
- [Phase 1 审计](docs/audits/2026-11-17-phase1-audit.md) 与 [参考文件基线](docs/audits/2026-11-17-reference-baseline.json)：建文档前的只读事实记录与 37 项 SHA-256 清单
- 本机保留的 [P0-ENV 验证记录](docs/audits/2026-11-17-p0-env-verification.json) 记录解释器观察及该次核对的限制。
- [P0-ENV 执行报告](docs/audits/2026-11-17-p0-env-execution.md)：安装器、隔离环境、依赖闭包、wheel 构建及限制的本轮证据
- [Agent-Native 建设报告](docs/audits/2026-11-17-agent-native-delivery.md) 与本机保留的 [tester 验证记录](docs/audits/2026-11-17-verification.json) 记录建设状态、测试输出和参考树前后对比。

## 参考项目

历史材料保留在正式工作区的 [Research-Library-Automation-Integrated/](Research-Library-Automation-Integrated/)，仅供本机只读查阅。通过 GitHub 克隆可获取根项目文件。使用旧设计、参考代码或历史证据时，先查阅 [参考资料索引](docs/REFERENCES.md)。
