"""Single-generator publication of versioned workbench pages.

Internal only: no CLI or server route. A caller (the local service) owns the
persistent approval, execution intent, lease, source version and the active
batch record. This module only adds a new batch below
``vault/Generated/<batch_id>/``; it never updates or deletes an earlier batch
and never writes ``vault/Handwritten`` or ``vault/Assets``.

The reviewable plan freezes the source version, the pre-write digest and text
of each corresponding page in the active batch, the exact new bytes and a
unified diff. Existing drift in the active batch (including unknown entries)
is recorded as a conflict with the actually observed digest and diff. The
plan also freezes the manifest bytes and the recovery scheme.

Publication order: create the backup and restore directories exclusively,
write both copies of the plan and the baseline proof, reconcile them byte by
byte, re-check every precondition, create the target batch directory
exclusively, write each page and read it back, write the manifest last and
read it back, then reconcile the whole publication. A failed or partial
attempt is left in place for inspection and is never repaired or overwritten
by replaying the same plan.

For a batch with an active predecessor, ``recovery.baseline`` freezes every
regular file in that predecessor as ``{"path", "sha256", "bytes"}``, including
its ``manifest.json`` and files the new batch does not regenerate. At publish
those files are read again from the still-unchanged predecessor, written
exclusively below ``backups/<batch>/baseline/`` and copied to
``restores/<batch>/baseline/`` with a read-back after every write. The first
batch keeps the original empty-baseline proof (``plan.json`` and
``baseline.json`` only). The previous batch and the hand-written tree are
never modified.

Path basis: ``changes[].path``, ``before_path`` and drift conflict paths are
Vault-relative. ``recovery`` directory paths and ``effects`` are
workspace-relative. Conflict paths under ``backups``/``restores`` are
workspace-relative and carry their own ``area``.

``previous_plan_sha256`` uses compact sorted JSON so it matches the service's
approval/lease digest (``_workbench_state.canonical_json_bytes``). Recovery
copies used by inspection remain human-readable canonical JSON.

Trust boundary: the workspace root and every participant are local and
controlled by the caller. The shared catalog helpers reject ordinary aliases,
reparse points, hard links and remote drives; this module adds plan shape,
digest, baseline, existence and target-path checks. It does not defend against
a hostile process racing the workspace, and fsync evidence does not prove
power-loss durability.
"""

from __future__ import annotations

import difflib
import hashlib
import html
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import quote

from . import _files
from ._workbench_catalog import open_workspace, read_file, validate_dir, write_new

PLAN_KIND = "rla_workbench_publish_plan"
MANIFEST_KIND = "rla_workbench_generated_manifest"
BASELINE_KIND = "rla_workbench_publish_baseline"
SCHEMA_VERSION = 1
RECOVERY_SCHEME = "exclusive-new-batch-v1"

VAULT_DIR = "vault"
GENERATED_DIR = "Generated"
BACKUP_ROOT = "backups"
RESTORE_ROOT = "restores"
DASHBOARD_NAME = "Dashboard.md"
MANIFEST_NAME = "manifest.json"
RECOVERY_PLAN_NAME = "plan.json"
RECOVERY_BASELINE_NAME = "baseline.json"
BASELINE_SUBDIR = "baseline"

MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_FILES = 4096
MAX_OBSERVED_BYTES = 16 * 1024 * 1024
MAX_CONFLICT_DIFF_BYTES = 256 * 1024
MAX_CHANGE_DIFF_BYTES = 4 * 1024 * 1024
MAX_PLAN_BYTES = 64 * 1024 * 1024

_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_BATCH_RE = re.compile(r"[0-9a-f]{32}")
_SAFE_PAPER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}")

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

_STATUS_LABELS = {
    "available": "可用",
    "missing": "缺失",
    "unavailable": "不可用",
    "not_expected": "未预设",
}
_ROLE_LABELS = {
    "original": "原文",
    "translation": "译文",
    "supplement": "补充材料",
}
_MARKDOWN_ESCAPES = "\\`*_{}[]()#!|~<>"


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _plan_digest(value: object) -> str:
    """Digest a plan the way the service does for approval and lease checks."""

    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return _digest(payload)


def _is_hex64(value: object) -> bool:
    return isinstance(value, str) and _HEX64_RE.fullmatch(value) is not None


def _hex64(value: object, code: str) -> str:
    if not _is_hex64(value):
        raise ValueError(code)
    return value


def _batch_id(value: object) -> str:
    if not isinstance(value, str) or _BATCH_RE.fullmatch(value) is None:
        raise ValueError("batch_invalid")
    return value


def _optional_hex64(value: object, code: str) -> str | None:
    if value is None:
        return None
    return _hex64(value, code)


def _workspace_root(root: Path) -> Path:
    """Validate the initialized workspace and the directories used here."""

    try:
        path = Path(root)
    except TypeError as exc:
        raise ValueError("invalid_root") from exc
    path = validate_dir(path)
    open_workspace(path)
    vault = validate_dir(path / VAULT_DIR)
    validate_dir(vault / GENERATED_DIR)
    validate_dir(path / BACKUP_ROOT)
    validate_dir(path / RESTORE_ROOT)
    return path


def _validate_vault_path(value: object, code: str) -> str:
    """Reject anything that is not one literal Vault-relative path."""

    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError(code)
    if "\x00" in value or "\\" in value or ":" in value or value.startswith("/"):
        raise ValueError(code)
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(code)
    for part in parts:
        try:
            _files.validate_child_name(part)
        except (_files.PathUsageError, ValueError, OSError) as exc:
            raise ValueError(code) from exc
    return value


def _batch_file_name(path: object, batch: str) -> str:
    prefix = f"{GENERATED_DIR}/{batch}/"
    if not isinstance(path, str) or not path.startswith(prefix):
        raise ValueError("plan_invalid")
    name = path[len(prefix) :]
    if "/" in name:
        raise ValueError("plan_invalid")
    _validate_vault_path(name, "plan_invalid")
    return name


def _baseline_name(entry: dict) -> str:
    return entry["path"].rsplit("/", 1)[-1]


def _paper_file_name(paper_id: str) -> str:
    if _SAFE_PAPER_ID.fullmatch(paper_id) is not None:
        return f"Paper-{paper_id}.md"
    return f"Paper-{_digest(paper_id.encode('utf-8'))}.md"


def _category_file_name(name: str) -> str:
    return f"Category-{_digest(name.encode('utf-8'))}.md"


def _clean(text: str) -> str:
    joined = " ".join(text.splitlines())
    return "".join(
        character
        for character in joined
        if (ord(character) >= 32 and ord(character) != 127) or character == "\t"
    ).replace("\t", " ")


def _literal(value: str | None, fallback: str = "（未提供）") -> str:
    """Render dynamic text as one literal Markdown/HTML-safe value."""

    if value is None:
        return fallback
    text = html.escape(_clean(value), quote=False)
    for character in _MARKDOWN_ESCAPES:
        text = text.replace(character, "\\" + character)
    return text or fallback


