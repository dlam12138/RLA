# ADR-0014 Zotero 插件结果适配

## 状态

采纳显式本机文件的只读结果适配。公开证据按 `zotero-pdf2zh` v4.1.8 和 Jasminum v1.1.45 核对。 [操作指南](../ZOTERO_PLUGIN_RESULTS.md)

## 决定

- `zotero-pdf2zh` 的成功回执是文件清单。RLA 以回执核对所选文件名，以实读文件记录原件和译件指纹。原译对应记录调用者声明，逐页和逐段对齐需另有证据。P3 用现有计划和逐段输入核验译文。 [回执源码](https://github.com/guaguastandup/zotero-pdf2zh/blob/v4.1.8/server/server.py#L263-L276) · [ADR-0012](0012-offline-paper-text.md)
- Jasminum 的结果可通过所选 Zotero 条目的标准字段观察。RLA 用同实例、同库、同条目键和单调版本核对前后快照，保留受核字段差异。字段来源仍待核实。单条 CSL 投影作为 P2 候选输入。 [Zotero Local API](https://www.zotero.org/support/dev/web_api/v3/local_api) · [ADR-0011](0011-recoverable-intake.md)
- 读取沿用可信本机目录、显式直属文件和有界输入。产物由 stdout 交付，回执中的路径不作为文件访问目标。库变更由各目标已有的审批和执行流程处理。 [文件边界](../../API.md#文件与数据边界)

## 后续条件

回环服务适配应针对已核定版本和具体操作验证请求、超时、错误回执及失败后的对账。翻译提交需要确认模型、服务端写入目录、外发范围与预算。直接调用茉莉花动作需先取得稳定的接口和独立实例证据。书目写回和译件挂接需验证目标版本、备份恢复和唯一写入路径。 [阶段门禁](../P0_PLAN.md#后续阶段门禁)
