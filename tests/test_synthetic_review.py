"""Synthetic-only tests for the internal review composition.

Every case builds fixed synthetic bytes in its own temporary directory. No
test reads user data, runs a manual independent write rehearsal, or touches
Git. The handoff case uses the existing ``_write`` entry points unchanged;
other gateway failure modes remain covered by ``test_write.py`` rather than
being reimplemented here.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401 - selects the source tree when RLA_TEST_USE_SRC=1

from rla import _audit, _csl_intake, _files, _write
from rla import _synthetic_review as review

BASE_TIME = datetime.datetime(2026, 11, 21, 12, 0, 0, tzinfo=datetime.timezone.utc)

EXPORT_RECORDS = [
    {
        "id": 42,
        "title": "合成预览：记录一",
        "URL": "https://example.invalid/items/one?view=full",
        "note": "合成笔记 C:\\Synthetic\\decoy.pdf 不得读取",
        "attachments": [{"path": "decoy.pdf"}],
    },
    {
        "id": 43,
        "title": "合成预览：记录二",
        "note": "合成笔记：同字节不合并记录",
    },
]
EXPORT_BYTES = json.dumps(EXPORT_RECORDS, ensure_ascii=False, indent=2).encode(
    "utf-8"
)
SHARED_SAMPLE = b"synthetic-shared-sample-v1\n"
SECOND_SAMPLE = b"synthetic-second-sample-v1\n"
DECOY_SAMPLE = b"DECOY-MUST-NOT-BE-READ\n"

R1_TEXT = '{"kind":"synthetic_note","version":"r1","value":1}\n'
R1_BYTES = R1_TEXT.encode("utf-8")
NOTE_BYTES = "合成手写笔记：不得改动。\n".encode("utf-8")
CONTROL_BYTES = b"synthetic-protected-attachment-v1\n"


def at(seconds: int) -> datetime.datetime:
    return BASE_TIME + datetime.timedelta(seconds=seconds)


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(prefix="rla-review-test-")
        self.base = Path(self._temp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.write("export.json", EXPORT_BYTES)
        self.write("sample-shared.bin", SHARED_SAMPLE)
        self.write("sample-second.bin", SECOND_SAMPLE)
        self.write("decoy.pdf", DECOY_SAMPLE)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    def write(self, name, payload):
        path = self.root / name
        path.write_bytes(payload)
        return path

    def declare(self, record_index, role, name):
        return review.AttachmentDeclaration(
            record_index=record_index, role=role, name=name
        )

    def fingerprints(self):
        result = {}
        for item in sorted(self.root.iterdir()):
            if item.is_dir():
                result[item.name] = (
                    "dir",
                    sorted(child.name for child in item.iterdir()),
                )
            else:
                result[item.name] = (
                    item.stat().st_size,
                    sha256(item.read_bytes()),
                )
        return result

    @contextlib.contextmanager
    def record_reads(self, seen):
        real = _files.read_input

        def recording(name):
            seen.append((name, os.getcwd()))
            return real(name)

        with mock.patch.object(_files, "read_input", side_effect=recording):
            yield


class ReviewTests(ReviewCase):
    def test_declared_samples_keep_independent_records_and_preview(self):
        before = self.fingerprints()
        seen = []
        declarations = [
            self.declare(0, "pdf", "sample-shared.bin"),
            self.declare(1, "si", "sample-shared.bin"),
            self.declare(1, "pdf", "sample-second.bin"),
        ]
        with self.record_reads(seen):
            result = review.review_export(
                str(self.root), "export.json", declarations
            )

        self.assertEqual(os.getcwd(), self._old_cwd)
        self.assertEqual(self.fingerprints(), before)

        self.assertTrue(result.root)
        self.assertEqual(result.export_name, "export.json")
        self.assertEqual(result.export_bytes, len(EXPORT_BYTES))
        self.assertEqual(result.export_sha256, sha256(EXPORT_BYTES))
        self.assertEqual(result.record_count, 2)

        records = _csl_intake.parse_export(EXPORT_BYTES)
        self.assertEqual(
            result.markdown,
            _csl_intake.render_report(EXPORT_BYTES, records),
        )
        preview = result.markdown.decode("utf-8")
        self.assertIn(f"sha256={result.export_sha256}", preview)
        self.assertNotIn(sha256(DECOY_SAMPLE), preview)
        self.assertNotIn("decoy.pdf", preview)
        self.assertNotIn("不得读取", preview)
        self.assertNotIn(str(self.root), preview)

        self.assertEqual(
            result.attachments,
            (
                review.AttachmentObservation(
                    0,
                    "pdf",
                    "sample-shared.bin",
                    "readable",
                    len(SHARED_SAMPLE),
                    sha256(SHARED_SAMPLE),
                ),
                review.AttachmentObservation(
                    1,
                    "si",
                    "sample-shared.bin",
                    "readable",
                    len(SHARED_SAMPLE),
                    sha256(SHARED_SAMPLE),
                ),
                review.AttachmentObservation(
                    1,
                    "pdf",
                    "sample-second.bin",
                    "readable",
                    len(SECOND_SAMPLE),
                    sha256(SECOND_SAMPLE),
                ),
            ),
        )
        self.assertEqual(
            result.attachments[0].sha256, result.attachments[1].sha256
        )
        self.assertNotEqual(
            result.attachments[0].record_index,
            result.attachments[1].record_index,
        )

        self.assertEqual(
            [name for name, _cwd in seen],
            [
                "export.json",
                "sample-shared.bin",
                "sample-shared.bin",
                "sample-second.bin",
            ],
        )
        self.assertNotIn("decoy.pdf", [name for name, _cwd in seen])
        for _name, cwd in seen:
            self.assertEqual(
                os.path.normcase(cwd), os.path.normcase(result.root)
            )

    def test_unreadable_samples_keep_their_declaration_without_evidence(self):
        self.write("oversized.bin", b"x" * (_files.MAX_INPUT_BYTES + 1))
        (self.root / "sample-dir").mkdir()
        before = self.fingerprints()
        declarations = [
            self.declare(0, "pdf", "missing.bin"),
            self.declare(0, "si", "oversized.bin"),
            self.declare(1, "pdf", "sample-dir"),
            self.declare(1, "si", "sample-shared.bin"),
        ]

        result = review.review_export(
            str(self.root), "export.json", declarations
        )

        self.assertEqual(os.getcwd(), self._old_cwd)
        self.assertEqual(self.fingerprints(), before)
        self.assertEqual(result.attachments[0].status, "unreadable")
        self.assertEqual(result.attachments[1].status, "unreadable")
        self.assertEqual(result.attachments[2].status, "unreadable")
        for observation, name in zip(
            result.attachments,
            ("missing.bin", "oversized.bin", "sample-dir"),
        ):
            with self.subTest(name=name):
                self.assertEqual(observation.name, name)
                self.assertIsNone(observation.bytes)
                self.assertIsNone(observation.sha256)
        self.assertEqual(
            [item.record_index for item in result.attachments[:3]],
            [0, 0, 1],
        )
        self.assertEqual(
            [item.role for item in result.attachments[:3]],
            ["pdf", "si", "pdf"],
        )
        self.assertEqual(result.attachments[3].status, "readable")
        self.assertEqual(
            result.attachments[3].sha256, sha256(SHARED_SAMPLE)
        )
        self.assertEqual(result.export_sha256, sha256(EXPORT_BYTES))


class DeclarationTests(ReviewCase):
    def test_declaration_structure_and_names_are_checked_before_any_read(self):
        cases = [
            ("not-a-sequence", None, "invalid_declaration"),
            ("bare-string", "sample-shared.bin", "invalid_declaration"),
            ("foreign-object", [object()], "invalid_declaration"),
            (
                "negative-index",
                [self.declare(-1, "pdf", "sample-shared.bin")],
                "invalid_declaration",
            ),
            (
                "boolean-index",
                [self.declare(True, "pdf", "sample-shared.bin")],
                "invalid_declaration",
            ),
            (
                "unknown-role",
                [self.declare(0, "attachment", "sample-shared.bin")],
                "invalid_declaration",
            ),
            (
                "path-in-name",
                [self.declare(0, "pdf", "..\\outside.bin")],
                "invalid_declaration",
            ),
            (
                "reserved-name",
                [self.declare(0, "pdf", "NUL")],
                "invalid_declaration",
            ),
            (
                "non-text-name",
                [self.declare(0, "pdf", None)],
                "invalid_declaration",
            ),
            (
                "self-export",
                [self.declare(0, "pdf", "export.json")],
                "name_conflict",
            ),
            (
                "case-variant-export",
                [self.declare(0, "pdf", "EXPORT.JSON")],
                "name_conflict",
            ),
        ]
        for label, declarations, code in cases:
            with self.subTest(label=label):
                with mock.patch.object(
                    _files,
                    "read_input",
                    side_effect=AssertionError("read before validation"),
                ):
                    with self.assertRaises(
                        review.SyntheticReviewError
                    ) as raised:
                        review.review_export(
                            str(self.root), "export.json", declarations
                        )
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(os.getcwd(), self._old_cwd)

    def test_declared_index_is_checked_before_reading_samples(self):
        seen = []
        declarations = [
            self.declare(0, "pdf", "sample-shared.bin"),
            self.declare(2, "si", "sample-second.bin"),
        ]
        with self.record_reads(seen):
            with self.assertRaises(review.SyntheticReviewError) as raised:
                review.review_export(
                    str(self.root), "export.json", declarations
                )
        self.assertEqual(raised.exception.code, "invalid_declaration")
        self.assertEqual([name for name, _cwd in seen], ["export.json"])
        self.assertEqual(os.getcwd(), self._old_cwd)

    def test_attachment_alias_of_the_export_is_rejected_before_reading_bytes(self):
        # A hard link created after the export read is a low-cost stand-in for
        # an NTFS 8.3 alias: a different directory entry for the same file.
        alias = self.root / "export-alias.bin"
        seen = []
        real = _files.read_input

        def read_then_link(name):
            seen.append(name)
            payload = real(name)
            if name == "export.json" and not os.path.lexists(alias):
                os.link(self.root / "export.json", alias)
            return payload

        try:
            with mock.patch.object(
                _files, "read_input", side_effect=read_then_link
            ):
                with self.assertRaises(
                    review.SyntheticReviewError
                ) as raised:
                    review.review_export(
                        str(self.root),
                        "export.json",
                        [self.declare(0, "pdf", "export-alias.bin")],
                    )
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")

        self.assertEqual(raised.exception.code, "name_conflict")
        self.assertEqual(seen, ["export.json"])
        self.assertEqual(os.getcwd(), self._old_cwd)
        self.assertEqual(alias.read_bytes(), EXPORT_BYTES)

    def test_declared_index_on_empty_export_is_invalid(self):
        self.write("empty.json", b"[]")
        seen = []
        with self.record_reads(seen):
            with self.assertRaises(review.SyntheticReviewError) as raised:
                review.review_export(
                    str(self.root),
                    "empty.json",
                    [self.declare(0, "pdf", "sample-shared.bin")],
                )
        self.assertEqual(raised.exception.code, "invalid_declaration")
        self.assertEqual([name for name, _cwd in seen], ["empty.json"])
        self.assertEqual(os.getcwd(), self._old_cwd)

    def test_invalid_export_name_is_rejected_without_reading(self):
        for name in ("", ".", "..", "sub\\export.json", "export.json:stream", "NUL"):
            with self.subTest(name=name):
                with mock.patch.object(
                    _files,
                    "read_input",
                    side_effect=AssertionError("read before validation"),
                ):
                    with self.assertRaises(
                        review.SyntheticReviewError
                    ) as raised:
                        review.review_export(str(self.root), name, [])
                self.assertEqual(
                    raised.exception.code, "invalid_export_name"
                )
                self.assertEqual(os.getcwd(), self._old_cwd)

    def test_invalid_root_is_rejected_without_changing_directory(self):
        roots = ("relative", r"\\server\share", r"C:relative")
        for root in roots:
            with self.subTest(root=root):
                with mock.patch.object(
                    _files,
                    "read_input",
                    side_effect=AssertionError("read before validation"),
                ):
                    with self.assertRaises(
                        review.SyntheticReviewError
                    ) as raised:
                        review.review_export(root, "export.json", [])
                self.assertEqual(raised.exception.code, "invalid_root")
                self.assertEqual(os.getcwd(), self._old_cwd)

        missing = str(self.base / "missing-root")
        with self.assertRaises(review.SyntheticReviewError) as raised:
            review.review_export(missing, "export.json", [])
        self.assertEqual(raised.exception.code, "invalid_root")
        self.assertEqual(os.getcwd(), self._old_cwd)


class ExportFailureTests(ReviewCase):
    def test_export_read_failures_use_a_stable_code_and_restore_directory(self):
        self.write("oversized.json", b"x" * (_files.MAX_INPUT_BYTES + 1))
        for name in ("missing.json", "oversized.json"):
            with self.subTest(name=name):
                with self.assertRaises(
                    review.SyntheticReviewError
                ) as raised:
                    review.review_export(str(self.root), name, [])
                self.assertEqual(
                    raised.exception.code, "export_unreadable"
                )
                self.assertEqual(os.getcwd(), self._old_cwd)

    def test_hardlinked_export_is_unreadable(self):
        source = self.write("export-source.json", EXPORT_BYTES)
        linked = self.root / "export-linked.json"
        try:
            os.link(source, linked)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        with self.assertRaises(review.SyntheticReviewError) as raised:
            review.review_export(str(self.root), "export-linked.json", [])
        self.assertEqual(raised.exception.code, "export_unreadable")
        self.assertEqual(linked.read_bytes(), EXPORT_BYTES)
        self.assertEqual(os.getcwd(), self._old_cwd)

    def test_existing_csl_diagnostics_propagate_and_restore_directory(self):
        cases = [
            ("bad-json.json", b"{not json", _audit._InvalidJson),
            ("top-object.json", b'{"id": 1}', _csl_intake._InvalidExport),
            (
                "too-many.json",
                b"[" + b",".join([b"{}"] * 1001) + b"]",
                _csl_intake._TooManyRecords,
            ),
        ]
        for name, payload, expected in cases:
            with self.subTest(name=name):
                self.write(name, payload)
                seen = []
                with self.record_reads(seen):
                    with self.assertRaises(expected):
                        review.review_export(
                            str(self.root),
                            name,
                            [self.declare(0, "pdf", "sample-shared.bin")],
                        )
                self.assertEqual([item[0] for item in seen], [name])
                self.assertEqual(os.getcwd(), self._old_cwd)
                self.assertEqual((self.root / name).read_bytes(), payload)


class SampleBoundaryTests(ReviewCase):
    def test_exact_one_mib_sample_is_readable(self):
        payload = b"x" * _files.MAX_INPUT_BYTES
        self.write("exact.bin", payload)
        result = review.review_export(
            str(self.root),
            "export.json",
            [self.declare(0, "pdf", "exact.bin")],
        )
        observation = result.attachments[0]
        self.assertEqual(observation.status, "readable")
        self.assertEqual(observation.bytes, _files.MAX_INPUT_BYTES)
        self.assertEqual(observation.sha256, sha256(payload))

    def test_hardlinked_sample_is_unreadable(self):
        source = self.write("link-source.bin", SECOND_SAMPLE)
        linked = self.root / "linked.bin"
        try:
            os.link(source, linked)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        result = review.review_export(
            str(self.root),
            "export.json",
            [self.declare(0, "pdf", "linked.bin")],
        )
        observation = result.attachments[0]
        self.assertEqual(observation.status, "unreadable")
        self.assertIsNone(observation.bytes)
        self.assertIsNone(observation.sha256)
        self.assertEqual(linked.read_bytes(), SECOND_SAMPLE)

    def test_symlinked_sample_is_unreadable_if_supported(self):
        target = self.root / "sample-shared.bin"
        link = self.root / "linked.bin"
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        result = review.review_export(
            str(self.root),
            "export.json",
            [self.declare(0, "pdf", "linked.bin")],
        )
        observation = result.attachments[0]
        self.assertEqual(observation.status, "unreadable")
        self.assertIsNone(observation.sha256)
        self.assertTrue(link.is_symlink())


class WriteHandoffTests(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._review_temp = tempfile.TemporaryDirectory(
            prefix="rla-review-source-"
        )
        self._write_temp = tempfile.TemporaryDirectory(
            prefix="rla-review-write-"
        )
        self.review_root = Path(self._review_temp.name) / "root"
        self.review_root.mkdir()
        (self.review_root / "export.json").write_bytes(EXPORT_BYTES)
        (self.review_root / "sample-shared.bin").write_bytes(SHARED_SAMPLE)
        (self.review_root / "sample-second.bin").write_bytes(SECOND_SAMPLE)
        (self.review_root / "decoy.pdf").write_bytes(DECOY_SAMPLE)
        self.write_root = Path(self._write_temp.name)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._review_temp.cleanup()
        self._write_temp.cleanup()

    def test_preview_snapshot_round_trips_through_the_existing_gateway(self):
        self.assertNotEqual(
            os.path.normcase(str(self.review_root)),
            os.path.normcase(str(self.write_root)),
        )
        result = review.review_export(
            str(self.review_root),
            "export.json",
            [
                self.declare(0, "pdf", "sample-shared.bin"),
                self.declare(1, "si", "sample-shared.bin"),
            ],
        )
        snapshot = {
            "kind": "synthetic_generated_note",
            "schema_version": 1,
            "source": {
                "name": result.export_name,
                "bytes": result.export_bytes,
                "sha256": result.export_sha256,
            },
            "attachments": [
                dataclasses.asdict(item) for item in result.attachments
            ],
            "markdown": result.markdown.decode("utf-8"),
        }
        r2_bytes = (
            json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2)
            + "\n"
        ).encode("utf-8")
        self.assertGreater(len(r2_bytes), 0)
        self.assertLessEqual(len(r2_bytes), _write.MAX_CONTENT_BYTES)

        _write.initialize_root(
            str(self.write_root),
            r1_content=R1_BYTES,
            note_content=NOTE_BYTES,
            attachment_content=CONTROL_BYTES,
        )
        frozen = _write.freeze_plan(
            str(self.write_root), r2_bytes, owner="synthetic-fixture"
        )
        approval = _write.approve(
            str(self.write_root),
            approver="synthetic-fixture-approver",
            expected_plan_sha256=frozen["plan_sha256"],
            expires_at=at(600),
            now=at(0),
        )
        self.assertEqual(approval["plan_sha256"], frozen["plan_sha256"])
        _write.acquire_lease(
            str(self.write_root),
            holder="fixture-runner",
            generation=1,
            ttl_seconds=600,
            now=at(0),
        )
        prepared = _write.prepare_backup(str(self.write_root), now=at(0))
        self.assertEqual(prepared["status"], "prepared", prepared)
        committed = _write.commit(
            str(self.write_root),
            holder="fixture-runner",
            generation=1,
            now=at(0),
        )
        self.assertEqual(committed["status"], "success", committed)
        self.assertEqual(committed["target_sha256"], sha256(r2_bytes))
        reconciled = _write.reconcile(str(self.write_root))
        self.assertEqual(reconciled["status"], "success")
        self.assertTrue(reconciled["checks"])

        target = self.write_root / _write.TARGET_DIR / _write.R2_NAME
        stored_bytes = target.read_bytes()
        self.assertEqual(stored_bytes, r2_bytes)
        stored = json.loads(stored_bytes.decode("utf-8"))
        self.assertEqual(stored, snapshot)
        self.assertEqual(
            stored["markdown"], result.markdown.decode("utf-8")
        )
        self.assertEqual(
            stored["markdown"],
            _csl_intake.render_report(
                EXPORT_BYTES, _csl_intake.parse_export(EXPORT_BYTES)
            ).decode("utf-8"),
        )
        self.assertEqual(stored["source"]["sha256"], result.export_sha256)
        self.assertEqual(stored["source"]["sha256"], sha256(EXPORT_BYTES))
        self.assertEqual(
            [item["record_index"] for item in stored["attachments"]],
            [0, 1],
        )
        self.assertEqual(
            stored["attachments"][0]["sha256"],
            stored["attachments"][1]["sha256"],
        )

        for name, payload in (
            (_write.R1_NAME, R1_BYTES),
            (_write.NOTE_NAME, NOTE_BYTES),
            (_write.ATTACHMENT_NAME, CONTROL_BYTES),
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    (self.write_root / _write.TARGET_DIR / name).read_bytes(),
                    payload,
                )
                self.assertEqual(
                    (self.write_root / _write.BACKUP_DIR / name).read_bytes(),
                    payload,
                )
                self.assertEqual(
                    (self.write_root / _write.RESTORE_DIR / name).read_bytes(),
                    payload,
                )
        self.assertEqual(os.getcwd(), self._old_cwd)

    def declare(self, record_index, role, name):
        return review.AttachmentDeclaration(
            record_index=record_index, role=role, name=name
        )


if __name__ == "__main__":
    unittest.main()
