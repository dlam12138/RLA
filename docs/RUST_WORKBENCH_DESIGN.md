# RLA 独立 Rust 科研文献工作台工程设计

本文档落实 [ADR-0021](adr/0021-standalone-rust-workbench.md) 的工程架构、目录整合规划、模块依赖边界、AI 联合分类机制、前轻后重写入网关、多格式笔记导出与排障规范，作为 `rust/` 工作区后续开发的唯一设计基准。

> [!NOTE]
> **M1 无头核心、M2 Tauri 2 与纯原生 GPUI 首版构建验证已通过（Windows x64 `rustc 1.100.1` / `cargo 1.100.1` / MSVC `14.44.35207`）**：无头工作区 `cargo test --workspace --locked`（17 项全绿，且 `crates/*` 在接入 GPUI 时保持零修改）与 `cargo clippy --workspace --all-targets -- -D warnings` 零警告通过；`rust/apps/desktop` 通过离线前端打包、`cargo test`（2/2）与 `clippy -D warnings`；`rust/apps/gpui-future` 基于 `gpui-kit 1.0.0` + 纯 Rust `hayro 0.10.0` PDF 光栅化与文本高亮引擎通过 `cargo test`（2/2）、严格 Clippy 检查并构建出零 WebView / 零控制台黑框的 `rla-gpui.exe`。交互式 GUI 窗口实机视觉与中文 IME 检查待用户启动核验；M3（外部适配器与真 PDF 深度解析）按后续阶段推进。现有 Python CLI 与 Obsidian 插件代码原位保留，不因本文档而删改未提交工作区之外的基线或只读参考树。

---

## 1. 目录整合与资产归属规划

### 1.1 当前并行过渡布局（保留基线，零破坏）

| 路径 | 当前定位 | 约束与边界 |
| --- | --- | --- |
| `E:\RLA\rust\` | **新建独立工作台核心与双阶段桌面端** | 8 个无头核心 crate + `apps/desktop`（Tauri 2）+ `apps/gpui-future`（GPUI 占位）。 |
| `E:\RLA\src\rla\`、`tests\`、`scripts\` | 已有 P0–P5 纯标准库 Python 实现与 1,000+ 合成验收资产 | 原位保留作为行为真值参考与现行 CLI 运行端，不破坏 `dev24` 改动。 |
| `E:\RLA\obsidian\rla-workbench\` | P1/P2 过渡期 Obsidian 插件 | 原位保留；停止新增宿主耦合功能，未来演进为 Rust 工作台的纯下游本地 Vault 目标。 |
| `E:\RLA\Research-Library-Automation-Integrated\` | 历史只读参考树 | **永久禁止编辑、复制或提交**，保留 37 项 SHA-256 基线。 |

### 1.2 达标收口整合方案（M5 等价验收通过后，需另行授权执行）

待 Rust 工作台完成数据等价验收与用户显式迁移授权后，按以下路径收口根目录，避免双套实现长期分裂：

1. 将旧 Python 原型模块与 Obsidian 插件源码统一归档至 `legacy/python-cli/` 与 `legacy/obsidian-plugin/`（保留完整 Git 历史与离线回放入口）。
2. 将既有 `tests/fixtures/` 中的 CSL JSON、P3 页文本、P4 科研证据案卷及 P2 分类评测黄金真值抽离为仓库共享夹具，供 `cargo test` 直接回放比对，确保 P0–P5 安全契约在 Rust 端 100% 延续。
3. 根目录保持整洁的 `rust/`、`docs/`、`schemas/` 与验证脚本入口。

---

## 2. Cargo Workspace 单向分层与防越权机制

`rust/` 采用严格的有向无环依赖图（DAG），所有业务逻辑收口在无头核心，UI 壳层禁止包含业务状态机或文件写逻辑。

~~~mermaid
flowchart TD
    ui_tauri["apps/desktop (Tauri 2 + PDF.js)"] --> app["rla-app (无头 Command/Event 门面)"]
    ui_gpui["apps/gpui-future (Phase 2 GPUI)"] -. "未来平滑替换 UI 壳" .-> app
    cli["rla-cli (诊断/离线回放 CLI)"] --> app

    app --> gateway["rla-gateway (快照/校验/撤销网关)"]
    app --> ai["rla-ai (多文献分类/伴读/防碎片化)"]
    app --> pdf["rla-pdf (PDFium 渲染/双栏版面恢复)"]
    app --> conn["rla-connectors (Zotero/Obsidian/Notion/导出)"]
    app --> storage["rla-storage (SQLite WAL + FTS5 + op_log)"]

    gateway --> storage
    gateway --> conn
    gateway --> domain["rla-domain (纯类型/错误码/策略契约)"]
    ai --> domain
    pdf --> domain
    conn --> domain
    storage --> domain
~~~

### 关键解耦约束

1. **编译期防 AI 越权**：`rla-ai` 的 `Cargo.toml` **只能**声明依赖 `rla-domain`。AI 模块在编译层面完全不可见 `rla-storage` 写方法、`rla-gateway` 执行方法或任何网络/文件写入接口，只能返回只读分析或结构化 `Proposal`。
2. **无头即测试**：`rla-app` 对外暴露统一的 `dispatch(AppCommand) -> Result<Vec<AppEvent>, RlaError>` 门面，桌面端和 `rla-cli` 调用完全同一套代码路径，所有复杂状态流转均可直接在 `cargo test` 中无窗口测试。
3. **跨语言强类型契约**：Tauri 2 阶段通过 `tauri-specta` 从 Rust DTO 自动导出 TypeScript 绑定，前端与 Rust 之间不存在手写字段漂移。

---

## 3. 跨文献 AI 分类引擎（防止「一篇一类」碎片化）

用户对 AI 分类的核心顾虑是「单篇看一篇建一类，最后变成几十个碎分类」。`rla-ai` 通过 **Closed Taxonomy + Exemplars + Cluster Threshold** 四重约束解决该问题：

1. **全库联合上下文输入（`ClassificationBatchInput`）**：
   每次分类必须把以下全局上下文一并交给模型或规则引擎：
   - 现有全部主分类清单（`CategoryRule`：名称、纳入/排除边界说明、当前文献数）；
   - 每个主分类的代表文献（`exemplars`，含标题与核心参数摘要）；
   - 当前已存在的常用 `#标签` 词表；
   - 本批待整理的文献（例如整个收件箱，而非单篇盲目独立推理）。
