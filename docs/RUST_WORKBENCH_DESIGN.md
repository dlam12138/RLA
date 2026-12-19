# RLA 独立 Rust 科研文献工作台工程设计

本文档落实 [ADR-0021](adr/0021-standalone-rust-workbench.md) 的工程架构、目录布局、模块依赖边界、AI 联合分类机制、前轻后重写入网关、多格式笔记导出与排障规范，作为 `rust/` 工作区的设计基准。

> [!NOTE]
> **纯 Rust + Tauri 2 主线已收口**：仓库已移除早期 Python CLI、Obsidian 过渡插件与 `gpui-future` 实验目录，以 `rust/` 8-crate 无头核心与 `rust/apps/desktop`（Tauri 2 + 离线 `pdfjs-dist` + WebGL2/Canvas2D 视觉主题）作为唯一实现，并在 Windows `x64` 与 macOS `arm64` 完成编译、单测、严格 Clippy 与实机窗口核验。

---

## 1. 目录结构与资产归属

| 路径 | 定位 | 约束与边界 |
| --- | --- | --- |
| `rust/crates/*` | 8 个无头核心 crate | 纯业务逻辑、SQLite 存储、写入网关、防碎片化 AI 分类、连接器与 CLI。 |
| `rust/apps/desktop/` | Tauri 2 桌面应用 | 模块化 TypeScript 前端、离线 `pdfjs-dist`、SIL OFL-1.1 字体包、原生窗口配置与图标资产。 |
| `docs/` | 架构设计、ADR 与展示资源 | `RUST_WORKBENCH_DESIGN.md`、`adr/0021-*.md` 与 `assets/`（README 展示图受 [BRAND.md](../BRAND.md) 约束）。 |

---

## 2. Cargo Workspace 单向分层与防越权机制

`rust/` 采用严格的有向无环依赖图（DAG），所有核心业务逻辑收口在无头核心，UI 壳层禁止包含写库逻辑或绕过网关的文件写入。

```mermaid
flowchart TD
    ui["apps/desktop (Tauri 2 + PDF.js)"] --> app["rla-app (无头 Command/Event 门面)"]
    cli["rla-cli (诊断/离线 CLI)"] --> app

    app --> gateway["rla-gateway (快照/校验/撤销网关)"]
    app --> ai["rla-ai (多文献分类/伴读/防碎片化)"]
    app --> pdf["rla-pdf (提取/双栏版面恢复)"]
    app --> conn["rla-connectors (Zotero/Obsidian/导出)"]
    app --> storage["rla-storage (SQLite WAL + FTS5 + op_log)"]

    gateway --> storage
    gateway --> conn
    gateway --> domain["rla-domain (纯类型/错误码/策略契约)"]
    ai --> domain
    pdf --> domain
    conn --> domain
    storage --> domain
```

### 关键解耦约束

1. **编译期防 AI 越权**：`rla-ai` 的 `Cargo.toml` **只能**依赖 `rla-domain`（及 `serde_json` 用于确定性摘要）。AI 模块在编译层面完全不可见 `rla-storage` 写方法、`rla-gateway` 执行方法或任何网络/文件写入接口，只能返回只读分析或结构化 `Proposal`。
2. **无头即测试**：`rla-app` 对外暴露统一的 `dispatch(AppCommand) -> Result<Vec<AppEvent>, RlaError>` 门面，桌面端和 `rla-cli` 调用完全同一套代码路径，核心状态流转均可直接在 `cargo test` 中无窗口测试。
3. **显式强类型 IPC 契约**：Tauri 2 桌面端通过 `src-tauri/src/lib.rs` 与 `src/ipc.ts` 维护显式强类型命令边界（53 个 `#[tauri::command]`）。

---

## 3. 跨文献 AI 分类引擎（防止「一篇一类」碎片化）

`rla-ai` 通过 **Closed Taxonomy + Exemplars + Cluster Threshold** 四重约束解决「单篇看一篇建一类」的问题：

1. **全库联合上下文输入（`ClassificationBatchInput`）**：传入现有全部主分类清单、各主分类代表文献、常用 `#标签` 词表及本批待整理文献。
2. **严格归类优先原则**：每篇文献最多归入有限数量已有主分类（默认 `max_categories_per_paper = 2`），细分概念用 `#标签` 表达；少量新方向文献优先映射至上位主分类。
3. **新专题聚类门槛（`min_cluster_for_new_category = 3`）**：仅当未建类主题积累达到阈值时才允许生成 `ProposalKind::CreateCategoryCluster` 提议。
4. **周期性 Rebalance 整理**：支持只读盘点过小或过大分类并生成合并/拆分提议。

---

## 4. 前轻后重的写入网关与一键撤销模型

```mermaid
stateDiagram-v2
    [*] --> Proposed: "AI/导入/导出生成 Proposal"
    Proposed --> Snapshotted: "普通写入：用户点击「一键应用」"
    Proposed --> OutboundReviewed: "外发操作：显式核对字段白名单"
    OutboundReviewed --> Snapshotted: "用户确认外发"
    Proposed --> Cancelled: "忽略或关闭卡片"
    Snapshotted --> Executed: "创建 SQLite/文件写前快照"
    Executed --> Verified: "排他落盘并读回 SHA-256 对账"
    Verified --> Undone: "用户点击 Toast 或历史「一键撤销」"
    Executed --> RolledBack: "对账失败自动回滚并保留错误 op_id"
```

- **默认态**：提议卡片只显示自然语言摘要、受影响文献数与目标位置；执行后通过 Toast 提供 `[撤销]`。
- **排障态**：操作历史默认展示时间与摘要；展开详情可见 `op_id`、计划 SHA-256、Diff 与回滚按钮。

