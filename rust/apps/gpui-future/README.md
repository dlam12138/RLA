# Phase 2 Native GPU Shell (`rust/apps/gpui-future`) — GPUI + hayro 0.10

> [!NOTE]
> **纯原生 GPUI 首版构建与核心/PDF 引擎验证已通过（2026-12-14）**：本机 Windows x64（`rustc 1.100.1`、`cargo 1.100.1`、MSVC `14.44.35207`）已完成 `rla-gpui` 桌面构建与五项单元测试：`cargo test` 5/5 通过（`gpui_controller_e2e_workflow`、`annotations_highlights_and_bilingual_pages_persist_without_touching_sqlite_schema`、`renders_sample_demo_pdf_to_nonempty_bgra_and_extracts_text_highlights`、`select_locate_occurrence_and_paragraphs_work` 与本机 4 份公开学术 PDF 实测）、`cargo clippy --all-targets -- -D warnings` 零警告通过，并生成原生 Direct3D11 GPU 可执行文件 `target/debug/rla-gpui.exe`（通过 `windows_subsystem = "windows"` 消除黑框，含 Windows 系统 CJK 字体回退、连续上下滚动预渲染、鼠标拖选与 Ctrl+C 复制、持久多色高亮及双语对照面板，零 WebView / 零 Node / 零 localhost 端口）。交互式 GPU 窗口渲染、鼠标划词手感与中文 IME 输入体验待用户启动 `rla-gpui.exe` 实机检查。

## 1B + 1A 融合架构

本应用组合了 **GPUI 组件体系（1B：`gpui-kit 1.0.0`）** 与 **纯 Rust PDF 引擎（1A：`hayro 0.10.0`）**，从 `rust/crates/*` 零改动复用 M1 无头 SQLite WAL + FTS5、写前快照一键撤销、防碎片化 AI 分类与四格式排他导出核心：

1. **原生 GPU 展示与中文 IME（`gpui-kit 1.0.0`）**：使用官方 `gpui 0.3.0` + `gpui-component 1.0.0`（`TitleBar` 无系统黑框自绘标题栏、单行 `Input` 搜索/提问框、多行 `Textarea` 中文输入法手写批注、`ThemeMode` 暖纸/暗夜切换）与 `rfd 0.18` 系统原生文件/目录/保存对话框。
2. **纯 Rust PDF 连续阅读、拖选复制、持久高亮与双语对照（`src/pdf_engine.rs`、`src/pdf_view.rs`、`src/workbench.rs`）**：通过 `hayro 0.10` 在后台并发预渲染当前视野及前后 ±2 页为白底预乘 BGRA `gpui::RenderImage`（保留缩放旧图实现零闪烁缩放并自动释放越界纹理），实现上下连续平滑滚动、左键拖选文字与 `Ctrl+C` 复制、四色持久高亮（连同按页译文保存至 `<workspace>/annotations/<paper_id>.json` 且不触动 SQLite v1 结构），以及跟随当前页码同步滚动的「原文段落 + 中文对照译文」双语分栏与 P3 译文导入。
3. **无头核心零改动隔离（`src/controller.rs`）**：通过独立 `[workspace]` 配置将 GPU 与界面依赖隔离在 `rust/crates/*` 之外，仅嵌入 `rla_app::WorkbenchApp<SqliteStorage>`（保持 M1 无头核心 `cargo test --workspace --locked` 17/17 通过）。

## 本地编译、测试与启动命令

```powershell
# 1. 运行控制器与纯 Rust PDF 光栅化/文本高亮测试 + 严格 Clippy 检查
cd E:\RLA\rust\apps\gpui-future
cargo test
cargo clippy --all-targets -- -D warnings
cargo build

# 2. 启动纯原生 GPU 桌面端（默认无控制台黑框）
.\target\debug\rla-gpui.exe
```

相关规范见 [独立 Rust 工作台设计](../../../docs/RUST_WORKBENCH_DESIGN.md#阶段二gpui-纯原生升级)。
