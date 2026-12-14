# Phase 2 Native GPU Shell (`rust/apps/gpui-future`) — GPUI + hayro 0.10

> [!NOTE]
> **纯原生 GPUI 交互重构与扩展验证已通过（2026-12-14）**：本机 Windows x64 已完成 `rla-gpui` 桌面构建与 5 项单元测试：`cargo test` 5/5 通过（`gpui_controller_e2e_workflow`、`annotations_highlights_notes_metadata_and_pdf2zh_siblings_persist`、`renders_sample_demo_pdf_to_nonempty_bgra_and_extracts_text_highlights`、`select_rejects_blank_margins_and_extracts_metadata` 与本机 4 份公开学术 PDF + `pdf2zh` 中文译文 PDF 实测）、`cargo clippy --all-targets -- -D warnings` 零警告通过，并生成原生 Direct3D11 GPU 可执行文件 `target/debug/rla-gpui.exe`（`95,932,928` B）。交互式 GPU 窗口渲染、鼠标悬停光标反馈、划词批注浮层与中文 IME 输入体验待用户启动 `rla-gpui.exe` 实机检查。

## 1B + 1A 融合架构

本应用组合了 **GPUI 组件体系（1B：`gpui-kit 1.0.0`）** 与 **纯 Rust PDF 引擎（1A：`hayro 0.10.0`）**，从 `rust/crates/*` 零改动复用 M1 无头 SQLite WAL + FTS5、写前快照一键撤销、防碎片化 AI 分类与四格式排他导出核心：

1. **原生 GPU 展示与中文 IME（`gpui-kit 1.0.0`）**：使用官方 `gpui 0.3.0` + `gpui-component 1.0.0`（`TitleBar` 无系统黑框自绘标题栏、单行 `Input`、多行 `Textarea` 中文输入法、`ThemeMode` 暖纸/暗夜切换）与 `rfd 0.18` 系统原生文件/目录/保存对话框，精简去除界面冗余工程术语。
2. **零跳动 PDF 阅读、精确命中测试与交互高亮（`src/pdf_engine.rs`、`src/pdf_view.rs`）**：
   - `point_to_page` 严格校验页面上下左右边界，结合 `PageText::hit_test_text` 字符邻域检测，空白边距点击/拖拽不再误选文本；鼠标悬停随区域切换 `IBeam`（可选文字）、`PointingHand`（已有高亮）与 `Arrow`（空白区域）。
   - 选中文字操作条与高亮批注 Popover 均采用绝对定位 `.occlude()` 浮层（零布局跳动），点击已有高亮可改色、编写/保存中文注释、复制或一键「取消高亮」。
3. **Jasminum 风格元数据与 `pdf2zh` 双栏 PDF 对照（`src/controller.rs`、`src/workbench.rs`）**：
   - 自动离线解析 PDF Info 字典与首页内容识别标题、作者、期刊、年份、DOI、关键词与中/英文摘要，并支持一键导入 Jasminum / Zotero 快照与 CSL JSON（兼容 `rla-zotero-item-snapshot-v1`）。 [插件结果适配](../../../docs/ZOTERO_PLUGIN_RESULTS.md)
   - 「双语对照」采用左右并排双 PDF 同步阅读，支持自动发现同目录 `pdf2zh`/`pdf2cn` 单语/双语译文 PDF 或手动关联任意 `.pdf`，支持跨栏翻页同步。
   - 全部高亮、批注、译文 PDF 路径与扩展元数据持久化至 `<workspace>/annotations/<paper_id>.json`，保持 `rust/crates/*` 与 SQLite `schema_version = 1` 不变（`cargo test --workspace --locked` 17/17 通过）。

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
