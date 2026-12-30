# 变更记录

本文件记录 RLA 的主要变更历史。

## [0.1.28] - 2026-12-30

### 优化与改进

- **大列表返回位置恢复、分批展开与稳定分页（参考 `037 Long Lists`）**：按视图与筛选条件持续保存 `#studio-scroll` / `#search-results-scroll` 滚动位置与已展开批次，阅读论文后点击「← 返回工作台」首帧无跳动还原原位；文献网格超过 60 篇默认首批显示 48 篇并提供「显示更多（还有 N 篇）」与收尾提示，同时为文献卡片、检索行、操作历史与 Zotero 条目启用 `content-visibility: auto`；操作历史与 Zotero 导入预览升级为每页 25 条固定 7 槽位分页器，Zotero 分页条贴底固定并明确区分「全选本页」与「全选全部」、跨页保留勾选。
- **阅读侧栏长摘要渐隐折叠与防挤压打磨（参考 `037 §3` / `036 Sidebar Styles`）**：超长摘要默认折叠并以 CSS `mask-image` 底部渐隐（适配全部透明/动态主题），支持平滑展开/收起并在收起时带回顶部；阅读侧栏折叠动画改为外层裁切 + 内层定宽防文字重排（`420ms cubic-bezier(0.32, 0.72, 0, 1)`），新增 `Cmd/Ctrl + \` 侧栏折叠快捷键；优化窄窗保护，`960px` 窗口下保底 PDF 正文区 `≥ 560px` 且笔记栏与 AI 栏像素对齐，`≤ 915px` 自动转为 Floating 浮层覆盖。
- **双语 README 致谢同步**：更新 `README.md` 与 `README.en.md`，补齐已借鉴/集成的开源项目与生态许可说明。

### 修复

- **修复 Mermaid 放大预览长图裁切与 Windows 暗色模式白色滚动条**：Mermaid 预览窗默认自适应缩放完整展示纵向长图，支持 `−` / `100%` / `+`、`Ctrl/Cmd + 滚轮` 缩放与拖拽平移，且点击图表 SVG 即可放大；在根元素声明 `color-scheme: light/dark` 并将全局滚动条升级为 6px 半透明无箭头细条（兼容 Windows WebView2 暗色模式）。

## [0.1.27] - 2026-12-29

### 新增与升级

- **AI 伴读升级为「ChatGPT 风格富流式 Markdown + 内联主题融合 IUI」混排引擎**：同一条回复支持精炼 Markdown 正文与内联 ```` ```iui ```` 可交互组件混排；接入 `markdown-it`（GFM 横向滚动表格、引用块与安全外链）、`KaTeX + mhchem`（数学与 `\ce{...}` 化学方程式，流式未闭合公式防闪烁）、`highlight.js`（科研常用语言高亮 + 顶栏一键复制）、`Mermaid` 矢量图懒加载（自动适配主题配色、支持图表/源码切换与点击放大预览）、`idiomorph` 增量 DOM 补丁（流式不闪屏、可随时划选复制）以及行内 `[P2]` / `[P21–P22]` 胶囊页码回跳。
- **AI 回复改为无框通栏排版并修复 IUI 主题融合**：去除 AI 回复外层卡片边框释放侧栏宽度；覆盖 `@open-intelligent-ui/web` 默认深灰亮蓝内联配色并隔离全局未分层样式重置，使内联交互卡片自动融入 RLA 全部明暗/视觉主题并完整保留组件内边距与边框。

### 修复

- **修复全局滑块/标签切换向左动画缺失与中断问题**：设置详情页内异步回调（诊断/ACP/网关/更新）改为局部刷新 `#settings-content`，不再重建 `#settings-detail-nav` 打断滑块滑动与内容区方向滑入；修复阅读视图 `#reading-mode-segmented` 在 `16ms` 内被全局同步取消动画以及双语栏单帧 `rAF` 跳帧问题；补齐 `.reading-side-tab-thumb` / `.settings-nav-thumb` / `.seg-thumb` 双向对称缓动、GPU 合成层及窗口缩放/字体就绪校准。

