"""Pure contract tests for synthetic manifest auditing and rendering."""

from __future__ import annotations

import json
import unittest

import _support

from rla import __version__, _audit, _report


def _manifest(records, manifest_id="sample-a"):
    return {
        "kind": "synthetic_manifest",
        "schema_version": 1,
        "manifest_id": manifest_id,
        "records": records,
    }


def _audit_object(value):
    return _audit.audit_bytes(
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    )


def _raw_manifest(extra=b""):
    return (
        b'{"kind":"synthetic_manifest","schema_version":1,'
        b'"manifest_id":"sample-a","records":[]' + extra + b"}"
    )


def _raw_records(records):
    return (
        b'{"kind":"synthetic_manifest","schema_version":1,'
        b'"manifest_id":"sample-a","records":[' + records + b"]}"
    )


def _finding(code, indices, field):
    return {"code": code, "record_indices": indices, "field": field}


class SampleViewTests(unittest.TestCase):
    def test_sample_summary(self):
        summary = _audit.audit_bytes(_support.manifest_bytes())
        self.assertEqual(summary, _support.SAMPLE_SUMMARY)

    def test_sample_markdown(self):
        payload = _report.render_markdown(_support.SAMPLE_SUMMARY)
        self.assertEqual(payload, _support.SAMPLE_MARKDOWN.encode("utf-8"))

    def test_json_bytes_are_utf8_without_bom_and_lf(self):
        payload = _report.render_json(_support.SAMPLE_SUMMARY)
        self.assertEqual(json.loads(payload), _support.SAMPLE_SUMMARY)
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))

    def test_markdown_bytes_are_utf8_without_bom_and_lf(self):
        payload = _report.render_markdown(_support.SAMPLE_SUMMARY)
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))
        self.assertIn("合成文献核对报告".encode("utf-8"), payload)

    def test_manifest_id_underscores_are_escaped_in_markdown(self):
        summary = _audit_object(
            _manifest([], manifest_id="sample-_literal_")
        )
        markdown = _report.render_markdown(summary).decode("utf-8")
        self.assertIn("- 清单 sample-\\_literal\\_", markdown)
        self.assertNotIn("- 清单 sample-_literal_", markdown)
        json_text = _report.render_json(summary).decode("utf-8")
        self.assertIn('"manifest_id": "sample-_literal_"', json_text)

    def test_error_markdown_uses_fixed_placeholders(self):
        summary = _audit.error_summary("invalid_json", "manifest")
        markdown = _report.render_markdown(summary).decode("utf-8")
        self.assertIn("- 清单 不可用", markdown)
        self.assertIn("- 状态 error（核对错误）", markdown)
        self.assertIn(
            "- 记录 不可用 条，已核对 不可用 条，跳过 不可用 条",
            markdown,
        )
        self.assertIn("| invalid_json | 清单级 | manifest |", markdown)

    def test_complete_markdown_label(self):
        markdown = _report.render_markdown(
            _audit_object(_manifest([]))
        ).decode("utf-8")
        self.assertIn("- 状态 complete（完成核对）", markdown)

    def test_version_metadata(self):
        self.assertEqual(__version__, "0.0.0.dev16")


class StatusTests(unittest.TestCase):
    def test_empty_manifest_is_complete(self):
        summary = _audit_object(_manifest([]))
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"], {"total": 0, "checked": 0, "skipped": 0}
        )
        self.assertEqual(summary["findings"], [])
        markdown = _report.render_markdown(summary).decode("utf-8")
        self.assertIn("未发现核对项（0 项）。", markdown)

    def test_complete_with_findings(self):
        summary = _audit_object(
            _manifest(
                [
                    {
                        "title": "x",
                        "work_id": "a",
                        "attachments": {
                            "pdf": "present",
                            "si": "not_expected",
                        },
                    },
                    {
                        "work_id": "b",
                        "attachments": {"pdf": "missing", "si": "unknown"},
                    },
                ]
            )
        )
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"], {"total": 2, "checked": 2, "skipped": 0}
        )
        self.assertEqual(
            summary["findings"],
            [
                _finding("attachment_missing", [1], "attachments.pdf"),
                _finding("attachment_unknown", [1], "attachments.si"),
                _finding("missing_field", [1], "title"),
            ],
        )

    def test_all_records_invalid_is_error_with_counts(self):
        summary = _audit_object(
            _manifest(
                [
                    [],
                    5,
                    {"title": 3},
                ]
            )
        )
        self.assertEqual(summary["status"], "error")
        self.assertEqual(summary["manifest_id"], "sample-a")
        self.assertEqual(
            summary["counts"], {"total": 3, "checked": 0, "skipped": 3}
        )
        self.assertEqual(
            summary["findings"],
            [
                _finding("invalid_record", [0], "record"),
                _finding("invalid_record", [1], "record"),
                _finding("invalid_record", [2], "title"),
            ],
        )

    def test_mixed_records_are_partial(self):
        summary = _audit.audit_bytes(_support.manifest_bytes())
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(
            summary["counts"], {"total": 4, "checked": 3, "skipped": 1}
        )


