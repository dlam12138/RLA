# RLA Phase 1 项目审计

日期：2026-11-17。正式项目根：`E:\RLA`。本文件记录文档建设前的只读审计；交付后的结果另见 [建设报告](2026-11-17-agent-native-delivery.md)。

## 范围与证据口径

用户明确要求“以根目录 RLA 为项目起点，现存子文件夹仅做参考”。因此 `Research-Library-Automation-Integrated/` 整树是参考资料，不是本轮开发目录。其规格、代码、测试、旧指令和旧验收均不能自动成为根项目的实现、运行配置或授权。

初始检查时根目录只有该参考目录，没有根级文件、业务源码、依赖清单、构建配置、根项目测试或 CI。`git status --short` 返回非 Git 仓库，未初始化 Git。只读清点、文件内容、AST 与 SHA-256 检查是本次证据；没有触发 Zotero、Obsidian 或插件操作。

## 已阅读的参考材料

参考项目位于 `Research-Library-Automation-Integrated/Research-Library-Automation/`。

- `AGENTS.md`、`README.md`、`PROJECT_SPEC.md`：定位、阶段、权限与数据保护。
- `docs/IMPLEMENTATION_PLAN.md`、`WORKFLOWS.md`、`DECISIONS.md`：P0a/P0b 门禁、业务流程及既有 ADR-001 至 ADR-016。
- `docs/PLUGIN_INTEGRATION_SPEC.md`、`PLUGIN_FIELD_OWNERSHIP.md`、`PLUGIN_CAPABILITY_MATRIX.md`、`OBSIDIAN_UX_SPEC.md`：插件接口分类、数据所有权、冲突和拟建 UI。
- `docs/PREDEVELOPMENT_REVIEW.md`、`docs/audits/2026-11-17-plugin-integration-acceptance.md`：历史问题及后续修订口径。
- `schemas/README.md`、7 份 JSON Schema 的结构和关键约束、`schemas/taxonomy.example.yaml`、2 份插件配置示例。
- `tests/integration/plugins/README.md`、`requirements-dev.txt`、4 个 Python 文件；`prompts/CODEX_IMPLEMENTATION_PROMPT.md` 与 `.gitignore`。

## 结构与实际实现

| 对象 | 可核对证据 | 审计结论 |
|---|---|---|
| 根项目 | `E:\RLA` 初始目录清单 | 没有业务实现；本轮建立文档与 P0 工作基线 |
| 参考 Schema | `schemas/*.schema.json` 共 7 份 | Paper/Task v2 等候选契约；未迁入根项目 |
| 参考配置 | `config/plugins*.example.yaml` 共 2 份 | audit_only、观测锁和 11 项登记；不是根配置或运行批准 |
| 参考校验器 | `contracts.py` 的 `validate_schema`、`validate_existing_write`、`observe_extra` 等 | 离线参考校验；不执行写入，不是生产鉴权网关 |
| 参考采集器 | `audit_readonly.py` 的 `ReadOnlyZotero`、`run_audit`、`main` | 实现固定 loopback GET 和本机清点；本轮未运行 |
| 参考测试 | AST 统计 `test_contracts.py` 的 `test_` 方法，共 58 个 | 是参考树测试；静态计数不等于本轮运行通过 |
| 历史现场采样 | 旧验收报告和脱敏 JSON | 旧报告声称 5/1/3/5 样本；未重采，不作为根项目验收 |
| Control Center、网关、任务状态库、渲染器、Obsidian RLA 插件 | 参考规格及根目录清单 | 都是拟建组件；根项目尚无对应实现 |

参考校验器依赖 JSON Schema、YAML 和 Schema/配置示例；测试依赖校验器、合成 fixtures 和采集器的 mock。采集器通过标准库访问固定本机接口和 manifest/偏好，输出脱敏 JSON。没有证据表明这些脚本已组成应用服务。

## 文档缺口、差异与风险

