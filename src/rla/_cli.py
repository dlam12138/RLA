"""Shared command-line parsing and fixed diagnostics for RLA entry points.

The public ``python -m rla`` entry point and the internal CSL intake prototype
must produce the same fixed diagnostics and survive the same broken-pipe
conditions. Sharing this small layer keeps both paths on one implementation
without importing either executable module from the other.
"""

from __future__ import annotations

import argparse
import sys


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


def _output_error(created: bool) -> int:
    if created:
        _write_stderr("output_error\npartial_output_possible\n")
    else:
        _write_stderr("output_error\n")
    return 4