def _link(label: str, target: str) -> str:
    return f"[{label}](<{target}>)"


def _internal_target(name: str) -> str:
    return quote(name, safe="")


def _vault_link_target(vault_path: str) -> str:
    return "../../" + "/".join(quote(part, safe="") for part in vault_path.split("/"))


def _status_label(status: str) -> str:
    return _STATUS_LABELS.get(status, _literal(status))


def _role_label(role: str) -> str:
    return _ROLE_LABELS.get(role, _literal(role))


def _full_diff(before: str, after: str, before_label: str, after_label: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=before_label,
            tofile=after_label,
            lineterm="\n",
        )
    )


def _bounded_diff(before: str, after: str, before_label: str, after_label: str) -> str:
    return _full_diff(before, after, before_label, after_label)[:MAX_CONFLICT_DIFF_BYTES]


def _decode_for_display(payload: bytes) -> str:
    return payload.decode("utf-8", errors="replace")


def _plain_directory(path: Path) -> bool:
    try:
        _files._directory_stat(str(path))
    except (_files.PathUsageError, OSError, ValueError):
        return False
    return True


def _read_observed(path: Path, limit: int) -> tuple[bytes | None, str | None]:
    """Return ``(bytes, reason)`` with reason None, missing, unreadable or oversized."""

    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "unreadable"
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        return None, "unreadable"
    if not stat.S_ISREG(info.st_mode):
        return None, "unreadable"
    try:
        data = read_file(path, limit + 1)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError):
        return None, "unreadable"
    if len(data) > limit:
        return None, "oversized"
    return data, None


def _conflict(
    path: str,
    area: str,
    kind: str,
    expected_sha256: str | None,
    observed_sha256: str | None,
    diff: str,
) -> dict:
    return {
        "path": path,
        "area": area,
        "kind": kind,
        "expected_sha256": expected_sha256,
        "observed_sha256": observed_sha256,
        "diff": diff,
    }


