# P0 计划

## 总体状态

**P0 首验范围于 2026-11-23 完成。** 工程首验、dev5 托管验收和 Obsidian 合成 Vault 演练均已通过。P0-INTEGRATION 已完成一份 Zotero 个人库 PDF 的获批导入、独立核验及 Vault 外带包笔记试用，用户确认书目与该 PDF 对应。插件、任务和部署的阶段评估已记录。 [dev5 托管验收](#dev5-托管验收2026-11-23) · [Obsidian 演练](#obsidian-合成-vault-演练) · [单附件试用](#个人库单附件试用) · [插件与后续交付评估](#插件与后续交付评估)

后续各阶段按正式实施计划推进。P1 从隔离合成工作区验证本地服务和 Obsidian 可视化文献工作台。 [实施计划](IMPLEMENTATION_PLAN.md) · [工作台用法](WORKBENCH.md)

| 编号 | 工作 | 依赖 | 验收条件 | 状态 |
| --- | --- | --- | --- | --- |
| P0-DOC | 根指令、入口、规格、架构、贡献指南、兼容性、参考索引与 ADR 基线 | 用户确认根目录与只读参考边界 | 文档职责一致；检查参考树以外全部根 Markdown 的本地链接与标题片段；核对 37 项基线；tester 和 reviewer 各自记录结论 | 已完成（2026-11-17）；tester 检查通过，reviewer 问题关闭，主 Agent 最终检查通过 |
| P0-ENV | 决定首个验收场景的工程环境、依赖策略、入口与交付形态，并验证实际环境 | P0-DOC；首验方向确认 | 目标解释器、隔离环境、哈希依赖重建、pip check 与本地 wheel 有证据；独立环境安装/导入由 tester 验收，reviewer 独立复核 | 已完成；独立工程验收、文档核验与 reviewer 复核通过 |
| P0-CONTRACT | 审查并决定领域模型、字段所有权、外部接口和数据契约 | P0-ENV；参考材料逐项核验；迁移/兼容差异调查 | 每个公共对象有来源、所有权、版本策略和验证规则；Proposed/Accepted 明确分开 | 已审定首验合成 v1、CSL 出处、合成附件与笔记快照、指定 Zotero 对象、单附件导入计划、离线文献核对单及 dev5 生成笔记与只读核验的契约；dev5 契约随实现通过 Windows x64 本地离线验收。笔记、任务及其他应用接口继续按阶段决策。 [导入计划](ZOTERO_LOCAL.md#预览导入与核对结果) · [核对单契约](RECORD_REVIEW.md) · [ADR-0009](adr/0009-generated-note-verification.md) |
| P0-READ | 实施受限的本地合成清单核对 CLI | P0-ENV、P0-CONTRACT；具体授权与数据边界 | 独立验证 wheel 安装、两种报告、诊断、路径和输出边界；reviewer 独立静态审查 | 合成首验通过（2026-11-18） |
| P0-TEST | 根项目回归测试、本地离线验证入口与托管 CI | P0-ENV、P0-READ 合成首验 | 通过同一入口离线构建当前源码、核验安装来源并独立运行根合成测试。托管作业使用合成数据与隔离目录。 | dev5 在 Windows x64 本机通过 416 项，8 项因符号链接权限跳过。托管验收 424 项全部通过，零跳过。 [本地证据](#vault-外生成笔记与只读核验) · [托管证据](#dev5-托管验收2026-11-23) |
| P0-WRITE | 设计并实现隔离写入网关、备份恢复和写后对账 | P0-ENV、P0-CONTRACT、P0-READ、P0-TEST；合成方案；逐项明确授权 | 唯一网关路径；对精确计划明确确认；核验版本/租约；先验证备份可恢复；失败可检测且不静默覆盖 | 本地离线 wheel 验收、独立静态复审及首轮隔离合成演练通过（2026-11-21）。 [演练结果](#首轮独立演练结果) |
| P0-INTEGRATION | 评估文献来源、字段所有权、附件、Obsidian、插件及部署工作流，按阶段验证 | 上述阶段通过，各系统核验权限与运行兼容性 | 文档记录能力、访问范围、归属和验收条件。各适配器提供独立权限、兼容矩阵、隔离测试和适用的恢复证据。 | 首验完成。离线 CSL 核对、合成恢复组合、Zotero 本机接入和 Obsidian 合成 Vault 演练均有独立证据。dev5 完成个人库单份 PDF 的获批导入及带包笔记的字节核验，用户确认了书目与 PDF 的对应关系。 [本机接入与附件](#zotero-本机接入与附件导入) · [生成笔记与只读核验](#vault-外生成笔记与只读核验) · [个人库书目试用](#个人库单条书目试用) · [单附件试用](#个人库单附件试用) · [Obsidian 演练](#obsidian-合成-vault-演练) |

## Git 协作与仓库范围

2026-11-20 经用户授权，`E:\RLA` 初始化 Git 并配置私有 `origin`，默认分支为 `main`。仓库范围包括根源码、测试、离线验证脚本、依赖锁和清单、CI 工作流、项目文档及 37 项参考基线。参考树、工具环境、构建产物和本机原始验证记录由本地工作区保留。 [Git 协作](../AGENTS.md#git-协作) · [仓库](https://github.com/dlam12138/RLA)

tester 从暂存树导出工程文件并执行离线验收，退出 `0`。根测试发现 83 项，82 项通过，1 项因 Windows 符号链接权限（WinError 1314）跳过。正式工作区和导出副本的文档链接、标题片段与 Claude 文本导入通过，正式工作区的 37 项参考基线一致。原始命令与输出保存在本机 `.tools/git-onboarding-tester-20261120T133635Z-3f18fa5f/`。

## P0-CONTRACT 首验契约状态

2026-11-18 提出合成清单、机器核对摘要和 Markdown 报告的字段与验证规则。草案区分完成度和发现项，说明重复分组、附件声明、输出边界与错误结果，附三份可对照的合成示例。七份参考 Schema 的适用差异、字段所有权和历史接口证据已作静态对照。JSON 与标准库是候选依赖方向。 [首验合成核对契约](CONTRACT.md) · [ADR-0003](adr/0003-synthetic-audit-contract.md)

交付文件为新增的 `docs/CONTRACT.md`、`docs/adr/0003-synthetic-audit-contract.md`，以及更新的 `docs/adr/README.md`、`docs/P0_PLAN.md`、`docs/PROJECT_SPEC.md`、`ARCHITECTURE.md`、`docs/ENVIRONMENT.md`、`README.md`、`CHANGELOG.md`。该阶段验收时尚无 Git 仓库，使用文件集合与摘要核对改动范围。 [文档验证入口](../CONTRIBUTING.md#文档验证)

- tester 于 2026-11-18 10:32:23–10:32:34 UTC 执行贡献指南三个原文检查块，均退出 0。19 份 Markdown 的 200 个本地链接与 8 个标题片段、`CLAUDE.md` 导入及 37 项参考基线通过。10:35:12 UTC 的示例综合检查退出 0，两个 JSON 围栏可解析，摘要与报告各自匹配输入的手算结果。长命令截断与标签正则误写在辅助脚本中修正，成功运行的证据和重跑时间见会话。 [tester 原始记录](lody://session/23998d52-5063-4f6e-8030-5a2b89757444?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
- reviewer 独立复核九份文档的契约及阶段说明，未发现需修复的问题。主 Agent 对照 tester 的命令块、样例及草案 SHA-256，并用根项目文件集合和摘要确认改动范围。 [reviewer 审查记录](lody://session/53431c5c-d9bf-448b-bf9f-18ec39a64971?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

依用户继续推进的请求审定合成 v1。真实文献身份、笔记、任务、权限、字段级外部接口与迁移策略保留为后续决策。 [ADR-0003](adr/0003-synthetic-audit-contract.md)

## P0-READ 合成核对验收

本轮交付 `0.0.0.dev1` 的合成核对命令、根合成测试和接口文档。CLI 使用可信本地合成目录与直属文件名。合成清单限 1 MiB、10,000 条。两种视图从同一摘要交付，文件输出使用排他创建。 [命令行接口](../API.md) · [架构](../ARCHITECTURE.md) · [根测试入口](../CONTRIBUTING.md#根项目合成测试)

### 离线验收与独立审查

- 首轮独立构建、安装及项目外 CLI 核验有原始日志。根 `unittest` 退出 `0`，发现 80 项，79 项通过、1 项跳过。验收脚本一度将带 ANSI 颜色的 `OK` 判为失败，随后按原始记录修正解析。reviewer 发现 `--help` 仍经文本标准输出，主 Agent 在首轮 wheel 上复现断管退出 `120` 和解释器诊断。coder 将帮助接入报告的字节输出路径并补充回归。首轮证据保存在 `.tools/p0-read-verify-20261118T135705Z-2d8b/logs/`。
- tester 记录复验首次编排缺少合成目录，补建后重跑。最终验收于 2026-11-18 14:09:13–14:09:41 UTC 从源码快照执行，新建了构建和运行 venv。哈希锁离线安装、两个 `pip check`、wheel 构建和离线安装均退出 `0`。从项目外 `E:\` 以 `-I -B` 核对已安装入口，两种视图均返回 `1` 和 `partial`，4 条中核对 3 条、跳过 1 条，发现项均为 7 条。已有输出冲突、报告断管和帮助断管返回 `4`。stderr 可写时断管诊断为 `output_error`。 [tester 会话](lody://session/898afaf0-e355-45da-9293-eba453b371ec?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
- 最终 wheel 为 `dist/p0-read-20261118T140735Z-r2/rla-0.0.0.dev1-py3-none-any.whl`，9,740 字节，SHA-256 `0b06165059eb413c03d77a9726eb1aeb902288a228432fd20ce3037ef27319ba`。主 Agent 核对 ZIP 与 RECORD、五个模块的源码及安装字节、`site-packages` 安装来源，并对照合成示例的原始输出与测试快照指纹。
- 在项目根用最终 wheel 的解释器运行 `python -I -B -m unittest discover -s tests -v`，退出 `0`。发现 81 项，80 项通过、1 项跳过，unittest 用时 10.024 秒。硬链接和 junction 已实测。文件符号链接夹具因当前 Windows 权限（WinError 1314）跳过。最终验收共 69 项检查通过，逐条命令、时间、退出码和原始输出保存在 `.tools/p0-read-verify-20261118T140735Z-r2/logs/` 的 `commands.jsonl` 及对应捕获文件。
- reviewer 静态复核关闭唯一 P2，确认正常帮助、预断管回归与 API 约定一致。主 Agent 又从同一最终安装验证了帮助单断管的退出 `4` 和固定 stderr，以及双断管的退出 `4`。根项目仍非 Git 仓库，文件范围以 SHA-256 清单核对。 [独立审查](lody://session/1574bfb9-ddb1-4132-b6e7-92b8294a5d54?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
- 主 Agent 于 2026-11-18 14:14:27–14:14:28 UTC 执行贡献指南的三段原文检查，退出码均为 `0`。20 份 Markdown 的 242 个本地链接及 21 个标题片段有效，`CLAUDE.md` 单一导入通过，37 项参考文件的集合、大小和 SHA-256 与基线一致。

### 交付文件与后续范围

- 新建 `API.md`、`src/rla/__main__.py`、`src/rla/_audit.py`、`src/rla/_files.py`、`src/rla/_report.py`、`tests/_support.py`、`tests/test_audit.py`、`tests/test_cli.py`。更新 `src/rla/__init__.py` 和 `pyproject.toml` 的开发版本及说明。
- 更新 `AGENTS.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/AGENT_COMPATIBILITY.md`、`docs/CONTRACT.md`、`docs/ENVIRONMENT.md`、`docs/P0_PLAN.md`、`docs/PROJECT_SPEC.md`、`docs/adr/0002-offline-cli-environment.md`、`docs/adr/0003-synthetic-audit-contract.md` 和 `docs/adr/README.md`。
- 首验边界为可信本地合成目录。远程映射盘判定由 mock 覆盖，真实远程盘和恶意目录并发替换仍待单独设计与验证。CI、真实资料读写、插件接入、备份恢复、部署和 Agent 自动加载探针均属后续验证范围。下一阶段可从已有根测试扩展 P0-TEST 的覆盖和 CI 方案。

## P0-TEST 本地验证与 CI 方案

验收目标为用现有 Windows x64 / CPython 3.14.10 环境，从当前根源码离线重建 wheel，在新运行 venv 中验证安装来源，再运行根合成测试。`dist/` 中有多份同名的 `0.0.0.dev1` wheel，首轮包与当前源码的 `__main__.py` 字节有差异。验收需核对源码、wheel 与安装记录，并防止 `RLA_TEST_USE_SRC=1` 将测试切回源码路径。 [构建和根测试入口](../CONTRIBUTING.md#工程环境与构建) · [planner](lody://session/3db4f111-6ca5-4182-9ad9-f1b716b79302?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

新增回归用例覆盖普通文件的路径与句柄身份不符、以及报告写入成功后关闭失败。静态编译覆盖 `src/rla` 和 `tests` 的 Python 源文件。托管工作流复用本地验证顺序。

- tester 于 2026-11-20 01:00:05–01:00:29 UTC 从 `E:\RLA` 执行当时贡献指南中的五段原文，退出码均为 `0`。静态编译覆盖 5 个源码文件和 3 个测试文件。从现有 wheelhouse 按哈希锁安装 5 个构建依赖，构建和运行两个新 venv 的 `pip check` 均通过。用 `python -I -B -m unittest discover -s tests -v` 验收新装 wheel，发现 83 项，82 项通过，1 项跳过，用时 8.273 秒。两条新增用例均通过。文件符号链接夹具因 WinError 1314 跳过，硬链接与 junction 用例通过。 [tester 会话](lody://session/73696f99-79a0-4891-8bf0-7af22651a109?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
- 新 wheel 为 `.tools/p0-test-20261120T010005Z-9e24e594be3a46f28f1644daa150a0b5/dist/rla-0.0.0.dev1-py3-none-any.whl`，9,740 字节，SHA-256 为 `2632a329aa7c30c7f3c56b5a7cdb12d1bf05a9170785e6cc57296beef1a4025c`。主 Agent 对照构建快照、根源码、ZIP 和安装字节，从 `E:\` 实际导入 `rla` 并核对新运行 venv 的 `site-packages`。wheel 摘要与 pip 安装记录一致。同名首轮旧 wheel 的来源核对退出 `1`，报告 `__main__.py` 字节差异和 wheel SHA-256 不匹配。`RLA_TEST_USE_SRC=1` 在独立 PowerShell 进程中退出 `1`，未启动 unittest。
- 原文块、逐段时间、退出码和原始输出位于 `.tools/p0-test-tester-20261120T005800Z-f33a3823/`，对应 `blocks-control.jsonl` 与 `doc-checks-control.jsonl`。tester 的三项文档检查均退出 `0`，覆盖 20 份 Markdown 的 247 个本地链接、26 个标题片段、Claude 文本导入及 37 项参考文件基线。主 Agent 独立执行两条定向回归并核对原始日志及文件摘要。pip 配置恢复另用未设置、空值和给定值测试成功及失败路径。主 Agent 的记录位于 `.tools/p0-test-primary-20261120T003814Z-d223d030/`。
- reviewer 独立检查两个回归夹具、离线流程和 CI 边界，未发现阻塞问题。根项目仍非 Git 仓库，主 Agent 以文件集合和 SHA-256 核对交付范围。交付文件为 `tests/test_cli.py`、`CONTRIBUTING.md`、`CHANGELOG.md` 和本计划。 [独立审查](lody://session/6a602e53-397c-4dca-b6b1-203df3617cb3?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### 单命令本地离线验证入口

`scripts/verify_p0_test.py` 将五段验收合并为一条命令。入口在 Windows x64 CPython 3.14.10 上执行静态编译、按哈希锁离线构建、新 venv 安装与来源核对及根合成测试。每次调用保留独立的工作目录、wheel、命令清单和原始日志。 [贡献指南](../CONTRIBUTING.md#工程环境与构建)

- 2026-11-20 01:55:40–01:56:02 UTC，tester 从项目根运行最终文档命令，退出 `0`。01:56:15–01:56:38 UTC，从副本外调用中文空格路径下的项目和指定 wheelhouse，退出 `0`。两次均发现 83 项，82 项通过，1 项因 Windows 文件符号链接权限（WinError 1314）跳过。
- 根运行生成的 wheel 为 9,740 字节，SHA-256 为 `d923a631c7a43067267bf25235b72150ebefe3964568d34ac2eabdb5c1810025`。主 Agent 对照两次的命令清单、原始测试输出、实际导入路径、pip 安装记录和五个模块的三方字节。根运行记录位于 `.tools/verify-p0-test-20261120T015540Z-fa64fae5f701/`。
- 缺少锁定的 `setuptools==84.2.1` 时退出 `1`，执行停在构建依赖安装。平台及路径检查用模拟的 ARM64、UNC 和远程盘结果复验。实际子进程注入摘要写入错误后退出 `1`，阶段日志可查。独立验收的原始日志与模拟记录在 `.tools/p0-test-reverify-20261120T015539Z-8f73e083/`。 [独立验收](lody://session/783a1e52-a053-4358-a98e-7b7fbc164813?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/7b17794c-51b8-441d-8273-8e25352e5157?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### Windows 托管工作流接入（2026-11-20）

经用户授权，将 `15ecb31` 中已审的工作流移入 `.github/workflows/`，保留仅 `workflow_dispatch` 的触发配置。接入前通过 GitHub API 确认私有仓库默认分支为 `main`、Actions 已启用且允许所用 action。接入沿用现有仓库设置。 [工作流](../.github/workflows/p0-test-windows.yml) · [GitHub Actions](https://github.com/dlam12138/RLA/actions/workflows/p0-test-windows.yml)

草案阶段，主 Agent 从 `6187d1c` 的干净导出运行同一验收入口，使用本机已锁定的 wheelhouse，退出 `0`。源码、wheel、安装位置及安装记录核对通过。根测试发现 83 项，82 项通过，1 项因 Windows 文件符号链接权限（WinError 1314）跳过。独立 tester 另验证了缺 wheel 失败路径和工件路径范围。 [本机原始命令与输出](../.tools/ci-draft-primary-4f671f4d/clean/.tools/verify-p0-test-20261120T135320Z-17a1fe881f45/logs/) · [草案独立测试](../.tools/ci-tester-20261120T135721Z-7c4e1a2b/REPORT.md)

### 首次托管试跑（2026-11-20）

经用户授权，手动运行 `main` 上的 `f6cf9b78ced44fe0bc88259b208d070b5a9eb471` 一次。GitHub run `44753438677` 的第 1 次执行成功，作业 `136346918807` 于 14:26:20–14:27:13 UTC 执行，共 53 秒，各步骤均成功。 [GitHub 运行记录](https://github.com/dlam12138/RLA/actions/runs/44753438677)

- 实际运行在 Windows Server 2025 x64，映像 `windows-2025-vs2026` 版本 `20261116.315.1`，runner `2.338.2`，使用 CPython `3.14.10` x64。PyPI 预置下载 5 个哈希锁定的 wheel，随后离线验收记录的 9 条命令均退出 `0`。
- unittest 用时 6.867 秒，83 项全部通过，零跳过。本机因 WinError 1314 跳过的文件符号链接用例在托管运行器上通过。
- 工件 `14636327952` 共 18,408 字节，包含 21 份文件（19 份日志、`summary.json` 和项目 wheel），到期时间为 2026-11-27 14:27:07 UTC。下载归档的 SHA-256 与 GitHub 记录一致。`rla-0.0.0.dev1-py3-none-any.whl` 为 9,821 字节，SHA-256 为 `1019faf5030b8e4120bded16db00a0ae99885e7e2af93f1af3f49134713f6975`，与摘要一致，包中 5 个 Python 模块与该提交源码核对一致（统一换行符后）。原始日志、工件与核验记录保存在本机 `.tools/ci-first-hosted-21305289/`。

当前权限无法查询计费额度，实际费用未核实。缺 wheel 的失败路径已在本地演练，托管失败路径待验证。后续托管运行须另行授权。真实资料与插件集成、写入与恢复及 Agent 自动加载仍待验证。 [托管运行规则](../CONTRIBUTING.md#github-actions-托管验收)

### dev2 托管验收（2026-11-21）

经用户授权，在 `main` 上手动运行提交 `e760411b59cedbb43a19371c63ed8425e4546311` 一次。GitHub run `44882854089` 第 1 次执行成功，作业 `136781723588` 于 08:00:53–08:01:46 UTC 执行，共 53 秒，各步骤均成功。 [GitHub 运行记录](https://github.com/dlam12138/RLA/actions/runs/44882854089)

- 作业运行于 Windows Server 2025 x64，映像 `windows-2025-vs2026` 版本 `20261116.315.1`，runner `2.338.2`，解释器为 CPython `3.14.10` x64。预置步骤从 PyPI 下载 5 个哈希锁定的 wheel。离线验收的 9 条命令均退出 `0`，安装来源与 wheel 摘要核对通过。 [命令账本](../.tools/ci-dev2-44882854089/verified/logs/commands.jsonl)
- 根 unittest 用时 18.854 秒，193 项全部通过，零跳过。本机因 WinError 1314 跳过的 5 项文件符号链接用例在此次运行中均通过。 [根测试日志](../.tools/ci-dev2-44882854089/verified/logs/unittest.stderr.txt)
- 工件 `14699140208` 为 38,800 字节，包含 19 份日志、`summary.json` 和 wheel，共 21 份文件。归档 SHA-256 为 `cac7bb8d34b02dbba109b23142c3586bd1d23d21ff2282b0fdeee8ab461d8369`，与 GitHub 记录一致，到期时间为 2026-11-28 08:01:41 UTC。 [本机工件与原始记录](../.tools/ci-dev2-44882854089/)
- 托管 wheel `rla-0.0.0.dev2-py3-none-any.whl` 为 28,066 字节，SHA-256 为 `76e4a07cddb0bb2c25d020792de5de874d9079bdb3a2fb9f5026d81d693376cb`，与验收摘要一致。主 Agent 核对了 wheel 的 RECORD，并在统一换行符后逐一对照包内 9 个 Python 模块与受验提交的源码。 [验收摘要](../.tools/ci-dev2-44882854089/verified/summary.json) · [工件核验记录](../.tools/ci-dev2-44882854089/verification.json)

当前凭据无法查询计费额度，实际费用未核实。后续托管运行须另行授权。 [托管运行规则](../CONTRIBUTING.md#github-actions-托管验收)

### dev4 托管验收（2026-11-23）

经用户授权，对 `main` 的 `0c62b8c2629ad3b62f6fd64461afb89d9ac2c95d` 执行一次手动验收。触发前后均核对提交摘要。第 1 次运行的作业 `137563490573` 从 08:09:40 到 08:11:10 UTC，共 90 秒，各步骤成功。 [GitHub 运行记录](https://github.com/dlam12138/RLA/actions/runs/45136359766)

- 运行器为 Windows x64，映像 `windows-2025-vs2026` 版本 `20261116.315.1`，runner `2.338.2`，解释器为 CPython 3.14.10。预置步骤下载五个哈希锁定的 wheel。离线验收的九条命令均退出 `0`。 [作业日志](../.tools/ci-dev4-20261123T080932Z-1b01bb10/job.log) · [命令账本](../.tools/ci-dev4-20261123T080932Z-1b01bb10/verified/logs/commands.jsonl)
- 根测试用时 52.529 秒，391 项全部通过，零跳过。dev4 本地验收中因 Windows 符号链接权限跳过的七项在托管作业中通过。 [测试原始日志](../.tools/ci-dev4-20261123T080932Z-1b01bb10/verified/logs/unittest.stderr.txt)
- 工件 `14799314555` 为 66,205 字节，包含 19 份日志、验收摘要和 wheel。下载归档的 SHA-256 为 `8a8c868eac6efccfaf2e4884eee8695c92126c36ec3c674c2da455c436358e53`，与 GitHub 记录一致。归档保留至 2026-11-30 08:11:05 UTC，本机保留下载和原始记录。 [本机工件及日志](../.tools/ci-dev4-20261123T080932Z-1b01bb10/)
- 托管 wheel 为 51,952 字节，SHA-256 为 `5d5fd06b55ba6c236906ac17e3199243e99b77e140e71d41297ac502d71b1713`，与验收摘要一致。已核对 RECORD 及全部 13 个 Python 模块。统一换行符后，模块内容与受验提交一致。 [验收摘要](../.tools/ci-dev4-20261123T080932Z-1b01bb10/verified/summary.json) · [工件核验结果](../.tools/ci-dev4-20261123T080932Z-1b01bb10/verification.json)

当前凭据查询计费用量返回 HTTP `404`，剩余额度、存储用量和实际费用未核实。 [计费用量接口](https://docs.github.com/en/rest/billing/usage#get-billing-usage-summary-for-a-user)

### dev5 托管验收（2026-11-23）

经用户授权，对 `main` 的 `a1c7bef8879f20bdc83f46312bfba008772cadbf` 手动触发 `P0-TEST Windows` 一次。第 1 次运行的作业 `137606626077` 从 09:41:54 到 09:43:24 UTC，各步骤成功。工作流采用 Windows Server 2025 x64，映像 `windows-2025-vs2026` 版本 `20261116.315.1`，runner `2.338.2` 和 CPython 3.14.10。预置步骤下载 5 个哈希锁定的 wheel。实际计费和剩余额度未核实。 [运行记录](https://github.com/dlam12138/RLA/actions/runs/45149386863) · [作业日志](../.tools/p0-dev5-ci-45149386863/job.log)

- 离线验收的 9 条命令全部退出 `0`。根测试用时 48.590 秒，424 项全部通过，零跳过。本机因 Windows 符号链接权限跳过的 8 项均在本次完成。 [命令账本](../.tools/p0-dev5-ci-45149386863/verified/logs/commands.jsonl) · [根测试日志](../.tools/p0-dev5-ci-45149386863/verified/logs/unittest.stderr.txt)
- 工件 `14804284807` 共 69,261 字节，包含 19 份日志、验收摘要和 wheel。归档 SHA-256 为 `ffa6f208570656dc70468303f1d98fb4070e21a8fe435be0682a033679720d22`，与 GitHub 记录一致，保留至 2026-11-30 09:43:19 UTC。wheel 为 54,368 字节，SHA-256 为 `63b5e30a24db722a19e9a80133efda0b6a3fca199e9a5d79d088cddf4fd944d7`。主 Agent 核对了 wheel 的 RECORD 和全部 13 个模块内容，统一换行符后与受验提交一致。 [验收摘要](../.tools/p0-dev5-ci-45149386863/verified/summary.json) · [工件核对记录](../.tools/p0-dev5-ci-45149386863/verification.json)

## P0-WRITE 隔离合成演练

2026-11-21 提出在可信本地隔离目录中为一个 RLA 生成的合成对象排他创建新版本。候选验收覆盖精确批准、版本与租约、备份在独立目录恢复、重复和并发提交、失败状态及独立回读对账。 [验收用例](adr/0004-synthetic-write-rehearsal.md) · [planner 会话](lody://session/3bffbccd-cda8-498c-b0d5-b9497205487f?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

tester 独立验证文档链接、标题片段、Claude 文本导入和参考基线。reviewer 发现冻结计划未绑定写前摘要，coder 补齐写前与预期输出的绑定及同版本漂移用例，reviewer 复核关闭该问题。主 Agent 对修订版核验 21 份 Markdown、284 个本地链接、49 个标题片段、Claude 文本导入、37 项参考指纹和 Git 空白检查，均通过。 [tester 会话](lody://session/6e36d06e-3030-467d-96f0-8a07d3af6060?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [reviewer 会话](lody://session/2fd664bc-92af-4d26-88cd-edde7f16732c?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

2026-11-21 用户授权推进本地合成实现与测试夹具。独立演练提交目标写入前需单独确认冻结计划、具体目录和允许的操作，演练结果由 tester 与 reviewer 独立核验。真实资料接入和 P0-INTEGRATION 分别按各自门禁办理。

### 本地实现验收

2026-11-21 使用 Windows x64、CPython 3.14.10 运行 `E:\RLA\.tools\cpython-3.14.10\python.exe -I -B E:\RLA\scripts\verify_p0_test.py`。离线哈希依赖安装、构建、安装来源核验与根测试的命令账本均为退出码 `0`。根测试共 135 项，133 项通过，2 项因本机缺创建文件符号链接权限而跳过（`WinError 1314`）。52 项写入用例中 51 项通过，1 项属于本次跳过。测试从根 `tests/` 运行，包由本轮 wheel 安装至新建 venv 的 `site-packages`。工作区、构建源码快照及已安装的 `_write.py` SHA-256 一致。 [验收摘要](../.tools/verify-p0-test-20261121T020405Z-27057783c086/summary.json) · [命令账本](../.tools/verify-p0-test-20261121T020405Z-27057783c086/logs/commands.jsonl) · [根测试日志](../.tools/verify-p0-test-20261121T020405Z-27057783c086/logs/unittest.stderr.txt)

独立 reviewer 核对了批准和拒绝对用户确认摘要的绑定、最终期限采样、对账与提交互斥，以及失败时的结构化指纹证据。coder 修复即时证据缺口，reviewer 复核关闭。测试和审查证据仅覆盖受控 Windows 本地目录与合成夹具。 [reviewer 会话](lody://session/2fd664bc-92af-4d26-88cd-edde7f16732c?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [tester 会话](lody://session/6e36d06e-3030-467d-96f0-8a07d3af6060?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### 首轮独立演练的冻结计划

使用新目录 `E:\RLA\.tools\p0-write-rehearsal-20261121-a`。保留固定合成对象 `a` 的 `target/a.r1.json`，排他创建一个 `target/a.r2.json`。备份、恢复验证和执行记录分别写入该根下的 `backup/`、`restore/` 和 `state/`。首轮验证正常路径，故障注入由自动化夹具覆盖。现场工件保留供核对。

| 内容 | 精确字节约定 |
| --- | --- |
| 写前版本 | `{"title":"Synthetic write rehearsal","version":"r1"}` |
| 预期输出 | `{"title":"Synthetic write rehearsal verified","version":"r2"}` |
| 合成手写对照 | `synthetic handwritten control` |
| 合成附件对照 | `synthetic attachment control` |

四项内容均为 UTF-8 无 BOM，末尾各有一个 LF。固定对象 `a` 的所有权标识为 `synthetic-owner`。展示的计划 SHA-256 为 `2914a397d50b4ccf8816ffcc23397825180024fadc3c3a14846bbf12fb520842`。执行前验证目标根尚不存在，初始化后重建计划并核对摘要。

正常路径依次初始化固定合成夹具、冻结计划、记录摘要绑定的批准、取得租约、备份并恢复到 `restore/`、提交一次、独立回读对账并保留工件。批准有效期为 15 分钟，租约为 5 分钟。成功要求独立回读的 `r2` 字节与计划一致，`r1` 和两份对照与写前基线一致，备份和恢复验证文件集合及其指纹也与写前基线一致。

冻结计划的 JSON 字节如下，使用 UTF-8 无 BOM、LF 换行，末尾有一个 LF。

~~~json
{
  "action": {
    "current_version": "r1",
    "source_name": "a.r1.json",
    "target_name": "a.r2.json",
    "target_version": "r2",
    "type": "create_version"
  },
  "after": {
    "bytes": 62,
    "name": "a.r2.json",
    "sha256": "c30fd3d23e26e2af393ee47a90115c2980c0ee7a643ab3a8fb6ff98fd7624f2f",
    "text": "{\"title\":\"Synthetic write rehearsal verified\",\"version\":\"r2\"}\n"
  },
  "before": {
    "bytes": 53,
    "name": "a.r1.json",
    "sha256": "de910643332816e77767d24cc7ee4b0b2404dfcf7c16c99cb360ac67ceb7d213",
    "text": "{\"title\":\"Synthetic write rehearsal\",\"version\":\"r1\"}\n"
  },
  "kind": "synthetic_write_plan",
  "marker_sha256": "ebeb399a89cea1e43ea69b110a158477ccc2601f819d817cb244358d87ccf28b",
  "object": {
    "id": "a",
    "owner": "synthetic-owner",
    "protection": [
      {
        "bytes": 30,
        "name": "note.handwritten.txt",
        "sha256": "537f3d535aa0ac268666ce03f91f6313c29d909defe2fc37cecf73889da8e0c6"
      },
      {
        "bytes": 29,
        "name": "attachment.bin",
        "sha256": "06297b58cd15d073485839bb057786dd66cc111d83e92130408a21421f7f2079"
      }
    ]
  },
  "rehearsal_root": "E:\\RLA\\.tools\\p0-write-rehearsal-20261121-a",
  "schema_version": 1,
  "visible_diff": "--- a.r1.json\n+++ a.r2.json\n@@ -1 +1 @@\n-{\"title\":\"Synthetic write rehearsal\",\"version\":\"r1\"}\n+{\"title\":\"Synthetic write rehearsal verified\",\"version\":\"r2\"}\n"
}
~~~

### 首轮独立演练结果

用户指示执行已展示的冻结计划。主 Agent 将这条指令对应到上节的隔离根、一次新增版本操作、恢复位置及计划摘要，并将批准写入独立的 `state/approval.json`。2026-11-21 02:58:22–02:58:23 UTC 执行提交及独立进程回读，两条命令均退出 `0`，stderr 为空。两次均使用本地验收的 wheel，已核对六个包模块的源码、wheel 和安装字节一致。 [计划展示](lody://session/d7af90cc-afaa-4ef1-81fe-046be3270554?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [执行会话](lody://session/4554a9cf-060b-46e4-bedd-f1d1811d3eec?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [命令账本](../.tools/p0-write-evidence-4554a9cf/commands.jsonl)

- 预检确认演练根尚不存在。网关冻结的 1,445 字节计划与展示的计划逐字节一致。批准绑定同一摘要和 15 分钟有效期。执行持有代次 `1` 的 5 分钟租约。
- 提交前 `r2` 不存在，`backup/` 和 `restore/` 各自的三个文件均与写前基线一致。网关记录执行意图后，排他创建一个 `target/a.r2.json`。 [提交与写前证据](../.tools/p0-write-evidence-4554a9cf/run.stdout.jsonl)
- 独立进程回读确认新版本为 62 字节，SHA-256 为 `c30fd3d23e26e2af393ee47a90115c2980c0ee7a643ab3a8fb6ff98fd7624f2f`。`r1`、合成手写笔记及附件对照的字节与写前基线一致。执行意图、目标、保护对照、备份和恢复五项对账均通过。 [回读与指纹](../.tools/p0-write-evidence-4554a9cf/reconcile.stdout.jsonl) · [演练现场](../.tools/p0-write-rehearsal-20261121-a/)

本轮独立演练覆盖可信 Windows 本地目录的正常路径，故障用例见本阶段的本地实现验收。真实资料集成、写入和本轮托管 CI 均未运行。断电耐久性和绕过提交协议的进程干预仍未验证。后续接口、字段所有权及访问范围见 [P0-INTEGRATION 评估](#p0-integration-接口与访问评估)。

## P0-INTEGRATION 接口与访问评估

2026-11-21 对照根项目契约、只读参考设计与官方来源完成文档评估。候选入口是一份用户指定的 Zotero CSL JSON 导出，报告在 Vault 外生成，来源追溯到原始字节摘要及记录位置。实时 Zotero 身份、版本、附件及 Vault 写入分别按需核验。 [ADR-0005](adr/0005-offline-integration-intake.md) · [规划记录](lody://session/6861fd2a-4fe4-4679-beca-19752636e124?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [一手资料核查](lody://session/802e0a00-3a96-4694-bb10-f3a48dcff701?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

评估交付 ADR-0005、ADR 索引、本计划、项目规格、架构、README 及 CHANGELOG。文档检查及独立审查的本机记录位于 `.tools/p0-integration-evidence-20261121/`。

### 合成导出原型

2026-11-21 交付内部入口 `rla._csl_intake`、四条记录的手写夹具、独立契约与根回归。原型仅在可信本机合成目录处理单份数组，按原始字节摘要与记录序号定位，报告未知项及重复线索，并排他创建新文件。可从本轮开发 wheel 复跑示例。 [原型契约及示例](CSL_INTAKE.md) · [手写夹具](../tests/fixtures/csl-synthetic.json)

ADR-0005 前两项的已执行检查通过。2026-11-21 05:38:18–05:38:58 UTC，tester 使用 Windows x64 CPython 3.14.10 离线重建并安装最终源码。构建及安装来源核对通过。根测试发现 167 项，163 项通过，4 项因本机文件符号链接权限（WinError 1314）跳过。跳过项包含新入口的输入、输出文件符号链接用例，均待在具备权限的环境补验。wheel 为 23,988 字节，SHA-256 为 `91414d1c7f9bc1ce63e3c0c2bf0ddca96a74d736877f5d44bc390dad7f4eecba`。 [离线验收入口](../CONTRIBUTING.md#工程环境与构建) · [wheel 验收摘要](../.tools/verify-p0-test-20261121T053818Z-9c0f835ae3e4/summary.json) · [根测试日志](../.tools/verify-p0-test-20261121T053818Z-9c0f835ae3e4/logs/unittest.stderr.txt)

tester 回读手写夹具的四条合成记录及重复分组，换名后报告字节一致，坏输入、同名及已有输出的原字节保护通过。最终 wheel 在启用 CPython 审计钩子阻断 socket 与 DNS 的进程验证中，业务文件打开只有读取所选合成导出与排他创建报告。未观察到网络尝试或针对诱饵路径的受监控操作。此证据覆盖 Python 审计事件，系统调用级访问仍待取证。 [手写夹具验收](../.tools/p0-intake-evidence-20261121/tester/REPORT.md) · [最终 wheel 访问验证](../.tools/p0-intake-evidence-20261121/tester/zotero-year/logs/audit-business-analysis.json)

独立 reviewer 发现空日期与不受支持日期的分类歧义。coder 修正空 `issued` 和显式 `date-parts: null` 的结果并添加回归，复审确认修正。主 Agent 对照最终测试日志、七个包模块的安装指纹、报告回读和复审记录。 [修复复核](../.tools/p0-intake-evidence-20261121/reviewer/RECHECK.md) · [分阶段验收](adr/0005-offline-integration-intake.md#分阶段验收)

### 隔离 Zotero 导出验收

2026-11-21 05:31 UTC，在 Windows 主机的 WSL2 Ubuntu 24.04 中，以 Bubblewrap 运行 Zotero 10.0.8 Linux x64（build `20261106171756`）。Bubblewrap 的网络命名空间仅有回环接口且没有外部路由。应用元数据记录 `networkOffline=false`。仅将工作区内的合成探针目录挂载到沙箱，独立 profile 和数据目录位于临时文件系统。通过应用的条目及导出 API 从三条合成条目中选取两条，以 UTF-8 导出 CSL JSON，关闭笔记和附件文件导出。 [运行日志](../.tools/p0-intake-evidence-20261121/app-linux/attempt-5.log) · [应用元数据](../.tools/p0-intake-evidence-20261121/app-linux/work/attempt-5/metadata.json)

运行使用的 CSL JSON 转换器（`bc03b4fe-436d-4a1f-ba59-de4d2d7a63f7`，`lastUpdated` 为 `2022-09-20 13:32:25`）与发行归档中的内置转换器字节一致，SHA-256 为 `57fbece50aac0f953a9c697d27a4c540886601c5f2b982de28f54ec0f7aa2c83`。原始导出为 714 字节，SHA-256 为 `fe81fac42bd7831708594e00399618ad9891cffcec4fc0b084166e31c6094822`。转换器将两个年份写为字符串，原型已按观察到的形状补充年份映射和回归。 [发行归档记录](../.tools/p0-intake-evidence-20261121/app-linux/downloads/zotero-verified-download.json) · [原始合成导出](../.tools/p0-intake-evidence-20261121/app-linux/work/attempt-5/zotero-export.json) · [修复记录](../.tools/p0-intake-evidence-20261121/coder/REPORT-ZOTERO-YEAR.md)

tester 用 Windows x64 的最终开发 wheel 核对原始导出字节。报告保留两条选中记录、原作者顺序和日级与年级精度，列出 DOI 重复组及两条快照出处，未选对照没有进入报告。换名复跑得到相同报告字节。同名和已有目标分别返回 `4`，输入与已有目标摘要一致。两次正常运行均退出 `0`，报告结束行完整。 [回读与保护检查](../.tools/p0-intake-evidence-20261121/tester/zotero-year/logs/zotero-year-result.json) · [合成报告](../.tools/p0-intake-evidence-20261121/tester/zotero-year/work/run-original/report.md)

原生 Windows Zotero、图形界面导出、其他应用版本、实时接口、真实资料、Vault、插件及部署按各自门禁处理。 [后续阶段门禁](#后续阶段门禁)

### 离线交付与组合验收

开发 wheel `0.0.0.dev2` 提供公共命令 `python -m rla csl-report`。它以显式选定的单份 CSL JSON 为输入，排他创建 Vault 外的 Markdown 报告。报告 v2 在头部记录源字节 SHA-256，包括空导出。旧合成清单调用继续按合成 v1 契约运行。 [命令行接口](../API.md#离线-csl-json-核对) · [报告契约](CSL_INTAKE.md)

内部组合验收从合成 CSL 导出和显式附件声明生成预览，分别记录关联声明、字节状态及可读样本的摘要。测试将预览和出处保存在固定合成对象的新版本中，由已有网关执行计划冻结、模拟批准、备份和恢复、提交及对账，核对手写与附件对照。 [ADR-0006](adr/0006-synthetic-review-composition.md) · [根测试](../tests/test_synthetic_review.py)

2026-11-21，tester 的最终离线验收于 06:20:28–06:21:09 UTC 运行，9 个子命令均退出 `0`。9 个包模块与源码、wheel、安装位置逐字节一致。根测试发现 193 项，188 项通过，5 项因 Windows 文件符号链接夹具权限（WinError 1314）跳过。组合恢复测试通过。该 wheel 为 27,814 字节，SHA-256 为 `644e6e5c0974fe641ab85cb3ea6c453e7f37e7b1e763a6752667efcdacde33b5`。五项跳过用例均已在此次 dev2 托管验收中通过。 [验收摘要](../.tools/verify-p0-test-20261121T062028Z-b08f65e64db8/summary.json) · [命令账本](../.tools/verify-p0-test-20261121T062028Z-b08f65e64db8/logs/commands.jsonl) · [tester 会话](lody://session/3ea603e3-7483-40b0-829c-2e4b14f57960?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [dev2 托管验收](#dev2-托管验收2026-11-21)

主 Agent 独立重建最终源码，得到同样的根测试计数。用新装 wheel 从项目外通过公共命令核对 714 字节的隔离 Zotero 导出，换名复跑的 1,512 字节报告完全一致，SHA-256 为 `c784471e2ba47ebfdedb1f853afe3dd385217a213a4c648d0828feaa912f0f50`。已存在目标返回 `4`，目标和原导出字节保持一致。CPython 审计钩子记录了业务输入与排他输出的打开事件，未观察到 socket 事件。独立 reviewer 无阻塞发现。文档链接、Claude 文本导入和 37 项参考基线通过。参考树离线契约测试另以贡献指南原命令执行，58 项通过。 [主 Agent 构建摘要](../.tools/verify-p0-test-20261121T061956Z-de7052baf1b8/summary.json) · [公共入口回读证据](../.tools/verify-csl-dev2-primary-eqluhv8q/evidence.json) · [独立审查](lody://session/4cf6c5c0-d476-4f57-a7df-1b6e07643e51?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

接口与隔离条件于 2026-11-21 复核。Zotero 提供选择性导出并提醒导出可能省略字段。Obsidian 使用本地 Markdown，Vault 配置与应用全局配置分别存放。现有工作流可在文件层验收，应用内操作需要额外的隔离及权限证据。 [Zotero 导出](https://www.zotero.org/support/kb/exporting) · [Obsidian 存储](https://obsidian.md/help/data-storage) · [researcher 核查](lody://session/047130a2-5bc7-428c-a67d-7537d85d4691?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### 本机离线交付包

2026-11-21 整理 dev2 交付包，采用已通过本机离线验收的 27,814 字节 wheel。包内两份合成输入取自隔离 Zotero 导出和合成清单契约示例。两种公共入口实际生成三份报告，并随离线复跑说明和文件 SHA-256 清单交付。ZIP 为 31,503 字节，SHA-256 为 `bf840d4c61cd6d687697cd57a5ce81690a72761fc2f7c4753c1545b2c7b9f798`。 [交付 ZIP](../dist/rla-0.0.0.dev2-offline-windows-x64.zip) · [CSL 示例报告](../dist/rla-0.0.0.dev2-offline-windows-x64/examples/csl-report.md) · [清单示例报告](../dist/rla-0.0.0.dev2-offline-windows-x64/examples/manifest-audit.md)

主 Agent 在 Windows x64、CPython 3.14.10 的新 venv 中离线安装包内 wheel，核对安装摘要与导入位置。CSL 入口退出 `0`，两个清单视图均按契约退出 `1`，给出 4 条中核对 3 条、跳过 1 条的部分结果。将 CSL 输出指向已有报告时退出 `4`，报告和输入保留原字节。ZIP 核对了 8 个文件及其摘要。 [本机验收摘要](../.tools/rla-dev2-offline-delivery-20261121/verification.json) · [命令账本](../.tools/rla-dev2-offline-delivery-20261121/commands.jsonl)

tester 在含中文和空格的新目录解压同一 ZIP，按包内说明离线安装并复跑。安装来源和文件清单摘要通过核对，三份复跑报告均与包内示例逐字节相同。主 Agent 对照安装记录、实际输出和退出码复核。根回归采用已记录的 dev2 本机与托管结果。 [独立交付验收](<../.tools/tester-ZIP验收 20261121T0830Z/SUMMARY.txt>) · [dev2 托管验收](#dev2-托管验收2026-11-21)

### Zotero 本机接入与附件导入

`0.0.0.dev3` 提供 `zotero probe`、`inspect`、`plan`、`import` 和 `verify`。读请求固定在 IPv4 回环，限定到个人库和调用者给定的条目键。导入要求附件位置匹配调用者选定的本机文件，以精确计划摘要授权新建副本，记录备份、独立恢复和回读结果。 [使用指南与契约](ZOTERO_LOCAL.md) · [ADR-0007](adr/0007-zotero-local-attachment-import.md)

在 WSL2 Ubuntu 24.04 中以 Bubblewrap 启动 Zotero 10.0.8 Linux x64（build `20261106171756`）。隔离环境只包含回环接口，外部路由为空，profile 和数据目录为临时目录。在合成个人库中实测 API v3、实例 ID、父条目与附件的整数版本、`library.id=0`、`/file` 的 `302` 和编码文件位置。关闭 Local API 后实测 `403`。实测包含存储文件、链接文件和链接网页。 [应用与隔离记录](../.tools/p0-zotero-live-20261121/work/wire-3/result.json) · [原始文件端点响应](../.tools/p0-zotero-live-20261121/work/wire-3/http-pdf-file.json) · [禁用响应](../.tools/p0-zotero-live-20261121/work/wire-3/http-disabled.json)

2026-11-21 09:53:01–09:54:09 UTC，tester 在 Windows x64、CPython 3.14.10 上从最终源码离线构建并安装 dev3 wheel。9 个子命令均退出 `0`，12 个包模块在源码、wheel 和安装位置逐字节一致。根套件发现 323 项，316 项通过，7 项因本机符号链接创建不可用而跳过。wheel 为 45,458 字节，SHA-256 为 `989914f89ccd881aece4ec553994176c4915f769aa6ec7080ad8c50ae370e419`。 [构建与安装摘要](../.tools/verify-p0-test-20261121T095301Z-bd4b2e13a36b/summary.json) · [命令账本](../.tools/verify-p0-test-20261121T095301Z-bd4b2e13a36b/logs/commands.jsonl) · [根测试日志](../.tools/verify-p0-test-20261121T095301Z-bd4b2e13a36b/logs/unittest.stderr.txt)

tester 用已安装的 wheel 在项目外的临时目录重放隔离 Zotero 的响应形状。以 Windows 上的合成路径核对 PDF、1,248,000 字节的补充材料及链接文件。三份附件各自比对原件、导入件、备份与恢复件的摘要。错误批准、定位失配、父项不符、版本漂移和已有目标均拒绝提交。35 次命令记录对应 849 项检查全部通过，零跳过。 [Windows 回放证据](../.tools/p0-zotero-windows-20261121/runs/dev3-20261121t095657z/evidence.json) · [回放账本](../.tools/p0-zotero-windows-20261121/runs/dev3-20261121t095657z/logs/commands.jsonl)

首次 Linux 运行发现一项 Windows URL 词法用例依赖宿主平台。修正测试以显式选择 Windows 解析分支后，tester 用同一安装环境复跑根套件，仍为 316 项通过、7 项跳过，退出 `0`。 [初次 Linux 测试日志](../.tools/p0-zotero-live-20261121/work/wheel-final-1/linux-attachment-tests.log) · [Windows 复跑日志](../.tools/p0-zotero-windows-20261121/verification/unittest-rerun.stderr.txt)

主 Agent 在隔离的 Zotero 10.0.8 Linux x64 实例旁使用 CPython 3.14.10 离线安装同一 wheel。50 项 Linux 附件测试全部通过。21 次公共命令调用均符合预期，三份附件实际完成计划、导入与独立核对，含 `#` 的链接文件经 Zotero 实际返回的 `%23` 位置通过核验。主 Agent 回读每份合成原件和三份副本，大小与 SHA-256 逐项一致。关闭 Local API 后，离线 `verify` 仍确认已完成的包。 [实连结果](../.tools/p0-zotero-live-20261121/work/wheel-final-2/result.json) · [命令账本](../.tools/p0-zotero-live-20261121/work/wheel-final-2/cli-ledger.json) · [Linux 测试日志](../.tools/p0-zotero-live-20261121/work/wheel-final-2/linux-attachment-tests.log) · [编码位置样本](../.tools/p0-zotero-live-20261121/work/wheel-final-2/http-linked-file.json)

本机交付使用上述同一 wheel，复制后复核大小和 SHA-256。独立审查确认编码文件名修复和包目录保留期间的排他约定。原生 Windows Zotero 的合成库实连已通过，实际用户库试用与 dev3 托管 CI 待单独验收。 [原生 Windows 实连](#原生-windows-zotero-实连验收) · [安装包](../dist/rla-0.0.0.dev3-py3-none-any.whl) · [使用指南](ZOTERO_LOCAL.md) · [独立复审](lody://session/972f3102-8f56-4f03-97d1-1b98f5342d87?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### 可复跑的 Zotero 合成验收

仓库提供离线回放入口，接收已知摘要的 wheel 并自行生成合成夹具。在新的工作目录运行已安装 wheel 的 `probe`、`inspect`、`plan`、`import` 和 `verify`，核对源文件、导入件、备份与恢复件。 [复跑命令](../CONTRIBUTING.md#zotero-合成协议回放)

2026-11-22，使用 CPython 3.14.10 与上述 dev3 wheel 在 Windows x64 的干净源码副本和 WSL2 Ubuntu 24.04 的 Bubblewrap 环境验收同一脚本。两边各通过 133 项检查，执行 21 条子命令，记录 61 条回环请求。三份合成附件及其九份副本的大小与 SHA-256 逐一相符。回放也重算了展示计划的摘要，确认缺少或带错实例 ID 的请求被拒绝，模拟禁用 Local API 后 `verify` 仍退出 `0`。 [Windows 报告](../.tools/p0-zotero-replay-20261122/windows-run-final/evidence/replay-report.json) · [WSL2 报告](../.tools/p0-zotero-live-20261121/work/replay-portable-20261122-final/evidence/replay-report.json)

Windows 首轮前置检查确认错误的 wheel 摘要与已有工作目录均返回 `3`。错误摘要未新建目录，已有目录的文件清单与摘要保持一致。 [前置检查记录](../.tools/p0-zotero-replay-20261122/verification/ACCEPTANCE-REPLAY.json)

### dev3 本机离线交付包

2026-11-22 将已验收的 dev3 wheel、Zotero 合成回放脚本、中文操作说明和 SHA-256 清单打包。包内 wheel 和脚本与上轮验收字节一致。Windows x64 上用 CPython 3.14.10 可在解压后离线复跑，README 也给出了接入本机 Zotero 并审阅单份附件导入计划的步骤。ZIP 为 59,243 字节，SHA-256 为 `1e398747954a4d7ea6206f271f6e8117683d9150c630bc70b86e7576b39bac0f`。 [交付 ZIP](../dist/rla-0.0.0.dev3-offline-windows-x64.zip) · [组装校验](../.tools/rla-dev3-offline-delivery-20261122/evidence/assembly.json)

tester 在名称含中文和空格的新目录解压 ZIP，按包内说明用 Windows x64、CPython 3.14.10 执行回放，并另建 venv 离线安装 wheel。回放退出 `0`，133 项检查通过，记录 21 次子命令与 61 次回环请求。独立交付验收的 72 项断言通过，包含安装来源与 `direct_url.json` 摘要、解压文件与 ZIP 的摘要、三份原件与各自三份副本。首次解包检查误判了 ZIP 成员的权限字段，修正 tester 检查后在新目录完成验收。reviewer 独立核对交付说明及项目入口，主 Agent 回读原始报告并核对 12 份合成文件的大小和 SHA-256。 [独立交付验收](../.tools/rla-dev3-offline-delivery-20261122/tester/acceptance.json)

### 原生 Windows Zotero 实连验收

2026-11-22 查询确认本机为 Windows `CoreCountrySpecific` 24H2（build 26100）。当时计划在独立来宾中运行合成库。本机为家庭版，Windows Sandbox 需要受支持的版本，已连接的机器也没有可用的 Windows 来宾。 [Windows Sandbox 支持范围](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/)

2026-11-23 在同一台 Windows 电脑上用已验收的 dev3 wheel 探测正在运行的 Zotero 10.0.8。回环端口 `23119` 的监听进程是本机安装的 Zotero。公共命令 `zotero probe` 退出 `0`，确认 API v3 与实例 ID 存在。该次请求仅访问 `GET /api/`。 [探测记录](../.tools/zotero-native-probe-20261123T053015Z-62ea585a/probe.json) · [进程核验](../.tools/zotero-native-probe-20261123T053015Z-62ea585a/process.json)

同日在 Windows 11 家庭版 24H2 x64 上，以本机安装的 Zotero 10.0.8（build `20261106171835`）程序副本新建合成库。测试使用独立的 profile、数据目录和 Windows AppData 命名空间。应用报告了实际目录、已关闭自动同步、已跳过 Office 安装及 `networkOffline=false`。测试进程独占回环端口 `11053`，日常 Zotero 的 PID、可执行路径和启动时间在四次核对中一致。 [运行结果](../.tools/p0-zotero-native-20261123/runs/native-20261123T061048Z-4d1eb435684f/result.json) · [进程核对](../.tools/p0-zotero-native-20261123/tester/logs/native-20261123T061048Z-4d1eb435684f/runner.json)

使用 CPython 3.14.10 在新 venv 中离线安装同一 dev3 wheel。存储 PDF、1,248,000 字节的补充材料和含中文、空格及 `#` 的链接附件分别完成计划预览、摘要批准演练、导入和核验。三份原件及各自的导入件、备份与恢复件大小和 SHA-256 一致。真实 `/file` 返回 `302`，链接文件名中的 `#` 编码为 `%23`。 [公共命令账本](../.tools/p0-zotero-native-20261123/runs/native-20261123T061048Z-4d1eb435684f/evidence/cli-ledger.json) · [原始文件端点响应](../.tools/p0-zotero-native-20261123/runs/native-20261123T061048Z-4d1eb435684f/evidence/http-linked-file.json)

实测 24 次应用运行期间的公共命令和 3 次退出后的核验均得到预期结果。错误批准、源路径失配、父条目不符、实例不符和版本漂移均拒绝操作。同名重放保留已有包。禁用 Local API 后，回环请求收到 HTTP `403`，公共探测命令退出 `3`。三个包的 `verify` 在禁用接口和应用正常退出后均返回 `complete`、退出 `0`。 [禁用响应](../.tools/p0-zotero-native-20261123/runs/native-20261123T061048Z-4d1eb435684f/evidence/http-disabled-0.json) · [退出后核验账本](../.tools/p0-zotero-native-20261123/runs/native-20261123T061048Z-4d1eb435684f/evidence/offline-cli-ledger.json)

独立核验器首轮使用了旧的日志字段，修正后对同一批原始记录复核，958 项检查全部通过。主 Agent 重新计算三份计划及九份副本的 SHA-256，并核对所装 wheel 摘要和日常 Zotero 进程身份。 [独立复核记录](../.tools/p0-zotero-native-20261123/tester/acceptance/native-20261123T061048Z-4d1eb435684f-recheck/acceptance.json)

### 离线文献核对单

dev4 提供 `review-record`，用导出原始字节 SHA-256 和零基索引定位一条记录。用户可附上一至两份已经导入的附件包。结果注明调用者声明的 CSL 对应关系、包保存的导入时对象关系和这次离线回读的副本摘要。报告在 Vault 外的可信目录排他创建。 [契约和用法](RECORD_REVIEW.md) · [ADR-0008](adr/0008-offline-record-review.md) · [planner 记录](lody://session/892e3f4a-9793-40f4-bdfb-ec9532df6f6a?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

- 2026-11-23 07:35:47–07:36:59 UTC，tester 用 Windows x64 和 CPython 3.14.10 运行本地离线验收。9 条子命令均退出 `0`，根测试发现 391 项，384 项通过，7 项因本机文件符号链接权限（WinError 1314）跳过。主 Agent 核对 ZIP 和 RECORD、安装来源及 13 个模块的源码、wheel 和安装字节。开发 wheel 为 51,433 字节，SHA-256 为 `3534eb080be860cdfaa5fcd4862cb5a437179d2593c2fc054a4d971680726fb7`。 [验收摘要](../.tools/verify-p0-test-20261123T073547Z-9d42477cc024/summary.json) · [命令账本](../.tools/verify-p0-test-20261123T073547Z-9d42477cc024/logs/commands.jsonl) · [根测试原始输出](../.tools/verify-p0-test-20261123T073547Z-9d42477cc024/logs/unittest.stderr.txt)
- tester 用同一 wheel 回放 Zotero 协议，133 项检查、21 次子命令和 61 条回环请求得到预期结果。公共命令探针的零包 39 项及双包 16 项检查通过，覆盖摘要失配、索引越界、既有输出、重复包名和包内文件摘要。两次首轮探针的零包声明和重复包名退出码断言按契约修正，原始结果保留在本机。 [dev4 回放](../.tools/tester-dev4-zotero-replay-20261123T073716Z/evidence/replay-report.json) · [独立 tester 汇总](../.tools/tester-dev4-acceptance-20261123T073546Z/acceptance.json)
- 主 Agent 用已交付的 dev3 wheel 生成合成附件包，回放 133 项检查通过。随后用本次安装的 dev4 wheel 和原位的 PDF、SI 包复核两条同 DOI 记录中的一条。两次核对单逐字节相同，导出重排和既有目标按预期被拒绝。审计钩子禁止套接字和打开合成原件。对账前后导出、既有报告、包和原件的摘要一致。dev3 与 dev4 的 CSL 报告及 `zotero verify` 输出逐字节相同。模拟输出短写时退出 `4` 并报告 `partial_output_possible`。本机交付 wheel 的大小和摘要与验收件一致。 [dev3 回放](../.tools/p0-dev4-dev3-replay-3581c7cd17ab/evidence/replay-report.json) · [双版本运行记录](../.tools/p0-dev4-dev3-replay-3581c7cd17ab/dev4-review/interop.json) · [合成核对单](../.tools/p0-dev4-dev3-replay-3581c7cd17ab/dev4-review/review.md) · [短写验证](../.tools/p0-dev4-dev3-replay-3581c7cd17ab/dev4-review/short-write.json) · [本机 wheel](../dist/rla-0.0.0.dev4-py3-none-any.whl)

交付代码为 `pyproject.toml`、`src/rla/__init__.py`、`src/rla/__main__.py`、`src/rla/_attachment_import.py`、`src/rla/_csl_intake.py` 和 `src/rla/_record_review.py`。根测试更新 `tests/test_attachment_import.py`、`tests/test_audit.py`，新增 `tests/test_record_review.py`。文档更新包括 `AGENTS.md`、`API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`README.md`、`docs/P0_PLAN.md`、`docs/PROJECT_SPEC.md`、`docs/RECORD_REVIEW.md`、`docs/adr/0008-offline-record-review.md` 和 `docs/adr/README.md`。

reviewer 独立审查了实现和文档，指出状态表应与 dev4 的实际验收证据对齐。补齐账本和本机交付记录后，reviewer 对照原始结果关闭该问题。dev4 的 Windows x64 托管验收已通过。真实书目的首次试用见下文 dev5 记录。 [独立审查与复核](lody://session/27027eac-e1cd-4977-90bc-c82c841b914e?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [dev4 托管验收](#dev4-托管验收2026-11-23) · [个人库单条书目试用](#个人库单条书目试用)

### Vault 外生成笔记与只读核验

dev5 扩展 `review-record`。选定一条 CSL 记录与零至两份已有附件包后，用户可生成默认核对单或书目优先的 Markdown 笔记。两种视图均可从选定证据重建，用 `--check` 核对指定文件。生成文件由 RLA 派生，用户手写内容另页保存。 [使用指南](RECORD_REVIEW.md#生成及核验笔记) · [ADR-0009](adr/0009-generated-note-verification.md) · [planner 记录](lody://session/e10663cf-0db7-4a3d-8ff5-8a54c679b3c0?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

- 首轮本地验收发现 423 项根测试，415 项通过，8 项跳过。同一构建的 Zotero 回放通过 133 项检查，端到端通过 60 项合成检查。tester 的补充探针发现，导出的 NTFS 8.3 短名可以进入候选字节比较。修复后，`--check` 在读取候选字节前用两个已校验的文件句柄身份判断是否为同一个文件。 [首轮验收及发现](../.tools/tester-dev5-loop-20261123/acceptance.json) · [首轮端到端结果](../.tools/tester-dev5-loop-20261123/e2e-results.json)
- 2026-11-23 08:40:49–08:42:23 UTC，tester 用 CPython 3.14.10 x64 从项目根运行 `scripts/verify_p0_test.py`。九个步骤全部退出 `0`。根测试发现 424 项，416 项通过，8 项因本机 Windows 符号链接权限（WinError 1314）跳过。新增短名回归用例实际执行并通过。主 Agent 核对 wheel RECORD、安装来源及全部 13 个源码模块与 wheel 和安装文件的字节一致性。复验前后清单中的 64 个项目文件指纹一致。 [验收摘要](../.tools/verify-p0-test-20261123T084049Z-fc19b71ca661/summary.json) · [命令账本](../.tools/verify-p0-test-20261123T084049Z-fc19b71ca661/logs/commands.jsonl) · [根测试日志](../.tools/verify-p0-test-20261123T084049Z-fc19b71ca661/logs/unittest.stderr.txt) · [tester 复验记录](../.tools/tester-dev5-recheck-20261123/acceptance.json)
- tester 用最终 wheel 通过 Zotero 合成回放的 133 项检查，覆盖 21 次命令和 61 条回环请求。安装后的短名探针中，`--check` 返回 `2 usage_error`，`--output` 返回 `4 output_error`，导出摘要和目录文件集合均一致。 [最终回放](../.tools/tester-dev5-recheck-20261123/zotero-replay/evidence/replay-report.json) · [短名探针](../.tools/tester-dev5-recheck-20261123/alias83-probe.json) · [tester 会话](lody://session/498e49c9-ee71-4cdc-b221-2424fb016caf?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
- 主 Agent 用最终 wheel 运行 11 次公共调用，均符合预期。原位 dev3 双包和 dev4 核对单经 `--check` 返回 `match`，重新生成的核对单与 dev4 字节相同。新笔记通过核验，历史短写和笔记截断返回 `candidate_mismatch`，另选名称可重建。交换包顺序会改变期望字节。并发写入同一新名称时一次成功、一次返回 `output_error`。已有目标返回 `output_error` 并保留原字节。审计钩子拒绝网络、原件读取和只读核验中的写入。17 个历史文件前后摘要一致。 [最终互操作记录](../.tools/p0-dev5-interop-3b3wsn03/interop.json) · [合成笔记](../.tools/p0-dev5-interop-3b3wsn03/文献笔记.md)
- 本机交付 wheel 为 53,828 字节，SHA-256 为 `3ae5749dccdd35a7bb3fe8c4f47ce0cedecc77478acef47474bd11ce53dec4cd`，与最终验收件一致。交付包含 6 个代码、测试与打包文件（`pyproject.toml`、`src/rla/__init__.py`、`src/rla/_files.py`、`src/rla/_record_review.py`、`tests/test_audit.py`、`tests/test_record_review.py`）及 11 份文档（`AGENTS.md`、`API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/P0_PLAN.md`、`docs/PROJECT_SPEC.md`、`docs/RECORD_REVIEW.md`、`docs/adr/README.md`、`docs/adr/0009-generated-note-verification.md`）。 [本机 wheel](../dist/dev5-3ae5749d/rla-0.0.0.dev5-py3-none-any.whl)
- 独立 reviewer 复核修复、最终 wheel 及验收证据，关闭两项文档问题。P0 状态分别记录 dev5 本机和 dev4 托管证据，ADR 将核验结果限定为当次读取的字节。主 Agent 验证了 29 份 Markdown 中的 552 个本地链接和 126 个标题片段、Claude 规范导入及参考树 37 项指纹。 [独立审查与复核](lody://session/b01c28d7-f8a3-4eab-8dd5-072feac694ef?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
- dev5 的 Windows x64 托管验收已通过。 [托管证据](#dev5-托管验收2026-11-23)

### 个人库单条书目试用

2026-11-23 09:25 UTC，用户授权 Agent 代选一条书目。以 GET 请求连接 Windows 本机运行的 Zotero 10.0.8，核对 API v3 和响应实例。个人库的顶层期刊条目按加入时间倒序返回一条。取普通 JSON 响应中的书目字段生成单条 CSL 快照，记录索引为零，输出位于 Vault 外。普通 JSON 序列化可查询首选附件和文件大小。本次试用记录的是 RLA 收录的书目字段，Zotero 进程实际发生的文件属性查询未单独采集。 [Zotero Local API](https://www.zotero.org/support/dev/web_api/v3/local_api) · [10.0.8 的结果限制](https://github.com/zotero/zotero/blob/10.0.8/chrome/content/zotero/xpcom/server/server_localAPI.js#L320-L385) · [附件属性查询](https://github.com/zotero/zotero/blob/10.0.8/chrome/content/zotero/xpcom/data/item.js#L5992-L6029)

从已验收的 dev5 wheel 运行五次离线命令，全部退出 `0`。成功创建 CSL 报告、核对单和生成笔记，后两者分别以 `--check` 返回 `match`。三份 Markdown 均含同一快照摘要和结束标记，快照字节在核验前后一致。范围为一条书目、零附件包。书目、报告及笔记保存在本机忽略目录。本次快照未提供引用键，输出保留缺值提示。独立 reviewer 核对了试用范围和摘要。 [本机验收摘要](../.tools/p0-dev5-real-csl-20261123-x6p483ln/acceptance-summary.json) · [独立审查](lody://session/b01c28d7-f8a3-4eab-8dd5-072feac694ef?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### 个人库单附件试用

2026-11-23 为上次书目试用的同一条 Zotero 10.0.8 个人库记录定位一份本机 PDF。使用 dev5 复验 wheel 核对实例、父条目及附件关系。用户确认冻结计划后，重新预览得到相同摘要，随后以该摘要执行一次 `zotero import`。另起进程执行 `zotero verify`，两条命令均退出 `0` 且返回 `complete`。 [导入与核对约定](ZOTERO_LOCAL.md#预览导入与核对结果) · [dev5 复验工件](../dist/dev5-3ae5749d/rla-0.0.0.dev5-py3-none-any.whl)

导入件、备份和独立恢复件各 5,564,742 字节，与获批原件的 SHA-256 一致。四份文件的物理身份各异。原件的字节数、摘要和文件身份与导入前一致，包内意图和回执也通过对账。首轮证据采集脚本在 CLI 成功后对包结果误报，随后依据原始日志和磁盘文件完成对账，首次记录保留。 [脱敏导入验收](../.tools/p0-real-pdf-review-le6q11e7/evidence/import-evidence.json) · [脱敏命令账本](../.tools/p0-real-pdf-review-le6q11e7/evidence/command-ledger.json)

原书目快照的记录索引为零，其条目键与冻结父条目及附件的父条目键一致。将快照字节复制到新的 Vault 外目录，从同一 dev5 安装生成带单包证据的核对单和笔记，分别用 `--check` 核验。四条命令均退出 `0`，两次核验各返回 `match`。两份输出记录包来源、对象版本和三份副本的摘要，核验期间快照、输出、原件和包文件的字节一致。独立 tester 核对脱敏账本和两个核验输出的原始字节。 [脱敏试用结果](../.tools/p0-real-pdf-review-le6q11e7/evidence/review-evidence.json) · [tester 记录](lody://session/498e49c9-ee71-4cdc-b221-2424fb016caf?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

用户另行确认核对单中的书目与包内 PDF 对应。收到确认后，两种视图再次只读核验，均返回 `match`。导入授权与人工对应复核各有本机记录。私人书目、附件与原始记录保留在本机忽略目录。 [脱敏人工复核](../.tools/p0-real-pdf-review-le6q11e7/correspondence-summary.json) · [独立审查](lody://session/e945a33c-e40f-4193-9040-be7e41e6d61e?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

### Obsidian 合成 Vault 演练

2026-11-23 在 WSL2 Ubuntu 24.04 以 Bubblewrap 和私有 Xvfb 启动 Obsidian 1.15.1 Linux x64。应用使用新 profile 和合成 Vault，社区插件禁用，同步关闭。探针确认应用所在命名空间仅有回环接口，外部连接取不到路由，宿主盘符和日常桌面均未挂载。应用安装包的 SHA-256 与官方发行记录一致，生成页来自已验收的 dev5 合成互操作试验。 [应用发行包](https://github.com/obsidianmd/obsidian-releases/releases/tag/v1.15.1) · [本机复跑入口和边界](../.tools/p0-obsidian-isolated-aba550bfe244/harness/README.md)

最终开发运行与 tester 的新目录复跑各通过 186 项检查。Obsidian 显示生成页与手写页，实测点击手写页内链可导航到生成页。独立进程在已有标记页追加内容并新建一页。Obsidian 的文件适配器回读已有标记页，与磁盘摘要一致，也确认新增页存在。新增页的摘要由独立磁盘检查核对。手写页与生成页保持原字节。独立合成磁盘试验核对冻结计划、模拟批准、已有目标、同名竞争与重放拒绝。应用启动前的 7 项备份恢复到新根后逐项对账。损坏备份、短写和既有恢复目标均触发预期失败，现场保留。 [开发运行](../.tools/p0-obsidian-isolated-aba550bfe244/harness/runs/accept-final-smoke-20261123T110500Z/acceptance.json) · [tester 复跑](../.tools/p0-obsidian-isolated-aba550bfe244/harness/runs/tester-20261123T103045Z/acceptance.json)

tester 的独立报告完成 215 项检查，包含证据回读及到期批准、目录漂移、备份清单损坏的补充探针。三种情况均拒绝写入且保持各自现场。独立运行前后的脚本指纹一致。补充探针初跑的夹具路径和断言修正后在新目录复验，原始记录保留。 [独立报告](../.tools/p0-obsidian-isolated-aba550bfe244/harness/runs/tester-20261123T103045Z/report/summary.json) · [命令账本](../.tools/p0-obsidian-isolated-aba550bfe244/harness/runs/tester-20261123T103045Z/tester-evidence/canonical-steps.tsv)

外部新增页在等候的 8 秒内未出现在元数据索引。应用渲染按 DOM 中的 UTF-8 文本核对，Xvfb 截图的中文受字体限制。Electron 以 `--no-sandbox` 启动，试验隔离由外层 Bubblewrap 提供。此次仅覆盖上述 Linux 应用和合成目录。正式 Vault 写入、实际同步提供方及 Windows 原生 Obsidian 仍各有验收条件。 [剩余依赖与验收条件](#剩余依赖与验收条件)

### 插件与后续交付评估

2026-11-23 核对 P0 的选择和后续启动条件。当前路径以 Zotero 为书目与附件关系来源，以本机 RLA 包和 Markdown 文件保留派生证据。用户保有手写笔记与计划批准，RLA 保存执行状态。 [字段所有权](adr/0005-offline-integration-intake.md#字段所有权) · [组合验收](adr/0006-synthetic-review-composition.md)

| 候选 | P0 选择与证据 | 后续启动条件 |
| --- | --- | --- |
| Zotero 引用键、整理插件及 Obsidian 社区插件 | 使用 Zotero 本机接口和显式 CSL 快照。公共 CLI 的核对范围是指定 CSL 字段、已有附件包证据及 RLA 生成的文件。Obsidian 的受限模式禁用第三方代码，社区插件继承应用的访问范围。 [接口与访问评估](adr/0005-offline-integration-intake.md#接口与访问评估) · [Obsidian 插件权限](https://obsidian.md/help/plugin-security) | 确定插件和版本、需要的字段或生成目录、允许的本机和网络权限、附件唯一执行者，再核验插件结果、既有笔记、兼容性、回退和所有权冲突。 |
| 定时任务与自动整理 | 当前由调用者显式运行 CLI。精确计划的批准、执行结果和独立核验各有记录。 [隔离写入](#p0-write-隔离合成演练) · [单附件结果约定](ZOTERO_LOCAL.md#结果约定) | 选定任务模型、调用范围、触发条件及失败处理，再核验重试、并发和确认过期。 |
| 交付、部署与升级 | 采用开发 wheel 和按哈希锁构建。Windows x64 本机与托管安装来源已有验收证据。 [构建和安装](../CONTRIBUTING.md#工程环境与构建) · [dev5 托管验收](#dev5-托管验收2026-11-23) | 确定目标环境、发布渠道、更新和回退方法后，验证部署与升级。 |

### 剩余依赖与验收条件

以下验收条件适用于后续集成、发布和部署。

| 工作 | 启动所需信息 | 通过条件 |
| --- | --- | --- |
| Obsidian 生成目录与附件发布 | 后续选择目标版本、Vault、生成目录所有者、附件唯一执行者、备份恢复位置及同步提供方。 | 合成应用已验收渲染、外部编辑与独立恢复。以实际目标验证发布、同步冲突和恢复，正式执行前确认冻结计划。 |
| 插件、任务和部署 | 选定具体工作流、插件与版本、任务权限、部署目标和更新方式 | 以隔离运行记录核验权限、状态及回退。发布、安装、权限扩大和生产操作按具体范围授权。 |

## P0-ENV 工程验收状态

本地只读核对报告方向和工程目标已接受，详见 [环境决策](ENVIRONMENT.md) 与 [ADR-0002](adr/0002-offline-cli-environment.md)。tester 的 [P0-ENV 验证记录](audits/2026-11-17-p0-env-verification.json)保存早期只读观察；主 Agent 的安装器与 venv 证据在各自原始 JSON 中，依赖、构建命令和阶段摘要见 [P0-ENV 工程执行报告](audits/2026-11-17-p0-env-execution.md) 和 `.tools/logs/stage-b.jsonl`。tester replacement 验收已通过；本轮文档交付检查和 reviewer 最终复核已通过。

| 验收项 | 状态 | 证据或限制 |
| --- | --- | --- |
| 首个本地只读合成核对报告方向 | Accepted | 目标为显式合成文献清单输入，生成机器可读摘要和可审阅 Markdown 报告；不授权读取真实资料 |
| 平台、CPython 版本目标、环境/打包/依赖策略 | Accepted（目标） | Windows x64、首轮 CPython 3.14.10、标准 venv、src/rla、pyproject.toml、setuptools.build_meta 与本地 wheel；执行状态见本表后续项及 ADR-0002 |
| 本机 PATH 解释器观察 | Pass（只读观察） | 记录发现 CPython 3.13.9 x64 与 3.13.3 x64；3.14/3.15 未在候选中发现且未测试。不是项目兼容性结果 |
| CPython 3.14.10 Windows x64 解释器 | Pass（工程身份） | 安装器和目标解释器结果见主 Agent 原始安装/环境记录；不表示业务兼容矩阵已验证 |
| `.venv-build` 与 pip 26.2.2 | Pass（环境身份） | CPython 3.14.10 x64；目标解释器与 venv 的八个标准库导入成功；原始输出见 `target-environment-primary.json` |
| 构建依赖锁、wheelhouse 文件摘要 | Pass | 5 个 wheel 的大小和 SHA-256 与精确 PyPI JSON 文件记录匹配；清单与 lock 见 `requirements/` |
| 哈希锁离线安装与 `pip check` | Pass | 仅用本地 wheelhouse、`--no-index --require-hashes`；安装 exit 0，pip check 无 broken requirements，exit 0 |
| 根最小工程 wheel 构建与内容检查 | Pass（未发布） | 阶段 B 构建 exit 0；wheel 仅含 `rla/__init__.py` 和元数据；ZIP CRC、RECORD 哈希/大小通过。阶段 B 未安装；tester 后续安装见下一行 |
| 独立 `.venv-check` 作者 wheel 安装与导入 | Pass（tester） | [独立验收记录](audits/2026-11-17-p0-env-execution-tester.json)：离线 hash 安装成功；从 `.tools/test-cwd` 以 `-I` 导入，命中 `site-packages`；依赖和 entry point 为空，版本约束语义正确 |
| replacement F2 锁重建、`pip check` 与隔离 wheel 构建 | Pass（tester） | 四条命令均 exit 0，重建内容检查通过；五个 ZIP 成员内容字节相同、时间戳不同；两份 1,333-byte wheel 的 SHA-256 不同，整体字节一致为 False |
| 初次独立重建 harness 失败记录 | 保留；已由 replacement 替代验收 | tester JSON 顶层状态 `completed_with_recovered_harness_failure` 保留；`replacement_run.status=passed`。初次失败不从历史中删除，细节与资源残留见执行报告及 tester JSON |
| 合成清单核对、摘要/报告、错误与部分结果行为 | P0-ENV 未运行 | 合成 CLI 的当前验收见 [P0-READ](#p0-read-合成核对验收) |
| 上一批环境文档检查与独立静态审查快照 | Pass（历史快照） | tester 的 16 份 Markdown、115 个本地链接与 2 个片段检查通过；reviewer 四项问题均关闭。计数对应 03:05 UTC 快照，不覆盖本轮新增内容 |
| 历史 ENVIRONMENT 只读身份检查示例 | Pass（现有解释器的历史记录） | 主 Agent 于 03:18 UTC 执行原文块，退出码 0；CPython 3.13.9 x64 的七个标准库实际导入成功，Python 与 pip 的即时失败检查均通过。本轮静态对照确认命令块未变，未重跑；这些结果不验证 3.14 或新执行提案 |
| 上一批执行准备文档验收快照（链接/片段与静态复核） | Pass（历史快照） | tester 当时检查 16 份 Markdown、118 个本地链接与 3 个片段通过；reviewer 确认 P1 阶段依赖闭环关闭。该结果不覆盖本轮阶段 A–C 新增或修改的文档 |
| 本轮阶段 A–C 文档与执行报告核验 | Pass | tester 本轮核验 17 份 Markdown、167 个本地链接、3 个片段、Claude 导入、37 项参考基线及 10 个保护文件均通过；reviewer 最终静态复核未发现剩余实质问题 |
| 真实资料读取、插件/外部服务、写入与恢复 | Not run | 没有业务实现；不在本阶段授权范围 |

## P0-DOC 历史证据快照（2026-11-17）

| 项目 | 状态 | 证据口径 |
| --- | --- | --- |
| 根项目业务单元/集成测试 | N/A | 根没有业务实现和根级测试套件 |
| 参考树离线契约测试 | Pass | tester 记录 58 项通过，5.361 秒，exit code 0；完整 argv/stdout/stderr/时间见验证 JSON |
| 参考树 37 文件完整性 | Pass | tester 记录测试前后集合、大小和 SHA-256 均无变化；02:14 UTC 检查再次确认；本阶段基线文件不重生成 |
| 根项目全部 Markdown 链接/标题片段 | Pass | tester 于 02:14 UTC、主 Agent 于 02:27 UTC 分别检查通过：14 份根 Markdown、91 个本地链接和 2 个片段，exit code 0；数量对应检查快照，后续文档变更需重新检查 |
| CLAUDE.md 文本入口 | Pass（02:14 UTC） | tester 确认只导入 AGENTS.md；不代表 Claude 会话端到端自动加载已验证 |
| 真实 Zotero、插件或用户资料集成 | Not run | 不属于文档任务验证 |
| 备份/恢复演练、写入或部署 | Not run | 需要独立阶段与具体授权 |
| 独立 ACP、Agent 自动加载探针 | Not run | 官方机制与文件可读不构成本机端到端证据 |
| 根文档独立 reviewer 审查 | Pass（窄范围静态复核） | 首轮问题均关闭，未发现剩余实质问题；范围与限制见交付报告，不代表自动加载或真实集成通过 |

参考 unittest 使用 `-B` 避免字节码缓存变化，但仍可能在系统临时目录写入文件；测试不属于绝对零写入。

## P0-DOC 历史文档验收

本轮已按下列范围完成检查，证据与限制见建设报告和验证记录：

- P0-DOC 历史交付共 16 个新文件：12 个主体 Markdown、主 Agent 创建的 3 份审计/交付文件（Phase 1 审计、建设报告、37 项基线）和 tester 创建的 1 份验证 JSON。该数量是历史范围快照，不代表当前项目文件总数或 P0-ENV 交付数量；参考树 37 个基线文件均保留原位。
- 说明当前无源码、依赖、构建、根测试、CI、API 与运行命令；规划与实现明确分开。
- 全根 Markdown 链接和标题片段检查覆盖根项目与 docs/audits，排除参考树；`CLAUDE.md` 只导入 `AGENTS.md`；基线检查覆盖清单中的全部 37 项并核验大小与 SHA-256。
- 参考 unittest 命令如被执行，只报告参考树离线合成契约；不运行 `audit_readonly.py` 或真实采集。
- Codex、Claude、Lody、DSH 的自动加载与嵌套行为按实际证据报告；未实测不写成通过。

参考测试由 tester 独立执行，第一批结果见 [验证记录](audits/2026-11-17-verification.json)：58 项通过，5.361 秒，exit code 0；测试仅对应合成输入、mock 和临时偏好文件，不构成根项目测试或文档独立审查。验证记录也报告 37 个参考文件测试前后集合、大小和 SHA-256 均未变化。主 Agent 的最终轻检及 reviewer 的静态复核结论已记录在交付报告中。本轮没有运行自动加载探针。

P0-DOC 收口时的根业务测试为 **N/A**；真实业务集成、备份恢复演练和 ACP/自动加载探针为 **Not run**。参考测试成绩和完整性状态见该历史批次上表及 [验证记录](audits/2026-11-17-verification.json)。这些结果不验证本轮 P0-ENV 文档。

## P0-ENV 前一批文档交付与验证快照（2026-11-17）

本轮新增 3 份文件：[环境决策](ENVIRONMENT.md)、[ADR-0002](adr/0002-offline-cli-environment.md) 和 `docs/audits/2026-11-17-p0-env-verification.json`。修改 8 份 Markdown：`AGENTS.md`、`README.md`、`ARCHITECTURE.md`、`CONTRIBUTING.md`、`CHANGELOG.md`、`docs/PROJECT_SPEC.md`、`docs/P0_PLAN.md`、`docs/adr/README.md`。它们分别承载共享指令与阅读路由、用户入口、架构边界、验证流程、变更记录、首验范围、阶段验收与决策导航。没有删除文件，也未创建源码、依赖配置、环境、Schema、API、CI 或业务测试。

本轮文档检查及静态审查已完成，证据按执行者和快照分别记录：

- tester 于 03:05:04–03:05:07 UTC 执行贡献指南中的链接/片段、Claude 文本导入与参考完整性检查，退出码均为 0：16 份 Markdown、115 个本地链接、2 个标题片段有效，37 个参考文件的集合、大小和 SHA-256 与冻结基线一致。检查前后 Markdown 摘要未变，8 份受保护旧文件摘要一致；根项目清单为 19 文件（16 Markdown、3 JSON）。这些数量对应当次快照。
- reviewer 于 03:01 UTC 对修订后的文件独立静态复核，四项发现均关闭，未发现剩余实质问题；没有执行命令或验证真实集成。主 Agent 对照会话结论、文档内容及 tester 原始记录核对，不把角色声明替代为运行证据。
- tester 保存的早期环境块记录含身份和 pip 输出，但子命令状态采集不完整；该历史记录仍标为未确认，不补填推测退出码。后续源码对照确认执行块与当前文档一致，不将其称为旧版文档。
- 主 Agent 于 03:18:05.2885611–03:18:06.0117158 UTC 直接从 `docs/ENVIRONMENT.md` 提取并执行完整原文 PowerShell 块，外层仅增加错误终止、计时及失败检查。工具返回退出码 0，输出 CPython 3.13.9 x64、pip 25.3，`json`、`argparse`、`pathlib`、`tomllib`、`unittest`、`venv`、`ensurepip` 的实际导入均为 true；原文中 Python 与 pip 的即时非零检查均通过。这是主 Agent 补充检查，不是 tester 的子命令采集结果。
- 主 Agent 状态归档后，于 03:19:57.5782562–03:19:57.7308597 UTC 从贡献指南提取并执行链接/片段原文块，退出码 0：16 份 Markdown、115 个本地链接、2 个标题片段通过。本条仅补记该次结果，未增加链接或改变检查命令。
- tester 随后在 03:22:27.2662813–03:22:28.6503689 UTC 记录了当前环境块的一次独立补验：即时捕获的 Python、pip 退出码及 runner 退出码均为 0，七个标准库导入成功；执行前后 ENVIRONMENT 文件摘要一致。该条保存在同一验证 JSON 的第三批记录，明确标注 Get-Command 格式化输出缺失、路径脱敏等限制；早期未确认记录继续保留。主 Agent 已核对参数、输出和状态字段，后续验证会话结束，不再重跑检查。

本轮查阅的关键资料为根 AGENTS、项目规格、架构、贡献指南、环境决策、ADR-0002、P0 计划、README、ADR 索引及相关验证记录；沿用 P0-DOC 受保护证据，不回写历史成绩。实际文件差异与 3 新增、8 修改的范围一致，根仍非 Git 仓库。58 项参考测试本轮未重跑。

**上一批文档结束时，P0-ENV 与整体 P0 继续保持进行中。** 当时 CPython、venv、构建依赖和 wheel 尚未验证；这段历史快照不描述当前工程执行。当前状态见下方阶段 A–C 记录。根业务测试仍为 N/A，真实资料读取、外部集成、备份恢复、写入、部署与 Agent 自动加载仍为 Not run。

## P0-ENV 上一轮执行准备文档快照（2026-11-17）

以下提案和检查结果记录的是上一批文档交付当时的状态；它们不描述后来安装与构建的结果。当前工程执行状态见下方“P0-ENV 阶段 A–C”。

本轮仅修改现有 [ENVIRONMENT](ENVIRONMENT.md)、本计划与 [CHANGELOG](../CHANGELOG.md)。下一次目标环境步骤整理为 [目标环境执行准备](ENVIRONMENT.md#target-environment-execution-preparation)，实施方案仍为 Proposed/未执行；文档检查与独立静态复核已完成。

- CPython 3.14.10 是基于 2026-11-17 已核官方发布资料的安装候选，不称为最新版本。发布页大小和 SHA-256 是网页值，不是下载文件实测；执行前须重查，变化时停止报告。
- 安装器、Sigstore bundle/客户端、第三方闭包、签名验证服务端点及网络 allowlist 尚未准备。工件获取和安装均需针对精确计划取得授权。
- 只读候选查找仅覆盖命令名及两条显式路径；未递归搜索、未运行解释器，不能推断整机没有 CPython 3.14。
- 所列 8 条词法绝对路径在 2026-11-17T04:21:58.8189660Z 的有限 Test-Path 检查中均为 False，未创建或执行；这不验证权限、父目录链、真实解析边界或磁盘空间。实施前必须重查，任何路径越界或已存在都停止，不覆盖或复用。
- venv、锁定依赖及 wheelhouse 重建尚未运行。根项目仍没有 pyproject 或业务包；P0-ENV 获得单独代码范围授权后，可做不含领域对象、公共业务 API、CLI 或报告行为的最小工程骨架与根 wheel 安装/导入验收。领域/业务契约和真实报告实现仍须通过后续 P0-CONTRACT 门禁。
- 此计划没有授权下载、安装、修改用户设置、提权、重启、联网到未列来源或执行清理；所有这些动作仍为 Not run。

本轮实际验证与审查：

- tester 从根目录分别执行 CONTRIBUTING 的“全根项目 Markdown 链接与片段”和“参考树完整性”原文块。该来源文件 SHA-256 为 `38e395accbb75f71072b3a733c2e6c887c8680f4808a74eb8bf4ba3c74ed3ce4`，未修改。
- 链接检查于 04:28:21–04:28:35 UTC 完成，tool exit 0，stdout 为 `PASS: 118 local links and 3 fragments in 16 root Markdown files`，stderr 为空。参考检查于 04:28:47–04:29:01 UTC 完成，tool exit 0，stdout 为 `PASS: 37 reference files match baseline`，stderr 为空。首次围栏提取解析失败时检查未执行；正式结果来自修正提取后的两次独立调用。
- reviewer 初审发现 P1 阶段依赖闭环；coder 修订后，独立窄复核确认已关闭，未发现新的实质问题。原有 P0-ENV wheel 验收与 P0-CONTRACT 依赖均保留；纯工程工件与业务契约的范围已明确。静态复核没有运行测试或安装软件。
- 主 Agent 核对文档内容、官方原文和上述执行记录。根文件集合仍为 19 个，仅本节列出的 3 份 Markdown 有修改，另 16 份文件摘要与本轮修改前一致；没有新增或删除。对照历史证据中的命令文本，现有身份检查块未变。本轮未重跑身份探针或 58 项参考测试，未修改任何审计 JSON。
- 主 Agent 状态归档后于 04:34:26.5370290–04:34:26.7343608 UTC 执行贡献指南中的链接/片段原文块，退出码 0：16 份 Markdown、118 个本地链接、3 个标题片段通过。本条仅补记实际结果，不增加链接或修改检查命令。

## P0-ENV 阶段 A–C 工程执行状态（2026-11-17）

本阶段把已批准的最小工程环境目标落地；汇总证据与限制见 [P0-ENV 工程执行报告](audits/2026-11-17-p0-env-execution.md)。原始安装器与目标环境记录归主 Agent；依赖下载、PyPI 摘要核对、离线安装、pip check、wheel 构建及静态检查的逐条命令和输出见 `.tools/logs/stage-b.jsonl` 与对应 stdout/stderr 文件。

- CPython 3.14.10 安装器退出码 0；目标解释器及 `.venv-build` 均为 x64，pip 26.2.2，八个标准库模块实导成功。安装器配置未追加 PATH、文件关联或快捷方式，未包含 launcher；未提权、未重启。安装器传统行为仍可能涉及用户级登记或共享组件，不能声称全局零写入。
- 首次 Sigstore 默认 TUF 路径验签后，主 Agent 观察到 `%USERPROFILE%\AppData\Local\sigstore\sigstore-python\Cache\tuf` 两份文件。无运行前基线，不能判断原本状态或断言由该次运行创建。后续显式 ClientTrustConfig 离线验签返回 `OK`，绕开默认缓存路径；离线验签不更新撤销信息。文件没有清理；主 Agent 后续报告集合、大小、mtime 未变，本轮未独立复查。
- 构建依赖直接要求为 `build==1.6.1`、`setuptools==84.2.1`，解析得到 colorama 0.4.6、packaging 26.3、pyproject-hooks 1.3.3。5 个 wheel 都与 PyPI 精确 JSON 文件摘要匹配，锁和 manifest 已生成。参数顺序错误曾导致 pip exit 2，未下载；更正后成功。首次 metadata 检查因 setuptools wheel 内多个 METADATA 退出 1，未写锁；修正为按 Name/Version 匹配后成功。这些失败和修复均保留在 stage-B 日志。
- 离线 `--no-index --require-hashes` 安装 exit 0，`pip check` exit 0。`python -m build --wheel --no-isolation --outdir dist` exit 0；开发 wheel 为 `rla-0.0.0.dev0-py3-none-any.whl`（1,333 bytes），ZIP CRC 与 RECORD 内容检查通过。阶段 B 构建步骤没有安装或发布该 wheel；随后 tester 独立安装验收通过。构建 stderr 有 `NO_COLOR` 与 `FORCE_COLOR` 同时设置的提示，不影响 exit 0。
- tester 已在 `.venv-check` 离线 hash 安装作者 wheel，并从 `.tools/test-cwd` 以 `-I` 导入，来源命中 `site-packages`；依赖、entry point 和版本语义检查通过。replacement F2 于 05:44:07.3451511–05:44:16.4388377 UTC 在 `.tools/venv-build-repro-20261117T054014Z` 创建新环境，并从两份核对副本构建；hash 锁离线安装、`pip check` 和隔离 wheel 构建四条命令均 exit 0，内容检查通过。作者 wheel 和重建 wheel 的 SHA-256 不同，整体字节一致为 False。
- tester JSON 顶层保留 `completed_with_recovered_harness_failure`，replacement_run 为 passed；初次失败与约 120,059,245-byte REPL stderr 残留未抹除或复用。P0-ENV 工程验收通过；R1 唯一 P3 日志歧义已追加纠正并经 reviewer 复核关闭，本轮文档链接/片段核验及 reviewer 最终复核均通过。根业务测试 N/A；合成报告、真实资料、外部服务、写入、备份恢复、部署与自动加载均未运行。

本阶段查阅根 AGENTS、ENVIRONMENT、ADR-0002、P0_PLAN、项目规格、架构、CONTRIBUTING 及历史环境证据；新增事实按原始日志或交接观察注明来源与限制。根仍非 Git 仓库。P0-ENV 的工程、文档和独立审查验收均已完成。下一步是明确 P0-CONTRACT 的对象、字段、所有权与验证规则；阶段完成不自动授权业务实现或真实资料读取。

## 后续阶段门禁

1. P0-ENV、P0-CONTRACT 首验范围和 P0-READ 合成首验已通过。真实资料访问依单独授权。
2. 对每份参考规格、Schema、适配器和历史结论做差异审查；不要直接复制旧文件。
3. P0-READ 交付合成 CLI 和根测试。覆盖、静态检查和 CI 方案验收见 [P0-TEST](#p0-test-本地验证与-ci-方案)。
4. 写入前需有隔离环境、可验证备份与恢复流程、精确变更计划、单独用户授权、版本/租约校验和写后对账。
5. 删除、覆盖、迁移、扩大权限、部署或高成本操作须另行具体授权。通过某阶段不自动批准下一阶段。

## 文档与 API 触发

架构或决策变化时，同步更新 [ARCHITECTURE.md](../ARCHITECTURE.md)、相应 ADR、[README.md](../README.md) 和 [CHANGELOG.md](../CHANGELOG.md)。公共接口变化时同步更新 [API.md](../API.md)、契约与根测试。文档验证命令见 [CONTRIBUTING.md](../CONTRIBUTING.md)。
