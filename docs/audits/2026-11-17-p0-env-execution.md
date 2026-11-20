# P0-ENV 工程执行报告

日期：2026-11-17（UTC）  
状态：P0-ENV 已完成。tester 独立工程验收、文档检查和 reviewer 最终静态复核均已通过。整体 P0 继续进行中，下一阶段为 P0-CONTRACT。

## 范围与结果

本轮执行用户已授权的 CPython 3.14.10 Windows x64 本地环境、hash 锁定构建依赖和最小工程 wheel。根项目已有 `src/rla/__init__.py`、`pyproject.toml`、构建依赖锁/manifest 和开发 wheel；没有领域对象、业务 API、CLI、报告行为、根业务测试或 CI。阶段 A/B 执行者没有将 wheel 安装到 `.venv-check`；tester 后续独立安装/导入与 replacement 验收通过，详见下文。wheel 未发布，也未运行真实资料、服务或写入工作流。

执行分工：阶段 A 的安装器、Sigstore 验证、目标解释器和 `.venv-build` 由主 Agent 实际执行；阶段 B 的构建依赖闭包核验与锁生成、离线安装、`pip check` 和 wheel 构建由 coder 实际执行。主 Agent 核对阶段 B 的原始命令参数、输出、退出码、摘要和工件；此处“核对”不表示主 Agent 执行了阶段 B 命令。

根目录仍不是 Git 仓库。没有修改参考树、旧审计文件、主 Agent 的安装/环境 JSON 或 tester 记录。逐命令证据见 [阶段 B JSONL](../../.tools/logs/stage-b.jsonl) 和同目录 stdout/stderr 文件；阶段 A 原始记录见 [安装器记录](../../.tools/logs/install-primary.json)、[目标环境记录](../../.tools/logs/target-environment-primary.json) 及 [阶段 A 日志](../../.tools/logs/stage-a.jsonl)。

## 文件变更与证据归属

### 新增或修改的项目文件

- 本轮新增并修订 [`pyproject.toml`](../../pyproject.toml)：`Primary.before` 基线确认起始根项目不存在该文件；本轮创建后再把包发现范围收窄为 `rla` / `rla.*`，并声明最小工程包和构建后端。
- 新增 [`src/rla/__init__.py`](../../src/rla/__init__.py)：仅提供占位包，不含领域对象或业务 API。
- 新增 [`.gitignore`](../../.gitignore)：忽略本轮工程生成物及本地环境目录。
- 新增 [`requirements/build-win-py314.lock`](../../requirements/build-win-py314.lock) 与 [`requirements/build-win-py314-manifest.json`](../../requirements/build-win-py314-manifest.json)：固定构建依赖及其来源、文件摘要证据。
- 新增 [`requirements/sigstore-win-py313.lock`](../../requirements/sigstore-win-py313.lock) 与 [`requirements/sigstore-win-py313-manifest.json`](../../requirements/sigstore-win-py313-manifest.json)：阶段 A Sigstore 验签工具闭包与工件来源快照；manifest 仅是阶段 A 历史快照，不代表项目整体构建或业务依赖进度。
- 生成 [`dist/rla-0.0.0.dev0-py3-none-any.whl`](../../dist/rla-0.0.0.dev0-py3-none-any.whl)：未发布的最小工程 wheel。
- 生成目录类别：主 Agent 建立 `.tools/downloads/cpython-3.14.10/`、`.tools/cpython-3.14.10/`、`.tools/venv-verify/` 与 `.venv-build/` 等阶段 A 环境/材料；coder 建立 `.tools/wheelhouse/build/` 并产生 `build/`、`src/rla.egg-info/` 与 `dist/` 构建产物。`.tools/logs/` 保存阶段 A/B 日志、执行脚本和 stdout/stderr；不在此逐一展开生成目录中的每份临时或逐命令文件。
- 修改 [阶段 B 命令日志](../../.tools/logs/stage-b.jsonl)：保留原始失败事件，追加一条纠正，说明失败事件的 `created` 是预期输出路径而不是实际创建结果；原始时间和退出码未改。

### 文档新增或修改

