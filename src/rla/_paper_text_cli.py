"""Command-line entry point for the P3 offline paper-text artifact.

The user selects one local PDF, one offline page-text document, and one
request document. ``plan`` freezes the exact source, evidence, request,
version, target name, and root identity and prints the plan with its SHA-256.
``submit`` re-freezes the plan, requires the caller to echo that digest,
optionally applies a caller-supplied translation return, and exclusively
creates one independent JSON artifact. Only a complete artifact is reused
when its bytes are identical; a partial artifact stays in place and an
independent ``verify`` can match it. ``verify`` rebuilds the same artifact
read-only and compares the existing bytes.

Before a submit reports success, the held deadline and every frozen input are
checked again after the create-or-reuse stage. A created artifact stays in
place when that check fails: the receipt names the specific reason and adds
the partial-output hint with exit ``4``. A reuse made no new write, so the
same failure exits ``3`` with only the reason. A failed stdout receipt after
a stable create likewise keeps the ``created`` state and the partial hint.

The PDF is type-checked and hashed when the plan is frozen, when a return is
applied, and before an artifact is published. The type check requires the
bytes actually read to start with ``%PDF-``; it does not parse the page count
or body. Page text is never parsed from the PDF by RLA: the artifact records
that the page evidence is an offline declaration and that coverage of the
PDF's own text layer is unverified.

All paths are separate direct child names of one trusted local root. Fixed
diagnostics go to stderr and never contain a path or document text. Exit
codes are ``0`` for complete/matched/reused, ``1`` for usable partial
coverage, ``2`` for usage, ``3`` for input, evidence, approval, quota, or
timeout errors, and ``4`` for output failures.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import time
from typing import Any

from . import _audit, _files, _paper_text
from ._cli import (
    _FixedArgumentParser,
    _output_error,
    _write_stderr,
    _write_stdout,
)

MAX_PDF_BYTES = 256 * 1024 * 1024
_READ_CHUNK = 1024 * 1024
_PDF_SIGNATURE = b"%PDF-"
_HEX_RE = re.compile(r"[0-9a-f]{64}")


class _Usage(Exception):
    """One command-line value or child name is not acceptable."""


class _Failure(Exception):
    """A fixed input, evidence, approval, quota, or timeout diagnostic."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _OutputError(Exception):
    """An artifact or stdout delivery failed."""

    def __init__(self, code: str, *, created: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.created = created


def _monotonic_ns() -> int:
    return time.monotonic_ns()


def _expired(deadline_ns: int) -> bool:
    return _monotonic_ns() >= deadline_ns


def _check_deadline(deadline_ns: int) -> None:
    if _expired(deadline_ns):
        raise _Failure("timeout")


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
        "--request",
        required=True,
        help="direct child processing request JSON file name",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="direct child artifact file name",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla paper-text",
        description=(
            "Freeze, submit, or verify one offline paper-text extraction and "
            "translation artifact."
        ),
        allow_abbrev=False,
        color=False,
    )
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True
    )

    plan = commands.add_parser(
        "plan",
        help="print the frozen plan and its SHA-256 without writing",
        allow_abbrev=False,
        color=False,
    )
    _add_common(plan)

    submit = commands.add_parser(
        "submit",
        help="create one approved artifact or reuse a complete identical one",
        allow_abbrev=False,
        color=False,
    )
    _add_common(submit)
    submit.add_argument(
        "--approve",
        required=True,
        help="64-character lowercase SHA-256 of the frozen plan",
    )
    submit.add_argument(
        "--translation",
        help="optional direct child translation return JSON file name",
    )

    verify = commands.add_parser(
        "verify",
        help="rebuild read-only and compare one existing artifact",
        allow_abbrev=False,
        color=False,
    )
    _add_common(verify)
    verify.add_argument(
        "--translation",
        help="optional direct child translation return JSON file name",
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


def _decode(payload: bytes) -> Any:
    try:
        return _audit.decode_json(payload)
    except _audit._InvalidJson:
        raise _Failure("invalid_json") from None


def _root_sha256() -> str:
    try:
        info = os.stat(".", follow_symlinks=False)
    except (OSError, ValueError):
        raise _Usage from None
    if info.st_dev == 0 or info.st_ino == 0:
        raise _Usage
    material = (
        f"rla-paper-root-v1:{int(info.st_dev)}:{int(info.st_ino)}"
    ).encode("ascii")
    return hashlib.sha256(material).hexdigest()


def _measure_pdf(
    name: str, deadline_ns: int
) -> tuple[str, int]:
    """Type-check and hash one direct child PDF through a bounded read.

    The bytes actually read must begin with ``%PDF-``. This is only a local
    file-type precheck: the page count and body are not parsed, and the
    evidence stays an offline declaration.
    """

    try:
        path_stat = os.lstat(name)
    except (OSError, ValueError):
        raise _Failure("input_unreadable") from None
    try:
        _files._plain_file_stat(path_stat)
    except _files.InputUnreadable:
        raise _Failure("input_unreadable") from None
    if path_stat.st_size > MAX_PDF_BYTES:
        raise _Failure("input_too_large")

    try:
        stream = _files._open_input(name)
    except (OSError, ValueError):
        raise _Failure("input_unreadable") from None

    try:
        try:
            handle_stat = os.fstat(stream.fileno())
        except OSError:
            raise _Failure("input_unreadable") from None
        try:
            _files._plain_file_stat(handle_stat)
        except _files.InputUnreadable:
            raise _Failure("input_unreadable") from None
        if not os.path.samestat(path_stat, handle_stat):
            raise _Failure("input_unreadable")
        if handle_stat.st_size > MAX_PDF_BYTES:
            raise _Failure("input_too_large")

        digest = hashlib.sha256()
        total = 0
        signed = False
        while True:
            _check_deadline(deadline_ns)
            try:
                chunk = stream.read(_READ_CHUNK)
            except (OSError, ValueError):
                raise _Failure("input_unreadable") from None
            if not chunk:
                break
            if not signed:
                if not chunk.startswith(_PDF_SIGNATURE):
                    raise _Failure("pdf_signature_missing")
                signed = True
            total += len(chunk)
            if total > MAX_PDF_BYTES:
                raise _Failure("input_too_large")
            digest.update(chunk)

        if not signed:
            raise _Failure("pdf_signature_missing")

        try:
            after_stat = os.fstat(stream.fileno())
        except OSError:
            raise _Failure("input_unreadable") from None
        if not _files._same_identity(handle_stat, after_stat):
            raise _Failure("input_unreadable")
    finally:
        try:
            stream.close()
        except OSError:
            pass

    try:
        path_after = os.lstat(name)
        _files._plain_file_stat(path_after)
    except (OSError, ValueError):
        raise _Failure("input_unreadable") from None
    except _files.InputUnreadable:
        raise _Failure("input_unreadable") from None
    if not _files._same_identity(handle_stat, path_after):
        raise _Failure("input_unreadable")
    if total != handle_stat.st_size:
        raise _Failure("input_unreadable")
    return digest.hexdigest(), total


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


def _deadline(request: dict[str, Any]) -> int:
    timeout_ms = request["limits"]["timeout_ms"]
    return _monotonic_ns() + timeout_ms * 1_000_000


def _stdout(payload: bytes, *, created: bool = False) -> None:
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        raise _OutputError("output_error", created=created) from None


def _status_code(status: str) -> int:
    return 0 if status == "complete" else 1


def _reuse_existing(
    name: str, payload: bytes, *, reusable: bool
) -> str:
    """Read one existing artifact stably and reuse only complete bytes."""

    try:
        candidate = _files.read_candidate(name, len(payload))
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _OutputError("output_error") from None
    if reusable and candidate == payload:
        return "reused"
    raise _OutputError("output_exists")


def _deliver(
    name: str, payload: bytes, *, reusable: bool
) -> str:
    """Create one new artifact or reuse a complete identical one.

    A partial artifact is never reused: a repeated submit preserves the
    existing file and reports ``output_exists`` so the caller uses the
    read-only ``verify`` path to match it. A successful exclusive create is
    read back independently through the same stable, bounded candidate path.
    A short or changed file is reported as a possible partial output and is
    never silently accepted.
    """

    try:
        _files.write_output(name, payload)
    except _files.PathUsageError:
        raise _Usage from None
    except _files.OutputFailure as failure:
        if failure.created:
            raise _OutputError("output_error", created=True) from None
        return _reuse_existing(
            name, payload, reusable=reusable
        )

    try:
        readback = _files.read_candidate(name, len(payload))
    except (_files.PathUsageError, _files.InputUnreadable):
        raise _OutputError("output_error", created=True) from None
    if readback != payload:
        raise _OutputError("output_error", created=True)
    return "created"


def _confirm_inputs_unchanged(
    plan: dict[str, Any],
    *,
    pdf_name: str,
    pdf_sha256: str,
    pdf_bytes: int,
    pages_name: str,
    request_name: str,
    translation_name: str | None,
    translation_bytes: bytes | None,
    deadline_ns: int,
) -> None:
    """Confirm the deadline, source, inputs, and return still match."""

    _check_deadline(deadline_ns)
    current_sha256, current_bytes = _measure_pdf(pdf_name, deadline_ns)
    if (current_sha256, current_bytes) != (pdf_sha256, pdf_bytes):
        raise _Failure("source_changed")
    _check_deadline(deadline_ns)

    for key, name in (("pages", pages_name), ("request", request_name)):
        payload = _read_child(name)
        if (
            hashlib.sha256(payload).hexdigest()
            != plan["inputs"][key]["sha256"]
        ):
            raise _Failure("input_changed")
        _check_deadline(deadline_ns)

    if translation_name is not None:
        if translation_bytes is None:
            raise _Failure("return_changed")
        payload = _read_child(translation_name)
        if payload != translation_bytes:
            raise _Failure("return_changed")
        _check_deadline(deadline_ns)


def _read_artifact(name: str, expected_length: int) -> bytes:
    try:
        candidate = _files.read_candidate(name, expected_length)
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _Failure("artifact_unreadable") from None
    if len(candidate) != expected_length:
        raise _Failure("artifact_mismatch")
    return candidate


def _prepare_plan(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], str, int, str, int]:
    """Read the selected inputs and build the frozen plan."""

    root = args.root
    names = [args.pdf, args.pages, args.request, args.output]
    translation_name = getattr(args, "translation", None)
    if translation_name is not None:
        names.append(translation_name)

    try:
        _files.secure_chdir(root)
    except _files.PathUsageError:
        raise _Usage from None
    _validate_names(names)
    root_sha256 = _root_sha256()

    request_bytes = _read_child(args.request)
    request_value = _decode(request_bytes)
    request = _paper_text.parse_request(request_value)
    deadline_ns = _deadline(request)
    _check_deadline(deadline_ns)

    pdf_sha256, pdf_bytes = _measure_pdf(args.pdf, deadline_ns)
    _check_deadline(deadline_ns)

    pages_bytes = _read_child(args.pages)
    pages_value = _decode(pages_bytes)
    _check_deadline(deadline_ns)

    plan, plan_sha256 = _paper_text.build_plan(
        pdf_name=args.pdf,
        pdf_sha256=pdf_sha256,
        pdf_bytes=pdf_bytes,
        pages_name=args.pages,
        pages_file_bytes=len(pages_bytes),
        pages_sha256=hashlib.sha256(pages_bytes).hexdigest(),
        pages_value=pages_value,
        request_name=args.request,
        request_file_bytes=len(request_bytes),
        request_sha256=hashlib.sha256(request_bytes).hexdigest(),
        request_value=request_value,
        output_name=args.output,
        root_sha256=root_sha256,
    )
    _check_deadline(deadline_ns)
    return plan, plan_sha256, deadline_ns, pdf_sha256, pdf_bytes


