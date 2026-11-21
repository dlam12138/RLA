"""Regression tests for the offline synthetic CSL JSON intake prototype."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _audit, _files
from rla import _csl_intake as intake

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "csl-synthetic.json"
END_MARKER = b"<!-- rla-csl-intake-v2:end -->\n"


def _fixture_bytes() -> bytes:
    return FIXTURE.read_bytes()


class IntakeCase(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(prefix="rla-csl-test-")
        self.base = Path(self._temp.name)
        self.root = self.base / "root"
        self.root.mkdir()

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def run_intake(self, *args):
        return _support.run_cli(
            "--root",
            str(self.root),
            *args,
            module="rla._csl_intake",
        )

    def run_fixture(self, input_name="export.json", output_name="report.md"):
        data = _fixture_bytes()
        self.write(input_name, data)
        result = self.run_intake(
            "--input", input_name, "--output", output_name
        )
        return data, result

    def assert_clean_bytes(self, payload):
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))

    def assert_failure(self, result, code, message, output_name=None):
        self.assertEqual(result.returncode, code)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, message)
        if output_name is not None:
            self.assertFalse((self.root / output_name).exists())


class FixtureReportTests(IntakeCase):
    def test_fixture_groups_fields_and_locators(self):
        data, result = self.run_fixture()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")

        payload = (self.root / "report.md").read_bytes()
        self.assert_clean_bytes(payload)
        self.assertTrue(payload.endswith(END_MARKER))
        text = payload.decode("utf-8")
        digest = hashlib.sha256(data).hexdigest()

        self.assertIn("# RLA 离线 CSL JSON 核对报告", text)
        self.assertIn("- 报告版本 rla-csl-intake-v2", text)
        self.assertIn(f"- 输入字节 sha256 {digest}", text)
        self.assertIn("- 记录数 4", text)
        self.assertEqual(text.count(f"sha256={digest}"), 4)
        for index in range(4):
            self.assertIn(
                f"    sha256={digest} index={index}", text
            )
        positions = [text.index(f"index={index}") for index in range(4)]
        self.assertEqual(positions, sorted(positions))

        group_lines = [
            '    同 DOI 文本 "10.1000/abc.001"：索引 0, 1',
            '    同显式引用键 "beta-2026"：索引 1, 2',
            "    同导出 id 42：索引 0, 2",
            '    同标题（弱线索） "合成文献：离线核对（一）"：索引 0, 3',
        ]
        group_positions = [text.index(line) for line in group_lines]
        self.assertEqual(group_positions, sorted(group_positions))
        self.assertEqual(
            sum(1 for line in text.splitlines() if line.startswith("    同")),
            len(group_lines),
        )

        expected = [
            "    导出 id = 42",
            '    citation-key = "alpha-2026"',
            '    title = "合成文献：离线核对（一）"',
            '    type = "article-journal"',
            '    DOI = "10.1000/ABC.001"',
            (
                '    URL = "https://example.invalid/items/one?'
                'view=full&label=合成#frag"'
            ),
            (
                '    author = [{"family": "Zhang", "given": "San"}, '
                '{"literal": "合成协作组"}]'
            ),
            "    issued.date-parts = [2026, 11, 21]",
            "    导出 id = 7",
            '    DOI = "  10.1000/abc.001  "',
            (
                '    author = [{"family": "Si", "given": "Li"}, '
                '{"literal": "第二作者"}]'
            ),
            "    issued.date-parts = [2026]",
            "    title = 未提供",
            "    type = 未提供",
            "    URL = 未提供",
            "    author = 未提供",
            "    issued.date-parts = 需复核",
            '    导出 id = "7"',
            "    type = 需复核",
            "    author = 需复核",
            "    issued.date-parts = [2026, 11]",
        ]
        for line in expected:
            with self.subTest(line=line):
                self.assertIn(line, text)

        for label in (
            "实时条目身份",
            "对象版本",
            "附件关联",
            "附件字节可用性",
        ):
            with self.subTest(label=label):
                self.assertEqual(
                    text.count(f"    {label} = 未知（未核查）"), 4
                )

        for hidden in (
            "987654",
            "C:\\Synthetic",
            "paper.pdf",
            "不应展示",
            str(self.root),
            "export.json",
            "report.md",
        ):
            with self.subTest(hidden=hidden):
                self.assertNotIn(hidden, text)

    def test_empty_array_is_valid(self):
        self.write("empty.json", b"[]")
        result = self.run_intake(
            "--input", "empty.json", "--output", "empty.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        payload = (self.root / "empty.md").read_bytes()
        self.assert_clean_bytes(payload)
        self.assertTrue(payload.endswith(END_MARKER))
        text = payload.decode("utf-8")
        self.assertIn(
            f"- 输入字节 sha256 {hashlib.sha256(b'[]').hexdigest()}", text
        )
        self.assertIn("- 记录数 0", text)
        self.assertIn("    未发现重复线索。", text)
        self.assertNotIn("### 记录", text)

    def test_empty_object_still_has_a_location(self):
        self.write("one.json", b"[{}]")
        result = self.run_intake(
            "--input", "one.json", "--output", "one.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.root / "one.md").read_text(encoding="utf-8")
        digest = hashlib.sha256(b"[{}]").hexdigest()
        self.assertIn("### 记录 0", text)
        self.assertIn(f"    sha256={digest} index=0", text)
        self.assertIn("    导出 id = 未提供", text)
        self.assertIn("    author = 未提供", text)


class DeterminismTests(IntakeCase):
    def test_same_bytes_and_version_produce_identical_reports(self):
        data = _fixture_bytes()
        self.write("first.json", data)
        self.write("second.json", data)
        first = self.run_intake(
            "--input", "first.json", "--output", "first.md"
        )
        second = self.run_intake(
            "--input", "second.json", "--output", "second.md"
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(
            (self.root / "first.md").read_bytes(),
            (self.root / "second.md").read_bytes(),
        )

    def test_one_legal_json_space_changes_only_the_digest(self):
        data = _fixture_bytes()
        spaced = b" " + data
        old_digest = hashlib.sha256(data).hexdigest()
        new_digest = hashlib.sha256(spaced).hexdigest()
        self.assertNotEqual(old_digest, new_digest)

        self.write("plain.json", data)
        self.write("spaced.json", spaced)
        self.assertEqual(
            self.run_intake(
                "--input", "plain.json", "--output", "plain.md"
            ).returncode,
            0,
        )
        self.assertEqual(
            self.run_intake(
                "--input", "spaced.json", "--output", "spaced.md"
            ).returncode,
            0,
        )
        plain = (self.root / "plain.md").read_text(encoding="utf-8")
        spaced_text = (self.root / "spaced.md").read_text(encoding="utf-8")
        self.assertIn(f"sha256={old_digest}", plain)
        self.assertNotIn(f"sha256={new_digest}", plain)
        self.assertIn(f"sha256={new_digest}", spaced_text)
        self.assertNotIn(f"sha256={old_digest}", spaced_text)
        self.assertNotEqual(plain, spaced_text)
        for line in ('    同 DOI 文本 "10.1000/abc.001"：索引 0, 1',):
            self.assertIn(line, spaced_text)


class LimitTests(IntakeCase):
    def test_one_mib_boundary(self):
        exact = b"[]" + b" " * (1024 * 1024 - 2)
        over = exact + b" "
        self.write("exact.json", exact)
        self.write("over.json", over)

        accepted = self.run_intake(
            "--input", "exact.json", "--output", "exact.md"
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        text = (self.root / "exact.md").read_text(encoding="utf-8")
        self.assertIn("- 记录数 0", text)
        self.assertTrue((self.root / "exact.md").read_bytes().endswith(END_MARKER))

        rejected = self.run_intake(
            "--input", "over.json", "--output", "over.md"
        )
        self.assert_failure(
            rejected, 3, b"input_unreadable\n", "over.md"
        )
        self.assertEqual((self.root / "exact.json").read_bytes(), exact)
        self.assertEqual((self.root / "over.json").read_bytes(), over)

    def test_record_count_boundary(self):
        limit = b"[" + b",".join([b"{}"] * 1000) + b"]"
        over = b"[" + b",".join([b"{}"] * 1001) + b"]"
        self.assertLess(len(over), 1024 * 1024)
        self.write("limit.json", limit)
        self.write("over.json", over)

        accepted = self.run_intake(
            "--input", "limit.json", "--output", "limit.md"
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        text = (self.root / "limit.md").read_text(encoding="utf-8")
        self.assertIn("- 记录数 1000", text)
        self.assertEqual(text.count("### 记录 "), 1000)
        self.assertIn("index=999", text)
        self.assertNotIn("index=1000", text)

        rejected = self.run_intake(
            "--input", "over.json", "--output", "over.md"
        )
        self.assert_failure(
            rejected, 3, b"too_many_records\n", "over.md"
        )


class BadInputTests(IntakeCase):
    def test_invalid_documents_use_fixed_diagnostics(self):
        cases = [
            ("bad-utf8", b"[\xff]", "invalid_json"),
            ("bom", b"\xef\xbb\xbf[]", "invalid_json"),
            ("truncated", b'[{"id": 1', "invalid_json"),
            (
                "nested-duplicate",
                b'[{"x": {"a": 1, "a": 2}}]',
                "invalid_json",
            ),
            (
                "escaped-duplicate",
                b'[{"x": {"a": 1, "\\u0061": 2}}]',
                "invalid_json",
            ),
            ("nan", b"[NaN]", "invalid_json"),
            ("infinity", b"[Infinity]", "invalid_json"),
            ("negative-infinity", b"[-Infinity]", "invalid_json"),
            ("lone-surrogate", b'["\\ud800"]', "invalid_json"),
            ("top-object", b"{}", "invalid_export"),
            (
                "v1-manifest",
                json.dumps(
                    _support.SAMPLE_MANIFEST, ensure_ascii=False
                ).encode("utf-8"),
                "invalid_export",
            ),
            ("top-string", b'"x"', "invalid_export"),
            ("top-number", b"1", "invalid_export"),
            ("top-null", b"null", "invalid_export"),
            ("element-list", b"[[]]", "invalid_export"),
            ("element-number", b"[1]", "invalid_export"),
            ("element-null", b"[null]", "invalid_export"),
            (
                "too-many-before-element-check",
                b"[" + b",".join([b"1"] * 1001) + b"]",
                "too_many_records",
            ),
        ]
        for name, data, diagnostic in cases:
            with self.subTest(name=name):
                self.write(name + ".json", data)
                result = self.run_intake(
                    "--input", name + ".json", "--output", "bad.md"
                )
                self.assert_failure(
                    result,
                    3,
                    diagnostic.encode("ascii") + b"\n",
                    "bad.md",
                )
                self.assertEqual(
                    (self.root / (name + ".json")).read_bytes(), data
                )
                self.assertNotIn(data[:8], result.stderr)

    def test_missing_and_directory_inputs_are_unreadable(self):
        result = self.run_intake(
            "--input", "missing.json", "--output", "missing.md"
        )
        self.assert_failure(
            result, 3, b"input_unreadable\n", "missing.md"
        )

        (self.root / "sub").mkdir()
        result = self.run_intake(
            "--input", "sub", "--output", "sub.md"
        )
        self.assert_failure(result, 3, b"input_unreadable\n", "sub.md")


class OutputProtectionTests(IntakeCase):
    def test_existing_output_file_is_preserved(self):
        self.write("export.json", _fixture_bytes())
        output = self.write("report.md", b"KEEP-EXISTING")
        result = self.run_intake(
            "--input", "export.json", "--output", "report.md"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(output.read_bytes(), b"KEEP-EXISTING")

    def test_existing_output_directory_is_not_used(self):
        self.write("export.json", _fixture_bytes())
        (self.root / "outdir").mkdir()
        result = self.run_intake(
            "--input", "export.json", "--output", "outdir"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertTrue((self.root / "outdir").is_dir())
        self.assertEqual(os.listdir(self.root / "outdir"), [])

    def test_same_name_and_case_variant_are_rejected(self):
        data = _fixture_bytes()
        self.write("export.json", data)
        for output_name in ("export.json", "EXPORT.JSON"):
            with self.subTest(output=output_name):
                result = self.run_intake(
                    "--input", "export.json", "--output", output_name
                )
                self.assertEqual(result.returncode, 4)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"output_error\n")
                self.assertEqual(
                    (self.root / "export.json").read_bytes(), data
                )

    def test_bad_input_precedes_existing_output(self):
        self.write("bad.json", b"{not json")
        output = self.write("report.md", b"KEEP")
        result = self.run_intake(
            "--input", "bad.json", "--output", "report.md"
        )
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"invalid_json\n")
        self.assertEqual(output.read_bytes(), b"KEEP")

    def test_path_traversal_is_a_usage_error(self):
        outside = self.base / "outside.json"
        outside.write_bytes(b"OUTSIDE-SENTINEL")
        result = self.run_intake(
            "--input", "..\\outside.json", "--output", "report.md"
        )
        self.assert_failure(
            result, 2, b"usage_error\n", "report.md"
        )
        self.assertEqual(outside.read_bytes(), b"OUTSIDE-SENTINEL")

        result = self.run_intake(
            "--input", "export.json", "--output", "..\\report.md"
        )
        self.assert_failure(result, 2, b"usage_error\n")
        self.assertFalse((self.base / "report.md").exists())

    def test_symlinked_input_is_unreadable_if_supported(self):
        target = self.write("target.json", _fixture_bytes())
        link = self.root / "link.json"
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        result = self.run_intake(
            "--input", "link.json", "--output", "report.md"
        )
        self.assert_failure(
            result, 3, b"input_unreadable\n", "report.md"
        )

    def test_junction_root_is_rejected_if_supported(self):
        target = self.base / "target"
        target.mkdir()
        (target / "export.json").write_bytes(_fixture_bytes())
        link = self.base / "link"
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
            "--root",
            str(link),
            "--input",
            "export.json",
            "--output",
            "report.md",
            module="rla._csl_intake",
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"usage_error\n")
        self.assertFalse((target / "report.md").exists())

    def test_hardlinked_input_is_unreadable(self):
        data = _fixture_bytes()
        original = self.write("export.json", data)
        linked = self.root / "linked.json"
        try:
            os.link(original, linked)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        result = self.run_intake(
            "--input", "linked.json", "--output", "report.md"
        )
        self.assert_failure(
            result, 3, b"input_unreadable\n", "report.md"
        )
        self.assertEqual(original.read_bytes(), data)
        self.assertEqual(linked.read_bytes(), data)

    def test_output_symlink_is_rejected_if_supported(self):
        self.write("export.json", _fixture_bytes())
        target = self.write("target.md", b"TARGET-SENTINEL")
        link = self.root / "link.md"
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        result = self.run_intake(
            "--input", "export.json", "--output", "link.md"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(target.read_bytes(), b"TARGET-SENTINEL")
        self.assertTrue(link.is_symlink())


class CliShapeTests(IntakeCase):
    def test_missing_output_is_a_usage_error(self):
        result = self.run_intake("--input", "export.json")
        self.assert_failure(result, 2, b"usage_error\n")

    def test_unknown_format_option_is_a_usage_error(self):
        self.write("export.json", _fixture_bytes())
        result = self.run_intake(
            "--input",
            "export.json",
            "--format",
            "markdown",
            "--output",
            "report.md",
        )
        self.assert_failure(result, 2, b"usage_error\n", "report.md")

    def test_help_lists_only_this_entry_point(self):
        result = _support.run_cli(
            "--help", module="rla._csl_intake"
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertIn(b"usage: python -m rla._csl_intake", result.stdout)
        for option in (b"--root", b"--input", b"--output"):
            self.assertIn(option, result.stdout)
        self.assertNotIn(b"--format", result.stdout)
        self.assertTrue(result.stdout.endswith(b"\n"))

    def test_closed_stdout_help_reports_output_error(self):
        command = _support.cli_command(
            "--help", module="rla._csl_intake"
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

    def test_bad_root_and_child_names_are_usage_errors(self):
        result = _support.run_cli(
            "--root",
            "relative",
            "--input",
            "export.json",
            "--output",
            "report.md",
            module="rla._csl_intake",
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"usage_error\n")

        self.write("export.json", _fixture_bytes())
        result = self.run_intake(
            "--input", "export.json", "--output", "sub\\report.md"
        )
        self.assert_failure(result, 2, b"usage_error\n")


class PublicCommandTests(IntakeCase):
    def run_public(self, *args):
        return _support.run_cli(
            "csl-report", "--root", str(self.root), *args
        )

    def test_public_command_writes_the_private_report(self):
        data = _fixture_bytes()
        self.write("export.json", data)
        private = self.run_intake(
            "--input", "export.json", "--output", "private.md"
        )
        public = self.run_public(
            "--input", "export.json", "--output", "public.md"
        )
        self.assertEqual(private.returncode, 0, private.stderr)
        self.assertEqual(public.returncode, 0, public.stderr)
        self.assertEqual(public.stdout, b"")
        self.assertEqual(public.stderr, b"")

        expected = (self.root / "private.md").read_bytes()
        payload = (self.root / "public.md").read_bytes()
        self.assertEqual(payload, expected)
        self.assertTrue(payload.endswith(END_MARKER))
        text = payload.decode("utf-8")
        self.assertIn(
            f"- 输入字节 sha256 {hashlib.sha256(data).hexdigest()}", text
        )

    def test_public_empty_export_records_the_raw_digest(self):
        self.write("empty.json", b"[]")
        result = self.run_public(
            "--input", "empty.json", "--output", "empty.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        payload = (self.root / "empty.md").read_bytes()
        text = payload.decode("utf-8")
        self.assertIn(
            f"- 输入字节 sha256 {hashlib.sha256(b'[]').hexdigest()}", text
        )
        self.assertIn("- 记录数 0", text)
        self.assertTrue(payload.endswith(END_MARKER))

    def test_public_invalid_input_uses_a_fixed_diagnostic(self):
        self.write("bad.json", b"{not json")
        result = self.run_public(
            "--input", "bad.json", "--output", "bad.md"
        )
        self.assert_failure(result, 3, b"invalid_json\n", "bad.md")

    def test_public_existing_output_is_preserved(self):
        self.write("export.json", _fixture_bytes())
        output = self.write("report.md", b"KEEP-EXISTING")
        result = self.run_public(
            "--input", "export.json", "--output", "report.md"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(output.read_bytes(), b"KEEP-EXISTING")

    def test_public_same_name_is_rejected(self):
        data = _fixture_bytes()
        self.write("export.json", data)
        result = self.run_public(
            "--input", "export.json", "--output", "EXPORT.JSON"
        )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual((self.root / "export.json").read_bytes(), data)

    def test_public_missing_arguments_are_usage_errors(self):
        result = _support.run_cli("csl-report")
        self.assert_failure(result, 2, b"usage_error\n")
        result = self.run_public("--input", "export.json")
        self.assert_failure(result, 2, b"usage_error\n")

    def test_root_options_cannot_prefix_the_subcommand(self):
        self.write("export.json", _fixture_bytes())
        result = _support.run_cli(
            "--root",
            str(self.root),
            "--input",
            "export.json",
            "--format",
            "json",
            "csl-report",
            "--root",
            str(self.root),
            "--input",
            "export.json",
            "--output",
            "report.md",
        )
        self.assert_failure(result, 2, b"usage_error\n", "report.md")

    def test_root_help_discovers_the_public_command(self):
        result = _support.run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertIn(b"usage: python -m rla", result.stdout)
        self.assertIn(b"csl-report --help", result.stdout)
        self.assertFalse(result.stdout.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", result.stdout)

    def test_subcommand_help_has_the_public_prog(self):
        result = _support.run_cli("csl-report", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertTrue(
            result.stdout.startswith(b"usage: python -m rla csl-report")
        )
        for option in (b"--root", b"--input", b"--output"):
            self.assertIn(option, result.stdout)
        self.assertNotIn(b"--format", result.stdout)
        self.assertIn(b"explicitly selected", result.stdout)
        self.assertNotIn(b"synthetic", result.stdout.lower())
        self.assertTrue(result.stdout.endswith(b"\n"))

    def test_public_closed_stdout_help_reports_output_error(self):
        command = _support.cli_command("csl-report", "--help")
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

    def test_private_entry_point_remains_callable(self):
        data, result = self.run_fixture()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = (self.root / "report.md").read_bytes()
        self.assertTrue(payload.endswith(END_MARKER))
        self.assertIn(
            f"- 输入字节 sha256 {hashlib.sha256(data).hexdigest()}",
            payload.decode("utf-8"),
        )


class FieldShapeTests(IntakeCase):
    def test_id_types_are_preserved_and_boolean_needs_review(self):
        records = [
            {"id": True},
            {"id": 1.0},
            {"id": "  "},
            {"id": -3},
            {"id": "7"},
            {"id": 7},
        ]
        self.write(
            "ids.json",
            json.dumps(records, ensure_ascii=False).encode("utf-8"),
        )
        result = self.run_intake(
            "--input", "ids.json", "--output", "ids.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.root / "ids.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("    导出 id = 需复核"), 2)
        self.assertIn("    导出 id = 未提供", text)
        self.assertIn("    导出 id = -3", text)
        self.assertIn('    导出 id = "7"', text)
        self.assertIn("    导出 id = 7", text)
        self.assertNotIn("    同导出 id", text)

    def test_issued_missing_forms_versus_needs_review(self):
        records = [
            {},
            {"issued": None},
            {"issued": {}},
            {"issued": {"date-parts": None}},
            {"issued": {"literal": "2026 年"}},
            {"issued": {"date-parts": []}},
        ]
        self.write(
            "issued.json",
            json.dumps(records, ensure_ascii=False).encode("utf-8"),
        )
        result = self.run_intake(
            "--input", "issued.json", "--output", "issued.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.root / "issued.md").read_text(encoding="utf-8")
        self.assertEqual(
            text.count("    issued.date-parts = 未提供"), 4
        )
        self.assertEqual(
            text.count("    issued.date-parts = 需复核"), 2
        )

    def test_issued_year_strings_are_indexed_precisely(self):
        records = [
            {"issued": {"date-parts": [[2026, 11, 21]]}},
            {"issued": {"date-parts": [["2026"]]}},
            {"issued": {"date-parts": [["0026", 11, 21]]}},
            {"issued": {"date-parts": [[2026, "11", 21]]}},
            {"issued": {"date-parts": [[2026, 11, "21"]]}},
            {"issued": {"date-parts": [["20a6"]]}},
            {"issued": {"date-parts": [[""]]}},
            {"issued": {"date-parts": [[True]]}},
            {"issued": {"date-parts": [["2026"], ["2027"]]}},
            {"issued": {"date-parts": [["2026", 11, 21]]}},
            {"issued": {"date-parts": [["٢٠٢٦"]]}},
            {"issued": {"date-parts": [[" 2026"]]}},
        ]
        self.write(
            "years.json",
            json.dumps(records, ensure_ascii=False).encode("utf-8"),
        )
        result = self.run_intake(
            "--input", "years.json", "--output", "years.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.root / "years.md").read_text(encoding="utf-8")
        actual = {}
        for chunk in text.split("### 记录 ")[1:]:
            index_text, _, body = chunk.partition("\n")
            actual[int(index_text)] = next(
                line
                for line in body.splitlines()
                if line.startswith("    issued.date-parts = ")
            )
        expected = {
            0: "    issued.date-parts = [2026, 11, 21]",
            1: '    issued.date-parts = ["2026"]',
            2: '    issued.date-parts = ["0026", 11, 21]',
            3: "    issued.date-parts = 需复核",
            4: "    issued.date-parts = 需复核",
            5: "    issued.date-parts = 需复核",
            6: "    issued.date-parts = 需复核",
            7: "    issued.date-parts = 需复核",
            8: "    issued.date-parts = 需复核",
            9: '    issued.date-parts = ["2026", 11, 21]',
            10: "    issued.date-parts = 需复核",
            11: "    issued.date-parts = 需复核",
        }
        self.assertEqual(actual, expected)


class MarkdownEscapingTests(IntakeCase):
    def test_projected_text_stays_literal_inside_the_code_block(self):
        title = (
            "中文标题\n"
            'quote " backslash \\ tick ` '
            "link [x](https://example.invalid/l) "
            "html <b>h</b> embed ![[x]] pipe | "
            "\u202eRTL\u0085NEL\u2028LS\u2029PS"
        )
        record = {
            "title": title,
            "URL": "https://example.invalid/a?x=1&y=`z`|q",
            "author": [
                {"family": 'Fam"\\\n\u202e', "given": "Given"}
            ],
            "note": "SENTINEL-C:\\Synthetic\\secret.pdf",
        }
        self.write(
            "escape.json",
            json.dumps([record], ensure_ascii=False).encode("utf-8"),
        )
        result = self.run_intake(
            "--input", "escape.json", "--output", "escape.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.root / "escape.md").read_text(encoding="utf-8")

        expected_title = (
            '    title = "中文标题\\nquote \\" backslash \\\\ tick ` '
            "link [x](https://example.invalid/l) "
            "html <b>h</b> embed ![[x]] pipe | "
            "\\u202eRTL\\u0085NEL\\u2028LS\\u2029PS\""
        )
        self.assertIn(expected_title, text)
        expected_author = (
            '    author = [{"family": "Fam'
            + '\\"'
            + "\\\\"
            + "\\n"
            + "\\u202e"
            + '", "given": "Given"}]'
        )
        self.assertIn(expected_author, text)
        self.assertIn(
            '    URL = "https://example.invalid/a?x=1&y=`z`|q"', text
        )
        for raw in ("\u202e", "\u0085", "\u2028", "\u2029"):
            with self.subTest(code=hex(ord(raw))):
                self.assertNotIn(raw, text)
        self.assertNotIn("SENTINEL", text)
        self.assertNotIn("secret.pdf", text)


class SharedDecoderTests(unittest.TestCase):
    def test_decode_json_is_shared_with_strict_rules(self):
        self.assertEqual(_audit.decode_json(b"[]"), [])
        with self.assertRaises(_audit._InvalidJson):
            _audit.decode_json(b'[{"a": 1, "a": 2}]')
        with self.assertRaises(_audit._InvalidJson):
            _audit.decode_json(b"\xef\xbb\xbf[]")

    def test_v1_audit_keeps_its_diagnostics(self):
        self.assertEqual(
            _audit.audit_bytes(b"[]"),
            _audit.error_summary("invalid_manifest", "manifest"),
        )
        self.assertEqual(
            _audit.audit_bytes(b"\xef\xbb\xbf[]"),
            _audit.error_summary("invalid_json", "manifest"),
        )


class WriteFailureTests(IntakeCase):
    def _run_with_opener(self, opener):
        data = _fixture_bytes()
        self.write("export.json", data)
        stdout = io.StringIO()
        stderr = io.StringIO()
        try:
            with mock.patch.object(_files, "_open_xb", opener):
                with contextlib.redirect_stdout(
                    stdout
                ), contextlib.redirect_stderr(stderr):
                    code = intake.main(
                        [
                            "--root",
                            str(self.root),
                            "--input",
                            "export.json",
                            "--output",
                            "report.md",
                        ]
                    )
        finally:
            os.chdir(self._old_cwd)
        return data, code, stdout.getvalue(), stderr.getvalue()

    def test_short_write_after_creation(self):
        real_open = _files._open_xb
        streams = []

        class ShortWriteStream:
            def __init__(self, stream):
                self.stream = stream
                self.payload = b""

            def write(self, payload):
                self.payload += payload
                return self.stream.write(payload[:17])

            def close(self):
                self.stream.close()

        def opener(name):
            stream = ShortWriteStream(real_open(name))
            streams.append(stream)
            return stream

        data, code, stdout, stderr = self._run_with_opener(opener)
        self.assertEqual(code, 4)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr, "output_error\npartial_output_possible\n"
        )
        self.assertEqual(len(streams), 1)
        output = (self.root / "report.md").read_bytes()
        self.assertEqual(output, streams[0].payload[:17])
        self.assertGreater(len(output), 0)
        self.assertNotIn(END_MARKER, output)
        self.assertEqual((self.root / "export.json").read_bytes(), data)
        self.assertEqual(os.listdir(self.root), ["export.json", "report.md"])

    def test_write_error_after_creation(self):
        real_open = _files._open_xb

        class FailingWriteStream:
            def __init__(self, stream):
                self.stream = stream

            def write(self, payload):
                raise OSError("simulated write failure")

            def close(self):
                self.stream.close()

        def opener(name):
            return FailingWriteStream(real_open(name))

        data, code, stdout, stderr = self._run_with_opener(opener)
        self.assertEqual(code, 4)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr, "output_error\npartial_output_possible\n"
        )
        output = self.root / "report.md"
        self.assertTrue(output.exists())
        self.assertEqual(output.read_bytes(), b"")
        self.assertEqual((self.root / "export.json").read_bytes(), data)

    def test_close_failure_after_full_write(self):
        real_open = _files._open_xb
        streams = []

        class CloseFailureStream:
            def __init__(self, stream):
                self.stream = stream
                self.payload = b""

            def write(self, payload):
                self.payload += payload
                return self.stream.write(payload)

            def close(self):
                was_closed = self.stream.closed
                self.stream.close()
                if not was_closed:
                    raise OSError("simulated close failure")

        def opener(name):
            stream = CloseFailureStream(real_open(name))
            streams.append(stream)
            return stream

        data, code, stdout, stderr = self._run_with_opener(opener)
        self.assertEqual(code, 4)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr, "output_error\npartial_output_possible\n"
        )
        self.assertEqual(len(streams), 1)
        output = (self.root / "report.md").read_bytes()
        self.assertEqual(output, streams[0].payload)
        self.assertTrue(output.endswith(END_MARKER))
        self.assertEqual((self.root / "export.json").read_bytes(), data)
        self.assertEqual(os.listdir(self.root), ["export.json", "report.md"])


if __name__ == "__main__":
    unittest.main()