2. **严格归类优先原则**：
   - 每篇文献最多归入 `max_categories_per_paper = 2` 个已有主分类，尽量用 `#标签` 承接细分概念（如 `#MLIP`、`#ORR-双原子`、`#DFT核对清单`）。
   - 若仅有 1–2 篇新方向的论文，**禁止新建主分类**，强制映射至最相近的上位主分类并打上候选 `#标签`。
3. **新专题聚类门槛（`min_cluster_for_new_category = 3`）**：
   - 只有当库内带有同一未建类主题 `#标签` 或高相似度嵌入聚类的文献达到 **≥ 3 篇** 时，`TaxonomyOrganizer` 才允许生成 `ProposalKind::CreateCategoryCluster` 提议，由用户决定是否拆出独立主分类。
4. **周期性 Rebalance 整理**：
   - 支持用户对全库发起一次只读盘点，识别「仅剩 1 篇的僵尸分类」或「内部超过 30 篇且明显分叉的大分类」，生成合并或拆分提议。

---

## 4. 前轻后重的写入网关与一键撤销模型

将原本令普通用户望而生畏的「审批中心」下沉为后台自动运行的可靠底座，前台仅保留极简的「提议卡片 + 一键应用 + 随时撤销」体验。

~~~mermaid
stateDiagram-v2
    [*] --> Proposed: "AI/导入/导出生成 Proposal"
    Proposed --> Snapshotted: "普通写入: 用户点击「一键应用」"
    Proposed --> OutboundReviewed: "高危/外发(Notion): 显式核对字段白名单"
    OutboundReviewed --> Snapshotted: "用户确认外发"
    Proposed --> Cancelled: "忽略或关闭卡片"
    Snapshotted --> Executed: "创建 SQLite/文件写前快照"
    Executed --> Verified: "排他落盘并读回 SHA-256 对账"
    Verified --> Undone: "用户点击 Toast 或历史「一键撤销」"
    Executed --> RolledBack: "对账失败自动回滚并保留错误 op_id"
~~~

### 操作历史与技术详情分层

- **默认态（静默可靠）**：提议卡片只显示自然语言摘要、受影响文献数与目标位置；点击「一键应用」后，底部弹出带 **`[撤销]`** 按钮的轻提示。
- **排障态（按需展开）**：主界面左栏底部设置低干扰入口「操作历史与撤销」，默认仅列时间与中文操作摘要；点开详情才展示 `op_id`、计划 `SHA-256`、逐行 Diff、备份快照路径与一键回滚按钮。

---

## 5. 对齐 Incipit 的笔记导出与双所有权边界

工作台内置独立的 `NoteExporter`（位于 `rla-connectors`），在保留 RLA **手写区（`Handwritten/`）与派生区（`Generated/`）物理隔离** 的基础上，支持面向全场景的灵活导出：

| 导出格式 | 目标用途 | 核心选项与安全约束 |
| --- | --- | --- |
| **Markdown（`.md`）** | 通用本地阅读、Obsidian Vault 增量同步 | 可选 YAML Frontmatter；可选 `[[双链]]` 或标准 Markdown 链接；三种内容模式：`合并（手写置顶 + 证据附录）` / `仅手写` / `仅派生`。 |
| **排版打印 HTML / 另存 PDF（`.html`）** | 离线分享、导师汇报、直接打印成 PDF | 内置暖纸排版与 `@media print` 分页样式，包含双语摘录与 P4 参数核对表；无任何外链脚本或字体。 |
| **BibTeX（`.bib`） / CSL JSON（`.json`）** | LaTeX 写作、回流 Zotero 或文献交换 | 从校验后的书目契约生成标准引文条目，保留 DOI 与原始指纹注释。 |

---

## 6. 外部连接器与 AI 三档隐私运行端

> [!IMPORTANT]
> **独立优先与内置双语翻译边界（零 Zotero 可用）**：
> - **未安装 Zotero 也可 100% 独立使用 RLA**：所有建库、本地多级专题分类、PDF 原文/双语阅读、划词高亮与笔记沉淀均在本地独立闭环运行，Zotero 10 Local API 严格作为默认关闭的可选只读连接器按需启用。
> - **内置双语 PDF 翻译与 AGPL-3.0 进程隔离**：桌面端（Tauri 2）通过**随应用内置的独立可执行进程 Sidecar（`externalBin`）+ 解耦 `PdfTranslator` Trait** 交付版面与公式保留的双语翻译能力，免除终端用户手动安装 Python 或命令行工具；前端阅读界面与日常文案统一采用「`双语对照`」中性表达并隐藏底层工具品牌。若采用 `PDFMathTranslate-next` / `BabelDOC` 独立二进制作为内置 Sidecar 实现，因上游采用 **AGPL-3.0** 许可，**严禁静态链接或混编进 Rust 8-crate 核心源码**，必须以独立子进程 IPC 边界隔离并支持可插拔翻译后端，同时在安装包附带完整许可证与源码获取声明。

