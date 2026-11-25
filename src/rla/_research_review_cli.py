"""Command-line entry point for the P4 offline research evidence review.

The caller selects one trusted local root and explicit direct child files: a
PDF, its offline page text, a case document, zero or more source snapshots,
and an optional separate human adjudication. ``report`` cross-checks every
digest and renders one deterministic UTF-8 JSON report to stdout. ``verify``
rebuilds the same bytes and compares one existing candidate without writing.

The PDF is type-checked and hashed through a bounded read; its page count and
body are never parsed. Page text remains an offline declaration. Source
snapshots and adjudication are ordinary bounded JSON files selected by name;
provenance strings inside them are data and never trigger a read or a network
request. Fixed diagnostics go to stderr and never contain a path or document
text. Exit codes are ``0`` for a complete report or matching receipt, ``1``
for a usable partial report, ``2`` for usage, ``3`` for input, evidence,
digest, or candidate errors, and ``4`` for stdout delivery failures.
"""

from __future__ import annotations

import argparse
import hashlib
from typing import Any

from . import _audit, _files, _pdf_bytes
from . import _research_review as rr
from ._cli import (
    _FixedArgumentParser,
    _write_stderr,
    _write_stdout,
)
from ._strict_json import json_bytes

MAX_PDF_BYTES = _pdf_bytes.MAX_PDF_BYTES


class _Usage(Exception):
    """One command-line value or child name is not acceptable."""


class _Failure(Exception):
    """A fixed input, evidence, or candidate diagnostic."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _OutputError(Exception):
    """The report or receipt could not be delivered to stdout."""


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        required=True,
        help="trusted local directory (absolute drive path)",
    )
    parser.add_argument(
        "--pdf",
        required=True,
        help="direct child PDF file name",
    )
    parser.add_argument(
        "--pages",
        required=True,
        help="direct child offline page-text JSON file name",
    )
    parser.add_argument(
        "--case",
        required=True,
        help="direct child research review case JSON file name",
    )
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="SOURCE_JSON",
        help="direct child source snapshot JSON file name (repeatable)",
    )
    parser.add_argument(
        "--review",
        metavar="REVIEW_JSON",
        help="optional direct child human adjudication JSON file name",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla research-review",
        description=(
            "Build or verify one offline research evidence report from a "
            "selected PDF, page text, case, source snapshots, and an "
            "optional human adjudication."
        ),
        allow_abbrev=False,
        color=False,
    )
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True
    )

    report = commands.add_parser(
        "report",
        help="print the deterministic report without writing",
        allow_abbrev=False,
        color=False,
    )
    _add_common(report)

    verify = commands.add_parser(
        "verify",
        help="rebuild read-only and compare one existing report",
        allow_abbrev=False,
        color=False,
    )
    _add_common(verify)
    verify.add_argument(
        "--candidate",
        required=True,
        help="direct child existing report file name",
    )
    return parser


def _read_child(name: str) -> bytes:
    try:
        payload = _files.read_candidate(name, _files.MAX_INPUT_BYTES)
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _Failure("input_unreadable") from None
    if len(payload) > _files.MAX_INPUT_BYTES:
        raise _Failure("input_too_large")
    return payload


def _read_candidate(name: str, expected_length: int) -> bytes:
    try:
        payload = _files.read_candidate(name, expected_length)
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _Failure("candidate_unreadable") from None
    return payload


def _decode(payload: bytes) -> Any:
    try:
        return _audit.decode_json(payload)
    except _audit._InvalidJson:
        raise _Failure("invalid_json") from None


def _measure_pdf(name: str) -> tuple[str, int]:
    try:
        return _pdf_bytes.measure_pdf(
            name,
            max_bytes=MAX_PDF_BYTES,
            check_deadline=lambda: None,
        )
    except _pdf_bytes.PdfFailure as failure:
        raise _Failure(failure.code) from None


def _validate_names(names: list[str]) -> None:
    try:
        for name in names:
            _files.validate_child_name(name)
    except _files.PathUsageError:
        raise _Usage from None
    for index, name in enumerate(names):
        for other in names[index + 1 :]:
            if _files.same_child_name(name, other):
                raise _Usage


def _selected_names(args: argparse.Namespace) -> list[str]:
    names = [args.pdf, args.pages, args.case, *args.source]
    if args.review is not None:
        names.append(args.review)
    if args.command == "verify":
        names.append(args.candidate)
    return names


def _stdout(payload: bytes) -> None:
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        raise _OutputError from None


def _run(args: argparse.Namespace) -> int:
    if len(args.source) > rr.MAX_SOURCES:
        raise _Usage
    try:
        _files.secure_chdir(args.root)
    except _files.PathUsageError:
        raise _Usage from None
    _validate_names(_selected_names(args))

    case_bytes = _read_child(args.case)
    case = rr.parse_case(_decode(case_bytes))

    pdf_sha256, pdf_bytes = _measure_pdf(args.pdf)

    pages_bytes = _read_child(args.pages)
    pages_value = _decode(pages_bytes)

    sources = []
    for name in args.source:
        payload = _read_child(name)
        sources.append(
            rr.parse_source(
                _decode(payload),
                file_sha256=hashlib.sha256(payload).hexdigest(),
                file_bytes=len(payload),
            )
        )

    adjudication = None
    adjudication_sha256 = None
    adjudication_bytes = None
    if args.review is not None:
        payload = _read_child(args.review)
        adjudication = rr.parse_adjudication(_decode(payload))
        adjudication_sha256 = hashlib.sha256(payload).hexdigest()
        adjudication_bytes = len(payload)

    report, payload = rr.build_report(
        case=case,
        pages_value=pages_value,
        pdf_sha256=pdf_sha256,
        pdf_bytes=pdf_bytes,
        pages_file_sha256=hashlib.sha256(pages_bytes).hexdigest(),
        pages_file_bytes=len(pages_bytes),
        case_file_sha256=hashlib.sha256(case_bytes).hexdigest(),
        case_file_bytes=len(case_bytes),
        sources=sources,
        adjudication=adjudication,
        adjudication_file_sha256=adjudication_sha256,
        adjudication_file_bytes=adjudication_bytes,
    )

    if args.command == "verify":
        candidate = _read_candidate(args.candidate, len(payload))
        if candidate != payload:
            raise rr.ContractError("candidate_mismatch")
        receipt = json_bytes(rr.result_document(report, payload))
        _stdout(receipt)
        return 0 if report["status"] == "complete" else 1

    _stdout(payload)
    return 0 if report["status"] == "complete" else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        return _run(args)
    except _Usage:
        _write_stderr("usage_error\n")
        return 2
    except _Failure as failure:
        _write_stderr(f"{failure.code}\n")
        return 3
    except rr.ContractError as failure:
        _write_stderr(f"{failure.code}\n")
        return 3
    except _OutputError:
        _write_stderr("output_error\n")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