def _sorted_conflicts(conflicts: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for item in conflicts:
        key = (
            item.get("area"),
            item.get("path"),
            item.get("kind"),
            item.get("expected_sha256"),
            item.get("observed_sha256"),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return sorted(
        unique,
        key=lambda item: (
            str(item.get("area")),
            str(item.get("path")),
            str(item.get("kind")),
        ),
    )


def _snapshot_text(value: object, code: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(code)
    return value


def _snapshot_bool(value: object, code: str) -> bool:
    if type(value) is not bool:
        raise ValueError(code)
    return value


def _validate_note(note: object) -> dict | None:
    if note is None:
        return None
    if not isinstance(note, dict):
        raise ValueError("snapshot_invalid")
    path = _snapshot_text(note.get("path"), "snapshot_invalid")
    if path is not None:
        _validate_vault_path(path, "snapshot_invalid")
    status = note.get("status")
    if not isinstance(status, str) or not status:
        raise ValueError("snapshot_invalid")
    sha256 = note.get("sha256")
    if sha256 is not None and not _is_hex64(sha256):
        raise ValueError("snapshot_invalid")
    return note


def _validate_attachment(item: object) -> dict:
    if not isinstance(item, dict):
        raise ValueError("snapshot_invalid")
    role = item.get("role")
    if not isinstance(role, str) or not role:
        raise ValueError("snapshot_invalid")
    path = _snapshot_text(item.get("path"), "snapshot_invalid")
    if path is not None:
        _validate_vault_path(path, "snapshot_invalid")
    status = item.get("status")
    if not isinstance(status, str) or not status:
        raise ValueError("snapshot_invalid")
    sha256 = item.get("sha256")
    if sha256 is not None and not _is_hex64(sha256):
        raise ValueError("snapshot_invalid")
    size = item.get("bytes")
    if size is not None and (type(size) is not int or size < 0):
        raise ValueError("snapshot_invalid")
    return item


def _validated_snapshot(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("snapshot_invalid")
    _hex64(value.get("version"), "snapshot_invalid")

    source = value.get("source")
    if not isinstance(source, dict):
        raise ValueError("snapshot_invalid")
    _hex64(source.get("sha256"), "snapshot_invalid")
    _hex64(source.get("manifest_sha256"), "snapshot_invalid")
    _snapshot_text(source.get("label"), "snapshot_invalid")

    counts = value.get("counts")
    if not isinstance(counts, dict):
        raise ValueError("snapshot_invalid")
    for key in ("papers", "notes", "attachments"):
        if type(counts.get(key)) is not int or counts[key] < 0:
            raise ValueError("snapshot_invalid")

    categories = value.get("categories")
    if not isinstance(categories, list):
        raise ValueError("snapshot_invalid")
    category_names: set[str] = set()
    for category in categories:
        if not isinstance(category, dict):
            raise ValueError("snapshot_invalid")
        name = category.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("snapshot_invalid")
        if name in category_names:
            raise ValueError("snapshot_invalid")
        category_names.add(name)
        ids = category.get("paper_ids")
        if not isinstance(ids, list) or any(not isinstance(item, str) or not item for item in ids):
            raise ValueError("snapshot_invalid")
        if len(set(ids)) != len(ids):
            raise ValueError("snapshot_invalid")

    papers = value.get("papers")
    if not isinstance(papers, list):
        raise ValueError("snapshot_invalid")
    paper_by_id: dict[str, dict] = {}
    for paper in papers:
        if not isinstance(paper, dict):
            raise ValueError("snapshot_invalid")
        paper_id = paper.get("id")
        if not isinstance(paper_id, str) or not paper_id:
            raise ValueError("snapshot_invalid")
        if paper_id in paper_by_id:
            raise ValueError("snapshot_invalid")
        paper_by_id[paper_id] = paper
        for key in ("title", "authors", "year", "doi", "citation_key", "type"):
            _snapshot_text(paper.get(key), "snapshot_invalid")
        names = paper.get("categories")
        if not isinstance(names, list) or any(not isinstance(item, str) or not item for item in names):
            raise ValueError("snapshot_invalid")
        if len(set(names)) != len(names):
            raise ValueError("snapshot_invalid")
        if any(name not in category_names for name in names):
            raise ValueError("snapshot_invalid")
        _validate_note(paper.get("note"))
        attachments = paper.get("attachments")
        if not isinstance(attachments, list):
            raise ValueError("snapshot_invalid")
        for item in attachments:
            _validate_attachment(item)
        provenance = paper.get("provenance")
        if provenance is not None:
            if not isinstance(provenance, dict):
                raise ValueError("snapshot_invalid")
            export_sha = provenance.get("export_sha256")
            if export_sha is not None and not _is_hex64(export_sha):
                raise ValueError("snapshot_invalid")
            index = provenance.get("index")
            if index is not None and (type(index) is not int or index < 0):
                raise ValueError("snapshot_invalid")
        _snapshot_bool(paper.get("partial"), "snapshot_invalid")

    for category in categories:
        for paper_id in category["paper_ids"]:
            paper = paper_by_id.get(paper_id)
            if paper is None or category["name"] not in paper["categories"]:
                raise ValueError("snapshot_invalid")
    for paper in papers:
        for name in paper["categories"]:
            category = next(item for item in categories if item["name"] == name)
            if paper["id"] not in category["paper_ids"]:
                raise ValueError("snapshot_invalid")

    return value


def _note_cell(note: dict | None) -> str:
    if note is None:
        return "未记录"
    status = note["status"]
    path = note.get("path")
    if status == "available" and path is not None:
        return _link("可用", _vault_link_target(path))
    return _status_label(status)


def _attachment_cell(paper: dict, role: str) -> str:
    matches = [item for item in paper["attachments"] if item.get("role") == role]
    if not matches:
        return "未记录"
    cells = []
    for item in matches:
        status = item["status"]
        path = item.get("path")
        if status == "available" and path is not None:
            cells.append(_link("可用", _vault_link_target(path)))
        else:
            cells.append(_status_label(status))
    return "、".join(cells)


def _provenance_text(paper: dict) -> str:
    provenance = paper.get("provenance")
    if not isinstance(provenance, dict):
        return "（未提供）"
    export_sha = provenance.get("export_sha256")
    index = provenance.get("index")
    parts = []
    if _is_hex64(export_sha):
        parts.append(f"导出 `{export_sha}`")
    if type(index) is int:
        parts.append(f"记录索引 {index}")
    return "，".join(parts) if parts else "（未提供）"


def _paper_status(paper: dict) -> str:
    return "部分结果" if paper["partial"] else "完整"


def _render_dashboard(
    snapshot: dict,
    batch: str,
    paper_files: dict[str, str],
    category_files: dict[str, str],
) -> str:
    source = snapshot["source"]
    counts = snapshot["counts"]
    partial = any(paper["partial"] for paper in snapshot["papers"])
    category_rows = []
    for category in snapshot["categories"]:
        name = category["name"]
        category_rows.append(
            f"| {_link(_literal(name), _internal_target(category_files[name]))} "
            f"| {len(category['paper_ids'])} |"
        )
    if not category_rows:
        category_rows.append("| （无分类） | 0 |")

    paper_rows = []
    for paper in snapshot["papers"]:
        categories = "、".join(
            _link(_literal(name), _internal_target(category_files[name]))
            for name in paper["categories"]
        )
        if not categories:
            categories = "（无分类）"
        paper_rows.append(
            "| "
            + " | ".join(
                (
                    _link(
                        _literal(paper.get("title"), "（未提供标题）"),
                        _internal_target(paper_files[paper["id"]]),
                    ),
                    _literal(paper.get("authors")),
                    _literal(paper.get("year")),
                    categories,
                    _attachment_cell(paper, "original"),
                    _attachment_cell(paper, "translation"),
                    _attachment_cell(paper, "supplement"),
                    _note_cell(paper.get("note")),
                    _paper_status(paper),
                )
            )
            + " |"
        )

    lines = [
        "# RLA 文献工作台",
        "",
        f"- 来源：{_literal(source.get('label'), '（未提供）')}",
        f"- 来源摘要：`{source['sha256']}`",
        f"- 清单摘要：`{source['manifest_sha256']}`",
        f"- 快照版本：`{snapshot['version']}`",
        f"- 生成批次：`{batch}`",
        f"- 论文：{counts['papers']}",
        f"- 笔记：{counts['notes']}",
        f"- 附件：{counts['attachments']}",
        f"- 部分结果：{'是' if partial else '否'}",
        "",
        "## 分类",
        "",
        "| 分类 | 论文数 |",
        "| --- | --- |",
        *category_rows,
        "",
        "## 文献",
        "",
        "| 标题 | 作者 | 年份 | 分类 | 原文 | 译文 | 补充材料 | 手写笔记 | 状态 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        *paper_rows,
        "",
    ]
    return "\n".join(lines)


def _render_category(
    category: dict,
    paper_by_id: dict[str, dict],
    paper_files: dict[str, str],
) -> str:
    rows = []
    for paper_id in category["paper_ids"]:
        paper = paper_by_id[paper_id]
        rows.append(
            "| "
            + " | ".join(
                (
                    _link(
                        _literal(paper.get("title"), "（未提供标题）"),
                        _internal_target(paper_files[paper_id]),
                    ),
                    _literal(paper.get("authors")),
                    _literal(paper.get("year")),
                    _paper_status(paper),
                )
            )
            + " |"
        )
    if not rows:
        rows.append("| （本分类暂无文献） |  |  |  |")
    lines = [
        f"# 分类：{_literal(category['name'])}",
        "",
        _link("返回 Dashboard", _internal_target(DASHBOARD_NAME)),
        "",
        "| 标题 | 作者 | 年份 | 状态 |",
        "| --- | --- | --- | --- |",
        *rows,
        "",
    ]
    return "\n".join(lines)


def _render_paper(
    paper: dict,
    category_files: dict[str, str],
) -> str:
    categories = "、".join(
        _link(_literal(name), _internal_target(category_files[name]))
        for name in paper["categories"]
    )
    if not categories:
        categories = "（无分类）"

    note = paper.get("note")
    if note is None:
        note_lines = ["- （未记录手写笔记）"]
    else:
        status = note["status"]
        path = note.get("path")
        if status == "available" and path is not None:
            note_lines = [
                f"- {_link('打开手写笔记', _vault_link_target(path))}"
                f"（{_status_label(status)}）"
            ]
        else:
            note_lines = [f"- 手写笔记：{_status_label(status)}"]

    attachment_lines = []
    if not paper["attachments"]:
        attachment_lines.append("- （未记录附件）")
    for item in paper["attachments"]:
        role = _role_label(item["role"])
        status = item["status"]
        path = item.get("path")
        if status == "available" and path is not None:
            attachment_lines.append(
                f"- {role}：{_link('打开文件', _vault_link_target(path))}"
                f"（{_status_label(status)}）"
            )
        else:
            attachment_lines.append(f"- {role}：{_status_label(status)}")

    lines = [
        f"# {_literal(paper.get('title'), '（未提供标题）')}",
        "",
        "| 字段 | 值 |",
        "| --- | --- |",
        f"| 类型 | {_literal(paper.get('type'))} |",
        f"| 作者 | {_literal(paper.get('authors'))} |",
        f"| 年份 | {_literal(paper.get('year'))} |",
        f"| DOI | {_literal(paper.get('doi'))} |",
        f"| 引用键 | {_literal(paper.get('citation_key'))} |",
        f"| 分类 | {categories} |",
        f"| 出处 | {_provenance_text(paper)} |",
        f"| 状态 | {_paper_status(paper)} |",
        "",
        _link("返回 Dashboard", _internal_target(DASHBOARD_NAME)),
        "",
        "## 文件",
        "",
        "### 手写笔记",
        "",
        *note_lines,
        "",
        "### 附件",
        "",
        *attachment_lines,
        "",
    ]
    return "\n".join(lines)


def _render_documents(snapshot: dict, batch: str) -> list[tuple[str, str]]:
    paper_files: dict[str, str] = {}
    for paper in snapshot["papers"]:
        paper_files[paper["id"]] = _paper_file_name(paper["id"])
    category_files: dict[str, str] = {}
    for category in snapshot["categories"]:
        category_files[category["name"]] = _category_file_name(category["name"])
    if len(set(paper_files.values())) != len(paper_files):
        raise ValueError("snapshot_invalid")
    if len(set(category_files.values())) != len(category_files):
        raise ValueError("snapshot_invalid")
    if set(paper_files.values()) & set(category_files.values()):
        raise ValueError("snapshot_invalid")

    paper_by_id = {paper["id"]: paper for paper in snapshot["papers"]}
    documents: list[tuple[str, str]] = [
        (DASHBOARD_NAME, _render_dashboard(snapshot, batch, paper_files, category_files))
    ]
    for category in snapshot["categories"]:
        documents.append(
            (
                category_files[category["name"]],
                _render_category(category, paper_by_id, paper_files),
            )
        )
    for paper in snapshot["papers"]:
        documents.append((paper_files[paper["id"]], _render_paper(paper, category_files)))
    return documents


def _manifest_content(plan: dict) -> dict:
    files = sorted(
        (
            {
                "path": change["path"],
                "sha256": change["after_sha256"],
                "bytes": len(change["after"].encode("utf-8")),
            }
            for change in plan["changes"]
        ),
        key=lambda item: item["path"],
    )
    return {
        "kind": MANIFEST_KIND,
        "schema_version": SCHEMA_VERSION,
        "batch_id": plan["batch_id"],
        "source_version": plan["source_version"],
        "previous_batch": plan["previous_batch"],
        "files": files,
    }


def _manifest_bytes(plan: dict) -> bytes:
    return _canonical(_manifest_content(plan))


def _baseline_document(plan: dict) -> dict:
    return {
        "kind": BASELINE_KIND,
        "schema_version": SCHEMA_VERSION,
        "batch_id": plan["batch_id"],
        "source_version": plan["source_version"],
        "previous_batch": plan["previous_batch"],
        "target_dir": plan["recovery"]["target_dir"],
        "entries": plan["recovery"]["baseline"],
    }


def _rollback_text(
    previous_batch: str | None, batch: str, entries: list[dict]
) -> str:
    if previous_batch is None:
        return (
            "仅新增批次；此前无活动批次，恢复证明记录空基线。"
            "任何删除、移动、覆盖或迁移操作须另行取得具体授权。"
        )
    count = len(entries)
    if count == 0:
        return (
            f"仅新增批次；活动批次 {previous_batch} 当前没有可读取的基线文件，"
            "恢复证据不完整，须重新核对。"
            "此前批次与手写内容保持原样；任何删除、移动、覆盖或迁移操作须另行取得具体授权。"
        )
    has_manifest = any(
        _baseline_name(entry) == MANIFEST_NAME for entry in entries
    )
    manifest_note = (
        "（含其 manifest）" if has_manifest else "（未包含 manifest，恢复证据不完整）"
    )
    return (
        f"仅新增批次；回退摘要基于活动批次 {previous_batch} 的 {count} 个文件"
        f"{manifest_note}的冻结摘要与独立恢复副本 "
        f"{BACKUP_ROOT}/{batch}/{BASELINE_SUBDIR}、"
        f"{RESTORE_ROOT}/{batch}/{BASELINE_SUBDIR}。"
        "此前批次与手写内容保持原样；任何删除、移动、覆盖或迁移操作须另行取得具体授权。"
    )


def _recovery_files(plan: dict) -> dict[str, bytes]:
    return {
        RECOVERY_PLAN_NAME: _canonical(plan),
        RECOVERY_BASELINE_NAME: _canonical(_baseline_document(plan)),
    }


def _validate_conflict(item: object) -> dict:
    if not isinstance(item, dict):
        raise ValueError("plan_invalid")
    path = _validate_vault_path(item.get("path"), "plan_invalid")
    if not path.startswith(f"{GENERATED_DIR}/"):
        raise ValueError("plan_invalid")
    area = item.get("area", "generated")
    if not isinstance(area, str) or not area:
        raise ValueError("plan_invalid")
    kind = item.get("kind")
    if not isinstance(kind, str) or not kind:
        raise ValueError("plan_invalid")
    _optional_hex64(item.get("expected_sha256"), "plan_invalid")
    _optional_hex64(item.get("observed_sha256"), "plan_invalid")
    diff = item.get("diff")
    if not isinstance(diff, str) or len(diff) > MAX_CONFLICT_DIFF_BYTES:
        raise ValueError("plan_invalid")
    return item


def _validated_plan(value: object) -> dict:
    if (
        not isinstance(value, dict)
        or value.get("kind") != PLAN_KIND
        or value.get("schema_version") != SCHEMA_VERSION
    ):
        raise ValueError("plan_invalid")
    batch = _batch_id(value.get("batch_id"))
    _hex64(value.get("source_version"), "plan_invalid")
    previous_batch = value.get("previous_batch")
    if previous_batch is not None:
        _batch_id(previous_batch)
    _optional_hex64(value.get("previous_plan_sha256"), "plan_invalid")

    changes = value.get("changes")
    if not isinstance(changes, list) or not changes or len(changes) > MAX_FILES:
        raise ValueError("plan_invalid")
    paths: set[str] = set()
    total = 0
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("plan_invalid")
        path = change.get("path")
        name = _batch_file_name(path, batch)
        if name == MANIFEST_NAME or path in paths:
            raise ValueError("plan_invalid")
        paths.add(path)
        before_path = change.get("before_path")
        if before_path is not None:
            _validate_vault_path(before_path, "plan_invalid")
            if before_path.startswith(f"{GENERATED_DIR}/{batch}/"):
                raise ValueError("plan_invalid")
        before = change.get("before")
        if before is not None and not isinstance(before, str):
            raise ValueError("plan_invalid")
        after = change.get("after")
        if not isinstance(after, str):
            raise ValueError("plan_invalid")
        after_bytes = after.encode("utf-8")
        if len(after_bytes) > MAX_FILE_BYTES:
            raise ValueError("plan_invalid")
        total += len(after_bytes)
        if total > MAX_TOTAL_BYTES:
            raise ValueError("plan_invalid")
        if change.get("after_sha256") != _digest(after_bytes):
            raise ValueError("plan_invalid")
        before_sha = change.get("before_sha256")
        if before_sha is not None:
            _hex64(before_sha, "plan_invalid")
        if before_path is None and (before is not None or before_sha is not None):
            raise ValueError("plan_invalid")
        before_label = before_path if before_path is not None else "/dev/null"
        expected_diff = _full_diff(before or "", after, before_label, path)
        if len(expected_diff) > MAX_CHANGE_DIFF_BYTES or change.get("diff") != expected_diff:
            raise ValueError("plan_invalid")

    conflicts = value.get("conflicts")
    if not isinstance(conflicts, list):
        raise ValueError("plan_invalid")
    for conflict in conflicts:
        _validate_conflict(conflict)

    recovery = value.get("recovery")
    if not isinstance(recovery, dict):
        raise ValueError("plan_invalid")
    expected_dirs = {
        "target_dir": f"{GENERATED_DIR}/{batch}",
        "backup_dir": f"{BACKUP_ROOT}/{batch}",
        "restore_dir": f"{RESTORE_ROOT}/{batch}",
    }
    if recovery.get("scheme") != RECOVERY_SCHEME:
        raise ValueError("plan_invalid")
    for key, expected in expected_dirs.items():
        if recovery.get(key) != expected:
            raise ValueError("plan_invalid")
    baseline = recovery.get("baseline")
    if not isinstance(baseline, list) or len(baseline) > MAX_FILES:
        raise ValueError("plan_invalid")
    if previous_batch is None:
        if baseline:
            raise ValueError("plan_invalid")
    else:
        if not baseline and not conflicts:
            raise ValueError("recovery_baseline_missing")
        prefix = f"{GENERATED_DIR}/{previous_batch}/"
        baseline_paths: set[str] = set()
        baseline_bytes = 0
        for entry in baseline:
            if not isinstance(entry, dict):
                raise ValueError("plan_invalid")
            path = _validate_vault_path(entry.get("path"), "plan_invalid")
            if not path.startswith(prefix) or path in baseline_paths:
                raise ValueError("plan_invalid")
            name = path[len(prefix) :]
            if not name or "/" in name:
                raise ValueError("plan_invalid")
            baseline_paths.add(path)
            _hex64(entry.get("sha256"), "plan_invalid")
            size = entry.get("bytes")
            if type(size) is not int or size < 0:
                raise ValueError("plan_invalid")
            baseline_bytes += size
            if baseline_bytes > MAX_TOTAL_BYTES:
                raise ValueError("plan_invalid")
    if not isinstance(recovery.get("rollback"), str):
        raise ValueError("plan_invalid")

    manifest = value.get("manifest")
    if not isinstance(manifest, dict):
        raise ValueError("plan_invalid")
    expected_path = f"{GENERATED_DIR}/{batch}/{MANIFEST_NAME}"
    if manifest.get("path") != expected_path:
        raise ValueError("plan_invalid")
    content = manifest.get("content")
    if not isinstance(content, dict) or content != _manifest_content(value):
        raise ValueError("plan_invalid")
    manifest_bytes = _canonical(content)
    if manifest.get("bytes") != len(manifest_bytes) or manifest.get("sha256") != _digest(manifest_bytes):
        raise ValueError("plan_invalid")

    if len(_canonical(value)) > MAX_PLAN_BYTES:
        raise ValueError("plan_invalid")
    return value


def _previous_files(active_plan: dict | None) -> dict[str, str]:
    if active_plan is None:
        return {}
    result = {}
    for change in active_plan["changes"]:
        name = _batch_file_name(change["path"], active_plan["batch_id"])
        result[name] = change["path"]
    return result


def _inventory_baseline(base: Path, active_plan: dict) -> list[dict]:
    """Freeze every readable file that is actually present in the active batch."""

    batch = active_plan["batch_id"]
    batch_dir = base / VAULT_DIR / GENERATED_DIR / batch
    if not os.path.lexists(batch_dir) or not _plain_directory(batch_dir):
        return []
    try:
        names = sorted(entry.name for entry in os.scandir(batch_dir))
    except OSError:
        return []
    entries = []
    total = 0
    for name in names:
        data, _reason = _read_observed(batch_dir / name, MAX_OBSERVED_BYTES)
        if data is None:
            continue
        path = f"{GENERATED_DIR}/{batch}/{name}"
        _validate_vault_path(path, "recovery_baseline_invalid")
        total += len(data)
        if len(entries) >= MAX_FILES or total > MAX_TOTAL_BYTES:
            raise ValueError("recovery_baseline_too_large")
        entries.append({"path": path, "sha256": _digest(data), "bytes": len(data)})
    return entries


def _drift_conflicts(base: Path, active_plan: dict) -> list[dict]:
    batch = active_plan["batch_id"]
    generated = base / VAULT_DIR / GENERATED_DIR
    batch_dir = generated / batch
    expected: dict[str, bytes] = {
        change["path"]: change["after"].encode("utf-8")
        for change in active_plan["changes"]
    }
    expected[active_plan["manifest"]["path"]] = _manifest_bytes(active_plan)

    if not os.path.lexists(batch_dir):
        conflicts = []
        for path in sorted(expected):
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "missing",
                    _digest(expected[path]),
                    None,
                    _bounded_diff(_decode_for_display(expected[path]), "", path, "/dev/null"),
                )
            )
        return conflicts
    if not _plain_directory(batch_dir):
        return [_conflict(f"{GENERATED_DIR}/{batch}", "generated", "boundary", None, None, "")]

    try:
        entries = {entry.name: entry for entry in os.scandir(batch_dir)}
    except OSError:
        return [_conflict(f"{GENERATED_DIR}/{batch}", "generated", "boundary", None, None, "")]

    by_name = {path.rsplit("/", 1)[-1]: (path, data) for path, data in expected.items()}
    conflicts = []
    for name in sorted(entries):
        path, wanted = by_name.get(name, (None, None))
        entry_path = batch_dir / name
        data, reason = _read_observed(entry_path, MAX_OBSERVED_BYTES)
        if path is None:
            observed = _digest(data) if data is not None else None
            conflicts.append(
                _conflict(
                    f"{GENERATED_DIR}/{batch}/{name}",
                    "generated",
                    "unknown" if data is not None else "unreadable",
                    None,
                    observed,
                    _bounded_diff("", _decode_for_display(data), "/dev/null", name)
                    if data is not None
                    else "",
                )
            )
            continue
        expected_sha = _digest(wanted)
        if reason is not None:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "missing" if reason == "missing" else "unreadable",
                    expected_sha,
                    None,
                    _bounded_diff(_decode_for_display(wanted), "", path, "/dev/null")
                    if reason == "missing"
                    else "",
                )
            )
            continue
        if data != wanted:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "modified",
                    expected_sha,
                    _digest(data),
                    _bounded_diff(
                        _decode_for_display(wanted),
                        _decode_for_display(data),
                        path,
                        path,
                    ),
                )
            )
    for name, (path, wanted) in by_name.items():
        if name not in entries:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "missing",
                    _digest(wanted),
                    None,
                    _bounded_diff(_decode_for_display(wanted), "", path, "/dev/null"),
                )
            )
    return _sorted_conflicts(conflicts)


