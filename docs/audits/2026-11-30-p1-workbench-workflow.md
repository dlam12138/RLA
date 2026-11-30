# P1 工作台流程验收

本轮在方案 A 的主题改版基础上，补验 Windows Obsidian 从实际打开文献到批准、执行和读回任务结果的连续流程。基线提交为 `fc2215fe0c36ee99cf83785d948786c579f84583`。工作区由 `init-demo` 独立新建，包含 24 篇合成论文，应用使用独立配置目录且关闭 Sync。 [工作台用法](../WORKBENCH.md) · [主题改版验收](2026-11-29-p1-workbench-theme.md)

## 修复前实机发现

| 场景 | 基线表现 |
| --- | --- |
| 总览筛选 `p24` 后打开“理论与方法” | 分类从 9 篇变为 0 篇，分类页没有筛选入口。 |
| 展开 Paper 的来源与出处并保持焦点，再完成一次后台读请求 | 折叠区闭合，键盘焦点落到 `body`。 |
| 逐文件差异展开后完成一次后台读请求 | 差异保持展开，键盘焦点落到 `body`。 |
| 首批发布成功后立即新建下一批 | 确认窗口仍显示首批空基线，服务已有活动批次。 |
| 发布回执截断后查询回执 | 只读查询看到新任务已成功，界面仍把早于任务读取的快照作为当前批次。 |
| 切换到另一工作区后首次读取失败 | 连接页仍显示旧工作区的成功回执，容易误认其归属。 |
| 另一工作区成功连接后切回原工作区，首次读取失败 | 快照缓存已被另一工作区替换，原工作区的已确认回执暂时不可见。 |
| 切回原工作区，成功任务排在最新 500 项之外 | 批次核对后提示消失，任务中心未恢复已确认的成功任务及生成总览入口。 |

[改版后首次流程检查](../../.tools/rla-workbench-20261130-readiness/render-9JWVXe/native-render.json) · [回执截断复现记录](../../.tools/rla-workbench-20261130-readiness/render-EwQTqq/native-render.json) · [切换工作区复现记录](../../.tools/rla-workbench-20261130-readiness/render-6WLHOF/native-render.json) · [返回原工作区复现记录](../../.tools/rla-workbench-20261130-readiness/render-RxKUQc/native-render.json) · [截断任务列表复现记录](../../.tools/rla-workbench-20261130-readiness/render-G8xouN/native-render.json)

迭代期间，用已能在刷新后保留旧任务的版本另跑满表场景。探针返回 500 项，首项为回执中断的新成功任务，旧成功任务在列表之外。旧任务占位后，新任务被挤出，回执仍待核对，界面停在上一批次。该场景记录一次发布请求，后续尝试均为只读。 [满表复现记录](../../.tools/rla-workbench-20261130-readiness/render-iujOtk/native-render.json)

## 服务回归

独立 tester 在 Windows x64、CPython 3.14.10 上按贡献指南运行四个 P1 源码套件。四个命令均退出 `0`，100 项中 99 项通过、1 项跳过。运行前后 41 个 `src/rla` 文件与四个测试文件的 SHA-256 一致。数据库 sidecar 符号链接用例因本机 `WinError 1314` 跳过。 [测试命令与摘要](../../.tools/p1-tester-20261130T041934Z-e826e3440759493db958189c7fed5fab/summary.json) · [工作台状态原始日志](../../.tools/p1-tester-20261130T041934Z-e826e3440759493db958189c7fed5fab/test_workbench_state.py.stderr)

## 定版实机流程

`node .tools/rla-workbench-20261130-readiness/workflow-native-priority.cjs` 退出码为 `0`，47 项检查通过。Windows x64 Obsidian 1.15.1、Electron 34.2.0 和 RLA `0.0.0.dev22` 使用独立应用配置与合成 Vault。只启用 RLA 工作台插件，关闭 Sync，服务与渲染调试窗口均使用动态 IPv4 回环端口。 [原生记录](../../.tools/rla-workbench-20261130-readiness/render-hPIWcH/native-render.json) · [运行日志](../../.tools/rla-workbench-20261130-readiness/acceptance-priority-workflow-1796022640447.log)

