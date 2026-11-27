# dev22 P2 离线分类候选评估验收

本轮从 `554aca48783eaa6f8b94c887f124eddbbfc7716a`（dev21）及暂停时保留的六个工程文件继续。dev22 新增 `intake category-eval report|verify`。命令用显式规则表与独立合成标注集生成分类候选和整数基点评估，重建完整报告后逐字节核验候选。结果固定要求人工复核，`auto_write_authorized=false`。 [输入、输出和演练](../INTAKE_CATEGORY_EVAL.md) · [ADR-0020](../adr/0020-offline-intake-category-evaluation.md)

## 规划与留出集

原规划冻结了固定权重、门禁及 A、B、C 组字节真值。恢复时 planner 用本机 CPython 3.14.10 复算了规则表、三份标注集、报告和回执、C 组样本投影及旧 P2 候选，总计 12 项字节数与 SHA-256 均一致。对 11 个样本各替换四种金标，44 次候选投影保持原字节。此处为源码层证据。 [原规划](lody://session/d1ade2d1-dd7c-4637-aa7d-9ed97358cd39?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [恢复核对](lody://session/989cc803-c2d0-4b4d-92cc-01c9ee0b2b39?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

独立 tester 在 2026-11-27 01:11:31 UTC 冻结规则与门禁，在 01:12:24 UTC 冻结另行人工标注的 17 条样本。两个冻结步骤均未执行预测。规则表 1,603 B，SHA-256 为 `622fdeb2f4d6613477af221119ad44031410c1e46c8fba565f9ad325a2be3d71`。标注集 4,497 B，SHA-256 为 `e9bece42ef1a4aec47a5ce07a562da7ffd5bca9461de77db804312e17ba0429e`。Git 在该夹具目录对 JSON 使用 LF，以保留绑定原始字节。 [规则](../../tests/fixtures/category_eval/rules.json) · [留出集](../../tests/fixtures/category_eval/holdout.json) · [本机准备账本](../../.tools/category-eval-dev22-independent-20261127/preparation-ledger.jsonl)

## 文件身份与交付

恢复后补齐了入口对预检、实际打开句柄与读后路径的身份比较。规则和标注集替换按角色拒绝，选定角色绑定同一物理文件时返回 `usage_error`。候选使用传回实际句柄身份的有界读取，复核同一文件的大小和身份。CLI 回归覆盖候选换成另一普通文件后换回、真实 stdout 断管、字节篡改和书目原文哨兵。 [实现与定向验证](lody://session/5ebf4faf-9a63-4523-b788-0d55f402e12c?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

主会话第一次冻结时，coder 仍在更新一份 CLI 测试。tester 与 reviewer 在预检中发现摘要变化，并拦截 v1。coder 明确完成修改后，主会话重新核对并冻结 21 个文件。v2 清单 SHA-256 为 `14bbeba261ce942275e7115e40b378d8453716c7e6bab68e6939bd30c67e1c4e`。 [v2 候选清单](../../.tools/p2-category-eval-dev22-94181388/candidate-v2-sha256.json)

独立 reviewer 核对 v2 文件在审查前后均与清单一致，批准代码、测试、夹具和接口文档。审查包括打分与金标隔离、文件身份、候选字节核验和既有命令路径。两个新增定向套件共 27 项通过。 [独立审查](lody://session/86d61643-c19d-437f-bbca-a17d462f86ed?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

## 本机 wheel 与手册

主会话复算官方离线入口本次生成的 wheel 为 282,276 B，SHA-256 为 `d688bc3a77537259c1f174839de579f569e80e325a379acf31745e2bb8b05057`，并逐个复核 21 项 v2 文件指纹。使用该 wheel 的安装解释器，从仓库外原样执行 PowerShell 7.6.4 手册代码块。两组 `report → verify` 分别退出 `0` 和 `1`，回执摘要与报告原始字节匹配，排他保存拒绝重复写入且原候选摘要保持一致。 [本机 wheel](../../.tools/verify-p0-test-20261127T012424Z-e660f9afdaa3/dist/rla-0.0.0.dev22-py3-none-any.whl) · [手册实跑日志](../../.tools/p2-category-eval-dev22-94181388/main-manual-v2.log)

主会话逐字节比较仓库源码、构建快照、wheel 与安装目录中的 41 个运行时模块。wheel 版本为 `0.0.0.dev22`，`dependencies = []`，包元数据无 `Requires-Dist`，安装记录 `direct_url.json` 绑定同一 wheel 摘要。 [构建命令账本](../../.tools/verify-p0-test-20261127T012424Z-e660f9afdaa3/logs/commands.jsonl)

独立 tester 从项目根运行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，官方离线入口退出 `0`。安装后的全量根套件运行 1,089 项，1,074 项通过、15 项因本机 Windows 符号链接环境跳过、零失败。跳过项中 11 项明确报告 `WinError 1314`，其余 4 项报告符号链接不可用。本次新增的 27 项均通过。 [构建摘要](../../.tools/verify-p0-test-20261127T012424Z-e660f9afdaa3/summary.json) · [根套件原始结果](../../.tools/verify-p0-test-20261127T012424Z-e660f9afdaa3/logs/unittest.stderr.txt)

独立 tester 也提取并执行了 PowerShell 7.6.4 手册原样代码块，退出 `0`，stderr 为空。主会话与 tester 各自保留本机执行证据。 [独立手册实测](../../.tools/category-eval-dev22-independent-20261127/formal-v2/powershell-manual-summary.json)

## 安装后黑盒和独立留出

独立 tester 从专用工作目录以 `-I -B` 执行已安装的 v2 wheel，并核对从该 venv 的 `site-packages` 导入，7 组检查、12 条命令通过。A、B、C 组按冻结摘要核对输入、报告与匹配回执。对留出报告篡改一个字节返回 `candidate_mismatch/3`，真实关闭 stdout 管道返回精确的 `output_error/4`。黑盒前两次因验收驱动的 A 组规则绑定和 C 组固定摘要抄录错误而停止。tester 修正验收驱动后使用同一 v2 wheel 通过，候选文件未改动。 [黑盒摘要](../../.tools/category-eval-dev22-independent-20261127/formal-v2/installed-blackbox-20261127T094654-d0af309f/summary.json) · [原始命令账本](../../.tools/category-eval-dev22-independent-20261127/formal-v2/installed-blackbox-20261127T094654-d0af309f/command-ledger.jsonl)

独立留出集得到 `ready`，17/17 样本集合精确匹配，TP/FP/FN 为 16/0/0，精确率、召回率和 F1 均为 10,000 基点。3 条弃权、2 条重叠复核，分别为 1,764、1,176 基点。报告 8,015 B，回执 324 B，均固定要求人工复核。指标仅反映这组人工构造样本。 [留出结果及回执摘要](../../.tools/category-eval-dev22-independent-20261127/formal-v2/installed-blackbox-20261127T094654-d0af309f/summary.json)

## 历史兼容回归

主会话执行 tester 冻结的本地兼容驱动，使用已核 SHA-256 的 dev12–dev21 历史 wheel 和本次 dev22 安装包，8 组共 408 条子命令，驱动退出 `0`。场景覆盖历史检查点字节矩阵、工作台旧列与未来版本 WAL、触发与有限窗口回执、两种状态指纹、工作流观测、多代保留及跨存储恢复就绪。对确定性产物比较原始字节。 [跨版摘要](../../.tools/category-eval-dev22-independent-20261127/cross-version/cross-version-20261127T094138-181d7b58/cross-version-summary.json)

另用已安装 dev22 原样执行 dev20 桥接黑盒，12 项检查、17 条子命令通过。覆盖固定计划和产物向量、隔离回环服务的自动与人工结果、取消、过期、真实断管以及重启后恢复就绪核对。两个合成回环服务均已停止。 [桥接回归摘要](../../.tools/p2-category-eval-dev22-94181388/dev20-drive-once/blackbox-20261127T094533-de3b30e0/blackbox-summary.json)

独立 tester 在原隔离 PDF 工具环境复跑 dev21 的 6 页合成 PDF 自动版面入口。退出 `1`，stdout 2,282 B 的摘要与 dev21 一致。stderr 的结构化报告显示四页成功、一页空白和一页按预期保留缺口。当前源码、dev21 wheel、dev21 安装和 dev22 安装的版面模块逐字节相等。 [P3 合成复验](../../.tools/category-eval-dev22-independent-20261127/formal-v2/p3-dev21-synthetic-summary.json)

## 交付文件和适用范围

- 新增 `src/rla/_intake_category_eval.py` 与 `src/rla/_intake_category_eval_cli.py`，在 `src/rla/_intake_cli.py` 注册惰性导入入口。版本同步到 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 新增 `tests/test_intake_category_eval.py`、`tests/test_intake_category_eval_cli.py` 及 `tests/fixtures/category_eval/` 下的规则、留出集和 Git 行尾属性。
- 新增 `docs/INTAKE_CATEGORY_EVAL.md`、`docs/adr/0020-offline-intake-category-evaluation.md` 和本记录。同步 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/INTAKE.md`、`docs/IMPLEMENTATION_PLAN.md`、`docs/adr/0011-recoverable-intake.md` 和 `docs/adr/README.md`。

本轮只在 Windows x64 和 CPython 3.14.10 上执行本机合成验收。真实 Zotero 或 Obsidian 数据、托管 CI、正式发布、其他平台和参考树离线契约测试均列为 Not run。分类规则效果限于选定合成样本，真实来源的样本代表性和人工标注一致性须另行验证。

主会话运行贡献指南中的全根 Markdown 链接与片段、`CLAUDE.md` 导入、37 项参考树指纹及 `git diff --check`，检查通过。 [文档与基线验证入口](../../CONTRIBUTING.md#文档验证) · [独立 tester](lody://session/c7ab5afd-9567-4d92-9dbf-92927c3746f7?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)