def inspect_drift(root: Path, active_plan: dict | None) -> list[dict]:
    """Return actual drift conflicts for the active batch, or an empty list."""

    base = _workspace_root(root)
    if active_plan is None:
        return []
    return _drift_conflicts(base, _validated_plan(active_plan))


def _generated_inspection(base: Path, plan: dict) -> tuple[list[dict], list[str]]:
    batch = plan["batch_id"]
    batch_dir = base / VAULT_DIR / GENERATED_DIR / batch
    expected: dict[str, bytes] = {
        change["path"]: change["after"].encode("utf-8")
        for change in plan["changes"]
    }
    expected[plan["manifest"]["path"]] = _manifest_bytes(plan)

    if not os.path.lexists(batch_dir):
        conflicts = []
        for path in sorted(expected):
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "missing",
                    _digest(expected[path]),
                    None,
                    _bounded_diff(_decode_for_display(expected[path]), "", path, "/dev/null"),
                )
            )
        return _sorted_conflicts(conflicts), []
    if not _plain_directory(batch_dir):
        return [_conflict(f"{GENERATED_DIR}/{batch}", "generated", "boundary", None, None, "")], []

    try:
        entries = {entry.name: entry for entry in os.scandir(batch_dir)}
    except OSError:
        return [_conflict(f"{GENERATED_DIR}/{batch}", "generated", "boundary", None, None, "")], []

    by_name = {path.rsplit("/", 1)[-1]: (path, data) for path, data in expected.items()}
    conflicts = []
    effects = []
    for name in sorted(entries):
        path, wanted = by_name.get(name, (None, None))
        data, reason = _read_observed(batch_dir / name, MAX_OBSERVED_BYTES)
        if path is None:
            conflicts.append(
                _conflict(
                    f"{GENERATED_DIR}/{batch}/{name}",
                    "generated",
                    "unknown" if data is not None else "unreadable",
                    None,
                    _digest(data) if data is not None else None,
                    _bounded_diff("", _decode_for_display(data), "/dev/null", name)
                    if data is not None
                    else "",
                )
            )
            continue
        expected_sha = _digest(wanted)
        if reason is not None:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "missing" if reason == "missing" else "unreadable",
                    expected_sha,
                    None,
                    _bounded_diff(_decode_for_display(wanted), "", path, "/dev/null")
                    if reason == "missing"
                    else "",
                )
            )
            continue
        effects.append(f"{VAULT_DIR}/{path}")
        if data != wanted:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "modified",
                    expected_sha,
                    _digest(data),
                    _bounded_diff(
                        _decode_for_display(wanted),
                        _decode_for_display(data),
                        path,
                        path,
                    ),
                )
            )
    for name, (path, wanted) in by_name.items():
        if name not in entries:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "missing",
                    _digest(wanted),
                    None,
                    _bounded_diff(_decode_for_display(wanted), "", path, "/dev/null"),
                )
            )
    return _sorted_conflicts(conflicts), sorted(effects)


