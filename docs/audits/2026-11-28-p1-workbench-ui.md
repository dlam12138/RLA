# P1 Obsidian 工作台界面验收

在 Windows x64 的独立 Obsidian 1.15.1 配置中验收插件 `0.2.0`。每次启动由已安装的 RLA dev22 wheel 新建含 24 篇合成论文的工作区。仅启用 RLA Workbench，Sync 关闭，RLA 服务与渲染调试均使用动态 IPv4 回环端口。截图出自实际 Obsidian 渲染器，画面保留渲染时的文字和布局。 [启动与操作](../WORKBENCH.md)

## 首轮复验

- 真实深色宿主中确认工作台为白色画布，内嵌 Geist 已加载。真实 HTMLCollection 上按右方向键，焦点进入分类子菜单。宽叶片两级面板分开，约 432px 宽的叶片上仍重叠约 32px。 [首轮原始记录](../../.tools/rla-ui-20261128-final/render-CnOjX9/native-render.json) · [窄叶片复现截图](../../.tools/rla-ui-20261128-final/render-CnOjX9/screenshots/11-light-narrow-menu.png)
- 独立 reviewer 发现矮叶片可能裁切菜单、短暂划过可能触发遗留的开启计时、论文状态随辅助操作隐藏。实拍探针复现了短悬停后误开及表格和 Paper 两处状态不可见。 [交互复现记录](../../.tools/rla-ui-20261128-final/render-nAmnFh/native-render.json)
- 首轮 tester 的 Node 插件回归 81/81。Python 工作台测试 100 项，99 通过、1 跳过。另跑公共 CLI 审计测试 39 项，全部通过，以及跨存储恢复就绪测试 21 项，20 通过、1 跳过。两处跳过均因 Windows 创建符号链接时报 `WinError 1314`。历史参考树的离线合成契约测试另计 58/58。 [命令、时间、退出码及日志](../../.tools/rla-ui-tester-20261128-independent-46a01d8006d24f9abbbe2d65b03c87bf)

## 最终原生复验

`node .tools/rla-ui-20261128-final/native-probe.cjs` 退出 `0`，15 项探针全部通过。通过 Electron 34.2.0 DevTools 调整实际渲染器视口，覆盖深色与浅色宿主、约 1396px 的宽叶片、约 432px 的窄叶片及约 220px 高的视图。以下截图均为 DPR 1。 [逐项记录和插件 SHA-256](../../.tools/rla-ui-20261128-final/render-jp1tM3/native-render.json) · [完整截图](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots)

| 界面或交互 | 实测结果 |
| --- | --- |
| 文献与连接 | 深浅宿主均显示白色工作台，内嵌 Geist 实际加载，中文使用宿主系统中文字体。核对总览、分类、Paper 和连接页的对齐、换行和留白。 [总览](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/02-dark-dashboard.png) · [Paper](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/05-dark-paper.png) |
| 分级菜单 | 宽叶片并排，窄叶片上下排布。实际指针短暂停留后离开，菜单在关闭延时后收起。指针斜穿相邻父项进入安全三角时保持原分类子菜单。键盘展开、Esc 返回、矮窗滚到末项及保持展开时的滚轮滚动均通过。 [宽叶片](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/03-dark-menu.png) · [窄叶片](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/11-light-narrow-menu.png) · [矮窗末项](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/14-light-short-menu.png) |
| 任务状态与操作 | 论文列表和 Paper 页持续显示任务状态。附件操作在滚动接近和获得焦点时显示。任务中心主操作与页标题同行。 [任务中心](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/06-dark-tasks.png) |
| 冻结计划 | 核对计划和来源的完整摘要、变更内容的换行及确认窗口的按钮。合成任务到达等待批准状态，确认窗口以取消退出。 [冻结计划](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/07-dark-plan.png) · [审批窗口](../../.tools/rla-ui-20261128-final/render-jp1tM3/screenshots/08-dark-approval.png) |

12 份合成手写笔记和 30 份合成附件的 SHA-256 前后逐项一致，生成区为空。复验报告记录零条未处理渲染器异常，退出后应用调试和服务端口均不可再连接。

tester 在 Node v24.15.0 独立复跑 `node --check obsidian/rla-workbench/main.js` 和 `node --test tests/obsidian/workbench.test.cjs`。两条命令退出 `0`，89 项测试全过。复跑前后插件和测试文件摘要一致，已与最终原生复验所用插件字节对账。全量根套件、托管 CI、正式 Vault 及真实同步未纳入本轮。 [稳定复跑证据](../../.tools/rla-ui-final-tester-20261128-286d4e61a4c24d9aab551b9424a98eb0/evidence.json)