class ManifestValidationTests(unittest.TestCase):
    def assert_manifest_error(self, summary, code, field):
        self.assertEqual(summary["kind"], "audit_summary")
        self.assertEqual(summary["schema_version"], 1)
        self.assertIsNone(summary["manifest_id"])
        self.assertEqual(summary["status"], "error")
        self.assertIsNone(summary["counts"])
        self.assertEqual(summary["findings"], [_finding(code, [], field)])

    def test_top_level_array_is_manifest_error(self):
        summary = _audit_object([])
        self.assert_manifest_error(summary, "invalid_manifest", "manifest")

    def test_kind_errors(self):
        cases = [
            {"schema_version": 1, "manifest_id": "sample-a", "records": []},
            {
                "kind": "other",
                "schema_version": 1,
                "manifest_id": "sample-a",
                "records": [],
            },
            {
                "kind": 1,
                "schema_version": 1,
                "manifest_id": "sample-a",
                "records": [],
            },
        ]
        for value in cases:
            with self.subTest(value=value):
                self.assert_manifest_error(
                    _audit_object(value), "invalid_manifest", "kind"
                )

    def test_schema_version_type_errors(self):
        for value in (True, False, 1.0, "1", None, [], {}):
            with self.subTest(value=value):
                manifest = _manifest([])
                manifest["schema_version"] = value
                self.assert_manifest_error(
                    _audit_object(manifest),
                    "invalid_manifest",
                    "schema_version",
                )

    def test_unsupported_versions(self):
        for value in (0, 2, -1, 10**9):
            with self.subTest(value=value):
                manifest = _manifest([])
                manifest["schema_version"] = value
                self.assert_manifest_error(
                    _audit_object(manifest),
                    "unsupported_version",
                    "schema_version",
                )

    def test_manifest_id_errors(self):
        for value in (
            None,
            "",
            "Sample-a",
            "a" * 65,
            "-abc",
            "a b",
            "a.b",
            1,
        ):
            with self.subTest(value=value):
                manifest = _manifest([])
                manifest["manifest_id"] = value
                self.assert_manifest_error(
                    _audit_object(manifest),
                    "invalid_manifest",
                    "manifest_id",
                )

    def test_manifest_id_boundaries(self):
        for value in ("a", "a" * 64, "0", "a_b-9"):
            with self.subTest(value=value):
                summary = _audit_object(_manifest([], manifest_id=value))
                self.assertEqual(summary["status"], "complete")
                self.assertEqual(summary["manifest_id"], value)

    def test_records_type_and_limit(self):
        for value in (None, {}, "x", True):
            with self.subTest(value=value):
                manifest = _manifest([])
                manifest["records"] = value
                self.assert_manifest_error(
                    _audit_object(manifest),
                    "invalid_manifest",
                    "records",
                )

        too_many = _manifest([None] * 10001)
        self.assert_manifest_error(
            _audit_object(too_many), "invalid_manifest", "records"
        )

    def test_manifest_check_order(self):
        no_kind = {
            "schema_version": 2,
            "manifest_id": "Bad",
            "records": {},
        }
        self.assert_manifest_error(
            _audit_object(no_kind), "invalid_manifest", "kind"
        )

        bad_version_and_id = _manifest([], manifest_id="Bad")
        bad_version_and_id["schema_version"] = 2
        self.assert_manifest_error(
            _audit_object(bad_version_and_id),
            "unsupported_version",
            "schema_version",
        )

        bad_id_and_records = _manifest("x", manifest_id="Bad")
        self.assert_manifest_error(
            _audit_object(bad_id_and_records),
            "invalid_manifest",
            "manifest_id",
        )

    def test_manifest_unknown_field_is_a_finding(self):
        manifest = _manifest([])
        manifest["zzz"] = "hidden"
        summary = _audit_object(manifest)
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["findings"],
            [_finding("unknown_field", [], "manifest")],
        )
        self.assertNotIn("zzz", json.dumps(summary))
        self.assertNotIn("hidden", json.dumps(summary))


