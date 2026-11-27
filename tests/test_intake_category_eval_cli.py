"""File-boundary and command tests for offline category evaluation."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import stat
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _cli, _files, _intake_category_eval as evaluation
from rla import _intake_category_eval_cli as category_cli
from rla import _intake_cli
from rla import _strict_json


RULES = {
    "kind": evaluation.RULES_KIND,
    "schema_version": 1,
    "categories": [
        {"key": "method", "p2_name": "理论与方法", "terms": [
            {"key": "cat", "phrase": "cat"},
            {"key": "model", "phrase": "density model"},
        ]},
        {"key": "evidence", "p2_name": "实验与证据", "terms": [
            {"key": "probe", "phrase": "probe"},
        ]},
    ],
}


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _rules_bytes() -> bytes:
    return _strict_json.json_bytes(RULES)


def _benchmark_value(group="A", *, digest=None):
    rows = {
        "A": [
            ("a1", "ＣＡＴ", "", [], "", ["method"]),
            ("a2", "Probe", "", [], "", ["evidence"]),
            ("a3", "density model and probe", "", [], "", ["evidence", "method"]),
            ("a4", "catalysis", "", [], "", []),
        ],
        "B": [
            ("b1", "Probe", "", [], "", ["method"]),
            ("b2", "catalysis", "", [], "", ["evidence"]),
            ("b3", "", "density model", [], "", ["method"]),
            ("b4", "cat", "", [], "", ["method"]),
        ],
    }[group]
    rules_digest = _digest(_rules_bytes()) if digest is None else digest
    return {
        "kind": evaluation.BENCHMARK_KIND,
        "schema_version": 1,
        "evidence_kind": "synthetic",
        "split": "held_out",
        "rules_sha256": rules_digest,
        "samples": [
            {
                "id": sample_id,
                "title": title,
                "abstract": abstract,
                "keywords": keywords,
                "journal": journal,
                "gold": gold,
            }
            for sample_id, title, abstract, keywords, journal, gold in rows
        ],
    }


def _benchmark_bytes(group="A", *, digest=None) -> bytes:
    return _strict_json.json_bytes(_benchmark_value(group, digest=digest))


class Result:
    def __init__(self, code, stdout, stderr):
        self.code = code
        self.stdout = stdout
        self.stderr = stderr


class CategoryEvalCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rla-category-eval-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "合成输入 根"
        self.root.mkdir()
        self.rules_payload = _rules_bytes()
        self.benchmark_payload = _benchmark_bytes()
        (self.root / "rules.json").write_bytes(self.rules_payload)
        (self.root / "benchmark.json").write_bytes(self.benchmark_payload)
        self.report, self.report_payload = evaluation.parse_and_evaluate(
            self.rules_payload, self.benchmark_payload
        )

    def argv(self, action="report", *, root=None, rules="rules.json", benchmark="benchmark.json", candidate=None):
        result = [
            "category-eval", action,
            "--root", str(self.root if root is None else root),
            "--rules", rules,
            "--benchmark", benchmark,
        ]
        if candidate is not None:
            result.extend(("--candidate", candidate))
        return result

    def run_cli(self, *argv, stdout_error=False):
        stdout = bytearray()
        stderr = bytearray()

        def write_stdout(payload):
            if stdout_error:
                raise OSError("closed pipe")
            stdout.extend(payload)

        def write_stderr(message):
            stderr.extend(message.encode("utf-8"))

        with (
            mock.patch.object(_intake_cli, "_write_stdout", write_stdout),
            mock.patch.object(_intake_cli, "_write_stderr", write_stderr),
            mock.patch.object(category_cli, "_write_stdout", write_stdout),
            mock.patch.object(category_cli, "_write_stderr", write_stderr),
            mock.patch.object(_cli, "_write_stdout", write_stdout),
            mock.patch.object(_cli, "_write_stderr", write_stderr),
        ):
            code = _intake_cli.main(list(argv))
        return Result(code, bytes(stdout), bytes(stderr))

    def assert_failure(self, result, code, diagnostic):
        self.assertEqual(result.code, code)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, diagnostic.encode("utf-8") + b"\n")

    def test_report_and_verify_return_frozen_bytes_without_writing_files(self):
        result = self.run_cli(*self.argv())
        self.assertEqual((result.code, result.stderr), (0, b""))
        self.assertEqual(result.stdout, self.report_payload)
        self.assertEqual((self.root / "rules.json").read_bytes(), self.rules_payload)
        self.assertEqual((self.root / "benchmark.json").read_bytes(), self.benchmark_payload)
        self.assertFalse((self.root / "report.json").exists())

        candidate = self.root / "candidate.json"
        candidate.write_bytes(self.report_payload)
        receipt = self.run_cli(
            *self.argv("verify", candidate="candidate.json")
        )
        expected_receipt = evaluation.verification_receipt(
            self.report, self.report_payload, len(self.report_payload)
        )
        self.assertEqual((receipt.code, receipt.stderr), (0, b""))
        self.assertEqual(receipt.stdout, expected_receipt)
        self.assertEqual(
            set(json.loads(receipt.stdout)),
            {
                "kind", "schema_version", "status", "report_status", "report_sha256",
                "candidate_bytes", "decision_boundary", "auto_write_authorized",
            },
        )

    def test_attention_report_and_verification_use_exit_one_with_empty_stderr(self):
        (self.root / "benchmark.json").write_bytes(_benchmark_bytes("B"))
        expected, payload = evaluation.parse_and_evaluate(
            self.rules_payload, _benchmark_bytes("B")
        )
        self.assertEqual(expected["status"], "attention_required")
        report = self.run_cli(*self.argv())
        self.assertEqual((report.code, report.stderr, report.stdout), (1, b"", payload))
        (self.root / "candidate.json").write_bytes(payload)
        verified = self.run_cli(*self.argv("verify", candidate="candidate.json"))
        self.assertEqual(verified.code, 1)
        self.assertEqual(verified.stderr, b"")
        self.assertEqual(
            json.loads(verified.stdout)["report_status"], "attention_required"
        )

    def test_help_repeated_scalar_options_and_abbreviations(self):
        help_result = self.run_cli("category-eval", "--help")
        self.assertEqual((help_result.code, help_result.stderr), (0, b""))
        self.assertIn(b"report", help_result.stdout)
        self.assertIn(b"verify", help_result.stdout)
        action_help = self.run_cli(*self.argv(), "--help")
        self.assertEqual((action_help.code, action_help.stderr), (0, b""))

        invalid = (
            self.argv() + ["--root", str(self.root)],
            self.argv() + ["--rules", "rules.json"],
            self.argv() + ["--benchmark", "benchmark.json"],
            self.argv() + ["--rules", "rul", "--benchmark", "benchmark.json"],
            self.argv() + ["--output", "out.json"],
            self.argv("verify", candidate="candidate.json") + ["--candidate", "again.json"],
        )
        for command in invalid:
            with self.subTest(command=command):
                self.assert_failure(self.run_cli(*command), 2, "usage_error")

    def test_input_and_digest_priority_including_gold_and_budget(self):
        invalid_benchmark = b"not json"
        cases = (
            ("rules.json", None, invalid_benchmark, "rules_unreadable"),
            ("rules.json", b"{", None, "invalid_json"),
            (
                "rules.json",
                _strict_json.json_bytes({"kind": evaluation.RULES_KIND, "schema_version": 2}),
                None,
                "unsupported_version",
            ),
            (
                "rules.json",
                _strict_json.json_bytes({"kind": evaluation.RULES_KIND, "schema_version": 1, "categories": []}),
                invalid_benchmark,
                "rules_invalid",
            ),
        )
        for index, (name, rules_payload, benchmark_payload, expected) in enumerate(cases):
            if rules_payload is not None:
                (self.root / name).write_bytes(rules_payload)
            else:
                name = "missing-rules.json"
            if benchmark_payload is None:
                (self.root / "benchmark.json").unlink(missing_ok=True)
            else:
                (self.root / "benchmark.json").write_bytes(benchmark_payload)
            with self.subTest(index=index):
                result = self.run_cli(*self.argv(rules=name))
                self.assert_failure(result, 3, expected)

        (self.root / "rules.json").write_bytes(self.rules_payload)
        benchmark_cases = (
            (None, "benchmark_unreadable"),
            (b"{", "invalid_json"),
            (
                _strict_json.json_bytes({"kind": evaluation.BENCHMARK_KIND, "schema_version": 2}),
                "unsupported_version",
            ),
            (_strict_json.json_bytes(_benchmark_value(digest="0" * 64) | {"extra": 1}), "benchmark_invalid"),
            (_benchmark_bytes(digest="0" * 64), "rules_digest_mismatch"),
        )
        for index, (benchmark_payload, expected) in enumerate(benchmark_cases):
            benchmark_path = self.root / "benchmark.json"
            if benchmark_payload is None:
                benchmark_path.unlink(missing_ok=True)
            else:
                benchmark_path.write_bytes(benchmark_payload)
            with self.subTest(benchmark_index=index):
                self.assert_failure(self.run_cli(*self.argv()), 3, expected)

        wrong_digest_with_bad_gold = _benchmark_value(digest="0" * 64)
        wrong_digest_with_bad_gold["samples"][0]["gold"] = ["unknown"]
        (self.root / "benchmark.json").write_bytes(
            _strict_json.json_bytes(wrong_digest_with_bad_gold)
        )
        self.assert_failure(
            self.run_cli(*self.argv()), 3, "benchmark_invalid"
        )

        large = _benchmark_value(digest="0" * 64)
        large["samples"] = [
            {
                "id": f"s{index:03d}", "title": "", "abstract": "x " * 1024,
                "keywords": [], "journal": "", "gold": [],
            }
            for index in range(65)
        ]
        (self.root / "benchmark.json").write_bytes(_strict_json.json_bytes(large))
        self.assert_failure(
            self.run_cli(*self.argv()), 3, "rules_digest_mismatch"
        )

        large["rules_sha256"] = _digest(self.rules_payload)
        (self.root / "benchmark.json").write_bytes(_strict_json.json_bytes(large))
        self.assert_failure(self.run_cli(*self.argv()), 3, "evaluation_limit")

    def test_candidate_comparison_is_raw_bytes_and_errors_follow_rebuild(self):
        candidate = self.root / "candidate.json"
        for mutation in (
            b"not JSON",
            self.report_payload[:-1],
            self.report_payload + b" ",
            b"X" + self.report_payload[1:],
            self.report_payload.replace(b"\n", b"\r\n", 1),
        ):
            candidate.write_bytes(mutation)
            result = self.run_cli(*self.argv("verify", candidate="candidate.json"))
            self.assert_failure(result, 3, "candidate_mismatch")

        candidate.unlink()
        self.assert_failure(
            self.run_cli(*self.argv("verify", candidate="missing.json")),
            3,
            "candidate_unreadable",
        )

        candidate.write_bytes(
            self.report_payload
            + b" " * (evaluation.MAX_INPUT_BYTES - len(self.report_payload))
        )
        within_limit = self.run_cli(
            *self.argv("verify", candidate="candidate.json")
        )
        self.assert_failure(within_limit, 3, "candidate_mismatch")
        candidate.write_bytes(b"x" * (evaluation.MAX_INPUT_BYTES + 1))
        over_limit = self.run_cli(
            *self.argv("verify", candidate="candidate.json")
        )
        self.assert_failure(over_limit, 3, "candidate_unreadable")

        candidate.write_bytes(self.report_payload)
        original_read = _files._read_child

        def mutate_after_read(name, read_limit, **kwargs):
            payload, handle_stat = original_read(name, read_limit, **kwargs)
            candidate.write_bytes(self.report_payload[:-1])
            return payload, handle_stat

        with mock.patch.object(
            _files,
            "_read_child",
            side_effect=mutate_after_read,
        ):
            changed_during_lifecycle = self.run_cli(
                *self.argv("verify", candidate="candidate.json")
            )
        self.assert_failure(changed_during_lifecycle, 3, "candidate_unreadable")

        (self.root / "benchmark.json").write_bytes(b"invalid")
        self.assert_failure(
            self.run_cli(*self.argv("verify", candidate="missing.json")),
            3,
            "invalid_json",
        )

    def test_name_aliases_hard_links_and_unreadable_file_kinds(self):
        aliased = self.run_cli(*self.argv(rules="rules.json", benchmark="RULES.JSON"))
        self.assert_failure(aliased, 2, "usage_error")

        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=AssertionError("aliased files were opened"),
        ):
            aliased = self.run_cli(*self.argv(rules="bad?.json"))
        self.assert_failure(aliased, 2, "usage_error")

        hard_link = self.root / "same-rules.json"
        try:
            os.link(self.root / "rules.json", hard_link)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=AssertionError("hard-link role aliases were opened"),
        ):
            aliased = self.run_cli(*self.argv(benchmark="same-rules.json"))
        self.assert_failure(aliased, 2, "usage_error")

        (self.root / "rules.json").write_bytes(self.rules_payload)
        self.assert_failure(
            self.run_cli(*self.argv(rules="same-rules.json")),
            3,
            "rules_unreadable",
        )

        directory_rules = self.root / "directory.json"
        directory_rules.mkdir()
        self.assert_failure(
            self.run_cli(*self.argv(rules="directory.json")),
            3,
            "rules_unreadable",
        )

    def test_reparse_directory_junction_is_unreadable(self):
        if os.name != "nt":
            self.skipTest("Windows directory junctions are unavailable")
        junction_root = self.base / "junction-root"
        junction_root.mkdir()
        (junction_root / "rules.json").write_bytes(self.rules_payload)
        (junction_root / "benchmark.json").write_bytes(self.benchmark_payload)
        target = self.base / "junction-target"
        target.mkdir()
        link = junction_root / "junction.json"
        try:
            created = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        except OSError as exc:
            self.skipTest(f"cmd.exe unavailable: {exc}")
        if created.returncode != 0 or not os.path.lexists(link):
            self.skipTest(
                "directory junction creation unavailable: "
                + created.stderr.decode("utf-8", errors="replace")
            )
        self.addCleanup(lambda: link.rmdir() if os.path.lexists(link) else None)
        info = os.lstat(link)
        self.assertTrue(
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        )
        self.assert_failure(
            self.run_cli(
                *self.argv(root=junction_root, rules="junction.json")
            ),
            3,
            "rules_unreadable",
        )

    def test_root_lexical_alias_and_runtime_rebinding_are_usage_errors(self):
        alias_root = str(self.root) + "\\."
        self.assert_failure(
            self.run_cli(*self.argv(root=alias_root)), 2, "usage_error"
        )

        replacement = self.base / "replacement"
        replacement.mkdir()
        (replacement / "rules.json").write_bytes(self.rules_payload)
        (replacement / "benchmark.json").write_bytes(self.benchmark_payload)
        displaced = self.base / "displaced-original"
        original_read = _files.read_input_with_identity
        did_replace = False

        def replace_root_after_read(name, **kwargs):
            nonlocal did_replace
            result = original_read(name, **kwargs)
            if name == "rules.json" and not did_replace:
                os.chdir(self.base)
                os.replace(self.root, displaced)
                os.replace(replacement, self.root)
                os.chdir(displaced)
                did_replace = True
            return result

        cwd_before = os.getcwd()
        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=replace_root_after_read,
        ):
            result = self.run_cli(*self.argv())
        self.assertTrue(did_replace)
        self.assert_failure(result, 2, "usage_error")
        self.assertEqual(os.getcwd(), cwd_before)
        self.assertEqual((self.root / "rules.json").read_bytes(), self.rules_payload)

    def test_preflight_to_handle_replacement_is_role_unreadable(self):
        original_read = _files.read_input_with_identity
        replaced = False

        def replace_benchmark_before_open(name, **kwargs):
            nonlocal replaced
            if name == "benchmark.json" and not replaced:
                incoming = self.root / "replacement-benchmark.json"
                incoming.write_bytes(self.benchmark_payload)
                os.replace(incoming, self.root / "benchmark.json")
                replaced = True
            return original_read(name, **kwargs)

        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=replace_benchmark_before_open,
        ):
            result = self.run_cli(*self.argv())
        self.assertTrue(replaced)
        self.assert_failure(result, 3, "benchmark_unreadable")

    def test_open_handle_to_final_path_replacement_is_role_unreadable(self):
        original_read = _files.read_input_with_identity
        replaced = False

        def replace_rules_after_open(name, **kwargs):
            nonlocal replaced
            result = original_read(name, **kwargs)
            if name == "rules.json" and not replaced:
                incoming = self.root / "replacement-rules.json"
                incoming.write_bytes(self.rules_payload)
                os.replace(incoming, self.root / "rules.json")
                replaced = True
            return result

        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=replace_rules_after_open,
        ):
            result = self.run_cli(*self.argv())
        self.assertTrue(replaced)
        self.assert_failure(result, 3, "rules_unreadable")

    def test_two_roles_rebound_to_one_entity_are_usage_error(self):
        shared = self.root / "shared.json"
        shared.write_bytes(b"shared synthetic object")
        original_read = _files.read_input_with_identity
        rebound = False

        def rebind_both_after_rules_read(name, **kwargs):
            nonlocal rebound
            result = original_read(name, **kwargs)
            if name == "rules.json" and not rebound:
                (self.root / "rules.json").unlink()
                (self.root / "benchmark.json").unlink()
                os.link(shared, self.root / "rules.json")
                os.link(shared, self.root / "benchmark.json")
                rebound = True
            return result

        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=rebind_both_after_rules_read,
        ):
            result = self.run_cli(*self.argv())
        self.assertTrue(rebound)
        self.assert_failure(result, 2, "usage_error")

    def test_candidate_preflight_to_handle_replacement_is_unreadable(self):
        candidate = self.root / "candidate.json"
        candidate.write_bytes(self.report_payload)
        original_read = _files._read_child
        replaced = False

        def replace_candidate_before_open(name, read_limit, **kwargs):
            nonlocal replaced
            if name == "candidate.json" and not replaced:
                incoming = self.root / "replacement-candidate.json"
                incoming.write_bytes(self.report_payload)
                os.replace(incoming, candidate)
                replaced = True
            return original_read(name, read_limit, **kwargs)

        with mock.patch.object(
            _files,
            "_read_child",
            side_effect=replace_candidate_before_open,
        ):
            result = self.run_cli(*self.argv("verify", candidate="candidate.json"))
        self.assertTrue(replaced)
        self.assert_failure(result, 3, "candidate_unreadable")

    def test_candidate_swap_to_b_and_back_to_preflight_a_uses_handle_identity(self):
        candidate = self.root / "candidate.json"
        candidate.write_bytes(self.report_payload + b" ")
        incoming_b = self.root / "candidate-B.json"
        incoming_b.write_bytes(self.report_payload)
        held_a = self.root / "candidate-A.json"
        original_read = _files._read_child
        swapped = False

        def swap_away_and_restore(name, read_limit, **kwargs):
            nonlocal swapped
            if name != "candidate.json" or swapped:
                return original_read(name, read_limit, **kwargs)
            os.replace(candidate, held_a)
            os.replace(incoming_b, candidate)
            payload, handle_stat = original_read(name, read_limit, **kwargs)
            os.replace(candidate, incoming_b)
            os.replace(held_a, candidate)
            swapped = True
            return payload, handle_stat

        with mock.patch.object(
            _files,
            "_read_child",
            side_effect=swap_away_and_restore,
        ):
            result = self.run_cli(*self.argv("verify", candidate="candidate.json"))
        self.assertTrue(swapped)
        self.assert_failure(result, 3, "candidate_unreadable")
        self.assertEqual(candidate.read_bytes(), self.report_payload + b" ")

    def test_stdout_failure_is_four_and_stderr_is_fixed(self):
        result = self.run_cli(*self.argv(), stdout_error=True)
        self.assertEqual((result.code, result.stdout, result.stderr), (4, b"", b"output_error\n"))

    def test_privacy_sentinels_and_read_only_execution_guards(self):
        rules = json.loads(self.rules_payload)
        rules["categories"][0]["p2_name"] = "PRIVATE_CATEGORY_SENTINEL"
        rules["categories"][0]["terms"][0]["phrase"] = "PRIVATE_PHRASE_SENTINEL"
        rules_payload = _strict_json.json_bytes(rules)
        benchmark = {
            "kind": evaluation.BENCHMARK_KIND,
            "schema_version": 1,
            "evidence_kind": "synthetic",
            "split": "held_out",
            "rules_sha256": _digest(rules_payload),
            "samples": [
                {
                    "id": "private1",
                    "title": "PRIVATE_TITLE_SENTINEL",
                    "abstract": "PRIVATE_ABSTRACT_SENTINEL",
                    "keywords": ["PRIVATE_KEYWORD_SENTINEL"],
                    "journal": "PRIVATE_JOURNAL_SENTINEL",
                    "gold": ["method"],
                }
            ],
        }
        benchmark_payload = _strict_json.json_bytes(benchmark)
        (self.root / "rules.json").write_bytes(rules_payload)
        (self.root / "benchmark.json").write_bytes(benchmark_payload)
        no_write = mock.Mock(side_effect=AssertionError("write path called"))
        no_external = mock.Mock(side_effect=AssertionError("network path called"))
        no_sqlite = mock.Mock(side_effect=AssertionError("SQLite opened"))
        no_scan = mock.Mock(side_effect=AssertionError("directory scanned"))
        with (
            mock.patch.object(_files, "write_output", no_write),
            mock.patch.object(sqlite3, "connect", no_sqlite),
            mock.patch.object(socket, "socket", no_external),
            mock.patch.object(os, "scandir", no_scan),
        ):
            result = self.run_cli(*self.argv())
        self.assertIn(result.code, (0, 1))
        self.assertEqual(result.stderr, b"")
        for sentinel in (
            "PRIVATE_CATEGORY_SENTINEL",
            "PRIVATE_PHRASE_SENTINEL",
            "PRIVATE_TITLE_SENTINEL",
            "PRIVATE_ABSTRACT_SENTINEL",
            "PRIVATE_KEYWORD_SENTINEL",
            "PRIVATE_JOURNAL_SENTINEL",
            str(self.root),
        ):
            self.assertNotIn(sentinel.encode("utf-8"), result.stdout)
        no_write.assert_not_called()
        no_sqlite.assert_not_called()
        no_external.assert_not_called()
        no_scan.assert_not_called()
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()),
            ["benchmark.json", "rules.json"],
        )

    def test_real_closed_pipe_exits_four_for_report_and_help(self):
        commands = (
            _support.cli_command("intake", *self.argv()),
            _support.cli_command("intake", "category-eval", "--help"),
        )
        for command in commands:
            with self.subTest(command=command[-3:]):
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                assert process.stdout is not None
                assert process.stderr is not None
                process.stdout.close()
                stderr = process.stderr.read()
                code = process.wait(timeout=20)
                process.stderr.close()
                self.assertEqual(code, 4, stderr)
                self.assertEqual(stderr, b"output_error\n")


if __name__ == "__main__":
    unittest.main()
