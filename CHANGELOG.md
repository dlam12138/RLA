# 变更记录

本文件记录 RLA 的主要变更历史。

## Unreleased

### 新增

- **全局界面字号缩放（12–20 px）**：新增 `--ui-scale`（基准 `14 px`）并联动转换 `v3.css` 与各视图内联字号（豁免 `window-chrome.css`、独立打印导出 HTML 与 PDF.js `.textLayer`）；设置「外观与排版」扩展 `12–20 px` 滑块、五档预设（`紧凑 12 / 标准 14 / 舒适 16 / 大字 18 / 特大 20`）、实时百分比与预览卡片缩放，并新增全局快捷键 `Cmd/Ctrl +` / `Cmd/Ctrl -` / `Cmd/Ctrl 0`（在输入框与弹窗外生效）。
- **双语 README 与展示资源**：重做仿 Incipit 极简风格的中文主 [README.md](README.md) 与英文 [README.en.md](README.en.md)，新增原创 `2400×800` 顶部横幅与精选界面预览图（`docs/assets/`）。
- **开源许可与品牌声明**：新增 verbatim `AGPL-3.0-only` [LICENSE](LICENSE) 与 [BRAND.md](BRAND.md)，并在 `rust/Cargo.toml`、全部 8 个成员 crate、`rust/apps/desktop/src-tauri/Cargo.toml` 及 `rust/apps/desktop/package.json` 中统一声明 `AGPL-3.0-only`。

### 清理与重构

- **转型为纯 Rust + Tauri 2 公开仓库**：移除历史 Python 核心与测试（`src/`、`tests/`、`scripts/`、`requirements/`、`pyproject.toml`）、过渡期 Obsidian 插件（`obsidian/`）、`rust/apps/gpui-future/`、旧 Windows Python CI 工作流、`API.md`、`docs/audits/`、`docs/prototypes/`、P0–P5 过程文档及 `docs/adr/0001–0020`，并精简 `.gitignore` 与 [desktop-cross-platform.yml](.github/workflows/desktop-cross-platform.yml)（移除 `python-core-unix` 作业）。
- **清理个人路径与默认配置**：移除 `obsidian_vault` 的个人默认路径（改为 `""` + `~/Vault/RLA/Generated` 占位提示），精简并重写 [AGENTS.md](AGENTS.md)、[ARCHITECTURE.md](ARCHITECTURE.md)、[CONTRIBUTING.md](CONTRIBUTING.md)、[rust/README.md](rust/README.md)、[rust/apps/desktop/README.md](rust/apps/desktop/README.md)、[docs/adr/README.md](docs/adr/README.md)、[ADR-0021](docs/adr/0021-standalone-rust-workbench.md) 与 [docs/RUST_WORKBENCH_DESIGN.md](docs/RUST_WORKBENCH_DESIGN.md)。

### 近期桌面端里程碑

- **原创 V1 单色图标与 macOS `arm64` 原生圆角窗口**：完成《驾驶我的车》临海夜读空书桌灵感原创图标（`AppIcon.icon`、`Assets.car`、`icon.icns`、`icon.ico` 与 `Info.plist`）；新增 `tauri.macos.conf.json` 启用原生圆角窗口、`Overlay` 透明标题栏与 AppKit 交通灯（`x:18, y:26`，`92px` 顶栏避让）；修复 `lib.rs` `build_tauri_context()` 与 `secrets.rs` Unix Clippy 警告。
- **macOS / Linux 兼容层与手动跨平台 CI**：补齐 Unix 进程树终止、macOS `scutil --proxy` / Linux `gsettings` 代理探测、跨平台 ZIP 解压与非 Windows `win64` 门控、Unix Zotero 监听端口发现，以及手动触发（`workflow_dispatch`）的三平台工作流。
- **体验升级、ACP 托管与本地加密凭据**：上线 `kubai-design-tips` 交互整改、`pdf2zh_next` / `ACP` 本机回环翻译桥、省钱开关、4 套 ACP 适配器与常驻会话管理器、Windows DPAPI / Unix `0600` 密钥加密存储、Zotero 10 零配置探测及逐会话脱敏诊断日志。
- **Phase R1 + R2 与 M1/M2**：完成 8-crate Rust Workspace（SQLite WAL + FTS5 Schema v2、写前快照与一键撤销网关、防碎片化 AI 分类）与 Tauri 2 + 离线 `pdfjs-dist`（5 套 SIL OFL-1.1 可变字体 / `220` 枚 `.woff2`）+ 9 套 WebGL2/Canvas2D 视觉主题桌面端。

> 早期 P0–P5 Python/Obsidian 探索阶段的历史记录仍可通过 Git 提交历史查阅。
