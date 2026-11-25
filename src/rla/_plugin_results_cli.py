"""Command-line entry point for the PDF2zh and Jasminum result contracts.

Both commands are read-only. ``pdf2zh`` verifies one caller-selected original
PDF, one or two caller-selected translated PDFs, and an optional public
v4.1.8 reply document. Only the selected direct child files are opened; a
reply's ``outputDir`` and ``filePaths`` are data and are never opened. A
selected translated basename must appear in the reply's ``fileList``.

``jasminum`` compares two caller-retained Zotero snapshots with the same
instance, personal library, and item key. A lower version is rejected. A
same-version snapshot is accepted only when every audited field is unchanged;
a later version may change those fields. The default report is a
deterministic field-by-field diff; ``--view csl`` prints one AFTER CSL array.
A non-finite JSON number, such as an overflowing ``1e999``, is rejected as an
input diagnostic before either view is produced.

Normal documents use deterministic UTF-8 JSON with LF on stdout. Fixed
diagnostics go to stderr without paths or document text. Exit codes are 0
for a complete result, 2 for usage, 3 for input, snapshot, version, or reply
failures, and 4 for stdout delivery failures.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from typing import Any

from . import _audit, _files, _pdf_bytes, _plugin_results as plugin
from ._cli import _FixedArgumentParser, _write_stderr, _write_stdout
from ._strict_json import json_bytes
from ._zotero_local import ZoteroError, _checked_key

MAX_JSON_BYTES = 1024 * 1024


class _Usage(Exception):
    """A path, selection, or command-line value is not acceptable."""


class _Failure(Exception):
    """A fixed input, reply, snapshot, or version diagnostic."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _failure(code: str) -> int:
    _write_stderr(f"{code}\n")
    return 2 if code == "usage_error" else 3


def _deliver(value: Any) -> int:
    try:
        payload = json_bytes(value)
    except (TypeError, ValueError, RecursionError):
        _write_stderr("output_error\n")
        return 4
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        _write_stderr("output_error\n")
        return 4
    return 0


def _secure_root(root: str) -> None:
    try:
        _files.secure_chdir(root)
    except _files.PathUsageError:
        raise _Usage from None


def _validate_names(names: list[str]) -> None:
    for name in names:
        try:
            _files.validate_child_name(name)
        except _files.PathUsageError:
            raise _Usage from None


def _read_json(name: str, prefix: str) -> tuple[bytes, Any]:
    try:
        payload = _files.read_candidate(name, MAX_JSON_BYTES)
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _Failure(f"{prefix}_unreadable") from None
    if len(payload) > MAX_JSON_BYTES:
        raise _Failure(f"{prefix}_too_large")
    try:
        value = _audit.decode_json(payload)
    except _audit._InvalidJson:
        raise _Failure(f"{prefix}_invalid_json") from None
    return payload, value


def _measure_pdf(name: str, prefix: str) -> dict[str, Any]:
    try:
        digest, size = _pdf_bytes.measure_pdf(
            name,
            max_bytes=_pdf_bytes.MAX_PDF_BYTES,
            check_deadline=lambda: None,
        )
    except _pdf_bytes.PdfFailure as exc:
        mapping = {
            "input_unreadable": f"{prefix}_unreadable",
            "input_too_large": f"{prefix}_too_large",
            "pdf_signature_missing": f"{prefix}_not_pdf",
        }
        raise _Failure(mapping.get(exc.code, f"{prefix}_unreadable")) from None
    return {"name": name, "bytes": size, "sha256": digest}


def _selected_translations(args: argparse.Namespace) -> list[tuple[str, str]]:
    selected: list[tuple[str, str]] = []
    if args.mono is not None:
        selected.append(("mono", args.mono))
    if args.dual is not None:
        selected.append(("dual", args.dual))
    if not selected:
        raise _Usage
    return selected


