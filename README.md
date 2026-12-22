<img width="2400" height="800" alt="RLA Workbench" src="docs/assets/header.jpg" />

### RLA

**Keep what you read.** 本地优先的科研文献库与 PDF 精读工作台，基于 Rust 与 Tauri 2 构建。

[English](README.en.md) · [架构](ARCHITECTURE.md) · [贡献与开发](CONTRIBUTING.md) · [设计文档](docs/RUST_WORKBENCH_DESIGN.md) · [品牌声明](BRAND.md) · [许可协议](LICENSE)

---

#### 核心特性

- **静谧书房与四边空间**：连续画布承载主页检索、`文献库` / `待整理` / `在读` / `精读` 四个贴边露白入口，以及无干扰全屏阅读工作台；默认内置草丝微风、潮涌海洋、墨池游鲤、晴日草地、流光渐变、静默暖纸与自定义本地图片/视频主题，支持日间、暗夜与跟随系统切换。
- **全局界面字号缩放（12–20 px）**：设置中提供 `12–20 px` 连续滑块、`紧凑 12 / 标准 14 / 舒适 16 / 大字 18 / 特大 20` 五档快捷预设与即时效果预览，同时支持全局快捷键 `Cmd/Ctrl +` / `Cmd/Ctrl -` / `Cmd/Ctrl 0`（不缩放原生交通灯与 PDF 正文文本层）。
- **原生窗口质感**：macOS 采用原生圆角窗口、透明 `Overlay` 标题栏与原生 AppKit 交通灯；Windows / Linux 保留轻量无边框窗口栏与 8 向缩放边框。
- **离线 PDF 精读与双语对照**：内置离线 `pdfjs-dist` 多页连续滚动阅读、划词 4 色高亮与注释、适宽缩放、抓手平移；可选通过独立子进程 Sidecar 接入双语对照翻译，支持 `双栏 | 仅译文 | 仅原文` 与双向同步滚动。
- **本地优先与双所有权**：全部文献、SQLite WAL/FTS5 索引、笔记与高亮保存在本地工作区（默认 `~/Documents/RLA`），离线可用且零外部字体 CDN 请求；严格隔离用户手写笔记（`Handwritten/`）与系统派生内容（`Generated/`），支持导出 Markdown、打印版 HTML/PDF、BibTeX、CSL JSON 及当前主题背景的高清 PNG 阅读简报（含软件图标与名称）。
- **可选 Zotero 10 只读连接、签名应用内更新与防越权 AI**：未安装 Zotero 也可完整使用；按需通过回环 `127.0.0.1` Local API 只读预览（默认过滤插件/占位记录）并复制导入 PDF。桌面端内置 `tauri-plugin-updater` + Ed25519（minisign）验签更新通道。AI 侧支持 ACP 本机代理（`dsh`、`claude`、`codex`、`gemini`）、本地模型或自定义兼容端点；`rla-ai` 在编译期仅依赖 `rla-domain`，所有变更只能产出 `Proposal` 并经写前快照网关执行，支持一键撤销。

#### 界面预览

| 首页工作台（macOS 原生窗口） | PDF 阅读与笔记侧栏 |
| :---: | :---: |
| ![RLA Home](docs/assets/screenshot-home.jpg) | ![RLA Reading](docs/assets/screenshot-reading.jpg) |

#### 架构概览

`rust/` 采用严格的 8-crate 单向无环分层架构，桌面壳（`rust/apps/desktop`）通过显式 Typed IPC 与核心通信，不启动面向工作区的 HTTP 服务：

```text
rust/
├── crates/
│   ├── rla-domain/       # 纯领域模型、错误码与策略契约（零 IO）
│   ├── rla-storage/      # SQLite (WAL / FTS5)、写前快照与 Schema 只读校验
│   ├── rla-gateway/      # 快照 → 写入 → SHA-256 对账 → 一键撤销网关
│   ├── rla-pdf/          # PDF 文本提取与双栏版面恢复抽象
│   ├── rla-ai/           # 跨文献防碎片化分类引擎（编译期仅依赖 rla-domain）
│   ├── rla-connectors/   # Zotero Local API / Obsidian / 多格式导出适配器
│   ├── rla-app/          # 无头应用门面（Command -> Event）
│   └── rla-cli/          # 轻量 CLI 与 `doctor` 自检入口
└── apps/
    └── desktop/          # Tauri 2 + 模块化 TypeScript + 离线 PDF.js 桌面端
```

详细设计与架构决策见 [ARCHITECTURE.md](ARCHITECTURE.md)、[docs/RUST_WORKBENCH_DESIGN.md](docs/RUST_WORKBENCH_DESIGN.md) 与 [ADR-0021](docs/adr/0021-standalone-rust-workbench.md)。

