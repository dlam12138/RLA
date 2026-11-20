# ADR-0002：本地离线核对报告的工程环境

- 状态：Accepted
- 日期：2026-11-17
- 决策范围：首个本地只读核对报告的工程验证目标、包布局与依赖策略。下文保留 P0-ENV 的决策与执行记录；现行合成契约和 CLI 分别见 [ADR-0003](0003-synthetic-audit-contract.md) 和 [命令行接口](../../API.md)。

## 背景

用户已确认首个验收版本的方向为“本地只读核对报告”。验收目标是以明确指定的合成文献清单为输入，生成机器可读核对摘要和可审阅的 Markdown 报告。结果需指出身份不明、重复、缺字段、缺附件和未知项，区分错误与部分结果。输入以只读方式打开，输出使用 stdout 或排他创建的新文件。P0-ENV 当时交付工程骨架，并保留了独立安装验证。

本机只读观察记录于 [P0-ENV 验证记录](../audits/2026-11-17-p0-env-verification.json)：现有 PATH 候选包括 CPython 3.13.9 x64 和 3.13.3 x64；3.14 未在候选中发现或测试。现有 3.13 解释器和全局 pip 不构成项目支持范围。

## 决定

1. 首个工程验证平台定为 Windows x64，Python 工程验证目标定为 CPython 3.14.x。实施时重新查询维护状态和具体补丁版本，并实际核验。CPython 3.14.10 的环境身份现已有记录，但这不代表 RLA 业务兼容性通过；在业务兼容验证完成前不宣称项目支持 CPython 3.14。
2. 环境策略采用所选解释器自带的标准 venv，并通过同一环境解释器的 python -m pip 操作。当前不要求 uv 或 HTTP 服务、插件、数据库、自动更新。
3. 包结构采用 src/rla 和 pyproject.toml，构建后端采用 setuptools.build_meta，首个工程交付目标为本地 wheel。最小工程骨架已建立并构建开发 wheel；src 布局须在安装项目后使用，不得假定裸源码目录可直接启动。
4. 首个合成报告尽量不依赖第三方运行时包，并使用标准库 unittest。PyYAML 和 jsonschema 延后到 P0-CONTRACT 审查，当前根项目不采纳它们。
5. 构建前端及 setuptools 构建后端属于第三方构建依赖。首轮 Windows x64 / CPython 3.14.10 环境已用精确版本和哈希锁定完整 wheelhouse；这不把项目称为零第三方依赖，也不证明所有平台或业务运行时都可复现。
6. CLI 是首验的工程入口，日常交互方式待决。P0-ENV 选择开发分发名 `rla`，参数和退出码在 P0-READ 中定义。 [命令行接口](../../API.md)

该决定的 Accepted 范围仅为上述工程目标和依赖策略。执行证据表明目标解释器、`.venv-build`、构建依赖和最小 wheel 已建立；这不表示 CLI、报告、业务契约或业务测试已创建或执行成功。详见下方本轮工程执行记录。

## 考虑过的替代方案

- 将 CPython 3.13.9 作为项目目标：未采用。它只是本机 Anaconda 环境观察值；官方版本状态资料显示 3.13 处于 security 阶段，而 3.14 与 3.15 处于 bugfix 阶段（核对日期：2026-11-17）。本机 3.13.9/3.13.3 的存在不是充分选型理由；3.14 仍须在实施时重查并实测。
- 选择 CPython 3.15 作为首个目标：未采用，但不是因其不兼容或不安全。两者均处于 bugfix 阶段；首个工程目标倾向于已发布较久的 3.14 分支，以减少同时引入更新 minor 分支变量的风险。RLA 尚未在 3.14 或 3.15 上做兼容性实测，后续可扩充验证矩阵。
- 要求额外环境工具：当前未采用。标准 venv 与 python -m pip 可满足首个工程目标而不增加工具前置；若之后出现具体需求，再单独评估。
- 直接交付源码并使用 flat-layout、不构建 wheel：未采用。它可以省去 wheel 构建步骤，但不能验收安装后的交付物；从仓库根目录导入源码也更容易产生安装环境之外的假阳性。选择 wheel 与 src 布局意味着须先安装项目再运行其包。
- 将 YAML 与 JSON Schema 依赖纳入首个报告：延后。首个验收目标可先用显式合成清单与标准库实现；领域模型和契约还未在 P0-CONTRACT 决定。

本次比较是该 ADR 的设计取舍，不声称这些备选方案此前经过正式会议或实施验证。

