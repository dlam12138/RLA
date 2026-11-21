"""Command-line entry point for the read-only Zotero 10 Local API adapter.

``probe`` and ``inspect`` use the loopback client directly. ``plan``,
``import``, and ``verify`` call the attachment-import gateway directly.

Normal results use ASCII-escaped JSON with LF on stdout. ``verify`` reports
its structured status the same way. Every fixed failure diagnostic goes to
stderr; a partial import adds ``partial_output_possible``. A broken output
pipe reports ``output_error`` and exits 4. Response bodies, paths, and
exception text are never echoed.
"""

from __future__ import annotations

import argparse
import json
from typing import Any, Callable

from . import _attachment_import
from ._cli import _FixedArgumentParser, _write_stderr, _write_stdout
from ._zotero_local import DEFAULT_PORT, ZoteroError, ZoteroLocal

_ROLES = ("pdf", "si")
_OUTPUT_FAILURE_CODES = frozenset({"output_error", "partial_output_possible"})


def _json_bytes(value: Any) -> bytes:
    # Escape non-ASCII, control, and surrogate code points so a title or path
    # cannot write terminal control bytes through stdout.
    text = json.dumps(value, ensure_ascii=True, indent=2) + "\n"
    return text.encode("utf-8")


def _deliver(value: Any, status_code: int = 0) -> int:
    try:
        payload = _json_bytes(value)
    except (TypeError, ValueError, RecursionError):
        _write_stderr("output_error\n")
        return 4
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        _write_stderr("output_error\n")
        return 4
    return status_code


def _failure(code: str) -> int:
    _write_stderr(f"{code}\n")
    return 2 if code == "usage_error" else 3


def _import_failure(failure: _attachment_import.ImportFailure) -> int:
    code = failure.code
    partial = failure.partial
    if partial:
        _write_stderr(f"{code}\npartial_output_possible\n")
    else:
        _write_stderr(f"{code}\n")
    if code == "usage_error":
        return 2
    if partial or code in _OUTPUT_FAILURE_CODES:
        return 4
    return 3


def _attachment_arguments(args: argparse.Namespace) -> tuple[Any, ...]:
    return (
        args.server_id,
        args.item,
        args.attachment,
        args.source,
        args.output_root,
        args.name,
        args.role,
    )


def _run_attachment(
    function: Callable[..., Any],
    args: argparse.Namespace,
    arguments: tuple[Any, ...],
) -> int:
    try:
        result = function(ZoteroLocal(port=args.port), *arguments)
    except _attachment_import.ImportFailure as exc:
        return _import_failure(exc)
    except ZoteroError as exc:
        return _failure(exc.code)
    return _deliver(result)


def _run_probe(args: argparse.Namespace) -> int:
    try:
        result = ZoteroLocal(port=args.port).probe()
    except ZoteroError as exc:
        return _failure(exc.code)
    return _deliver(result)


def _run_inspect(args: argparse.Namespace) -> int:
    try:
        result = ZoteroLocal(port=args.port).inspect(
            args.server_id, args.item, args.attachment
        )
    except ZoteroError as exc:
        return _failure(exc.code)
    return _deliver(result)


def _run_plan(args: argparse.Namespace) -> int:
    return _run_attachment(
        _attachment_import.freeze, args, _attachment_arguments(args)
    )


def _run_import(args: argparse.Namespace) -> int:
    arguments = (*_attachment_arguments(args), args.approve)
    return _run_attachment(_attachment_import.apply, args, arguments)


def _run_verify(args: argparse.Namespace) -> int:
    try:
        result = _attachment_import.verify(args.output_root, args.name)
    except _attachment_import.ImportFailure as exc:
        return _import_failure(exc)
    except ZoteroError as exc:
        return _failure(exc.code)
    status_code = 0 if result.get("status") == "complete" else 4
    return _deliver(result, status_code)


def _add_port_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"loopback port (default: {DEFAULT_PORT})",
    )


def _add_import_arguments(
    parser: argparse.ArgumentParser, *, require_approval: bool
) -> None:
    parser.add_argument(
        "--server-id", required=True, help="verified 12-character instance ID"
    )
    parser.add_argument("--item", required=True, help="parent item key")
    parser.add_argument(
        "--attachment", required=True, help="child attachment item key"
    )
    parser.add_argument(
        "--source", required=True, help="absolute source file path"
    )
    parser.add_argument(
        "--output-root", required=True, help="absolute output root directory"
    )
    parser.add_argument(
        "--name", required=True, help="new output directory name"
    )
    parser.add_argument(
        "--role", required=True, choices=_ROLES, help="attachment role"
    )
    _add_port_argument(parser)
    if require_approval:
        parser.add_argument(
            "--approve", required=True, help="approved plan SHA-256"
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla zotero",
        description=(
            "Read one explicitly selected Zotero 10 Local API instance over "
            "the loopback interface."
        ),
        allow_abbrev=False,
        color=False,
    )
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True
    )

    probe = commands.add_parser(
        "probe",
        help="check the instance and print its identity",
        allow_abbrev=False,
        color=False,
    )
    _add_port_argument(probe)

    inspect = commands.add_parser(
        "inspect",
        help="read one parent item and an optional attachment",
        allow_abbrev=False,
        color=False,
    )
    inspect.add_argument(
        "--server-id", required=True, help="verified 12-character instance ID"
    )
    inspect.add_argument("--item", required=True, help="parent item key")
    inspect.add_argument(
        "--attachment", help="optional child attachment item key"
    )
    _add_port_argument(inspect)

    plan = commands.add_parser(
        "plan",
        help="freeze an attachment import plan",
        allow_abbrev=False,
        color=False,
    )
    _add_import_arguments(plan, require_approval=False)

    import_command = commands.add_parser(
        "import",
        help="apply an approved attachment import plan",
        allow_abbrev=False,
        color=False,
    )
    _add_import_arguments(import_command, require_approval=True)

    verify = commands.add_parser(
        "verify",
        help="read back one output directory",
        allow_abbrev=False,
        color=False,
    )
    verify.add_argument(
        "--output-root", required=True, help="absolute output root directory"
    )
    verify.add_argument("--name", required=True, help="output directory name")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    handlers = {
        "probe": _run_probe,
        "inspect": _run_inspect,
        "plan": _run_plan,
        "import": _run_import,
        "verify": _run_verify,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
