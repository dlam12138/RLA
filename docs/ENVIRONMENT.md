# 环境与依赖决策

P0-ENV 已完成首轮工程验证，包括独立安装、导入和依赖锁重建。合成 CLI 与根测试的验收状态见 [P0 计划](P0_PLAN.md)。

## 范围与首个验收方向

首个验收版本读取明确指定的本地合成文献清单，输出 JSON 摘要或 Markdown 报告。文件访问限定于可信合成目录，报告交付到 stdout 或排他创建的新文件。后续加入的 Zotero 本机读取与附件副本导入沿用相同的 Python 环境。 [合成契约](CONTRACT.md) · [命令行接口](../API.md) · [Zotero 接入](ZOTERO_LOCAL.md)

## 已接受的工程验证目标

下表区分已接受的工程方向与实际执行状态；已验证项目仅限表中标明的首轮工程范围，不扩展为业务支持声明。

| 方面 | 已接受方向 | 状态与边界 |
| --- | --- | --- |
| 首验平台 | Windows x64 | 首个工程验证目标，不承诺其他平台，也不是兼容性测试结果。 |
| Python | CPython 3.14.x；首轮实测 3.14.10 | `.tools/cpython-3.14.10/python.exe` 已验证为 Windows x64 CPython 3.14.10；不由一次工程验证推断更宽兼容范围。 |
| 隔离环境 | 使用目标解释器创建标准 venv；通过同一环境解释器调用 python -m pip | `.venv-build` 身份与 pip 26.2.2 已核验。tester 已在 `.venv-check` 离线 hash 安装作者 wheel，并从 `.tools/test-cwd` 以 `-I` 导入，来源命中该 venv 的 `site-packages`。replacement run 另在新环境完成锁依赖重建。Windows 可直接调用 venv 解释器，不需要更改执行策略。 |
| 包布局 | `src/rla`、`pyproject.toml`、`setuptools.build_meta` 与本地 wheel | P0-ENV 占位 wheel 的独立安装及隔离重建已通过。两份历史 wheel 的 SHA-256 不同。当前 CLI 通过安装开发 wheel 启动。 |
| 首个报告运行时 | 标准库，测试使用 `unittest` | 合成 CLI 的包元数据声明空的运行时依赖。 |
| 构建依赖 | 构建前端与 setuptools 后端作为独立第三方构建依赖管理 | 5 个 CPython 3.14.10 Windows x64 wheel 已锁版本/哈希并与 PyPI JSON 文件记录核对；在 `.venv-build` 离线安装成功且 `pip check` 通过。此锁只覆盖当前构建环境，不锁业务运行时。 |
| 契约依赖 | 首验采用标准库 JSON 和显式校验 | 合成 v1 已审定。PyYAML、jsonschema 留待有具体需要时评估。 [ADR-0003](adr/0003-synthetic-audit-contract.md) |
| 开发与验收入口 | `python -m rla` | 用已装开发 wheel 的解释器执行。 [命令行接口](../API.md) |
| 外部工具与服务 | 离线核对依赖本机文件，Zotero 工作流依赖同机 Local API | CLI 运行依赖为标准库。Zotero 验收组合按 [P0 计划](P0_PLAN.md#zotero-本机接入与附件导入) 记录。 |

## 主要选项与取舍

| 主题 | 选择与理由 | 代价或未决点 |
| --- | --- | --- |
| 解释器版本 | 以 CPython 3.14.x 作为工程验证目标。官方版本状态页面在 2026-11-17 显示 3.14 与 3.15 处于 bugfix 阶段，3.13 处于 security 阶段；本轮安装并验证 3.14.10。3.13.9 是本机观察值，不作为推荐安全补丁或项目支持声明。 | 后续补丁更新须重查维护周期并实测；首轮身份验证不等于业务支持声明。官方来源：[Python 下载页](https://www.python.org/downloads/)；[Python 版本状态](https://devguide.python.org/versions/)。 |
| 环境管理 | 选择 Python 自带的 venv 和同一解释器的 python -m pip，减少首验环境额外工具要求。 | `.venv-build` 首轮已创建；venv 本身不锁定依赖版本或文件哈希。参见 [venv 文档](https://docs.python.org/3/library/venv.html)。 |
| 源码布局与构建 | 选择 src 布局、pyproject.toml 和 setuptools.build_meta，并以本地 wheel 验证打包产物。 | 合成 CLI 构建、安装和测试见 [贡献与验证](../CONTRIBUTING.md#工程环境与构建)。背景参见 [pyproject.toml 指南](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)、[src 与 flat 布局讨论](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/) 和 [setuptools 构建后端](https://setuptools.pypa.io/en/latest/build_meta.html)。 |
| 依赖可复现性 | 首个报告尽量不引入第三方运行时依赖；构建依赖使用精确版本与文件哈希。 | 当前构建锁有完整 wheelhouse 和 PyPI 文件摘要核验；未来更新锁需重新解析并核验直接、传递依赖。该锁不承诺字节级相同构建。参见 [pip 可重复安装指南](https://pip.pypa.io/en/stable/topics/repeatable-installs/)。 |
| 其他构建工具 | 当前不要求 uv 等额外工具；后续可在有实际约束时比较。 | 这不是对其他工具能力的评测，也不禁止未来 ADR 重新决定。 |

## 本机只读观察

tester 于 2026-11-17 执行了独立的只读环境核对；记录包含执行参数、经路径脱敏的输出和限制，见 [P0-ENV 验证记录](audits/2026-11-17-p0-env-verification.json)。其中脱敏路径 token 是展示占位符，需按当前账户实际展开；记录中的 display 命令不可直接复制运行。

- PATH 命令发现中的默认 python 指向 D:\anaconda\python.exe：CPython 3.13.9，64 位；身份探针成功，pip 版本为 25.3。
- 另一个独立解释器路径为 %LOCALAPPDATA%\Programs\Python\Python313\python.exe：CPython 3.13.3，64 位；身份探针成功，pip 版本为 26.0.1。它与默认解释器是不同安装，不能混写。
- 两个解释器均可导入 json、argparse、pathlib、tomllib、unittest、venv 和 ensurepip。这只描述现有环境，不构成根项目依赖。
- 只检查了直接 PATH 候选；CPython 3.14 和 3.15 未发现且未测试。py 启动器已发现但未运行；python3 和 uv 未发现。核对没有递归搜索安装目录、执行 WindowsApps 别名、服务或业务插件。
- Python 3.13.9、3.13.3 与可用的全局 pip 都不是项目支持范围或已锁定依赖。
- tester 两次核对参考树 37 个基线文件的集合、大小和 SHA-256，均未发现变化；详情见验证记录。此结果不代表业务实现或环境构建通过。

本轮目标环境安装、签名材料、依赖重建及 wheel 证据另见 [P0-ENV 工程执行报告](audits/2026-11-17-p0-env-execution.md)。历史 3.13 PATH 观察仍只是机器快照，不是 RLA 支持范围。

## 安全的只读身份检查

以下命令只列出 Python 命令位置、检查显式可执行文件并读取解释器/标准库身份；不执行 WindowsApps 别名，不调用 py 或 uv，不创建 venv，不安装或下载，不读取应用配置或文献资料。脚本逐个实际导入指定标准库模块；任一导入失败会返回非零状态。若使用其他机器，应先从命令发现结果中明确选择一个真实存在的 python.exe，再设置变量。

~~~powershell
Set-Location E:\RLA
Get-Command python -All | Select-Object Name, CommandType, Source

$rlaProbePython = 'E:\RLA\.tools\cpython-3.14.10\python.exe'
if ($rlaProbePython -match '(?i)\\WindowsApps\\') { throw '不得使用 WindowsApps Python 别名' }
if (-not (Test-Path -LiteralPath $rlaProbePython -PathType Leaf)) { throw '请先选择一个已确认存在的 python.exe' }
@'
import importlib
import json
import struct
import sys

names = ("json", "argparse", "pathlib", "tomllib", "unittest", "venv", "ensurepip")
modules = {}
failed = []
for name in names:
    try:
        importlib.import_module(name)
        modules[name] = {"imported": True}
    except Exception as exc:
        modules[name] = {"imported": False, "error": f"{type(exc).__name__}: {exc}"}
        failed.append(name)

print(json.dumps({
    "executable": sys.executable,
    "implementation": sys.implementation.name,
    "version": sys.version,
    "bits": struct.calcsize("P") * 8,
    "modules": modules,
}, indent=2, sort_keys=True))
if failed:
    print("Module imports failed: " + ", ".join(failed), file=sys.stderr)
    raise SystemExit(1)
'@ | & $rlaProbePython -I -B -
if ($LASTEXITCODE -ne 0) { throw "Python identity/import probe failed with exit code $LASTEXITCODE" }
& $rlaProbePython -I -B -m pip --version
if ($LASTEXITCODE -ne 0) { throw "pip version probe failed with exit code $LASTEXITCODE" }
~~~

此示例路径来自本机记录；在另一台机器或路径变化后，必须替换为本次已核实的显式路径。身份检查不验证包安装、环境隔离、依赖解析或 RLA 兼容性。

<a id="target-environment-execution-preparation"></a>
## P0-ENV 工程执行证据（2026-11-17）

本轮按已批准范围安装目标解释器、创建 `.venv-build`、锁定并离线安装构建依赖、构建最小工程 wheel；tester 后续独立验收通过。工程验收、本轮文档交付检查和 reviewer 最终复核均已通过。完整逐命令记录见 [P0-ENV 工程执行报告](audits/2026-11-17-p0-env-execution.md) 和 `.tools/logs/`。这不是业务实现或发布验收。

| 项目 | 当前结果 | 限制 |
| --- | --- | --- |
| CPython 安装器 | `.tools/cpython-3.14.10/python.exe` 为 CPython 3.14.10 x64；安装器实测 SHA-256 与 Python 发布页值一致。安装日志记录用户级目标路径、未改 PATH/文件关联/快捷方式、未包含 launcher，exit 0。 | 安装器为传统安装方式，不能据参数宣称仅写入目标目录或完全没有用户级安装登记/共享组件影响；未提权、未重启。 |
| 安装器签名 | Sigstore 4.5.1 使用从已锁定 wheel 的 production `trusted_root.json` 和 `signing_config.v0.2.json` 生成的 ClientTrustConfig；显式顶层 `--trust-config` 与 `--offline` 验证身份 `hugo@python.org` / `https://github.com/login/oauth` 返回 `OK`、exit 0。 | 离线验签不更新撤销信息，也不提供联网状态的新鲜度判断。早先默认 TUF 路径观察到用户 profile 缓存副作用，详见下方；本轮未清理。 |
| `.venv-build` | CPython 3.14.10 x64；pip 26.2.2；八个标准库模块实际导入成功。 | 仅验证解释器和环境身份，不表示业务兼容或报告可运行。 |
| 构建依赖 | `build==1.6.1`、`setuptools==84.2.1`、`colorama==0.4.6`、`packaging==26.3`、`pyproject-hooks==1.3.3`；5 个 wheel 的大小和 SHA-256 均匹配精确 PyPI JSON 文件记录。tester replacement run 从锁重建新环境并通过 `pip check`。 | 锁仅覆盖 Windows x64 / CPython 3.14.10 的本地构建环境。它不锁业务运行时，也不保证 wheel 字节级可复现。 |
| 离线依赖安装与一致性 | 仅用 `.tools/wheelhouse/build` 和 `--no-index --require-hashes` 安装，exit 0；`pip check` 输出 `No broken requirements found.`，exit 0。 | 这不是业务测试。 |
| 作者工程 wheel | `dist/rla-0.0.0.dev0-py3-none-any.whl`，1,333 bytes，SHA-256 `e669670102ceb4e32c5723bd0ded2366ac24fce8b8b50bdd799226e8363486eb`；ZIP CRC、RECORD 哈希/大小通过；仅含 `rla/__init__.py` 和元数据，无运行时依赖。 | tester 已在 `.venv-check` 离线 hash 安装，并从 `.tools/test-cwd` 以 `-I` 导入，命中 `site-packages`；依赖和 entry point 为空。未发布。 |
| replacement F2 独立重建 wheel | 2026-11-17 05:44:07.3451511–05:44:16.4388377 UTC 的四条命令均 exit 0：新 venv、`--no-index` hash 锁安装、`pip check`、隔离两文件工程 wheel 构建；重建内容检查通过。Wheel 为 1,333 bytes，SHA-256 `5a11ec0b2b93150587bd917bc191f7161ae72a1f5df1dad2158dbc40f7023a45`。 | 与作者 wheel SHA-256 不同，字节一致为 False；通过的是锁重建、隔离安装与结构验收，不是字节级可复现构建。 |

首次尝试中，`pip download` 参数顺序错误，pip 报 `no such option: --index-url`、exit 2，未开始下载；更正位置后下载成功。首次 wheel 元数据脚本把 setuptools wheel 内部多份 vendored `METADATA` 当作歧义，exit 1 且未写锁文件；脚本改为匹配 wheel 文件名中的 Name/Version 后，5 个文件的 PyPI 哈希核验和锁文件生成 exit 0。离线 wheel 构建 exit 0，stderr 仅报告当前进程同时设置 `NO_COLOR` 与 `FORCE_COLOR` 的颜色提示。

### Sigstore 用户 profile 缓存偏差

先前一次验签记录中的 `no_user_profile_cache: true` 不成立。主 Agent 观察到 `%USERPROFILE%\AppData\Local\sigstore\sigstore-python\Cache\tuf` 下有 `trusted_root.json`（6,787 bytes）和 `signing_config.v0.2.json`（1,034 bytes），mtime 约为 `2026-11-17T04:58:24Z`。运行前没有基线，不能断言文件由该运行创建，也不能证明此前已存在。主 Agent 后续报告两文件集合、大小和 mtime 未变化；本轮未独立复查，未删除或清理任何 profile 文件。后续验签改用显式 ClientTrustConfig，避免默认 production TUF 缓存路径。本次执行不能描述为全局零写入。

## 尚未运行与后续验收

Windows x64 的离线核对与根项目验收沿用 P0 工程环境。Zotero 的本机接口和附件导入按实际测试组合记录。其他解释器、平台、插件集成、应用写入和部署仍待单独验证。 [根测试命令](../CONTRIBUTING.md#根项目合成测试) · [后续阶段门禁](P0_PLAN.md#后续阶段门禁)