## 后果与限制

- P0-ENV 须保持“工程目标已接受”“工程执行与独立工程验收已通过”“本轮文档交付与 reviewer 最终复核已通过”三个状态分开；业务兼容性仍未验证。
- 首轮目标 CPython 3.14.10 的环境身份已验证；更新补丁、扩大兼容矩阵或改变安装范围时，仍需重新核实并实测。
- 首轮第三方构建依赖已有精确版本、哈希与 wheelhouse；锁文件重建成功不等于未来版本更新或字节级 wheel 可复现。
- 未来本地报告只处理明确指定的合成输入；原文、SI、用户笔记和真实配置不属于首验读取范围。
- 文件输出必须明确新路径且不得静默覆盖；具体命令行接口与字段语义仍由后续契约决策确定。
- 真实 Zotero/Obsidian 访问、外部服务、插件、数据库、写入和部署不属于本 ADR 授权。

## 首轮工程执行记录（2026-11-17）

- CPython 3.14.10 x64 安装器与 `.sigstore` bundle 已下载；安装器发布 SHA-256 匹配。Sigstore 4.5.1 使用显式 ClientTrustConfig 和 `--offline` 验证预期身份，返回 `OK`。离线验证不更新撤销信息。
- 早先验签暴露了用户 profile TUF 缓存观察偏差：两份缓存文件的运行前状态无基线，不能断言由该次运行创建。后续显式配置验签绕开默认 TUF 路径；不清理、不回写历史记录。详细大小、mtime 和观察限制见 [执行报告](../audits/2026-11-17-p0-env-execution.md)。
- `.venv-build` 使用 CPython 3.14.10 / pip 26.2.2。5 个构建 wheel 通过 PyPI 精确文件 SHA-256 核对，hash 锁离线安装 exit 0，`pip check` exit 0；最小 `rla-0.0.0.dev0` wheel 构建及静态内容检查通过。
- tester 在 `.venv-check` 离线 hash 安装作者 wheel，并从 `.tools/test-cwd` 以 `-I` 导入，确认导入命中 `site-packages`、运行时依赖/entry point 为空且 Python 版本约束语义正确。replacement run 新建 venv、hash 安装锁定依赖、运行 `pip check` 并构建隔离两文件工程 wheel，四条命令均 exit 0，内容检查通过。
- 作者与重建 wheel 均为 1,333 bytes，但 SHA-256 分别为 `e669670102ceb4e32c5723bd0ded2366ac24fce8b8b50bdd799226e8363486eb` 与 `5a11ec0b2b93150587bd917bc191f7161ae72a1f5df1dad2158dbc40f7023a45`；主 Agent 比较确认五个 ZIP 成员内容相同、时间戳不同，整体字节一致为 False，不宣称字节级可复现。
- tester JSON 顶层保留 `completed_with_recovered_harness_failure`，`replacement_run.status=passed`；初次失败记录不回写或删除。工程验收、文档交付检查和 reviewer 最终复核均已通过。以上均不验证业务行为、真实资料访问或产品兼容范围。

## 依据

- 用户确认的“本地只读核对报告”首个验收方向和本轮限定范围。
- [P0-ENV 验证记录](../audits/2026-11-17-p0-env-verification.json)，只读环境快照与未验证边界。
- [P0-ENV tester 独立验收记录](../audits/2026-11-17-p0-env-execution-tester.json)，包含保留的初次失败与通过的 replacement run。
- [Python 下载页](https://www.python.org/downloads/) 与 [Python 版本状态](https://devguide.python.org/versions/)，状态核对日期为 2026-11-17。
- [venv 文档](https://docs.python.org/3/library/venv.html)、[pyproject.toml 指南](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)、[src 布局讨论](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)、[pip 可重复安装指南](https://pip.pypa.io/en/stable/topics/repeatable-installs/) 与 [setuptools 构建后端文档](https://setuptools.pypa.io/en/latest/build_meta.html)。

## 后续未决定事项

本节只列尚待后续决策的事项，不代表首轮工程环境、依赖锁和 wheel 仍未建立。

- 后续 CPython 补丁更新及业务兼容矩阵。
- 构建锁更新、依赖来源维护和跨环境可复现程度。
- 首验之后的 CLI 用户体验、包发布版本和日常交互方式。
- 合成 v1 之外的数据契约，包括真实来源身份、附件和错误语义。 [ADR-0003](0003-synthetic-audit-contract.md)
- 除 Windows x64 首个工程验证目标之外的平台支持范围。