def _recovery_inspection(base: Path, plan: dict) -> list[dict]:
    batch = plan["batch_id"]
    wanted = _recovery_files(plan)
    baseline = plan["recovery"]["baseline"]
    baseline_by_name = {_baseline_name(entry): entry for entry in baseline}
    conflicts = []
    for area, root_name in ((BACKUP_ROOT, BACKUP_ROOT), (RESTORE_ROOT, RESTORE_ROOT)):
        dir_path = base / root_name / batch
        area_label = area
        if not os.path.lexists(dir_path):
            conflicts.append(
                _conflict(f"{area}/{batch}", area_label, "recovery_missing", None, None, "")
            )
            continue
        if not _plain_directory(dir_path):
            conflicts.append(
                _conflict(f"{area}/{batch}", area_label, "boundary", None, None, "")
            )
            continue
        try:
            names = sorted(entry.name for entry in os.scandir(dir_path))
        except OSError:
            conflicts.append(
                _conflict(f"{area}/{batch}", area_label, "boundary", None, None, "")
            )
            continue
        for name in names:
            path = f"{area}/{batch}/{name}"
            if baseline and name == BASELINE_SUBDIR:
                continue
            if name not in wanted:
                data, reason = _read_observed(dir_path / name, MAX_OBSERVED_BYTES)
                conflicts.append(
                    _conflict(
                        path,
                        area_label,
                        "unknown" if data is not None else "unreadable",
                        None,
                        _digest(data) if data is not None else None,
                        "",
                    )
                )
                continue
            expected = wanted[name]
            data, reason = _read_observed(dir_path / name, len(expected) + 1)
            expected_sha = _digest(expected)
            if reason is not None:
                conflicts.append(
                    _conflict(
                        path,
                        area_label,
                        "missing" if reason == "missing" else "unreadable",
                        expected_sha,
                        None,
                        "",
                    )
                )
            elif data != expected:
                conflicts.append(
                    _conflict(
                        path,
                        area_label,
                        "modified",
                        expected_sha,
                        _digest(data),
                        _bounded_diff(
                            _decode_for_display(expected),
                            _decode_for_display(data),
                            path,
                            path,
                        ),
                    )
                )
        for name, expected in wanted.items():
            if name not in names:
                conflicts.append(
                    _conflict(
                        f"{area}/{batch}/{name}",
                        area_label,
                        "missing",
                        _digest(expected),
                        None,
                        "",
                    )
                )
        if not baseline:
            continue
        subdir = dir_path / BASELINE_SUBDIR
        subpath = f"{area}/{batch}/{BASELINE_SUBDIR}"
        if not os.path.lexists(subdir):
            conflicts.append(_conflict(subpath, area_label, "missing", None, None, ""))
            continue
        if not _plain_directory(subdir):
            conflicts.append(_conflict(subpath, area_label, "boundary", None, None, ""))
            continue
        try:
            sub_names = sorted(entry.name for entry in os.scandir(subdir))
        except OSError:
            conflicts.append(_conflict(subpath, area_label, "boundary", None, None, ""))
            continue
        for name in sub_names:
            path = f"{subpath}/{name}"
            entry = baseline_by_name.get(name)
            if entry is None:
                data, reason = _read_observed(subdir / name, MAX_OBSERVED_BYTES)
                conflicts.append(
                    _conflict(
                        path,
                        area_label,
                        "unknown" if data is not None else "unreadable",
                        None,
                        _digest(data) if data is not None else None,
                        "",
                    )
                )
                continue
            expected_sha = entry["sha256"]
            data, reason = _read_observed(subdir / name, MAX_OBSERVED_BYTES)
            if reason is not None:
                conflicts.append(
                    _conflict(
                        path,
                        area_label,
                        "missing" if reason == "missing" else "unreadable",
                        expected_sha,
                        None,
                        "",
                    )
                )
            elif len(data) != entry["bytes"] or _digest(data) != expected_sha:
                conflicts.append(
                    _conflict(
                        path,
                        area_label,
                        "modified",
                        expected_sha,
                        _digest(data),
                        "",
                    )
                )
        for name, entry in baseline_by_name.items():
            if name not in sub_names:
                conflicts.append(
                    _conflict(
                        f"{subpath}/{name}",
                        area_label,
                        "missing",
                        entry["sha256"],
                        None,
                        "",
                    )
                )
    return _sorted_conflicts(conflicts)