- [`AGENTS.md`](../../AGENTS.md)：同步工程现状、任务路由与授权边界。
- [`README.md`](../../README.md)：更新项目入口和当前实现状态。
- [`ARCHITECTURE.md`](../../ARCHITECTURE.md)：同步工程验收结果、未验证的业务兼容性与文档/ reviewer 收口状态。
- [`CONTRIBUTING.md`](../../CONTRIBUTING.md)：记录当前工程验证入口与文档扫描范围。
- [`CHANGELOG.md`](../../CHANGELOG.md)：记录最小工程包、依赖锁和开发 wheel。
- [`docs/ENVIRONMENT.md`](../ENVIRONMENT.md)：记录目标环境、依赖、wheel 证据及缓存偏差。
- [`docs/P0_PLAN.md`](../P0_PLAN.md)：更新 P0-ENV 状态、证据与未完成门禁。
- [`docs/PROJECT_SPEC.md`](../PROJECT_SPEC.md)：澄清工程占位包不等于报告业务实现。
- [`docs/adr/0002-offline-cli-environment.md`](../adr/0002-offline-cli-environment.md)：保留 Accepted 工程决定，区分决策时背景与当前执行事实。
- 本文件为新增执行报告，汇总阶段范围、执行分工、文件清单、证据及限制。

### 证据维护者与未回写范围

- 主 Agent 独占维护阶段 A 的 [安装记录 JSON](../../.tools/logs/install-primary.json) 和 [目标环境记录 JSON](../../.tools/logs/target-environment-primary.json)；它们分别记录安装器执行和目标解释器/venv 身份。本报告仅链接和引用，未修改。
- tester 独占维护 [P0-ENV 独立验收 JSON](2026-11-17-p0-env-execution-tester.json)。顶层 run `p0-env-tester-20261117T0525Z` 保留 `completed_with_recovered_harness_failure`；`replacement_run.status=passed` 记录纠正后的工程验收。初次失败没有被删除或改写。
- 五份历史审计/交付证据均未回写：[Phase 1 审计](2026-11-17-phase1-audit.md)、[参考基线](2026-11-17-reference-baseline.json)、[原 tester 验证记录](2026-11-17-verification.json)、[原环境只读观察](2026-11-17-p0-env-verification.json) 和 [Agent-Native 建设报告](2026-11-17-agent-native-delivery.md)。参考树保持只读。

## 授权范围说明

此前根 `AGENTS.md` 反映的是仅做文档和证据整理的阶段范围。本轮用户明确授权下载并验核公开 CPython/构建工件、建立项目专用本地解释器和 venv、锁定依赖，以及创建最小纯工程包并构建 wheel，因此指令中的工程任务边界随本轮事实同步更新。该授权仅对本轮列明的工程操作有效，不是未来工作的默认许可；真实文献资料仍不得据此读取或外发，私人内容和凭据保护未弱化，用户库写入仍需隔离备份/恢复、精确变更计划、单独明确授权、版本/租约核验及写后对账。

## 阶段 A：安装器、Sigstore 与目标环境

- 官方 CPython 3.14.10 x64 安装器存于 `.tools/downloads/cpython-3.14.10/python-3.14.10-amd64.exe`，33,498,520 bytes；实测 SHA-256 与 Python 发布页值一致。安装于 05:09:57–05:10:21 UTC 结束，exit 0，目标为 `.tools/cpython-3.14.10`。参数禁用 PATH 追加、文件关联、快捷方式和 launcher；未提权或重启。完整参数见主 Agent 的安装 JSON。
- `.tools/cpython-3.14.10/python.exe` 实测为 CPython 3.14.10 x64，pip 26.2.2。目标解释器和 `.venv-build` 各自实际导入 `json`、`argparse`、`pathlib`、`tomllib`、`unittest`、`venv`、`ensurepip`、`ssl` 成功；身份、pip 和逐项输出见目标环境 JSON。
- 安装器 bundle 用 Sigstore 4.5.1 核验。阶段 A 的可复现脚本从已锁定 wheel 内的 production trust root 和 signing config 生成 ClientTrustConfig，使用顶层 `--trust-config`、`verify identity --offline`，检查身份 `hugo@python.org` 和 issuer `https://github.com/login/oauth`。2026-11-17 05:08:18–05:08:19 UTC 返回 `OK`、exit 0；脚本、配置及原始输出见 [验签脚本](../../.tools/logs/sigstore-client-trust-config-and-offline-verify.py)、[信任配置](../../.tools/cache/rla-sigstore-client-trust-config.json) 和 [验签记录](../../.tools/logs/sigstore-offline-verify-with-trust-config.txt)。离线验签没有更新撤销信息，不能证明撤销状态的新鲜度。

### 用户 profile 缓存观察与纠正

早先默认 TUF 路径的一次验签记录错误写有 `no_user_profile_cache: true`。主 Agent 观察到 `%USERPROFILE%\AppData\Local\sigstore\sigstore-python\Cache\tuf` 下有 `trusted_root.json`（6,787 bytes）和 `signing_config.v0.2.json`（1,034 bytes），mtime 约为 `2026-11-17T04:58:24Z`。没有运行前基线，不能判断文件此前是否存在，也不能断言由该次运行创建。该观察及纠正已追加到阶段 A JSONL；原有失败记录未回写。主 Agent 后续报告文件集合、大小、mtime 未变；本轮未再次检查，没有删除或清理 profile 文件。后续显式 trust config 验签绕过默认 production TUF 缓存路径。不能把本轮描述为全局零写入。

