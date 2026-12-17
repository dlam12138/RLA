# 独立 Rust 桌面端（`rust/apps/desktop`）— Tauri 2 + v3 工作台

> [!NOTE]
> **Phase R1 + R2 构建与核心验证通过（2026-12-17）**：`npm run typecheck`（0 错误）、`npm run build`（44 个模块，220 个离线 WOFF2 字体子集，`dist/` 总计 `12.78 MB`，0 个外部 CDN 匹配）、Rust 无头核心 `cargo test --workspace --locked`（19/19）与 `cargo clippy --workspace --all-targets -- -D warnings`（0 警告）、`src-tauri` `cargo test`（2/2）与 `cargo build`（产出 `target/debug/rla-desktop.exe`），以及无头 Edge SwiftShader WebGL2 验证（0 控制台/页面/外链错误、等宽校验与 PDF.js 画布渲染）均已通过。交互式桌面窗口拖拽、缩放及本地系统对话框体验待实机启动 `rla-desktop.exe` 目视核验。

本模块采用 **Tauri 2（`tauri 2.13.1` + `tauri-plugin-dialog 2.9.0`）+ 模块化 TypeScript 前端 + 离线 `pdfjs-dist 6.5.438` + 内置 SIL OFL-1.1 可变字体包**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-双阶段-ui-演进与-pdfjs-pdfium-边界) 中定义的前后端分离架构。

## 核心能力与边界

1. **无边框自定义窗口**：`tauri.conf.json` 设置 `decorations: false` 与严格 CSP（无外部 HTTP/CDN 字体请求），搭配 `capabilities/default.json` 中 8 项窗口控制权限，在 `src/views/windowChrome.ts` 与 `src/styles/window-chrome.css` 实现顶部透明拖拽栏、单色三键及 8 向窗口缩放边框。
2. **Schema v2 与 Typed IPC**：工作区默认位于 `workbench-v2`，SQLite 升级至 Schema v2（11 张表，含层级专题、`in_reading`/`in_deep_read`、高亮标注、阅读时长记录、偏好设置与 `translation_jobs`）；旧版 v1 工作区需由用户确认后经 `upgrade_workspace_v1_to_v2` 先生成 `.bak` + `.sha256` 备份再迁移。前端 `src/ipc.ts` 通过 25 个 `#[tauri::command]` 与 Rust 控制器通信，不启动本地 HTTP 端口。
3. **v3 连续画布与视觉引擎**：`src/views/` 与 `src/renderers/` 提供主舞台四边导航（`文献库`/`待整理`/`在读`/`精读`）、3 列等宽工具箱（导出中心、阅读热力图、操作历史与撤销、视觉主题）、5 栏设置面板（外观预设与自定义本地媒体、Agent 配置、Phase R4 独立 Sidecar 翻译预留接口、存储体检及关于）与 4 步首次引导，支持 9 套主题及软件 WebGL 帧率/密度保护。
4. **离线字体与 PDF 阅读骨架**：通过 `@fontsource-variable/*` 直接打包 `Source Serif 4`、`Noto Serif SC`、`Noto Sans SC`、`Geist` 与 `JetBrains Mono` 的 WOFF2 子集；阅读工作台内保留现有 `src/pdf_viewer.ts` 单页渲染骨架、手写笔记持久化与三模式切换，多页连续文本选区与 Sidecar 翻译进程按计划留在 Phase R3 / R4 交付。

## 构建与运行验证

```powershell
# 1. 安装依赖并构建离线前端（生成 dist/ 与本地 WOFF2 字体及 pdf.worker）
cd E:\RLA\rust\apps\desktop
npm install
npm run typecheck
npm run build

# 2. 验证 Rust 无头工作区与 Tauri 桌面宿主并生成 rla-desktop.exe
cd E:\RLA\rust
cargo test --workspace --locked
cargo clippy --workspace --all-targets -- -D warnings

cd E:\RLA\rust\apps\desktop\src-tauri
cargo test
cargo clippy --all-targets -- -D warnings
cargo build

# 3. 启动桌面应用
.\target\debug\rla-desktop.exe
```