1. **Zotero 10 Local API 适配器（`127.0.0.1`，可选连接器）**：
   - 默认不强制启用（未安装 Zotero 不影响 RLA 任何核心工作流）；启用后严禁直接打开或修改 Zotero SQLite 数据库，限定经本地回环接口拉取指定条目、集合及附件路径关系，经网关将 PDF/SI 副本排他导入 RLA 本地附件包并核对 SHA-256。
2. **Obsidian 本地 Vault 适配器**：
   - RLA 派生笔记仅排他写入用户选定 Vault 下的 `Generated/` 批次目录；`Handwritten/` 永不被覆盖，仅在导出「合并视图」到**用户新指定目标路径**时作为只读来源拼接。
3. **Notion 云端适配器（外发白名单门禁）**：
   - 强制实行字段级 `OutboundAllowlist`：默认仅允许外发题名、期刊、年份、DOI 与已确认的催化/DFT 参数；`handwritten_note` 与 `raw_pdf` 在策略层硬编码锁定禁止外发。
4. **AI 与 Agent 双向接入架构（两层隔离）**：
   - **第一层 · Agent 协议双向接入（默认推荐）**：
     - **ACP Client（`stdio JSON-RPC 2.0`）**：RLA 启动并复用本机已配置代理（如已通过本机协议实测的 `dsh --profile acp`，以及 `Claude Code` / `Codex CLI` ACP 适配器），所有整理结果仅以可撤销 `Proposal` 返回。
     - **RLA 本地 MCP Server（反向接入）**：只读暴露 `search_library`、`get_highlights`、`get_paper_text`、`propose_categories` 工具，供外部 Lody / Claude / Codex 会话按需调阅本地证据；Lody 会话内角色工具不作为外部独立 ACP 服务端。
   - **第二层 · 可选轻量模型（不开外部 Agent 时使用）**：
     - 本地轻量模型（`Ollama / llama.cpp`，零网络外发）或用户自备的自定义 OpenAI 兼容端点；移除旧版容易误解的「获准云端模型」默认表述。
   - **统一出站拦截**：两条路径均共享同一策略门禁，`handwritten_note` 与 `raw_pdf` 硬编码锁定禁止外发。

---

## 7. 双阶段 UI 演进与 PDF.js / PDFium 边界

> [!NOTE]
> **2026-12-14 桌面端路线选定（路线 1 优先）**：经对比 `Evil MyGo (Go)`、`Rust + GPUI (hayro)` 与 `Rust + Tauri 2` 后，正式确立以 **路线 1（Rust 8-crate 核心 + Tauri 2 无边框桌面 + 本地离线 PDF.js + 原生 WebGL Living-ASCII）** 为桌面端主线；原有 `rust/apps/gpui-future`（`gpui-kit + hayro`）作为纯原生 GPU 实验分支原位保留，不删除亦不回退。核心原因是科研精读重度依赖双栏公式精准划词、点击空白零误选、上下连续平滑滚动与双语同步对照，离线 `PDF.js` 对上述能力的工程成熟度显著优于自绘画布方案；同时首页 `yusen-dev/living-ascii` 原生即为 Three.js/WebGL 着色器，可在无边框 WebView 首页直接原生运行。

### 阶段一：Tauri 2 + 极简 Web 壳 + PDF.js

（**当前主线**：原生 WebGL `Living-ASCII` + 离线 `PDF.js`） + 原生 WebGL

- **进程边界**：Rust 后端承担 100% 核心计算、SQLite、文件读写与外部 HTTP 请求；前端 WebView 只订阅 Rust 推送的状态与渲染页面。
- **通信安全**：全部指令走 Tauri Typed IPC（M2 采用 `src-tauri/src/lib.rs` 与 `src/ipc.ts` 显式强类型边界替代仍处预发布阶段的 `tauri-specta`），**禁止启动 localhost HTTP 服务器**，从根本上消除浏览器跨站访问与端口抢占问题。
- **PDF 交互分工**：前端使用本地离线打包的 `PDF.js` 提供平滑缩放、文本划词选区、多色高亮批注与双语同步滚动；Rust 侧 `rla-pdf` 使用 `pdfium-render` + 继承自 [ADR-0019](adr/0019-offline-auto-paper-layout.md) 的整数几何双栏算法完成后台全文索引、页码锚定与缺口（`partial`）标记。

### 阶段二：GPUI 纯原生升级

（**实验分支原位保留**）

- **零核心改动验证**：保持 `crates/rla-*` 全部 8 个 crate 原封不动，在 `rust/apps/gpui-future` 已验证 **1B + 1A 融合架构**（`gpui-kit 1.0.0` + 纯 Rust `hayro 0.10.0` 多线程光栅化与归一化文本叠加），保留作为后续按需演进或对比基线。

---

## 8. 工程可观测性与好排查规范

1. **全链路 `op_id` 结构化日志**：每次 UI 动作或 CLI 调用分配唯一 `OpId`（如 `op-20261214-a1b2c3d4`），通过 `tracing` + `tracing-appender` 以 JSONL 滚动写入本机工作区 `logs/`，任何报错均附带该 `op_id`。
2. **强类型 `ErrorCode` 与用户动作建议**：`rla-domain::RlaError` 统一携带机器可检索错误码（如 `ZoteroLocalApiOffline`、`HandwrittenOwnershipProtected`、`NotionOutboundBlocked`、`TaxonomyThresholdNotMet`、`StorageSchemaMismatch`）、简明中文原因与下一步处理建议。
3. **外部接口 Trait 录制/回放**：`Zotero`、`Notion`、`AiProvider` 均为纯异步/同步 Trait，开启排障录制可将脱敏请求与响应体存入本地 Golden Fixture，线下即可在 `cargo test` 中 100% 复现线上的异常返回。
4. **SQLite 显式状态机与崩溃恢复**：开启 WAL 模式、启动只读结构校验（沿用现行不自动迁移策略），长任务（PDF 分栏提取、批量 AI 整理、批量同步）以 `Queued -> Running -> ReadyToApply -> Applied / Undone / Failed` 持久化，意外退出重启后自动对账恢复，绝不留下半截脏状态。
5. **内置 `rla doctor` 自检入口**：提供一键环境与数据体检（校验 SQLite `PRAGMA integrity_check`、Schema 版本、PDFium 动态库可达性、Zotero 本地端口连通性、最近 20 条异常 `op_id`），并支持导出已自动脱敏（剥离 Token 与手写笔记正文）的诊断包。

