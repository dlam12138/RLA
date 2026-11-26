"""Synthetic-only CLI and file-boundary tests for workflow observations."""

from __future__ import annotations

import ctypes
import hashlib
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import _support

from rla import _audit, _files, _strict_json
from rla import _workflow_observation as wo
from rla import _workflow_observation_cli as cli

LIMITS = {
    "min_completed": 2,
    "max_human_seconds_per_completed": 120,
    "max_corrections_per_100_completed": 50,
    "max_model_cost_micros": 250_000,
}


def row(day: str, **overrides):
    value = {
        "date": day,
        "workflow": "intake_review",
        "completed": 0,
        "failed": 0,
        "human_seconds": 0,
        "corrections": 0,
        "cost_basis": "no_model",
        "model_cost_micros": 0,
    }
    value.update(overrides)
    return value


def sample_ledger(*, partial=False):
    rows = [
        row(
            "2026-11-01", completed=2, human_seconds=240, corrections=1,
            cost_basis="reported", model_cost_micros=250_000,
        )
    ]
    stop = 1 if partial else 14
    rows.extend(
        row((date(2026, 11, 1) + timedelta(days=i)).isoformat())
        for i in range(1, stop)
    )
    return {
        "kind": wo.LEDGER_KIND,
        "schema_version": 1,
        "evidence_kind": "synthetic",
        "currency": "CNY",
        "start_date": "2026-11-01",
        "closed_before": "2026-11-02" if partial else "2026-11-15",
        "workflows": [{"workflow": "intake_review", "limits": LIMITS}],
        "observations": rows,
    }