| 场景 | 实测结果 |
| --- | --- |
| 文献查找与阅读 | 总览筛选后，分类仍显示完整的 9 篇，返回总览时恢复筛选。原文、译文、补充材料和手写笔记逐项在 Obsidian 打开。阅读确认取消后状态不变，确认后服务记录与已读、精读控件一致。缺失原文有状态提示。 |
| 后台审阅 | 同一篇的来源与出处、同一冻结计划的文件差异在真实后台轮询后保持展开，键盘焦点留在各自的折叠控件和摘要复制按钮上。 |
| 计划与发布 | 批准窗口核对任务、目标与完整计划摘要，执行窗口另核对尝试标识。批准后对应批次目录尚未创建，执行后逐批核对 28 个生成页面及 1 份清单的 SHA-256。第一批完成后，第二批创建窗口立即显示正确的活动批次。第二批在取消后重试会换尝试，重新获取预览并批准后才可执行。 |
| 回执与当前批次 | 第二批发布完成后截断返回 JSON，服务仍记录成功，工作台保留待核对操作。探针令新成功任务位于 500 项响应首位，旧成功任务在列表外。“查询回执”先核对新任务，再读取快照，恢复正确的活动批次。任务列表保留 500 项，新任务提供「打开生成总览」。整个场景共发送一次发布请求。 |
| 发布结果与恢复 | 首批生成文件保持原有 SHA-256，31 份恢复文件与备份逐项一致。任务中的“打开生成总览”打开第二批 `Dashboard.md`，其论文内链打开同一批次的 Paper。另在隔离夹具中模拟第三批写入后中断，服务重启时验证并记录同一次尝试成功。插件用计划中的文件摘要校验当前 Vault 的生成总览，实测内容不符时拒绝打开，恢复真实读取后可打开该页。 |
| 自动审计 | 确认窗口显示论文、产物路径、完整摘要和限定执行器。探针截取复制控件提交给剪贴板的命令，在独立进程中实际运行 `drive-once`。文件 SHA-256 与获批结果一致，任务读回成功。 |
| 断连与保护 | 停止服务后仍可浏览缓存，任务中心暂停新建发布。更换回环端口重连后读回相同的活动批次、精读状态和三个成功任务。12 份合成手写笔记和 30 份附件的 SHA-256 前后一致。未记录渲染异常，隔离监听均已关闭。 |

补充运行 `node .tools/rla-workbench-20261130-readiness/workflow-native-reconnect-refresh.cjs`，退出码为 `0`，40 项通过。同一工作区末次快照读失败时，连接页仍显示成功回执。探针模拟第二工作区的首次读取失败和成功连接。切到第二工作区时，界面隐藏原回执，成功连接会替换快照缓存。切回原工作区，首次读取失败仍可看到原回执。随后正常重连时，探针扩充只读任务响应，使原任务排在最新 500 项之外。工作台在列表上限内恢复该成功任务及其生成总览路径和摘要，关闭提示并更新活动批次。在任务页分别运行后台轮询和手动任务刷新入口后，列表仍为 500 项，任务保持成功，「打开生成总览」仍可用。重连和刷新均为只读，整个场景只有一次发布请求。 [重连复验记录](../../.tools/rla-workbench-20261130-readiness/render-aJIyDc/native-render.json) · [运行日志](../../.tools/rla-workbench-20261130-readiness/acceptance-priority-reconnect-1796022640447.log)

流程图集保留 14 张实拍，主题图集保留 18 张实拍。逐张核对 SHA-256 后，用独立配置的 Edge 解码全部截图并从两个图集各打开一张原图。 [流程图集](../../.tools/rla-workbench-20261130-readiness/render-hPIWcH/index.html) · [流程浏览器记录](../../.tools/rla-workbench-20261130-readiness/render-hPIWcH/gallery-browser.json) · [主题图集](../../.tools/rla-ui-20261129-theme-a/render-wpHa3T/index.html) · [主题浏览器记录](../../.tools/rla-ui-20261129-theme-a/render-wpHa3T/gallery-browser.json)

在同一套插件字节上另运行 `node .tools/rla-ui-20261129-theme-a/delivery-native-probe.cjs`，退出码为 `0`，33 项检查通过。复验 Obsidian 默认深浅主题、内嵌 Geist、正文与状态文字对比度、480px 叶片表格和卡片切换、矮叶片菜单及键盘操作。 [主题复验记录](../../.tools/rla-ui-20261129-theme-a/render-wpHa3T/native-render.json) · [运行日志](../../.tools/rla-workbench-20261130-readiness/acceptance-priority-theme-1796022640447.log)

## 独立插件回归与交付范围

独立 tester 使用 Node `v24.15.0` 运行 `node --check obsidian/rla-workbench/main.js` 和 `node --test tests/obsidian/workbench.test.cjs`，两条命令均退出 `0`。插件回归 128 项通过，0 项失败、0 项跳过。测试使用 Obsidian API 替身，覆盖只读批次对账、工作区切换、任务列表截断与后续刷新、同一论文或计划的审阅焦点，以及生成文件索引和 SHA-256 核验。另用 501 项响应验证本机保留的成功任务不会挤掉新发布的回执证据，并覆盖取消回执。当前 Obsidian 会话只为每个工作区记住最近一次确认成功的发布任务，回执先按服务任务核对。测试前后四份文件的 SHA-256 与三轮实机记录一致，三份插件文件也与各轮隔离副本一致。 [测试命令、时间和指纹](../../.tools/p1-plugin-tester-frozen-KiopCt/summary.json) · [原始测试输出](../../.tools/p1-plugin-tester-frozen-KiopCt/test.stdout)

代码和测试改动位于 [工作台插件](../../obsidian/rla-workbench/main.js) 与 [插件测试](../../tests/obsidian/workbench.test.cjs)。用法和进度同步到 [项目入口](../../README.md)、[变更记录](../../CHANGELOG.md)、[工作台用法](../WORKBENCH.md) 和 [实施计划](../IMPLEMENTATION_PLAN.md)。

验收范围为 Windows 上的 P1 隔离合成工作台与默认主题。正式 Vault、真实 Zotero 和 Sync、社区主题、外部 ACP 执行端、全量根 Python、只读参考树测试及托管 CI 未纳入本轮。