def _run(args: argparse.Namespace) -> int:
    (
        plan,
        plan_sha256,
        deadline_ns,
        pdf_sha256,
        pdf_bytes,
    ) = _prepare_plan(args)

    if args.command == "plan":
        payload = _paper_text.render_plan(plan, plan_sha256)
        _check_deadline(deadline_ns)
        _stdout(payload)
        return _status_code(plan["coverage"]["extraction_status"])

    if args.command == "submit":
        if (
            type(args.approve) is not str
            or _HEX_RE.fullmatch(args.approve) is None
        ):
            raise _Usage
        if args.approve != plan_sha256:
            raise _Failure("approval_mismatch")

    translation_name = getattr(args, "translation", None)
    translation_bytes = None
    translation_value = None
    if translation_name is not None:
        translation_bytes = _read_child(translation_name)
        translation_value = _decode(translation_bytes)
    _check_deadline(deadline_ns)

    artifact, payload = _paper_text.compose_artifact(
        plan,
        plan_sha256,
        translation_name=translation_name,
        translation_bytes=translation_bytes,
        translation_value=translation_value,
    )
    _check_deadline(deadline_ns)

    if args.command == "verify":
        candidate = _read_artifact(args.output, len(payload))
        if candidate != payload:
            raise _Failure("artifact_mismatch")
        result = _paper_text.result_document(
            "verify", "matched", artifact, payload
        )
        _check_deadline(deadline_ns)
        _stdout(_paper_text.json_bytes(result))
        return _status_code(artifact["status"])

    # A publish first re-reads the source and the return so a change after
    # the artifact was rendered fails before anything is created.
    _confirm_inputs_unchanged(
        plan,
        pdf_name=args.pdf,
        pdf_sha256=pdf_sha256,
        pdf_bytes=pdf_bytes,
        pages_name=args.pages,
        request_name=args.request,
        translation_name=translation_name,
        translation_bytes=translation_bytes,
        deadline_ns=deadline_ns,
    )

    delivery = _deliver(
        args.output,
        payload,
        reusable=artifact["status"] == "complete",
    )

    # The held deadline and every frozen input are checked again after the
    # create-or-reuse stage. A created artifact stays in place; its receipt
    # names the reason and warns that a partial output may exist. A reuse
    # made no new write, so it fails as an ordinary input or deadline error.
    try:
        _confirm_inputs_unchanged(
            plan,
            pdf_name=args.pdf,
            pdf_sha256=pdf_sha256,
            pdf_bytes=pdf_bytes,
            pages_name=args.pages,
            request_name=args.request,
            translation_name=translation_name,
            translation_bytes=translation_bytes,
            deadline_ns=deadline_ns,
        )
        result = _paper_text.result_document(
            "submit", delivery, artifact, payload
        )
        _check_deadline(deadline_ns)
    except _Failure as failure:
        if delivery == "created":
            _write_stderr(f"{failure.code}\n")
            _write_stderr("partial_output_possible\n")
            return 4
        raise

    _stdout(
        _paper_text.json_bytes(result),
        created=delivery == "created",
    )
    return _status_code(artifact["status"])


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
    except _paper_text.ContractError as failure:
        _write_stderr(f"{failure.code}\n")
        return 3
    except _OutputError as failure:
        if failure.created:
            return _output_error(True)
        _write_stderr("output_error\n")
        if failure.code == "output_exists":
            _write_stderr("output_exists\n")
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