def _report(base: Path, plan: dict) -> dict:
    generated_conflicts, effects = _generated_inspection(base, plan)
    conflicts = _sorted_conflicts(generated_conflicts + _recovery_inspection(base, plan))
    return {
        "complete": not conflicts,
        "effects": effects,
        "conflicts": conflicts,
        "batch_id": plan["batch_id"],
        "source_version": plan["source_version"],
        "previous_batch": plan["previous_batch"],
        "manifest": {
            "path": plan["manifest"]["path"],
            "sha256": plan["manifest"]["sha256"],
        },
        "recovery": {
            "backup_dir": plan["recovery"]["backup_dir"],
            "restore_dir": plan["recovery"]["restore_dir"],
        },
    }


def _observed_conflict(
    path: str,
    area: str,
    kind: str,
    expected_sha256: str | None,
    observed: bytes | None,
    before_text: str,
) -> dict:
    return _conflict(
        path,
        area,
        kind,
        expected_sha256,
        _digest(observed) if observed is not None else None,
        _bounded_diff(
            before_text,
            _decode_for_display(observed) if observed is not None else "",
            path,
            f"{path} (observed)",
        ),
    )


def _precondition_conflicts(base: Path, plan: dict) -> list[dict]:
    vault = base / VAULT_DIR
    conflicts = []
    for change in plan["changes"]:
        target_path = vault / change["path"]
        if os.path.lexists(target_path):
            conflicts.append(
                _conflict(change["path"], "generated", "target_exists", change["after_sha256"], None, "")
            )
        before_path = change.get("before_path")
        if before_path is None:
            continue
        path = vault / before_path
        data, reason = _read_observed(path, MAX_OBSERVED_BYTES)
        expected_sha = change.get("before_sha256")
        if expected_sha is None:
            if data is not None or os.path.lexists(path):
                conflicts.append(
                    _observed_conflict(
                        before_path,
                        "generated",
                        "baseline_appeared",
                        None,
                        data,
                        "",
                    )
                )
            continue
        if data is None:
            conflicts.append(
                _observed_conflict(
                    before_path,
                    "generated",
                    "baseline_missing" if reason == "missing" else "baseline_unreadable",
                    expected_sha,
                    None,
                    change.get("before") or "",
                )
            )
        elif _digest(data) != expected_sha:
            conflicts.append(
                _observed_conflict(
                    before_path,
                    "generated",
                    "baseline_changed",
                    expected_sha,
                    data,
                    change.get("before") or "",
                )
            )

    baseline_names: set[str] = set()
    for entry in plan["recovery"]["baseline"]:
        path = entry["path"]
        baseline_names.add(_baseline_name(entry))
        data, reason = _read_observed(vault / path, MAX_OBSERVED_BYTES)
        expected_sha = entry["sha256"]
        if data is None:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "baseline_missing" if reason == "missing" else "baseline_unreadable",
                    expected_sha,
                    None,
                    "",
                )
            )
        elif len(data) != entry["bytes"] or _digest(data) != expected_sha:
            conflicts.append(
                _conflict(
                    path,
                    "generated",
                    "baseline_changed",
                    expected_sha,
                    _digest(data),
                    "",
                )
            )

    previous_batch = plan["previous_batch"]
    if previous_batch is not None and baseline_names:
        previous_dir = vault / GENERATED_DIR / previous_batch
        if os.path.lexists(previous_dir):
            if not _plain_directory(previous_dir):
                conflicts.append(
                    _conflict(
                        f"{GENERATED_DIR}/{previous_batch}",
                        "generated",
                        "baseline_unreadable",
                        None,
                        None,
                        "",
                    )
                )
            else:
                try:
                    previous_names = sorted(
                        entry.name for entry in os.scandir(previous_dir)
                    )
                except OSError:
                    previous_names = []
                for name in previous_names:
                    if name in baseline_names:
                        continue
                    path = f"{GENERATED_DIR}/{previous_batch}/{name}"
                    data, _reason = _read_observed(
                        previous_dir / name, MAX_OBSERVED_BYTES
                    )
                    conflicts.append(
                        _conflict(
                            path,
                            "generated",
                            "baseline_appeared" if data is not None else "baseline_unreadable",
                            None,
                            _digest(data) if data is not None else None,
                            "",
                        )
                    )

    for item in plan["conflicts"]:
        path = item["path"]
        target = vault / path
        kind = item["kind"]
        observed_expected = item["observed_sha256"]
        data, reason = _read_observed(target, MAX_OBSERVED_BYTES)
        observed = _digest(data) if data is not None else None
        if kind == "missing":
            changed = os.path.lexists(target)
        elif observed_expected is None:
            changed = not os.path.lexists(target) or data is not None
        else:
            changed = observed != observed_expected
        if changed:
            conflicts.append(
                _observed_conflict(
                    path,
                    "generated",
                    "observation_changed",
                    observed_expected,
                    data,
                    "",
                )
            )
    return _sorted_conflicts(conflicts)


