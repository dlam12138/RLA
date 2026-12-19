# RLA 项目指令

## 目标与范围

- RLA 是基于 **Rust + Tauri 2** 的本地优先科研文献工作台，帮助用户在人工控制下整理文献、附件、高亮、笔记和阅读任务。
- 仓库以 `rust/` 为唯一主线实现：8 个无头核心 crate + `rust/apps/desktop` 桌面应用；[CLAUDE.md](CLAUDE.md) 仅通过 `@AGENTS.md` 导入本文件。
- 授权边界由用户任务决定；不要在未经确认时执行 `git commit`、`git push`、部署、删除用户资料或扩大外部访问范围。

## 当前事实与入口

- **许可与品牌**：源码采用 `AGPL-3.0-only`（[LICENSE](LICENSE)）；名称、图标与展示美术资源受 [BRAND.md](BRAND.md) 约束；内置 `@fontsource-variable/*` 字体遵循 SIL OFL-1.1。
- **核心与桌面端**：见 [ARCHITECTURE.md](ARCHITECTURE.md)、[rust/README.md](rust/README.md)、[rust/apps/desktop/README.md](rust/apps/desktop/README.md)、[docs/RUST_WORKBENCH_DESIGN.md](docs/RUST_WORKBENCH_DESIGN.md) 与 [ADR-0021](docs/adr/0021-standalone-rust-workbench.md)。
- **构建与验证**：精确命令见 [CONTRIBUTING.md](CONTRIBUTING.md)；变更记录见 [CHANGELOG.md](CHANGELOG.md)。
- **跨平台窗口约定**：Windows / Linux 保持 `tauri.conf.json` 的 `decorations: false`；macOS 通过 `tauri.macos.conf.json` 自动合并启用 `decorations: true`、`titleBarStyle: "Overlay"`、`hiddenTitle: true` 与原生 AppKit 交通灯（`trafficLightPosition: { x: 18, y: 26 }`）。
- **界面字号约定**：全局字号范围 `12–20 px`，通过 `--ui-size` 与 `--ui-scale`（基准 `14 px`）统一驱动 CSS 与内联 `calc(<N>px * var(--ui-scale, 1))`；不要改动 `window-chrome.css`、独立打印导出 HTML 或 PDF.js `.textLayer` 字号计算。

## 必须遵守的数据与安全约束

- 保留原始 PDF、补充材料和用户手写笔记（`Handwritten/` 与 `Generated/` 严格隔离），不得静默覆盖、移动或删除用户资料。
- 不直接读写 Zotero SQLite 数据库；Zotero 10 Local API 严格作为可选的只读回环连接器。
- `rla-ai` 在依赖图中**只能依赖 `rla-domain`**，不得在编译期可见存储写接口或外发连接器；所有变更必须经由 `rla-gateway` 快照、对账并支持撤销。
- 严禁外发 `handwritten_note`、原始 PDF 字节或明文凭据；API Key 使用系统加密存储（Windows DPAPI / Unix `0600`），日志输出前必须脱敏。
- 不引入外部字体 CDN 或无必要的第三方依赖；修改涉及隐私边界、安全策略或依赖图时须同步更新文档并明确说明。

## 协作与交付

- 修改前先运行 `git status --short --branch` 检查工作区状态。
- 变更后运行对应验证（前端 `typecheck` + `build`、Rust `--workspace` 与 `src-tauri` 的 `cargo test` 及 `clippy -D warnings`、必要时运行文档链接检查）。
- 交付时如实列出修改文件、实际执行的命令与结果、未运行项及剩余风险。