阶段 A 日志另保留了一条首次 transcript 摘要解析失败产生的空字段事件；紧随其后的纠正事件将其标为无效，完整参数、输出、退出码在后续记录和原始 transcript 中。未改写旧行。

## 阶段 B：构建依赖与 wheel

构建依赖解析由 `.venv-build` 的 CPython 3.14.10 / pip 26.2.2 执行。直接要求为 `build==1.6.1`、`setuptools==84.2.1`；目标解析闭包为：

| 包 | 锁定版本 | 角色 |
| --- | --- | --- |
| build | 1.6.1 | 直接要求，wheel 前端 |
| setuptools | 84.2.1 | 直接要求，构建后端 |
| colorama | 0.4.6 | 传递依赖 |
| packaging | 26.3 | 传递依赖 |
| pyproject-hooks | 1.3.3 | 传递依赖 |

`pip download` 使用明确的 `https://pypi.org/simple` 索引和二进制 wheel 限制；verbose transcript 中的工件 URL 仅观察到 `files.pythonhosted.org`，没有其他 host。锁生成脚本逐个读取 wheel 主 distribution 的 METADATA，并向精确的 `pypi.org/pypi/{name}/{version}/json` 端点核对文件名、大小和 SHA-256；脚本检查 metadata 响应最终主机仍为 `pypi.org`。5 个摘要全部匹配。完整哈希见 [build-win-py314.lock](../../requirements/build-win-py314.lock)，来源、文件大小、PyPI JSON 响应摘要和构建目标见 [依赖 manifest](../../requirements/build-win-py314-manifest.json)；wheel 文件在 `.tools/wheelhouse/build/`。

仅用该 wheelhouse、`--no-index --only-binary=:all: --require-hashes` 安装到既有 `.venv-build`，exit 0；`pip check` 输出 `No broken requirements found.`，exit 0。随后执行：

~~~text
E:\RLA\.venv-build\Scripts\python.exe -I -B -m build --wheel --no-isolation --outdir dist
~~~

wheel 构建 exit 0，生成 [rla-0.0.0.dev0-py3-none-any.whl](../../dist/rla-0.0.0.dev0-py3-none-any.whl)，1,333 bytes，SHA-256 为 `e669670102ceb4e32c5723bd0ded2366ac24fce8b8b50bdd799226e8363486eb`。`pyproject.toml` 的包发现范围为 `rla` 与 `rla.*`。构建使用已安装工具、不请求隔离环境依赖安装；输出日志未显示网络下载，但本机未设置 OS 级网络阻断。构建 stderr 有 `NO_COLOR` 与 `FORCE_COLOR` 同时设置的提示，不影响退出码。wheel 检查确认 ZIP CRC、每项 RECORD 哈希和大小有效；只含 `rla/__init__.py` 与四个 wheel 元数据文件，没有运行时依赖。阶段 B 构建步骤未安装该 wheel；随后 tester 的独立安装验收见下节。

执行中曾发生以下失败，均保留原日志：

- 首次 pip 参数顺序错误，`--index-url` 放在 `download` 前，pip 报 `no such option`、exit 2；没有下载。改正顺序后成功。
- 首次 wheel 元数据脚本把 setuptools wheel 中 13 个 METADATA 视为歧义，Python exit 1；未写锁或 manifest。脚本修正为按 wheel 文件名的 Name/Version 选择主 distribution 后成功。
- 日志 bootstrap 和一次路径预检分别出现 PowerShell 解析/字面量错误；准确 shell 退出码未捕获，不推测。wheelhouse 目录已在 bootstrap 出错前创建，后续检查为空并记入 stage-B 日志。另一次预检发现 `.venv-check` 已存在；阶段 B 未创建或改动它。后续 tester 独立验收见下节。

## Tester 独立验收与 replacement run