class TextValidityTests(unittest.TestCase):
    def assert_invalid_json(self, data):
        summary = _audit.audit_bytes(data)
        self.assertIsNone(summary["manifest_id"])
        self.assertIsNone(summary["counts"])
        self.assertEqual(summary["status"], "error")
        self.assertEqual(
            summary["findings"], [_finding("invalid_json", [], "manifest")]
        )

    def test_bom_is_rejected(self):
        self.assert_invalid_json(b"\xef\xbb\xbf" + _raw_manifest())

    def test_invalid_utf8_is_rejected(self):
        self.assert_invalid_json(_raw_manifest(b',"x":"\xff"'))

    def test_duplicate_decoded_keys_are_rejected(self):
        cases = [
            _raw_manifest(b',"records":[]'),
            _raw_manifest(b',"x":{"a":1,"a":2}'),
            _raw_manifest(b',"pad":1,"\\u0070ad":2'),
        ]
        for data in cases:
            with self.subTest(data=data):
                self.assert_invalid_json(data)

    def test_non_finite_constants_are_rejected(self):
        for token in (b"NaN", b"Infinity", b"-Infinity"):
            with self.subTest(token=token):
                self.assert_invalid_json(_raw_manifest(b',"x":' + token))

    def test_unpaired_surrogates_are_rejected_everywhere(self):
        cases = [
            _raw_records(b'{"title":"\\ud800"}'),
            _raw_manifest(b',"x":"\\ud800"'),
            _raw_manifest(b',"x":{"deep":["\\udfff"]}'),
            _raw_manifest(b',"\\ud800":1'),
        ]
        for data in cases:
            with self.subTest(data=data):
                self.assert_invalid_json(data)

    def test_valid_unicode_and_escapes_are_accepted(self):
        cases = [
            _raw_manifest(b',"x":"\\ud83d\\ude00"'),
            _raw_manifest(b',"x":"\\u0001"'),
            _raw_manifest(b',"x":"\\u4f60\\u597d"'),
            _raw_manifest(b',"x":"line\\nfeed"'),
            _support.manifest_bytes(
                _manifest(
                    [
                        {
                            "title": "合成 \U0001f600",
                            "work_id": "a",
                            "attachments": {
                                "pdf": "present",
                                "si": "not_expected",
                            },
                        }
                    ]
                )
            ),
        ]
        for data in cases:
            with self.subTest(data=data):
                self.assertEqual(
                    _audit.audit_bytes(data)["status"], "complete"
                )

    def test_unescaped_control_character_is_rejected(self):
        self.assert_invalid_json(_raw_manifest(b',"x":"\x01"'))


