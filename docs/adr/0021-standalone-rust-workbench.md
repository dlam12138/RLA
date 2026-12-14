# ADR-0021 独立 Rust 科研文献工作台与分阶段桌面演进

## 状态

Accepted（M0 架构定稿、M1 无头 Rust 核心与 M2 Tauri 2 + 离线 PDF.js 桌面端构建/控制器测试已在 Windows x64 `rustc 1.100.1` / MSVC `14.44.35207` 通过验收；GUI 实机视觉交互待用户启动 `rla-desktop.exe` 核验；M3 外部连接器至 M5 GPUI 演进待后续分阶段验收）

## 背景

RLA 在 P0–P5 阶段已通过纯标准库 Python 核心验证了本地清单核对、Zotero 10 Local API 限定读取与附件副本网关、SQLite 状态库兼容性门禁、P2 可恢复导入、P3 页文本与自动分栏、P4 科研证据定位以及隔离工作台回环协议。然而在桌面载体上，以 Obsidian 插件承载工作台存在三类结构性限制：

1. **宿主界面与会话限制**：受限于 Obsidian 叶片宽度、宿主主题覆盖与插件重载后内存键丢失，难以承载双栏 PDF 研读、全局多文献 AI 协作与跨平台笔记导出。
2. **进程与工具调度割裂**：受限于插件沙箱，自动执行器需要通过外部 PowerShell 复制命令触发 `drive-once`，无法由工作台直接托管本地 AI 运行端或 PDF 渲染引擎。
3. **跨应用定位倒置**：产品目标是让 RLA 作为中心文献工作台连接上游文献库（Zotero）和下游多端笔记工具（Obsidian、Notion 及标准本地导出），而非寄生于单一笔记应用内部。

同时，早期面向纯后端安全的“独立审批中心”前置于主导航、缺乏全局多文献 AI 上下文入口，也不符合日常高频阅读与整理的体验要求。

## 决定

1. **确立独立 Rust 工作台目录与非破坏性整合策略**
   - 在仓库根目录新增 `rust/` 作为独立 Rust Cargo Workspace（见 [rust/README.md](../../rust/README.md)），采用无头核心与展示壳分离的 8-crate 分层结构。
   - **现状保留与分阶段收口**：现有 `src/rla/`（含未提交的 `dev24` 改动）、`tests/`、`obsidian/rla-workbench/` 与 `scripts/` 原位保留，保持既有合成验收路径完整可用；只读参考树 `Research-Library-Automation-Integrated/` 维持禁止编辑与迁移的红线。待 `rust/` 核心达到功能等价并完成迁移授权后，再把旧 Python/Obsidian 过渡入口统一收口归档。

2. **采用双阶段 UI 演进路线（Tauri 2 先行 → GPUI 纯原生升级）**
   - **第一阶段（`rust/apps/desktop/`）**：采用 **Tauri 2**，全部核心业务、文件读写、SQLite、Zotero/Obsidian/Notion 适配器、PDF 文本与版面恢复、AI 调度与写入网关均在 Rust 进程运行；极简 Web 前端仅负责界面展示与 **PDF.js** 阅读层，前后端通过 `tauri-specta` 强类型 IPC 通信，**不监听任何 localhost HTTP 端口**，消除浏览器 CSRF/Origin 暴露面。
   - **第二阶段（`rust/apps/gpui-future/`）**：在无头核心 8 个 Rust crate 零修改的前提下，将 UI 展示层平滑替换为 **GPUI** 纯原生 GPU 界面与 `pdfium-render` 纹理渲染，对齐 Incipit 的原生静谧手感。

3. **8-Crate 严格单向解耦与编译期防越权**
   - 核心 crate 划分为 `rla-domain`、`rla-storage`、`rla-gateway`、`rla-pdf`、`rla-ai`、`rla-connectors`、`rla-app` 与 `rla-cli`。
   - **编译期安全边界**：`rla-ai` 在 `Cargo.toml` 依赖图中仅允许依赖 `rla-domain`，不依赖 `rla-storage` 写接口与 `rla-connectors` 写接口；AI 在语言类型系统层面只能输出 `Proposal`，绝无路径绕过网关直接修改本地文件、SQLite 或外发云端请求。