| 发现 | 对根项目的处理 |
|---|---|
| 根级入口完全缺失，旧 AGENTS 深藏子树 | 新建根 AGENTS；从根启动，显式发现适用文档 |
| 旧文档已经有明确安全规则和修订后的 16 条决策 | 原位保留；通过 REFERENCES 按主题引用，不重编号覆盖 |
| 参考规格描述未来能力，部分配置名称像已存在组件 | 根文档分开描述“当前交付”和“拟建架构”，不声称已部署 |
| 旧历史审计包含失效行号和旧 Schema 反例 | 作为历史材料使用；不将旧结论套用到当前参考代码 |
| 缺少根项目独立架构、贡献流程、任务阅读矩阵与交接状态 | 按各文档职责建立最小体系，状态集中在 P0_PLAN |
| 采集器不加 `--live` 仍会读取本机 profile/Vault | 不能称为完全离线测试；本轮仅运行安全的离线参考测试（若执行则另记） |
| 采集器 `main` 使用 `write_text`，没有拒绝已存在输出 | 不运行、不修改参考脚本；未来根采集器应增加独立输出保护和测试 |
| 旧规格的“只读取白名单偏好”与 `load_pref_snapshot` 不完全一致 | 源码先在本机解析整个 `prefs.js` 的可解析字面量，再筛选报告输出；不能将输出白名单等同读取最小化 |
| 采集器可在报告中返回 blocked/partial 而 CLI 正常结束 | 未来验收必须核对结构化结果、样本和请求，不能仅看退出码 |
| `run_audit` 未调用 `validate_registry` 或以观测锁建立运行准入 | 配置声明与真正强制执行分开；根项目未来需独立实现和测试 |
| 路径检查只是字符串规则；租约/审批校验使用合成可信对象 | 不声称已实现 OS 路径隔离、真实认证、写后对账或恢复 |
| 无 Git、根项目构建/测试/CI | 明确不适用或待实现，不编造命令；不在文档任务中建立业务代码/CI |
| 各 Agent 自动加载机制可能不同 | 核对官方文档与可执行版本，自动加载和端到端探针单独记录 |

高风险领域是未来文献/附件写入、用户笔记覆盖、计划审批与版本绑定、凭据和内容外发、Windows 实际路径、插件并发和灾难恢复。当前文档建设不执行这些操作。

## 建设计划与范围裁剪

1. 根 `AGENTS.md` 是主指令；`README.md` 说明当前状态与入口；`CLAUDE.md` 仅导入主指令。
2. `ARCHITECTURE.md` 描述当前文档组成和拟建系统边界；`docs/PROJECT_SPEC.md` 定义目标及首版边界；`docs/P0_PLAN.md` 保存任务、证据与门禁。
3. `CONTRIBUTING.md` 提供实际可运行的文档验证方式，参考测试必须单独标注来源并用 `-B` 避免改写参考缓存。
4. `docs/REFERENCES.md` 区分参考设计、参考实现和历史证据；`docs/AGENT_COMPATIBILITY.md` 区分官方机制、本机版本与未实测行为。
5. 根 `docs/adr/` 只记录新根实际采用的决策；旧决策留原位。`CHANGELOG.md` 仅记录本轮根项目文档建设，不追认历史产品版本。
6. 建立参考指纹清单及最终交付报告；之后由 tester 和 reviewer 分别验证与审查，主 Agent 核对证据。

当前不创建模块级或特殊子模块 AGENTS：根尚无业务模块。模块形成独立知识、约束或风险后再创建，并只写局部规则。不创建 `API.md`、新 Schema、业务代码、构建配置、CI 或项目 Skill：尚无根项目公开 API 和可复用且已验证的专业执行流程。首次实现公共接口时必须同步建立 API 文档与对应测试；需要代码才能强制的约束列入 P0 后续任务。

## 验证与验收计划

- 检查所有新文档的本地引用、必要导航、事实状态及指令一致性。
- 对照 [参考文件基线](2026-11-17-reference-baseline.json)，核对文件集合、大小及 SHA-256，保证参考树未变。
- 执行文档中的只读环境/文档命令；如重跑 58 项参考测试，仅报告“参考离线契约”，根项目业务测试仍为未实现。
- 根级自动加载、嵌套指令、Claude 导入、DSH 和 Lody 外部调度分别记结果；缺乏证据即写未验证。
- 不运行参考采集器、不新采私人样本、不安装依赖、不改插件设置、不创建库写授权、不做备份恢复或部署。

本阶段仅确认审计与建设范围。最终通过项、未运行项、文件清单与剩余风险以交付报告为准。