class RecordValidationTests(unittest.TestCase):
    def test_title_missing_forms(self):
        records = [
            {
                "work_id": "a",
                "attachments": {"pdf": "present", "si": "not_expected"},
            },
            {
                "title": None,
                "work_id": "b",
                "attachments": {"pdf": "present", "si": "not_expected"},
            },
            {
                "title": "",
                "work_id": "c",
                "attachments": {"pdf": "present", "si": "not_expected"},
            },
            {
                "title": " \t\r\n",
                "work_id": "d",
                "attachments": {"pdf": "present", "si": "not_expected"},
            },
            {
                "title": "\u00a0",
                "work_id": "e",
                "attachments": {"pdf": "present", "si": "not_expected"},
            },
        ]
        summary = _audit_object(_manifest(records))
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(
            summary["counts"], {"total": 5, "checked": 5, "skipped": 0}
        )
        self.assertEqual(
            summary["findings"],
            [
                _finding("missing_field", [0], "title"),
                _finding("missing_field", [1], "title"),
                _finding("missing_field", [2], "title"),
                _finding("missing_field", [3], "title"),
            ],
        )

    def test_invalid_title_type_skips_record(self):
        summary = _audit_object(
            _manifest(
                [
                    {
                        "title": 3,
                        "work_id": "a",
                        "attachments": {"pdf": "present", "si": "not_expected"},
                    }
                ]
            )
        )
        self.assertEqual(summary["status"], "error")
        self.assertEqual(
            summary["findings"],
            [_finding("invalid_record", [0], "title")],
        )

    def test_work_id_unknown_and_invalid(self):
        good_attachments = {"pdf": "present", "si": "not_expected"}
        records = [
            {"title": "x", "attachments": good_attachments},
            {"title": "x", "work_id": None, "attachments": good_attachments},
            {"title": "x", "work_id": 3, "attachments": good_attachments},
            {"title": "x", "work_id": "", "attachments": good_attachments},
            {"title": "x", "work_id": "Bad", "attachments": good_attachments},
            {
                "title": "x",
                "work_id": "a" * 65,
                "attachments": good_attachments,
            },
            {"title": "x", "work_id": "-a", "attachments": good_attachments},
            {
                "title": "x",
                "work_id": "a" * 64,
                "attachments": good_attachments,
            },
            {
                "title": "x",
                "work_id": "w_1-2",
                "attachments": good_attachments,
            },
        ]
        summary = _audit_object(_manifest(records))
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(
            summary["counts"], {"total": 9, "checked": 4, "skipped": 5}
        )
        self.assertEqual(
            summary["findings"],
            [
                _finding("identity_unknown", [0], "work_id"),
                _finding("identity_unknown", [1], "work_id"),
                _finding("invalid_record", [2], "work_id"),
                _finding("invalid_record", [3], "work_id"),
                _finding("invalid_record", [4], "work_id"),
                _finding("invalid_record", [5], "work_id"),
                _finding("invalid_record", [6], "work_id"),
            ],
        )

    def test_attachment_statuses(self):
        records = [
            {
                "title": "x",
                "work_id": "a",
            },
            {
                "title": "x",
                "work_id": "b",
                "attachments": None,
            },
            {
                "title": "x",
                "work_id": "c",
                "attachments": {
                    "pdf": "missing",
                    "si": "not_expected",
                },
            },
            {
                "title": "x",
                "work_id": "d",
                "attachments": {"pdf": "unknown", "si": None},
            },
            {
                "title": "x",
                "work_id": "e",
                "attachments": {"pdf": "present", "si": "present"},
            },
            {
                "title": "x",
                "work_id": "f",
                "attachments": {"pdf": "bad"},
            },
            {
                "title": "x",
                "work_id": "g",
                "attachments": [],
            },
            {
                "title": "x",
                "work_id": "h",
                "attachments": {"pdf": 3, "si": []},
            },
            {
                "title": "x",
                "work_id": "i",
                "attachments": {
                    "pdf": "present",
                    "si": "not_expected",
                    "extra": 1,
                },
            },
        ]
        summary = _audit_object(_manifest(records))
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(
            summary["counts"], {"total": 9, "checked": 6, "skipped": 3}
        )
        self.assertEqual(
            summary["findings"],
            [
                _finding("attachment_unknown", [0], "attachments.pdf"),
                _finding("attachment_unknown", [0], "attachments.si"),
                _finding("attachment_unknown", [1], "attachments.pdf"),
                _finding("attachment_unknown", [1], "attachments.si"),
                _finding("attachment_missing", [2], "attachments.pdf"),
                _finding("attachment_unknown", [3], "attachments.pdf"),
                _finding("attachment_unknown", [3], "attachments.si"),
                _finding("invalid_record", [5], "attachments.pdf"),
                _finding("invalid_record", [6], "attachments"),
                _finding("invalid_record", [7], "attachments.pdf"),
                _finding("invalid_record", [7], "attachments.si"),
                _finding("unknown_field", [8], "attachments"),
            ],
        )

    def test_invalid_record_reports_each_invalid_position(self):
        summary = _audit_object(
            _manifest(
                [
                    {
                        "title": 3,
                        "work_id": "BAD",
                        "attachments": [],
                    }
                ]
            )
        )
        self.assertEqual(summary["status"], "error")
        self.assertEqual(
            summary["findings"],
            [
                _finding("invalid_record", [0], "attachments"),
                _finding("invalid_record", [0], "title"),
                _finding("invalid_record", [0], "work_id"),
            ],
        )

    def test_skipped_record_only_has_invalid_record(self):
        summary = _audit_object(
            _manifest(
                [
                    {
                        "title": 3,
                        "work_id": None,
                        "attachments": None,
                        "extra": 1,
                    }
                ]
            )
        )
        self.assertEqual(
            summary["findings"],
            [_finding("invalid_record", [0], "title")],
        )

    def test_unknown_record_fields_are_merged(self):
        summary = _audit_object(
            _manifest(
                [
                    {
                        "title": "x",
                        "work_id": "a",
                        "attachments": {
                            "pdf": "present",
                            "si": "not_expected",
                        },
                        "one": 1,
                        "two": 2,
                    }
                ]
            )
        )
        self.assertEqual(
            summary["findings"],
            [_finding("unknown_field", [0], "record")],
        )

    def test_duplicate_group_excludes_skipped_and_unknown_ids(self):
        good_attachments = {"pdf": "present", "si": "not_expected"}
        records = [
            {"title": "x", "work_id": "same", "attachments": good_attachments},
            {"title": "x", "work_id": "same", "attachments": good_attachments},
            {"title": "x", "work_id": "same", "attachments": good_attachments},
            {"title": "x", "work_id": "other", "attachments": good_attachments},
            {
                "title": 3,
                "work_id": "same",
                "attachments": good_attachments,
            },
            {"title": "x", "attachments": good_attachments},
        ]
        summary = _audit_object(_manifest(records))
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(
            summary["counts"], {"total": 6, "checked": 5, "skipped": 1}
        )
        self.assertEqual(
            summary["findings"],
            [
                _finding("duplicate_identity", [0, 1, 2], "work_id"),
                _finding("invalid_record", [4], "title"),
                _finding("identity_unknown", [5], "work_id"),
            ],
        )

    def test_findings_are_sorted_and_deduplicated(self):
        manifest = _manifest(
            [
                {
                    "title": "x",
                    "work_id": "a",
                    "attachments": {"pdf": "present", "si": "not_expected"},
                },
                [],
            ]
        )
        manifest["extra"] = 1
        summary = _audit_object(manifest)
        expected = [
            _finding("unknown_field", [], "manifest"),
            _finding("invalid_record", [1], "record"),
        ]
        self.assertEqual(summary["findings"], expected)
        keys = [
            (item["record_indices"], item["code"], item["field"])
            for item in summary["findings"]
        ]
        self.assertEqual(keys, sorted(keys))


