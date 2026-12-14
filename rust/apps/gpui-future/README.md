# Phase 2 Native GPU Shell (`rust/apps/gpui-future`) — GPUI

阶段二计划在不改动 `crates/rla-*` 任何无头核心代码的前提下，将桌面展示层升级为 **GPUI** 纯原生 GPU 界面，实现与 `caelyreth/incipit` 同级的轻量桌面体验。

## 替换契约

1. **同一无头门面**：直接嵌入 `rla_app::WorkbenchApp`，订阅 `AppEvent` 并分发 `AppCommand`。
2. **原生 PDF 纹理渲染**：通过 `rla-pdf` 接入 `pdfium-render`，将 PDF 页面输出为 GPU 纹理，并在其上叠加双栏字符边界框用于划词高亮与 P4 证据跳转。
3. **准入门禁**：须在 M2–M4 通过 Tauri 2 阶段全部等价功能验收，并单独评估 GPUI 在 Windows x64 上的中文 IME 组合输入与无障碍兼容性后再启动实现。

相关规范见 [独立 Rust 工作台设计](../../../docs/RUST_WORKBENCH_DESIGN.md#阶段二gpui-纯原生升级)。
