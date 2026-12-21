# RLA 独立 Rust 桌面端（`rust/apps/desktop`）— Tauri 2 + v3 工作台

本模块采用 **Tauri 2（`tauri 2.13.1` + `tauri-plugin-dialog 2.9.0` + `tauri-plugin-process 2` + 桌面端 `tauri-plugin-updater 2`）+ 模块化 TypeScript 前端 + 离线 `pdfjs-dist 6.5.438` + 内置 SIL OFL-1.1 可变字体包**，实现 [独立 Rust 架构设计](../../../docs/RUST_WORKBENCH_DESIGN.md#7-桌面端架构与-pdfjs-边界) 中定义的前后端分离架构。

## 核心能力与边界

1. **跨平台原生窗口、原创 Liquid Glass 图标与融合阅读顶栏**：
   - Windows / Linux 在 `tauri.conf.json` 保持 `decorations: false` 右侧控制按钮与 8 向缩放边框。
   - macOS 通过 `tauri.macos.conf.json` 自动合并启用 `decorations: true`、`titleBarStyle: "Overlay"`、`hiddenTitle: true` 与 `trafficLightPosition: { x: 18, y: 26 }`，获得原生圆角窗口、原生阴影、原生边缘缩放与原生 AppKit 交通灯（`src/views/windowChrome.ts` 与 `src/styles/window-chrome.css` 在原生 Tauri macOS 下设置 `data-native-window-chrome="true"` 隐藏重复 HTML 三键与缩放手柄，并预留 `92px` 拖拽/顶栏避让；浏览器预览模式回退「红 → 黄 → 绿」三键）。
   - 内置严格 CSP（零外部 HTTP/CDN 字体请求）与跨平台图标集（`AppIcon.icon`、`Assets.car`、`Info.plist` `CFBundleIconName=AppIcon`、`128x128@2x.png`、`icon.icns`、`icon.ico`）。
2. **全局界面字号缩放（12–20 px）与快捷控制**：
   - 通过 `--ui-size`（`12–20 px`）与 `--ui-scale`（`uiSize / 14`）统一驱动 CSS 与内联 `calc(<N>px * var(--ui-scale, 1))`；原生窗口交通灯、独立打印 HTML 导出与 PDF.js `.textLayer` 保持不受影响。
   - 设置「外观与排版」提供 `12–20 px` 滑块、`紧凑 12 / 标准 14 / 舒适 16 / 大字 18 / 特大 20` 五档预设按钮与即时草稿预览，同时支持全局快捷键 `Cmd/Ctrl +`、`Cmd/Ctrl -`、`Cmd/Ctrl 0`（在输入框与弹窗外生效）。
3. **空白默认真实工作区、`Documents/RLA` 与 Typed IPC**：
   - Windows 与 macOS 默认置于用户「文档」目录下的 `RLA` 文件夹（经 `active-workspace.json` 在重启后保持用户选择）。新建工作区默认保持 `0` 篇文献与基础 `待整理` 专题，同时保留可撤销的 `载入示例文献` 入口（`load_demo_data`）。
   - SQLite 采用 Schema v2（11 张表），前后端经 `src/ipc.ts` 的 53 个 `#[tauri::command]` 与 `acp://stream`、`sidecar://install-progress`、`translator://progress` 事件强类型通信，工作区核心不启动 HTTP 服务。
4. **v3 连续画布、Zotero 10 只读导入、流式 ACP 与本机加密凭据**：
   - 四边空间导航（`文献库` / `待整理` / `在读` / `精读`）、四角文献卡、3 列工具箱、5 栏设置与工作区体检、阅读统计与热力图、可停靠右侧或底部的 Agent 对话台，以及阅读页 `笔记与摘要 | AI 伴读` 双标签侧栏。
   - `src-tauri/src/zotero.rs` 自动探测本机 Zotero 监听回环端口与 `23119`；`src-tauri/src/acp.rs` 复用 `AcpSessionManager` 常驻会话（内置 `dsh`、`claude`、`codex`、`gemini` 4 套适配器与托管探测），严禁外发 `handwritten_note` 与原始 PDF 字节；`src-tauri/src/secrets.rs` 使用 Win32 DPAPI（Unix 回退 `0600`）加密保存 API Key；`src-tauri/src/diagnostics.rs` 默认开启逐会话脱敏日志与排他导出。
5. **多页连续 PDF 阅读与双语对照 Sidecar**：
   - 打包 5 套 SIL OFL-1.1 离线可变字体（`220` 枚 `.woff2`）；`src/pdf_viewer.ts` 支持多页懒加载滚动、`pdfjsLib.TextLayer` 划词选区、归一化 `[0..1]` 4 色持久高亮、`适宽`缩放、`抓手`平移与 `Ctrl/Cmd + 滚轮` 缩放。
   - `双语对照`支持`双栏 | 仅译文 | 仅原文`切换与中线拖拽调宽；`src-tauri/src/translator.rs` 与 `src-tauri/src/acp_bridge.rs` 支持独立子进程接入 `pdf2zh_next` / `pdf2zh`（包括系统代理、加速镜像、本地 ZIP 导入与仅绑定 `127.0.0.1:0` 的一次性 Token ACP 回环桥）。
6. **跨平台兼容层、签名应用内更新与 CI**：
   - `src-tauri/src/proc_util.rs` 提供 Windows/Unix 进程树终止与系统代理探测（Windows HKCU、macOS `scutil --proxy`、Linux `gsettings`）；`translator.rs` 在非 Windows 环境禁用 `win64` 便携包下载并引导使用 `pypi-venv` 或导入本地 ZIP。
   - 应用内更新（`src/updater.ts` + `tauri-plugin-updater` + `tauri-plugin-process`）指向 GitHub Releases `latest.json` 并执行本地 Ed25519 验签；默认开启 `check_updates_on_startup`（启动 2 秒后静默检查，仅在发现新版时弹出 toast 引导至「设置 · 关于」，不自动下载或重启；可随时关闭以保持启动阶段零更新联网）。`tauri.conf.json` 默认保持 `bundle.createUpdaterArtifacts: false` 以兼容无私钥本地构建，签名发版时叠加 `tauri.updater.conf.json`。
   - 仓库提供手动触发（`workflow_dispatch`）的 [desktop-cross-platform.yml](../../../.github/workflows/desktop-cross-platform.yml)（覆盖 `windows-2025`、`macos-15`、`ubuntu-24.04`）与发版流水线 [release.yml](../../../.github/workflows/release.yml)（配置 `TAURI_SIGNING_PRIVATE_KEY` Secret 后自动生成 `.sig`、macOS `.app.tar.gz` 与 `latest.json`）。

## 构建与运行验证

在仓库根目录执行：

```bash
# 1. 安装依赖并构建离线前端（生成 dist/ 与本地 WOFF2 字体及 pdf.worker）
npm --prefix rust/apps/desktop ci
npm --prefix rust/apps/desktop run typecheck
npm --prefix rust/apps/desktop run build

# 2. 验证 Rust 无头工作区与 Tauri 桌面宿主
cargo test --manifest-path rust/Cargo.toml --workspace --locked
cargo clippy --manifest-path rust/Cargo.toml --workspace --all-targets -- -D warnings

cargo test --manifest-path rust/apps/desktop/src-tauri/Cargo.toml
cargo clippy --manifest-path rust/apps/desktop/src-tauri/Cargo.toml --all-targets -- -D warnings

# 3. 构建原生桌面应用安装包（默认无需签名私钥）
npm --prefix rust/apps/desktop run tauri -- build

# 4. 可选：构建带 Ed25519 更新签名的发版包（需先设置 TAURI_SIGNING_PRIVATE_KEY）
npm --prefix rust/apps/desktop run tauri -- build --config src-tauri/tauri.updater.conf.json
```