---

## 9. 分阶段实施路线与验收门禁

| 里程碑 | 目标范围 | 验收标准与当前状态 |
| --- | --- | --- |
| **M0（已完成）** | 交互原型 v2 + ADR-0021 + 工程设计 + `rust/` 8-crate 解耦骨架 | `Pass`：原型 v2 JS 校验通过；工程文档与 8-crate 骨架落地。 |
| **M1（已完成）** | 安装 Rust MSVC + VS Build Tools；打通 `rla-domain`/`storage`（bundled SQLite WAL + FTS5 + 只读 Schema 校验）/`gateway`（SHA-256 快照与一键撤销、排他导出）/`ai`（防碎片化分类）/`connectors`/`pdf`/`app`/`cli`（JSONL `op_id` 日志与 `rla doctor`） | `Pass`（2026-12-14）：Windows x64 `rustc 1.100.1` + MSVC `14.44.35207` 编译通过；`cargo test --workspace --locked` 当前已扩至 17/17 通过（含 `cli_e2e` 与 M2 存储/PDF 命令测试）；`cargo clippy --workspace --all-targets -- -D warnings` 零警告通过；`rla-cli` 实机冒烟通过。 |
| **M2（Tauri 2 桌面首版）** | `apps/desktop` 上线 Field/AI/书桌/托盘/离线 PDF.js 阅读器与原生对话框导出 | `Partial（构建与控制器验证通过）`（2026-12-14）：离线前端（`vite 8.4.3` + `pdfjs-dist 6.5.438`，`dist/index.html` 零外链）、`npx tsc --noEmit`、`npm run build`、`src-tauri` `cargo test`（2/2，含 `embedded_frontend_assets_and_zero_dev_url_configured` 校验 debug/release 均内嵌 `../dist`）、`cargo clippy -D warnings` 与 `cargo build`（产出 `rla-desktop.exe`，零 localhost 端口，显式 Typed IPC）均通过；交互式 GUI 窗口与实机 PDF 视觉渲染待用户启动核验。 |
| **M3（连接器与 AI 联合整理）** | 接入 Zotero 10 Local API、Obsidian `Generated/` 发布、Notion 白名单同步及本地/ACP AI 分类 | 收件箱多篇联合分类通过测试集，满足 ≥3 篇聚类阈值；Notion 阻断手写笔记外发单测全绿。 |
| **M4（P0–P5 契约等价与收口准备）** | Rust 端对齐现有 P2 检查点/保留、P3 双栏提取、P4 科研证据核对与 P5 就绪检查 | 复现全部既有 Golden Fixtures；经独立验收并获准后归档旧过渡入口。 |
| **M5（GPUI 纯原生首版）** | `apps/gpui-future` 直接复用无头核心，基于 `gpui-kit 1.0.0` + 纯 Rust `hayro 0.10.0` 实现原生 GPU 工作台与无 WebView PDF 渲染/高亮 | `Partial（构建与引擎/控制器测试通过）`（2026-12-14）：核心 8 个 crate 零改动通过 17/17 测试；`rla-gpui` 通过 `cargo test`（5/5）、`cargo clippy -D warnings` 零警告，并产出零控制台黑框 `rla-gpui.exe`；GUI 窗口实机视觉与中文 IME 交互待用户启动核验。 |

---

## 10. 首页静谧书房交互与字体规范登记（v3 原型）

> [!NOTE]
> **当前状态**：`已登记（完整前端 5 视图 HTML 原型已修缮，待用户确认后接入 Tauri 2 桌面端）`（2026-12-14）。本节登记全套前端交互、暖陶土高亮配色、Living-ASCII 主题槽位、ACP/MCP 接入界面与非系统字体规范，并提供单文件交互样例 [rla-home-v3.html](prototypes/rla-home-v3.html)；**本轮暂未改写 `rust/` 现有代码**，待整体细调定稿后按路线 1 落地于 `rust/apps/desktop`（`apps/gpui-future` 原位保留）。

### 10.1 五视图完整流转与动画节律

