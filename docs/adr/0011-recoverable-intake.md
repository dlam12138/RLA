# ADR-0011 可恢复导入与分类候选

## 状态

P2 合成库采用此设计。适用输入是明确选定的本机文件或调用者提供的 DOI。系统内的记录、附件包与检查点由 RLA 管理。 [实施计划](../IMPLEMENTATION_PLAN.md#p2-可恢复导入清洗与分类候选)

## 背景

P0 固定合成写入演练验证了批准、租约及独立恢复。单附件网关用来源关系、字节摘要和限定目录冻结副本计划。P1 提供合成文献分类、持久任务和发布对账。P2 需要区分同一输入的重复请求、同一工作的不同发表版本，以及每个版本实际关联的文件。 [P0 合成写入](0004-synthetic-write-rehearsal.md) · [附件副本导入](0007-zotero-local-attachment-import.md) · [工作台](0010-isolated-workbench.md)

## 决定

- 候选从选定来源生成。以字节摘要和索引定位 CSL 记录，保留 DOI 输入、版别、版次和逐字段清洗差异。DOI 比较折叠 ASCII 大小写，URI 路径按 UTF-8 解码一次。有明确关联的预印本与期刊版分别保存身份。同 DOI、同原文摘要和书目信息相似都作为比对证据；SI 摘要用于核对关联。 [DOI 手册](https://www.doi.org/doi-handbook/DOIHandbook_2025.pdf) · [Crossref 关系类型](https://www.crossref.org/documentation/schema-library/markup-guide-metadata-segments/relationships/)
- 合成库初始化时，从选定的 P1 清单取得已有分类及其来源摘要。候选根据明确标签提供匹配证据，重叠时由人作出选择。写入前检查所属分类。
- 书目版本按记录标识和修订号排他创建。RLA 自有 SQLite 记录候选、活动版本、批准、执行意图、库级租约和回执。批准绑定冻结计划摘要。网关执行前重检来源、目标摘要及租约并验证写前恢复件，再独立读回目标后推进活动记录。重试从持久意图和实际结果开始对账。
- P1 服务可用 `--intake-root` 绑定一个独立 P2 合成库。工作台通过已绑定库的 Inbox 直属文件名或离线 DOI 准备候选。更新和关联附件的冻结事务校对当前记录的修订与文件摘要，更新还对照已准入候选证据。操作绑定各自的冻结计划和批准摘要，执行复用 P2 原请求键。成功效果须与原键、已提交意图、修订和实读文件摘要一致，附件关联还核对实际包和父记录。暂未核验的回执由原键只读复查，可能补写修订的对账须单独触发。 [工作台导入](../WORKBENCH.md#导入合成书目) · [调用契约](../../API.md#工作台导入接口)
- 原文与 SI 的关系由父记录、角色和文件摘要确定。包的副本操作复用附件网关，关联计划包含其子计划摘要。合成库的包只有通过获准的上层流程才能写入。
- 可移植检查点保存书目修订、关系、队列和附件内容。在新根用检查点字节冻结新包计划，保留逻辑附件关系并重新核验物理副本。恢复库启动时保持暂停，后续任务重新预览和批准。检查点可在原位置或复制位置用同一加载器只读核验。成功回执不含目录位置，该入口不打开网关，也不创建恢复根。
- 单次触发入口把一份已核验检查点绑定到独立控制目录中的 `binding.json` 与 SQLite 账本，只处理调用者显式给出的 UTC 整秒时刻。`binding.json` 保存控制目录与检查点的绝对路径、摘要、工作区标识和触发器标识，SQLite 元数据只保存账本类型、版本及该文件摘要。重开先核对控制目录、保留位置、绑定文件和路径隔离，再打开既有普通主库，搬动后的控制目录固定拒绝。账本以 `(slot, retry-of)` 唯一键区分首次尝试和重试。已提交请求按原字节与原退出码重放。未来时刻返回 `not_due`，早于最新已提交时刻的未处理时刻返回 `obsolete`，两者都不读取检查点。每个请求键至多提交一份回执。新时刻首次执行须已到期且晚于最新提交。对当前失败回执的有效重试会再次核验同一失败时刻。提交前中止的调用可以在同一键上重新核验。
- `checkpoint_changed` 与 `checkpoint_invalid` 是仅有的两种失败回执，与暂停状态在同一 `BEGIN IMMEDIATE` 事务中提交。新的到期时刻在暂停期间返回 `paused`，不读取检查点。重试必须精确引用当前失败时刻的最新失败回执摘要。已用摘要只能重放原尝试。成功重试解除暂停，失败重试追加新尝试和新摘要。锁等待有界，`busy` 可按原命令重发。回执先提交后输出，提交后输出失败可重发取回。
- 有限窗口入口 `due` 接收起点、间隔、时段数与投递时刻，使用 `tick` 的既有绑定、账本和回执格式。窗口参数随调用提供。写锁内优先返回全局当前失败，或查询投递时段的最新已提交尝试。新尝试须通过锁内本机 UTC 的到期与窗口检查。每次至多核验一个时段，漏跑的历史时段返回 `missed`，同一时段内的重复投递共用一次首次尝试。重试仍通过 `tick` 的失败回执摘要入口。 [调度接口](../../API.md#p2-可恢复导入)
- 状态库升级采用固定 v1 结构准入，不自动迁移。共享只读探针将 `main.sqlite_schema` 的 `[type, name, tbl_name, sql]` 行投影为有界规范 JSON，并与代码中冻结的基线比较：P2 主库为 18 行、`53c0c93f6f353676dba031e35b44342fd8e65bfeb290881702f9c88c048bf04c`；触发账本为 6 行、`4d3658ad2446b081c6e7e9cb4eb85dfaac97ce9693d9fe72e27fe5202f3f355e`。自动索引和原始 SQL 都纳入摘要，以识别主键与唯一约束变化。`intake check-compat --root` 核对固定 P2 标记、主库布局、身份和版本；`--state` 核对绑定文件和账本布局、绑定摘要，不要求检查点在线，也不读取历史回执。两者都用 `mode=ro` 和显式事务，在同一 SQLite 快照中核对结构及元数据，包括已提交 WAL 内容；不创建缺失主库、不使用 `immutable=1`，也不回退到读写连接。
- P2 所有重开入口先执行只读兼容准入。每个写阶段取得 `BEGIN IMMEDIATE` 后，在第一条业务 SQL 或文件写入前再次核对布局、身份和版本。锁内结构或版本不匹配在 P2 业务入口映射为 `state_mismatch`；`checkpoint` 在预留输出目录前核验源库，`restore` 在检查或冻结附件包前核验已预留目标库，早期拒绝保持 `partial=false`。触发账本的 `tick`（含重试）与 `due` 在原写事务中、历史回执查询和检查点读取之前核对固定布局；不匹配返回 `state_invalid`。`verify-checkpoint` 继续独立运行。
- 多代保留计划和候选核验由 ADR-0016 限定为显式选择的只读操作。它们复用检查点加载链，按摘要后缀和阻塞条件报告逐代理由；`cleanup_candidate` 不启动删除，也不决定实际保留期限。已有单代核验、恢复与触发路径维持原回执和退出码。

## 取舍与后续门禁

独立合成标注集上的分类规则评估由 ADR-0020 规定。评估只经独立命令交付报告和核验回执，固定要求人工复核。 [ADR-0020](0020-offline-intake-category-evaluation.md)

修订、附件包和独立恢复证据占用本机储存，保留期限与实际清理方式待决定。多代计划只供人工复核，不识别共享物理存储或可释放空间。受信的本机工作区提供文件边界，应用外部的改动通过版本和字节对账处理。候选用于人工复核，自动分类的准确率需独立标注集验证。

检查点核验只承诺显式合成库中由 RLA 管理的记录、候选、关系和已关联附件。未链接的 Inbox 原件、手写内容以及批准、请求键、租约和回执等运行权证不在核验或恢复承诺内。

单次触发不提供常驻服务、定时循环、队列权限或后台自动重试。报时和调用节奏由外部调度方负责。每次有效尝试向本机账本追加一行，长期保留期限与清理方式尚未决定。本轮不删除或迁移既有账本。所选控制目录和检查点仍须是可信本机普通路径。多个并发调用由 SQLite 唯一约束与单一写事务串行化，每个请求键至多提交一份回执。提交前中止的调用可以重新核验同一键。

有限窗口适用于显式启动的隔离调度。重新投递保留原窗口和时刻，新唤醒沿用该窗口并采集当前 UTC。窗口只约束这组投递可执行的时段。账本保留已提交的手工尝试、调度尝试和显式重试。长期保留依据实际增长和恢复需求决定。 [有限窗口调度手册](../INTAKE.md#有限窗口检查点调度)

2026-11-25 核对 SQLite 3.50.4 与 CPython 3.14.10 官方文档。`sqlite_schema.sql` 只按文档列出的规则做有限规范化；`UNIQUE` 和 `PRIMARY KEY` 生成的内部索引以 `sqlite_autoindex_<table>_<N>` 命名，`sql` 为 `NULL`，编号还受表结构影响。文件格式兼容不承诺本项目计算的 `layout_sha256` 跨 SQLite 版本恒等；这是基于官方 schema 规则对本项目指纹的推论。冻结基线绑定已验证环境（Windows x64、CPython 3.14.10、SQLite 3.50.4）；升级 SQLite 时须分别复核既有库重开结果与新建库指纹。 [Schema 表字段](https://sqlite.org/schematab.html#interpretation_of_the_schema_table) · [Schema 存储规则](https://sqlite.org/fileformat2.html#storage_of_the_sql_database_schema)

只读探针使用普通 `mode=ro`，不使用 `immutable=1`。它不改写主库，并能在同一快照中读取有效的已提交 WAL 内容；若 WAL 旁文件不存在且目录可写，SQLite 可能创建或保留 `-wal` / `-shm` 文件。只读打开遇到必须回滚的 hot journal 会报 `SQLITE_READONLY_ROLLBACK`（776）；锁冲突可报 `SQLITE_BUSY`（5）。CPython 的 `sqlite_errorcode` 暴露 SQLite 数字错误码，取 `code & 0xff` 可获得主码，据此区分 `busy`、`state_invalid` 与 `state_unavailable`。 [SQLite URI 参数](https://sqlite.org/uri.html#recognized_query_parameters) · [WAL 只读条件](https://sqlite.org/wal.html#read_only_databases) · [热日志恢复错误](https://sqlite.org/rescode.html#readonly_rollback) · [Python 异常错误码](https://docs.python.org/3.14/library/sqlite3.html#sqlite3.Error.sqlite_errorcode) · [SQLite 主码与扩展码](https://sqlite.org/rescode.html#primary_result_code_list)

2026-11-24 核对 Zotero 官方文档。Zotero 10 本机写入需用户授予本机 key，且 key 的作用域覆盖用户可编辑的文库。真实文库接入需要限定操作者和库身份，逐操作验收版本检查、权限、备份恢复及写后对账。 [Zotero Local API](https://www.zotero.org/support/dev/web_api/v3/local_api) · [P2 用法](../INTAKE.md)
