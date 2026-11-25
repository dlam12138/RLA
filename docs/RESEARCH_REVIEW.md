# 离线科研证据核对

`research-review` 核对一篇论文的作者及机构关系、带日期的任职、通讯作者、课题组和 PI，以及有原文位置的催化与 DFT 字段。由调用者准备选定的页文本、具体断言和证据位置。核对结果保留原文、日期、身份线索、裁定与缺口。 [命令接口](../API.md#p4-离线科研证据核对) · [设计决定](adr/0013-offline-research-review.md)

## 本机输入

使用可信本机盘符目录及互异的直属文件名。JSON 使用 UTF-8 无 BOM，字段按版本校验，重复对象键会被拒绝。PDF 上限 256 MiB，页文本、案卷、每份旁证和裁定各自上限 1 MiB。PDF 的类型预检使用实读的 `%PDF-` 签名，哈希覆盖整份文件。页码和原文来自选定的离线页文本。 [P3 页文本格式](PAPER_TEXT.md#准备文件和请求) · [本机文件约束](../API.md#文件与数据边界)

| 文件 | 字段与作用 |
| --- | --- |
| 页文本 | 沿用 `rla-paper-pages-v1`。实读 PDF 的 SHA-256 和字节数须匹配 `source_sha256` 与 `source_bytes`。 |
| 案卷 | `schema` 为 `rla-research-review-case-v1`。必填 `case_id`、`paper`、`page_count`、`pdf_sha256`、`pages_sha256`、`sources`、`authors`、`units`、`groups`、`claims` 和 `evidence`。`page_count` 是从独立依据取得的物理页数，取 1–2,000。`paper` 含 `paper_id`、`title`、`publication_date`、`observed_on` 和 `as_of`。 |
| 旁证快照 | `schema` 为 `rla-research-review-source-v1`，含 `source_id`、`kind`、`provenance`、`observed_on` 和 `fragments`。种类为 `paper`、`affiliation_page`、`group_page` 或 `registry`。`provenance` 保存原始出处的稳定标识或 URL。每个片段含 `fragment_id` 与原样 `text`。 |
| 人工裁定 | `schema` 为 `rla-research-review-adjudication-v1`，含 `case_sha256`、`reviewer`、`reviewed_on` 和 `decisions`。每项裁定含案卷中的 `claim_id` 与 `decision`（`confirm` 或 `reject`）。 |

案卷中的 `sources` 逐项保存 `source_id` 和原始快照 JSON 的 `file_sha256`。通过 `--source` 选择与声明一一对应的文件，最多 32 份。快照出处与日期由提供者声明。软件从已选择的本机快照核对引文。相同出处或相同引文合并为同一组旁证，真实来源的独立性由人工复核。

用出版方 JATS 存档制作快照时，可在 `provenance` 中为同一论文版本使用统一的稳定出处标识，并保存原始存档与快照片段的对应关系。报告使用快照片段定位，同时保留 PDF 的逐页缺口。 [公开论文补验](audits/2026-11-25-p4-public-paper.md)

标识符完整匹配 `[a-z][a-z0-9_-]{0,63}`。同类对象的标识符互异，摘要由 64 位小写十六进制字符组成，日期采用有效日历日 `YYYY-MM-DD`。案卷、快照和裁定的绑定均基于实读字节，重新排版也会改变摘要。

## 关系和领域断言

`authors` 保留署名顺序。每项含 `author_id`、`name`、`kind`（`person` 或 `organization`）。`units` 项含 `unit_id` 与 `name`，`groups` 项含 `group_id` 与 `name`。同名作者沿各自标识追踪，多个单位和课题组可并存。每项断言均含 `claim_id` 和下表中的 `type`。

| `type` | 附加字段 | 核对范围 |
| --- | --- | --- |
| `authorship_affiliation` | `author_id`、`unit_id` | 该论文发表时的署名单位。页文本或论文快照可提供直接语句。 |
| `current_affiliation` | `author_id`、`unit_id`、`as_of` | 指定日期的任职。日期须和案卷的 `paper.as_of` 一致，旁证须来自机构、组或登记快照。 |
| `group_member` | `author_id`、`group_id` | 作者属于指定课题组。 |
| `group_unit` | `group_id`、`unit_id` | 具体课题组属于指定单位。 |
| `corresponding_author` | `author_id` | 该论文明示的通讯作者。 |
| `group_pi` | `author_id`、`group_id` | 指定课题组的 PI。 |
| `catalyst` | `sample_id`、`experiment_id`、`field`、`value`、`unit` | 样品和实验下的 `catalyst`、`temperature` 或 `selectivity`。无实验标识时，`experiment_id` 用 `null`。 |
| `dft` | `calculation_id`、`field`、`value`、`unit` | 指定计算的 `functional` 或 `cutoff_energy`。 |

领域值使用人工标注的原值和单位。温度、选择性和截断能检查同一行中的完整数值及紧随其后的原样单位。两者之间可有制表符或 Unicode 空格（一般类别 `Zs`），包括出版正文使用的细空格。其他字段检查完整术语，其 `unit` 填写非空标签，可用 `material` 或 `functional`。上下文归属和单位语义由人工判断。同一实验或计算的每个字段按单值处理。多产物选择性由各自的实验标识区分，相同上下文里的竞争值保留供复核。

## 引文、裁定和缺口

每项 `evidence` 提供 `evidence_id`、`claim_id`、`stance`（`support`、`oppose` 或 `clue`）、布尔值 `direct`、`location`、`identity`、`applicable_on`，及 `quote` 或 `quote_sha256`。同时提交文字和摘要时，两者须一致。引文与定位区间最长 4,096 个 Unicode 码点。

- 页内位置含 `kind: "page"`、从 1 起算的物理页码 `page`、`start` 和 `end`。快照位置含 `kind: "snapshot"`、`source_id`、`fragment_id`、`start` 和 `end`。区间为零基、含起点且排除终点，按解码后的 Unicode 码点计数，保留换行和空白。
- `identity` 含 `kind`、`id` 和 `basis`。种类为 `author`、`group`、`sample`、`experiment` 或 `calculation`，须对应断言的主体或数据上下文。依据为 `explicit_id`、`contextual` 或 `name_only`。名称线索保留原位，身份升级依赖标注的明确标识或上下文。
- `applicable_on` 指证据所述关系适用的日期，`observed_on` 记录来源的观察日期。署名单位、通讯作者和领域字段使用 `paper.publication_date`，当前任职和课题组关系使用 `paper.as_of`。适用日期须等于目标日，观察日期须在适用日当天或之后。
- 空白页计入页覆盖。缺页、失败与截断页留在 `coverage.gaps`。在截断前缀内仍可定位引文。超出已知文本的区间或引文不匹配会保留为 `unlocatable`。PDF 内容的解析质量需要独立对照。

首次执行 `report` 时可先读取 `case_sha256`，检查报告的关系、引文及缺口，再决定每项裁定。摘要覆盖规则版本、PDF、页文本、案卷和所有选定快照的文件字节。各条裁定按 `claim_id` 绑定到这份案卷。`reviewer_confirmed` 记录具备合适的直接支持、已处理相反证据及按同一摘要提交的具名确认。`review_pending` 表示具备可用支持且仍需裁定或补查。符合主体、来源种类与日期的同名反证须完成消歧，无法定位的反证须补查。证据不足的记录以 `unverified` 保留，来源分歧和竞争值以 `conflict` 保留。RLA 保存裁定的输入出处，人工负责核查原始来源及语义。

## 报告与重建

`rla-research-review-report-v1` 包含 `case_sha256`、`binding_version`、`inputs`、`paper`、`page_text`、`authors`、`units`、`groups`、`sources`、`source_origins`、`claims`、`contexts`、`evidence`、`adjudication`、`coverage`、`summary` 和 `scope`。每项引文定位及其 SHA-256 与断言结论单独保存。报告状态 `complete` 或 `partial` 针对本次声明的断言和页范围，`status_reasons` 记录留待处理的原因。

dev10 的数值核对使用 `rla-research-review-binding-v2`。已有 dev9 报告可用 dev9 重建核验。用 dev10 核对同一批输入时，先生成新报告，再按新的 `case_sha256` 提交人工裁定。

命令通过 stdout 交付 UTF-8 JSON。使用 `verify --candidate` 时，先把原始字节保存在可信目录的新文件中。重建匹配时回执包含 `status: "matched"`、`report_status` 和 `report_sha256`。匹配的部分报告返回 `1`，输入契约与文件摘要错误返回 `3`。报告和裁定可包含作者信息及源文片段，沿用选定来源的访问范围。 [退出码](../API.md#p4-离线科研证据核对)

## 合成示例

下例使用开发 wheel 对照一条合成通讯作者声明。它在专用新目录内生成用于验证摘要的合成 PDF 签名字节和页文本，先得到待审报告，再用同一案卷摘要提交一份模拟裁定。示例使用 Python 保留报告的原始字节。 [离线安装与运行解释器](../CONTRIBUTING.md#工程环境与构建)

~~~powershell
$rlaP4Root = Join-Path ([IO.Path]::GetTempPath()) ('rla-p4-' + [guid]::NewGuid().ToString('N'))
@'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

root = Path(sys.argv[1])
root.mkdir()
source = b"%PDF-1.4\n% RLA P4 digest fixture\n"
quote = "Synthetic author A is the corresponding author."
day = "2026-01-15"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def save(name, data):
    with (root / name).open("xb") as stream:
        stream.write(data)

def save_json(name, value):
    data = (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8")
    save(name, data)
    return sha(data)

save("paper.pdf", source)
page_sha = save_json("pages.json", {
    "schema": "rla-paper-pages-v1", "source_sha256": sha(source),
    "source_bytes": len(source), "parser": {"name": "synthetic", "version": "1"},
    "pages": [{"page": 1, "status": "ok", "text": quote}],
})
save_json("case.json", {
    "schema": "rla-research-review-case-v1", "case_id": "demo",
    "paper": {"paper_id": "demo-paper", "title": "Synthetic study",
              "publication_date": day, "observed_on": day, "as_of": day},
    "page_count": 1, "pdf_sha256": sha(source), "pages_sha256": page_sha,
    "sources": [], "units": [], "groups": [],
    "authors": [{"author_id": "author-a", "name": "Synthetic author A", "kind": "person"}],
    "claims": [{"claim_id": "correspondence", "type": "corresponding_author", "author_id": "author-a"}],
    "evidence": [{
        "evidence_id": "page-one", "claim_id": "correspondence", "stance": "support",
        "direct": True, "applicable_on": day, "quote": quote,
        "identity": {"kind": "author", "id": "author-a", "basis": "contextual"},
        "location": {"kind": "page", "page": 1, "start": 0, "end": len(quote)},
    }],
})
command = [sys.executable, "-I", "-B", "-m", "rla", "research-review"]
flags = ["--root", str(root), "--pdf", "paper.pdf", "--pages", "pages.json", "--case", "case.json"]

def run(action, expected_exit, *extra):
    result = subprocess.run([*command, action, *flags, *extra], capture_output=True)
    if result.returncode != expected_exit:
        raise SystemExit(result.stderr.decode("utf-8") or f"exit {result.returncode}")
    return result.stdout

preview = json.loads(run("report", 1))
save_json("review.json", {
    "schema": "rla-research-review-adjudication-v1",
    "case_sha256": preview["case_sha256"], "reviewer": "Synthetic reviewer",
    "reviewed_on": day,
    "decisions": [{"claim_id": "correspondence", "decision": "confirm"}],
})
report = run("report", 0, "--review", "review.json")
save("report.json", report)
receipt = json.loads(run("verify", 0, "--review", "review.json", "--candidate", "report.json"))
assert receipt["report_sha256"] == sha(report)
print(json.dumps(receipt, indent=2))
'@ | & $rlaRunPython -I -B - $rlaP4Root
if ($LASTEXITCODE -ne 0) { throw '科研证据核对示例失败' }
~~~