4. **多文献联合上下文与防碎片化 AI 分类策略**
   - 取消逐篇孤立打类，采用 **封闭稳定主分类表（Closed Taxonomy）+ 纳入准则 + 代表文献（Exemplars）+ 自由 `#标签` + 聚类阈值（`min_cluster_for_new_category = 3`）**。
   - AI 整理收件箱时必须读取全库已有主分类及代表文献上下文，优先归入已有稳定主分类并用 `#标签` 表达细分主题；仅当未归档的同类文献累积达到或超过 3 篇时，才生成“新建主专题”或“分类重组（Rebalance）”提议卡片。

5. **前轻后重的写入网关与一键撤销模型**
   - 前端取消独立“审批中心”主导航，将 AI、导入与发布动作统一收敛为**对话内轻量提议卡片（Proposal Card）**。
   - 普通本地写入（分类、导入、派生发布）支持**一键应用**：后台网关自动按「写前 SQLite/文件快照 → 排他写入 → 读回核验 → 追加 `op_log`」执行，并在前台提供随时可用的**一键撤销**与底层**操作历史弹窗**（默认折叠 `op_id`、SHA-256 与 Diff）。
   - 涉及云端外发（如 Notion 同步、云端 LLM 发送）或破坏性覆盖时，在提议卡片内显式展开字段白名单与边界确认。

6. **对齐 Incipit 的多格式笔记导出与双所有权边界**
   - 工作台提供统一**导出中心**，支持按单篇、分类、AI 篮子（托盘）或全库范围导出 **Markdown（`.md`，可选 YAML Frontmatter 与 Obsidian `[[双链]]` / 标准链接）**、**暖纸排版打印版 HTML / 另存 PDF（`.html`）**、**BibTeX（`.bib`）** 与 **CSL JSON（`.json`）**。
   - 保留 `Handwritten/`（用户手写）与 `Generated/`（RLA 派生）的独立所有权，导出时支持「合并：手写置顶 + 证据附录」「仅手写」「仅派生」三种模式，写盘遵循排他新建原则。

7. **全链路可观测性与排障规范**
   - 确立基于 `op_id` 的结构化日志（`tracing` JSONL）、`thiserror` 强类型 `ErrorCode`、外部接口 Trait 录制/回放（Golden Fixtures）、SQLite 显式任务状态机以及一键脱敏自检命令 `rla doctor`。

## 后果

### 正面后果

- 产品定位与核心代码结构彻底对齐：RLA 成为统领 Zotero、Obsidian、Notion 与多模式 AI 的独立科研工作台。
- 前台交互（Field 卡片工作台、全局 AI 助手、书桌在读、托盘 AI 篮子、多格式导出）大幅去重去硬核，同时底层依然保有 P0–P5 确立的四段式写入安全与可恢复资产。
- 8-crate 架构使 UI 技术栈切换（Tauri 2 → GPUI）与核心业务逻辑完全解耦，单测与 CLI 回放可脱离桌面窗口独立运行。

### 成本与限制

- M1–M2 阶段已安装 `rustc 1.100.1`、`cargo 1.100.1`（`stable-x86_64-pc-windows-msvc`）与 VS 2022 C++ Build Tools（MSVC `14.44.35207`），完成无头 8-crate 核心（17/17 测试通过）与 Tauri 2 + 离线 `pdfjs-dist 6.5.438` 桌面端构建（采用显式 TypeScript/Rust Typed IPC 替代预发布 `tauri-specta`，无 localhost 端口）；交互式桌面窗口实机视觉检查、真实同步连接器与 GPUI 阶段待按 M2 人工目视验收及 M3–M5 里程碑推进并分别验收。
- Tauri 2 阶段仍需维护极简前端视图与 PDF.js 集成，需严格约束前端只做展示与状态订阅，防止业务逻辑泄漏到 TypeScript 层。

## 依据与参考

- [独立 Rust 工作台架构与工程设计](../RUST_WORKBENCH_DESIGN.md)
- [Rust Cargo Workspace 说明](../../rust/README.md)
- [P1 隔离工作台决策](0010-isolated-workbench.md) · [P2 可恢复导入决策](0011-recoverable-intake.md) · [生成笔记所有权决策](0009-generated-note-verification.md) · [受限桥接决策](0018-restricted-workbench-bridge.md)
- Incipit 架构参考：`caelyreth/incipit`（纯原生本地优先 SQLite 工作区、Field/Desk/Tray 空间组织、Markdown/PDF 多格式导出与崩溃恢复理念）