class OutputContentTests(unittest.TestCase):
    def test_summary_excludes_raw_titles_ids_unknown_fields_and_paths(self):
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
                    "nested": {
                        "url": "http://example.invalid/x",
                        "markdown": "[link](x)",
                    },
                }
            ]
        )
        manifest["manifest-extra"] = "SECRET-MANIFEST-VALUE"
        summary = _audit_object(manifest)
        serialized = json.dumps(summary, ensure_ascii=False)
        markdown = _report.render_markdown(summary).decode("utf-8")
        for rendered in (serialized, markdown):
            for hidden in (
                "SECRET-TITLE-XYZ",
                "secret-work-id",
                "C:\\private\\paper.pdf",
                "http://example.invalid/x",
                "[link](x)",
                "annotation",
                "nested",
                "manifest-extra",
                "SECRET-MANIFEST-VALUE",
            ):
                self.assertNotIn(hidden, rendered)

    def test_error_summary_excludes_exception_text_and_paths(self):
        data = b'{"kind":"synthetic_manifest","metadata":"C:\\\\private","x":'
        summary = _audit.audit_bytes(data)
        serialized = json.dumps(summary)
        self.assertNotIn("C:", serialized)
        self.assertNotIn("line", serialized.lower())
        self.assertNotIn("expecting", serialized.lower())
        self.assertEqual(
            summary["findings"], [_finding("invalid_json", [], "manifest")]
        )


if __name__ == "__main__":
    unittest.main()