---

## 5. 多格式笔记导出与双所有权边界

`rla-connectors` 中的导出器在保留 `Handwritten/`（用户手写）与 `Generated/`（RLA 派生）隔离的基础上支持：

| 导出格式 | 目标用途 | 核心选项与安全约束 |
| --- | --- | --- |
| **Markdown（`.md`）** | 通用本地阅读、Obsidian Vault 增量导出 | 可选 YAML Frontmatter；`[[双链]]` 或标准链接；支持`合并` / `仅手写` / `仅派生`。 |
| **排版打印 HTML / 另存 PDF（`.html`）** | 离线分享、汇报与打印 | 内置暖纸排版与 `@media print` 分页样式，零外链脚本或字体。 |
| **BibTeX（`.bib`） / CSL JSON（`.json`）** | LaTeX 写作、回流 Zotero 或文献交换 | 从校验后的书目契约生成标准引文条目，保留 DOI 与来源信息。 |

---

## 6. 外部连接器与 AI 隐私运行端

> [!IMPORTANT]
> **独立优先与 Sidecar 进程隔离**：
> - 未安装 Zotero 也可 100% 独立使用 RLA；Zotero 10 Local API 严格作为默认关闭的可选只读连接器。
> - 双语 PDF 翻译通过独立子进程 Sidecar 与解耦接口调用，不静态链接进 Rust 核心；若使用 `pdf2zh_next` / `BabelDOC` 独立二进制，均以子进程 IPC 边界运行。

1. **Zotero 10 Local API 适配器（`127.0.0.1`）**：严禁读写 Zotero SQLite，仅经回环接口只读预览并将所选 PDF 复制进工作区 `pdfs/`。
2. **Obsidian 本地 Vault 适配器**：派生笔记仅排他写入 `Generated/`，绝不覆写 `Handwritten/`。
3. **AI 接入两层架构**：
   - **ACP Client（`stdio JSON-RPC 2.0`）**：复用本机配置的代理 CLI（`dsh`、`claude`、`codex`、`gemini`）并支持托管探测与实时 `configOptions`。
   - **可选轻量模型 / 自定义兼容端点**：支持本机 Ollama 或用户自备 OpenAI/Anthropic 兼容端点。
   - **硬性出站封锁**：`handwritten_note`、`raw_pdf` 字节与明文 API Key 严禁离开本机策略边界。

---

## 7. 桌面端架构与 PDF.js 边界

- **进程边界**：Rust 后端承担核心计算、SQLite、文件读写与外部 HTTP 请求；WebView 仅承担渲染与交互订阅。
- **通信安全**：全部桌面指令走 Tauri Typed IPC，不启动常驻工作区 HTTP 服务；临时 ACP 翻译回环桥仅在翻译期间绑定 `127.0.0.1:0` 并校验一次性随机 Bearer Token。
- **PDF 交互分工**：离线打包的 `pdfjs-dist` 负责连续滚动、划词选区、4 色高亮、适宽缩放、抓手平移与双语同步滚动；`rla-pdf` 负责后台文本提取与版面几何抽象。
- **跨平台窗口与字体缩放**：
  - macOS 通过 `tauri.macos.conf.json` 启用原生圆角、`Overlay` 透明标题栏与原生 AppKit 交通灯（`92px` 顶部避让）。
  - Windows / Linux 保持 `decorations: false` 无边框控制栏与 8 向缩放手柄。
  - 全局界面字号通过 `--ui-size`（`12–20 px`）与 `--ui-scale`（`uiSize / 14`）联动缩放，豁免 `window-chrome.css`、独立打印 HTML 与 PDF.js `.textLayer`。

---

## 8. 工程可观测性与排障规范

1. **全链路 `op_id` 结构化日志**：通过 `tracing` JSONL 滚动写入工作区 `logs/session-current.jsonl`，并在导出前自动脱敏密钥与 Token。
2. **强类型 `ErrorCode`**：统一携带错误码、简明原因与下一步处理建议。
3. **SQLite 显式状态机与崩溃恢复**：开启 WAL 模式、启动只读 Schema 校验，不静默破坏旧库；v1→v2 迁移须用户确认并先备份。
4. **内置 `rla doctor` 自检**：校验 SQLite 完整性、Schema 版本与环境状态。

---

## 9. 静谧书房交互、视觉主题与开放字体规范

- **五视图连续画布**：静止主页居中展示大写衬线 `RLA`、检索框与斜体 `Keep what you read.`，左右四枚贴边露白入口（`文献库` / `待整理` / `在读` / `精读`）悬停滑出预览；点击子视图或左下角设置/工具箱按钮在同画布平滑切换，`Esc` 或点击空白区逐级返回。
- **全局视觉主题体系**：内置 `草丝微风`（默认）、`潮涌海洋`、`墨池游鲤`、`晴日草地 / 月下草坡`、`沧蓝漏光`、`棱镜玻璃`、`暮色琥珀`、`静默暖纸` 与 `+ 自定义视觉主题`（支持本地图片/视频与 6 组动态网格渐变），全部主题采用原创程序化 WebGL2/Canvas2D 渲染并支持日/夜/跟随系统极性。
- **开放字体栈（SIL OFL-1.1）**：西文 `Source Serif 4` + 中文 `Noto Serif SC`（可选 `Geist` + `Noto Sans SC`），等宽 `JetBrains Mono`，全部通过 `@fontsource-variable/*` 本地离线打包。
- **灵感与边界**：详见 [README 灵感与致谢](../README.md#灵感与致谢)。