def _write_verified(path: Path, payload: bytes) -> bool:
    try:
        write_new(path, payload)
    except (OSError, ValueError):
        return False
    try:
        observed = read_file(path, len(payload) + 1)
    except (OSError, ValueError):
        return False
    return observed == payload


def _failure(base: Path, plan: dict, reason: str, extra: list[dict] | None = None) -> dict:
    report = _report(base, plan)
    conflicts = _sorted_conflicts(report["conflicts"] + list(extra or []))
    report.update(
        {
            "complete": False,
            "status": "incomplete",
            "reason": reason,
            "conflicts": conflicts,
        }
    )
    return report


def _created_directory(path: Path, code: str) -> str | None:
    try:
        os.mkdir(path)
    except FileExistsError:
        return code
    except OSError:
        return code
    if not _plain_directory(path):
        return code
    return None


def build_plan(
    root: Path,
    snapshot: dict,
    active_plan: dict | None,
    batch_id: str,
) -> dict:
    """Render the snapshot into a frozen, reviewable new-batch plan."""

    base = _workspace_root(root)
    batch = _batch_id(batch_id)
    snapshot = _validated_snapshot(snapshot)
    active = _validated_plan(active_plan) if active_plan is not None else None
    if active is not None and active["batch_id"] == batch:
        raise ValueError("batch_reused")

    generated = base / VAULT_DIR / GENERATED_DIR
    if os.path.lexists(generated / batch) or os.path.lexists(base / BACKUP_ROOT / batch) or os.path.lexists(
        base / RESTORE_ROOT / batch
    ):
        raise ValueError("batch_exists")

    conflicts = _drift_conflicts(base, active) if active is not None else []
    baseline = _inventory_baseline(base, active) if active is not None else []
    documents = _render_documents(snapshot, batch)
    previous = _previous_files(active)
    vault = base / VAULT_DIR
    changes = []
    for name, text in documents:
        path = f"{GENERATED_DIR}/{batch}/{name}"
        before_path = previous.get(name)
        before = None
        before_sha = None
        if before_path is not None:
            data, _reason = _read_observed(vault / before_path, MAX_FILE_BYTES)
            if data is not None:
                before = _decode_for_display(data)
                before_sha = _digest(data)
        after_bytes = text.encode("utf-8")
        changes.append(
            {
                "path": path,
                "before_path": before_path,
                "before_sha256": before_sha,
                "after_sha256": _digest(after_bytes),
                "before": before,
                "after": text,
                "diff": _full_diff(
                    before or "",
                    text,
                    before_path if before_path is not None else "/dev/null",
                    path,
                ),
            }
        )

    previous_batch = active["batch_id"] if active is not None else None
    previous_plan_sha256 = _plan_digest(active) if active is not None else None
    plan = {
        "kind": PLAN_KIND,
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch,
        "source_version": snapshot["version"],
        "previous_batch": previous_batch,
        "previous_plan_sha256": previous_plan_sha256,
        "changes": changes,
        "conflicts": conflicts,
        "recovery": {
            "scheme": RECOVERY_SCHEME,
            "target_dir": f"{GENERATED_DIR}/{batch}",
            "backup_dir": f"{BACKUP_ROOT}/{batch}",
            "restore_dir": f"{RESTORE_ROOT}/{batch}",
            "baseline": baseline,
            "rollback": _rollback_text(previous_batch, batch, baseline),
        },
        "manifest": {
            "path": f"{GENERATED_DIR}/{batch}/{MANIFEST_NAME}",
            "content": {},
            "bytes": 0,
            "sha256": "",
        },
    }
    plan["manifest"]["content"] = _manifest_content(plan)
    manifest_bytes = _canonical(plan["manifest"]["content"])
    plan["manifest"]["bytes"] = len(manifest_bytes)
    plan["manifest"]["sha256"] = _digest(manifest_bytes)
    return _validated_plan(plan)


