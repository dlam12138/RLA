# P1 Windows 原生 Obsidian 0.2.0 桥接验收

2026-11-27 在 Windows 11 x64 桌面会话中，由 Obsidian 1.8.10 启动器加载隔离的 1.15.1 应用包，使用插件 0.2.0 和 CPython 3.14.10 上安装的 RLA dev22 wheel。以新建专用 profile 和合成 Vault 启动，预检 **9/9**，实际界面 **57/57**，运行入口退出 `0`。操作系统监听记录确认 Obsidian 调试端口绑定 IPv4 回环。RLA 服务报告使用 `127.0.0.1`，监听进程独立。合成 Vault 中仅启用 RLA Workbench，Sync 关闭。 [预检](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/preflight.json) · [环境和逐项结果](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/app/workbench.json) · [启动记录](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/launch.json)

| 场景 | 实测结果 |
| --- | --- |
| 插件加载与入口 | 核对窗口对应的 Vault 和双标记，再在该窗口信任已暂存的唯一插件。24 篇论文、分类、Paper 和任务中心均可浏览。 |
| 自动审计界面 | 新建单篇论文自动审计后预览冻结计划，核对执行器 `synthetic-stdio-v1`、排他产物策略、尝试、输入和计划摘要。界面分别确认批准与启动，显示结果路径和租约。 |
| 命令与结果 | 拦截隔离渲染器的剪贴板调用，恢复原接口。复制按钮传入的命令与界面显示一致。用安装的 dev22 执行命令，`drive-once` 退出 `0`。11 字段回执、任务绑定及实读产物 SHA-256 一致，刷新后界面显示成功。 |
| 对账与退出 | 12 份手写笔记和 30 份附件的 SHA-256 前后逐项一致，生成发布区未变。测试进程及应用和服务的监听均已关闭。164 份测试文件的扫描未发现本次服务令牌。 |

[命令账本](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/drive-once-command-ledger.json) · [计划截图](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/app/automatic-plan-preview.png) · [完成截图](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/app/automatic-task-success.png) · [关闭证据](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/shutdown.json) · [令牌扫描](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/credential-scan.json)

初次启动未登记新 Vault，后续运行还发现信任界面前置顺序、插件启用清单及测试入口绑定问题。维护了新 profile 的最小 Vault 登记和唯一插件清单，并修正本机验收脚本。一次中间运行的 61 项检查仅覆盖通用工作台场景，其中的退出证据还捕获了端口释放延迟。上表结论来自新的完整桥接运行。 [中间运行](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105140-enabled-a7b37e92/evidence/app/workbench.json) · [本机验收脚本修订](../../.tools/p1-win-direct-020-20261127-0436d0ee/run-20261127T105508-e2e-e1b71770/evidence/harness-local-fix.json)

本轮覆盖专用合成 Vault 和内置执行器的一次原生界面成功路径。正式个人 Vault、实际同步、第三方 ACP 与工作台联调和原生界面中的取消重试仍各按目标验收。 [桥接后端验收](2026-11-26-p1-workbench-bridge.md) · [早期 Windows 桌面基线](2026-11-23-p1-workbench.md#windows-原生桌面补验2026-11-24)
