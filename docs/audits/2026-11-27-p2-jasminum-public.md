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