def _run_pdf2zh(args: argparse.Namespace) -> int:
    _secure_root(args.root)
    selected = _selected_translations(args)
    names = [args.original, *(name for _role, name in selected)]
    if args.reply is not None:
        names.append(args.reply)
    _validate_names(names)

    normalized = [os.path.normcase(name) for name in names]
    if len(set(normalized)) != len(normalized):
        raise _Usage

    reply_meta: dict[str, Any] | None = None
    if args.reply is not None:
        reply_payload, reply_value = _read_json(args.reply, "reply")
        try:
            reply = plugin.parse_pdf2zh_reply(reply_value)
            plugin.match_pdf2zh_selection(
                reply, [name for _role, name in selected]
            )
        except plugin.PluginResultError as exc:
            raise _Failure(exc.code) from None
        reply_meta = {
            "name": args.reply,
            "bytes": len(reply_payload),
            "sha256": hashlib.sha256(reply_payload).hexdigest(),
            "status": reply["status"],
            "file_count": reply["file_count"],
        }

    original = _measure_pdf(args.original, "original")
    translations = []
    for role, name in selected:
        item = _measure_pdf(name, "translation")
        item["role"] = role
        translations.append(item)

    return _deliver(
        plugin.build_pdf2zh_result(original, translations, reply_meta)
    )


def _run_jasminum(args: argparse.Namespace) -> int:
    _secure_root(args.root)
    _validate_names([args.before, args.after])
    try:
        item_key = _checked_key(args.item)
    except ZoteroError:
        raise _Usage from None

    before_payload, before_value = _read_json(args.before, "snapshot")
    after_payload, after_value = _read_json(args.after, "snapshot")

    try:
        before = plugin.parse_snapshot(before_value, item_key)
        after = plugin.parse_snapshot(after_value, item_key)
        comparison = plugin.compare_snapshots(before, after)
        csl_record, projection = plugin.project_csl(after["data"], item_key)
    except plugin.PluginResultError as exc:
        raise _Failure(exc.code) from None

    if args.view == "csl":
        return _deliver([csl_record])

    report = plugin.build_jasminum_report(
        {
            "name": args.before,
            "bytes": len(before_payload),
            "sha256": hashlib.sha256(before_payload).hexdigest(),
        },
        {
            "name": args.after,
            "bytes": len(after_payload),
            "sha256": hashlib.sha256(after_payload).hexdigest(),
        },
        before,
        after,
        comparison,
        csl_record,
        projection,
    )
    return _deliver(report)


def _build_parser() -> _FixedArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla plugin-result",
        description=(
            "Verify one explicitly selected PDF2zh translation result or "
            "compare two caller-retained Jasminum item snapshots."
        ),
        allow_abbrev=False,
        color=False,
    )
    commands = parser.add_subparsers(
        dest="tool", metavar="TOOL", required=True
    )

    pdf2zh = commands.add_parser(
        "pdf2zh",
        help="verify selected original/translated PDFs and an optional reply",
        allow_abbrev=False,
        color=False,
    )
    pdf2zh.add_argument(
        "--root",
        required=True,
        help="trusted local directory (absolute drive path)",
    )
    pdf2zh.add_argument(
        "--original",
        required=True,
        help="direct child original PDF file name",
    )
    pdf2zh.add_argument(
        "--reply",
        help="optional direct child v4.1.8 reply JSON file name",
    )
    pdf2zh.add_argument(
        "--mono",
        help="optional direct child mono translated PDF file name",
    )
    pdf2zh.add_argument(
        "--dual",
        help="optional direct child dual translated PDF file name",
    )

    jasminum = commands.add_parser(
        "jasminum",
        help="compare two retained Zotero item snapshots",
        allow_abbrev=False,
        color=False,
    )
    jasminum.add_argument(
        "--root",
        required=True,
        help="trusted local directory (absolute drive path)",
    )
    jasminum.add_argument(
        "--before",
        required=True,
        help="direct child before snapshot JSON file name",
    )
    jasminum.add_argument(
        "--after",
        required=True,
        help="direct child after snapshot JSON file name",
    )
    jasminum.add_argument(
        "--item",
        required=True,
        help="8-character Zotero parent item key",
    )
    jasminum.add_argument(
        "--view",
        choices=("report", "csl"),
        default="report",
        help="deterministic diff report or after CSL array (default: report)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        if args.tool == "pdf2zh":
            return _run_pdf2zh(args)
        return _run_jasminum(args)
    except _Usage:
        return _failure("usage_error")
    except _Failure as exc:
        return _failure(exc.code)


if __name__ == "__main__":
    raise SystemExit(main())
