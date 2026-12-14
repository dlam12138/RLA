# 贡献与验证

## 范围

从 `E:\RLA` 根目录开始工作。根测试使用合成数据，构建依赖固定版本与哈希。文档任务沿用已有本机验证环境。 [命令行接口](API.md) · [阶段状态](docs/P0_PLAN.md)

修改前阅读 [AGENTS.md](AGENTS.md)、相关规格和架构，检查 `git status --short --branch`。仓库范围、私有远端与提交规则见 [AGENTS.md 的 Git 协作](AGENTS.md#git-协作)。远端跟踪项目 Markdown、CI 工作流、源码、Obsidian 插件工件、脚本、测试、锁与清单、参考基线 JSON 和 `.gitignore`。`.tools/`、`dist/`、`.venv*`、`.codex/`、整棵只读参考树和四份主机原始 JSON 已列入 `.gitignore`。阅读 [Phase 1 审计](docs/audits/2026-11-17-phase1-audit.md) 了解起点。

## 角色与修改

简单修改可直接进行；复杂工作先拆解计划；需要时效或外部事实时由 researcher 核对一手来源；代码工作由 coder 实现。重要变更需要 tester 与 reviewer 分别独立检查，主 Agent 核对原始证据。失败项交 coder 修复，不让作者和 reviewer 并写同一文件。

每次改动前确认影响范围和适用的嵌套指令。合成 CLI 和根测试沿用根指令。参考树内文件不可修改；文档应以明确的相对链接引用它们。引用旧项目设计、代码、Schema 或测试结果时标明来源及历史范围。

## 当前环境快照

首验使用 `.tools/cpython-3.14.10` 和 `.venv-build`（CPython 3.14.10 x64、pip 26.2.2）。P0-ENV 已核验占位 wheel 的离线安装、隔离导入和依赖锁重建。2026-11-17 的 PowerShell、全局 Python 与 Agent 工具版本见环境快照。 [P0-ENV 工程执行报告](docs/audits/2026-11-17-p0-env-execution.md)

## 工程环境与构建

验收入口按脚本位置确定项目根。可从任意工作目录用基础解释器启动。每次运行在 `.tools/` 下创建独立的 `verify-p0-test-<UTC 时间>-<随机后缀>/`，保存源码快照、构建和运行 venv、本次 wheel 及验证记录。 [验证脚本](scripts/verify_p0_test.py)

运行前准备以下本地工件。

- CPython 3.14.10 Windows x64 基础解释器。使用 `-I -B` 启动，入口校验 `win-amd64` 平台和隔离模式。
- `requirements/build-win-py314.lock` 和包含全部锁定 wheel 的本地 wheelhouse。
- wheelhouse 默认位于 `.tools/wheelhouse/build`。也可用 `--wheelhouse` 指向本机盘符目录，相对路径以调用目录为基准。入口在路径解析前后校验盘符与卷类型，拒绝 UNC 路径和远程映射盘。

~~~powershell
& 'E:\RLA\.tools\cpython-3.14.10\python.exe' -I -B 'E:\RLA\scripts\verify_p0_test.py'
~~~

wheelhouse 预置在其他本机目录时，可按下例指定绝对路径。

~~~powershell
& 'E:\RLA\.tools\cpython-3.14.10\python.exe' -I -B 'E:\RLA\scripts\verify_p0_test.py' --wheelhouse 'D:\offline\rla-wheelhouse\build'
~~~

以下五个阶段按顺序执行。首个失败使入口退出。

1. 在内存中编译 `src/rla` 和 `tests` 的 `.py` 文件，两侧均须有源码。将 `pyproject.toml` 和 `src/rla` 下的 `.py` 复制到独立快照，保留相对路径并核对复制字节。
2. 新建构建 venv。从本地 wheelhouse 以 `--no-index --require-hashes` 按锁安装，执行 `pip check`。
3. 在快照中用构建 venv 执行 `build --wheel --no-isolation`，只从本次产物目录选择唯一 wheel。
4. 新建运行 venv，从本次 wheel 离线安装（`--no-index --no-deps`），执行 `pip check`。核对根源码、wheel 和安装包的 `.py` 集合及字节、`rla` 的实际导入位置，以及 pip `direct_url.json` 记录的 wheel SHA-256。
5. 从项目根用运行解释器执行 `python -I -B -X utf8 -m unittest discover -s tests -v`。

子命令使用各自的工作目录和清理后的进程环境。入口移除继承的 Python、pip 和 venv 设置，避免构建后端继承 `PYTHONPATH` 或 `PYTHONHOME`。pip 使用 `PIP_CONFIG_FILE=os.devnull` 和 `--isolated --disable-pip-version-check --no-cache-dir`，构建使用本次按哈希锁安装的工具。

### 日志、退出码与运行解释器

退出码 `0` 表示全部阶段通过并写出摘要。`1` 表示前置检查、执行阶段或摘要写入失败。`2` 表示命令行用法错误。设置 `RLA_TEST_USE_SRC=1` 时，退出码为 `1`，检查停在创建工作目录前。工作目录创建后的失败会打印原因和已有日志路径。

工作目录中的 `summary.json` 记录执行结果、wheel 路径和 SHA-256、运行解释器及清单路径。`logs/commands.jsonl` 记录每个子命令的参数、工作目录、时间、退出码和原始日志文件名。`logs/` 下的 stdout 与 stderr 文件保留原始输出及 unittest 跳过项。

成功后，从 `run_python:` 输出中复制本次运行解释器的绝对路径，按下例赋值后即可运行核对示例。 [README](README.md#运行首个合成核对) · [命令行接口](API.md#调用)

~~~powershell
$rlaRunPython = 'E:\RLA\.tools\verify-p0-test-<时间>-<后缀>\venv-run\Scripts\python.exe'
~~~

## 根项目合成测试

验收入口最后用本次安装的 wheel 运行根合成测试。用例在临时目录使用合成数据验证契约、命令退出码和文件边界。Zotero 客户端测试使用临时 IPv4 回环夹具，实际应用验收在隔离实例单独执行。 [P0-TEST 验收](docs/P0_PLAN.md#p0-test-本地验证与-ci-方案) · [Zotero 应用验收](docs/P0_PLAN.md#zotero-本机接入与附件导入)

### Zotero 合成协议回放

用指定的开发 wheel 验证 Zotero 接入和附件导入的公共命令。准备可信的 RLA wheel、本机 CPython 3.14.10 和一个尚不存在的工作目录名。在仓库根运行下例，按本机位置调整解释器和 wheel 路径。SHA-256 对应本机已交付的 dev3 wheel。 [回放入口](scripts/verify_zotero_replay.py) · [dev3 验收](docs/P0_PLAN.md#zotero-本机接入与附件导入)

~~~powershell
$rlaBasePython = 'E:\RLA\.tools\cpython-3.14.10\python.exe'
$rlaWheel = 'E:\RLA\dist\rla-0.0.0.dev3-py3-none-any.whl'
$rlaReplayWork = Join-Path ([IO.Path]::GetTempPath()) ('rla-zotero-replay-' + [guid]::NewGuid().ToString('N'))
$rlaReplayArgs = @(
    '-I', '-B', 'scripts/verify_zotero_replay.py',
    '--wheel', $rlaWheel,
    '--sha256', '989914f89ccd881aece4ec553994176c4915f769aa6ec7080ad8c50ae370e419',
    '--work-dir', $rlaReplayWork
)
& $rlaBasePython @rlaReplayArgs
~~~

入口在新工作目录离线安装指定 wheel，使用动态回环端口和自建合成附件。`evidence/replay-report.json` 保存安装来源、命令输出、HTTP 请求和合成文件摘要，旁边的 `.sha256` 文件可核对报告字节。退出 `0` 表示通过，`1` 表示检查失败，`2` 表示参数用法有误，`3` 表示工作目录已存在、wheel 摘要不符等前置条件失败。干净检出可用同一入口，所需 wheel 与解释器由调用者提供。 [原生应用实连验收](docs/P0_PLAN.md#原生-windows-zotero-实连验收)

### P1 工作台测试

离线 wheel 验收入口会执行工作台的 Python 用例，包括合成目录、回环协议、任务状态、发布和恢复。dev20 的定向验证分别运行状态、HTTP、桥接器、端到端、恢复就绪及公共 CLI 回归；下面示例只执行这些目标文件，不启动完整发现集。插件工件由仓库提供，从项目根用 Node 运行独立测试。 [工作台用法](docs/WORKBENCH.md) · [桥接器决策](docs/adr/0018-restricted-workbench-bridge.md) · [插件测试](tests/obsidian/workbench.test.cjs)

~~~powershell
$env:RLA_TEST_USE_SRC = '1'
foreach ($testFile in @(
    'test_workbench_state.py',
    'test_workbench_http.py',
    'test_workbench_bridge.py',
    'test_workbench_bridge_e2e.py',
    'test_recovery_readiness.py',
    'test_audit.py'
)) {
    & '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -p $testFile -v
    if ($LASTEXITCODE -ne 0) { throw "失败：$testFile" }
}
node --check obsidian/rla-workbench/main.js
node --test tests/obsidian/workbench.test.cjs
~~~

插件测试使用 Obsidian API 替身。用 RLA 新建的合成 Vault 完成桌面端验收，记录宿主与插件版本、实际打开的文献文件、阅读确认、批准与发布、恢复指纹、断连和重启。 [工作台启动与操作](docs/WORKBENCH.md) · [独立验收记录](docs/audits/2026-11-23-p1-workbench.md)

### P2 可恢复导入测试

同一离线 wheel 入口执行导入命令、候选判断、合成库写入和检查点恢复用例。独立验收从安装后的 wheel 启动命令，使用新合成库逐项检查批准、版本漂移、故障对账和重复执行。恢复时核对活动版本、关系和附件字节，并确认新库的队列暂停。 [合成演练步骤](docs/INTAKE.md) · [P2 验收条件](docs/IMPLEMENTATION_PLAN.md#p2-可恢复导入清洗与分类候选)

dev18 多代检查点保留的合成回归覆盖固定输出字节、逐代只读计量、预算、别名与嵌套目录、候选核验和损坏优先级；恢复回归确认新增计量路径不改变原检查点核验回执。

~~~powershell
$env:RLA_TEST_USE_SRC = '1'
& '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -p 'test_checkpoint_retention*.py' -v
& '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -p 'test_intake_recovery.py' -v
~~~

多代保留只读读取合成检查点，不执行删除；自动演练步骤见[保留契约](docs/CHECKPOINT_RETENTION.md#powershell-合成自动演练)。

#### P2 离线分类候选评估测试

定向回归覆盖规则与标注集契约、固定报告字节、独立金标替换、只读文件边界、候选篡改与进程退出码。使用目标解释器从根目录运行。另用已离线安装的 wheel 跑 PowerShell 原样演练，核对两类回执和排他保存。 [分类评估演练](docs/INTAKE_CATEGORY_EVAL.md#powershell-合成演练)

~~~powershell
$env:RLA_TEST_USE_SRC = '1'
& '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -p 'test_intake_category_eval*.py' -v
~~~

### P3 离线页文本与译文测试

离线 wheel 入口运行 `tests/test_paper_text.py`。验收在新临时目录中使用固定页数、页文本和译文的合成夹具，检查计划批准、摘要和选段定位、全文范围覆盖、缺页或截断、额度和超时、产物重建和排他写入。独立核对 PDF 和手写文件的前后摘要。 [操作与输入契约](docs/PAPER_TEXT.md) · [P3 验收条件](docs/IMPLEMENTATION_PLAN.md#p3-按需翻译与结构提取)

### P3 Windows PDF 与 OCR 补验

在 Windows x64、CPython 3.14.10 下为 PDF 工具新建独立 venv。预置按哈希锁定的三个本机 wheel。需要英文 OCR 时，另外预置固定提交的 `eng.traineddata`，其 SHA-256 为 `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`。来源、平台文件和实际引擎版本见补验记录。 [工具依赖锁](requirements/pdf-ocr-win-py314.lock) · [补验记录](docs/audits/2026-11-25-p3-pdf-ocr.md)

~~~powershell
$rlaPdfToolRoot = Join-Path (Resolve-Path -LiteralPath '.tools').Path ('p3-pdf-tools-' + [guid]::NewGuid().ToString('N'))
$rlaPdfWheelhouse = 'E:\RLA\.tools\p3-pdf-toolchain-20261125T014621Z-f6cd05e0\wheelhouse'
& '.tools/cpython-3.14.10/python.exe' -I -B -m venv $rlaPdfToolRoot
if ($LASTEXITCODE -ne 0) { throw 'PDF 工具环境创建失败' }
$rlaPdfToolPython = Join-Path $rlaPdfToolRoot 'Scripts/python.exe'
$rlaSavedPipConfig = $env:PIP_CONFIG_FILE
try {
    $env:PIP_CONFIG_FILE = 'nul'
    & $rlaPdfToolPython -I -B -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --only-binary ':all:' --require-hashes --find-links $rlaPdfWheelhouse -r 'requirements/pdf-ocr-win-py314.lock'
    if ($LASTEXITCODE -ne 0) { throw 'PDF 工具离线安装失败' }
    & $rlaPdfToolPython -I -B -m pip --isolated --disable-pip-version-check check
    if ($LASTEXITCODE -ne 0) { throw 'PDF 工具依赖核对失败' }
} finally {
    $env:PIP_CONFIG_FILE = $rlaSavedPipConfig
}
& $rlaPdfToolPython -I -B 'scripts/verify_p3_pdf_ocr.py' --help
~~~

脚本从仓库 `.tools/` 下的选定 PDF 生成页文本。下例在新工作目录中用 RLA 的合成演示件验证单页数字文本。先按离线验收摘要设置 `$rlaRunPython`。 [运行解释器](#日志退出码与运行解释器) · [验收脚本](scripts/verify_p3_pdf_ocr.py)

~~~powershell
$rlaPdfJob = Join-Path (Resolve-Path -LiteralPath '.tools').Path ('p3-pdf-example-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $rlaPdfJob -ErrorAction Stop | Out-Null
$rlaPdfDemo = Join-Path $rlaPdfJob 'demo'
& $rlaRunPython -I -B -m rla workbench init-demo --workspace $rlaPdfDemo
if ($LASTEXITCODE -ne 0) { throw '合成样本初始化失败' }
$rlaPdfInput = Join-Path $rlaPdfJob 'paper.pdf'
Copy-Item -LiteralPath (Join-Path $rlaPdfDemo 'vault/Assets/p01-original.pdf') -Destination $rlaPdfInput -ErrorAction Stop
& $rlaPdfToolPython -I -B 'scripts/verify_p3_pdf_ocr.py' --pdf $rlaPdfInput --page-count 1 > (Join-Path $rlaPdfJob 'pages.json') 2> (Join-Path $rlaPdfJob 'parser-report.json')
if ($LASTEXITCODE -ne 0) { throw '单页合成文本提取失败' }
~~~

对扫描样本可用 `--ocr-model-dir` 指定 `.tools/` 下已核对的模型目录。用独立真值填写 `--page-count`。 stdout 为 UTF-8 页文本，stderr 记录各页方法、状态、实际工具版本、耗时及摘要。退出 `0` 表示本次页文本齐全，`1` 表示有标注的缺口，`2` 表示用法错误，`3` 表示前置条件失败，`4` 表示 stdout 交付失败。脚本的样本大小、渲染和时限见 `--help`。

在该目录准备范围请求，使用 RLA 独立运行环境完成 `paper-text plan`、按本次摘要批准的 `submit` 以及 `verify`。核对独立页数、逐页文字和产物状态，并保存 PDF、页文本、请求、诊断与产物。合成样本只用于本机补验。 [范围请求](docs/PAPER_TEXT.md#准备文件和请求) · [产物核验流程](docs/PAPER_TEXT.md#预览批准与核验)

#### P3 显式双栏版面

已有文字层且切线可以完整分开文字时，可用 `--layout` 交付选定页面的四区版面。清单与 PDF 均需使用 `.tools/` 下的绝对路径。清单上限为 64 KiB，使用 UTF-8 无 BOM，schema 为 `rla-p3-layout-v1`。填写独立取得的物理页数和原 PDF 字节的 SHA-256。每个 `pages` 项填写物理页号 `page`、PDF 画布的 `bbox`（左、下、右、上）、栏线 `x` 和页眉、页脚分界 `header_y`、`footer_y`。页号从 1 起，按升序填写且互异。三条切线均位于画布内，`footer_y` 小于 `header_y`。

下例适用于已留存的 10 页公开论文。它用同一工具解释器，在新目录中锁定第 8–10 页的版面并保留 stdout 和 stderr。其他论文需单独量取坐标并核对版面。 [公开论文样本记录](docs/audits/2026-11-25-p4-public-paper.md#样本与逐页对照)

~~~powershell
$rlaLayoutPdf = (Resolve-Path -LiteralPath '.tools/p4-public-paper-20261125T034400Z-c7308b1e/paper.pdf').Path
$rlaLayoutPdfSha = '89fbc82fb26ba9383f257f8f67b0dd2fce5844f17a8221f1039320c7b57a5508'
if ((Get-FileHash -LiteralPath $rlaLayoutPdf -Algorithm SHA256).Hash.ToLowerInvariant() -ne $rlaLayoutPdfSha) {
    throw 'PDF 版本不匹配'
}
$rlaLayoutJob = Join-Path (Resolve-Path -LiteralPath '.tools').Path ('p3-layout-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $rlaLayoutJob -ErrorAction Stop | Out-Null
$rlaLayoutPath = Join-Path $rlaLayoutJob 'layout.json'
@{
    schema = 'rla-p3-layout-v1'
    pdf_sha256 = $rlaLayoutPdfSha
    page_count = 10
    pages = @(8..10 | ForEach-Object {
        @{page = $_; bbox = @(0, 0, 595.2760009765625, 790.8660278320312)
          x = 297.63800048828125; header_y = 752; footer_y = 33}
    })
} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $rlaLayoutPath -Encoding utf8NoBOM
& $rlaPdfToolPython -I -B -X utf8 'scripts/verify_p3_pdf_ocr.py' --pdf $rlaLayoutPdf --page-count 10 --layout $rlaLayoutPath > (Join-Path $rlaLayoutJob 'pages.json') 2> (Join-Path $rlaLayoutJob 'parser-report.json')
$rlaLayoutExit = $LASTEXITCODE
~~~

按页眉、左栏、右栏、页脚读取所列页面。清单不合契约或与选定 PDF 不匹配时，退出 `3`，由 stderr 给出诊断。在已绑定的清单中，跨切线、无法核对的顺序、可能遮挡文字的绘图、显式裁切或图文混排会留下逐页缺口。其他页仍使用既有提取规则。若触发字符或输出大小上限，已交付文本保留有序前缀。

页文本中的解析器名称绑定规则版本和清单 SHA-256。诊断还按区域给出坐标、已交付 Unicode 码点区间和原样文本 SHA-256。上述样本预期退出 `1` 并保留第 1–7 页的混排缺口。单篇样本仍需对照渲染，特别是栏序、断词和与正文相邻的上标引文。

根测试中的 `test_p3_pdf_layout.py` 用标准库核对严格清单、几何排序、区间摘要和截断前缀。实际 PDF 解析需使用上面的独立工具环境。 [版面回归](tests/test_p3_pdf_layout.py) · [分栏与交接验收](docs/audits/2026-11-25-p3-native-layout.md)

#### P3 自动版面检测与多页提取

dev21 的 `--auto-layout` 对选定页的文本框做保守单栏/双栏分类，并交付与现有页文本契约兼容的文本。`--page-range FIRST[-LAST]` 仅在自动模式使用，最多覆盖已声明的 100 页；页号须为无前导零正整数、从 1 起且不超过独立核实的 `--page-count`。自动模式与 `--layout`、`--ocr-model-dir` 互斥。它不运行 OCR；无法核对的方向、重叠、边带、图文混排、图形遮挡、表格或行序均作为逐页缺口保留。脚本从固定仓库相对路径载入纯标准库几何模块，PDFium/Tesseract 仍由独立工具 venv 提供。

下面复用前一节留存的 10 页公开 PDF，并只选取第 8–10 页。stdout 保存页文本，stderr 保存逐页分类和区域核验报告。该样本的所选页面应完成双栏提取；对完整文件运行时，第 1–7 页仍按混排对象保留缺口。

~~~powershell
$rlaAutoJob = Join-Path ([IO.Path]::GetTempPath()) ('rla-p3-auto-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $rlaAutoJob -ErrorAction Stop | Out-Null
& $rlaPdfToolPython -I -B -X utf8 'scripts/verify_p3_pdf_ocr.py' --pdf $rlaLayoutPdf --page-count 10 --auto-layout --page-range 8-10 > (Join-Path $rlaAutoJob 'pages-8-10.json') 2> (Join-Path $rlaAutoJob 'report-8-10.json')
if ($LASTEXITCODE -ne 0) { throw '第 8–10 页自动提取未完整交付' }
& $rlaPdfToolPython -I -B -X utf8 'scripts/verify_p3_pdf_ocr.py' --pdf $rlaLayoutPdf --page-count 10 --auto-layout > (Join-Path $rlaAutoJob 'pages-all.json') 2> (Join-Path $rlaAutoJob 'report-all.json')
if ($LASTEXITCODE -ne 1) { throw '完整样本应保留第 1–7 页缺口并报告部分交付' }
~~~

`parser.name` 使用 `rla-p3-pdf-ocr-auto-v1-pFIRST-LAST`，stderr 的 `auto_layout.pages` 按阅读顺序列出区域及其整数基点框；`report.pages[].layout_metrics` 给出进入分类后的对象、栏支持、配对行、重叠和中缝计数。页文本内容、分区码点范围与 SHA-256 由父进程复核。只有通过页对象、区域和文本核验的页才输出 `ok`；截断页保留已验证的前缀。完整覆盖退出 `0`，存在缺口或截断退出 `1`，其他退出码沿用上文脚本说明。

根项目 `test_paper_layout.py` 核对几何真值、边界与输入错误；`test_p3_pdf_layout.py` 核对父进程证据、CropBox 坐标、截断和参数边界。它们用标准库，不加载 PDF/OCR 包。PDF 实跑使用独立工具 venv，并按所选 PDF 的逐页诊断复核。 [自动版面 ADR](docs/adr/0019-offline-auto-paper-layout.md) · [测试](tests/test_paper_layout.py) · [桥接测试](tests/test_p3_pdf_layout.py)

### P4 离线科研证据测试

根测试包含 P4 的只读命令、关系断言、引文位置、输入摘要和候选报告比较。独立验收另按合成预期逐项核对关系、领域字段和复杂页缺口。 [输入契约](docs/RESEARCH_REVIEW.md) · [P4 验收记录](docs/audits/2026-11-25-p4-research-review.md)

### Zotero 插件结果测试

`tests/test_plugin_results.py` 使用合成 PDF 和 Zotero 快照核对回执选择、版本约束、字段差异和 CSL 投影。按上面的离线构建入口从安装后的 wheel 运行。实际插件调用和写回在相应的隔离目标单独验收。 [输入与运行边界](docs/ZOTERO_PLUGIN_RESULTS.md)

### P5 工作流观测测试

`tests/test_workflow_observation.py` 和 `tests/test_workflow_observation_cli.py` 只用合成台账，覆盖严格 v1 契约、精确输出字节、整数阈值、缺口处理、固定诊断、直属文件边界和候选报告逐字节核验。PowerShell 合成手册见 [工作流观测](docs/WORKFLOW_OBSERVATION.md)。

~~~powershell
$env:RLA_TEST_USE_SRC = '1'
& '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -p 'test_workflow_observation*.py' -v
~~~

该测试不读取真实两周记录或外部服务。

### P5 跨存储恢复就绪测试

恢复就绪测试使用独立合成 P1、P2、检查点及可选证据，覆盖只读事务、关系投影、路径和文件实体准入、候选稳定读取、固定诊断、向后兼容及规范输出字节。工作台、导入库、触发器、保留计划等既有回归也必须一并运行，避免新增探针改变旧命令、回执或 SQLite 布局。

~~~powershell
$env:RLA_TEST_USE_SRC = '1'
& '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -p 'test_recovery_readiness*.py' -v
~~~

该测试不连接真实 Zotero、Obsidian、网络或凭据服务，也不读取用户资料。裸运行 `python -m unittest` 不会递归发现 `tests/` 下的用例；本机执行观察到 `Ran 0 tests`，所以验收命令显式指定发现目录。完整测试集从仓库根运行：

~~~powershell
$env:RLA_TEST_USE_SRC = '1'
& '.tools\cpython-3.14.10\python.exe' -I -B -m unittest discover -s tests -v
~~~

## GitHub Actions 托管验收

`P0-TEST Windows` 工作流已接入默认分支，只接受手动触发。2026-11-23 的 dev5 托管验收通过，424 项合成测试全部通过，零跳过。开发和本地验收继续使用前述离线命令。 [Windows 工作流](.github/workflows/p0-test-windows.yml) · [dev5 验收](docs/P0_PLAN.md#dev5-托管验收2026-11-23) · [dev4 验收](docs/P0_PLAN.md#dev4-托管验收2026-11-23) · [dev2 验收](docs/P0_PLAN.md#dev2-托管验收2026-11-21) · [首次试跑](docs/P0_PLAN.md#首次托管试跑2026-11-20)

1. 手动作业使用独立的 `windows-2025` x64 运行器，固定 CPython `3.14.10` 和三个官方 action 的完整提交 SHA。检出使用 `contents: read`，检出完成后不保留认证凭据。运行器标签、Python 发行包和 action 发布于 2026-11-20 核对。 [运行器规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) · [CPython Windows x64 发行包](https://github.com/actions/python-versions/releases/tag/3.14.10-40336797752) · [checkout](https://github.com/actions/checkout/releases/tag/v7.0.1) · [setup-python](https://github.com/actions/setup-python/releases/tag/v7.1.0) · [upload-artifact](https://github.com/actions/upload-artifact/releases/tag/v7.0.2)
2. 预置步骤通过公开 PyPI 下载构建锁中的 wheel，要求二进制分发包及 SHA-256 匹配，写入本次作业的本地 wheelhouse。随后调用同一个 `scripts/verify_p0_test.py` 完成离线构建、安装来源检查和根合成测试。 [pip download](https://pip.pypa.io/en/stable/cli/pip_download/)
3. 单个作业限时 15 分钟。验收步骤以脚本退出码判定成功。验收成功或失败后上传本次可用的 `logs/`、`summary.json` 和 `rla-*.whl`，保留 7 天。根用例跳过情况以 unittest 原始输出为准。作业输入为根仓库中的工程文件和合成测试数据，参考树和本机原始记录留在本机。
4. 后续托管运行须另行授权。运行前核对获准执行的 `main` 提交、仓库写权限及可查询的计算与存储额度，说明无法核实的计费信息。运行后记录 run ID、运行器与解释器、锁下载、退出码、符号链接用例和工件内容。 [手动运行规则](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow) · [私有仓库计费](https://docs.github.com/en/billing/concepts/product-billing/github-actions)

## 文档验证

以下检查从 PowerShell 在项目根目录运行。命令只读取文件或列出路径，不写验证脚本。文档检查以当前工作树根（`Path.cwd()`）为范围，在包含全部被跟踪文件的干净检出中同样运行，不依赖本机忽略目录是否存在。

### 根路径、版本与文件导航

~~~powershell
Set-Location E:\RLA
if ((Get-Location).Path -ne 'E:\RLA') { throw '必须从 E:\RLA 根目录验证' }
git status --short --branch
$PSVersionTable.PSVersion
python --version
codex --version
claude --version
rg --files -g '*.md' -g '!Research-Library-Automation-Integrated/**'
~~~

`git status --short --branch` 返回当前分支与工作树状态。最后一条只列根项目 Markdown，并排除整棵历史参考树；`rg` 同时不会列出被 `.gitignore` 排除的本机路径。

### 全根项目 Markdown 链接与片段

此命令扫描当前工作树根的项目自有 Markdown，包括根文档、模块文档及 `docs/audits/` 中的审计和交付报告；使用 `os.walk` 在进入目录前剪除顶层只读参考树、`.tools/`、`.venv*`、`build/`、`dist/`、`.git/`，以及生成的 `node_modules/`、`target/`、`*.egg-info/` 和 `__pycache__/`。它不依赖 `.gitignore` 或 Git 索引来界定扫描范围或豁免链接。命令检查本地目标文件和 Markdown 标题片段，忽略 fenced code block、inline code 与 HTML 注释，避免把命令示例当作实际链接。

仅按解析后的根内路径跳过确实缺席的本机工件，并在结尾单独报告 SKIP 计数：`.tools/` 与 `dist/` 下的目标、`docs/audits/` 下四份主机原始 JSON（`2026-11-17-p0-env-execution-primary.json`、`2026-11-17-p0-env-execution-tester.json`、`2026-11-17-p0-env-verification.json`、`2026-11-17-verification.json`），以及整棵只读参考树缺席时指向该树的链接。参考树存在时其中目标缺失仍失败；已有的本机目标仍按普通链接检查。任何普通仓库内目标或片段缺失仍以非零退出。

~~~powershell
@'
from html import unescape
from pathlib import Path
from urllib.parse import unquote
import os
import re
import sys

root = Path.cwd()
reference_name = "Research-Library-Automation-Integrated"
documents = []
top_level_generated = {reference_name, ".tools", ".git", "build", "dist"}
for directory, subdirectories, filenames in os.walk(root, topdown=True, followlinks=False):
    current = Path(directory)
    relative_parts = current.relative_to(root).parts
    if not relative_parts:
        subdirectories[:] = [
            name for name in subdirectories
            if name not in top_level_generated and not name.startswith(".venv")
        ]
    subdirectories[:] = [
        name for name in subdirectories
        if name not in {".git", "__pycache__", "node_modules", "target"}
        and not name.endswith(".egg-info")
        and not name.startswith(".venv")
    ]
    documents.extend(
        current / name for name in filenames if name.lower().endswith(".md")
    )
documents.sort()
tick = chr(96)
inline_code = re.compile("(" + re.escape(tick) + r"+)(.*?)\1", re.S)
links = re.compile(r"(?<!!)\[([^\]\n]*)\]\((<[^>\n]+>|[^)\s]+)(?:\s+[^)]*)?\)")
headings = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$")
missing = []
checked_links = 0
checked_fragments = 0
anchor_cache = {}
reference_root = root / reference_name
reference_present = reference_root.exists()
host_only_json = {
    "docs/audits/2026-11-17-p0-env-execution-primary.json",
    "docs/audits/2026-11-17-p0-env-execution-tester.json",
    "docs/audits/2026-11-17-p0-env-verification.json",
    "docs/audits/2026-11-17-verification.json",
}
skipped_tools = 0
skipped_dist = 0
skipped_json = 0
skipped_reference = 0

def root_relative(path):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None

def under(relative, top):
    return relative is not None and (relative == top or relative.startswith(top + "/"))

def without_fences(text):
    visible = []
    marker = None
    fence_length = 0
    for line in text.splitlines():
        candidate = line.lstrip()
        if marker is None:
            if candidate.startswith(tick * 3) or candidate.startswith("~~~"):
                marker = candidate[0]
                fence_length = len(candidate) - len(candidate.lstrip(marker))
                continue
            visible.append(line)
        elif candidate.startswith(marker * fence_length):
            remainder = candidate[fence_length:]
            if not remainder.strip(marker + " \t"):
                marker = None
                fence_length = 0
    return re.sub(r"(?s)<!--.*?-->", "", "\n".join(visible))

def slug_heading(title):
    title = inline_code.sub(lambda match: match.group(2), title)
    title = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"<[^>]+>", "", title)
    title = unescape(title).strip().lower()
    title = re.sub(r"[^\w\- ]", "", title, flags=re.UNICODE)
    return re.sub(r"\s+", "-", title.strip())

def anchors_for(path):
    path = path.resolve()
    if path not in anchor_cache:
        text = without_fences(path.read_text(encoding="utf-8"))
        anchors = set()
        duplicates = {}
        for match in headings.finditer(text):
            base = slug_heading(match.group(1))
            index = duplicates.get(base, 0)
            slug = base if index == 0 else f"{base}-{index}"
            duplicates[base] = index + 1
            anchors.add(slug)
        for match in re.finditer(r"\bid\s*=\s*([\"'])(.*?)\1", text, re.I):
            anchors.add(unescape(match.group(2)).lower())
        for match in re.finditer(r"<a\s+[^>]*name\s*=\s*([\"'])(.*?)\1", text, re.I):
            anchors.add(unescape(match.group(2)).lower())
        anchor_cache[path] = anchors
    return anchor_cache[path]

for source in documents:
    visible = without_fences(source.read_text(encoding="utf-8"))
    visible = inline_code.sub("", visible)
    for match in links.finditer(visible):
        destination = match.group(2).strip("<>")
        if not destination or destination.startswith("//"):
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", destination):
            continue
        path_part, separator, fragment = destination.partition("#")
        path_part = path_part.split("?", 1)[0]
        target = source if not path_part else (source.parent / unquote(path_part)).resolve()
        if not target.exists():
            relative_target = root_relative(target)
            if under(relative_target, ".tools"):
                skipped_tools += 1
                continue
            if under(relative_target, "dist"):
                skipped_dist += 1
                continue
            if relative_target in host_only_json:
                skipped_json += 1
                continue
            if not reference_present and under(relative_target, reference_name):
                skipped_reference += 1
                continue
            missing.append(f"BROKEN PATH {source.relative_to(root)}: {destination}")
            continue
        checked_links += 1
        if not separator or not fragment:
            continue
        if target.is_dir():
            candidates = [target / "README.md", target / "index.md"]
            target = next((candidate for candidate in candidates if candidate.is_file()), target)
        if target.suffix.lower() != ".md":
            continue
        checked_fragments += 1
        if unquote(fragment).lower() not in anchors_for(target):
            missing.append(f"BROKEN FRAGMENT {source.relative_to(root)}: {destination}")

if missing:
    print("\n".join(missing))
    sys.exit(1)
skipped_host = skipped_tools + skipped_dist + skipped_json
print(f"PASS: {checked_links} local links and {checked_fragments} fragments in {len(documents)} root Markdown files")
print(
    f"SKIP: {skipped_host} host-only links "
    f"(.tools {skipped_tools}, dist {skipped_dist}, raw JSON {skipped_json}); "
    f"{skipped_reference} reference-tree links skipped "
    f"({'tree present' if reference_present else 'whole tree absent'})"
)
'@ | python -B -
~~~

### Claude 导入与参考树完整性

确认 `CLAUDE.md` 只有规范导入，不复制第二份规则：

~~~powershell
if ((Get-Content -Raw -LiteralPath 'CLAUDE.md').Trim() -ne '@AGENTS.md') { throw 'CLAUDE.md 应只包含 @AGENTS.md 导入' }
~~~

核对参考树全部文件集合、大小和 SHA-256，包括已有 `__pycache__`。此检查依据根目录的 [37 项基线](docs/audits/2026-11-17-reference-baseline.json)，不会排除参考 Markdown 或其他文件。它只在包含完整只读参考树的正式本机工作区运行；干净检出不含参考树，脚本会报告 `MISSING` 并失败。

~~~powershell
@'
from pathlib import Path
import hashlib
import json
import sys

root = Path.cwd()
baseline = json.loads((root / "docs/audits/2026-11-17-reference-baseline.json").read_text(encoding="utf-8"))
expected = {entry["path"]: entry for entry in baseline["files"]}
reference = root / baseline["reference_root"]
actual = {
    path.relative_to(root).as_posix(): path
    for path in reference.rglob("*")
    if path.is_file()
}
errors = []
for name in sorted(expected.keys() - actual.keys()):
    errors.append(f"MISSING {name}")
for name in sorted(actual.keys() - expected.keys()):
    errors.append(f"UNLISTED {name}")
for name in sorted(expected.keys() & actual.keys()):
    data = actual[name].read_bytes()
    record = expected[name]
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != record["bytes"] or digest != record["sha256"]:
        errors.append(f"CHANGED {name}")

if errors:
    print("\n".join(errors))
    sys.exit(1)
print(f"PASS: {len(expected)} reference files match baseline")
'@ | python -B -
~~~

### 参考树离线合成契约测试

这是参考项目的离线合成契约测试，不是根项目业务测试，也不证明真实插件、用户资料或外部服务可用。tester 首批实际运行的结果见 [验证记录](docs/audits/2026-11-17-verification.json)：58 项通过、5.361 秒、exit code 0。静态计数的 58 个方法本身不能证明测试执行通过。

如未来任务明确安排重跑，仅从 `E:\RLA` 根目录运行下面的原样命令。与其他参考树检查一样，它只在包含只读参考树的正式本机工作区运行；干净检出不含参考树。`-B` 避免 Python 写入字节码缓存；tester 首批实际命令和完整输出以验证记录为准：

~~~powershell
python -B -m unittest discover -s Research-Library-Automation-Integrated/Research-Library-Automation/tests/integration/plugins -p "test_*.py" -v
~~~

`-B` 只避免生成或改写 Python 字节码缓存；unittest 和测试夹具仍可能在系统临时目录创建文件。因此这不是零文件写入的检查，也不等于真实用户资料或服务测试。

不要把 `tests/integration/plugins/audit_readonly.py` 当离线测试运行：其默认路径即使不带 `--live` 也会读取本机 profile/Vault，并可能写出报告。真实采集、插件调用、写入和恢复演练不属于文档验证。

## 报告要求

交付时列明实际改动的文件、确实执行的检查及结果、未运行项、未验证的自动加载/集成行为和剩余风险。未执行的测试必须写成“未运行”，不能推断为通过。业务行为或数据流改变时同步架构、相关 ADR、README 与 CHANGELOG。公共接口变更时同步 `API.md`、契约和测试。