1. **连续空间画布（`#view-studio`）与仿 Incipit 贴边预览模块**：静止态在正中偏上仅展示大写衬线 **`RLA`**、实时过滤输入框、下移留白的斜体 **`Keep what you read.`** 与可点击计数细行（`文献 / 在读 / 精读 / 待整理`）；左右边缘分布 4 枚独立 `.edge-slot` 预览模块（左侧 **`文献库` / `待整理`**、右侧 **`在读` / `精读`**），采用 Incipit `p2` 式**无边框、无胶囊底板的通透外置字标（`.edge-slot-label`，左轨「图标 + 文字 + 纯数字」、右轨「文字 + 纯数字 + 图标」，在动态主题上仅使用柔和文字投影而非白底胶囊）+ 下方素净露边毛玻璃纸卡（`316px`，静止态露出 `60px` 纯白纸面且 `.edge-card-preview` 保持 `opacity: 0` 零半截残字露出，子视图态收拢至 `34px`）**，仅在鼠标悬停或键盘聚焦时卡片丝滑内滑并淡入露出最多 3 篇可直达点击的文献标题与期刊元数据预览。点击任一入口或左下角控制项时，不再弹出深色遮罩弹窗或硬切整页，而是**在同一连续画布内将顶部 `RLA` 与搜索框平滑上推，就地生成高对比毛玻璃可关闭过滤胶囊（如 `[文献库 (8) ×]`、`[在读 (2) ×]`、`[精读 (2) ×]`、`[待整理 (3) ×]`、`[设置 ×]`、`[工具箱 ×]`）并按触发方位从左（`enter-from-left`）、右（`enter-from-right`）、底（`enter-from-bottom`）或检索居中（`enter-search`）方向性滑入中央内容区**；**在任意子视图空白背景区单击（无有效文本选区且未命中卡片、工具栏或控件）或按 `Esc` 统一执行逐级返回（`navigateStudioBack()`：`设置详情 -> 设置总览 -> 主页`、`导出/历史 -> 工具箱 -> 主页`、`文献库/待整理/在读/精读/总览 -> 主页`）**；左下角设置齿轮按钮（`#corner-settings-btn`）与相邻 `···` 工具按钮（`#corner-tools-btn`）采用一致的一键画布切换逻辑。**文献库默认以本地独立的「主专题 / 子专题」多级专题树运行（`本地多级专题`，无需 Zotero）；仅在用户显式开启可选 Zotero 连接并探测连通后才标注只读对齐 Zotero Local API v3 目录**（上位专题展平栏 + 子集缩进二级过滤条 + 父级篇数合并统计 + 卡片分级路径徽标点击直达）。
2. **底部可收纳居中 Agent 对话台**：默认收纳为贴近底边的窄把手，切换至设置、工具箱、导出、历史子模式时**自动隐藏 Agent**，在静止首页（`home`）、贴边集合（`library` / `inbox` / `desk` / `tray`，对应界面「文献库 / 待整理 / 在读 / 精读」）与独立阅读页均按需呼出；展开后顶栏居中放置极简收纳图标（不再占用右侧芯片区），左侧上下文旁增设可点击的**「接入端 / 官方模型下拉拉取 / 思考强度滑块（`关闭 / 低 / 均衡 / 深度 / 极深`）/ 操作权限」配置弹窗**，并与设置页保持状态同步。
3. **独立全屏阅读工作台与内置双语对照引擎**：点击任意文献切换至独立阅读视图，支持 `原文 + 笔记`、`双语对照`（**隐藏底层引擎品牌词，统一通过 `equalizeBilingualPageHeights()` 为成对页动态对齐最小高度，消除中英文不等高导致的 P2/P3 错位**；并结合页锚定同步滚动 + 双向同步翻页，支持**无需开启 Zotero 或手动安装外部命令行**在右栏直接点击`立即翻译此文`驱动随应用内置的翻译运行时生成译文）与 `专注阅读` 三模式（**顶栏分段控制器配备连续滑动胶囊指示器，副栏按目标模式就地平滑滑入/展开或折叠收起，保留原卷轴进度与未保存笔记草稿**），内置**不破坏原选区与文字可见性的非侵入式选区矩形高亮层（`.pdf-sel-rects-layer`）、跟手紧邻选区/鼠标与高亮块的绝对定位操作浮层（滚动实时追踪并自适应上下翻转）、暗夜模式可读的高亮前景色修复**、点击高亮弹出 Popover（改色 / 写注释 / 取消高亮）、Jasminum 风格「文献信息」卡片（识别 + 导入 JSON）与手写笔记区。
4. **设置中心与水平顶栏导航动效**：设置模式先以仿 Incipit 的 **4 列概览卡片网格**呈现在同一画布（支持由顶部栏实时检索过滤），点击卡片后进入 5 类分栏（外观与排版 / Agent 接入与分类 / `翻译与集成` / 工作区体检 / 关于）；**5 项导航栏（`.settings-nav`，统一保持 `12px` 圆角）整合进顶部水平工具条并配备连续滑动胶囊指示器，切换不同分栏时按顺序触发左/右方向滑动淡入（`slide-forward` / `slide-backward`）**，同时移除 `.reading-sidebar` 锐角毛玻璃底板。外观设置延续左侧控制栏 + 右侧黏滞常驻（`sticky`）效果预览卡与「重置 / 应用到全局」双栏布局；**切换 Agent 协议接入方式（ACP / 本地轻量模型 / 自定义兼容端点）与内置双语翻译引擎（Ollama / DeepSeek / OpenAI 兼容 / DeepL）时，均经 `subpanel-enter` 动效就地动态替换对应可编辑表单（CLI 命令、Runtime、Base URL、`spellcheck="false"`、API Key 显隐切换、支持一键拉取官方/本地模型列表的下拉选择器与可拖动 5 档思考强度滑块）**；其中`翻译与集成`默认标示翻译运行时`已内置就绪`（将高级外部命令覆盖收起折叠）并将 `Zotero 10 只读连接` 设为默认关闭的可选开关。
5. **仿 Incipit 静谧风格首次使用引导（`#onboarding-overlay`）与导出/操作历史**：首次打开且未写入 `localStorage["rla_v3_onboarded"]` 时展示 4 步轻薄毛玻璃新手引导（`01 独立零 Zotero 承诺与内置双语定位` -> `02 实时预览背景氛围与日/夜/跟随系统极性` -> `03 四边空间与居中检索图谱` -> `04 三模式阅读、笔记所有权隔离与可选设置直达`），支持键盘 `←`/`→`/`Esc`、随时跳过，并可在工具箱`初次使用引导`与设置「关于 -> `重新查看新手引导`」或 `#preview=onboarding` 重放；同时覆盖 4 种导出格式与双所有权过滤预览，以及含写前快照一键撤销的操作历史时间线。

### 10.2 非系统字体族与致谢边界