#### 本地开发

环境要求：Node.js 20+、Rust 1.85+（及对应平台 Tauri 2 依赖；macOS 需 Xcode Command Line Tools，Linux 需 `libwebkit2gtk-4.1-dev` 等系统库，详见 [CONTRIBUTING.md](CONTRIBUTING.md)）。

```bash
# 1. 安装并构建离线前端
npm --prefix rust/apps/desktop ci
npm --prefix rust/apps/desktop run typecheck
npm --prefix rust/apps/desktop run build

# 2. 运行无头 Rust 工作区测试与严格 Clippy
cargo test --manifest-path rust/Cargo.toml --workspace --locked
cargo clippy --manifest-path rust/Cargo.toml --workspace --all-targets -- -D warnings

# 3. 运行桌面端测试并打包
cargo test --manifest-path rust/apps/desktop/src-tauri/Cargo.toml
cargo clippy --manifest-path rust/apps/desktop/src-tauri/Cargo.toml --all-targets -- -D warnings
npm --prefix rust/apps/desktop run tauri -- build
```

#### 已使用的插件与生态组件

- **Tauri 2 官方插件**：`tauri-plugin-dialog` / `@tauri-apps/plugin-dialog`（本地文件/目录选择与排他保存对话框）、桌面端 `tauri-plugin-updater` / `@tauri-apps/plugin-updater`（基于 GitHub Releases `latest.json` 与 Ed25519 验签的应用内更新）、`tauri-plugin-process` / `@tauri-apps/plugin-process`（更新安装后安全重启）。
- **前端核心库**：`pdfjs-dist`（离线多页连续 PDF 渲染与文本选区层）、`@fontsource-variable/*`（本地打包 5 套 SIL OFL-1.1 可变字体包）。
- **Rust 存储引擎**：`rusqlite`（内嵌编译 SQLite WAL + FTS5 全文检索）。
- **可选外部独立子进程与协议**：`PDFMathTranslate`（`pdf2zh` / `pdf2zh-next` 独立 Sidecar 双语翻译进程）、ACP 适配器生态（`@deepseek-ai/dsh`、`@agentclientprotocol/claude-agent-acp`、`@agentclientprotocol/codex-acp`、`@google/gemini-cli`）、Zotero 7/10 只读回环 Local API v3。
- **交互与动效参考规范**：`kubai-design-tips`（[vibedesign.tips](https://vibedesign.tips) / [kubai087/vibedesign-skills](https://github.com/kubai087/vibedesign-skills)）。

#### 灵感与致谢

- **界面灵感与边界**：静谧留白主舞台、四边浮动卡片布局与中英文衬线双字槽排版灵感来自开源写作工作台 [caelyreth/incipit](https://github.com/caelyreth/incipit)。RLA 未复制 Incipit 的源码、官方图标或品牌素材。
- **图标灵感来源**：原创单色剪影应用图标（[AppIcon.icon](rust/apps/desktop/src-tauri/icons/AppIcon.icon/icon.json)）的临海夜读空书桌意象灵感源自滨口龙介执导电影《驾驶我的车》（ドライブ・マイ・カー），采用深炭底暖象牙白矢量与 Apple Icon Composer Liquid Glass 规格独立绘制。
- **动态视觉主题致谢**：`草丝微风` 与 `潮涌海洋` 致谢 [yusen-dev/living-ascii](https://github.com/yusen-dev/living-ascii)（MIT）；`墨池游鲤` 视觉灵感致谢 Kailash（`@kail_designs` · ASCII Magic）；`晴日草地 / 月下草坡` 致谢 Koshish Shrestha（[Desmosy/ranch-component](https://github.com/Desmosy/ranch-component)，MIT、[koshish.dev/ranch/leaf-shadow](https://koshish.dev/ranch/leaf-shadow)、[garden.koshish.dev](https://garden.koshish.dev)）与 Jony（`@JonyChen95`）。所有着色器与色板均为 RLA 独立编写。
- **离线开放字体（SIL OFL-1.1）**：桌面端通过 `@fontsource-variable/*` 本地打包 `Source Serif 4`、`Noto Serif SC`、`Noto Sans SC`、`Geist` 与 `JetBrains Mono`，无外部 CDN 请求。

#### 许可协议

- 源代码采用 **GNU Affero General Public License v3.0 only（`AGPL-3.0-only`）**，详见 [LICENSE](LICENSE)。
- **RLA** 名称、原创应用图标及仓库展示美术资源（`rust/apps/desktop/src-tauri/icons/`、`docs/assets/`）保留全部权利，分发修改版时请遵守 [BRAND.md](BRAND.md) 更换名称与图标。
- 内置离线字体遵循各自 **SIL Open Font License 1.1** 许可。
