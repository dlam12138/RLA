# Phase 1 Desktop Shell (`rust/apps/desktop`) — Tauri 2 + PDF.js

阶段一桌面展示壳采用 **Tauri 2 + 极简 WebView2 前端 + 本地打包 PDF.js**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-双阶段-ui-演进与-pdfjs-pdfium-边界) 中规定的前后端边界。

## 架构边界

1. **零业务逻辑前端**：前端仅负责 Field 卡片布局、Global AI 对话流、书桌/托盘状态渲染与 PDF.js 页面显示；禁止在前端存放数据库逻辑、Zotero/Notion 请求或直写硬盘代码。
2. **Typed IPC（无 localhost 端口）**：通过 `tauri-specta` 从 `rla-app` 的 `AppCommand` 与 `AppEvent` 自动导出 TypeScript 调用绑定，不开放任何本地 HTTP 端口。
3. **PDF 协同阅读**：前端加载本地离线打包的 `pdfjs-dist` 渲染学术 PDF 并处理划词选区；Rust 端 `rla-pdf` 负责页面文本索引、双栏版面恢复与页码/证据锚点定位。
4. **笔记导出**：调用 `rla-app` 下发的导出指令，由 Rust 端以排他新建方式写盘或拉起系统原生保存对话框。

## 待安装依赖清单（进入 M2 阶段后）

- Rust 工具链（`rustup` / `rustc` / `cargo`）与 Windows WebView2 运行时
- `tauri = "2"`、`tauri-specta`、`specta`（在 `apps/desktop/src-tauri/Cargo.toml` 引入，**不污染无头 `crates/`**）
- Node 前端构建链与离线打包版 `pdfjs-dist`
