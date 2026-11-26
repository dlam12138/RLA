# P3 自动双栏版面检测与多页提取扩展验收

dev21 新增纯 Python 标准库几何版面分类模块 `src/rla/_paper_layout.py`（规则版本 `rla-p3-auto-layout-v1`），并在独立 PDF/OCR 工程脚本 `scripts/verify_p3_pdf_ocr.py` 增加显式 `--auto-layout` 与可选闭区间 `--page-range FIRST[-LAST]`。几何模块在 `0..10000` 整数基点格上独立判定单栏、双栏（含自动中缝定位、页眉/页脚边带与顶部/底部通栏）、三栏/短表格/重叠/正文中通栏/阅读顺序歧义与无文字页（`empty_text/no_text`），对复杂页严格 fail-closed 保留逐页缺口；第三方 PDF/OCR 依赖继续完全隔离在既有独立工具 venv 中，`pyproject.toml` 维持 `dependencies = []`，既有 P3 核心模块（`_paper_text.py`、`_paper_text_cli.py`、`_strict_json.py`）与旧默认/`--layout` 输出字节均保持不变。 [P3 用法与契约](../PAPER_TEXT.md) · [命令接口](../../API.md#p3-文献页文本与译文) · [ADR-0019](../adr/0019-offline-auto-paper-layout.md)

## 实现、多轮独立审查与根因修复

本轮从 `4f5eb8d`（`0.0.0.dev20`）开始。planner 先在独立工具 venv 上复跑已存档 10 页公开 PDF 的两种旧模式并实测第 8–10 页正文连续栏间空白（1.80%–1.97% 页宽），在 CPython 3.14.10 上两次独立核算 A–D 四组合成夹具共 8 项冻结字节真值（`auto_layout` 193 / 349 / 625 / 490 字节与 `rla-paper-pages-v1` 桥接 248 / 268 / 357 / 407 字节）。本轮全部为本地规则与已存档样本核对，未调用 researcher。 [规划](lody://session/e244d72b-b985-4fe9-9c5e-3f4a2eabb28e?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [实现](lody://session/e7090d16-d931-47c6-8c06-039d745add7c?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立审查](lody://session/f94196a7-b965-47b8-aac6-b5ce42c6d8f1?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2) · [独立验收](lody://session/999c3a3c-92de-48b4-985c-9272fffc5f61?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

- **v1 → v2 审查修复**：首轮独立 reviewer 发现旧 `--layout` 分支与新 `--auto-layout` 分支的文本检查函数互换（影响 NUL/不可编码文本的错误码），且 8 项冻结字节测试未走生产桥接与渲染路径。coder 恢复两侧检查函数、补充 NUL 与非法代理字符回归，并将 8 项字节真值测试改为调用生产几何组装、worker 协议、父进程映射与 P3 渲染路径；v2 获 reviewer 静态 **Approve**。
- **v2 独立验收拦截与 v3 修复**：首轮独立 tester 跑通全量根套件、公开 10 页论文、合成 PDF、`paper-text` 端到端与 dev12–dev20 跨版，但拦截到真实关闭 stdout 管道时子进程退出码为 `120`（CPython 解释器退出阶段二次刷新 `sys.stdout.buffer` 残留字节覆盖了退出码 `4`）。coder 参照 `src/rla/_cli.py` 改为优先经 `buffer.raw` 循环写入，失败后清除 `sys.stdout` 阻断退出刷新，并将 `--help` 纳入同一路径，新增覆盖 `--help` 与临时合成 PDF 的真实子进程断管回归。独立 reviewer 对冻结的 v3 17 文件候选给出 **Approve**。 [v3 候选摘要](../../.tools/p3-layout-dev21/candidate-v3-sha256.json)

## 离线构建与根套件

独立 tester 于 2026-11-26 基于 v3 冻结清单直接从 `E:\RLA` 执行 `.tools/cpython-3.14.10/python.exe -I -B scripts/verify_p0_test.py`，退出 `0`（根套件用时 446.89 秒）。安装后的根套件发现并运行 **1,062 项**：**1,047 项通过、15 项跳过、0 项失败、0 项错误**（含既有合成回环 HTTP 测试及新增 2 项真实子进程断管回归）。15 项跳过均为符号链接相关用例，逐项原文原因核对为：11 项记录 `WinError 1314` 权限不足，其余 4 项分别记录 `symbolic links unavailable`（2 项）、`directory symbolic links are not available`（1 项）和 `symbolic links are not available`（1 项）。 [构建摘要](../../.tools/verify-p0-test-20261126T140940Z-9b35f325886c/summary.json) · [命令账本](../../.tools/verify-p0-test-20261126T140940Z-9b35f325886c/logs/commands.jsonl) · [v3 总验收摘要](../../.tools/p3-layout-dev21/tester-v3/summary.json)

最终 dev21 wheel 为 **274,109 字节**，SHA-256 为 `26b51f91013f96ce6e374b440fe60bddb55e4385556aa50e323cc7268717430a`，`dependencies = []` 且 `Requires-Dist` 为空。`direct_url.json` 哈希以及源码、构建快照、wheel 与已安装 `site-packages` 中的 **39 个 Python 模块**均逐字节核对一致（且与 v2 wheel 的 39 个模块逐字节一致）。主会话已独立重算 wheel 字节数与 SHA-256。 [本机 wheel](../../.tools/verify-p0-test-20261126T140940Z-9b35f325886c/dist/rla-0.0.0.dev21-py3-none-any.whl)

## 独立 PDF/OCR 实测、P3 交接与九版跨版验收

独立工具环境：`.tools/p3-pdf-toolchain-20261125T014621Z-f6cd05e0/venv/Scripts/python.exe`（CPython 3.14.10、pypdfium2 5.15.2、PDFium 159.0.8149.0、tesserocr 2.13.0、Tesseract 5.5.4、Pillow 13.0.0，未安装 `rla`）。

| 验收维度 | 实测结果 |
| --- | --- |
| 公开 10 页 PDF 旧模式与自动模式 | 公开 PDF（2,903,967 B，`89fbc82f…5508`）前后摘要不变。旧默认模式退出 `1`、stdout **794 B**（`85e14c60…f3be9`）；旧显式 `--layout` 退出 `1`、stdout **18,678 B**（`27ca26ae…a0eba`），均与存档逐字节一致。新 `--auto-layout` 全页退出 `1`、stdout **18,603 B**（`37b01a29…`，两次复跑逐字节一致）：第 1–7 页保留 `mixed_text_image` 缺口，第 8–10 页自动判定为双栏并提取成功。`--auto-layout --page-range 8-10` 退出 `0`、stdout **18,239 B**（`755f7ecc…`，两次复跑一致，区域文本与顺序与全页模式一致）；`--page-range 9` 退出 `0`、**7,752 B**（`b10b0960…`）。 |
| 历史锚点与独立栏序核验 | 历史冻结的 46 个字面锚点在旧显式模式与新自动模式下均为 **40/46** 严格匹配（6 处字面差异已记录于摘要，含冻结锚点漏抄可见逗号、控制符、页脚空格与 `Jónsson/Jonsson` 拼写差异，不反映栏序错误）。独立检查第 8 页右栏计算方法与 DFT 顺序、第 9 页左栏参考文献 4–26 先于右栏 27–49、第 10 页左栏作者贡献先于右栏通讯说明均通过。 |
| 合成 6 页 PDF 与真实断管退出码 `4` | 6 页合成 PDF（5,219 B，`dba8ae03…20e7`）覆盖单栏、通栏标题+双栏、两种不同栏距双栏、白页（`blank`）与纯图像扫描页（`no_text_layer`），实跑退出 `1`（2,282 B）；非法页段退出 `2`、页数不符退出 `3`。三种真实关闭 stdout 管道的 OS 子进程（`--help`、6 页合成 PDF、公开 PDF `8-10`）均以精确退出码 **`4`** 结束，stderr JSON 均记录 `"diagnostic": "output_error"`、`"exit_code": 4`、`"delivered": false`，无解释器刷新错误。（注：v3 首次运行合成生成器时因脚本路径替换遗漏曾将旧 `tester-run` 同名夹具重写为相同 SHA-256 字节，随后已修正并全部在 `tester-v3` 内独立生成复验，仓库源码零改动。） |
| P3 `paper-text` 端到端与九版跨版 | 用本次 v3 已安装 `run_python` 从仓库外目录执行 `paper-text plan → submit → verify` 共 **14 条命令、4 个场景**全部通过（覆盖公开论文全页 7 个 `failed`、范围 `8-10` 7 个 `missing` 与合成 PDF，`created → reused → matched`，原 PDF 摘要不变）。dev12–dev20 九份历史 wheel 跨版（322 条命令）及 dev20 `workbench drive-once` 12 项回环演练（17 条命令）复用 v2 实测通过证据（v3 未重跑，依据为 v3 与 v2 wheel 的 39 个 Python 模块逐字节一致）。 |
| 文档与基线检查 | 补齐本记录与实施计划后，主会话复跑贡献指南文档检查（66 份根 Markdown、1,288 个本地链接、339 个片段，零跳过）、`CLAUDE.md` 导入检查、只读参考树 37 项指纹核对及 `git diff --check` 均通过。 |

## 验收范围与改动文件

- 新增纯标准库模块 `src/rla/_paper_layout.py`；修改工程脚本 `scripts/verify_p3_pdf_ocr.py`。版本同步于 `pyproject.toml`、`src/rla/__init__.py` 和 `tests/test_audit.py`。
- 新增根测试 `tests/test_paper_layout.py`；修改 `tests/test_p3_pdf_layout.py`、`tests/test_paper_text.py`。
- 新增文档 `docs/adr/0019-offline-auto-paper-layout.md` 和本记录；修改 `API.md`、`ARCHITECTURE.md`、`CHANGELOG.md`、`CONTRIBUTING.md`、`README.md`、`docs/PAPER_TEXT.md`、`docs/adr/0012-offline-paper-text.md`、`docs/adr/README.md` 和 `docs/IMPLEMENTATION_PLAN.md`。

本轮仅验证 Windows x64、CPython 3.14.10 与上述锁定 PDFium/Tesseract 工具环境上的纯几何自动版面检测及公开 10 页论文（自动恢复 3/10 页，第 1–7 页保留图文混排缺口）和 6 页合成 PDF。保守几何判定不承诺兼容任意学术论文版面或复杂图文混排页；15 项符号链接跳过用例、更多复杂实样版面与跨语言 OCR、真实在线翻译服务/模型额度对照、真实 Zotero/Obsidian、托管 CI 及参考树离线契约测试均列为 `Not run`。 [P3 实施计划](../IMPLEMENTATION_PLAN.md#p3-按需翻译与结构提取)
