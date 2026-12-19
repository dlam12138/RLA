# RLA Rust Workspace (`rust/`)

本目录承载 RLA 的 **8-crate 无头核心** 与 **Tauri 2 桌面端**，落实 [ADR-0021](../docs/adr/0021-standalone-rust-workbench.md) 与 [工程设计文档](../docs/RUST_WORKBENCH_DESIGN.md)。

## 分层目录结构

```text
rust/
├── Cargo.toml                  # Workspace 根清单（resolver = "2"，AGPL-3.0-only）
├── crates/
│   ├── rla-domain/             # 纯领域类型、策略契约、Proposal、ErrorCode（零 IO）
│   ├── rla-storage/            # bundled rusqlite WAL/FTS5、写前快照与 Schema 守卫
│   ├── rla-gateway/            # 前轻后重写入网关：备份快照 -> 对账 -> 一键撤销
│   ├── rla-pdf/                # PDF 提取与双栏版面恢复抽象
│   ├── rla-ai/                 # 多文献联合分类防碎片化引擎（编译期仅依赖 rla-domain）
│   ├── rla-connectors/         # Zotero Local API / Obsidian / 多格式导出器
│   ├── rla-app/                # 无头应用门面（Command -> Event），隔离 GUI 细节
│   └── rla-cli/                # 极薄 CLI 与 `doctor` 环境体检入口
└── apps/
    └── desktop/                # Tauri 2 + 显式 Typed IPC + 离线 PDF.js 桌面端
```

## 编译期防越权规则

1. `rla-ai` **仅依赖** `rla-domain`，在编译期不可见 `rla-storage` 写方法与 `rla-connectors` 写方法；AI 只能产出 `Proposal`。
2. 所有文件或库变更经由 `rla-gateway` 完成快照、对账与 `op_log` 登记，支持一键撤销。
3. 展示层（`apps/desktop`）通过 `rla-app::WorkbenchApp::dispatch` 与受限 IPC 通信，不直接触碰 SQLite。

## 本地验证与 CLI 示例

```bash
cargo test --manifest-path rust/Cargo.toml --workspace --locked
cargo clippy --manifest-path rust/Cargo.toml --workspace --all-targets -- -D warnings

# 在独立临时目录演练无头 CLI
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- init --workspace /tmp/rla-demo
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- doctor --workspace /tmp/rla-demo
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- search --workspace /tmp/rla-demo --query '$in:inbox'
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- organize-inbox --workspace /tmp/rla-demo --apply
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- history --workspace /tmp/rla-demo
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- undo --workspace /tmp/rla-demo --op-id <OP_ID>
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- export --workspace /tmp/rla-demo --format markdown --ownership merged --output /tmp/rla-demo-export.md
```
