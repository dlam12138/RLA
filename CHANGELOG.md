# 变更记录

本文件只记录正式项目根 `E:\RLA` 的变更。参考树中的旧版本号和变更记录不代表根项目发布。

## Unreleased

### 新增

- 升级交互原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html) 与 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 8 项交互、工具箱、阅读批注、导出与自定义主题体验：① 工具箱「全局视觉主题」与「明暗极性」合并并支持「跟随系统浅色/暗色主题」（关闭时主题行右侧浮现手绘感虚线分叉连接`日间`/`暗夜`按钮，开启则隐藏极性分叉，设置页同步该开关）；② 思考强度条升级为连续可滑动（`step=0.01`）配合松手/点选缓动贴靠，且 ACP 接入改为同步「Agent 本身提供的模型（会话能力声明）」而非外部官网目录；③ 首页输入检索词时搜索栏居于屏幕中心视觉舒适带（`.field-search-centered`），仅进入集合/工具/设置全景网格时上收顶部；④ 工具箱新增 GitHub + 微信读书式「阅读足迹与统计」（近 365 天 53 周连续网格热力图及单日详情 + 按周/月/年总结与 SVG 时长分布图）；⑤ 阅读划词选段浮条新增`注释`按钮与保选区的多色批注浮窗及侧栏快速编辑注释；⑥ 导出中心新增 `PDF 排版 (.pdf)`（支持分页纸面实时预览、5 档预设/自定义本机字体与纸张字号配置）；⑦ 从文献阅读页进入「导出」或「设置」时保留 `returnToReading` 返回栈与`← 返回文献`按钮，按 `Esc`/空白点击或返回均可直达原阅读页及滚动进度；⑧ 全局视觉主题新增「+ 自定义视觉主题」（导入本地图片/视频或预设渐变 + 原图薄纱 / Living-ASCII 字符矩阵 / 彩铅纸纹滤镜及强调色定制），同步支持设置右侧实时草稿预览与全应用自适应毛玻璃。
- 修复交互原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html) 与 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 中 `墨池游鲤（ascii-koi）` 的浏览器边界畸变缺陷并将固定游道升级为随机游曳：① 为 `KOI_SOURCE_FRAG` / `KOI_MATRIX_FRAG` / `KOI_BLOOM_PRE_FRAG` 补充精确格网坐标对齐、`u_spine` 安全归一化（`safeNorm`）与越界纹素隔离采样（`sampleSrcSafe`），消除半高/非整倍视口边缘与触边时的采样错位和边沿拖影；② 将原先在屏幕边缘容易急停对折的固定正弦轨迹替换为带最小转弯半径约束的随机路点游曳、前瞻边界软转向与等弧长轨迹重采样，支持缩放窗口刚性平移及点击池面轻度引游/避让，同步保持约 `8.1:1` 瘦长体态。
- 优化交互原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html) 与 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 中 `墨池游鲤（ascii-koi）` 比例及两个草地主题的多样化风场与草叶造型：① `ascii-koi` 改用瘦长流线型约 `8.1:1` 游鲤轮廓（窄肩紧贴后掠冰白透明胸鳍、连续红橙金脊背发光与肩侧细长冰白辉光、约 `21%` 俯视竖直渐变尾鳍）绘制 `512×256` 源贴图 `createKoiSpriteCanvas()`，并在 `tickGlobalAscii` 按 `38–44 × cellPx` 做视口格网定长与切为长斜角大转弯游道（消除半高窄屏窗口下的缩水与对折蜷曲，同步复用至设置页 Canvas2D 预览）；② `晴日草地 / 月下草坡（meadow）` 细分为 4 类植物草叶原型（密矮羊茅、经典弯草叶、宽叶日照草带、高挑细野燕麦）配合非对称根粗梢尖轮廓、丛簇扇展角与随时间缓转的多向旋风涡流；③ `草丝微风（ascii-grass）` 引入微弯渐细图集笔触、高曲率涡旋流场贴图、多向斜交阵风波与慢旋风向角，打破单一方向排刷感。
- 优化交互原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html) 与 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 中 `草丝微风（ascii-grass）` 与 `潮涌海洋（ascii-ocean）` 的久看护眼光学表现、自然律动速率与日间清透观感（完全保留原版草丝与海浪形态及 `ascii-koi` 6-Pass LED 管线）：① 将字符图集升级为 4× 超采样 `20×28` 抗锯齿胶囊笔画并启用 `LINEAR` 过滤；② 为草地与海洋引入双 MRT 连续方向张量与受光存在度输出，使云影草谷与深海波谷退为柔和静默留白；③ 新增乒乓双缓冲 `ASCII_SMOOTH_FRAG` 时间 EMA 平滑与 S 曲线字符连续交叉混合，消除离散切字闪烁，并在提速风场（`42s` 周期 / `0.92×` 振幅）与海浪（`0.85×`）的同时收紧 EMA 响应保持跟手；④ 在 `ASCII_DRAW_FRAG` 中实施邻域双线性底色平滑与织物版画式柔和微反差，并下调日间首页薄纱雾化（`baseHomeVeil`）与提升日光饱和/水色清透度以消除日间灰蒙感。
- 改进交互原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html) 与 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 6 项视觉与交互细节：① 全子视图（文献库/收件箱/书桌/托盘/工具箱/导出/历史/设置概览与详情）支持点击空白背景区经共享 `navigateStudioBack()` 逐级返回上一级；② 文献库分类升级为对齐 Zotero Local API v3（`collections` + `parentCollection` 与多集合归属）的两级父子过滤树与路径徽标跳转；③ 强化动画主题下的 `.mode-filter-chip` 高对比毛玻璃视觉识别度；④ 优化 `ascii-grass` 与 `ascii-ocean` 久看护眼体验（增大整数倍格网降高频刺眼度、放缓涌浪与摇曳速率、柔化字形反差并增加中央柔雾呼吸区）；⑤ 修复阅读器拖选时破坏选区与 `<mark>` 暗夜黑字缺陷，保留非侵入式选区高亮层并让 `.sel-bar`/`.hl-popover` 跟手紧邻选区及随滚动同步，同时加入 `equalizeBilingualPageHeights()` 对齐 `pdf2zh` 双语成对页（消除 P2/P3 错位）；⑥ 为 `.settings-nav` 等容器补充 `12px` 圆角并移除 `.reading-sidebar` 锐角毛玻璃底板。
- 确立桌面端采用 **路线 1（Rust 8-crate 无头核心 + Tauri 2 无边框桌面 + 离线 PDF.js + 原生 WebGL 首页氛围）** 为主线（原位保留 `rust/apps/gpui-future` 作纯原生 GPU 实验分支），同步更新交互原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html)、[独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 与 [README](README.md#设计致谢与字体许可)：将首页与边栏集合、设置、工具箱（导出/历史/全局主题/明暗外观）收敛为仿 Incipit 的连续空间画布 `#view-studio`（调整 `Keep what you read.` 间距留白、顶部标题/搜索框平滑上推、就地生成可关闭过滤胶囊与 `panel-glide`/`tab-enter`/`subpanel-enter` 切换动画），升级默认全应用级 **「晴日草地 / 月下草坡（`meadow`）」为全视口 WebGL2 实例化彩铅草地引擎**（致谢 Koshish Shrestha [`Desmosy/ranch-component`](https://github.com/Desmosy/ranch-component) MIT / `koshish.dev/ranch/leaf-shadow` `Crayon` / `garden.koshish.dev` 与 `@JonyChen95`：`#living-meadow-canvas` 基于 `82,000` 根纤细弧形变窄彩铅笔触、Transform Feedback 刷新率无关固定步长微风弹簧物理、程序化林荫日光贴图、6 档精细抖动彩铅配色、DPR 归一化冷压棉纸微粒与顺笔拉丝、光标拂草推力、笔触空间镂空+仅限该主题微幅上拱弧度（`±7.5°`）的细笔粉笔 `RLA` 割字层及子模式柔光薄纱层构成），并实装三套全应用级 WebGL2 Living-ASCII 主题（致谢 [`yusen-dev/living-ascii`](https://github.com/yusen-dev/living-ascii) MIT 与 Kailash `@kail_designs` ASCII Magic）：**「草丝微风（`ascii-grass`）」**（`48,000` 根各向同性 MRT 摆动草丝 + 5×7 旋转笔触图集与按格网色彩求解）、**「潮涌海洋（`ascii-ocean`）」**（域扭曲多层涌浪、浪尖碎沫与 5×7 旋转笔触）及 **「墨池游鲤（`ascii-koi`）」**（采用默认内置 **路线 B 解耦 6-Pass 管线**：离屏 `2×` 格网软边修长锦鲤源纹理 → 通用 `11px` 发光方格与 `32×32` 高清细等宽字符图集矩阵 → 3 级 Dual Kawase Bloom 光学辉光合成，支持深墨荧光暗夜、宣纸朱砂日间、鼠标水波与点击摆尾加速，并登记未来 Tauri 2 桌面端兼容 **路线 A1 自定义本地视频/图片输入**），联动全应用毛玻璃卡片/阅读工作台与设置页实时预览，并通过本机无头 Edge WebGL2 实机双帧动效差异、放大特写、交互与多视图截图校验；四枚贴边预览卡片悬停滑出前 2 篇摘要并在画布中央展开，左下角 `···` 工具箱按钮统一为与设置齿轮完全一致的一键 4 列概览切换逻辑（再点或 `Esc` 回主页）；Agent（ACP / 本地轻量模型 / 自定义兼容端点）、`pdf2zh`（Ollama / DeepSeek / OpenAI 兼容 / DeepL）与首页底栏弹窗统一支持按需拉取官方/本地模型列表（`models.dev` / `/models` / Ollama `/api/tags` + 离线官方目录快照回退与可选手动 ID、`spellcheck="false"`），并参考 `yetone/magpie` 与 `cc-switch` 加入实时同步的 **5 档可拖动思考强度滑块（`关闭 / 低 / 均衡 / 深度 / 极深`）**；设置/工具箱/导出/历史子模式下自动隐藏底部 Agent，展开态居中置入收纳图标并同步设置；外观设置延续左侧控制 + 右侧 `sticky` 效果预览与「应用到全局」操作条；支持 `pdf2zh` 无需 Zotero 一键独立翻译、页锚定双语同步滚动/双向翻页及全原型零 Emoji 规范（本轮未改写 `rust/` 代码）。
- 登记 Incipit 风格静谧书房与全套前端交互及开放字体规范，并提供独立单文件完整原型 [rla-home-v3.html](docs/prototypes/rla-home-v3.html)（含居中大写 `RLA` + `Keep what you read.`、左右边缘弹簧展开小窗、可完全折回底边的 Agent 对话台、全屏 PDF/`pdf2zh` 双语与高亮批注阅读工作台、5 栏实时设置中心、导出预览与撤销历史；暂未改写 `rust/` 代码）；同步在 [README](README.md#设计致谢与字体许可) 注明借鉴自 [`caelyreth/incipit`](https://github.com/caelyreth/incipit) 的设计边界与字体许可，在 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md#10-首页静谧书房交互与字体规范登记v3-原型) 登记后续 GPUI 字体嵌入规划。
- 落地独立 Rust 工作台 **纯原生 GPUI 桌面端首版**（`rust/apps/gpui-future`，`rla-gpui`）：在不改动 `rust/crates/*` 无头核心的前提下，结合 `gpui-kit 1.0.0`（官方 `gpui 0.3.0` + `gpui-component 1.0.0` 中文 IME / 自绘 `TitleBar`）与纯 Rust `hayro 0.10.0` PDF 引擎（上下连续滚动与可见区前后 ±2 页并发后台预渲染、鼠标拖拽文本选区与 `Ctrl+C` 复制、四色持久高亮与按页双语对照分栏落盘 `<workspace>/annotations/<paper_id>.json`、Windows 系统 CJK 字体回退与自定义 `Device` 归一化定位），接入 `rfd 0.18` 原生打开/保存/导入 P3 译文/选目录对话框、`rla-cli attach-pdf` 本机 PDF 关联命令与 `windows_subsystem = "windows"` 无黑框窗口；完成 `cargo test`（5/5，含 4 份实测学术 PDF 光栅化、拖选重定位、分段与标注持久化）、`cargo clippy --all-targets -- -D warnings` 零警告、无头工作区 `cargo test --workspace --locked`（17/17）并构建出原生 [`rla-gpui.exe`](rust/apps/gpui-future/README.md)（GUI 窗口视觉、拖选交互与中文 IME 体验待用户实机启动核验）。 [GPUI 原生端](rust/apps/gpui-future/README.md) · [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md)

- 落地独立 Rust 工作台 **M2 桌面端**（`rust/apps/desktop`）：基于稳定版 Tauri 2（`tauri 2.13.1`、`tauri-plugin-dialog 2.9.0`）、显式 Typed IPC（零 localhost 端口，独立 `[workspace]` 不污染无头 `crates/`）与离线打包 `pdfjs-dist 6.5.438`，接入 Incipit 风格 Field/Reading/Desk/Tray、Global AI 整理与一键撤销、本地有界 `.pdf` 读取（`<= 64 MiB` + `%PDF-` 校验）、手写笔记/收藏持久化、本地证据问答及原生系统对话框多格式导出；完成 `tsc --noEmit`、`vite build`、桌面测试（2/2）、无头工作区测试（17/17）、双端 `clippy -D warnings` 零警告并构建出原生 `rla-desktop.exe`（GUI 窗口实机视觉交互待用户启动核验）。 [桌面端说明](rust/apps/desktop/README.md)
- 落地独立 Rust 工作台 **M1 无头核心**：`rust/` 8 个 crate 实现内置 SQLite WAL + FTS5 存储、只读 Schema 守卫、写前 SHA-256 快照与一键撤销网关、防碎片化多篇联合分类、四格式排他导出、`tracing` JSONL 日志与 `rla-cli`（`init`/`doctor`/`search`/`organize-inbox`/`history`/`undo`/`export`）；Windows x64 `rustc 1.100.1` + MSVC `14.44.35207` 下 `cargo test --workspace --locked` 15/15 与 `clippy -D warnings` 通过。 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md) · [ADR-0021](docs/adr/0021-standalone-rust-workbench.md) · [Rust 工作区](rust/README.md)
- 新增独立 Rust 桌面工作台工程设计与 `rust/` 8-crate 解耦骨架（`rla-domain`、`rla-storage`、`rla-gateway`、`rla-pdf`、`rla-ai`、`rla-connectors`、`rla-app`、`rla-cli`），确立 Tauri 2 + PDF.js 先行、后期升级 GPUI、防碎片化联合分类、前轻后重撤销网关与多格式笔记导出规范；现有 Python/Obsidian 入口原位保留（当前宿主机尚未安装 Rust 工具链，编译验证 `Not run`）。 [独立 Rust 设计](docs/RUST_WORKBENCH_DESIGN.md) · [ADR-0021](docs/adr/0021-standalone-rust-workbench.md) · [Rust 工作区](rust/README.md)
- `0.0.0.dev24` 增加在工作台更新已有 P2 合成书目和关联单份原文 PDF 或补充材料。计划绑定封存的候选、选中记录的修订和文件摘要。附件效果回执同时核验记录修订和附件包中的实际副本。 [操作与审阅](docs/WORKBENCH.md#更新书目与关联附件) · [回环接口](API.md#工作台导入接口)
- `0.0.0.dev23` 增加工作台的 P2 合成书目导入。服务启动时绑定独立 P2 库，Obsidian 可选择 Inbox 文件或录入 DOI、比较候选证据、冻结计划并分别批准和执行。原键回执可只读查询，显式对账沿用 P2 网关。 [工作台导入](docs/WORKBENCH.md#导入合成书目) · [回环接口](API.md#工作台导入接口)
- `0.0.0.dev22` 增加 P2 `intake category-eval report|verify`。用独立合成标注集评估离线分类规则，输出候选、误差、整数基点指标和门禁结果。核验重建报告并逐字节比较候选，报告与回执固定要求人工复核。 [命令契约](docs/INTAKE_CATEGORY_EVAL.md) · [ADR-0020](docs/adr/0020-offline-intake-category-evaluation.md)
- `0.0.0.dev21` 为 P3 PDF 补验脚本新增 `--auto-layout` 与受限 `--page-range`。独立标准库几何模块判定可核验的单栏/双栏页，输出仍遵循 `rla-paper-pages-v1`，stderr 增加版面分类、区域、几何指标与按交付前缀核验的摘要；旧默认和显式 `--layout` 保持兼容。PDF/OCR 第三方库仍留在独立工具 venv。 [P3 用法](docs/PAPER_TEXT.md) · [ADR-0019](docs/adr/0019-offline-auto-paper-layout.md)
- `0.0.0.dev20` 增加 P1 `workbench drive-once`，为显式批准的单篇合成审计启动固定 `synthetic-stdio-v1` worker。桥接器校验输入、快照和计划绑定，监督租约与受限进程；服务独立重建产物并排他写入，人工四字段 `/result` 保持兼容，SQLite 六表结构不变。Obsidian 插件增加自动任务入口和可复制的绑定命令。 [工作台用法](docs/WORKBENCH.md) · [API](API.md#drive-once-固定-worker) · [ADR-0018](docs/adr/0018-restricted-workbench-bridge.md)
- `0.0.0.dev19` 增加只读 `recovery-readiness report|verify`，按顺序观察显式选定的 P1 工作台、P2 导入库和检查点，并可纳入触发账本、多代保留计划及工作流观测。报告核验可验证的跨组件身份关系，使用独立组件观察语义，不声称共享原子恢复点；命令不恢复、清理、继续队列或写入。同步提供本机路径准入、严格 JSON 证据边界和合成 PowerShell 演练。 [手册](docs/RECOVERY_READINESS.md) · [API](API.md#p5-跨存储恢复就绪检查) · [ADR-0017](docs/adr/0017-offline-recovery-readiness.md)
- `0.0.0.dev18` 增加 `intake checkpoint-retention plan|verify`，从显式选择单与代次目录生成多代检查点保留建议并支持候选逐字节核验。命令复用恢复只读加载链，限制累计核验代数、文件和逻辑字节；不足保留摘要或存在未解决引用时保留全部代次。该功能只报告 `cleanup_candidate`，不执行清理，也不估算可释放磁盘空间。 [契约与 PowerShell 合成演练](docs/CHECKPOINT_RETENTION.md) · [API](API.md#多代检查点保留计划与核验) · [ADR-0016](docs/adr/0016-offline-checkpoint-retention.md)
- `0.0.0.dev17` 增加只读 `workflow-observation report|verify`，从显式选择的 14 天台账计算工作流覆盖、指标与人工声明限值，并支持原始报告字节核验。缺日、未结算及未知格不补零；合成演练不替代真实两周观测，也不授权业务写入。 [契约与手册](docs/WORKFLOW_OBSERVATION.md) · [命令接口](API.md#p5-两周工作流观测) · [ADR-0015](docs/adr/0015-offline-workflow-observations.md)
- `0.0.0.dev16` 增加 `intake check-compat --root|--state`，以固定 v1 SQLite 结构指纹和同快照身份/版本核验只读检查 P2 工作区或触发账本；不创建、迁移或修复状态。P2 重开和每个写阶段在取得写锁后复核兼容性，触发账本 `tick`/`due` 在查询历史尝试和读取检查点前核对结构。检查点导出在输出预留前核验源库，恢复在检查或冻结附件包前核验目标库。 [兼容性说明](docs/INTAKE.md#检查状态版本兼容性) · [命令接口](API.md#p2-可恢复导入) · [ADR-0011](docs/adr/0011-recoverable-intake.md)
- `0.0.0.dev15` 增加 `intake checkpoint-trigger due`。调度方为每次投递提供同一有限 UTC 窗口和投递时刻。新调用只核验当前时段，报告漏跑并跳过旧时段。既有时段返回最新回执，暂停时优先交付当前失败回执。绑定、账本和首次核验提交沿用 `tick`。 [调度用法](docs/INTAKE.md#有限窗口检查点调度) · [命令接口](API.md#p2-可恢复导入)
- `0.0.0.dev14` 增加 `intake checkpoint-trigger init|tick`，先核验检查点，再把不可变绑定写入独立控制目录的 `binding.json` 和 SQLite 账本，并由外部调度方按显式 UTC 时刻单次触发。同一 `(slot, retry-of)` 至多提交一份回执，已提交请求按原回执字节和退出码重放，提交前中止的调用可重新核验。未来和过期时刻不入账。固定检查点失败与暂停在同一事务提交，重试须精确引用当前失败回执摘要。锁等待有界，`busy` 可重发。回执先提交后输出。 [触发用法](docs/INTAKE.md#单次检查点触发与重试) · [命令接口](API.md#p2-可恢复导入)
- `0.0.0.dev13` 将工作台状态库的新建与重开分开。只有 `init-demo` 新建状态库并建表，`serve` 在启用 WAL、应用写入、重启对账、刷新来源和监听前通过只读连接核对身份、版本文本 `1` 及 v1 必需表和列。缺失主库、缺失元数据、必需表或列缺失、未知版本、身份不符或不可读的库以固定 `workspace_error` 拒绝。重开不建表，只补齐 `idempotency` 的三个兼容列。文档说明只读检查的 WAL 日志和 SHM 索引旁文件边界。 [启动兼容性](docs/WORKBENCH.md#启动兼容性) · [ADR-0010](docs/adr/0010-isolated-workbench.md)
- `0.0.0.dev12` 增加 `intake verify-checkpoint`，用恢复流程的同一只读加载器核对选定检查点的摘要、清单、快照、目录布局、附件字节和逻辑关系。回执不含目录位置，入口不打开网关，也不创建恢复根。`docs/INTAKE.md` 同时给出两代检查点核验与恢复的操作手册。 [导入用法](docs/INTAKE.md#两代检查点核验与恢复) · [命令接口](API.md#p2-可恢复导入)
- `0.0.0.dev11` 提供 Zotero 插件结果适配，核对选定译件的回执及字节指纹，并从同一条目的前后快照交付元数据差异和 CSL 投影。 [用法](docs/ZOTERO_PLUGIN_RESULTS.md)
- P3 Windows PDF 工程脚本支持带 PDF 摘要的显式双栏版面清单，按物理页定位交付文本区间并保留未通过核对的页面。 [用法](CONTRIBUTING.md#p3-显式双栏版面)
- `0.0.0.dev9` 增加 `research-review`，只读核对选定论文、页文本、旁证与裁定，保留科研关系、领域证据、来源分歧与页缺口，并支持重建核验报告。 [用法](docs/RESEARCH_REVIEW.md) · [ADR-0013](docs/adr/0013-offline-research-review.md)
- 增加 P3 Windows PDF 与 OCR 补验脚本及工具依赖锁。可在单独的 venv 中从合成 PDF 生成页文本，再用已安装的 RLA 核验计划和产物。 [复跑入口](CONTRIBUTING.md#p3-windows-pdf-与-ocr-补验) · [补验记录](docs/audits/2026-11-25-p3-pdf-ocr.md)
- `0.0.0.dev8` 增加 `paper-text`，从选定 PDF 和离线页文本预览摘要、选段或全文范围，核对人工译文及缺页，按批准摘要创建、核验和复用独立产物。 [使用指南](docs/PAPER_TEXT.md) · [ADR-0012](docs/adr/0012-offline-paper-text.md)
- `0.0.0.dev7` 提供 P2 可恢复导入。选定 PDF 或 DOI 后生成带来源、版本、清洗差异和已有分类匹配的候选。合成库支持逐项审批新建、更新及关联附件，并从带完整附件的检查点恢复到暂停的新库。Windows x64 离线安装及独立合成库首验通过。 [使用指南](docs/INTAKE.md) · [ADR-0011](docs/adr/0011-recoverable-intake.md) · [P2 验收](docs/audits/2026-11-24-p2-intake.md)
- P1 隔离工作台提供 24 篇合成文献、认证回环服务和 Obsidian 桌面插件。工作台支持分类与文件浏览、阅读确认、持久任务、冻结计划审批、恢复验证后的新生成批次及人工结果核验。 [工作台用法](docs/WORKBENCH.md) · [ADR-0010](docs/adr/0010-isolated-workbench.md)

- 建立 P0–P5 实施计划，以已完成的 P0 为首验基线，将 Obsidian 可视化文献工作台纳入 P1 交付和验收。 [实施计划](docs/IMPLEMENTATION_PLAN.md)
- 开发版本 `0.0.0.dev5` 为 `review-record` 增加 Vault 外的生成笔记视图，并支持从选定证据重建并核验两种 Markdown 视图。 [生成及核验笔记](docs/RECORD_REVIEW.md#生成及核验笔记)
- 开发版本 `0.0.0.dev4` 新增 `review-record`。用导出 SHA-256 和索引锁定一条 CSL 记录，可附上最多两份经离线复核的附件包，并在 Vault 外排他创建 Markdown 核对单。 [使用指南](docs/RECORD_REVIEW.md)
- 新增 Zotero 合成协议回放入口，从指定 SHA-256 的 wheel 离线安装并核对存储 PDF、较大补充材料及编码文件名的链接附件。 [复跑命令](CONTRIBUTING.md#zotero-合成协议回放)
- 开发版本 `0.0.0.dev3` 接入 Zotero 10 Local API。核验个人库中指定的文献和附件，按获批的精确计划在 RLA 本机目录新增附件副本、备份和恢复件，提供独立核验命令。 [命令接口](API.md#zotero-本机库与附件导入) · [导入契约](docs/ZOTERO_LOCAL.md)
- 开发版本 `0.0.0.dev2` 提供公共命令 `python -m rla csl-report`。Markdown 报告升级到 `rla-csl-intake-v2`，报告头记录原始导出 SHA-256，空导出也可追溯。 [命令行接口](API.md#离线-csl-json-核对) · [CSL 契约](docs/CSL_INTAKE.md)
- 建立内部合成组合验收。夹具从显式声明读取附件样本，生成带出处的笔记预览，并通过现有网关验证备份恢复、提交和对账。 [ADR-0006](docs/adr/0006-synthetic-review-composition.md)
- 建立根项目 Agent 指令、README、架构、贡献指南、项目规格、P0 计划、参考资料和 Agent 兼容性文档。
- 建立根 ADR 治理入口，并记录项目根、参考树边界和单一指令源。
- 记录首个本地只读合成核对报告的环境与依赖目标及安全边界；该决策记录不代表环境已经建立，也不授权真实资料访问。
- 建立最小 `src/rla` 工程包和 pyproject 构建配置；固定 CPython 3.14.10 Windows x64 构建环境的依赖哈希，并生成未发布的开发 wheel。
- 审定合成清单和核对结果 v1，记录字段版本、核对状态和历史 Schema 差异。 [首验合成核对契约](docs/CONTRACT.md) · [ADR-0003](docs/adr/0003-synthetic-audit-contract.md)
- 开发版本 `0.0.0.dev1` 提供 `python -m rla`，支持生成 JSON 摘要和 Markdown 报告，采用受限本地输入和排他文件输出。同步交付 CLI 文档和根合成测试。 [接口](API.md) · [验证入口](CONTRIBUTING.md#根项目合成测试)
- 根测试新增两条回归用例。第一条确认核对拒绝读取身份不符的输入句柄、关闭句柄并返回错误摘要。第二条确认报告写入后关闭失败时返回退出码 `4`、提示可能部分输出并保留输入字节。
- 贡献指南增加 CPython 3.14.10 内存静态编译检查、按相对路径复制的源码快照，以及以 `PIP_CONFIG_FILE=os.devnull` 和本地 wheelhouse 隔离的构建与安装来源核对流程。 [工程环境与构建](CONTRIBUTING.md#工程环境与构建) · [P0-TEST 验收](docs/P0_PLAN.md#p0-test-本地验证与-ci-方案)
- 新增供本地与 CI 共用的 Windows x64 离线验证入口 `scripts/verify_p0_test.py`。一条命令完成静态编译、离线构建、安装来源核对和根合成测试，并保留日志和工件。 [工程环境与构建](CONTRIBUTING.md#工程环境与构建) · [P0-TEST 验收](docs/P0_PLAN.md#p0-test-本地验证与-ci-方案)
- 接入 Git 和 GitHub 私有仓库。在根指令中约定改动前核对上游文件，完成验证后提交并推送。只读参考树、工具环境和本机原始验证证据保留在本地。 [Git 协作](AGENTS.md#git-协作)
- 接入 GitHub Actions Windows x64 手动验收工作流，复用哈希构建锁与 P0-TEST 离线入口。 [托管验收](CONTRIBUTING.md#github-actions-托管验收)
- 新增 P0-WRITE 内部合成网关和隔离测试夹具，覆盖冻结计划、版本与租约、恢复验证、排他创建及对账。首轮隔离合成演练通过。 [ADR-0004](docs/adr/0004-synthetic-write-rehearsal.md) · [演练结果](docs/P0_PLAN.md#首轮独立演练结果)
- 记录 P0-INTEGRATION 的接口、字段归属、访问边界和验收条件。首个候选采用单份 Zotero CSL JSON 导出和 Vault 外的报告。 [ADR-0005](docs/adr/0005-offline-integration-intake.md)
- 新增合成 CSL JSON 导出的内部核对原型、手写夹具和根测试。报告以原字节摘要与记录序号定位观察结果，显示重复线索和未知项，并使用排他文件输出。 [原型契约](docs/CSL_INTAKE.md)

### 改进

- 升级纯原生 GPUI 桌面端 [`rla-gpui`](rust/apps/gpui-future/README.md) 阅读与交互体验：选词操作条与高亮批注 Popover 改为绝对定位 `.occlude()` 浮层消除界面跳动，收紧空白边距/字符邻域命中测试并接入悬停光标反馈（`IBeam` / `PointingHand` / `Arrow`）；支持点击已有高亮改色、编写注释与取消高亮；将双语对照升级为 `pdf2zh`/`pdf2cn` 风格左右同步双 PDF 阅读（自动识别同目录译文 PDF 或手动关联）；新增离线 PDF + Jasminum / Zotero / CSL JSON 自动文献信息卡片，移除原文分段提取、证据锚点卡片与冗余工程提示文案；已通过 `rla-gpui` `cargo test`（5/5，含 4 份实测论文及 `pdf2zh` 中文译文 PDF）、严格 Clippy 零警告、`cargo test --workspace --locked`（17/17）与 `rla-cli doctor`（Schema v1）。 [GPUI 原生端](rust/apps/gpui-future/README.md) · [插件结果适配](docs/ZOTERO_PLUGIN_RESULTS.md)
- 整理 Obsidian 工作台的文献、任务和审批界面，插件内嵌 Geist 字体与 Reicon 图标。分类和任务菜单支持鼠标延时展开、安全三角与键盘操作，并按叶片可用空间排布。 [工作台用法](docs/WORKBENCH.md#浏览确认阅读与刷新)
- 工作台随 Obsidian 切换深浅主题。文献总览突出阅读进度和缺件，窄叶片以卡片浏览文献。任务中心按时间展示任务，冻结计划按文件提供差异和可复制的摘要。 [工作台用法](docs/WORKBENCH.md)
- 工作台可从成功发布任务核验并打开生成总览，包括重启后对账成功的尝试。生成总览的内链可打开对应批次的论文页。 [发布操作](docs/WORKBENCH.md#审批发布与人工交接)

### 修复

- 移除 `rust/apps/desktop/src-tauri/tauri.conf.json` 中的 `devUrl`（`http://localhost:5173`）与 `beforeDevCommand`，避免 Tauri 2 `cargo build` 在 debug 模式下空嵌前端资源并尝试连接本地开发服务器；同步补充 `embedded_frontend_assets_and_zero_dev_url_configured` 回归测试并调整 CSP，确保 debug 与 release 桌面构建均直接内嵌 `../dist` 离线资产且零 localhost 服务器依赖。 [桌面端说明](rust/apps/desktop/README.md)

- dev20 的回环 HTTP 入口在返回不支持的媒体类型前，先读取已通过长度上限的请求体，避免未读请求字节导致客户端看不到固定 `415` 响应。
- 修复工作台人工回传表单在输入有效摘要后无法打开确认窗口，以及 Obsidian 深色宿主中工作台局部样式和窄叶片菜单的布局问题。 [界面验收](docs/audits/2026-11-28-p1-workbench-ui.md)
- 修复总览筛选影响分类列表、后台刷新打断 Paper 与冻结计划审阅，以及发布回执丢失或读取交错时下一批确认窗口沿用旧基线的问题。当前会话内，重连和刷新会按工作区保留最近确认的成功发布任务。 [流程验收](docs/audits/2026-11-30-p1-workbench-workflow.md)
- `0.0.0.dev10` 的 `research-review` 识别数值和单位之间的细空格等 Unicode 空格，同一行内按原样核对数值和单位。新报告使用绑定版本 v2，升级后须用新案卷摘要裁定。 [报告重建](docs/RESEARCH_REVIEW.md#报告与重建) · [公开论文补验](docs/audits/2026-11-25-p4-public-paper.md)

### 状态

- P1 在本机 Windows x64 上完成 71 项合成工作区和回环服务前置检查，并在 Obsidian 1.15.1 中通过 59 项桌面探针检查。两批审批发布、恢复核对、断连重放及 42 份笔记和附件的摘要对账通过。 [Windows 补验](docs/audits/2026-11-23-p1-workbench.md#windows-原生桌面补验2026-11-24)
- P0 首验完成。完成 Zotero 10.0.8 个人库的单份 PDF 导入与独立核验。Vault 外生成的带包核对单与笔记通过只读字节核验，用户确认书目与 PDF 对应。 [单附件试用](docs/P0_PLAN.md#个人库单附件试用)
- `0.0.0.dev5` 在 Windows x64、CPython 3.14.10 的托管验收中通过全部 424 项合成测试，含本机因权限跳过的 8 项符号链接用例。 [dev5 验收](docs/P0_PLAN.md#dev5-托管验收2026-11-23)
- 隔离运行 Obsidian 1.15.1 Linux x64，核对笔记渲染、内链与已有页的外部变更回读，并对合成 Vault 演练排他创建和备份恢复。 [Obsidian 验收](docs/P0_PLAN.md#obsidian-合成-vault-演练)
- `0.0.0.dev4` 在 Windows x64、CPython 3.14.10 的托管验收中通过全部 391 项合成测试，含本机因权限跳过的 7 项符号链接用例。 [dev4 验收](docs/P0_PLAN.md#dev4-托管验收2026-11-23)
- `0.0.0.dev3` 在本机 Windows 11 x64 与 Zotero 10.0.8 的合成库实连中通过三类附件的导入、备份、恢复和应用退出后的独立核验。 [原生 Windows 验收](docs/P0_PLAN.md#原生-windows-zotero-实连验收)
- `0.0.0.dev3` 的 Windows x64 本机离线包附带独立回放脚本、中文操作说明和 SHA-256 清单。 [本机交付](docs/P0_PLAN.md#dev3-本机离线交付包)
- `0.0.0.dev2` 的本机离线交付包附带隔离 Zotero 导出和合成清单的实测报告、复跑说明及 SHA-256 清单。 [本机交付](docs/P0_PLAN.md#本机离线交付包)
- `0.0.0.dev2` 在 Windows x64、CPython 3.14.10 的托管验收中通过全部 193 项合成测试，包含本机因权限跳过的 5 项文件符号链接用例。 [dev2 验收](docs/P0_PLAN.md#dev2-托管验收2026-11-21)
- P0-DOC 和 P0-ENV 已完成，合成 v1 已审定。P0-READ 的合成首验与后续测试阶段按实际证据记录。 [P0 计划](docs/P0_PLAN.md)
- P0-TEST 本地验收及首次 Windows 托管试跑均已通过。托管运行的 83 项合成测试全部通过，包含文件符号链接用例。 [P0-TEST 验收](docs/P0_PLAN.md#p0-test-本地验证与-ci-方案) · [首次运行](https://github.com/dlam12138/RLA/actions/runs/44753438677)
- 隔离运行 Zotero 10.0.8 Linux x64 并核对其合成 CSL JSON 导出。原型保留转换器输出的字符串年份及原有日期精度。 [应用验收](docs/P0_PLAN.md#隔离-zotero-导出验收)