def inspect_publication(root: Path, plan: dict) -> dict:
    """Read-only reconciliation of one publication; safe to run after restart."""

    base = _workspace_root(root)
    return _report(base, _validated_plan(plan))


def publish(root: Path, plan: dict) -> dict:
    """Create one new batch after recovery verification; never overwrite."""

    base = _workspace_root(root)
    plan = _validated_plan(plan)
    batch = plan["batch_id"]
    generated = base / VAULT_DIR / GENERATED_DIR
    vault = base / VAULT_DIR
    target_dir = generated / batch
    backup_dir = base / BACKUP_ROOT / batch
    restore_dir = base / RESTORE_ROOT / batch

    if os.path.lexists(target_dir):
        report = _report(base, plan)
        status = "already_published" if report["complete"] else "incomplete"
        return {
            **report,
            "status": status,
            "reason": None if report["complete"] else "batch_incomplete",
        }
    if os.path.lexists(backup_dir) or os.path.lexists(restore_dir):
        return _failure(base, plan, "recovery_exists")
    baseline_entries = plan["recovery"]["baseline"]
    if plan["previous_batch"] is not None:
        if not baseline_entries:
            return _failure(base, plan, "recovery_baseline_missing")
        if not any(
            _baseline_name(entry) == MANIFEST_NAME
            for entry in baseline_entries
        ):
            return _failure(base, plan, "recovery_baseline_incomplete")

    extra = _precondition_conflicts(base, plan)
    if extra:
        return _failure(base, plan, "precondition_changed", extra)

    problem = _created_directory(backup_dir, "recovery_exists")
    if problem is None:
        problem = _created_directory(restore_dir, "recovery_exists")
    if problem is not None:
        return _failure(base, plan, problem)

    backup_baseline = backup_dir / BASELINE_SUBDIR
    restore_baseline = restore_dir / BASELINE_SUBDIR
    if baseline_entries:
        for directory in (backup_baseline, restore_baseline):
            problem = _created_directory(directory, "recovery_exists")
            if problem is not None:
                return _failure(base, plan, problem)

    recovery_files = _recovery_files(plan)
    for name, payload in recovery_files.items():
        if not _write_verified(backup_dir / name, payload):
            return _failure(base, plan, "backup_write_failed")
    for name, payload in recovery_files.items():
        stored, reason = _read_observed(backup_dir / name, len(payload) + 1)
        if reason is not None or stored != payload:
            return _failure(base, plan, "backup_verify_failed")
        if not _write_verified(restore_dir / name, stored):
            return _failure(base, plan, "restore_write_failed")

    for entry in baseline_entries:
        name = _baseline_name(entry)
        data, reason = _read_observed(vault / entry["path"], MAX_OBSERVED_BYTES)
        if data is None:
            extra = [
                _conflict(
                    entry["path"],
                    "generated",
                    "baseline_missing" if reason == "missing" else "baseline_unreadable",
                    entry["sha256"],
                    None,
                    "",
                )
            ]
            return _failure(base, plan, "baseline_read_failed", extra)
        if len(data) != entry["bytes"] or _digest(data) != entry["sha256"]:
            extra = [
                _conflict(
                    entry["path"],
                    "generated",
                    "baseline_changed",
                    entry["sha256"],
                    _digest(data),
                    "",
                )
            ]
            return _failure(base, plan, "baseline_read_failed", extra)
        if not _write_verified(backup_baseline / name, data):
            return _failure(base, plan, "baseline_backup_failed")
        stored, reason = _read_observed(backup_baseline / name, entry["bytes"])
        if reason is not None or stored != data:
            return _failure(base, plan, "baseline_backup_verify_failed")
        if not _write_verified(restore_baseline / name, stored):
            return _failure(base, plan, "baseline_restore_failed")

    recovery_conflicts = _recovery_inspection(base, plan)
    if recovery_conflicts:
        return _failure(base, plan, "recovery_verify_failed", recovery_conflicts)

    extra = _precondition_conflicts(base, plan)
    if extra:
        return _failure(base, plan, "precondition_changed", extra)

    problem = _created_directory(target_dir, "target_exists")
    if problem is not None:
        return _failure(base, plan, problem)

    for change in plan["changes"]:
        name = _batch_file_name(change["path"], batch)
        if not _write_verified(target_dir / name, change["after"].encode("utf-8")):
            return _failure(base, plan, "generated_write_failed")
    if not _write_verified(target_dir / MANIFEST_NAME, _manifest_bytes(plan)):
        return _failure(base, plan, "manifest_write_failed")

    report = _report(base, plan)
    if not report["complete"]:
        return {**report, "status": "incomplete", "reason": "verification_failed"}
    return {**report, "status": "published", "reason": None}
