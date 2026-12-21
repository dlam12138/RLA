# 架构概览

RLA 是一个纯 Rust + Tauri 2 的本地优先科研文献工作台，采用无头核心与桌面壳严格解耦的 8-crate Workspace 架构。

## 模块分层与依赖方向

```mermaid
flowchart TD
    ui["apps/desktop (Tauri 2 + TypeScript + PDF.js)"] --> app["rla-app (Command -> Event 门面)"]
    cli["rla-cli (CLI / doctor)"] --> app

    app --> gateway["rla-gateway (快照/对账/撤销)"]
    app --> ai["rla-ai (跨文献分类 / Proposal)"]
    app --> pdf["rla-pdf (提取/双栏版面抽象)"]
    app --> conn["rla-connectors (Zotero/Obsidian/导出)"]
    app --> storage["rla-storage (SQLite WAL/FTS5)"]

    gateway --> storage
    gateway --> conn
    gateway --> domain["rla-domain (纯领域类型/契约)"]
    ai --> domain
    pdf --> domain
    conn --> domain
    storage --> domain
```

| 模块 | 职责 |
| --- | --- |
| `rust/crates/rla-domain` | 领域模型、偏好设置（`AppPreferences`）、`Proposal`、强类型 `ErrorCode` 与策略契约（零 IO） |
| `rust/crates/rla-storage` | `rusqlite`（bundled SQLite WAL + FTS5）、只读 Schema 守卫、写前快照与 `op_log` |
| `rust/crates/rla-gateway` | 写前备份 → 排他落盘 → SHA-256 读回对账 → 一键撤销的唯一写入通道 |
| `rust/crates/rla-pdf` | PDF 页文本与双栏版面几何抽象 |
| `rust/crates/rla-ai` | 多文献联合分类与防碎片化聚类规则；**编译期仅依赖 `rla-domain`** |
| `rust/crates/rla-connectors` | Zotero 10 Local API 只读连接器、Obsidian 导出边界及 Markdown / HTML / BibTeX / CSL JSON 导出 |
| `rust/crates/rla-app` | 统一无头命令门面，隔离全部 GUI 与平台窗口细节 |
| `rust/crates/rla-cli` | 极薄命令行与 `doctor` 体检入口 |
| `rust/apps/desktop` | Tauri 2 宿主（`src-tauri`）、模块化 TypeScript UI、离线 `pdfjs-dist` 与 WebGL2/Canvas2D 视觉主题 |

## 关键架构不变量

1. **编译期防越权**：`rla-ai` 在 `Cargo.toml` 中仅依赖 `rla-domain`，无法直接访问文件系统、SQLite 写接口或外部网络，只能返回结构化 `Proposal`。
2. **显式 Typed IPC，零工作区 HTTP 服务**：桌面前端仅通过 `src/ipc.ts` 的 `#[tauri::command]` 与事件流通信；本机回环端口仅在用户启用 Zotero 只读探测或临时 ACP 翻译回环桥（绑定 `127.0.0.1:0` + 一次性随机 Bearer Token）时按需使用。
3. **双所有权边界**：用户手写笔记（`Handwritten/`）与系统派生内容（`Generated/`）保持隔离；`handwritten_note` 与原始 PDF 字节硬编码禁止经由 AI 或外发连接器离开本机。
4. **纯离线字体与严格 CSP**：通过 `@fontsource-variable/*` 本地打包 5 套 SIL OFL-1.1 可变字体（`220` 个 `.woff2`），构建产物零外部 CDN 请求。
5. **跨平台窗口与字体缩放**：
   - Windows / Linux 使用 `tauri.conf.json` 的 `decorations: false` 与自绘窗口控制栏。
   - macOS 自动合并 `tauri.macos.conf.json`，启用原生圆角窗口、`Overlay` 透明标题栏与原生 AppKit 交通灯，前端在 `data-native-window-chrome="true"` 下隐藏重复控件并预留 `92px` 避让。
   - 全局界面字号由 `--ui-size`（`12–20 px`）与 `--ui-scale`（`uiSize / 14`）统一缩放，不影响原生交通灯与 PDF.js `.textLayer`。
6. **凭据与诊断脱敏**：API Key 经系统加密保存（Windows DPAPI，Unix `0600` 凭据文件）；逐会话诊断日志在导出前自动剥离密钥与敏感字段。
7. **签名应用内更新通道**：桌面宿主通过 Tauri 2 官方 `tauri-plugin-updater` + `tauri-plugin-process` 读取 `https://github.com/dlam12138/RLA/releases/latest/download/latest.json`，对安装包执行本地 Ed25519（minisign）验签后才允许安装与重启；该通道仅拉取公开清单与安装包，绝不外发 `handwritten_note`、原始 PDF 或 API Key，且可在「设置 · 关于」关闭 `check_updates_on_startup` 实现启动零更新联网。

详见 [docs/RUST_WORKBENCH_DESIGN.md](docs/RUST_WORKBENCH_DESIGN.md) 与 [ADR-0021](docs/adr/0021-standalone-rust-workbench.md)。
