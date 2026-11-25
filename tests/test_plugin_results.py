"""Synthetic-only tests for the PDF2zh and Jasminum result CLIs.

Every test uses a temporary directory and synthetic bytes. No test reads a
real PDF, Zotero library, note, attachment, or Vault; no test contacts a
network service, the read-only reference tree, the Git index, or the remote.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import _support

from rla import _csl_intake
from rla import _plugin_results as plugin

ORIGINAL_PDF = b"%PDF-1.7\nsynthetic original\n"
MONO_PDF = b"%PDF-1.7\nsynthetic mono translation\n"
DUAL_PDF = b"%PDF-1.7\nsynthetic dual translation\n"
SERVER_ID = "AbCdEf123456"
OTHER_SERVER_ID = "AbCdEf123457"
ITEM_KEY = "ABCD2345"
OTHER_ITEM_KEY = "ZZZZ2345"
OUTSIDE_ROOT = "Z:\\rla-plugin-result-do-not-open"


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def snapshot(
    version=10,
    *,
    item_key=ITEM_KEY,
    server_id=SERVER_ID,
    library_id=1,
    library_type="user",
    item_type="journalArticle",
    title="Synthetic article",
    doi="10.1000/rla.example",
    publication="Journal of Synthetic Results",
    date="2020-05-02",
    creators=None,
    language="en",
    parent=None,
    deleted=None,
):
    data = {
        "key": item_key,
        "version": version,
        "itemType": item_type,
        "title": title,
        "DOI": doi,
        "publicationTitle": publication,
        "date": date,
        "creators": creators
        if creators is not None
        else [
            {
                "creatorType": "author",
                "firstName": "Jane",
                "lastName": "Doe",
            },
            {"creatorType": "author", "name": "Example Institute"},
            {
                "creatorType": "editor",
                "firstName": "Ed",
                "lastName": "Itor",
            },
        ],
        "language": language,
    }
    if parent is not None:
        data["parentItem"] = parent
    if deleted is not None:
        data["deleted"] = deleted
    return {
        "schema": plugin.SNAPSHOT_SCHEMA,
        "server_id": server_id,
        "item": {
            "key": item_key,
            "version": version,
            "library": {"type": library_type, "id": library_id},
            "data": data,
        },
    }


def reply_document(file_list, file_paths, *, status="success"):
    return {
        "status": status,
        "fileList": file_list,
        "filePaths": file_paths,
        "outputDir": OUTSIDE_ROOT,
    }


class PluginResultCase(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-plugin-result-"
        )
        self.root = Path(self._temp.name)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def write_json(self, name, value):
        return self.write(
            name,
            json.dumps(value, ensure_ascii=False).encode("utf-8"),
        )

    def tree_snapshot(self):
        result = {}
        for path in sorted(self.root.iterdir()):
            if path.is_file():
                info = path.stat()
                result[path.name] = (
                    info.st_size,
                    info.st_mtime_ns,
                    sha256(path.read_bytes()),
                )
        return result

    def run_tool(self, *args):
        return _support.run_cli("plugin-result", *args)

    def pdf_args(self, *extra, **kwargs):
        values = [
            "pdf2zh",
            "--root",
            str(self.root),
            "--original",
            kwargs.get("original", "paper.pdf"),
        ]
        values.extend(extra)
        if kwargs.get("mono", True):
            values.extend(["--mono", kwargs.get("mono_name", "mono.pdf")])
        if kwargs.get("dual", True):
            values.extend(["--dual", kwargs.get("dual_name", "dual.pdf")])
        if kwargs.get("reply") is not None:
            values.extend(["--reply", kwargs["reply"]])
        return values

    def jasminum_args(self, view="report"):
        values = [
            "jasminum",
            "--root",
            str(self.root),
            "--before",
            "before.json",
            "--after",
            "after.json",
            "--item",
            ITEM_KEY,
        ]
        if view != "report":
            values.extend(["--view", view])
        return values

    def assert_failure(self, result, code, *, exit_code=3):
        self.assertEqual(result.returncode, exit_code, result.stderr)
        self.assertEqual(result.stderr, f"{code}\n".encode("utf-8"))
        self.assertEqual(result.stdout, b"")

    def prepare_pdfs(self, *, mono=True, dual=True):
        self.write("paper.pdf", ORIGINAL_PDF)
        if mono:
            self.write("mono.pdf", MONO_PDF)
        if dual:
            self.write("dual.pdf", DUAL_PDF)

    def prepare_pdf_reply(self, *, mono=True, dual=True):
        names = []
        if dual:
            names.append("dual.pdf")
        if mono:
            names.append("mono.pdf")
        reply = reply_document(
            names,
            [f"{OUTSIDE_ROOT}\\{name}" for name in names],
        )
        self.write_json("reply.json", reply)

    # -- PDF2zh ----------------------------------------------------------

    def test_pdf2zh_success_with_reply_is_read_only(self):
        self.prepare_pdfs()
        self.prepare_pdf_reply()
        before = self.tree_snapshot()
        # The output order is fixed by role, not by argument order.
        args = [
            "pdf2zh",
            "--root",
            str(self.root),
            "--original",
            "paper.pdf",
            "--dual",
            "dual.pdf",
            "--mono",
            "mono.pdf",
            "--reply",
            "reply.json",
        ]

        first = self.run_tool(*args)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stderr, b"")
        second = self.run_tool(*args)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(self.tree_snapshot(), before)

        document = json.loads(first.stdout)
        self.assertEqual(document["schema"], plugin.PDF2ZH_SCHEMA)
        self.assertEqual(document["tool"], "pdf2zh")
        self.assertEqual(document["status"], "complete")
        self.assertEqual(document["original"]["name"], "paper.pdf")
        self.assertEqual(document["original"]["bytes"], len(ORIGINAL_PDF))
        self.assertEqual(
            document["original"]["sha256"], sha256(ORIGINAL_PDF)
        )
        self.assertEqual(
            [item["role"] for item in document["translations"]],
            ["mono", "dual"],
        )
        self.assertEqual(
            [item["name"] for item in document["translations"]],
            ["mono.pdf", "dual.pdf"],
        )
        self.assertEqual(
            [item["sha256"] for item in document["translations"]],
            [sha256(MONO_PDF), sha256(DUAL_PDF)],
        )
        self.assertEqual(document["reply"]["name"], "reply.json")
        self.assertEqual(document["reply"]["status"], "success")
        self.assertEqual(document["reply"]["file_count"], 2)
        self.assertEqual(
            document["reply"]["sha256"],
            sha256((self.root / "reply.json").read_bytes()),
        )
        self.assertEqual(
            document["manifest_match"], "all_selected_names_present"
        )
        self.assertEqual(
            document["claims"],
            {
                "relation": "caller_declared",
                "page_segment_alignment": "unverified",
                "translation_quality": "unverified",
                "p3_review": "not_performed",
            },
        )
        self.assertEqual(
            document["verification"],
            {
                "pdf_body_parsed": False,
                "reply_paths_opened": False,
                "selected_files_only": True,
            },
        )
        self.assertNotIn(OUTSIDE_ROOT.encode("utf-8"), first.stdout)
        self.assertNotIn(str(self.root).encode("utf-8"), first.stdout)

    def test_pdf2zh_without_reply_lists_selected_evidence(self):
        self.prepare_pdfs(dual=False)
        result = self.run_tool(
            *self.pdf_args(reply=None, dual=False)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        document = json.loads(result.stdout)
        self.assertIsNone(document["reply"])
        self.assertEqual(document["manifest_match"], "not_applicable")
        self.assertEqual(
            [item["role"] for item in document["translations"]], ["mono"]
        )

    def test_pdf2zh_reply_failures_are_fixed(self):
        cases = [
            (
                {"status": "error", "message": "synthetic failure"},
                "reply_status_error",
            ),
            ({"status": "accepted", "taskId": "task-1"}, "reply_status_accepted"),
            (
                reply_document(
                    ["mono.pdf"],
                    [f"{OUTSIDE_ROOT}\\mono.pdf"],
                ),
                "reply_selection_missing",
            ),
            (
                reply_document(
                    ["dir\\mono.pdf", "dual.pdf"],
                    [
                        f"{OUTSIDE_ROOT}\\mono.pdf",
                        f"{OUTSIDE_ROOT}\\dual.pdf",
                    ],
                ),
                "reply_invalid",
            ),
            (
                reply_document(
                    ["mono.pdf", "dual.pdf"],
                    [
                        f"{OUTSIDE_ROOT}\\other.pdf",
                        f"{OUTSIDE_ROOT}\\dual.pdf",
                    ],
                ),
                "reply_invalid",
            ),
            (
                {
                    "status": "success",
                    "fileList": "mono.pdf",
                    "filePaths": [f"{OUTSIDE_ROOT}\\mono.pdf"],
                    "outputDir": OUTSIDE_ROOT,
                },
                "reply_invalid",
            ),
        ]
        self.prepare_pdfs()
        for reply, code in cases:
            with self.subTest(code=code):
                self.write_json("reply.json", reply)
                result = self.run_tool(
                    *self.pdf_args(reply="reply.json")
                )
                self.assert_failure(result, code)

        self.write("reply.json", b"{not json")
        result = self.run_tool(*self.pdf_args(reply="reply.json"))
        self.assert_failure(result, "reply_invalid_json")

    def test_pdf2zh_input_and_usage_failures(self):
        self.prepare_pdfs()
        self.write("paper.pdf", b"not a pdf")
        result = self.run_tool(*self.pdf_args(dual=False))
        self.assert_failure(result, "original_not_pdf")

        self.write("paper.pdf", ORIGINAL_PDF)
        self.write("mono.pdf", b"not a pdf")
        result = self.run_tool(*self.pdf_args(dual=False))
        self.assert_failure(result, "translation_not_pdf")

        result = self.run_tool(
            "pdf2zh",
            "--root",
            str(self.root),
            "--original",
            "paper.pdf",
        )
        self.assert_failure(result, "usage_error", exit_code=2)

        result = self.run_tool(
            *self.pdf_args(mono_name="same.pdf", dual_name="same.pdf")
        )
        self.assert_failure(result, "usage_error", exit_code=2)

    # -- Jasminum --------------------------------------------------------

    def prepare_jasminum(self, after=None):
        self.write_json("before.json", snapshot())
        self.write_json("after.json", after or snapshot(version=11))
        return self.tree_snapshot()

    def test_jasminum_report_is_deterministic_and_read_only(self):
        before = self.prepare_jasminum(
            snapshot(version=11, title="Updated synthetic article")
        )
        first = self.run_tool(*self.jasminum_args())
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stderr, b"")
        second = self.run_tool(*self.jasminum_args())
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(self.tree_snapshot(), before)

        document = json.loads(first.stdout)
        self.assertEqual(document["schema"], plugin.JASMINUM_SCHEMA)
        self.assertEqual(document["tool"], "jasminum")
        self.assertEqual(document["status"], "complete")
        self.assertEqual(document["item"]["key"], ITEM_KEY)
        self.assertEqual(document["item"]["server_id"], SERVER_ID)
        self.assertEqual(
            document["item"]["library"], {"type": "user", "id": 1}
        )
        self.assertEqual(document["item"]["before_version"], 10)
        self.assertEqual(document["item"]["after_version"], 11)
        self.assertFalse(document["item"]["same_version"])
        self.assertEqual(
            document["inputs"]["before"]["sha256"],
            sha256((self.root / "before.json").read_bytes()),
        )
        self.assertEqual(
            document["inputs"]["after"]["sha256"],
            sha256((self.root / "after.json").read_bytes()),
        )
        self.assertEqual(
            [entry["field"] for entry in document["fields"]],
            list(plugin.AUDITED_FIELDS),
        )
        self.assertEqual(document["changed_fields"], ["title"])
        title = next(
            entry for entry in document["fields"]
            if entry["field"] == "title"
        )
        self.assertEqual(title["before"], "Synthetic article")
        self.assertEqual(title["after"], "Updated synthetic article")
        self.assertTrue(title["changed"])
        projection = document["projection"]
        self.assertEqual(projection["csl_type"], "article-journal")
        self.assertEqual(
            projection["authors"],
            [
                {"family": "Doe", "given": "Jane"},
                {"literal": "Example Institute"},
            ],
        )
        self.assertEqual(
            projection["other_creator_roles"],
            [
                {
                    "creatorType": "editor",
                    "firstName": "Ed",
                    "lastName": "Itor",
                }
            ],
        )
        self.assertEqual(
            projection["date"],
            {
                "raw": "2020-05-02",
                "precision": "day",
                "projected": True,
                "date_parts": [2020, 5, 2],
            },
        )
        self.assertEqual(document["attribution"], "unverified")
        self.assertEqual(document["live_instance"], "not_contacted")
        self.assertNotIn(str(self.root).encode("utf-8"), first.stdout)

    def test_jasminum_csl_view_is_direct_intake_input(self):
        self.prepare_jasminum(
            snapshot(version=11, title="Updated synthetic article")
        )
        result = self.run_tool(*self.jasminum_args(view="csl"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        value = json.loads(result.stdout)
        self.assertEqual(len(value), 1)
        record = value[0]
        self.assertEqual(record["id"], ITEM_KEY)
        self.assertEqual(record["type"], "article-journal")
        self.assertEqual(record["title"], "Updated synthetic article")
        self.assertEqual(record["DOI"], "10.1000/rla.example")
        self.assertEqual(
            record["container-title"], "Journal of Synthetic Results"
        )
        self.assertEqual(record["language"], "en")
        self.assertEqual(
            record["author"],
            [
                {"family": "Doe", "given": "Jane"},
                {"literal": "Example Institute"},
            ],
        )
        self.assertEqual(
            record["issued"], {"date-parts": [[2020, 5, 2]]}
        )
        self.assertEqual(
            _csl_intake.parse_export(result.stdout), [record]
        )

    def test_jasminum_same_version_unchanged_is_accepted(self):
        before = self.prepare_jasminum(snapshot(version=10))
        result = self.run_tool(*self.jasminum_args())
        self.assertEqual(result.returncode, 0, result.stderr)
        document = json.loads(result.stdout)
        self.assertTrue(document["item"]["same_version"])
        self.assertEqual(document["changed_fields"], [])
        self.assertEqual(self.tree_snapshot(), before)

    def test_jasminum_identity_and_version_failures_are_fixed(self):
        self.write_json("before.json", snapshot())
        cases = [
            (
                snapshot(version=11, item_key=OTHER_ITEM_KEY),
                "snapshot_item_mismatch",
            ),
            (
                snapshot(version=11, library_type="group"),
                "snapshot_not_personal_library",
            ),
            (
                snapshot(version=11, library_id=2),
                "snapshot_library_mismatch",
            ),
            (snapshot(version=9), "snapshot_version_regressed"),
            (
                snapshot(version=10, title="Changed at same version"),
                "snapshot_version_conflict",
            ),
            (
                snapshot(version=11, server_id=OTHER_SERVER_ID),
                "snapshot_instance_mismatch",
            ),
            (
                snapshot(version=11, item_type="attachment"),
                "snapshot_not_regular_item",
            ),
            (
                snapshot(version=11, parent="PARENT23"),
                "snapshot_not_regular_item",
            ),
            (snapshot(version=11, deleted=True), "snapshot_deleted"),
        ]
        for after, code in cases:
            with self.subTest(code=code):
                self.write_json("after.json", after)
                result = self.run_tool(*self.jasminum_args())
                self.assert_failure(result, code)

        bad_schema = snapshot(version=11)
        bad_schema["schema"] = "other-schema"
        self.write_json("after.json", bad_schema)
        self.assert_failure(
            self.run_tool(*self.jasminum_args()), "snapshot_schema"
        )

        self.write("after.json", b"{not json")
        self.assert_failure(
            self.run_tool(*self.jasminum_args()),
            "snapshot_invalid_json",
        )

        self.write_json("after.json", snapshot(version=11))
        result = self.run_tool(
            "jasminum",
            "--root",
            str(self.root),
            "--before",
            "before.json",
            "--after",
            "after.json",
            "--item",
            "bad",
        )
        self.assert_failure(result, "usage_error", exit_code=2)

    def test_jasminum_rejects_nonfinite_snapshot_in_both_views(self):
        self.prepare_jasminum()
        after = snapshot(version=11, title="__NONFINITE__")
        payload = json.dumps(after, ensure_ascii=False).replace(
            '"__NONFINITE__"', "1e999"
        )
        self.write("after.json", payload.encode("utf-8"))
        for view in ("report", "csl"):
            with self.subTest(view=view):
                result = self.run_tool(
                    *self.jasminum_args(view=view)
                )
                self.assert_failure(result, "snapshot_invalid")

    def test_jasminum_unsupported_date_is_reported_not_projected(self):
        after = snapshot(version=11, date="Spring 2020")
        self.prepare_jasminum(after)
        report = self.run_tool(*self.jasminum_args())
        self.assertEqual(report.returncode, 0, report.stderr)
        document = json.loads(report.stdout)
        date = next(
            entry for entry in document["fields"]
            if entry["field"] == "date"
        )
        self.assertEqual(date["after"], "Spring 2020")
        self.assertEqual(
            document["projection"]["date"],
            {
                "raw": "Spring 2020",
                "precision": "unsupported",
                "projected": False,
                "date_parts": None,
            },
        )
        csl = self.run_tool(*self.jasminum_args(view="csl"))
        self.assertEqual(csl.returncode, 0, csl.stderr)
        self.assertNotIn("issued", json.loads(csl.stdout)[0])


class ProjectionTests(unittest.TestCase):
    def test_date_projection_preserves_precision(self):
        cases = {
            "2020": ("year", [2020]),
            "2020-05": ("month", [2020, 5]),
            "2020-05-02": ("day", [2020, 5, 2]),
        }
        for raw, (precision, parts) in cases.items():
            with self.subTest(raw=raw):
                result = plugin.project_date(raw)
                self.assertEqual(result["precision"], precision)
                self.assertEqual(result["date_parts"], parts)
                self.assertTrue(result["projected"])

    def test_date_projection_rejects_invalid_or_non_iso_values(self):
        for raw in (
            "2020-13",
            "2020-02-30",
            "2020-5-2",
            "Spring 2020",
            " 2020-05-02",
            "",
        ):
            with self.subTest(raw=raw):
                result = plugin.project_date(raw)
                self.assertFalse(result["projected"])
                self.assertIsNone(result["date_parts"])
        self.assertEqual(
            plugin.project_date(None)["precision"], "missing"
        )
        self.assertEqual(
            plugin.project_date(2020)["precision"], "unsupported"
        )

    def test_creator_projection_preserves_order_and_institutions(self):
        record, projection = plugin.project_csl(
            {
                "itemType": "journalArticle",
                "title": "Synthetic",
                "creators": [
                    {"creatorType": "author", "name": "Institute Beta"},
                    {
                        "creatorType": "author",
                        "firstName": "Jane",
                        "lastName": "Doe",
                    },
                    {
                        "creatorType": "translator",
                        "firstName": "Trans",
                        "lastName": "Lator",
                    },
                ],
            },
            ITEM_KEY,
        )
        self.assertEqual(
            record["author"],
            [
                {"literal": "Institute Beta"},
                {"family": "Doe", "given": "Jane"},
            ],
        )
        self.assertEqual(
            projection["other_creator_roles"],
            [
                {
                    "creatorType": "translator",
                    "firstName": "Trans",
                    "lastName": "Lator",
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
