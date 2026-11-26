"""Command-line entry point for the offline synthetic audit and CSL report."""

from __future__ import annotations

import argparse
import sys

from . import _audit, _csl_intake, _files, _report
from ._cli import (
    _FixedArgumentParser,
    _output_error,
    _write_stderr,
    _write_stdout,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla",
        description=(
            "Read one synthetic manifest from a trusted local directory and "
            "render an audit summary."
        ),
        epilog=(
            "Offline CSL JSON report: python -m rla csl-report --help; "
            "Zotero local read and attachment import: "
            "python -m rla zotero --help; "
            "Offline record review: python -m rla review-record --help; "
            "Isolated local workbench: python -m rla workbench --help; "
            "P2 recoverable intake: python -m rla intake --help; "
            "P3 offline paper text: python -m rla paper-text --help; "
            "P4 offline research review: python -m rla research-review --help; "
            "Plugin results: python -m rla plugin-result --help; "
            "P5 workflow observation: "
            "python -m rla workflow-observation --help"
        ),
        allow_abbrev=False,
        color=False,
    )
    parser.add_argument(
        "--root",
        required=True,
        help="trusted local synthetic directory (absolute drive path)",
    )
    parser.add_argument(
        "--input",
        required=True,
        help="direct child file name of the manifest",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="summary view (default: json)",
    )
    parser.add_argument(
        "--output",
        help="new direct child file name (default: stdout)",
    )
    return parser


def _audit_exit_code(summary: dict) -> int:
    if summary.get("status") == "complete":
        return 0
    if summary.get("status") == "partial":
        return 1
    return 3


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["recovery-readiness"]:
        from . import _recovery_readiness_cli

        return _recovery_readiness_cli.main(arguments[1:])
    if arguments[:1] == ["intake"]:
        from . import _intake_cli

        return _intake_cli.main(arguments[1:])
    if arguments[:1] == ["paper-text"]:
        from . import _paper_text_cli

        return _paper_text_cli.main(arguments[1:])
    if arguments[:1] == ["research-review"]:
        from . import _research_review_cli

        return _research_review_cli.main(arguments[1:])
    if arguments[:1] == ["plugin-result"]:
        from . import _plugin_results_cli

        return _plugin_results_cli.main(arguments[1:])
    if arguments[:1] == ["workflow-observation"]:
        from . import _workflow_observation_cli

        return _workflow_observation_cli.main(arguments[1:])
    if arguments[:1] == ["workbench"]:
        from . import _workbench_http

        return _workbench_http.main(arguments[1:])
    if arguments[:1] == ["csl-report"]:
        return _csl_intake.main(arguments[1:], public=True)
    if arguments[:1] == ["review-record"]:
        from . import _record_review

        return _record_review.main(arguments[1:])
    if arguments[:1] == ["zotero"]:
        from . import _zotero_cli

        return _zotero_cli.main(arguments[1:])

    parser = _build_parser()
    try:
        args = parser.parse_args(arguments)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        _files.secure_chdir(args.root)
        _files.validate_child_name(args.input)
        if args.output is not None:
            _files.validate_child_name(args.output)
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2

    if args.output is not None and _files.same_child_name(
        args.input, args.output
    ):
        return _output_error(created=False)

    try:
        data = _files.read_input(args.input)
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2
    except _files.InputUnreadable:
        summary = _audit.error_summary("input_unreadable", "manifest")
    else:
        summary = _audit.audit_bytes(data)

    if args.format == "json":
        payload = _report.render_json(summary)
    else:
        payload = _report.render_markdown(summary)
    status_code = _audit_exit_code(summary)

    if args.output is None:
        try:
            _write_stdout(payload)
        except (OSError, ValueError):
            _write_stderr("output_error\n")
            return 4
        return status_code

    try:
        _files.write_output(args.output, payload)
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2
    except _files.OutputFailure as failure:
        return _output_error(failure.created)
    return status_code


if __name__ == "__main__":
    raise SystemExit(main())
