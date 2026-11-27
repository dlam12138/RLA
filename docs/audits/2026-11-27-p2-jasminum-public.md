# P2 Jasminum 单篇公开样本验收

2026-11-27，在 Windows x64 上使用 Zotero 10.0.8（build `20261106171835`）的程序副本和 Jasminum 1.1.48。目标是从一篇公开论文为隔离库中一份 PDF 附件生成父条目，核对原附件关系和字节，再通过 dev22 只读投影生成 P2 候选。验收限定专用配置、数据和回环端口。恢复计划通过 Zotero 接口重建附件，日常资料库和配置不在试验范围内。 [既有原生隔离验收](../P0_PLAN.md#原生-windows-zotero-实连验收) · [首轮冻结计划](../../.tools/jasminum-public-live-20261127-37c2fa971aae49eba41a4c31106b6acb/evidence/frozen-plan.json)

## 固定输入和回归基线

| 输入 | 版本或指纹 |
| --- | --- |
| 期刊公开 PDF | DOI `10.11968/tsyqb.1003-6938.2026039`，1,243,409 字节，SHA-256 `d655f179097a43e157472d86004080a4a2febba4f70bc5390fbf38c1407111a7` |
| Jasminum | v1.1.48 XPI，SHA-256 `04b28d3a073ea3c67cb5e36f754cb2038b3e773c9e02870cfe051452e548b508` |
| NCPSSD 转换器 | `Ncpssd.js`，提交 `7969dd1cfc12fe473648dd61f7bea372c05bd770`，SHA-256 `fa56b61f223e12a3a328a7a80e3ebf5d1389deec3643597493dbcac76eec7a28` |
| RLA | `0.0.0.dev22` wheel，SHA-256 `d688bc3a77537259c1f174839de579f569e80e325a379acf31745e2bb8b05057`，41 个模块与源码一致 |

公开 HTTP 预检通过题名在 NCPSSD 匿名检索，唯一命中 `TSYQB2026004002`。详情返回题名、作者、刊名及日期，DOI 字段为空。期刊官网的 DOI 是独立旁证。 [期刊书目](https://tsyqb.gslib.com.cn/CN/abstract/article/1003-6938/2697) · [Jasminum v1.1.48](https://github.com/l0o0/jasminum/releases/tag/v1.1.48) · [研究预检](lody://session/86215838-cb28-41f9-bfbb-7cf3f5d7527c?workspace=jh72e0jz2060p9mq8rhdagsgn58e5pd2)

`test_plugin_results.py`、`test_intake_candidate.py`、`test_intake_cli.py` 共 115 项通过。首轮程序副本比对出现两份已知差异，分别是隔离夹具的 AutoConfig 文件及其偏好入口。复核确认其余 90 个上游文件匹配。 [测试记录](../../.tools/jasminum-public-live-20261127-37c2fa971aae49eba41a4c31106b6acb/evidence/unittest-summary.json) · [首轮启动预检](../../.tools/jasminum-public-live-20261127-37c2fa971aae49eba41a4c31106b6acb/evidence/preflight-live-recheck.json)

## 首轮启动

恢复实例在场景输出就绪前以退出码 `0` 结束。代理拒绝了控制探针和 Zotero 自动探测 `zoteroproxycheck.s3.amazonaws.com`，无隧道建立。首轮未到实际抓取或书目创建。 [运行摘要](../../.tools/jasminum-public-live-20261127-37c2fa971aae49eba41a4c31106b6acb/evidence/live-acceptance-summary.json) · [代理账本](../../.tools/jasminum-public-live-20261127-37c2fa971aae49eba41a4c31106b6acb/evidence/proxy-requests.jsonl)

首轮关闭回执记录代理退出码 `1`、`listenerClosed=false`。主会话于 03:58 UTC 复查，原 Zotero 和代理 PID 均已消失，7939、7940、7941 均无监听。 [首轮关闭回执](../../.tools/jasminum-public-live-20261127-37c2fa971aae49eba41a4c31106b6acb/evidence/proxy-shutdown.json) · [独立退出复查](../../.tools/b-local-plugin-checks-20261127-7325ef9ba427/jasminum-first-run-postcheck.json)

## 隔离重试

首轮 AutoConfig 将 `IOUtils` 初始化放在 Gecko 会跳过的首行。新目录将首行改为注释，新增观察器进入标记，并以离线模式启动。观察器已执行并写出标记，随后在解析 `RLA_EXPECTED_JSON` 时失败。宿主传入的是文件路径，脚本将路径直接当作 JSON 解析。该轮尚未进入恢复写入或实际抓取。代理只记录拒绝控制探针，关闭时监听已消失。 [观察器记录](../../.tools/jasminum-public-live-retry-20261127-3185253e8c154b5fb20a16d451f02d56/evidence/autoconfig-observer-restore.json) · [脚本错误](../../.tools/jasminum-public-live-retry-20261127-3185253e8c154b5fb20a16d451f02d56/evidence/error-restore.json) · [运行摘要](../../.tools/jasminum-public-live-retry-20261127-3185253e8c154b5fb20a16d451f02d56/evidence/live-acceptance-summary.json)

第二次重试读取 JSON 文件后进入场景脚本。恢复前的环境核对发现宿主未在预期参数中传递 `homedrive` 和 `homepath`。该轮也在恢复写入和实际抓取前停止。 [脚本错误](../../.tools/jasminum-public-live-retry2-20261127-06bf7abd8e98409390bb367dbc6b938f/evidence/error-restore.json) · [运行摘要](../../.tools/jasminum-public-live-retry2-20261127-06bf7abd8e98409390bb367dbc6b938f/evidence/live-acceptance-summary.json)

第三次重试补齐路径契约后，恢复实例在离线状态断言处停止。程序副本 `app/app/omni.ja` 中的 `chrome/content/zotero/xpcom/standalone.js` 第 72–74 行在初始化时显式设置 `Services.io.offline=false`。本轮代理账本只记录被拒绝的控制探针。 [字段核对](../../.tools/jasminum-public-live-retry3-20261127-56a49bb7d05247aba9bf3a2baf753f7e/evidence/expected-field-contract.json) · [脚本错误](../../.tools/jasminum-public-live-retry3-20261127-56a49bb7d05247aba9bf3a2baf753f7e/evidence/error-restore.json) · [代理账本](../../.tools/jasminum-public-live-retry3-20261127-56a49bb7d05247aba9bf3a2baf753f7e/evidence/proxy-requests.jsonl)

下一次启动增加了默认关闭的代理门禁，并在应用观察器和场景入口设定离线。实测代理拒绝非白名单目标，也拒绝门禁关闭时的 NCPSSD 目标。恢复场景报告了预期离线状态和隔离路径。宿主要求启动进程与运行进程使用同一 PID，收到两个不同 PID 后在导入前拒绝放行。旧原生夹具使用 Windows 进程谱系识别应用后代进程。 [代理拒绝测试](../../.tools/jasminum-public-live-retry5-20261127-bbef9a0b7473447c8ac702212f245b15/evidence/proxy-deny-test.json) · [应用运行状态](../../.tools/jasminum-public-live-retry5-20261127-bbef9a0b7473447c8ac702212f245b15/evidence/runtime-restore.json) · [运行摘要](../../.tools/jasminum-public-live-retry5-20261127-bbef9a0b7473447c8ac702212f245b15/evidence/live-acceptance-summary.json)

## 恢复演练

修正 PID 绑定后，Windows 进程快照确认恢复实例为启动器的后代，Local API 由该实例监听 `127.0.0.1:45194`。独立恢复库中只出现一个顶层附件，8 项核对均通过。主会话重算恢复 PDF 的 SHA-256，与公开原件及备份一致。启动器退出 `0`，恢复实例及其监听均已关闭。 [进程谱系](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/process-snapshot-restore-runtime.json) · [监听记录](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/listener-restore.json) · [恢复对账](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/recovery-restore-drill.json) · [恢复退出记录](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/listener-cleanup-restore.json)

同轮主实例的插件预检超时。隔离 profile 发现了正确版本的 Jasminum，但扩展记录为 `userDisabled=true`、`active=false`，尚未导入主附件或调用插件任务。代理拒绝了对 `www.zotero.org` 的非计划请求，退出时门禁关闭且无代理监听。 [扩展状态](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/profile/extensions.json) · [启动错误](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/error-seed.json) · [代理账本](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/proxy-requests.jsonl) · [运行摘要](../../.tools/jasminum-public-live-retry6-20261127-77c83c0fa1a74c5bbcd8971f127c2e92/evidence/live-acceptance-summary.json)

## 单次实际抓取

首次续跑通过代理拒绝测试，在装载恢复证据记录时因宿主变量未定义而退出，未启动 Zotero。修正后继续使用经指纹核对的恢复回执。在专用主 profile 中离线启用已核对的 Jasminum 1.1.48，重启后读取到相同 XPI SHA-256，扩展保持启用。选定公开 PDF 作为唯一顶层附件导入。实际抓取前 16 项核对全部通过，涵盖实例 ID、附件键、版本、文件 SHA-256 和冻结计划。 [续跑前错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/live-acceptance-summary.json) · [启用记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/runtime-seed.json) · [重启记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/runtime-execute.json) · [写前核对](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/execute-target-preflight.json)

宿主核对通过后才打开代理门禁。Jasminum 实际调用一次，任务返回 `fail`。代理记录打开了一条至 `www.ncpssd.cn:443` 的 CONNECT 隧道，以及一条被拒绝的 POST。账本未记录该 POST 的目标、请求体或服务响应，任务失败原因仍未确认。门禁随后关闭并撤销活动隧道，应用和代理监听均已退出。实际抓取验收为 `Fail`，父条目 CSL 投影与 P2 候选交接为 `Not run`。 [失败记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/error-execute.json) · [代理账本](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/proxy-requests-resume-01.jsonl) · [应用退出核对](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/listener-cleanup-execute.json) · [代理关闭记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/proxy-shutdown-resume-01.json)

## 失败后只读对账

首次只读核对在书目请求前停止。启动预检已保存 Local API 根路径回执，宿主随后试图用同名文件再次排他写入。场景路径设在 `runpy.run_path` 返回的字典中，启动函数仍从自己的全局字典读取旧脚本，旧脚本拒绝了只读模式。续跑把专用脚本路径设到启动函数实际读取的全局字典。 [首次宿主错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-failure.json) · [首次场景错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/error-postfailure-readback.json) · [夹具修正](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-02-setup.json)

续跑先被仍引用旧文件名的防覆盖检查拦截。修正检查后，隔离实例通过启动和 Local API 根路径预检。只读脚本因未收到就绪回执的输出路径而停止，宿主端的根路径回执也再次重名，书目请求仍未发出。应用及代理监听均已关闭。 [续跑预检错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-02-preflight-failure.json) · [续跑场景错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/error-postfailure-readback-02.json) · [续跑宿主错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-failure-02.json) · [应用退出记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/listener-cleanup-postfailure-readback-02.json) · [代理退出记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-02-proxy-shutdown.json)

下一轮补传了就绪回执的输出路径。只读场景确认实例离线、Jasminum 任务队列为空，但两处根路径回执仍使用同名文件，宿主在查询书目前再次停止。 [只读场景回执](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/result-postfailure-readback-03.json) · [宿主错误](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-failure-03.json)

最终续跑复用启动预检的根路径回执。Local API 的根路径、书目列表和附件详情三条 GET 均返回 `200`。专用库共一条记录，即顶层附件 `7JFP9LC7`，仍为版本 `1`，无父条目。附件 PDF 的 SHA-256 与公开原件及抓取前记录一致。读回前后 Jasminum 任务队列均为空，期间未再次调用插件，代理门禁全程关闭，应用及代理监听在对账后均已关闭。 [对账摘要](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-summary-04.json) · [书目列表](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/http-postfailure-readback-04-items.json) · [附件详情](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/http-postfailure-readback-04-attachment.json) · [应用退出记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/listener-cleanup-postfailure-readback-04.json) · [代理退出记录](../../.tools/jasminum-public-live-retry7-20261127-692dd443e71e48ea88f46945940614a8/evidence/postfailure-readback-04-proxy-shutdown.json)

## 定向复验

为定位原抓取失败，后续复验使用新建的专用配置和资料库、同一公开 PDF、固定 Jasminum 1.1.48 和 `Ncpssd.js`。外层回环代理仅在门禁开放时允许到 `www.ncpssd.cn:443` 的 CONNECT，应用内观察器限制到固定公开题名检索与文章 `TSYQB2026004002` 对应的三条 HTTPS 路由，并记录脱敏通道结果。旧失败记录不足以判断被拒绝的外层 POST 与抓取失败的因果关系。 [冻结工件和范围](../../.tools/jasminum-ncpssd-e2e-20261127/freeze.json)

首次启动在代理预检以退出码 1 停止。Windows 虚拟环境启动器 PID 为 `68192`，代理状态回执的实际 PID 为 `47680`。门禁未打开，Zotero 未启动，未调用插件。归档证据后改用固定的本机 CPython 直接启动代理。闭门探针确认启动进程、状态回执和监听均为 PID `58076`，三个本机拒绝用例通过，随后无代理进程或监听。 [首次退出账本](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-01/command-exit-ledger.json) · [首次失败摘要](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-01/live-acceptance-summary.json) · [修正后的闭门探针](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/proxy-start-probe-bd5a0beeb3e543c68319b27b04528d4b/proxy-start-probe-result.json)

第二次启动通过了代理预检、隔离 Zotero 身份核对及单附件导入，随后在抓取前通过 16 项目标检查中的 15 项。操作计划实际写入 `fixtureFreezeSha256`，校验却读取未写入的 `planPath` 和 `planSha256`，因此门禁仍关闭。Local API 读回顶层附件 `84ENMWZK`、版本 1，文件 SHA-256 与固定原件一致。该轮未调用插件，应用和代理均已退出。 [目标预检](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-02/raw-evidence/execute-target-preflight.json) · [运行退出账本](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-02/command-exit-ledger.json) · [代理关闭](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-02/raw-evidence/proxy-shutdown.json)

宿主校验改为使用操作计划实际写入的冻结摘要和运行根，继续核对固定计划位置和操作计划的全文件摘要。模拟 Local API 的闭门探针通过 16 项目标检查。修改计划摘要、替换运行根、使用计划路径别名和使用旧字段的用例均被拒绝；修改操作计划文件字节也被拒绝。 [闭门探针](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/execute-preflight-planhash-probe-054383659e47421fa313b85533186202/probe-result.json)

主会话逐项复算了新版清单中的 14 个文件摘要。新版闭门代理探针确认启动进程、监听进程和状态回执均为 PID `76624`，三项拒绝检查通过，外连尝试为零，退出后监听关闭。将本次预检的证据输出指向新目录后，固定运行根的预检也通过；该预检期间未启动 Zotero。 [代理探针](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/proxy-start-probe-d26eccd4a9124fb3a14384a1c399d20b/proxy-start-probe-result.json) · [预检范围](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/preflight-current-freeze-bedb87a061924638ac1f305be1067bfa/preflight-context.json) · [端口记录](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/preflight-current-freeze-bedb87a061924638ac1f305be1067bfa/netstat-prelaunch-ports.json)

旧运行的 45 份输出在逐份核对摘要后归档，已有副本保留。第三次启动通过全部 16 项写前检查，对公开 PDF 的隔离附件 `9K9398SL` 调用一次 Jasminum。插件返回 `fail`。应用内观察器记录搜索 POST 的请求体读取失败，标记为 `upload_not_utf8`，随后按 `content_length_mismatch` 拒绝该请求。代理账本只有此前三条闭门拒绝探针，没有实际外连，观察器也没有服务响应。该错误标签本身无法区分输入字节错误与解码器不可用。 [归档账本](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-02/top-level-collision-cleanup-ledger.json) · [写前检查](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/execute-target-preflight.json) · [应用通道账本](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/http-channel-live.jsonl) · [外层代理账本](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/proxy-live.jsonl)

代理确认撤销门禁、活动隧道数为零。应用与代理监听均已关闭。运行内两项书目回读均未取得响应。主会话重新计算本机原附件 SHA-256，与固定原件一致。父条目 CSL 投影和 P2 候选交接仍未运行。 [运行摘要](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/live-acceptance-summary.json) · [运行内回读](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/postfailure-readback.json) · [应用退出](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/listener-cleanup-execute.json)

独立离线回读的 Local API 根路径、书目列表和附件详情三条 GET 均返回 `200`。完整列表只有顶层附件 `9K9398SL`，版本仍为 `1`，无父条目，PDF 摘要与固定输入一致。回读全程门禁关闭，未调用插件。回读脚本将退出回执字段 `runtimeCleanup` 误读为 `cleanup`，因此最终汇总标为失败。原始退出回执记录应用退出码 `0`、无剩余测试进程或监听。最终快照确认代理已退出、无监听，剩余连接记录仅为回环 `TIME_WAIT`。 [书目列表](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-03/readback-01/http-library-items.json) · [附件详情](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-03/readback-01/http-frozen-attachment.json) · [回读及校验错误](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-03/readback-01/readback-failure.json) · [应用退出](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-03/readback-01/listener-cleanup-postfailure-readback-attempt03-01.json) · [最终快照](../../.tools/jasminum-ncpssd-e2e-20261127/evidence/attempt-03/readback-01/readback-final.json)

离线复现显示，解码器不可用和字节校验失败均会进入原观察器的同一异常分支。上传流不可读时，长度策略也会返回 `content_length_mismatch`，因而该结果不足以证明声明长度与实际字节数不同。严格 UTF-8 解码候选通过 26 项离线检查，涵盖合法多字节字符、非法字节序列、字节数核对和模拟上传流。主会话重跑得到相同结果。此次候选在独立目录测试，尚未应用到原运行夹具。 [诊断与边界](../../.tools/jasminum-upload-diagnosis-20261127/README.md) · [离线结果](../../.tools/jasminum-upload-diagnosis-20261127/probe-result.json)