## [0.1.26] - 2026-12-29

### 优化与改进

- **本地网关模型自动同步**：启动应用、进入「设置 → Agent」、切换网关/接入模式及打开伴读配置浮层时自动探测并静默拉取模型列表（带节流防抖）；修复 `gateway:auto` 与具体网关标识之间的模型桶错位问题，并为「论文整理专用模型」补齐网关模型自动补全。
- **AI 伴读「深度思考」默认折叠**：流式回复与历史消息中的思考过程默认收起，减少阅读干扰；用户手动展开后在流式更新期间自动保持展开状态。
- **AI 伴读输入区瘦身**：精简底部多行冗余控件，进入对话后自动隐藏快捷提问条，将上下文范围、模型配置、页图附件与发送按钮整合为单行紧凑工具栏。
- **设置 → Agent 视觉与控件升级**：4 张接入模式卡片调整为单行四列布局（`960px` 最小窗口宽度起始终单行）；「思考强度」重构为凹槽按键式 5 挡分段控制器（支持方向键无障碍切换、纯 CSS GPU 平滑滑动与全主题自适应）。

## [0.1.25] - 2026-12-29

### 新增

- **AI 伴读与论文整理升级为轻量流式 Chat + 动态本地网关接入**：默认切至「本地网关（推荐）」模式并保留「高级：ACP 协议」兼容旧配置；新增三层动态本机网关探测器（通过系统实时监听进程/端口 + Magpie / CC Switch 只读配置端口发现 + 并行探活，不读取任何密钥文件），支持 OpenAI SSE / Anthropic SSE（含 `cache_control: ephemeral` 自动缓存与降级重试）/ Ollama NDJSON 实时流式回复、深度思考折叠、随时停止、多轮历史与独立「论文整理专用模型」。
- **Chat 模式高质量 PDF 伴读、图表视觉与会话持久化**：按页缓存 PDF 正文（≤100k 字符全文稳定前缀缓存；超长 PDF 自动生成页码索引 + `P1–P2` + 当前页 `±1` + `@Pxx` 显式提及 + 本地 BM25 智能选页）；新增一键「当前页图」多模态视觉附件开关与回复中可点击 `P3` / `[P3]` 页码回跳；基于现有 SQLite v2 懒建表实现按文献与全局隔离的多会话持久化（含历史对话切换、删除、重新生成与编辑重发）。
- **阅读视图「文献信息」支持一键跳转文章主页**：新增「文章主页 / arXiv 主页 ↗」按钮与可点击 `DOI` 外链，导入/在线补全自动落库来源 `url`，后端仅放行 `http://` / `https://` 安全唤起系统默认浏览器。

### CI / 发版

- 发版工作流新增 `platforms` 选项（`all` / `windows`），支持小版本快速仅构建发布 Windows 安装包及签名更新清单，大版本一键全平台发版。

## [0.1.24] - 2026-12-29

### 修复

- **修复导入二进制/压缩流 PDF（如 arXiv / pikepdf 文献）时报错闪退**：重写 `rla-pdf` 离线元数据提取器，直接基于原始字节 `&[u8]` 有界扫描 XMP、Info 字典、`/DOI`、未压缩流与 DOI，消除此前 `bytes_to_latin1` 转换导致的 UTF-8 字符边界越界 panic、偏移错位与中文/特殊符号 XMP 乱码。
- **加固 Windows 本地 PDF 导入稳定性**：将 `import_local_paper` 改为异步 Tauri 命令（通过 `spawn_blocking` 在后台线程执行文件读取、SHA-256、复制与元数据提取，避免在 WebView2 回调线程持锁阻塞或崩溃）；限制工作区目标 PDF 文件名主干长度为 72 字符以规避 Windows `MAX_PATH` 限制，并使用临时文件原子替换写入防止残留 0 字节损坏副本。

