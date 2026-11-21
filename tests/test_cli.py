"""End-to-end and boundary tests for the synthetic audit CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import __main__ as cli
from rla import _files, _report


def _manifest(records, manifest_id="sample-a"):
    return {
        "kind": "synthetic_manifest",
        "schema_version": 1,
        "manifest_id": manifest_id,
        "records": records,
    }


class CliCase(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(prefix="rla-test-")
        self.root = Path(self._temp.name)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def write_manifest(self, name="manifest.json", manifest=None):
        return self.write(name, _support.manifest_bytes(manifest))

    def run_cli(self, *args):
        return _support.run_cli("--root", str(self.root), *args)

    def assert_no_bom_and_lf(self, payload):
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))


class ViewTests(CliCase):
    def test_stdout_json_sample(self):
        self.write_manifest()
        result = self.run_cli("--input", "manifest.json")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(json.loads(result.stdout), _support.SAMPLE_SUMMARY)
        self.assertEqual(
            result.stdout, _report.render_json(_support.SAMPLE_SUMMARY)
        )
        self.assert_no_bom_and_lf(result.stdout)

    def test_stdout_markdown_sample(self):
        self.write_manifest()
        result = self.run_cli(
            "--input", "manifest.json", "--format", "markdown"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(
            result.stdout, _support.SAMPLE_MARKDOWN.encode("utf-8")
        )
        self.assert_no_bom_and_lf(result.stdout)

    def test_file_output_json(self):
        self.write_manifest()
        result = self.run_cli(
            "--input", "manifest.json", "--output", "out.json"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        payload = (self.root / "out.json").read_bytes()
        self.assertEqual(json.loads(payload), _support.SAMPLE_SUMMARY)
        self.assert_no_bom_and_lf(payload)

    def test_file_output_markdown(self):
        self.write_manifest()
        result = self.run_cli(
            "--input",
            "manifest.json",
            "--format",
            "markdown",
            "--output",
            "out.md",
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, b"")
        payload = (self.root / "out.md").read_bytes()
        self.assertEqual(
            payload, _support.SAMPLE_MARKDOWN.encode("utf-8")
        )
        self.assert_no_bom_and_lf(payload)

    def test_complete_empty_manifest_exits_zero(self):
        self.write_manifest("empty.json", _manifest([]))
        result = self.run_cli("--input", "empty.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"], {"total": 0, "checked": 0, "skipped": 0}
        )
        self.assertEqual(summary["findings"], [])

    def test_all_invalid_records_exit_three(self):
        self.write_manifest(
            "invalid.json", _manifest([[], 5, {"title": 3}])
        )
        result = self.run_cli("--input", "invalid.json")
        self.assertEqual(result.returncode, 3, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], "error")
        self.assertEqual(
            summary["counts"], {"total": 3, "checked": 0, "skipped": 3}
        )

    def test_invalid_json_exits_three(self):
        self.write("bad.json", b"{not json")
        result = self.run_cli("--input", "bad.json")
        self.assertEqual(result.returncode, 3, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], "error")
        self.assertIsNone(summary["manifest_id"])
        self.assertIsNone(summary["counts"])
        self.assertEqual(
            summary["findings"],
            [
                {
                    "code": "invalid_json",
                    "record_indices": [],
                    "field": "manifest",
                }
            ],
        )
        self.assertNotIn(b"not json", result.stdout)
        self.assertEqual(result.stderr, b"")

    def test_large_stdout_payload_is_complete_and_clean(self):
        records = [{} for _ in range(1000)]
        self.write_manifest("many.json", _manifest(records))
        result = self.run_cli("--input", "many.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"],
            {"total": 1000, "checked": 1000, "skipped": 0},
        )
        self.assertEqual(len(summary["findings"]), 4000)
        self.assertGreater(len(result.stdout), 65536)
        self.assert_no_bom_and_lf(result.stdout)

    def test_deterministic_output(self):
        self.write_manifest()
        first = self.run_cli("--input", "manifest.json")
        second = self.run_cli("--input", "manifest.json")
        self.assertEqual(first.returncode, second.returncode)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(first.stderr, second.stderr)


class UsageAndPathTests(CliCase):
    def test_missing_arguments_are_usage_errors(self):
        result = _support.run_cli("--root", str(self.root))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"usage_error\n")

    def test_argparse_errors_do_not_echo_raw_arguments(self):
        sentinel = str(
            self.root / "SYNTHETIC-SENTINEL-DO-NOT-ECHO.json"
        )
        needle = sentinel.encode("utf-8")
        cases = [
            (
                "--root",
                str(self.root),
                "--input",
                "manifest.json",
                "--format",
                sentinel,
            ),
            (
                "--root",
                str(self.root),
                "--input",
                "manifest.json",
                "--" + sentinel,
            ),
            ("--root", sentinel, "--format", "json"),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = _support.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"usage_error\n")
                self.assertNotIn(needle, result.stdout)
                self.assertNotIn(needle, result.stderr)

    def test_validation_errors_do_not_echo_raw_names(self):
        self.write_manifest()
        sentinel = "SYNTHETIC-SENTINEL-DO-NOT-ECHO<.json"
        needle = sentinel.encode("utf-8")
        cases = [
            ("--input", sentinel),
            ("--input", "manifest.json", "--output", sentinel),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"usage_error\n")
                self.assertNotIn(needle, result.stdout)
                self.assertNotIn(needle, result.stderr)

    def test_help_succeeds(self):
        result = _support.run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertIn(b"usage", result.stdout.lower())
        self.assertIn(b"csl-report", result.stdout)
        for option in (b"--root", b"--input", b"--format", b"--output"):
            self.assertIn(option, result.stdout)
        self.assert_no_bom_and_lf(result.stdout)

    def test_closed_stdout_help_reports_output_error(self):
        command = _support.cli_command("--help")
        with contextlib.ExitStack() as stack:
            read_fd, write_fd = os.pipe()
            stack.callback(os.close, write_fd)
            os.close(read_fd)
            result = subprocess.run(
                command,
                stdout=write_fd,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )

        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stderr, b"output_error\n")

    def test_bad_root_forms(self):
        for root in (
            "relative",
            ".",
            r"\rooted",
            r"\\server\share",
            r"\\?\C:\temp",
            r"C:relative",
            "C:",
        ):
            with self.subTest(root=root):
                result = _support.run_cli(
                    "--root", root, "--input", "manifest.json"
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"usage_error", result.stderr)

    def test_root_must_be_a_directory(self):
        path = self.write_manifest()
        result = _support.run_cli(
            "--root", str(path), "--input", "manifest.json"
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"usage_error", result.stderr)

    def test_bad_input_and_output_names(self):
        self.write_manifest()
        for name in (
            "",
            ".",
            "..",
            "..\\outside.json",
            "sub/manifest.json",
            "sub\\manifest.json",
            "a:b",
            "CON",
            "NUL",
            "aux.txt",
            "COM1.json",
            "CLOCK$",
            "trail.",
            "trail ",
            "bad<name",
            "bad|name",
            "bad?name",
            "bad*name",
            "bad\x01name",
        ):
            with self.subTest(name=name):
                result = self.run_cli("--input", name)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"usage_error", result.stderr)

        for name in ("..\\escape.json", "CON", "trail."):
            with self.subTest(output=name):
                result = self.run_cli(
                    "--input", "manifest.json", "--output", name
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"usage_error", result.stderr)

    def test_name_helpers_reject_reserved_and_alias_forms(self):
        for name in (
            "",
            ".",
            "..",
            "a/b",
            "a\\b",
            "a:b",
            "CON",
            "con.txt",
            "NUL",
            "AUX",
            "COM1.json",
            "LPT9",
            "CLOCK$",
            "trail.",
            "trail ",
            "a\x00b",
            "a\x01b",
            "a<b",
            "a|b",
            "a?b",
            "a*b",
            'a"b',
        ):
            with self.subTest(name=name):
                with self.assertRaises(_files.PathUsageError):
                    _files.validate_child_name(name)

        for name in ("manifest.json", "a-b_c.1", "合成.json", ".hidden"):
            with self.subTest(name=name):
                _files.validate_child_name(name)

    def test_root_form_helpers(self):
        valid = {
            "C:\\": "C:\\",
            "C:\\Temp": "C:\\Temp",
            "C:/Temp/": "C:\\Temp",
            "c:\\Temp\\Sub": "C:\\Temp\\Sub",
        }
        for root, expected in valid.items():
            with self.subTest(root=root):
                self.assertEqual(_files._validate_root_form(root), expected)

        for root in (
            "",
            "relative",
            r"\rooted",
            r"\\server\share",
            r"\\?\C:\temp",
            r"C:relative",
            "C:",
            r"C:\a\..\b",
            r"C:\a\\b",
            r"C:\a.\b",
            r"C:\CON\b",
            r"C:\CLOCK$\b",
        ):
            with self.subTest(root=root):
                with self.assertRaises(_files.PathUsageError):
                    _files._validate_root_form(root)

    def test_nonlocal_and_unknown_drive_types_are_rejected(self):
        for drive_type in (0, 1, 4):
            with self.subTest(drive_type=drive_type):
                with mock.patch.object(
                    _files, "_get_drive_type", return_value=drive_type
                ):
                    with self.assertRaises(_files.PathUsageError):
                        _files._ensure_local_drive("Z:\\")

        with mock.patch.object(
            _files, "_get_drive_type", return_value=3
        ):
            _files._ensure_local_drive("C:\\")


class InputBoundaryTests(CliCase):
    def test_input_stream_is_raw_and_unbuffered(self):
        path = self.write_manifest()
        stream = _files._open_input(str(path))
        try:
            self.assertIsInstance(stream, io.FileIO)
        finally:
            stream.close()

    def test_missing_input_is_input_unreadable(self):
        result = self.run_cli("--input", "missing.json")
        self.assertEqual(result.returncode, 3)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], "error")
        self.assertIsNone(summary["counts"])
        self.assertEqual(
            summary["findings"],
            [
                {
                    "code": "input_unreadable",
                    "record_indices": [],
                    "field": "manifest",
                }
            ],
        )

    def test_directory_input_is_input_unreadable(self):
        (self.root / "sub").mkdir()
        result = self.run_cli("--input", "sub")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            json.loads(result.stdout)["findings"][0]["code"],
            "input_unreadable",
        )

    def test_input_identity_mismatch_does_not_read_opened_handle(self):
        a_bytes = _support.manifest_bytes()
        b_bytes = _support.manifest_bytes(
            _manifest([], manifest_id="sample-b")
        )
        self.write("a.json", a_bytes)
        self.write("b.json", b_bytes)
        handle = open(self.root / "b.json", "rb")

        class HandleProbe:
            def __init__(self, stream):
                self._stream = stream
                self.reads = 0
                self.closes = 0

            def fileno(self):
                return self._stream.fileno()

            def read(self, size=-1):
                self.reads += 1
                return self._stream.read(size)

            def close(self):
                self.closes += 1
                self._stream.close()

        probe = HandleProbe(handle)
        stdout_output = io.StringIO()
        error_output = io.StringIO()
        try:
            with mock.patch.object(
                _files, "_open_input", return_value=probe
            ):
                with contextlib.redirect_stdout(
                    stdout_output
                ), contextlib.redirect_stderr(error_output):
                    code = cli.main(
                        [
                            "--root",
                            str(self.root),
                            "--input",
                            "a.json",
                            "--output",
                            "summary.json",
                        ]
                    )
        finally:
            os.chdir(self._old_cwd)
            if not handle.closed:
                handle.close()

        self.assertEqual(code, 3)
        self.assertEqual(stdout_output.getvalue(), "")
        self.assertEqual(error_output.getvalue(), "")
        self.assertEqual(probe.reads, 0)
        self.assertEqual(probe.closes, 1)
        self.assertTrue(handle.closed)
        summary = json.loads((self.root / "summary.json").read_bytes())
        self.assertEqual(summary["status"], "error")
        self.assertIsNone(summary["manifest_id"])
        self.assertIsNone(summary["counts"])
        self.assertEqual(
            summary["findings"],
            [
                {
                    "code": "input_unreadable",
                    "record_indices": [],
                    "field": "manifest",
                }
            ],
        )
        self.assertEqual((self.root / "a.json").read_bytes(), a_bytes)
        self.assertEqual((self.root / "b.json").read_bytes(), b_bytes)

    def test_hardlinked_input_is_input_unreadable(self):
        original = self.write_manifest()
        linked = self.root / "linked.json"
        try:
            os.link(original, linked)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        self.assertEqual(os.stat(original).st_nlink, 2)
        before = original.read_bytes()
        result = self.run_cli("--input", "linked.json")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            json.loads(result.stdout)["findings"][0]["code"],
            "input_unreadable",
        )
        self.assertEqual(original.read_bytes(), before)

    def test_symlinked_input_is_input_unreadable_if_supported(self):
        target = self.write_manifest("target.json")
        link = self.root / "link.json"
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        result = self.run_cli("--input", "link.json")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            json.loads(result.stdout)["findings"][0]["code"],
            "input_unreadable",
        )

    def test_junction_input_is_input_unreadable_if_supported(self):
        target = self.root / "target-dir"
        target.mkdir()
        link = self.root / "linked-dir"
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            result = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode != 0:
                self.skipTest("junctions unavailable")

        result = self.run_cli("--input", "linked-dir")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            json.loads(result.stdout)["findings"][0]["code"],
            "input_unreadable",
        )

    def test_junction_root_is_rejected_if_supported(self):
        target = self.root / "target"
        target.mkdir()
        self.write_manifest("manifest.json")
        (target / "manifest.json").write_bytes(
            _support.manifest_bytes()
        )
        link = self.root / "link"
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            result = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode != 0:
                self.skipTest("junctions unavailable")

        result = _support.run_cli(
            "--root", str(link), "--input", "manifest.json"
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"usage_error", result.stderr)


class OutputBoundaryTests(CliCase):
    def test_existing_output_is_preserved(self):
        self.write_manifest()
        output = self.write("out.json", b"KEEP-EXISTING")
        result = self.run_cli(
            "--input", "manifest.json", "--output", "out.json"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(output.read_bytes(), b"KEEP-EXISTING")

    def test_existing_output_directory_is_not_used(self):
        self.write_manifest()
        output = self.root / "outdir"
        output.mkdir()
        result = self.run_cli(
            "--input", "manifest.json", "--output", "outdir"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertTrue(output.is_dir())
        self.assertEqual(sorted(os.listdir(output)), [])

    def test_input_and_output_same_name_are_preserved(self):
        before = _support.manifest_bytes()
        self.write("manifest.json", before)
        result = self.run_cli(
            "--input", "manifest.json", "--output", "manifest.json"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual((self.root / "manifest.json").read_bytes(), before)

    def test_input_and_output_same_name_case_variant(self):
        before = _support.manifest_bytes()
        self.write("manifest.json", before)
        result = self.run_cli(
            "--input", "manifest.json", "--output", "MANIFEST.JSON"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual((self.root / "manifest.json").read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.root)), ["manifest.json"])

    def test_error_summary_can_be_written_to_file(self):
        self.write("bad.json", b"{not json")
        result = self.run_cli(
            "--input", "bad.json", "--output", "error.json"
        )
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        summary = json.loads((self.root / "error.json").read_bytes())
        self.assertEqual(summary["status"], "error")
        self.assertEqual(summary["findings"][0]["code"], "invalid_json")

    def test_output_error_precedes_audit_status(self):
        self.write("bad.json", b"{not json")
        self.write("out.json", b"KEEP")
        result = self.run_cli(
            "--input", "bad.json", "--output", "out.json"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual((self.root / "out.json").read_bytes(), b"KEEP")

    def test_two_processes_create_exactly_one_output(self):
        self.write_manifest("manifest.json", _manifest([]))
        output = self.root / "out.json"
        command = _support.cli_command(
            "--root",
            str(self.root),
            "--input",
            "manifest.json",
            "--output",
            "out.json",
        )
        first = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        second = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        first_out, first_err = first.communicate()
        second_out, second_err = second.communicate()
        self.assertEqual(
            sorted([first.returncode, second.returncode]), [0, 4]
        )
        loser_out, loser_err = (
            (first_out, first_err)
            if first.returncode == 4
            else (second_out, second_err)
        )
        self.assertEqual(loser_out, b"")
        self.assertEqual(loser_err, b"output_error\n")
        self.assertTrue(output.exists())
        summary = json.loads(output.read_bytes())
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"], {"total": 0, "checked": 0, "skipped": 0}
        )

    def test_partial_output_hint_on_simulated_write_failure(self):
        self.write_manifest()
        error_output = io.StringIO()

        class FailingStream:
            def write(self, payload):
                raise OSError("simulated write failure")

            def close(self):
                return None

        try:
            with mock.patch.object(
                _files, "_open_xb", return_value=FailingStream()
            ):
                with contextlib.redirect_stderr(error_output):
                    code = cli.main(
                        [
                            "--root",
                            str(self.root),
                            "--input",
                            "manifest.json",
                            "--output",
                            "out.json",
                        ]
                    )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(
            error_output.getvalue(),
            "output_error\npartial_output_possible\n",
        )
        self.assertFalse((self.root / "out.json").exists())

    def test_close_failure_after_full_write_reports_partial_output(self):
        before = _support.manifest_bytes()
        self.write("manifest.json", before)
        stdout_output = io.StringIO()
        error_output = io.StringIO()

        class CloseFailureStream:
            def __init__(self):
                self.write_calls = 0
                self.payload = b""

            def write(self, payload):
                self.write_calls += 1
                self.payload += payload
                return len(payload)

            def close(self):
                raise OSError("simulated close failure")

        stream = CloseFailureStream()
        try:
            with mock.patch.object(
                _files, "_open_xb", return_value=stream
            ):
                with contextlib.redirect_stdout(
                    stdout_output
                ), contextlib.redirect_stderr(error_output):
                    code = cli.main(
                        [
                            "--root",
                            str(self.root),
                            "--input",
                            "manifest.json",
                            "--output",
                            "out.json",
                        ]
                    )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(stdout_output.getvalue(), "")
        self.assertEqual(
            error_output.getvalue(),
            "output_error\npartial_output_possible\n",
        )
        self.assertEqual(stream.write_calls, 1)
        self.assertGreater(len(stream.payload), 0)
        self.assertEqual(
            (self.root / "manifest.json").read_bytes(), before
        )
        self.assertFalse((self.root / "out.json").exists())

    def test_short_stdout_write_is_non_success(self):
        self.write_manifest()
        error_output = io.StringIO()

        class ShortBuffer:
            def write(self, payload):
                return 0

            def flush(self):
                return None

        class FakeStdout:
            def __init__(self):
                self.buffer = ShortBuffer()

        try:
            with mock.patch.object(cli.sys, "stdout", FakeStdout()):
                with contextlib.redirect_stderr(error_output):
                    code = cli.main(
                        [
                            "--root",
                            str(self.root),
                            "--input",
                            "manifest.json",
                        ]
                    )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(error_output.getvalue(), "output_error\n")

    def test_closed_stdout_pipe_reports_output_error_without_shutdown_noise(self):
        self.write_manifest("small.json", _manifest([]))
        command = _support.cli_command(
            "--root", str(self.root), "--input", "small.json"
        )

        with contextlib.ExitStack() as stack:
            read_fd, write_fd = os.pipe()
            stack.callback(os.close, write_fd)
            os.close(read_fd)
            result = subprocess.run(
                command,
                stdout=write_fd,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )

        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stderr, b"output_error\n")

    def test_closed_stdout_and_stderr_pipes_keep_exit_codes(self):
        self.write_manifest("manifest.json", _manifest([]))
        cases = (
            (4, ("--input", "manifest.json")),
            (2, ()),
            (4, ("--help",)),
        )
        for expected, extra in cases:
            with self.subTest(expected=expected):
                command = _support.cli_command(
                    "--root", str(self.root), *extra
                )
                with contextlib.ExitStack() as stack:
                    read_out, write_out = os.pipe()
                    stack.callback(os.close, write_out)
                    os.close(read_out)
                    read_err, write_err = os.pipe()
                    stack.callback(os.close, write_err)
                    os.close(read_err)
                    result = subprocess.run(
                        command,
                        stdout=write_out,
                        stderr=write_err,
                        timeout=30,
                        check=False,
                    )

                self.assertEqual(result.returncode, expected)

    def test_stdout_failure_is_non_success(self):
        self.write_manifest()
        error_output = io.StringIO()
        try:
            with mock.patch.object(
                cli, "_write_stdout", side_effect=OSError("simulated")
            ):
                with contextlib.redirect_stderr(error_output):
                    code = cli.main(
                        [
                            "--root",
                            str(self.root),
                            "--input",
                            "manifest.json",
                        ]
                    )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(error_output.getvalue(), "output_error\n")


class SizeAndCountBoundaryTests(CliCase):
    @staticmethod
    def _padded_manifest(size):
        prefix = (
            b'{"kind":"synthetic_manifest","schema_version":1,'
            b'"manifest_id":"sample-a","records":[],"pad":"'
        )
        suffix = b'"}'
        padding = size - len(prefix) - len(suffix)
        if padding < 0:
            raise AssertionError("requested size is too small")
        return prefix + (b"a" * padding) + suffix

    def test_one_mib_boundary(self):
        exact = self._padded_manifest(1024 * 1024)
        over = self._padded_manifest(1024 * 1024 + 1)
        self.assertEqual(len(exact), 1024 * 1024)
        self.assertEqual(len(over), 1024 * 1024 + 1)
        self.write("exact.json", exact)
        self.write("over.json", over)

        exact_result = self.run_cli("--input", "exact.json")
        self.assertEqual(exact_result.returncode, 0, exact_result.stderr)
        self.assertEqual(
            json.loads(exact_result.stdout)["status"], "complete"
        )

        over_result = self.run_cli("--input", "over.json")
        self.assertEqual(over_result.returncode, 3, over_result.stderr)
        summary = json.loads(over_result.stdout)
        self.assertEqual(
            summary["findings"],
            [
                {
                    "code": "input_unreadable",
                    "record_indices": [],
                    "field": "manifest",
                }
            ],
        )

    def test_record_count_boundary(self):
        limit_records = [
            {
                "title": "x",
                "work_id": f"w{index}",
                "attachments": {
                    "pdf": "present",
                    "si": "not_expected",
                },
            }
            for index in range(10000)
        ]
        limit_data = _support.compact_manifest_bytes(
            _manifest(limit_records)
        )
        self.assertLessEqual(len(limit_data), 1024 * 1024)
        self.write("limit.json", limit_data)

        result = self.run_cli("--input", "limit.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"],
            {"total": 10000, "checked": 10000, "skipped": 0},
        )
        self.assertEqual(summary["findings"], [])

        over_data = _support.compact_manifest_bytes(
            _manifest([None] * 10001)
        )
        self.write("over-count.json", over_data)
        over_result = self.run_cli("--input", "over-count.json")
        self.assertEqual(over_result.returncode, 3, over_result.stderr)
        over_summary = json.loads(over_result.stdout)
        self.assertIsNone(over_summary["counts"])
        self.assertEqual(
            over_summary["findings"],
            [
                {
                    "code": "invalid_manifest",
                    "record_indices": [],
                    "field": "records",
                }
            ],
        )


class ContentLeakTests(CliCase):
    def test_stdout_omits_raw_content_paths_and_unknown_values(self):
        manifest = _manifest(
            [
                {
                    "title": "SECRET-TITLE-XYZ",
                    "work_id": "secret-work-id",
                    "attachments": {
                        "pdf": "present",
                        "si": "not_expected",
                    },
                    "annotation": "C:\\private\\paper.pdf",
                    "nested": {"url": "http://example.invalid/x"},
                }
            ]
        )
        manifest["manifest-extra"] = "SECRET-MANIFEST-VALUE"
        self.write_manifest("secret.json", manifest)

        for format_name in ("json", "markdown"):
            with self.subTest(format=format_name):
                result = self.run_cli(
                    "--input", "secret.json", "--format", format_name
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                for hidden in (
                    b"SECRET-TITLE-XYZ",
                    b"secret-work-id",
                    b"C:\\private\\paper.pdf",
                    b"http://example.invalid/x",
                    b"annotation",
                    b"nested",
                    b"manifest-extra",
                    b"SECRET-MANIFEST-VALUE",
                    str(self.root).encode("utf-8"),
                    b"secret.json",
                ):
                    self.assertNotIn(hidden, result.stdout)


if __name__ == "__main__":
    unittest.main()
