# 独立 Rust 桌面端（`rust/apps/desktop`）— Tauri 2 + v3 工作台

> [!NOTE]
> **当前构建与核心验证通过（2026-12-19）**：`npm run typecheck`（`0` 错误）、`npm run build`（`50` 个模块、`220` 个离线 `.woff2` 字体子集、`dist/` 总计 `12.98 MB`、`ExternalCDNMatches=0`）、`cargo test --workspace --locked`（`21/21`）、`src-tauri` `cargo test`（`36` 通过、`0` 失败；`1` 项真机 `live_host_dsh_acp_handshake_smoke` 跳过未重跑）、工作区与 `src-tauri` 严格 `cargo clippy --all-targets -- -D warnings`（`0` 警告）、`.github/workflows/desktop-cross-platform.yml` PyYAML 语法校验、无头 Edge SwiftShader WebGL2 Playwright 扩展回归（`ALL_PLAYWRIGHT_CHECKS_PASSED`、`0` 控制台/页面/请求/外链错误，含模拟 macOS 交通灯顶栏避让校验、`kubai-design-tips` 8 项交互核验、8 种翻译后端与成本开关、阅读 Toast 避让/悬停暂停及 Rose Canvas 流式加载动画）均已通过，并已完成 `rla-desktop.exe` 重编验证（`33447936` 字节，SHA-256 `05fc78269f658c8d58282c7e065f41ef333ea0d03f9aea4061bcc902ea6c190e`）。macOS / Linux 真机编译与运行、实机 `pdf2zh_next` 调用真实 Key/ACP 订阅桥/免费后端翻译整篇 PDF、联网下载/取消 Sidecar 或安装 ACP 适配器（含 `gemini`），以及本机运行中 Zotero 10 联调待用户通过手动工作流或目标系统实机环境核验。

本模块采用 **Tauri 2（`tauri 2.13.1` + `tauri-plugin-dialog 2.9.0`）+ 模块化 TypeScript 前端 + 离线 `pdfjs-dist 6.5.438` + 内置 SIL OFL-1.1 可变字体包**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-双阶段-ui-演进与-pdfjs-pdfium-边界) 中定义的前后端分离架构。

## 核心能力与边界

