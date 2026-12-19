# 架构决策记录（ADR）

本目录记录 RLA 的重要架构与边界决策。编号在 `docs/adr/` 内递增。

## 状态约定

- **Proposed**：候选方案，尚未批准或实施。
- **Accepted**：已接受记录范围内的架构决定。
- **Superseded**：被后续 ADR 取代。

## 决策索引

| ADR | 标题 | 状态 |
| --- | --- | --- |
| [0021：独立 Rust 科研文献工作台](0021-standalone-rust-workbench.md) | 纯 Rust 8-crate 解耦、Tauri 2 桌面端、防碎片化 AI 分类、前轻后重写入网关与多格式笔记导出 | Accepted |

> 历史过渡期（P0–P5 Python CLI 与 Obsidian 插件原型阶段）的 ADR 0001–0020 已在仓库转型为纯 Rust + Tauri 2 公开仓库前精简移除；历史记录保留在 Git 历史中。