## [0.1.23] - 2026-12-23

### 新增

- **AI 伴读接入 Open Intelligent UI 交互式渲染**：集成 `@open-intelligent-ui/web` 按需懒加载渲染，可在底部/右侧伴读栏与 Agent 配置浮层一键切换，支持流式交互组件展示与本地主题色映射。
- **单篇 AI 伴读读取当前 PDF 正文（仍严格隔离手写笔记）**：新增 `AgentConfig.share_pdf_text_in_reading_ai`（默认开启，可在 Agent 配置浮层随时切换），复用 PDF.js 文档缓存按页（`[P1]`、`[P2]`…）提取当前阅读 PDF 纯文本并传入 ACP 与 HTTP/Ollama 单篇问答，追问自动复用会话不重复发送。
- **接入 OpenAlex / arXiv 在线文献检索与题录补全**：新增文献检索导入弹窗（支持按来源筛选、查重与 OA PDF 一键下载导入）及阅读视图「在线补全」按钮；同时在「设置 → Agent」与「工具箱」提供 `google-deepmind/science-skills` 科研技能包离线/在线检测、安装与分组注入管理。
- **阅读视图「在读」栏横向折叠收纳**：支持一键收起/展开在读文献列表并记住折叠状态，给窄屏阅读留出更多空间。

### 优化与改进

- **默认点击关闭直接退出 + 可选托盘驻留 + 单实例唤醒**：新增 `close_to_tray` 偏好（默认关闭），点击窗口 `×` 直接彻底退出且不残留系统托盘图标；可在「设置 → 关于与更新」按需开启「关闭窗口时最小化到系统托盘（两段式休眠）」。同时引入无新增依赖的本地单实例锁与回环唤醒机制，重复启动自动唤起已有窗口，杜绝双开重叠窗口与重复托盘图标。

### 修复

- **修复译文高亮未显示与跳转失效**：在「原文 + 笔记 / 专注阅读」模式下切至译文 PDF 划选高亮可即时绘制在译文页上；点击侧栏 `译 · P1` 高亮项可自动切换至译文并滚动定位。
- **修复期刊引用串被误判为摘要**：`rla-pdf`、离线 PDF.js 题录提取与在线补全统一过滤 Wiley 等期刊引用字符串（如 `Angewandte Chemie 2024.136:e202411086`），确保点击「提取题录」或「在线补全」可正确填充真实摘要。

## [0.1.22] - 2026-12-22

### 新增

- **两段式渐进系统托盘休眠**：关闭主窗口默认最小化至系统托盘（支持托盘左键唤起与右键菜单「显示 RLA / 立即深度休眠 / 退出 RLA」）。第一阶段立即隐藏窗口并触发低内存挂起（Windows 叠加 WebView2 低内存目标与无任务时 `TrySuspend`），切回 `< 50 ms` 秒开；闲置满 10 分钟且无活跃翻译、Sidecar 安装或 AI 对话时进入第二阶段，将当前视图、文献与页码会话状态暂存在 Rust 宿主并销毁 WebView，常驻内存压至轻量级，重新唤起自动恢复现场并延后 250 ms 启动 WebGL2 背景。

### 优化与改进

- **WebView2 / WKWebView 无感性能与内存优化**：为实时背景渲染器统一引入帧率与 DPR 上限、Uniform 缓存、按需着色器编译、隐藏/切换时彻底释放 WebGL2 上下文并精简非激活态 `backdrop-filter` 合成层；将 `pdfjs-dist`（含离线 PDF 题录提取）改为按需懒加载，增加 PDF 文档 LRU 缓存与离屏页画布虚拟化，离开阅读视图自动释放 PDF 画布内存。

### 修复

- **修复阅读视图右侧栏「笔记与摘要 ↔ AI 伴读」切换动画错位**：消除切换时 AI 伴读面板从底部弹出以及笔记栏反向跳动的问题，改为与顶部滑动指示条严格同步的双向纯水平滑入/淡入过渡；同步修复开启 AI 伴读后点击返回工作台时底部对话台残留展开状态的问题。