1. **无边框自定义窗口、macOS 交通灯适配与阅读单行融合顶栏**：`tauri.conf.json` 设置 `decorations: false`、严格 CSP（无外部 HTTP/CDN 字体请求）与跨平台图标集（含 `128x128@2x.png`、`icon.icns`、`icon.ico`），搭配 `capabilities/default.json` 中 8 项窗口控制权限，在 `src/views/windowChrome.ts` 与 `src/styles/window-chrome.css` 按 `data-platform` 自动切换布局——Windows/Linux 保持右侧三键，macOS 将红黄绿圆点切至左侧并预留阅读顶栏避让空间，同时提供工作台顶部透明拖拽栏、阅读页单行 50px 融合顶栏及 8 向窗口缩放边框。
2. **空白默认真实工作区、`Documents/RLA` 与 Typed IPC**：Windows 与 macOS 均默认置于用户「文档」目录下的 `RLA` 文件夹（经 `active-workspace.json` 在重启后保持用户选择；切换目录时默认新建项目子文件夹并避免重复嵌套）。新建工作区默认保持 `0` 篇文献与仅基础`待整理`专题，同时在首次引导、`文献库`空态与工作区体检保留可撤销的`载入示例文献`入口（`load_demo_data`）。SQLite 采用 Schema v2（11 张表），旧版 v1 需用户确认经 `upgrade_workspace_v1_to_v2` 先备份后升级。前后端经 `src/ipc.ts` 的 53 个 `#[tauri::command]` 与 `acp://stream`、`sidecar://install-progress`、`translator://progress` 事件强类型通信，工作区核心不启动 HTTP 服务。
3. **v3 连续画布、四角文献卡与语义组件、Zotero 10 零配置导入、单篇/全库流式 ACP 与本机加密凭据**：`src/views/`、`src/renderers/` 与 `src/utils/uiComponents.ts` 提供四边空间导航（`文献库`/`待整理`/`在读`/`精读`）、固定四角定位文献卡（左上专题、右上行内状态选择器与收藏、作者首字母叠层头像组、左下圆点信号与右下频率分级按钮，工具栏内置已读进度条）、3 列等宽工具箱（`940 px`）、去框化 5 栏设置与工作区体检（3 列关键指标 + 覆盖率/日志缓冲进度条）、阅读统计一体式 KPI 与状态堆叠条、工作台可停靠右侧或底部加高（`min(58vh, 520px)`）的 Agent 对话台，以及阅读页默认聚焦当前在读文献的 `430 px` 扁平细线侧栏与 `AI 伴读` 面板（`笔记与摘要 | AI 伴读` 双标签切换、XSS 安全 Markdown 渲染、`停止`/`新建对话` 重置与简洁模型标签格式化）。`src-tauri/src/zotero.rs` 自动探测本机 Zotero 监听回环端口与 `23119` 并结合 `/connector/ping` 区分禁用状态；`src-tauri/src/proc_util.rs` 与 `src-tauri/src/acp.rs` 自动感知系统代理、复用 `AcpSessionManager` 常驻会话（内置 `dsh`、`claude`、`codex`、`gemini` 4 套适配器与托管探测，单篇上下文含作者、DOI、关键词、2400 字符摘要与核验指标）、实时下发 `configOptions`，严禁外发 `handwritten_note` 与原始 PDF 字节；`src-tauri/src/secrets.rs` 使用 Win32 DPAPI（Unix 回退 `0600`）加密保存 API Key；`src-tauri/src/models.rs` 经代理感知的 `curl -K -` 同步 `/models`；`src-tauri/src/diagnostics.rs` 默认开启逐会话 `<workspace>/logs/session-current.jsonl` 9 模块脱敏记录与排他导出。
4. **多页连续 PDF 阅读、高倍平移与纯译文 / 双语对照**：通过 `@fontsource-variable/*` 直接打包 5 套 SIL OFL-1.1 离线可变字体；`src/pdf_viewer.ts` 与 `src/views/reading.ts` 实现多页懒加载滚动、`pdfjsLib.TextLayer` 划词选区、归一化 `[0..1]` 4 色持久高亮与注释 Popover；支持`适宽`缩放、`抓手`（按住空格/中键）拖拽平移、`Ctrl/Cmd + 滚轮`锚定缩放与纵横双向同步滚动；`双语对照`支持`双栏 | 仅译文 | 仅原文`切换与中线拖拽调宽，`原文 + 笔记`支持直接切看`译文`；`src-tauri/src/translator.rs` 与 `src-tauri/src/acp_bridge.rs` 支持系统代理/国内镜像/GitHub 直连与本地 ZIP 导入 PDFMathTranslate（`v1.9.11` / `pdf2zh-next`），按「订阅与免费」（`acp` 回环桥、`ollama`、`siliconflowfree`、`google`、`bing`）与「按量 API」（`deepseek`、`openai`、`deepl`）两组提供后端选择，默认开启 `--no-auto-extract-glossary` 与 DeepSeek 官方端点 `--deepseek-thinking-mode disabled`（并推荐 `deepseek-chat` 降低成本）；`acp` 模式在单篇翻译期间启动仅绑定 `127.0.0.1` 临时端口、一次性随机 Bearer Token（仅经环境变量注入、不入命令行、`NO_PROXY` 合并回环地址）、`mcpServers: []`、拒绝工具权限请求且每 16 段轮转会话的 OpenAI 兼容回环桥（复用用户本机 CLI 订阅额度），并经 `translator://progress` 与 `cancel_paper_translation` 提供阶段进度与随时取消；同时精确区分 `pdf2zh_next`（2.x）与旧版 `pdf2zh` 参数、后台线程并发排空 `stdout`/`stderr` 防管道死锁并在失败时脱敏回传原因。前端同步落地 `kubai-design-tips` 8 项交互整改（Toast 避让/悬停暂停/原地撤销、侧栏悬停意图、Rose 曲线 Canvas 加载器、流式 Markdown 补全与防抢滚、结构化空态、PDF 文档骨架、`role="switch"` 与统一缓动令牌）并修复 `pdf_viewer.ts` 快速缩放渲染竞态与 `.agent-feed` 底部对话台折叠问题（`rust/apps/gpui-future` 与 `Research-Library-Automation-Integrated/` 保持未改动）。
5. **macOS / Linux 兼容层与手动跨平台 CI**：`src-tauri/src/proc_util.rs` 补齐 Unix 进程树清理（`ps`/`kill` 与 `pkill` 回退）、macOS `scutil --proxy` 与 Linux GNOME `gsettings` 系统代理探测；`translator.rs` 升级为跨平台 ZIP 解压（`unzip`/`python3 -m zipfile`/`ditto`/`bsdtar` + Unix 可执行位补权）并在非 Windows 下禁用 `win64` 便携包下载引导改走 `pypi-venv`；`zotero.rs` 支持非 Windows 探测 `zotero`/`zotero-bin` 并经 `lsof`/`ss` 动态解析回环监听端口。仓库根新增手动触发（`workflow_dispatch`）的 [跨平台构建与测试工作流](../../../.github/workflows/desktop-cross-platform.yml)（覆盖 `windows-2025`、`macos-15`、`ubuntu-24.04`，含可选 `build_bundle` 打包与 Unix Python 核心单测）；托管运行须另行授权触发。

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
