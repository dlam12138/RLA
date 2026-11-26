"""Read-only CLI for explicitly selected workflow observation ledgers."""

from __future__ import annotations

import argparse
from typing import Any

from . import _audit, _files, _workflow_observation as observation
from ._cli import _FixedArgumentParser, _write_stderr, _write_stdout
from ._strict_json import json_bytes


class _Usage(Exception):
    """The command, selected root, or file names are not acceptable."""


class _Failure(Exception):
    """A fixed ledger or candidate diagnostic."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _OnceAction(argparse.Action):
    """Reject an option repeated on one command line."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "option may be specified once")
        setattr(namespace, self.dest, values)


def _failure(code: str) -> int:
    _write_stderr(f"{code}\n")
    return 2 if code == "usage_error" else 3


def _parser() -> _FixedArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla workflow-observation",
        description=(
            "Read one explicitly selected two-week workflow observation "
            "ledger and render or byte-verify its deterministic report."
        ),
        epilog=(
            "This command is read-only. Reports and assessments are evidence "
            "for human review and never authorize workflow writes."
        ),
        allow_abbrev=False,
        color=False,
    )
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True
    )
    for command in ("report", "verify"):
        subparser = commands.add_parser(
            command,
            help=(
                "render a report to stdout"
                if command == "report"
                else "byte-verify a caller-saved report"
            ),
            allow_abbrev=False,
            color=False,
        )
        subparser.add_argument(
            "--root",
            required=True,
            action=_OnceAction,
            help="trusted local directory (absolute drive path)",
        )
        subparser.add_argument(
            "--ledger",
            required=True,
            action=_OnceAction,
            help="direct child ledger JSON file name",
        )
        if command == "verify":
            subparser.add_argument(
                "--candidate",
                required=True,
                action=_OnceAction,
                help="direct child candidate report JSON file name",
            )
    return parser


def _validate_names(names: list[str]) -> None:
    for name in names:
        try:
            _files.validate_child_name(name)
        except _files.PathUsageError:
            raise _Usage from None
        if not name.lower().endswith(".json"):
            raise _Usage


def _load_ledger(name: str) -> tuple[bytes, Any, Any]:
    try:
        payload, identity = _files.read_input_with_identity(
            name, verify_stability=True
        )
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _Failure("ledger_unreadable") from None
    try:
        value = _audit.decode_json(payload)
    except _audit._InvalidJson:
        raise _Failure("invalid_json") from None
    try:
        report = observation.build_report(value, payload)
    except observation.ContractError as exc:
        raise _Failure(exc.code) from None
    return payload, identity, report


def _status_code(report: dict[str, Any]) -> int:
    return 0 if report["status"] == "complete" else 1


def _deliver(payload: bytes, status_code: int) -> int:
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        _write_stderr("output_error\n")
        return 4
    return status_code


def _run(args: argparse.Namespace) -> int:
    try:
        _files.secure_chdir(args.root)
    except _files.PathUsageError:
        raise _Usage from None

    names = [args.ledger]
    if args.command == "verify":
        names.append(args.candidate)
    _validate_names(names)
    if args.command == "verify" and _files.same_child_name(
        args.ledger, args.candidate
    ):
        raise _Usage
    if args.command == "verify" and _files.same_child_file(
        args.ledger, args.candidate
    ):
        raise _Usage

    ledger_bytes, ledger_identity, report = _load_ledger(args.ledger)
    try:
        expected_report = json_bytes(report)
    except (TypeError, ValueError, RecursionError):
        _write_stderr("output_error\n")
        return 4

    if args.command == "report":
        return _deliver(expected_report, _status_code(report))

    try:
        candidate = _files.read_candidate(
            args.candidate,
            len(expected_report),
            input_stat=ledger_identity,
        )
    except _files.PathUsageError:
        raise _Usage from None
    except _files.InputUnreadable:
        raise _Failure("candidate_unreadable") from None
    if candidate != expected_report:
        raise _Failure("candidate_mismatch")

    receipt = observation.verification_receipt(report, expected_report)
    try:
        payload = json_bytes(receipt)
    except (TypeError, ValueError, RecursionError):
        _write_stderr("output_error\n")
        return 4
    return _deliver(payload, _status_code(report))


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        return _run(args)
    except _Usage:
        return _failure("usage_error")
    except _Failure as exc:
        return _failure(exc.code)


if __name__ == "__main__":
    raise SystemExit(main())
