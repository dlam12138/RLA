# Zotero 本机接入与附件导入

RLA 从 Zotero 10 的 Local API 核对个人库中指定的文献及其附件。导入将一份明确选定的本机附件复制到新 RLA 目录，并保留备份、恢复副本和核验记录。文件类型由调用者标记为 `pdf` 或 `si`。 [架构决定](adr/0007-zotero-local-attachment-import.md) · [验收组合](P0_PLAN.md#zotero-本机接入与附件导入)

## 安装开发包

在 Windows x64 解压本机离线包，用 CPython 3.14.10 按包内说明运行合成演练或安装 RLA。 [离线 ZIP](../dist/rla-0.0.0.dev3-offline-windows-x64.zip) · [交付验收](P0_PLAN.md#dev3-本机离线交付包)

在 `E:\RLA` 使用项目已验收的 CPython 3.14.10、新的 `.venv-zotero-dev3` 目录和本机 wheel。安装只使用指定的 wheel。 [dev3 安装包](../dist/rla-0.0.0.dev3-py3-none-any.whl)

~~~powershell
& '.\.tools\cpython-3.14.10\python.exe' -I -B -m venv '.venv-zotero-dev3'
$rlaRunPython = (Resolve-Path -LiteralPath '.\.venv-zotero-dev3\Scripts\python.exe').ProviderPath
$rlaWheel = (Resolve-Path -LiteralPath '.\dist\rla-0.0.0.dev3-py3-none-any.whl').ProviderPath
& $rlaRunPython -I -B -m pip --isolated --disable-pip-version-check install --no-index --no-deps $rlaWheel
& $rlaRunPython -I -B -m rla zotero --help
~~~

## 选择条目和文件

1. 在同一台电脑上运行 Zotero 10，在 Zotero 设置的高级选项中启用“允许此计算机上的其他应用与 Zotero 通信”。此设置使本机应用可以读取该库。保持接口在回环地址上使用。 [Zotero Local API](https://www.zotero.org/support/dev/web_api/v3/local_api)
2. 在 Zotero 个人库展开目标文献并选择其一个文件附件。从该附件的右键菜单选择“显示文件”，取得本机原件的完整路径。准备一个专用于 RLA 的本机输出目录，与 Zotero 数据目录和 Vault 分开。 [Zotero 附件管理](https://www.zotero.org/support/attaching_files)
3. 使用已知的父条目键与附件键，或在“工具 → 开发者 → 运行 JavaScript”中勾选 **Run as async function**，运行下面的只读片段。返回的 `item` 是父条目键，`attachment` 是附件键。 [Zotero JavaScript API](https://www.zotero.org/support/dev/client_coding/javascript_api) · [Zotero 10.0.8 的执行方式](https://github.com/zotero/zotero/blob/10.0.8/chrome/content/zotero/runJS.js#L6-L24)

~~~javascript
const selected = Zotero.getActiveZoteroPane()?.getSelectedItems() ?? [];
const attachment = selected[0];
if (selected.length !== 1 || !attachment.isFileAttachment() || !attachment.parentKey) {
    return "请选择一条有父文献的文件附件";
}
return JSON.stringify({item: attachment.parentKey, attachment: attachment.key});
~~~

## 探测与核对

`probe` 读取所选端口的 API 版本与实例 ID。将返回的 `server_id` 赋给 `$rlaServerId`，将选中的两个键赋给 `$rlaItemKey` 和 `$rlaAttachmentKey`。`inspect` 可核对单条文献，也可带一个附件键并核对父子关系。这两条命令输出 UTF-8 JSON 到 stdout。

~~~powershell
& $rlaRunPython -I -B -m rla zotero probe
& $rlaRunPython -I -B -m rla zotero inspect --server-id $rlaServerId --item $rlaItemKey --attachment $rlaAttachmentKey
~~~

`--port` 默认为 `23119`，可为所选本机实例另行指定。`inspect` 读取 `/api/users/0/items/<key>`。实例、API 版本、个人库类型和两个对象版本与各自条目键一起进入结果。需核对导入时，应同时取得 Zotero 中显示的那个文件的绝对路径。

## 预览、导入与核对结果

下面的 PowerShell 示例选用一个 PDF。将路径、新包名以及前三个变量换成自己的选择。先单独运行 `plan`，审阅 JSON 中的源路径、附件关系、字节数、SHA-256、新包路径以及将生成的文件。

~~~powershell
$rlaImportArgs = @(
    '--server-id', $rlaServerId, '--item', $rlaItemKey, '--attachment', $rlaAttachmentKey,
    '--source', 'E:\Zotero\storage\PQRS2345\paper.pdf',
    '--output-root', 'E:\RLA-Library', '--name', 'paper-import', '--role', 'pdf'
)
& $rlaRunPython -I -B -m rla zotero plan @rlaImportArgs
~~~

确认计划后，把显示的 `plan_sha256` 填入 `$rlaApprovedDigest`，再运行导入。`verify` 可独立重跑并核对磁盘上的导入记录和文件。

~~~powershell
& $rlaRunPython -I -B -m rla zotero import @rlaImportArgs --approve $rlaApprovedDigest
& $rlaRunPython -I -B -m rla zotero verify --output-root 'E:\RLA-Library' --name 'paper-import'
~~~

`--source` 接受与 Zotero 文件位置相符的本机绝对路径，单个附件上限为 256 MiB。Windows 可统一盘符大小写与分隔符，其余路径段须与 Zotero 返回的拼写相同。支持存储型附件的 `imported_file`、`imported_url` 和链接到本机原件的 `linked_file`。`--output-root` 是调用者控制的现有本机绝对目录，`--name` 必须是新包的直属目录名。路径段使用普通文件名，拒绝设备名、符号链接、重解析点、网络位置、硬链接文件及路径越界。输出目录需容纳附件的三份副本。

## 结果约定

- `plan` 输出 `plan` 对象及其 `plan_sha256`，预览所绑定的实例、关系、对象版本、源文件及目标边界。预览只读。
- 导入回读源文件和每份副本。包中 `attachment/` 存放导入件，`backup/` 保存备份，`restore/` 保存从备份恢复的副本。`intent.json` 记录执行意图，`receipt.json` 记录完成结果。已有包目录会阻止重复执行。移走包目录后，若实例、原件和目标根等计划条件仍一致，原批准摘要可再次匹配。
- 在导入结束后运行 `verify`。它输出 `complete`、`incomplete` 或 `inconsistent`。以 `complete` 和退出 `0` 共同确认成功。已存在且无法确定结果的包应保留原样供核对，另一次导入需使用新包并重新审阅计划。

| 退出码 | 含义 |
| --- | --- |
| `0` | 已交付所请求的结果。 |
| `2` | 参数有误，stderr 给出 `usage_error`。 |
| `3` | 实例、API 响应、关联、源文件或计划核验失败。 |
| `4` | 目标写入、输出交付或包核验失败。若可能留下部分输出，stderr 另有 `partial_output_possible`。 |

HTTP 连接限于 `127.0.0.1`。文献、附件及其报告保留在本机。成功后 Zotero 原件和本机原有目录内容保持原样。验证使用可信目录与合作的 RLA 执行者。复制之前的版本和摘要复核与写后回读提供本机证据，跨应用原子性和断电耐久性有独立的验证要求。