## [0.1.21] - 2026-12-22

### 新增

- **阅读统计「分享简报」PNG 导出**：将原「复制统计简报 (.md)」升级为「分享简报」，支持在弹窗内预览并导出 `1200×1480` 高清主题 PNG 简报（自动复用当前实时主题背景，包含 RLA 图标与名称、核心阅读指标、柱状图、26 周热力图与 Top 4 专题，通过非覆盖写入并校验 SHA-256 保存到本地）。
- **应用内与 GitHub Release 同步展示更新内容**：发版流水线自动从 `CHANGELOG.md` 提取当前版本变更写入 GitHub Release 页面与签名清单 `latest.json`；桌面端「设置 → 关于」支持在发现新版本时渲染完整更新日志，并可随时展开查阅当前与历史版本更新记录。

### 优化与改进

- **阅读视图动效与交互打磨**：为双语阅读工具栏（`双栏 | 仅译文 | 仅原文`）与分栏切换加入滑动滑块与平滑过渡；统一右侧栏「笔记与摘要 ↔ AI 伴读」双向切换动画并新增滑动指示条；为「核验指标与高亮」增加平滑折叠/展开切换。
- **阅读统计过渡动画**：为 `周总结 | 月总结 | 年总结` 切换加入滑动滑块、柱状图与专题条错峰入场，以及无版面抖动的等宽数字递增动画。
- **文档完善**：在双语 README 中补充已使用的 Tauri 插件、PDF.js、内置字体、翻译侧车、ACP 适配器与 Zotero 连接器等生态组件说明。

## [0.1.2] - 2026-12-21

### 修复与改进

- **统一以论文标题展示文献**：AI 归类理由、聚类/归类 `diff_preview` 以及前端引用文献、在读切换、返回文献、统计和导出按钮全部改显论文标题（优先 `title_zh`，其次 `title`，超长截断并保留悬停完整标题），不再直接展示内部主键（如 `p-...`、`zot_...`）。
- **Zotero 导入默认过滤非论文与插件记录**：在 Zotero 10 导入预览与按专题批量导入中默认过滤 `Chartero` 阅读历史、Better Notes/模板配置、无学术元数据的插件 JSON 记录、非论文条目类型及空标题/无作者期刊 DOI 摘要且无 PDF 的占位记录；支持在弹窗内按需切换查看已过滤项，只要存在任意 PDF 附件或有效学术元数据均保留。

## [0.1.1] - 2026-12-21

### 新增

- **Ed25519 签名应用内更新**：接入 Tauri 2 官方 `tauri-plugin-updater` 与 `tauri-plugin-process`，通过 GitHub Releases `latest.json` 分发并在本地执行 minisign 验签后安装重启；`AppPreferences.check_updates_on_startup` 默认开启（启动 2 秒后静默非阻塞检查，仅在发现新版时弹出「查看更新」提示，绝不自动下载或重启，可在「设置 · 关于」随时关闭）。发版流水线支持在配置 `TAURI_SIGNING_PRIVATE_KEY` Secret 时叠加 `tauri.updater.conf.json` 生成各平台 `.sig`、macOS `.app.tar.gz` 与 `latest.json`。

### 修复与变更

- **桌面端 5 项修复**：真实 AI 待整理区分类（ACP / HTTPS / Ollama + 显式离线规则回退）、纯 Rust 与离线 PDF.js 题录及正文提取（不覆盖手写笔记）、免费翻译后端真实探测与流式进度及 429/403 限流中止诊断、Codex ACP `session/set_config_option` 参数兼容，以及应用名称统一为 `RLA`。
- **统一版本号至 `0.1.1`**：对齐 `rust/Cargo.toml`、`rust/apps/desktop/src-tauri/Cargo.toml`、`tauri.conf.json`、`package.json`、`package-lock.json` 与前端默认回退版本号至 `0.1.1`。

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