- tester 在 `.venv-check` 使用本地 hash 约束离线安装作者 wheel，exit 0；从 `.tools/test-cwd` 以 `-I` 导入成功并命中该环境的 `site-packages`。检查确认无运行时依赖、无 entry point，版本约束语义正确。
- replacement run `F2` 于 `2026-11-17T05:44:07.3451511Z–2026-11-17T05:44:16.4388377Z` 完成：在新路径 `.tools/venv-build-repro-20261117T054014Z` 建立隔离 venv，从仅含根 `pyproject.toml` 和 `src/rla/__init__.py` 两个已核对副本的 `.tools/repro-project-20261117T054014Z` 构建。新 venv、`--no-index` hash 锁安装、`pip check`、隔离 wheel 构建四条命令均 exit 0；wheel 内容检查通过。完整 argv、逐项输出和目标路径见 tester JSON 的 `replacement_run` 与 `final_scope`。Lody 操作 `rla-env-rebuild-harness-correction-20261117` 成功完成。
- 作者 wheel 与 replacement wheel 均为 1,333 bytes，SHA-256 分别为 `e669670102ceb4e32c5723bd0ded2366ac24fce8b8b50bdd799226e8363486eb` 和 `5a11ec0b2b93150587bd917bc191f7161ae72a1f5df1dad2158dbc40f7023a45`。主 Agent 逐 ZIP 项比较确认五个成员的内容字节相同，但 ZIP 时间戳不同；两份 wheel 整体哈希不同，不能声称 wheel 字节一致或字节级可复现。哈希锁离线重建、安装和结构验收通过。
- tester JSON 顶层状态保留 `completed_with_recovered_harness_failure`；replacement run 状态为 `passed`。初次参数误绑定的重建 wrapper 已停止，旧失败目标 `.tools/venv-build-repro` 未复用或清理；约 120,059,245 bytes 的 REPL stderr 仍保留，形成实际磁盘/资源占用。路径和记录范围见 tester JSON；不推断其此前状态或额外资源余量。

## 验收状态与边界

- 阶段 A 的 CPython 安装器、目标解释器身份及 `.venv-build` 环境由主 Agent 实际执行；阶段 B 的依赖闭包/锁、离线安装、`pip check` 和作者 wheel 构建由 coder 实际执行；独立 `.venv-check` 与 replacement run 由 tester 验收。主 Agent 核对对应原始证据。
- P0-ENV 工程验收已通过：作者 wheel 独立安装/导入与 replacement F2 锁重建、`pip check`、隔离构建均通过。初次 tester harness 失败仍保留在 JSON，不能称整批执行从未失败。字节级 wheel 一致性未通过。
- reviewer 最终静态复核确认 R1 唯一 P3 日志歧义已关闭，未发现剩余实质问题；原始失败行未回写。tester 本轮文档与完整性检查通过后，主 Agent 依据 reviewer 已审查的条件式收口措辞将 P0-ENV 标为完成。整体 P0 仍进行中，下一阶段 P0-CONTRACT 需另行确定范围，不自动授权业务实现或真实读取。
- 根业务测试为 N/A。合成清单核对、摘要/报告、错误/部分结果、真实文献资料、Zotero/Obsidian、插件/外部服务、写入、恢复、部署、CI 和 Agent 自动加载均未实现或未运行。
- 本次文档收口没有重跑命令验证、安装器、构建、探针、验签、测试或研究；本报告作者没有创建、打开或修改 `.venv-check`，没有清理用户缓存，没有发布 wheel。
- 构建 lock 证明当前目标环境可离线安装这组构建工具，不证明业务兼容性、独立环境安装、跨平台支持或字节级可复现 wheel。
## 本轮文档验收与收口

tester 于 06:09–06:12 UTC 完成最终文档与范围检查：17 份 Markdown、167 个本地链接、3 个标题片段通过；Claude 导入、37 项参考基线和 10 个保护文件摘要均通过。自有文件集合为 29 项，符合 19 项原文件加 10 项预期新增文件；检查期间 Markdown 无变化。有效命令均 exit 0；早期提取/包装错误和更正记录保留于 tester JSON 的 final_document_validation/document_review，不把带错误输出的默认退出码当作通过。

reviewer 最终静态复核未发现剩余实质问题，并审查了条件式状态收口措辞。主 Agent 核对上述原始记录后，只同步当前阶段状态；历史快照、失败记录、wheel 字节不一致、缓存观察和业务未实现的限制均保留。收口后的轻量 Markdown 检查另记于 Primary 执行 JSON。

最终文档与范围验收：tester 检查 17 份项目 Markdown、167 个本地链接、3 个标题片段和 CLAUDE 导入文本通过；37 项参考基线和 10 份保护文件匹配，项目自有文件集合为预期 29 项，检查前后 Markdown 未变化。命令提取与包装的失败尝试及修正后结果保留在 tester JSON 的 `final_document_validation` 中。reviewer 确认无剩余实质问题，并审查了条件式阶段收口措辞；主 Agent 核对上述原始记录，更新当前状态后再按贡献指南轻检。查阅的关键文档包括根 AGENTS、ENVIRONMENT、ADR-0002、P0_PLAN、PROJECT_SPEC、ARCHITECTURE 与 CONTRIBUTING；没有重跑已通过的安装、验签、工程构建或参考测试。
