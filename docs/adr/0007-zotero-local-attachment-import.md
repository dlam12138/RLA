# ADR-0007 Zotero 本机接入与附件副本导入

## 状态

采用 Zotero 10 Local API 读取个人库中的指定条目和附件。导入的唯一目标是可信本机 RLA 输出目录中的新附件包。验收范围按实测的 Zotero、Python 和操作系统组合记录。 [命令契约](../ZOTERO_LOCAL.md) · [验收记录](../P0_PLAN.md#zotero-本机接入与附件导入)

## 背景

CSL 快照提供书目字段与输入摘要。实时对象身份和父子关系来自 Zotero。原件的本机可用性和字节摘要需要单独确认。固定合成对象的写入演练提供计划批准、排他提交、恢复和对账的基线。 [离线接入](0005-offline-integration-intake.md) · [合成网关](0004-synthetic-write-rehearsal.md)

## 决定

- 客户端通过 IPv4 回环访问显式端口，仅请求 `GET /api/`、个人库中显式指定的条目和附件，以及导入时该附件的 `/file`。API v3 响应和 `Zotero-Server-ID` 确认接口与实例的一致性。服务器 ID 随库持久保存，调用者仍负责连接自己信任的本机实例。 [Zotero Local API](https://www.zotero.org/support/dev/web_api/v3/local_api)
- 两个响应中的库、条目键、对象版本和父子关系必须相符。接口返回的 `file://` 位置只参与校验。RLA 核对该位置与调用者选定的本机绝对文件路径一致后，才读取这个文件。对每份原件记录身份、大小和 SHA-256，角色由调用者声明。 [Zotero 10.0.8 文件端点](https://github.com/zotero/zotero/blob/10.0.8/chrome/content/zotero/xpcom/server/server_localAPI.js#L1171-L1205)
- `plan` 生成确定性的添加计划。用户审阅计划后通过 `import --approve` 提供摘要。网关重新生成计划并核对摘要，排他预留新包目录作为此次执行的租约。批准依据、执行意图与结果各自记录。
- 原件保留在原位。网关先复制并核对备份，再将备份恢复到独立的空子目录并核对。创建附件副本前复核实例、对象版本、源字节、目标边界以及备份和恢复件。完成标记依赖写后回读。中断时保留现场，通过 `verify` 核实包的结果。已有目标由排他创建保护。

## 取舍与后续边界

显式单条目流程允许用户限定每次读取和复制的范围。写入只发生在新包中，备份和恢复件与目标副本可逐项比较。三份副本共用本机存储，容灾备份另行安排。排他创建依赖保留原包目录。移走包后，原批准仅在重建计划仍匹配时可再次使用。Zotero 可能在对象版本不变时遇到外部文件变更，因此文件摘要与 API 版本同时核对。该检查依据可信本机路径和受控操作时段，Zotero 与文件系统之间没有共同事务。 [对象版本](https://www.zotero.org/support/dev/web_api/v3/local_api#object_versions)

Zotero 本体写入、云端 API、Vault、批量整理、插件和部署各有独立的接口、权限与验收范围。 [后续验收](../P0_PLAN.md#剩余依赖与验收条件)