- **主排版字栈（禁用系统默认界面字体作主字面）**：西文展示与衬线正文采用 `Source Serif 4`，中文配对 `Noto Serif SC`（思源宋体）；无衬线可选配对采用 `Geist` + `Noto Sans SC`（思源黑体）；DOI 与代码数字采用 `JetBrains Mono`（全部为 SIL OFL-1.1 开放字体，详见根 [README 设计致谢与字体许可](../README.md#设计致谢与字体许可)）。
- **GPUI 接入计划**：交互定稿后，将对应 OTF/TTF 字体文件纳入独立应用资源并通过 GPUI `cx.text_system().add_fonts(...)` 注册，避免因平台或用户系统字体差异破坏暖纸阅读质感。
- **版权与借鉴声明**：设计审美、Edge 书桌/托盘结构与「西文 `Source Serif 4` + 中文 `Noto Serif SC`」双字槽思路借鉴自 [caelyreth/incipit](https://github.com/caelyreth/incipit)（参考其公开设计理念与 Issue #18 讨论），不复用其 AGPL-3.0 源码及保留版权的官方图标/品牌素材；`晴日草地 / 月下草坡` 全局主题致谢 **Koshish Shrestha**（开源仓库 [Desmosy/ranch-component](https://github.com/Desmosy/ranch-component) MIT、[koshish.dev/ranch/leaf-shadow](https://koshish.dev/ranch/leaf-shadow) `Crayon` 实例化彩铅笔触与纸纹着色思路及 [garden.koshish.dev](https://garden.koshish.dev)）与 **Jony（`@JonyChen95`）**（草地割字主视觉创意）；`草丝微风` 与 `潮涌海洋` 致谢 **yusen-dev/living-ascii**（[yusen-dev/living-ascii](https://github.com/yusen-dev/living-ascii) MIT，5×7 旋转笔触字符图集、鱼群式摆动与按格网色彩求解管线）；`墨池游鲤` 致谢 **Kailash（`@kail_designs` · ASCII Magic）**（像素格网发光游鲤字符美学灵感）。`流光渐变` 主题组（`沧蓝漏光` / `棱镜玻璃` / `暮色琥珀`）参考光学交叉漏光与柱面棱镜玻璃美学，全部采用原创程序化 WebGL2 着色器与 Canvas2D 实时渲染，不内置、捆绑或外链第三方图库静态位图资源。RLA 原型中的全视口 WebGL2 实例化彩铅草地、程序化林荫/草坡/海浪贴图、游鲤样条着色器、光学渐变着色器与整套植物/水墨/光学色板均为独立编写。

### 10.3 暖陶土配色、Living-ASCII 主题槽位与 ACP/MCP 接入规范

- **暖陶土激活色板与抽屉避让（修复悬停黑底隐身）**：废弃原激活态使用的近黑底色 `var(--ink)`，全部 `.edge-tab.active`、`.btn.primary`、`.chip.active` 与 `.msg-user` 统一切换为暖陶土/暖 linen 语义令牌（`--tab-active-bg` / `--btn-primary-bg` / `--chip-active-bg` / `--msg-user-bg`），并确保 `.edge-rail.*.edge-tab.active:hover` 显式保持高亮对比文字与高亮边框；同时将左右抽屉停靠偏移从 `98px` 拓宽至 `124px`，消除展开抽屉遮挡边缘标签的问题。
- **草丝微风（默认）/ 晴日草地（`meadow`）、Living-ASCII、流光渐变与自定义视觉主题体系**：借鉴并致谢开源项目 [yusen-dev/living-ascii](https://github.com/yusen-dev/living-ascii)（MIT License）、**Koshish Shrestha**（[Desmosy/ranch-component](https://github.com/Desmosy/ranch-component) MIT、[koshish.dev/ranch/leaf-shadow](https://koshish.dev/ranch/leaf-shadow) 与 [garden.koshish.dev](https://garden.koshish.dev)）、**Jony（`@JonyChen95`）** 与 **Kailash（`@kail_designs` · ASCII Magic）**，默认启用 **`草丝微风 · Living-ASCII`（`ascii-grass`）**，并在工具箱中以 5 项入口组织全部内置主题（`晴日草地 / 月下草坡`、`静默暖纸`、收拢三套字符主题的 **`ASCII 风格`**、收拢三套纯程序化光学渐变主题的 **`流光渐变`**、`+ 自定义视觉主题`）。
  - **工具箱 3 列布局、收拢二级分支与点击触发规则**：工具箱采用紧凑 3 列概览布局（`导出中心` | 合并的`阅读足迹与统计`单入口+`操作历史与快照` | `全局视觉主题`），顶部保留`跟随系统浅色/暗色主题`（`prefers-color-scheme`）开关；点击 **`ASCII 风格`**（`草丝微风` / `潮涌海洋` / `墨池游鲤`）或 **`流光渐变`**（`沧蓝漏光` / `棱镜玻璃` / `暮色琥珀`）可通过手绘三叉虚线展开各自 3 项子风格，关闭「跟随系统」时点击任一普通主题或某个子风格即可再经手绘双弯虚线直切`日间` / `暗夜`（**仅在点击上级行后展开，默认打开工具箱及纯鼠标悬停时一律不主动弹出；再次点击上级、点击空白处或按 `Esc` 收起**，外观设置与引导第 2 步同步收录对应主题）。
  - **`#living-gradient-canvas` 纯程序化光学渐变引擎（`grad-*`）**：覆盖三套原创 WebGL2 + Canvas2D 双极性主题：① **`沧蓝漏光`（`grad-blue-leak`）**（水平光学微棱横纹折射、深海明暗负空间对比与右侧交叉柔光漏光及光标轻移视差）；② **`棱镜玻璃`（`grad-fractal-glass`）**（竖向圆柱分形玻璃折射条纹、微幅色散与冰蓝紫罗兰光穹）；③ **`暮色琥珀`（`grad-amber-satin`）**（域扭曲暖琥珀地平线光晕、丝绒明暗与细腻胶片颗粒）。所有渐变主题完全以标准着色器代码离线生成，无外部静态图版权风险。
  - **`+ 自定义视觉主题（`custom`）`**：支持导入用户本机图片（PNG/JPG/WEBP/GIF）与无声循环视频（MP4/WebM）并在点击「应用到全局」后持久保存在本地浏览器 `IndexedDB`（刷新仍保留且不上传云端），或选用 6 组多点动态网格渐变（`暮山暖霞 / 深林暮青 / 陶土书案 / 星云深海 / 沧蓝漏光 / 棱镜霜蓝`）；提供 5 种渲染滤镜（「`原图静谧薄纱` / `光学漏光横纹` / `分形玻璃竖纹` / `Living-ASCII 字符矩阵` / `冷压彩铅纸纹`」）、细腻颗粒噪点滑块、柔焦与护眼薄纱滑块，并在导入图片后自动提取主强调色与界面明暗对比（`data-custom-surface` 自适应保持 `RLA` 与四边字标清晰），与设置页右侧实时小预览共享草稿确认流（桌面端 Tauri 2 复用离线文件读取与同一套 CSS/Canvas2D 管线）。
  - `meadow` 主题通过全视口 **`#living-meadow-canvas` WebGL2 实例化彩铅草地与 Transform Feedback 物理风场引擎**（内置 Canvas2D 自动回退）覆盖整页：**以竖屏约 `82,000` 根为面积基准随视口纵横比动态扩展实例数量（最高 `200,000` 根，超宽屏辅以微幅笔触与透明底纱补偿），确保宽屏与窄屏维持一致丰茂浓密的草地观感**；草叶区分为 4 类形态原型（细密矮草、弯弧草叶、宽叶受光草带、高挑细芦苇）搭配根粗梢尖非对称廓线与丛簇扇展倾角，沿程序化林荫日光光斑贴图、6 档精细抖动彩铅量化配色、屏幕空间 DPR 归一化冷压棉纸细腻纹理与双八度顺笔拉丝铺开，驱动刷新率无关的慢旋多向涡旋微风弹簧摆动物理及全局光标拂草微扰；静止首页通过 `#meadow-title-spacer` 实时坐标对齐，在笔触空间镂空并叠加**仅用于该主题的微幅上拱弧度（`±7.5°`）**细笔粉笔质感 **`RLA`** 割字层（进入子模式时平滑淡出并随柔光薄纱层转入低风速氛围）。
  - **`#living-ascii-canvas` 全视口 WebGL2 Living-ASCII 引擎**覆盖三套完整全应用日/夜主题（含 Canvas2D 实时预览与自动回退）：① **`草丝微风`（`ascii-grass`，默认）**与② **`潮涌海洋`（`ascii-ocean`）**共同使用 4× 超采样 `20×28` 抗锯齿微弯渐细胶囊笔画字符图集（10 级密度符 + 8 向×4 权旋转笔触，`LINEAR` 过滤）、涡旋梳理导向与多向交汇微风流场、双 MRT（格网颜色 + 连续方向张量与受光存在度）渲染、乒乓双缓冲时间 EMA 平滑 Pass（`ASCII_SMOOTH_FRAG`）及邻域平滑织物感着色求解（`ASCII_DRAW_FRAG`），在**完整保留原版 48,000 根摆动草丝与多层涌浪形态**与轻快自然律动的同时消除满屏离散翻字闪烁、波谷/阴翳高密噪点与高反差眩光，并对日间降低首页雾化底纱、校准清透日光与晴海色彩以保持通透观感；③ **`墨池游鲤`（`ascii-koi`）**采用**输入与滤镜解耦的 6-Pass WebGL2 管线**（默认内置 **路线 B 纯程序化多 Pass 方案**）：Pass 1 由瘦长流线型 `512×256` 锦鲤源贴图（体长肩宽约 `8.1:1`、贴体后掠胸鳍、连续红橙金脊光带与肩侧冰白高光、约 `21%` 俯视竖直渐变尾鳍）在 `2×` 格网分辨率离屏 FBO 按 `38–44 × cellPx` 视口定长，沿带最小转弯半径约束与前瞻边界软转向的随机路点等弧长轨迹重建 `24` 节点 `S` 波样条并配合 `safeNorm` 扭曲采样，叠加水面反光与外圈水波→ Pass 2 通用 `11px` 方形发光 LED 格网与 `24×24` 抗锯齿细等宽字符图集矩阵（对齐 `u_gridCells` 2×2 采样与 `sampleSrcSafe` 越界隔离、暗场/高光双对比度字符配色及极淡十字网格线，支持深墨发光暗夜与宣纸朱砂日间）→ Pass 3–6 多级 Dual Kawase Bloom 辉光与光学合成；该方案兼顾极低 GPU/功耗占用、任意窗口比例缩放适配、鼠标水波及点击引游/避让交互与零外部素材版权风险；**未来 Tauri 2 桌面端兼容扩展（路线 A1）**：因 Pass 2–6 后处理滤镜已与输入源彻底解耦，后续接入 Tauri 2 桌面端时，默认保留轻量可交互的路线 B 程序化游鲤，同时支持将 Pass 1 输入纹理直接切换为本地无缝循环视频（`<video>`）或用户自定义本地图片/视频，复用同一套发光 ASCII 格网与多级 Kawase Bloom 管线；其余主题首页保留水平 `RLA` 主标。
  - 全应用所有卡片、工具箱、设置、底部 Agent 与全屏阅读工作台均统一启用高对比半透明毛玻璃；设置页外观项延续**先草稿预览（含实时动态小预览）、点击「应用到全局」才切换全局**的机制，支持随时重置。
- **连续空间画布、FLIP 居中检索滚轮列表、首次引导与文献阅读往返导航（对齐 Incipit 空间动线）**：弃用深色遮罩模态弹窗与独立视图硬切换，将首页与边栏集合、设置、工具箱、阅读统计、导出、历史收敛为同一 `#view-studio` 连续画布。首次打开弹出静谧风格 **4 步首次使用引导（`#onboarding-overlay`）**（支持引导内实时预览主题/明暗极性、`localStorage` 记忆状态及设置/工具箱随时重放）；首页直接输入检索关键词时，触发 **FLIP 平滑位移动画将搜索框移至屏幕视觉中心舒适带（`.field-search-centered`），下方就地展示限高可鼠标滚轮浏览的单列紧凑匹配列表（`.search-results-drawer`）** 而不上顶屏边或整屏铺满卡片；仅在进入专题、工具箱或设置等全景网格模式时平缓上收顶部。左右「`文献库` / `待整理` / `在读` / `精读`」贴边模块采用 Incipit `p2` 式**无胶囊外置通透字标（左「图标 + 文字 + 纯数字」、右「文字 + 纯数字 + 图标」）+ 素净露边 `60px` 纸卡**（静止态预览内容隐藏为 `opacity: 0`，悬停时平滑滑出并淡入前 3 篇可直达点击的文献摘要）；点击后顶部就地生成激活过滤胶囊（`[标签 ×]`），中央工作区按左右底对应方位平滑滑入，设置概览采用 4 列可搜索网格、工具箱采用 3 列网格。从全屏阅读工作台进入「`导出`」或「`设置`」时记录 `returnToReading` 返回栈（含当前文献 ID、双语/笔记模式与阅读滚动位置），顶部提供`← 返回文献`按钮且 `Esc` / 点击空白背景可逐级返回当前正在阅读的文献页，阅读顶栏「精读」状态与边栏「精读」列表双向联动；左下角设置齿轮（`#corner-settings-btn`）与 `···` 工具箱按钮（`#corner-tools-btn`）交互完全统一。
- **阅读足迹热力图（GitHub + 微信读书风格）、选段直接注释与 `.pdf` 预览字体导出**：
  - **阅读足迹与统计（`stats`）**：工具箱内新增「`阅读足迹与统计`」模块，提供 4 项关键指标、GitHub 式近 365 天 53 周连续网格阅读热力图（支持点击任意日期格回看当日阅读时长、批注数与直达对应文献）及微信读书式「`周总结 / 月总结 / 年总结`」周期切换、柱状时长图、专题投入分布条与统计简报导出；打开阅读、变更精读状态、划线批注与保存笔记时实时写入本地统计账本。
  - **划词选段直接注释**：阅读工作台拖选浮条 `.sel-bar` 新增`注释`入口，点击后保持非侵入式选区高亮框（`#pdf-sel-rects-orig`）不消失，并在选区旁展开多色注释输入浮层，一键创建带批注的高亮条目与侧栏记录；侧栏同步提供快速`编辑注释 / + 注释`按钮。
  - **新增 `.pdf` 排版导出与所见即所得预览**：导出中心新增 `PDF 排版 (.pdf)` 格式，支持 `思源宋体 + Source Serif 4` / `思源黑体 + Geist` / `楷体手札` / `等宽学术` / `自定义本机字体名` 切换与纸张（`A4` / `Letter`）/ 字号设定，并在下方提供所见即所得白色纸面分页预览与打印/另存 PDF 流程。
- **内置双语即时翻译、官方模型列表拉取与页锚定同步翻页**：阅读端与设置页以「`双语对照` / `内置双语翻译引擎`」隐藏底层工具品牌，随应用内置版面与公式保留运行时（桌面端规划经 Tauri Sidecar + AGPL-3.0 进程隔离接入 `PDFMathTranslate-next` / `BabelDOC` 并保持 Trait 解耦），免除用户安装外部 CLI；支持在「`Ollama 本地` / `DeepSeek` / `OpenAI 兼容` / `DeepL`」间切换并在下方**经 `subpanel-enter` 动效实时替换对应可编辑服务表单**（Ollama 本地 `/api/tags` 拉取、DeepSeek/OpenAI Endpoint、支持拉取官网/端点模型目录与手动 ID 回退的模型下拉框、API Key 显隐切换、DeepL Auth Key 与 API 档位，及默认折叠的高级外部命令路径覆盖），**无需打开 Zotero** 即可在阅读双语分栏直接点击`立即翻译此文`生成译文；双语模式下支持**页锚定滚动同步**与左右工具栏翻页双向同步（关闭「同步翻页」则恢复两侧独立翻页），避免不等高双栏页面错位。
- **界面零 Emoji 与极简文案原则**：全部关闭、收藏、翻页、日夜图标、安全状态与 Agent 标识均采用单色线性 SVG 或纯文本胶囊，去除不必要的功能说明性长句。
- **Agent 介入设置、ACP 会话声明模型与连续可滑动思考强度条**：设置中心移除令人困惑的「获准云端模型」默认卡片，改为**第一层 ACP Client（`dsh --profile acp` / Claude Code / Codex CLI 适配器）+ RLA 本地 MCP Server**，配合**第二层可选本地轻量模型（Ollama / llama.cpp / LM Studio）或自定义兼容端点**。ACP 模式下从当前 Agent 运行时能力声明同步所提供的模型列表（如 Codex CLI / Claude Code / DSH 自身暴露的模型），而本地引擎与自定义端点分别走本机 `/api/tags`、`/v1/models` 及 `models.dev` 公开目录读取；思考强度条（`step=0.01`）支持连续丝滑拖动并在松手或点选刻度时经 `requestAnimationFrame` 缓动贴靠至 `关闭 / 低 / 均衡 / 深度 / 极深` 5 档。Lody 会话内角色工具仅在外部 Lody 会话中经 RLA 本地 MCP Server 反调，不作为外部独立 ACP 服务端。
