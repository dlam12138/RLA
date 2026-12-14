# Phase 1 Desktop Shell (`rust/apps/desktop`) — Tauri 2 + PDF.js

> [!NOTE]
> **M2 构建与核心验证已通过（2026-12-14）**：本机 Windows x64（`rustc 1.100.1`、`cargo 1.100.1`、MSVC `14.44.35207`）已完成 `rla-desktop` 桌面构建与端到端控制器测试：`npx tsc --noEmit` 与 `npm run build`（离线打包 `pdfjs-dist 6.5.438` + `vite 8.4.3`，`dist/index.html` 零外部 HTTP/HTTPS 引用）通过；`src-tauri` 下 `cargo test` 2/2 通过（`desktop_controller_e2e_init_pdf_notes_classify_undo_export_and_doctor` 与 `embedded_frontend_assets_and_zero_dev_url_configured`，确认零 `devUrl` 并直接在 debug/release 产物中内嵌 `../dist`）、`cargo clippy --all-targets -- -D warnings` 零警告通过，并生成原生可执行文件 `src-tauri/target/debug/rla-desktop.exe`。交互式 GUI 窗口实机点击与 PDF 视觉检查待用户双击或命令行启动 `rla-desktop.exe` 目视核验。

阶段一桌面展示壳采用 **Tauri 2（`tauri 2.13.1` + `tauri-plugin-dialog 2.9.0`）+ 极简 WebView2 前端 + 本地离线打包 `pdfjs-dist 6.5.438`**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-双阶段-ui-演进与-pdfjs-pdfium-边界) 中规定的前后端边界。

## 架构边界

1. **零业务逻辑前端**：前端（`src/main.ts`、`src/pdf_viewer.ts`、`src/styles.css`）仅负责 Incipit 风格 Field 卡片布局、Inbox/Reading/Desk/Tray 分区、Global AI 检索与问答流及 PDF.js 画布渲染；禁止在前端存放数据库逻辑、外部同步请求或直写硬盘代码。
2. **Typed IPC（无 localhost 端口）**：由于当前 Rust 生态 `tauri-specta` 仍为预发布版本（`2.0.0-rc.30`），M2 采用显式强类型边界替代：`src-tauri/src/lib.rs` 中全部 15 个 `#[tauri::command]` 处理器（含通过 `tauri::ipc::Response` 零端口传输二进制 PDF 的 `read_pdf_bytes`）与前端 `src/ipc.ts` 中的 TypeScript 接口及 `invoke` 包装严格对齐，不开放任何本地 HTTP 端口，且通过独立 `[workspace]` 配置将 WebView 依赖隔离于无头 `rust/crates/*` 之外。
3. **离线 PDF 协同阅读**：前端加载本地打包的 `pdfjs-dist` 与本地 `pdf.worker.min.mjs` 渲染学术 PDF 并支持选区跳转/引用；Rust 端负责只读有界校验（非符号链接常规 `.pdf` 文件、`<= 64 MiB`、`%PDF-` 文件头验证）、示例两页演示 PDF 初始化及证据引用检索。
4. **笔记保存与多格式导出**：手写笔记、收藏标记、阅读状态与分类方案（含一键撤销）均持久化到 SQLite；导出支持调用系统原生文件保存对话框（`tauri-plugin-dialog`）并在 Rust 端以排他新建方式写入 Markdown / Print HTML / BibTeX / CSL JSON。

## M2 已锁定依赖与本地运行验证命令

- Rust 桌面宿主（`src-tauri/Cargo.toml`）：`tauri = "2"`（`2.13.1`）、`tauri-build = "2"`（`2.8.1`）、`tauri-plugin-dialog = "2"`（`2.9.0`）、`tracing` / `tracing-subscriber` JSONL 操作日志，共享无头 `rla-domain` / `rla-storage` / `rla-gateway` / `rla-app`
- 前端构建链（`package.json`）：`vite 8.4.3`、`typescript 7.0.2`、`pdfjs-dist 6.5.438`、`@tauri-apps/api`、`@tauri-apps/plugin-dialog`

```powershell
# 1. 构建离线前端（生成 dist/ 与本地 pdf.worker）
cd E:\RLA\rust\apps\desktop
npm install
npx tsc --noEmit
npm run build

# 2. 运行桌面控制器端到端测试、严格 Clippy 检查并构建原生 .exe
cd E:\RLA\rust\apps\desktop\src-tauri
cargo test
cargo clippy --all-targets -- -D warnings
cargo build

# 3. 启动桌面端（或直接运行生成的 target\debug\rla-desktop.exe）
.\target\debug\rla-desktop.exe
```
