# RLA Independent Rust Workbench (`rust/`)

本目录承载面向独立桌面文献工作台的 **Rust Cargo Workspace**，落实 [ADR-0021](../docs/adr/0021-standalone-rust-workbench.md) 与 [工程设计文档](../docs/RUST_WORKBENCH_DESIGN.md)。

> [!NOTE]
> **M1 与 M2 构建/核心验收已通过（2026-12-14）**：本机 Windows x64（`rustc 1.100.1`、`cargo 1.100.1`、`stable-x86_64-pc-windows-msvc`、MSVC `14.44.35207`）已完成 M1 无头核心与 M2 Tauri 2 桌面端构建验证：无头工作区 `cargo test --workspace --locked` 17 项全部通过（含 `cli_e2e`、`handwritten_note_fts_starred_and_pdf_path_persist` 与 `sample_pdf_generation_bounded_read_and_local_qa_work`），`cargo clippy --workspace --all-targets -- -D warnings` 零警告；`apps/desktop` 完成 `npx tsc --noEmit`、`npm run build`（离线 `pdfjs-dist 6.5.438`）、`src-tauri` `cargo test`（2/2，含离线前端资产内嵌与零 `devUrl` 回归测试）、`cargo clippy --all-targets -- -D warnings` 零警告，并产出 `rla-desktop.exe`。GUI 窗口交互视觉检查待用户实机运行核验；M3（外部适配器与真 PDF 解析）至 M5（GPUI）待后续推进。

## 分层目录结构

```text
rust/
├── Cargo.toml                  # Workspace 根清单（resolver = "2"）
├── crates/
│   ├── rla-domain/             # 纯领域类型、策略契约、Proposal、ErrorCode（零 IO）
│   ├── rla-storage/            # 存储抽象、写前快照与操作日志（内置 bundled rusqlite WAL/FTS5 与只读 Schema 守卫）
│   ├── rla-gateway/            # 前轻后重写入网关：备份快照 -> 执行 -> 对账 -> 一键撤销
│   ├── rla-pdf/                # PDF 提取与双栏版面恢复抽象（未来接入 pdfium-render）
│   ├── rla-ai/                 # 多文献联合分类防碎片化引擎（编译期仅依赖 rla-domain）
│   ├── rla-connectors/         # Zotero Local API / Obsidian / Notion 白名单与多格式导出器
│   ├── rla-app/                # 无头应用门面（Command -> Event），隔离一切 GUI 细节
│   └── rla-cli/                # 极薄 CLI 与 `doctor` 环境体检入口
└── apps/
    ├── desktop/                # 阶段一：Tauri 2 + 显式 Typed IPC + 离线 PDF.js 桌面端（详见 apps/desktop/README.md）
    └── gpui-future/            # 阶段二：GPUI 纯原生 GPU UI 替换壳说明
```

## 编译期防越权规则

1. `rla-ai` **仅依赖** `rla-domain`，在编译期不可见 `rla-storage` 写方法与 `rla-connectors` 写方法；AI 只能产出 `Proposal`。
2. 所有文件或库变更经由 `rla-gateway` 完成快照、对账与 `op_log` 登记，支持一键撤销。
3. 展示层（`apps/desktop` 或 `apps/gpui-future`）只能调用 `rla-app::WorkbenchApp::dispatch`，不得直接触碰 SQLite 或连接器。

## 本地验证与 M1 CLI 命令

~~~powershell
Set-Location E:\RLA\rust
cargo test --workspace --locked
cargo clippy --workspace --all-targets -- -D warnings

# CLI 实机流程示例（在独立临时目录演练）
cargo run -p rla-cli -- init --workspace <DIR>
cargo run -p rla-cli -- doctor --workspace <DIR>
cargo run -p rla-cli -- search --workspace <DIR> --query '$in:inbox'
cargo run -p rla-cli -- organize-inbox --workspace <DIR> --apply
cargo run -p rla-cli -- history --workspace <DIR>
cargo run -p rla-cli -- undo --workspace <DIR> --op-id <OP_ID>
cargo run -p rla-cli -- export --workspace <DIR> --format markdown --ownership merged --output <NEW_FILE>
~~~
