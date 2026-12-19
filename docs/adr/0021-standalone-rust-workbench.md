# ADR-0021 独立 Rust 科研文献工作台

## 状态

Accepted（已收口为纯 Rust 8-crate 无头核心 + `rust/apps/desktop` Tauri 2 唯一桌面主线；早期 Python/Obsidian 过渡原型与 `gpui-future` 实验目录已清理移除，在 Windows x64 与 macOS `arm64` 完成编译、单测与原生窗口核验。）

## 背景

RLA 早期原型验证了本地清单核对、Zotero 10 Local API 限定读取、附件副本网关、SQLite 状态库兼容性门禁、页文本双栏提取与科研证据定位等核心理念。然而在桌面载体上，以笔记应用插件承载工作台存在三类结构性限制：

1. **宿主界面与会话限制**：受限于宿主叶片宽度与主题覆盖，难以承载双栏 PDF 研读、全局多文献 AI 协作与跨平台笔记导出。
2. **进程与工具调度割裂**：受限于插件沙箱，难以由工作台直接托管本地 AI 运行端、凭据加密存储或双语 PDF 渲染翻译引擎。
3. **跨应用定位倒置**：产品目标是让 RLA 作为中心文献工作台连接上游文献库（Zotero）和下游多端笔记工具（Obsidian 及标准本地导出），而非寄生于单一笔记应用内部。

## 决定

1. **确立 `rust/` 为唯一核心与桌面端主线**
   - 根目录以 `rust/` 承载 8-crate Cargo Workspace 与 Tauri 2 桌面端（见 [rust/README.md](../../rust/README.md)）。
   - 历史 Python CLI、Obsidian 过渡插件与 `gpui-future` 实验分支已在公开前清理移除，保持仓库边界清晰简洁。

2. **采用 Tauri 2 + 离线 PDF.js 作为桌面主线**
   - 全部核心业务、文件读写、SQLite、Zotero/Obsidian 适配器、AI 调度与写入网关均在 Rust 进程运行；模块化 TypeScript 前端负责展示与离线 `pdfjs-dist` 阅读层，前后端通过显式 Typed IPC 通信，**不监听面向工作区的 HTTP 端口**。
   - 窗口体验对齐平台原生习惯：macOS 通过 `tauri.macos.conf.json` 启用原生圆角、`Overlay` 透明标题栏与 AppKit 交通灯；Windows / Linux 保持轻量无边框控制栏。

3. **8-Crate 严格单向解耦与编译期防越权**
   - 核心 crate 划分为 `rla-domain`、`rla-storage`、`rla-gateway`、`rla-pdf`、`rla-ai`、`rla-connectors`、`rla-app` 与 `rla-cli`。
   - **编译期安全边界**：`rla-ai` 在 `Cargo.toml` 依赖图中仅依赖 `rla-domain`，在类型系统层面只能输出 `Proposal`，无法绕过网关直接修改本地文件、SQLite 或外发云端请求。

4. **多文献联合上下文与防碎片化 AI 分类策略**
   - 采用**封闭稳定主分类表（Closed Taxonomy）+ 纳入准则 + 代表文献（Exemplars）+ 自由 `#标签` + 聚类阈值（`min_cluster_for_new_category = 3`）**。
   - 仅当未归档同类文献达到阈值时才提议新建主专题或分类重组。

5. **前轻后重的写入网关与一键撤销模型**
   - 普通本地写入通过对话内轻量提议卡片支持一键应用：后台网关按「写前 SQLite/文件快照 → 排他写入 → 读回核验 → 追加 `op_log`」执行，并提供随时可用的**一键撤销**与操作历史弹窗。
   - 涉及外发或覆盖操作时显式展开白名单与边界确认。

6. **多格式笔记导出与双所有权边界**
   - 支持导出 **Markdown（`.md`，含 YAML Frontmatter 与 `[[双链]]` / 标准链接选项）**、**暖纸排版打印版 HTML / 另存 PDF（`.html`）**、**BibTeX（`.bib`）** 与 **CSL JSON（`.json`）**。
   - 保留 `Handwritten/`（用户手写）与 `Generated/`（RLA 派生）的独立所有权，写盘遵循排他新建原则。

7. **全链路可观测性与脱敏诊断**
   - 采用基于 `op_id` 的结构化 JSONL 日志、强类型 `ErrorCode`、SQLite 显式状态机与 `rla doctor` 自检入口，日志导出前自动脱敏。

## 后果

### 正面后果

- 产品定位与代码结构彻底统一：单一纯 Rust + Tauri 2 仓库，易于构建、审计与开源协作。
- 前台静谧简洁，同时底层完整保留写前快照、SHA-256 对账、手写笔记隔离与一键撤销保证。
- 核心业务与 GUI 壳彻底解耦，无头测试与 CLI 可脱离桌面窗口独立运行。

### 成本与限制

- 桌面端仍需维护轻量 TypeScript 视图与离线 `pdfjs-dist` 集成，需约束前端仅做展示、排版与状态订阅，防止核心业务逻辑泄漏到前端层。
- 真实 Zotero 10 联调与外部双语翻译 Sidecar（如 `pdf2zh_next`）依赖目标环境安装，持续按独立进程边界维护。

## 依据与参考

- [独立 Rust 工作台工程设计](../RUST_WORKBENCH_DESIGN.md)
- [Rust Cargo Workspace 说明](../../rust/README.md)
- [架构概览](../../ARCHITECTURE.md)
- 设计灵感参考：`caelyreth/incipit`（本地优先 SQLite 工作区、静谧留白布局与多格式导出理念；RLA 未复制其源码、图标或品牌素材）