class WorkflowObservationCliTests(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(prefix="rla-workflow-observation-")
        self.root = Path(self._temp.name)
        self.ledger_value = sample_ledger()
        self.ledger_bytes = _strict_json.json_bytes(self.ledger_value)
        self.report = wo.build_report(self.ledger_value, self.ledger_bytes)
        self.report_bytes = _strict_json.json_bytes(self.report)
        self.write("ledger.json", self.ledger_bytes)
        self.write("report.json", self.report_bytes)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    def write(self, name: str, payload: bytes) -> Path:
        path = self.root / name
        path.write_bytes(payload)
        return path

    def args(self, command="report", *, root=None, ledger_name="ledger.json", candidate="report.json"):
        values = [
            "workflow-observation", command,
            "--root", str(self.root if root is None else root),
            "--ledger", ledger_name,
        ]
        if command == "verify":
            values.extend(["--candidate", candidate])
        return values

    def run_cli(self, command="report", **kwargs):
        return _support.run_cli(*self.args(command, **kwargs))

    def main(self, command="report", **kwargs):
        return cli.main(self.args(command, **kwargs)[1:])

    def fixed_error(self, result, code, exit_code):
        self.assertEqual(result.returncode, exit_code)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, (code + "\n").encode("ascii"))

    def test_report_stdout_is_canonical_and_does_not_write_files(self):
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        result = self.run_cli()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, self.report_bytes)
        self.assertEqual(result.stderr, b"")
        after = {p.name: p.read_bytes() for p in self.root.iterdir()}
        self.assertEqual(after, before)

    def test_public_help_registers_workflow_observation(self):
        root_help = _support.run_cli("--help")
        self.assertEqual(root_help.returncode, 0)
        self.assertIn(b"workflow-observation", b"".join(root_help.stdout.split()))
        command_help = _support.run_cli("workflow-observation", "--help")
        self.assertEqual(command_help.returncode, 0)
        self.assertIn(b"report", command_help.stdout)
        self.assertIn(b"verify", command_help.stdout)
        self.assertEqual(command_help.stderr, b"")

    def test_partial_report_is_delivered_with_exit_one(self):
        value = sample_ledger(partial=True)
        self.write("partial.json", _strict_json.json_bytes(value))
        result = self.run_cli(ledger_name="partial.json")
        expected = wo.report_bytes(value, _strict_json.json_bytes(value))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, expected)
        self.assertEqual(result.stderr, b"")

    def test_partial_verify_returns_matched_receipt_and_exit_one(self):
        value = sample_ledger(partial=True)
        source = _strict_json.json_bytes(value)
        self.write("partial.json", source)
        expected = wo.report_bytes(value, source)
        self.write("partial-report.json", expected)
        result = self.run_cli(
            "verify", ledger_name="partial.json", candidate="partial-report.json"
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, b"")
        receipt = _audit.decode_json(result.stdout)
        self.assertEqual(receipt["status"], "matched")
        self.assertEqual(receipt["report_status"], "partial")

    def test_verify_uses_raw_byte_match_and_returns_exact_receipt(self):
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        result = self.run_cli("verify")
        receipt = wo.verification_receipt(self.report, self.report_bytes)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, _strict_json.json_bytes(receipt))
        self.assertEqual(result.stderr, b"")
        self.assertEqual(
            receipt["report_sha256"], hashlib.sha256(self.report_bytes).hexdigest()
        )
        after = {p.name: p.read_bytes() for p in self.root.iterdir()}
        self.assertEqual(after, before)

    def test_candidate_whitespace_bom_crlf_truncation_and_suffix_mismatch(self):
        variants = (
            self.report_bytes.replace(b"\n", b"\n ", 1),
            b"\xef\xbb\xbf" + self.report_bytes,
            self.report_bytes.replace(b"\n", b"\r\n"),
            self.report_bytes[:-1],
            self.report_bytes + b" ",
        )
        for index, payload in enumerate(variants):
            with self.subTest(index=index):
                self.write("candidate.json", payload)
                self.fixed_error(self.run_cli("verify", candidate="candidate.json"), "candidate_mismatch", 3)

    def test_cli_rejects_missing_unreadable_and_overlarge_ledger(self):
        self.fixed_error(self.run_cli(ledger_name="missing.json"), "ledger_unreadable", 3)
        (self.root / "directory.json").mkdir()
        self.fixed_error(self.run_cli(ledger_name="directory.json"), "ledger_unreadable", 3)
        self.write("large.json", b" " * (wo.MAX_INPUT_BYTES + 1))
        self.fixed_error(self.run_cli(ledger_name="large.json"), "ledger_unreadable", 3)

    def test_cli_separates_strict_json_version_and_contract_diagnostics(self):
        self.write("invalid.json", b'{"kind":"rla_workflow_observation_ledger","kind":"again"}')
        self.fixed_error(self.run_cli(ledger_name="invalid.json"), "invalid_json", 3)

        unsupported = sample_ledger()
        unsupported["schema_version"] = 2
        self.write("unsupported.json", _strict_json.json_bytes(unsupported))
        self.fixed_error(self.run_cli(ledger_name="unsupported.json"), "unsupported_version", 3)

        invalid = sample_ledger()
        invalid["observations"][0]["completed"] = True
        self.write("contract.json", _strict_json.json_bytes(invalid))
        self.fixed_error(self.run_cli(ledger_name="contract.json"), "ledger_invalid", 3)

    def test_cli_usage_errors_include_duplicate_missing_extra_and_bad_names(self):
        base = ["report", "--root", str(self.root), "--ledger", "ledger.json"]
        cases = (
            base + ["--root", str(self.root)],
            base + ["--ledger", "ledger.json"],
            base + ["extra"],
            ["report", "--root", str(self.root)],
            ["verify", "--root", str(self.root), "--ledger", "ledger.json"],
            [
                "verify", "--root", str(self.root), "--ledger", "ledger.json",
                "--candidate", "report.json", "--candidate", "report.json",
            ],
        )
        for args in cases:
            with self.subTest(args=args):
                out = _support.run_cli("workflow-observation", *args)
                self.fixed_error(out, "usage_error", 2)
        self.fixed_error(
            _support.run_cli("workflow-observation"), "usage_error", 2
        )
        for bad_name in ("../ledger.json", "nested/file.json", "ledger.txt", "CON.json"):
            with self.subTest(name=bad_name):
                self.fixed_error(self.run_cli(ledger_name=bad_name), "usage_error", 2)

    def test_verify_rejects_lexical_alias_and_invalid_root_forms(self):
        self.fixed_error(
            self.run_cli("verify", candidate="LEDGER.JSON"), "usage_error", 2
        )
        for root in ("\\\\server\\share", "\\\\?\\C:\\temp", "relative\\root"):
            with self.subTest(root=root):
                self.fixed_error(self.run_cli(root=root), "usage_error", 2)

    def test_unicode_filename_is_accepted_and_json_extension_is_case_insensitive(self):
        self.write("观测台账.JSON", self.ledger_bytes)
        result = self.run_cli(ledger_name="观测台账.JSON")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, self.report_bytes)

    def test_verify_rejects_hardlink_and_short_name_physical_aliases(self):
        alias = self.root / "hardlink.json"
        try:
            os.link(self.root / "ledger.json", alias)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {type(exc).__name__}")
        self.fixed_error(self.run_cli("verify", candidate=alias.name), "usage_error", 2)

        if os.name == "nt":
            buffer = ctypes.create_unicode_buffer(1024)
            get_short = ctypes.windll.kernel32.GetShortPathNameW
            get_short.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint)
            get_short.restype = ctypes.c_uint
            length = get_short(str(self.root / "ledger.json"), buffer, len(buffer))
            if not length or buffer.value == str(self.root / "ledger.json"):
                self.skipTest("8.3 short names unavailable")
            short_name = Path(buffer.value).name
            self.fixed_error(self.run_cli("verify", candidate=short_name), "usage_error", 2)

    def test_candidate_unreadable_and_mismatch_have_fixed_diagnostics(self):
        self.fixed_error(self.run_cli("verify", candidate="absent.json"), "candidate_unreadable", 3)
        self.write("candidate.json", b"not a report")
        self.fixed_error(self.run_cli("verify", candidate="candidate.json"), "candidate_mismatch", 3)

    def test_stdout_write_or_flush_failure_is_fixed_output_error(self):
        old_cwd = os.getcwd()
        diagnostics = []
        try:
            with mock.patch.object(cli, "_write_stdout", side_effect=BrokenPipeError()), mock.patch.object(
                cli, "_write_stderr", side_effect=diagnostics.append
            ):
                code = self.main()
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code, 4)
        self.assertEqual(diagnostics, ["output_error\n"])

    def test_reading_ledger_uses_stability_check_and_maps_race_to_unreadable(self):
        old_cwd = os.getcwd()
        real_open = _files._open_input
        opened = False

        def mutate_after_read(name):
            stream = real_open(name)

            class MutatingReader:
                def __init__(self):
                    self.changed = False

                def fileno(self):
                    return stream.fileno()

                def read(self, size=-1):
                    data = stream.read(size)
                    if not self.changed:
                        self.changed = True
                        Path(name).write_bytes(b"changed")
                    return data

                def close(self):
                    return stream.close()

            return MutatingReader()

        stdout = []
        diagnostics = []
        try:
            with mock.patch.object(_files, "_open_input", side_effect=mutate_after_read), mock.patch.object(
                cli, "_write_stdout", side_effect=stdout.append
            ), mock.patch.object(cli, "_write_stderr", side_effect=diagnostics.append):
                code = self.main()
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code, 3)
        self.assertEqual(stdout, [])
        self.assertEqual(diagnostics, ["ledger_unreadable\n"])

    def test_candidate_replacement_during_read_is_unreadable(self):
        old_cwd = os.getcwd()
        real_open = _files._open_input

        def replace_candidate(name):
            stream = real_open(name)
            if name != "report.json":
                return stream

            class ReplacingReader:
                def __init__(self):
                    self.changed = False

                def fileno(self):
                    return stream.fileno()

                def read(self, size=-1):
                    payload = stream.read(size)
                    if not self.changed:
                        self.changed = True
                        Path(name).write_bytes(b"replaced candidate")
                    return payload

                def close(self):
                    return stream.close()

            return ReplacingReader()

        stdout = []
        diagnostics = []
        try:
            with mock.patch.object(_files, "_open_input", side_effect=replace_candidate), mock.patch.object(
                cli, "_write_stdout", side_effect=stdout.append
            ), mock.patch.object(cli, "_write_stderr", side_effect=diagnostics.append):
                code = self.main("verify")
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code, 3)
        self.assertEqual(stdout, [])
        self.assertEqual(diagnostics, ["candidate_unreadable\n"])

    def test_short_read_injection_is_unreadable_and_old_default_stays_unstable(self):
        old_cwd = os.getcwd()
        real_open = _files._open_input

        def short_open(name):
            stream = real_open(name)

            class ShortReader:
                def __init__(self):
                    self.done = False

                def fileno(self):
                    return stream.fileno()

                def read(self, size=-1):
                    if self.done:
                        return b""
                    self.done = True
                    return stream.read(1)

                def close(self):
                    return stream.close()

            return ShortReader()

        try:
            os.chdir(self.root)
            with mock.patch.object(_files, "_open_input", side_effect=short_open):
                with self.assertRaises(_files.InputUnreadable):
                    _files.read_input_with_identity("ledger.json", verify_stability=True)
            with mock.patch.object(_files, "_read_child", wraps=_files._read_child) as reader:
                _files.read_input_with_identity("ledger.json")
                reader.assert_called_once_with(
                    "ledger.json", _files.MAX_INPUT_BYTES + 1, verify_stability=False
                )
        finally:
            os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
