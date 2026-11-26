"""CLI ordering, path and delivery tests for checkpoint retention."""

from __future__ import annotations

import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401

from rla import _checkpoint_retention as _retention
from rla import _cli, _files, _intake_cli
from rla import _intake_recovery as _recovery
from test_checkpoint_retention import (
    WORKSPACE,
    _digest,
    _selection_payload,
    _write_checkpoint,
)


class _Result:
    def __init__(self, code, stdout, stderr):
        self.code = code
        self.stdout = stdout
        self.stderr = stderr


class CheckpointRetentionCliTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(
            prefix="rla-retention-cli-"
        )
        self.addCleanup(self._temporary.cleanup)
        self.base = Path(self._temporary.name)
        self.root = self.base / "选择单 根目录"
        self.root.mkdir()
        self.checkpoints = self.base / "检查点目录"
        self.checkpoints.mkdir()

    def checkpoint(self, generation, *, workspace=WORKSPACE, categories=None, candidates=None):
        path = self.checkpoints / f"gen-{generation}"
        digest, manifest, snapshot = _write_checkpoint(
            path,
            workspace=workspace,
            categories=[] if categories is None else categories,
            candidates=[] if candidates is None else candidates,
        )
        return path, digest, manifest, snapshot

    def write_selection(self, rows, *, min_keep=1, name="selection.json", workspace=WORKSPACE):
        values = [
            {
                "generation": generation,
                "checkpoint_sha256": sha256,
                "hold": hold,
            }
            for generation, sha256, hold in rows
        ]
        payload = _selection_payload(values, min_keep, workspace)
        (self.root / name).write_bytes(payload)
        return payload

    def argv(self, action, checkpoints, *, root=None, selection="selection.json", candidate=None):
        result = [
            "checkpoint-retention",
            action,
            "--root",
            str(self.root if root is None else root),
            "--selection",
            selection,
        ]
        for generation, directory in checkpoints:
            result.extend(("--checkpoint", str(generation), str(directory)))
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
            mock.patch.object(_cli, "_write_stdout", write_stdout),
            mock.patch.object(_cli, "_write_stderr", write_stderr),
        ):
            code = _intake_cli.main(list(argv))
        return _Result(code, bytes(stdout), bytes(stderr))

    def assert_failure(self, result, code, diagnostic):
        self.assertEqual(result.code, code)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, diagnostic.encode("utf-8") + b"\n")

    def test_help_and_repeated_scalar_options(self):
        result = self.run_cli("checkpoint-retention", "--help")
        self.assertEqual((result.code, result.stderr), (0, b""))
        self.assertIn(b"plan", result.stdout)
        self.assertIn(b"verify", result.stdout)
        result = self.run_cli("checkpoint-retention", "plan", "--help")
        self.assertEqual((result.code, result.stderr), (0, b""))
        self.assertIn(b"--checkpoint GEN DIR", result.stdout)

        repeated_root = self.run_cli(
            "checkpoint-retention",
            "plan",
            "--root",
            str(self.root),
            "--root",
            str(self.root),
            "--selection",
            "selection.json",
            "--checkpoint",
            "1",
            str(self.checkpoints),
        )
        repeated_selection = self.run_cli(
            "checkpoint-retention",
            "plan",
            "--root",
            str(self.root),
            "--selection",
            "selection.json",
            "--selection",
            "selection.json",
            "--checkpoint",
            "1",
            str(self.checkpoints),
        )
        repeated_candidate = self.run_cli(
            "checkpoint-retention",
            "verify",
            "--root",
            str(self.root),
            "--selection",
            "selection.json",
            "--checkpoint",
            "1",
            str(self.checkpoints),
            "--candidate",
            "candidate.json",
            "--candidate",
            "candidate.json",
        )
        for item in (repeated_root, repeated_selection, repeated_candidate):
            self.assert_failure(item, 2, "usage_error")

    def test_abbreviations_are_disabled_and_checkpoint_is_repeatable(self):
        result = self.run_cli(
            "checkpoint-retention",
            "plan",
            "--root",
            str(self.root),
            "--selec",
            "selection.json",
            "--checkpoint",
            "1",
            str(self.checkpoints),
        )
        self.assert_failure(result, 2, "usage_error")

        first = self.checkpoint(10, categories=["A"])
        second = self.checkpoint(20, categories=["B"])
        self.write_selection([(10, first[1], False), (20, second[1], False)])
        result = self.run_cli(*self.argv("plan", [(20, second[0]), (10, first[0])]))
        self.assertEqual((result.code, result.stderr), (0, b""))
        self.assertEqual([row["generation"] for row in json.loads(result.stdout)["plan"]["generations"]], [10, 20])

    def test_usage_and_path_errors_precede_selection_read(self):
        first = self.checkpoint(1)
        self.write_selection([(1, first[1], False)])
        bad_commands = (
            self.argv("plan", [("01", first[0])]),
            self.argv("plan", [("1", first[0]), ("1", first[0])]),
            self.argv("plan", [("1", str(first[0]) + "\\missing")]),
            self.argv("plan", [("1", str(first[0]) + ":stream")]),
            self.argv("plan", [("1", str(first[0]) + "\\wild*")]),
            self.argv("plan", [("1", str(first[0]) + "\\NUL")]),
            self.argv("plan", [("1", str(first[0]) + "\\bad.")]),
            self.argv("plan", [("1", str(first[0]) + "\\.")]),
            self.argv("plan", [("1", str(first[0]) + "\\..")]),
            self.argv("plan", [("1", "\\\\?\\C:\\device")]),
        )
        for argv in bad_commands:
            with self.subTest(argv=argv):
                with mock.patch.object(
                    _files,
                    "read_input_with_identity",
                    side_effect=AssertionError("selection was read"),
                ):
                    result = self.run_cli(*argv)
                self.assert_failure(result, 2, "usage_error")

        self.write_selection([(1, first[1], False)])
        bad_pair = self.run_cli(
            *self.argv("plan", [(1, first[0]), (2, first[0])])
        )
        self.assert_failure(bad_pair, 2, "usage_error")

        case_alias = Path(str(first[0]).upper())
        case_alias_error = self.run_cli(
            *self.argv("plan", [(1, first[0]), (2, case_alias)])
        )
        self.assert_failure(case_alias_error, 2, "usage_error")

        nested = first[0] / "child"
        nested.mkdir()
        nested_error = self.run_cli(
            *self.argv("plan", [(1, first[0]), (2, nested)])
        )
        self.assert_failure(nested_error, 2, "usage_error")

        root_inside_checkpoint = first[0] / "selection-root"
        root_inside_checkpoint.mkdir()
        root_error = self.run_cli(
            *self.argv("plan", [(1, first[0])], root=root_inside_checkpoint)
        )
        self.assert_failure(root_error, 2, "usage_error")

        same_root_error = self.run_cli(
            *self.argv("plan", [(1, first[0])], root=first[0])
        )
        self.assert_failure(same_root_error, 2, "usage_error")

        for action, selection, candidate in (
            ("plan", "../selection.json", None),
            ("verify", "selection.json", "bad?:candidate.json"),
        ):
            with self.subTest(selection=selection, candidate=candidate):
                argv = self.argv(
                    action,
                    [(1, first[0])],
                    selection=selection,
                    candidate=candidate,
                )
                result = self.run_cli(*argv)
                self.assert_failure(result, 2, "usage_error")

    def test_short_directory_alias_is_rejected_before_selection_read(self):
        checkpoint = self.checkpoint(1)
        get_short_path = ctypes.WinDLL(
            "kernel32", use_last_error=True
        ).GetShortPathNameW
        get_short_path.argtypes = (
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
        )
        get_short_path.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(32768)
        length = get_short_path(str(checkpoint[0]), buffer, len(buffer))
        if not length or length >= len(buffer):
            self.skipTest("short directory names are unavailable")
        short_path = Path(buffer.value)
        if os.path.normcase(str(short_path)) == os.path.normcase(
            str(checkpoint[0])
        ):
            self.skipTest("the selected directory has no short-name alias")

        argv = self.argv(
            "plan", [(1, checkpoint[0]), (2, short_path)]
        )
        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=AssertionError("selection was read"),
        ):
            result = self.run_cli(*argv)
        self.assert_failure(result, 2, "usage_error")

    def test_root_may_be_a_common_parent_and_checkpoints_may_be_separate(self):
        root = self.base / "共同父目录"
        root.mkdir()
        left_parent = self.base / "backup-left"
        right_parent = self.base / "backup-right"
        left_parent.mkdir()
        right_parent.mkdir()
        first = _write_checkpoint(left_parent / "cp-10", categories=["A"])
        second = _write_checkpoint(right_parent / "cp-30", categories=["B"])
        rows = [(30, second[0], False), (10, first[0], False)]
        selection = _selection_payload(
            [
                {"generation": generation, "checkpoint_sha256": sha256, "hold": hold}
                for generation, sha256, hold in rows
            ]
        )
        (root / "selection.json").write_bytes(selection)
        result = self.run_cli(
            *self.argv(
                "plan",
                [(30, right_parent / "cp-30"), (10, left_parent / "cp-10")],
                root=root,
            )
        )
        self.assertEqual((result.code, result.stderr), (0, b""))

    def test_selection_names_and_physical_aliases_are_usage_errors_before_read(self):
        checkpoint = self.checkpoint(1)
        self.write_selection([(1, checkpoint[1], False)])
        for candidate in ("selection.json", "SELECTION.JSON"):
            argv = self.argv("verify", [(1, checkpoint[0])], candidate=candidate)
            with mock.patch.object(
                _files,
                "read_input_with_identity",
                side_effect=AssertionError("selection was read"),
            ):
                result = self.run_cli(*argv)
            self.assert_failure(result, 2, "usage_error")

        alias = self.root / "candidate.json"
        try:
            os.link(self.root / "selection.json", alias)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        argv = self.argv("verify", [(1, checkpoint[0])], candidate="candidate.json")
        with mock.patch.object(
            _files,
            "read_input_with_identity",
            side_effect=AssertionError("selection was read"),
        ):
            result = self.run_cli(*argv)
        self.assert_failure(result, 2, "usage_error")

    def test_symlink_alias_precedes_selection_read(self):
        checkpoint = self.checkpoint(1)
        (self.root / "selection.json").write_bytes(b"invalid selection")
        (self.root / "candidate.json").write_bytes(b"candidate placeholder")
        argv = self.argv(
            "verify", [(1, checkpoint[0])], candidate="candidate.json"
        )
        with (
            mock.patch.object(_files, "same_child_file", return_value=False),
            mock.patch.object(_retention.os.path, "samefile", return_value=True),
            mock.patch.object(
                _files,
                "read_input_with_identity",
                side_effect=AssertionError("selection was read"),
            ),
        ):
            result = self.run_cli(*argv)
        self.assert_failure(result, 2, "usage_error")

    def test_selection_diagnostics_and_generation_set_priority(self):
        checkpoint = self.checkpoint(1)
        (self.root / "selection.json").unlink(missing_ok=True)
        result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(result, 3, "selection_unreadable")

        (self.root / "selection.json").write_bytes(b"\xef\xbb\xbf{}")
        result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(result, 3, "invalid_json")

        (self.root / "selection.json").write_bytes(b'{"kind":"x","kind":"y"}')
        result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(result, 3, "invalid_json")

        for invalid_json in (
            b'{"kind":1,"\\u006b\\u0069\\u006e\\u0064":2}',
            b"\xff",
            b'{"value":NaN}',
            b'{"value":"\\ud800"}',
        ):
            with self.subTest(invalid_json=invalid_json):
                (self.root / "selection.json").write_bytes(invalid_json)
                result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
                self.assert_failure(result, 3, "invalid_json")

        (self.root / "selection.json").write_bytes(b" " * (1024 * 1024 + 1))
        result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(result, 3, "selection_unreadable")

        invalid_values = (
            {"schema_version": True},
            {"min_keep": True},
            {"generations": []},
            {"hold": 1},
            {"generation": 1.0},
            {"checkpoint_sha256": "A" * 64},
            {"extra": 1},
        )
        for override in invalid_values:
            value = {
                "kind": "rla_checkpoint_retention_selection",
                "schema_version": 1,
                "workspace_id": WORKSPACE,
                "min_keep": 1,
                "generations": [
                    {"generation": 1, "checkpoint_sha256": checkpoint[1], "hold": False}
                ],
            }
            if "generation" in override:
                value["generations"][0]["generation"] = override["generation"]
            elif "checkpoint_sha256" in override:
                value["generations"][0]["checkpoint_sha256"] = override["checkpoint_sha256"]
            elif "hold" in override:
                value["generations"][0]["hold"] = override["hold"]
            else:
                value.update(override)
            (self.root / "selection.json").write_bytes(_intake_cli._json_bytes(value))
            result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
            self.assert_failure(result, 3, "selection_invalid")

        self.write_selection([(2, "0" * 64, False)])
        result = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(result, 2, "usage_error")

    def test_checkpoint_errors_precede_candidate_read(self):
        checkpoint = self.checkpoint(1)
        latest = self.checkpoint(2, categories=["latest"])
        (self.root / "selection.json").write_bytes(
            _selection_payload(
                [
                    {"generation": 1, "checkpoint_sha256": checkpoint[1], "hold": False},
                    {"generation": 2, "checkpoint_sha256": latest[1], "hold": False},
                ]
            )
        )
        snapshot_path = latest[0] / "snapshot.json"
        snapshot = bytearray(snapshot_path.read_bytes())
        latest_text = b'"latest"'
        latest_offset = snapshot.index(latest_text) + 1
        snapshot[latest_offset] = ord("x")
        snapshot_path.write_bytes(snapshot)
        checkpoints = [(1, checkpoint[0]), (2, latest[0])]
        plan_result = self.run_cli(*self.argv("plan", checkpoints))
        self.assert_failure(plan_result, 3, "checkpoint_invalid")
        verify_result = self.run_cli(
            *self.argv("verify", checkpoints, candidate="missing.json")
        )
        self.assert_failure(verify_result, 3, "checkpoint_invalid")

    def test_verify_rejects_root_replacement_before_candidate_read(self):
        checkpoint = self.checkpoint(1, categories=["A"])
        self.write_selection([(1, checkpoint[1], False)])
        checkpoint_args = [(1, checkpoint[0])]
        expected = _retention.plan(
            str(self.root),
            "selection.json",
            [("1", str(checkpoint[0]))],
        ).payload
        (self.root / "candidate.json").write_bytes(expected)

        replacement = self.base / "replacement-root"
        replacement.mkdir()
        (replacement / "candidate.json").write_bytes(expected)
        displaced = self.base / "pinned-original-root"
        load_checkpoint = _recovery._load_checkpoint_for_retention
        replaced = False

        def replace_after_checkpoint_load(*args, **kwargs):
            nonlocal replaced
            result = load_checkpoint(*args, **kwargs)
            if not replaced:
                os.chdir(self.base)
                os.replace(self.root, displaced)
                os.replace(replacement, self.root)
                os.chdir(displaced)
                replaced = True
            return result

        argv = self.argv(
            "verify", checkpoint_args, candidate="candidate.json"
        )
        with (
            mock.patch.object(
                _recovery,
                "_load_checkpoint_for_retention",
                side_effect=replace_after_checkpoint_load,
            ),
            mock.patch.object(
                _files,
                "read_candidate",
                side_effect=AssertionError("candidate bytes were read"),
            ),
        ):
            result = self.run_cli(*argv)

        self.assertTrue(replaced)
        self.assert_failure(result, 2, "usage_error")
        self.assertEqual((self.root / "candidate.json").read_bytes(), expected)

    def test_candidate_unreadable_and_five_byte_mutations_mismatch(self):
        checkpoint = self.checkpoint(1, categories=["A"])
        self.write_selection([(1, checkpoint[1], False)])
        base = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assertEqual((base.code, base.stderr), (0, b""))
        expected = base.stdout

        unreadable = self.run_cli(
            *self.argv("verify", [(1, checkpoint[0])], candidate="missing.json")
        )
        self.assert_failure(unreadable, 3, "candidate_unreadable")

        mutations = (
            expected[:-1],
            expected + b" ",
            b"X" + expected[1:],
            expected.replace(b"\n", b"\r\n", 1),
            expected.replace(b'"status": "ready"', b'"status" : "ready"', 1),
        )
        for index, payload in enumerate(mutations):
            with self.subTest(mutation=index):
                candidate_name = f"candidate-{index}.json"
                (self.root / candidate_name).write_bytes(payload)
                result = self.run_cli(
                    *self.argv(
                        "verify", [(1, checkpoint[0])], candidate=candidate_name
                    )
                )
                self.assert_failure(result, 3, "candidate_mismatch")

    def test_workspace_mismatch_and_wrong_generation_priority(self):
        checkpoint = self.checkpoint(1, workspace="foreign-workspace")
        (self.root / "selection.json").write_bytes(
            _selection_payload(
                [{"generation": 1, "checkpoint_sha256": checkpoint[1], "hold": False}]
            )
        )
        mismatch = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(mismatch, 3, "checkpoint_workspace_mismatch")

        good_selection = _selection_payload(
            [{"generation": 2, "checkpoint_sha256": "0" * 64, "hold": False}]
        )
        (self.root / "selection.json").write_bytes(good_selection)
        set_mismatch = self.run_cli(*self.argv("plan", [(1, checkpoint[0])]))
        self.assert_failure(set_mismatch, 2, "usage_error")

    def test_stdout_pipe_failure_is_output_error_four(self):
        checkpoint = self.checkpoint(1)
        self.write_selection([(1, checkpoint[1], False)])
        result = self.run_cli(
            *self.argv("plan", [(1, checkpoint[0])]), stdout_error=True
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")


if __name__ == "__main__":
    unittest.main()
