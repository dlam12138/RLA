"""CLI for the read-only P5 cross-store recovery-readiness report."""

from __future__ import annotations

import argparse
from typing import Any

from . import _recovery_readiness as readiness
from ._cli import _FixedArgumentParser, _write_stderr, _write_stdout


class _OnceAction(argparse.Action):
    """Reject repeated scalar options, including repeated identical values."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "option may be specified once")
        setattr(namespace, self.dest, values)


class _ReadinessArgumentParser(_FixedArgumentParser):
    """Keep this command's help delivery inside the fixed output boundary."""

    def print_help(self, file=None):
        if file is not None:
            super().print_help(file)
            return
        try:
            _write_stdout(self.format_help().encode("utf-8"))
        except Exception:
            _write_stderr("output_error\n")
            raise SystemExit(4)


def _parser() -> _FixedArgumentParser:
    parser = _ReadinessArgumentParser(
        prog="python -m rla recovery-readiness",
        description=(
            "Read explicitly selected local stores and render or byte-verify "
            "an independent recovery-readiness report."
        ),
        epilog=(
            "This command is read-only. A ready result records independent "
            "observations and is not a shared recovery transaction."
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
                else "rebuild and byte-verify a saved report"
            ),
            allow_abbrev=False,
            color=False,
        )
        for option, help_text in (
            ("--workbench", "selected P1 workbench directory"),
            ("--intake", "selected P2 intake directory"),
            ("--checkpoint", "selected P2 checkpoint directory"),
            ("--checkpoint-sha256", "approved checkpoint manifest SHA-256"),
        ):
            subparser.add_argument(
                option,
                required=True,
                action=_OnceAction,
                help=help_text,
            )
        subparser.add_argument(
            "--checkpoint-trigger",
            action=_OnceAction,
            help="optional checkpoint trigger ledger directory",
        )
        subparser.add_argument(
            "--root",
            action=_OnceAction,
            help="directory containing explicitly selected JSON evidence",
        )
        subparser.add_argument(
            "--retention",
            nargs=3,
            action=_OnceAction,
            metavar=("GENERATION", "SELECTION.json", "PLAN.json"),
            help="optional retention evidence; its generation uses --checkpoint",
        )
        subparser.add_argument(
            "--generation",
            nargs=2,
            action="append",
            metavar=("GENERATION", "DIRECTORY"),
            help="additional explicitly selected retention generation",
        )
        subparser.add_argument(
            "--observation",
            nargs=2,
            action=_OnceAction,
            metavar=("LEDGER.json", "OBSERVATION.json"),
            help="optional workflow observation ledger and report evidence",
        )
        if command == "verify":
            subparser.add_argument(
                "--candidate",
                required=True,
                action=_OnceAction,
                help="direct child candidate report JSON file name",
            )
    return parser


def _failure(code: str, status_code: int) -> int:
    _write_stderr(f"{code}\n")
    return status_code


def _run(args: argparse.Namespace) -> int:
    payload, status_code = readiness.build_report(args)
    try:
        _write_stdout(payload)
    except Exception:
        return _failure("output_error", 4)
    return status_code


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        return _run(args)
    except readiness.UsageError:
        return _failure("usage_error", 2)
    except readiness.EvidenceFailure as exc:
        return _failure(exc.code, 3)
    except readiness.OutputFailure:
        return _failure("output_error", 4)


if __name__ == "__main__":
    raise SystemExit(main())
