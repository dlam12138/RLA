"""Offline review sheet or generated note for one selected CSL record.

This module composes two already bounded offline reads:

* the existing CSL intake decodes one explicitly selected UTF-8 JSON array
  with its own 1 MiB, 1,000-record, path, and field-display rules;
* each optional attachment package is audited by
  :func:`rla._attachment_import.verify_for_review`, which returns the plan
  from the same read-only audit that verified the intent bytes and every
  package copy. The intent record is not reopened and the original
  attachment source is not read.

The caller selects one zero-based record by the export's raw-byte SHA-256 and
index, then declares zero to two existing package names. The ``review`` view
renders the dev4 review sheet; the ``note`` view renders a derived note that
starts with the record's bibliography and keeps every dynamic value in an
indented code block. Both views are deterministic for the same verified
inputs.

Delivery is exactly one of two modes. ``--output`` exclusively creates one new
Markdown file in a trusted local directory outside the selected packages;
``--check`` only compares the same expected bytes with one existing direct
child file, reading at most the expected length plus one byte. Nothing is
written before every input and every package has been verified, and no
package content or original source is modified.

The report shows only the selected record, the input summary and index, and
the verified package evidence. Dynamic values stay in indented code blocks as
single-line JSON literals. Package paths, the export file name, and the report
file name are never rendered. No network client is constructed, so a review
can run while Zotero and the original source files are unavailable.

The report directory must be outside every selected package. A lexical
containment check rejects the obvious cases before any package access. After
``verify_for_review`` has verified a package's directory chain, the report
root and that package directory are resolved with
``os.path.realpath(..., strict=True)`` and compared after case folding, so an
ordinary Windows alias cannot hide a report directory inside the package. A
different volume is never folded into a parent, and a path that cannot be
resolved reliably is rejected with ``usage_error``.

Failure diagnostics are fixed. Argument and path faults use ``usage_error``;
the CSL intake keeps ``input_unreadable``, ``invalid_json``,
``invalid_export``, and ``too_many_records``; ``input_digest_mismatch`` and
``record_out_of_range`` locate a changed export or a missing record; each
package failure collapses to ``package_unverified``; two packages whose parent
evidence differs or that select the same attachment collapse to
``package_mismatch``. A candidate name equal to the input, or one that
resolves to the same physical file, is a ``usage_error``; a missing,
unreadable, linked, or identity-changing candidate
is ``candidate_unreadable``; different candidate bytes are
``candidate_mismatch``. Output delivery keeps the shared ``output_error`` and
``partial_output_possible`` behavior: a command failing before the exclusive
create leaves no report, while a failure after creation reports that a partial
file may exist.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
from typing import Any

from . import _attachment_import, _audit, _csl_intake, _files
from ._cli import (
    _FixedArgumentParser,
    _output_error,
    _write_stderr,
    _write_stdout,
)

REPORT_VERSION = "rla-record-review-v1"
NOTE_VERSION = "rla-generated-note-v1"
END_LINE = f"<!-- {REPORT_VERSION}:end -->"
NOTE_END_LINE = f"<!-- {NOTE_VERSION}:end -->"
MAX_PACKAGES = 2
VIEW_REVIEW = "review"
VIEW_NOTE = "note"
VIEWS = (VIEW_REVIEW, VIEW_NOTE)

_HEX_RE = re.compile(r"[0-9a-f]{64}")
_CORRESPONDENCE_TEXT = (
    "CSL 与附件包的对应依据为调用者指定。"
    "包内关系来自导入时的 Zotero 核对。"
)
_NO_PACKAGES_TEXT = "未指定附件包。"
_NOTE_DERIVATION_TEXT = "此文件由 RLA 生成。请将手写笔记保存在单独页面。"
# Title, author, and date come first; the remaining supported fields keep the
# CSL intake's canonical order. Every value uses the shared observation and
# single-line literal projection.
_NOTE_FIELDS = (
    ("title", "题名"),
    ("author", "作者"),
    ("issued.date-parts", "日期"),
    ("id", "导出 id"),
    ("citation-key", "citation-key"),
    ("type", "type"),
    ("DOI", "DOI"),
    ("URL", "URL"),
)


def _build_parser() -> _FixedArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla review-record",
        description=(
            "Select one CSL JSON export record by its raw-byte SHA-256 and "
            "zero-based index, verify zero to two existing attachment "
            "packages, then either write a new Markdown review sheet or note, "
            "or compare the expected bytes with one existing direct child "
            "file without writing."
        ),
        allow_abbrev=False,
        color=False,
    )
    parser.add_argument(
        "--root",
        required=True,
        help=(
            "trusted local directory outside the Vault and the selected "
            "packages (absolute drive path)"
        ),
    )
    parser.add_argument(
        "--input",
        required=True,
        help="direct child CSL JSON export file name",
    )
    parser.add_argument(
        "--input-sha256",
        required=True,
        help="64-character lowercase SHA-256 of the export bytes",
    )
    parser.add_argument(
        "--record",
        required=True,
        type=int,
        help="zero-based index of the selected record",
    )
    parser.add_argument(
        "--view",
        choices=VIEWS,
        default=VIEW_REVIEW,
        help="output view (default: review)",
    )
    delivery = parser.add_mutually_exclusive_group(required=True)
    delivery.add_argument(
        "--output",
        help="new direct child Markdown file name",
    )
    delivery.add_argument(
        "--check",
        help=(
            "existing direct child file to compare read-only; prints match "
            "on identical bytes"
        ),
    )
    parser.add_argument(
        "--package-root",
        help="absolute directory that contains existing attachment packages",
    )
    parser.add_argument(
        "--package",
        action="append",
        default=None,
        help="existing package name (one or two)",
    )
    return parser


def _usage() -> int:
    _write_stderr("usage_error\n")
    return 2


def _failure(code: str) -> int:
    _write_stderr(f"{code}\n")
    return 3


def _inside(path: str, directory: str) -> bool:
    """Compare two paths with Windows folding and component-boundary rules."""

    folded_path = os.path.normcase(path)
    folded_directory = os.path.normcase(directory)
    if folded_path == folded_directory:
        return True
    prefix = folded_directory
    if not prefix.endswith(os.sep):
        prefix += os.sep
    return folded_path.startswith(prefix)


def _real_identity(path: str) -> str:
    """Resolve one existing directory to the filesystem's own path.

    ``secure_chdir`` and the package audit already rejected reparse points in
    every compared directory, so a strict resolution is expected to succeed.
    If it does not, the comparison cannot be decided reliably and the caller
    maps the failure to ``usage_error``. On Windows this resolves ordinary
    aliases such as 8.3 short names and stored letter case; paths on different
    volumes keep different roots and never compare as nested.
    """

    try:
        resolved = os.path.realpath(path, strict=True)
    except (OSError, ValueError) as exc:
        raise _files.PathUsageError from exc
    if not isinstance(resolved, str) or not resolved:
        raise _files.PathUsageError
    return os.path.normcase(resolved)


def _compatible(left: dict, right: dict) -> bool:
    """Require one parent, library, and instance with distinct attachments."""

    return (
        left["instance"]["server_id"] == right["instance"]["server_id"]
        and left["library"] == right["library"]
        and left["item"]["key"] == right["item"]["key"]
        and left["item"]["version"] == right["item"]["version"]
        and left["attachment"]["parent_key"]
        == right["attachment"]["parent_key"]
        and left["attachment"]["key"] != right["attachment"]["key"]
    )


def _package_lines(position: int, result: dict) -> list[str]:
    """Render one verified package without its path or original source path."""

    instance = result["instance"]
    library = result["library"]
    item = result["item"]
    attachment = result["attachment"]
    source = result["source"]
    quote = _csl_intake._quote
    return [
        f"### 包 {position}",
        "",
        f"    包名 = {quote(result['package']['name'])}",
        f"    来源实例 server_id = {quote(instance['server_id'])}",
        f"    个人库 = {quote(library['type'])}/{library['id']}",
        f"    父条目键 = {quote(item['key'])}",
        f"    父条目版本 = {item['version']}",
        f"    附件键 = {quote(attachment['key'])}",
        f"    附件版本 = {attachment['version']}",
        f"    声明角色 = {quote(result['role'])}",
        f"    导入计划 sha256 = {quote(result['plan_sha256'])}",
        "    副本 = attachment、backup、restore 均核验通过",
        f"    共同字节数 = {source['bytes']}",
        f"    共同 sha256 = {quote(source['sha256'])}",
    ]


def _package_section(packages: list[dict]) -> list[str]:
    """Render the attachment section shared by both Markdown views."""

    lines: list[str] = []
    if packages:
        for position, result in enumerate(packages, 1):
            lines.extend(_package_lines(position, result))
            lines.append("")
        lines.append(_CORRESPONDENCE_TEXT)
    else:
        lines.append(_NO_PACKAGES_TEXT)
    return lines


def render_report(
    data: bytes,
    records: list[dict[str, Any]],
    index: int,
    packages: list[dict],
) -> bytes:
    """Render one deterministic Markdown review sheet from verified inputs."""

    digest = hashlib.sha256(data).hexdigest()
    observation = _csl_intake._observe(records[index])
    lines = [
        "# RLA 离线文献核对单",
        "",
        f"- 报告版本 {REPORT_VERSION}",
        "",
        "## 输入摘要",
        "",
        f"- 输入字节 sha256 {digest}",
        f"- 输入字节数 {len(data)}",
        f"- 记录数 {len(records)}",
        f"- 选定记录索引 {index}",
        "",
        "## 选定记录",
        "",
    ]
    lines.extend(_csl_intake.record_lines(index, digest, observation))
    lines.extend(["", "## 附件包", ""])
    lines.extend(_package_section(packages))
    lines.extend(["", END_LINE])
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_note(
    data: bytes,
    records: list[dict[str, Any]],
    index: int,
    packages: list[dict],
) -> bytes:
    """Render one deterministic derived note from verified inputs.

    The bibliography leads with title, author, and date but keeps all eight
    supported field observations. Package evidence is the same block the
    review sheet uses; the provenance records the export summary and the
    unverified live identity. Every dynamic value stays on an indented line.
    """

    digest = hashlib.sha256(data).hexdigest()
    observation = _csl_intake._observe(records[index])
    lines = [
        "# RLA 生成文献笔记",
        "",
        f"- 笔记版本 {NOTE_VERSION}",
        "",
        _NOTE_DERIVATION_TEXT,
        "",
        "## 书目信息",
        "",
    ]
    for key, label in _NOTE_FIELDS:
        state, value = observation[key]
        lines.append(
            f"    {label} = {_csl_intake._display(state, value, key)}"
        )
    lines.extend(["", "## 附件包", ""])
    lines.extend(_package_section(packages))

    lines.extend(
        [
            "",
            "## 出处",
            "",
            f"    导出字节 sha256 = {digest}",
            f"    导出字节数 = {len(data)}",
            f"    记录数 = {len(records)}",
            f"    选定记录索引（零基） = {index}",
            "    实时条目身份 = 未知（未核查）",
            "",
            NOTE_END_LINE,
        ]
    )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _deliver_candidate(
    name: str, expected: bytes, input_stat: os.stat_result
) -> int:
    """Compare one existing direct child file with the expected bytes.

    ``input_stat`` is the already-open input handle identity, so a candidate
    that is the same physical file is a usage error even when its name differs.
    """

    try:
        candidate = _files.read_candidate(
            name, len(expected), input_stat=input_stat
        )
    except _files.PathUsageError:
        return _usage()
    except _files.InputUnreadable:
        return _failure("candidate_unreadable")

    if candidate != expected:
        return _failure("candidate_mismatch")

    try:
        _write_stdout(b"match\n")
    except (OSError, ValueError):
        return _output_error(created=False)
    return 0


def run(
    root: str,
    input_name: str,
    input_sha256: str,
    record_index: int,
    output_name: str | None,
    package_root: str | None,
    package_names: list[str],
    *,
    view: str = VIEW_REVIEW,
    check_name: str | None = None,
) -> int:
    """Validate every input and package, then deliver or compare the bytes."""

    if view not in VIEWS:
        return _usage()
    if (output_name is None) == (check_name is None):
        return _usage()

    packages = list(package_names)
    if package_root is None and packages:
        return _usage()
    if package_root is not None and not packages:
        return _usage()
    if len(packages) > MAX_PACKAGES:
        return _usage()
    if type(record_index) is not int:
        return _usage()
    if not isinstance(input_sha256, str) or _HEX_RE.fullmatch(
        input_sha256
    ) is None:
        return _usage()
    if len(packages) == 2:
        if not all(isinstance(name, str) for name in packages):
            return _usage()
        if _files.same_child_name(packages[0], packages[1]):
            return _usage()

    try:
        normalized_root = _files.secure_chdir(root)
        _files.validate_child_name(input_name)
        if output_name is not None:
            _files.validate_child_name(output_name)
        else:
            _files.validate_child_name(check_name)
        for name in packages:
            _files.validate_child_name(name)
    except _files.PathUsageError:
        return _usage()

    if output_name is not None:
        if _files.same_child_name(input_name, output_name):
            return _output_error(created=False)
    elif _files.same_child_name(input_name, check_name):
        return _usage()

    normalized_package_root: str | None = None
    if packages:
        try:
            normalized_package_root = _attachment_import._normalize_absolute(
                package_root, allow_root=True, code="usage_error"
            )
        except _attachment_import.ImportFailure:
            return _usage()
        for name in packages:
            package_path = os.path.join(normalized_package_root, name)
            if _inside(normalized_root, package_path):
                return _usage()

    try:
        data, input_stat = _files.read_input_with_identity(input_name)
    except _files.PathUsageError:
        return _usage()
    except _files.InputUnreadable:
        return _failure("input_unreadable")

    digest = hashlib.sha256(data).hexdigest()
    if digest != input_sha256:
        return _failure("input_digest_mismatch")

    try:
        records = _csl_intake.parse_export(data)
    except _audit._InvalidJson:
        return _failure("invalid_json")
    except _csl_intake._InvalidExport:
        return _failure("invalid_export")
    except _csl_intake._TooManyRecords:
        return _failure("too_many_records")

    if record_index < 0 or record_index >= len(records):
        return _failure("record_out_of_range")

    results: list[dict] = []
    if packages:
        if normalized_package_root is None:
            return _usage()
        for name in packages:
            try:
                result = _attachment_import.verify_for_review(
                    normalized_package_root, name
                )
            except _attachment_import.ImportFailure as failure:
                if failure.code == "usage_error":
                    return _usage()
                return _failure("package_unverified")
            # Decide containment again from the directories the audit just
            # verified, so aliases cannot hide a report directory inside the
            # selected package.
            try:
                if _inside(
                    _real_identity(normalized_root),
                    _real_identity(result["package"]["path"]),
                ):
                    return _usage()
            except _files.PathUsageError:
                return _usage()
            results.append(result)

    if len(results) == 2 and not _compatible(results[0], results[1]):
        return _failure("package_mismatch")

    if view == VIEW_NOTE:
        payload = render_note(data, records, record_index, results)
    else:
        payload = render_report(data, records, record_index, results)

    if check_name is not None:
        return _deliver_candidate(check_name, payload, input_stat)

    try:
        _files.write_output(output_name, payload)
    except _files.PathUsageError:
        return _usage()
    except _files.OutputFailure as failure:
        return _output_error(failure.created)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    return run(
        args.root,
        args.input,
        args.input_sha256,
        args.record,
        args.output,
        args.package_root,
        args.package or [],
        view=args.view,
        check_name=args.check,
    )


if __name__ == "__main__":
    raise SystemExit(main())
