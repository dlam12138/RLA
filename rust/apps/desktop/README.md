# 独立 Rust 桌面端（`rust/apps/desktop`）— Tauri 2 + v3 工作台

> [!NOTE]
> **当前构建与核心验证通过（2026-12-17）**：`npm run typecheck`（0 错误）、`npm run build`（46 个模块，220 个离线 WOFF2 字体子集，`dist/` 总计 `12.85 MB`，0 个外部 CDN 匹配）、Rust 无头核心 `cargo test --workspace --locked`（21/21）与 `cargo clippy --workspace --all-targets -- -D warnings`（0 警告）、`src-tauri` `cargo test`（11/11，含模拟 Zotero Local API 端到端测试、模拟 Sidecar 翻译进程测试与真实子进程 ACP JSON-RPC 2.0 握手问答测试）与 `cargo build`（产出 `target/debug/rla-desktop.exe`），以及无头 Edge SwiftShader WebGL2 扩展验证（`ALL_PLAYWRIGHT_CHECKS_PASSED`，0 控制台/页面/外链错误，覆盖空白默认库、Zotero 预览弹窗选择导入、多页连续 PDF 渲染与 `TextLayer` 4 色持久高亮、双栏译文对照自适应缩放与 5 步引导）均已通过。实机桌面窗口操作及本机真实 Zotero 10 / 外部 Sidecar / 外部 ACP CLI 联调待用户启动 `rla-desktop.exe` 核验。

本模块采用 **Tauri 2（`tauri 2.13.1` + `tauri-plugin-dialog 2.9.0`）+ 模块化 TypeScript 前端 + 离线 `pdfjs-dist 6.5.438` + 内置 SIL OFL-1.1 可变字体包**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-双阶段-ui-演进与-pdfjs-pdfium-边界) 中定义的前后端分离架构。

## 核心能力与边界

1. **无边框自定义窗口**：`tauri.conf.json` 设置 `decorations: false` 与严格 CSP（无外部 HTTP/CDN 字体请求），搭配 `capabilities/default.json` 中 8 项窗口控制权限，在 `src/views/windowChrome.ts` 与 `src/styles/window-chrome.css` 实现顶部透明拖拽栏、单色三键及 8 向窗口缩放边框。
2. **空白默认真实工作区、`Documents/RLA` 与 Typed IPC**：Windows 与 macOS 均默认置于用户「文档」目录下的 `RLA` 文件夹（经 `active-workspace.json` 在重启后保持用户选择；切换目录时默认新建项目子文件夹并避免重复嵌套）。新建工作区默认保持 `0` 篇文献与仅基础`待整理`专题，同时在首次引导、`文献库`空态与工作区体检保留可撤销的`载入示例文献`入口（`load_demo_data`）。SQLite 采用 Schema v2（11 张表），旧版 v1 需用户确认经 `upgrade_workspace_v1_to_v2` 先备份后升级。前后端经 `src/ipc.ts` 的 36 个 `#[tauri::command]` 强类型通信，工作区核心不启动 HTTP 服务。
3. **v3 连续画布、Zotero 10 预览导入与真实 ACP 接入**：`src/views/` 与 `src/renderers/` 提供四边空间导航（`文献库`/`待整理`/`在读`/`精读`）、3 列等宽工具箱（`940 px`）、5 栏设置与底栏可收纳 Agent 面板（实时同步 5 档分格思考强度与模型列表）。`src-tauri/src/zotero.rs` 通过纯 `127.0.0.1` Local API v3 只读探测并弹出 `#zotero-import-modal` 供用户勾选专题、条目与 SHA-256 PDF 副本复制（不触碰 Zotero SQLite 与原库文件，保留已有手写笔记）；`src-tauri/src/acp.rs` 通过 stdio JSON-RPC 2.0 子进程握手拉取模型并回答问题，严禁将 `handwritten_note` 与原始 PDF 字节外发。
4. **多页连续 PDF 阅读与 Sidecar 双语翻译**：通过 `@fontsource-variable/*` 直接打包 5 套 SIL OFL-1.1 离线可变字体；`src/pdf_viewer.ts` 与 `src/views/reading.ts` 实现多页懒加载滚动、`pdfjsLib.TextLayer` 划词选区、归一化 `[0..1]` 4 色持久高亮与注释 Popover；`src-tauri/src/translator.rs` 按独立进程边界探测与运行 `pdf2zh_next` / `pdf2zh` / `babeldoc` 或用户自定义外部二进制，并在`双语对照`模式下提供双 PDF 自适应分栏缩放与同页同步滚动（`rust/apps/gpui-future` 与 `Research-Library-Automation-Integrated/` 保持未改动）。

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
