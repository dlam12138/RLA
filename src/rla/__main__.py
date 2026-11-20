"""Command-line entry point for the synthetic read-only audit."""

from __future__ import annotations

import argparse
import sys

from . import _audit, _files, _report


class _FixedArgumentParser(argparse.ArgumentParser):
    """Report command-line errors without echoing arbitrary argument text."""

    def error(self, message: str) -> None:
        _write_stderr("usage_error\n")
        raise SystemExit(2)

    def print_help(self, file=None) -> None:
        if file is not None:
            super().print_help(file)
            return

        try:
            _write_stdout(self.format_help().encode("utf-8"))
        except (OSError, ValueError):
            _write_stderr("output_error\n")
            raise SystemExit(4)


def _build_parser() -> argparse.ArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla",
        description=(
            "Read one synthetic manifest from a trusted local directory and "
            "render an audit summary."
        ),
        allow_abbrev=False,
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


def _write_stderr(message: str) -> None:
    stream = sys.stderr
    if stream is None:
        return
    payload = message.encode("utf-8")
    try:
        binary = getattr(stream, "buffer", None)
        if binary is None:
            stream.write(message)
            stream.flush()
            return

        # Keep diagnostics out of the buffered layer too: if stderr is also
        # unavailable, a failed flush must not leave bytes for shutdown.
        raw = getattr(binary, "raw", None)
        if raw is not None:
            _write_all(raw, payload)
            raw.flush()
            return

        binary.write(payload)
        binary.flush()
    except Exception:
        pass


def _write_all(stream, payload: bytes) -> None:
    view = memoryview(payload)
    while view:
        written = stream.write(view)
        if written is None or written <= 0:
            raise OSError("short write")
        view = view[written:]


def _write_stdout(payload: bytes) -> None:
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:
        raise OSError("stdout has no binary buffer")

    # Write through the raw layer so a failed write never leaves data in
    # sys.stdout's buffer for the interpreter to flush again at shutdown.
    raw = getattr(buffer, "raw", None)
    if raw is None:
        written = buffer.write(payload)
        if written != len(payload):
            raise OSError("short write")
        buffer.flush()
        return

    _write_all(raw, payload)
    raw.flush()


def _audit_exit_code(summary: dict) -> int:
    if summary.get("status") == "complete":
        return 0
    if summary.get("status") == "partial":
        return 1
    return 3


def _output_error(created: bool) -> int:
    if created:
        _write_stderr("output_error\npartial_output_possible\n")
    else:
        _write_stderr("output_error\n")
    return 4


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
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
