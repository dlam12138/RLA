# 独立 Rust 桌面端（`rust/apps/desktop`）— Tauri 2 + v3 工作台

> [!NOTE]
> **当前构建与核心验证通过（2026-12-18）**：`npm run typecheck`（0 错误）、`npm run build`（46 个模块，220 个离线 WOFF2 字体子集，`dist/` 总计 `12.89 MB`，0 个外部 CDN 匹配）、Rust 无头核心 `cargo test --workspace --locked`（21/21）与严格 Clippy（0 警告）、`src-tauri` `cargo test`（27 通过、0 失败；1 项真机 `live_host_dsh_acp_handshake_smoke` 跳过未在此次重跑）、`src-tauri` 严格 Clippy（0 警告）与 `cargo build`（产出 `target/debug/rla-desktop.exe`），以及无头 Edge SwiftShader WebGL2 扩展验证（`ALL_PLAYWRIGHT_CHECKS_PASSED`，0 控制台/页面/外链错误，52 个 IPC 命令）均已通过。联网安装 ACP 适配器、公网走代理/镜像下载 PDFMathTranslate、真实 API Key 跨重启自动回填并同步 `/models` 及本机运行中 Zotero 10 自动发现联调待用户在实机 `rla-desktop.exe` 中核验。

本模块采用 **Tauri 2（`tauri 2.13.1` + `tauri-plugin-dialog 2.9.0`）+ 模块化 TypeScript 前端 + 离线 `pdfjs-dist 6.5.438` + 内置 SIL OFL-1.1 可变字体包**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-双阶段-ui-演进与-pdfjs-pdfium-边界) 中定义的前后端分离架构。

## 核心能力与边界

1. **无边框自定义窗口**：`tauri.conf.json` 设置 `decorations: false` 与严格 CSP（无外部 HTTP/CDN 字体请求），搭配 `capabilities/default.json` 中 8 项窗口控制权限，在 `src/views/windowChrome.ts` 与 `src/styles/window-chrome.css` 实现顶部透明拖拽栏、单色三键及 8 向窗口缩放边框。
2. **空白默认真实工作区、`Documents/RLA` 与 Typed IPC**：Windows 与 macOS 均默认置于用户「文档」目录下的 `RLA` 文件夹（经 `active-workspace.json` 在重启后保持用户选择；切换目录时默认新建项目子文件夹并避免重复嵌套）。新建工作区默认保持 `0` 篇文献与仅基础`待整理`专题，同时在首次引导、`文献库`空态与工作区体检保留可撤销的`载入示例文献`入口（`load_demo_data`）。SQLite 采用 Schema v2（11 张表），旧版 v1 需用户确认经 `upgrade_workspace_v1_to_v2` 先备份后升级。前后端经 `src/ipc.ts` 的 52 个 `#[tauri::command]` 与 `acp://stream`、`sidecar://install-progress` 事件强类型通信，工作区核心不启动 HTTP 服务。
3. **v3 连续画布、Zotero 10 零配置导入、常驻流式 ACP、本机加密凭据与逐会话诊断**：`src/views/` 与 `src/renderers/` 提供四边空间导航（`文献库`/`待整理`/`在读`/`精读`）、3 列等宽工具箱（`940 px`）、5 栏设置与底栏可收纳 Agent 面板（实时流式输出、`停止` 中断、新建对话重置、常驻会话状态及简洁模型标签格式化）。`src-tauri/src/zotero.rs` 通过自动探测本机 Zotero 监听回环端口及 `23119`（`127.0.0.1` Local API v3 只读探测与 `/connector/ping` 状态指引，手动端口折叠于高级选项），打开 `#zotero-import-modal` 供用户勾选专题、条目与 SHA-256 PDF 副本复制（不触碰 Zotero SQLite 与原库文件，保留已有手写笔记）；`src-tauri/src/proc_util.rs` 与 `src-tauri/src/acp.rs` 自动感知 Windows/环境变量系统代理，实现 `AcpSessionManager` 常驻会话复用、`session/cancel` 无锁中断、完整 `configOptions`（模型 / 思考强度 / 安全模式）实时下发、`<app_config_dir>/acp-adapters/` 托管适配器安装（优先本地 `.bin` 再回退 `PATH`/`npx -y`），严禁将 `handwritten_note` 与原始 PDF 字节外发；`src-tauri/src/secrets.rs` 使用 Win32 DPAPI（Unix 回退 `0600` 文件）在 `<app_config_dir>/secrets.vault.json` 加密保存翻译与自定义模型 API Key；`src-tauri/src/models.rs` 维护 DeepSeek 预设并经代理感知的 `curl -K -` 同步 `/models`；`src-tauri/src/diagnostics.rs` 默认开启逐会话 `<workspace>/logs/session-current.jsonl` 9 模块脱敏记录与排他导出。
4. **多页连续 PDF 阅读与 Sidecar 双语翻译**：通过 `@fontsource-variable/*` 直接打包 5 套 SIL OFL-1.1 离线可变字体；`src/pdf_viewer.ts` 与 `src/views/reading.ts` 实现多页懒加载滚动、`pdfjsLib.TextLayer` 划词选区、归一化 `[0..1]` 4 色持久高亮与注释 Popover；`src-tauri/src/translator.rs` 支持通过系统代理/国内加速镜像（`gh-proxy.com`、`ghfast.top` 与清华 PyPI）/GitHub 直连或本地 ZIP 导入将 PDFMathTranslate `v1.9.11` / `pdf2zh-next` 下载校验至 `<app_config_dir>/sidecars`，经 `sidecar://install-progress` 推送进度/速率/ETA 并支持 `cancel_sidecar_install` 取消，按独立进程边界探测与运行 `pdf2zh_next` / `pdf2zh` / `babeldoc` 或自定义外部二进制，在`双语对照`模式下提供双 PDF 自适应分栏缩放与同页同步滚动（`rust/apps/gpui-future` 与 `Research-Library-Automation-Integrated/` 保持未改动）。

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
