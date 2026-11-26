"""CLI boundary tests for the offline recovery-readiness command."""

from __future__ import annotations

import io
import json
import unittest
from unittest import mock

import _support  # noqa: F401 - selects the source tree for isolated tests

from rla import _recovery_readiness_cli
from test_recovery_readiness import RecoveryFixtureMixin


class _Stdout:
    def __init__(self, buffer=None):
        self.buffer = io.BytesIO() if buffer is None else buffer


class _FailingBuffer:
    def __init__(self, failure):
        self.failure = failure
        self.payload = bytearray()

    def write(self, payload):
        if self.failure == "write":
            raise BrokenPipeError("closed pipe")
        self.payload.extend(payload)
        return len(payload)

    def flush(self):
        if self.failure == "flush":
            raise OSError("flush failed")


class RecoveryReadinessCLITests(RecoveryFixtureMixin, unittest.TestCase):
    def invoke(self, arguments):
        stdout = _Stdout()
        stderr = io.StringIO()
        with (
            mock.patch("sys.stdout", stdout),
            mock.patch("sys.stderr", stderr),
        ):
            status = _recovery_readiness_cli.main(arguments)
        return status, stdout.buffer.getvalue(), stderr.getvalue()

    def base_arguments(self, command="report", *, root=False, candidate=None):
        arguments = [
            command,
            "--workbench",
            str(self.workbench),
            "--intake",
            str(self.intake),
            "--checkpoint",
            str(self.checkpoint),
            "--checkpoint-sha256",
            self.checkpoint_sha256,
        ]
        if root:
            arguments.extend(("--root", str(self.evidence_root)))
        if command == "verify":
            arguments.extend(("--candidate", candidate or "candidate.json"))
        return arguments

    def test_report_writes_one_canonical_document_and_exit_status(self):
        status, stdout, stderr = self.invoke(self.base_arguments())
        self.assertEqual(status, 0)
        self.assertEqual(stderr, "")
        document = json.loads(stdout)
        self.assertEqual(document["kind"], "rla_recovery_readiness_report")
        self.assertEqual(document["status"], "ready")
        self.assertTrue(stdout.endswith(b"\n"))

    def test_candidate_unreadable_and_mismatch_use_fixed_diagnostics(self):
        arguments = self.base_arguments("verify", root=True)
        status, stdout, stderr = self.invoke(arguments)
        self.assertEqual((status, stdout, stderr), (3, b"", "candidate_unreadable\n"))

        (self.evidence_root / "candidate.json").write_bytes(b"{}\n")
        status, stdout, stderr = self.invoke(arguments)
        self.assertEqual((status, stdout, stderr), (3, b"", "candidate_mismatch\n"))

    def test_repeated_scalar_options_and_abbreviations_are_rejected(self):
        valid = self.base_arguments()
        duplicate = valid + ["--checkpoint-sha256", self.checkpoint_sha256]
        status, stdout, stderr = self.invoke(duplicate)
        self.assertEqual((status, stdout, stderr), (2, b"", "usage_error\n"))

        equal_form = valid + ["--workbench=" + str(self.workbench)]
        status, stdout, stderr = self.invoke(equal_form)
        self.assertEqual((status, stdout, stderr), (2, b"", "usage_error\n"))

        abbreviated = valid.copy()
        abbreviated[1] = "--workb"
        status, stdout, stderr = self.invoke(abbreviated)
        self.assertEqual((status, stdout, stderr), (2, b"", "usage_error\n"))

    def test_generation_requires_retention_and_root_is_required_for_json(self):
        arguments = self.base_arguments()
        arguments.extend(("--generation", "2", str(self.area / "other")))
        status, stdout, stderr = self.invoke(arguments)
        self.assertEqual((status, stdout, stderr), (2, b"", "usage_error\n"))

        arguments = self.base_arguments()
        arguments.extend(("--retention", "1", "selection.json", "plan.json"))
        status, stdout, stderr = self.invoke(arguments)
        self.assertEqual((status, stdout, stderr), (2, b"", "usage_error\n"))

    def test_stdout_write_and_flush_failures_return_four(self):
        for failure in ("write", "flush"):
            output = _Stdout(_FailingBuffer(failure))
            stderr = io.StringIO()
            with (
                mock.patch("sys.stdout", output),
                mock.patch("sys.stderr", stderr),
                mock.patch.object(
                    _recovery_readiness_cli,
                    "build_report",
                    side_effect=AssertionError("help must not build a report"),
                    create=True,
                ),
            ):
                status = _recovery_readiness_cli.main(["report", "--help"])
            self.assertEqual(status, 4)
            self.assertEqual(stderr.getvalue(), "output_error\n")

    def test_help_output_failure_returns_four(self):
        stdout = _Stdout()
        stderr = io.StringIO()
        with (
            mock.patch("sys.stdout", stdout),
            mock.patch("sys.stderr", stderr),
            mock.patch.object(
                _recovery_readiness_cli,
                "_write_stdout",
                side_effect=OSError("closed"),
            ),
        ):
            status = _recovery_readiness_cli.main(["report", "--help"])
        self.assertEqual(status, 4)
        self.assertEqual(stdout.buffer.getvalue(), b"")
        self.assertEqual(stderr.getvalue(), "output_error\n")


if __name__ == "__main__":
    unittest.main()
