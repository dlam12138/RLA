"""Synthetic-only tests for the offline paper-text plan/submit/verify CLI.

Every test uses temporary directories and synthetic bytes. No test reads a
real PDF, library, note, attachment, or Vault, and no test touches the
network, the read-only reference tree, the Git index, or the remote.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _cli, _paper_text as pt
from rla import _paper_text_cli as pt_cli

PDF_BYTES = b"%PDF-1.7\nsynthetic paper bytes\n"
PAGE_ONE = "Abstract: synthetic alpha and beta."
PAGE_TWO = "Body page two with a note."
EMOJI_PAGE = "A\U0001F600B"
TRANSLATION_META = {
    "target_language": "zh-CN",
    "producer": "human",
    "version": "v1",
    "glossary_sha256": "a" * 64,
}


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def pages_document(pages, *, source=PDF_BYTES, parser=None):
    return {
        "schema": pt.PAGES_SCHEMA,
        "source_sha256": sha256(source),
        "source_bytes": len(source),
        "parser": parser
        or {"name": "synthetic-offline", "version": "1.0"},
        "pages": pages,
    }


def request_document(**overrides):
    value = {
        "schema": pt.REQUEST_SCHEMA,
        "scope": "excerpt",
        "page_count": 2,
        "spans": [{"page": 1, "start": 0, "end": 8}],
        "limits": {
            "max_source_chars": 10_000,
            "max_translation_chars": 10_000,
            "timeout_ms": 60_000,
        },
        "translation": None,
    }
    value.update(overrides)
    return value


def translation_document(plan_sha256, segments, metadata=None):
    value = {
        "schema": pt.TRANSLATION_SCHEMA,
        "plan_sha256": plan_sha256,
        "segments": segments,
    }
    if metadata is not None:
        value["translation"] = metadata
    return value


def tree_snapshot(root) -> dict[str, tuple]:
    result: dict[str, tuple] = {}
    for path in sorted(Path(root).iterdir()):
        if path.is_file():
            info = path.stat()
            result[path.name] = (
                info.st_size,
                info.st_mtime_ns,
                sha256(path.read_bytes()),
            )
    return result


class ContractTests(unittest.TestCase):
    def test_auto_layout_page_document_keeps_existing_p3_contract(self):
        document = pages_document(
            [
                {"page": 1, "status": "truncated", "text": "validated prefix"},
                {"page": 2, "status": "failed", "reason": "no_text_layer"},
            ],
            parser={
                "name": "rla-p3-pdf-ocr-auto-v1-p1-2",
                "version": "pdfium-fixed;ocr=off",
            },
        )
        parsed = pt.parse_pages(document, 2)
        self.assertEqual(parsed["parser"]["name"], "rla-p3-pdf-ocr-auto-v1-p1-2")
        self.assertEqual(parsed["counts"], {"ok": 0, "blank": 0, "truncated": 1, "failed": 1})
        self.assertEqual(parsed["pages"][2]["reason"], "no_text_layer")

    def test_pages_rejects_non_string_status(self):
        for bad_status in ([], {}, 1, True, None):
            with self.subTest(status=bad_status):
                document = pages_document(
                    [{"page": 1, "status": bad_status}]
                )
                with self.assertRaises(pt.ContractError) as caught:
                    pt.parse_pages(document, 1)
                self.assertEqual(caught.exception.code, "invalid_pages")

    def test_pages_rejects_duplicate_and_out_of_range(self):
        duplicate = pages_document(
            [
                {"page": 1, "status": "blank"},
                {"page": 1, "status": "blank"},
            ]
        )
        with self.assertRaises(pt.ContractError) as caught:
            pt.parse_pages(duplicate, 2)
        self.assertEqual(caught.exception.code, "invalid_pages")

        outside = pages_document([{"page": 3, "status": "blank"}])
        with self.assertRaises(pt.ContractError) as caught:
            pt.parse_pages(outside, 2)
        self.assertEqual(caught.exception.code, "invalid_pages")

    def test_pages_rejects_unknown_failure_reason(self):
        document = pages_document(
            [{"page": 1, "status": "failed", "reason": "made_up"}]
        )
        with self.assertRaises(pt.ContractError) as caught:
            pt.parse_pages(document, 1)
        self.assertEqual(caught.exception.code, "invalid_pages")

    def test_request_rejects_overlap_and_bool_page_count(self):
        overlap = request_document(
            spans=[
                {"page": 1, "start": 0, "end": 4},
                {"page": 1, "start": 3, "end": 6},
            ]
        )
        with self.assertRaises(pt.ContractError) as caught:
            pt.parse_request(overlap)
        self.assertEqual(caught.exception.code, "invalid_request")

        boolean = request_document(page_count=True)
        with self.assertRaises(pt.ContractError) as caught:
            pt.parse_request(boolean)
        self.assertEqual(caught.exception.code, "invalid_request")

    def test_request_fulltext_requires_empty_spans(self):
        document = request_document(scope="fulltext")
        with self.assertRaises(pt.ContractError) as caught:
            pt.parse_request(document)
        self.assertEqual(caught.exception.code, "invalid_request")

    def test_segment_range_uses_unicode_code_points(self):
        pages = pages_document(
            [{"page": 1, "status": "ok", "text": EMOJI_PAGE}]
        )
        request = request_document(
            page_count=1,
            spans=[{"page": 1, "start": 1, "end": 2}],
        )
        plan, digest = pt.build_plan(
            pdf_name="paper.pdf",
            pdf_sha256=sha256(PDF_BYTES),
            pdf_bytes=len(PDF_BYTES),
            pages_name="pages.json",
            pages_file_bytes=1,
            pages_sha256="0" * 64,
            pages_value=pages,
            request_name="request.json",
            request_file_bytes=1,
            request_sha256="0" * 64,
            request_value=request,
            output_name="artifact.json",
            root_sha256="1" * 64,
        )
        segment = plan["segments"][0]
        self.assertEqual(segment["source_text"], "\U0001F600")
        self.assertEqual(segment["source_chars"], 1)
        self.assertEqual(
            segment["source_sha256"],
            sha256("\U0001F600".encode("utf-8")),
        )
        self.assertEqual(digest, sha256(pt.canonical_bytes(plan)))

    def test_json_renderer_is_deterministic(self):
        value = {"b": "中文", "a": [1, None]}
        payload = pt.json_bytes(value)
        self.assertEqual(payload, pt.json_bytes(value))
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))
        self.assertLess(payload.index(b'"a"'), payload.index(b'"b"'))


class PaperTextCase(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(prefix="rla-paper-text-")
        self.root = Path(self._temp.name)
        self.write("paper.pdf", PDF_BYTES)
        self.pages = pages_document(
            [
                {"page": 1, "status": "ok", "text": PAGE_ONE},
                {"page": 2, "status": "ok", "text": PAGE_TWO},
            ]
        )
        self.request = request_document()
        self.write_json("pages.json", self.pages)
        self.write_json("request.json", self.request)

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    # -- helpers ---------------------------------------------------------

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def write_json(self, name, value):
        return self.write(
            name,
            json.dumps(value, ensure_ascii=False).encode("utf-8"),
        )

    def args(
        self,
        command,
        *,
        output="artifact.json",
        approve=None,
        translation=None,
        pdf="paper.pdf",
        pages="pages.json",
        request="request.json",
        root=None,
    ):
        values = [
            "paper-text",
            command,
            "--root",
            str(self.root if root is None else root),
            "--pdf",
            pdf,
            "--pages",
            pages,
            "--request",
            request,
            "--output",
            output,
        ]
        if approve is not None:
            values.extend(["--approve", approve])
        if translation is not None:
            values.extend(["--translation", translation])
        return values

    def run_pt(self, command, **kwargs):
        return _support.run_cli(*self.args(command, **kwargs))

    def main_args(self, command, **kwargs):
        return self.args(command, **kwargs)[1:]

    def plan(self, **kwargs):
        result = self.run_pt("plan", **kwargs)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertEqual(result.stderr, b"")
        return result, json.loads(result.stdout)

    def submit(self, plan_sha256, **kwargs):
        return self.run_pt("submit", approve=plan_sha256, **kwargs)

    def assert_no_root_path(self, value):
        root_text = str(self.root)
        if isinstance(value, str):
            self.assertNotIn(root_text, value)
        elif isinstance(value, dict):
            for item in value.values():
                self.assert_no_root_path(item)
        elif isinstance(value, list):
            for item in value:
                self.assert_no_root_path(item)

    # -- plan ------------------------------------------------------------

    def test_plan_is_deterministic_and_read_only(self):
        before = tree_snapshot(self.root)
        first, document = self.plan()
        second, _ = self.plan()

        self.assertEqual(first.returncode, 0)
        self.assertEqual(first.stdout, second.stdout)
        self.assertFalse((self.root / "artifact.json").exists())
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(document["schema"], pt.PLAN_SCHEMA)
        self.assertEqual(document["plan_sha256"], sha256(
            pt.canonical_bytes(
                {
                    key: value
                    for key, value in document.items()
                    if key != "plan_sha256"
                }
            )
        ))
        self.assertEqual(
            document["coverage"]["extraction_status"], "complete"
        )
        self.assertFalse(document["coverage"]["translation_required"])
        self.assertEqual(
            document["segments"][0]["source_text"], "Abstract"
        )
        self.assertNotIn("synthetic alpha", json.dumps(
            document, ensure_ascii=False
        ))
        self.assert_no_root_path(document)
        self.assertFalse(first.stdout.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", first.stdout)

    def test_plan_binds_root_identity_and_target_name(self):
        _, first = self.plan()
        _, other_name = self.plan(output="other.json")

        with tempfile.TemporaryDirectory(
            prefix="rla-paper-text-other-"
        ) as second_root:
            second = Path(second_root)
            for name in ("paper.pdf", "pages.json", "request.json"):
                (second / name).write_bytes(
                    (self.root / name).read_bytes()
                )
            result = self.run_pt("plan", root=second)
            self.assertEqual(result.returncode, 0, result.stderr)
            from_other_root = json.loads(result.stdout)

        self.assertNotEqual(
            first["plan_sha256"], from_other_root["plan_sha256"]
        )
        self.assertNotEqual(
            first["plan_sha256"], other_name["plan_sha256"]
        )

    def test_plan_fulltext_reports_each_page_state(self):
        self.write_json(
            "request.json",
            request_document(
                scope="fulltext", page_count=5, spans=[]
            ),
        )
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE_ONE},
                    {"page": 2, "status": "blank"},
                    {
                        "page": 3,
                        "status": "truncated",
                        "text": "partial page three",
                    },
                    {
                        "page": 4,
                        "status": "failed",
                        "reason": "parse_error",
                    },
                ]
            ),
        )
        result, document = self.plan()
        self.assertEqual(result.returncode, 1)
        segments = document["segments"]
        self.assertEqual(len(segments), 5)
        self.assertEqual(
            [segment["extraction"] for segment in segments],
            ["ok", "blank", "truncated", "failed", "missing"],
        )
        self.assertEqual(
            document["pages"]["scope"],
            {
                "pages": 5,
                "ok": 1,
                "blank": 1,
                "truncated": 1,
                "failed": 1,
                "missing": 1,
            },
        )
        self.assertEqual(
            document["reasons"],
            ["missing_page", "page_failed", "truncated_page"],
        )
        self.assertFalse(segments[1]["translatable"])
        self.assertEqual(segments[3]["page_reason"], "parse_error")

    def test_plan_blank_or_truncated_span_is_partial(self):
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "blank"},
                    {
                        "page": 2,
                        "status": "truncated",
                        "text": "short prefix",
                    },
                ]
            ),
        )
        result, document = self.plan()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            document["segments"][0]["extraction"], "blank"
        )
        self.assertEqual(
            document["segments"][0]["extraction_reason"], "blank_page"
        )
        self.assertIn("blank_page", document["reasons"])

    def test_plan_with_pending_translation_exits_zero(self):
        self.write_json(
            "request.json",
            request_document(translation=TRANSLATION_META),
        )
        result, document = self.plan()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            document["coverage"]["extraction_status"], "complete"
        )
        self.assertTrue(document["coverage"]["translation_required"])
        self.assertEqual(
            document["request"]["translation"], TRANSLATION_META
        )

    def test_plan_does_not_require_absent_output(self):
        self.write("artifact.json", b"existing bytes\n")
        result, _ = self.plan()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            (self.root / "artifact.json").read_bytes(),
            b"existing bytes\n",
        )

    # -- submit and verify ----------------------------------------------

    def test_submit_creates_and_verify_matches_complete_artifact(self):
        _, document = self.plan()
        result = self.submit(document["plan_sha256"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        outcome = json.loads(result.stdout)
        self.assertEqual(outcome["status"], "created")
        self.assertEqual(outcome["artifact_status"], "complete")

        artifact_bytes = (self.root / "artifact.json").read_bytes()
        artifact = json.loads(artifact_bytes)
        self.assertEqual(artifact["schema"], pt.ARTIFACT_SCHEMA)
        self.assertEqual(
            artifact["plan_sha256"], document["plan_sha256"]
        )
        self.assertEqual(artifact["status"], "complete")
        self.assertEqual(
            artifact["segments"][0]["source_text"], "Abstract"
        )
        self.assertNotIn(b"synthetic alpha", artifact_bytes)
        self.assertNotIn(b"Body page two", artifact_bytes)
        self.assert_no_root_path(artifact)
        self.assertFalse(artifact_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", artifact_bytes)

        before = tree_snapshot(self.root)
        verified = self.run_pt("verify")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            json.loads(verified.stdout)["status"], "matched"
        )
        self.assertEqual(tree_snapshot(self.root), before)

    def test_submit_requires_the_exact_plan_digest(self):
        _, document = self.plan()
        wrong = self.submit("0" * 64)
        self.assertEqual(wrong.returncode, 3)
        self.assertEqual(wrong.stderr, b"approval_mismatch\n")
        self.assertFalse((self.root / "artifact.json").exists())

        malformed = self.submit("ABC")
        self.assertEqual(malformed.returncode, 2)
        self.assertEqual(malformed.stderr, b"usage_error\n")

        missing = self.run_pt("submit")
        self.assertEqual(missing.returncode, 2)
        self.assertFalse((self.root / "artifact.json").exists())

    def test_submit_reuses_identical_bytes_without_rewriting(self):
        _, document = self.plan()
        first = self.submit(document["plan_sha256"])
        self.assertEqual(first.returncode, 0, first.stderr)

        artifact = self.root / "artifact.json"
        old = 1_600_000_000_000_000_000
        os.utime(artifact, ns=(old, old))
        stamp = artifact.stat().st_mtime_ns

        second = self.submit(document["plan_sha256"])
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(
            json.loads(second.stdout)["status"], "reused"
        )
        self.assertEqual(artifact.stat().st_mtime_ns, stamp)

    def test_submit_preserves_different_and_partial_outputs(self):
        _, document = self.plan()
        artifact = self.root / "artifact.json"
        artifact.write_bytes(b"different existing bytes\n")
        result = self.submit(document["plan_sha256"])
        self.assertEqual(result.returncode, 4)
        self.assertEqual(
            result.stderr, b"output_error\noutput_exists\n"
        )
        self.assertEqual(
            artifact.read_bytes(), b"different existing bytes\n"
        )

        self.assertEqual(
            self.submit(document["plan_sha256"]).returncode, 4
        )
        artifact.unlink()
        created = self.submit(document["plan_sha256"])
        self.assertEqual(created.returncode, 0, created.stderr)
        full = artifact.read_bytes()
        artifact.write_bytes(full[:10])
        partial = self.submit(document["plan_sha256"])
        self.assertEqual(partial.returncode, 4)
        self.assertEqual(
            partial.stderr, b"output_error\noutput_exists\n"
        )
        self.assertEqual(artifact.read_bytes(), full[:10])

    def test_submit_readback_detects_a_short_write(self):
        _, document = self.plan()
        chunks: list[str] = []
        captured: list[bytes] = []

        def short_write(name, payload):
            captured.append(payload)
            (self.root / name).write_bytes(payload[:5])

        try:
            with mock.patch.object(
                pt_cli._files, "write_output", side_effect=short_write
            ), mock.patch.object(
                pt_cli,
                "_write_stderr",
                side_effect=chunks.append,
            ), mock.patch.object(
                _cli,
                "_write_stderr",
                side_effect=chunks.append,
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(
            "".join(chunks),
            "output_error\npartial_output_possible\n",
        )
        self.assertEqual(len(captured), 1)
        self.assertEqual(
            (self.root / "artifact.json").read_bytes(),
            captured[0][:5],
        )

    def test_submit_rechecks_source_before_writing(self):
        _, document = self.plan()
        chunks: list[str] = []
        try:
            with mock.patch.object(
                pt_cli,
                "_confirm_inputs_unchanged",
                side_effect=pt_cli._Failure("source_changed"),
            ), mock.patch.object(
                pt_cli,
                "_write_stderr",
                side_effect=chunks.append,
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 3)
        self.assertEqual("".join(chunks), "source_changed\n")
        self.assertFalse((self.root / "artifact.json").exists())

    def test_submit_deadline_after_delivery_blocks_success(self):
        _, document = self.plan()
        chunks: list[str] = []
        written: list[bytes] = []
        expired = {"value": False}
        real_clock = pt_cli._monotonic_ns

        def clock():
            return 10**18 if expired["value"] else real_clock()

        def create_then_expire(name, payload, *, reusable):
            written.append(payload)
            pt_cli._files.write_output(name, payload)
            expired["value"] = True
            return "created"

        try:
            with mock.patch.object(
                pt_cli, "_deliver", side_effect=create_then_expire
            ), mock.patch.object(
                pt_cli, "_monotonic_ns", side_effect=clock
            ), mock.patch.object(
                pt_cli, "_write_stderr", side_effect=chunks.append
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(
            "".join(chunks), "timeout\npartial_output_possible\n"
        )
        artifact_path = self.root / "artifact.json"
        self.assertEqual(len(written), 1)
        self.assertEqual(artifact_path.read_bytes(), written[0])

        verified = self.run_pt("verify")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            json.loads(verified.stdout)["status"], "matched"
        )

    def test_submit_post_write_drift_keeps_the_created_artifact(self):
        _, document = self.plan()
        chunks: list[str] = []
        written: list[bytes] = []
        original_pdf = (self.root / "paper.pdf").read_bytes()

        def create_then_drift(name, payload, *, reusable):
            written.append(payload)
            pt_cli._files.write_output(name, payload)
            (self.root / "paper.pdf").write_bytes(original_pdf + b"x")
            return "created"

        try:
            with mock.patch.object(
                pt_cli, "_deliver", side_effect=create_then_drift
            ), mock.patch.object(
                pt_cli, "_write_stderr", side_effect=chunks.append
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(
            "".join(chunks),
            "source_changed\npartial_output_possible\n",
        )
        artifact_path = self.root / "artifact.json"
        self.assertEqual(len(written), 1)
        self.assertEqual(artifact_path.read_bytes(), written[0])

        self.write("paper.pdf", original_pdf)
        verified = self.run_pt("verify")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            json.loads(verified.stdout)["status"], "matched"
        )

    def test_reused_artifact_post_check_failure_exits_three(self):
        _, document = self.plan()
        created = self.submit(document["plan_sha256"])
        self.assertEqual(created.returncode, 0, created.stderr)
        artifact_path = self.root / "artifact.json"
        artifact_bytes = artifact_path.read_bytes()
        old = 1_600_000_000_000_000_000
        os.utime(artifact_path, ns=(old, old))
        stamp = artifact_path.stat().st_mtime_ns
        pages_bytes = (self.root / "pages.json").read_bytes()
        statuses: list[str] = []
        real_deliver = pt_cli._deliver

        def reuse_then_drift(name, payload, *, reusable):
            status = real_deliver(name, payload, reusable=reusable)
            statuses.append(status)
            (self.root / "pages.json").write_bytes(pages_bytes + b"\n")
            return status

        chunks: list[str] = []
        try:
            with mock.patch.object(
                pt_cli, "_deliver", side_effect=reuse_then_drift
            ), mock.patch.object(
                pt_cli, "_write_stderr", side_effect=chunks.append
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(statuses, ["reused"])
        self.assertEqual(code, 3)
        self.assertEqual("".join(chunks), "input_changed\n")
        self.assertEqual(artifact_path.read_bytes(), artifact_bytes)
        self.assertEqual(artifact_path.stat().st_mtime_ns, stamp)

        self.write("pages.json", pages_bytes)
        verified = self.run_pt("verify")
        self.assertEqual(verified.returncode, 0, verified.stderr)

    def test_stdout_failure_after_create_keeps_partial_hint(self):
        _, document = self.plan()
        chunks: list[str] = []
        written: list[bytes] = []

        def capture_create(name, payload, *, reusable):
            written.append(payload)
            pt_cli._files.write_output(name, payload)
            return "created"

        try:
            with mock.patch.object(
                pt_cli, "_deliver", side_effect=capture_create
            ), mock.patch.object(
                pt_cli,
                "_write_stdout",
                side_effect=OSError("synthetic stdout failure"),
            ), mock.patch.object(
                pt_cli, "_write_stderr", side_effect=chunks.append
            ), mock.patch.object(
                _cli, "_write_stderr", side_effect=chunks.append
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 4)
        self.assertEqual(
            "".join(chunks),
            "output_error\npartial_output_possible\n",
        )
        artifact_path = self.root / "artifact.json"
        self.assertEqual(len(written), 1)
        self.assertEqual(artifact_path.read_bytes(), written[0])

        verified = self.run_pt("verify")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(
            json.loads(verified.stdout)["status"], "matched"
        )

    def test_reused_artifact_post_deadline_exits_three(self):
        _, document = self.plan()
        self.assertEqual(
            self.submit(document["plan_sha256"]).returncode, 0
        )
        artifact_path = self.root / "artifact.json"
        artifact_bytes = artifact_path.read_bytes()
        expired = {"value": False}
        real_clock = pt_cli._monotonic_ns
        real_deliver = pt_cli._deliver
        statuses: list[str] = []

        def clock():
            return 10**18 if expired["value"] else real_clock()

        def reuse_then_expire(name, payload, *, reusable):
            status = real_deliver(name, payload, reusable=reusable)
            statuses.append(status)
            expired["value"] = True
            return status

        chunks: list[str] = []
        try:
            with mock.patch.object(
                pt_cli, "_deliver", side_effect=reuse_then_expire
            ), mock.patch.object(
                pt_cli, "_monotonic_ns", side_effect=clock
            ), mock.patch.object(
                pt_cli, "_write_stderr", side_effect=chunks.append
            ):
                code = pt_cli.main(
                    self.main_args(
                        "submit", approve=document["plan_sha256"]
                    )
                )
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(statuses, ["reused"])
        self.assertEqual(code, 3)
        self.assertEqual("".join(chunks), "timeout\n")
        self.assertEqual(artifact_path.read_bytes(), artifact_bytes)

    def test_confirm_inputs_rejects_a_changed_source_pages_or_return(self):
        translation = translation_document(
            "0" * 64, [], metadata=TRANSLATION_META
        )
        self.write_json(
            "request.json",
            request_document(translation=TRANSLATION_META),
        )
        self.write_json("translation.json", translation)
        result, document = self.plan()
        self.assertEqual(result.returncode, 0, result.stderr)

        os.chdir(self.root)
        try:
            self._assert_confirm_ok(document, "translation.json")

            original_pdf = (self.root / "paper.pdf").read_bytes()
            self.write("paper.pdf", original_pdf + b"x")
            self._assert_confirm_fails(
                document, "translation.json", "source_changed"
            )
            self.write("paper.pdf", original_pdf)

            original_pages = (self.root / "pages.json").read_bytes()
            self.write("pages.json", original_pages + b"\n")
            self._assert_confirm_fails(
                document, "translation.json", "input_changed"
            )
            self.write("pages.json", original_pages)

            original_return = (self.root / "translation.json").read_bytes()
            self.write_json(
                "translation.json",
                translation_document(
                    document["plan_sha256"],
                    [],
                    metadata=TRANSLATION_META,
                ),
            )
            self._assert_confirm_fails(
                document,
                "translation.json",
                "return_changed",
                original_return,
            )
        finally:
            os.chdir(self._old_cwd)

    def _assert_confirm_ok(self, document, translation_name):
        pt_cli._confirm_inputs_unchanged(
            document,
            pdf_name="paper.pdf",
            pdf_sha256=document["inputs"]["pdf"]["sha256"],
            pdf_bytes=document["inputs"]["pdf"]["bytes"],
            pages_name="pages.json",
            request_name="request.json",
            translation_name=translation_name,
            translation_bytes=(
                self.root / translation_name
            ).read_bytes(),
            deadline_ns=pt_cli._monotonic_ns() + 60_000_000_000,
        )

    def _assert_confirm_fails(
        self, document, translation_name, code, translation_bytes=None
    ):
        if translation_bytes is None:
            translation_bytes = (
                self.root / translation_name
            ).read_bytes()
        with self.assertRaises(pt_cli._Failure) as caught:
            pt_cli._confirm_inputs_unchanged(
                document,
                pdf_name="paper.pdf",
                pdf_sha256=document["inputs"]["pdf"]["sha256"],
                pdf_bytes=document["inputs"]["pdf"]["bytes"],
                pages_name="pages.json",
                request_name="request.json",
                translation_name=translation_name,
                translation_bytes=translation_bytes,
                deadline_ns=pt_cli._monotonic_ns() + 60_000_000_000,
            )
        self.assertEqual(caught.exception.code, code)

    def test_verify_detects_truncation_tamper_and_missing(self):
        _, document = self.plan()
        self.assertEqual(
            self.submit(document["plan_sha256"]).returncode, 0
        )
        artifact = self.root / "artifact.json"
        full = artifact.read_bytes()

        artifact.write_bytes(full[:-1])
        truncated = self.run_pt("verify")
        self.assertEqual(truncated.returncode, 3)
        self.assertEqual(truncated.stderr, b"artifact_mismatch\n")

        tampered = bytearray(full)
        tampered[len(tampered) // 2] ^= 0x01
        artifact.write_bytes(bytes(tampered))
        changed = self.run_pt("verify")
        self.assertEqual(changed.returncode, 3)
        self.assertEqual(changed.stderr, b"artifact_mismatch\n")

        artifact.unlink()
        missing = self.run_pt("verify")
        self.assertEqual(missing.returncode, 3)
        self.assertEqual(
            missing.stderr, b"artifact_unreadable\n"
        )

    def test_partial_artifact_exits_one_and_verifies(self):
        self.write_json(
            "request.json",
            request_document(
                scope="fulltext", page_count=2, spans=[]
            ),
        )
        self.write_json(
            "pages.json",
            pages_document(
                [{"page": 1, "status": "ok", "text": PAGE_ONE}]
            ),
        )
        plan_result, document = self.plan()
        self.assertEqual(plan_result.returncode, 1)

        created = self.submit(document["plan_sha256"])
        self.assertEqual(created.returncode, 1, created.stderr)
        self.assertEqual(
            json.loads(created.stdout)["artifact_status"], "partial"
        )
        artifact_path = self.root / "artifact.json"
        partial_bytes = artifact_path.read_bytes()
        artifact = json.loads(partial_bytes)
        self.assertEqual(artifact["status"], "partial")
        self.assertEqual(
            artifact["coverage"]["extraction"]["missing"], 1
        )

        old = 1_600_000_000_000_000_000
        os.utime(artifact_path, ns=(old, old))
        stamp = artifact_path.stat().st_mtime_ns
        repeated = self.submit(document["plan_sha256"])
        self.assertEqual(repeated.returncode, 4)
        self.assertEqual(
            repeated.stderr, b"output_error\noutput_exists\n"
        )
        self.assertEqual(artifact_path.read_bytes(), partial_bytes)
        self.assertEqual(artifact_path.stat().st_mtime_ns, stamp)

        verified = self.run_pt("verify")
        self.assertEqual(verified.returncode, 1, verified.stderr)
        outcome = json.loads(verified.stdout)
        self.assertEqual(outcome["status"], "matched")
        self.assertEqual(outcome["artifact_status"], "partial")

    # -- translation return ---------------------------------------------

    def _translation_plan(self):
        self.write_json(
            "request.json",
            request_document(translation=TRANSLATION_META),
        )
        result, document = self.plan()
        self.assertEqual(result.returncode, 0, result.stderr)
        return document

    def test_translation_roundtrip_is_complete(self):
        document = self._translation_plan()
        segment = document["segments"][0]
        translation = translation_document(
            document["plan_sha256"],
            [
                {
                    "id": segment["id"],
                    "source_sha256": segment["source_sha256"],
                    "text": "摘要",
                }
            ],
            metadata=TRANSLATION_META,
        )
        self.write_json("translation.json", translation)

        created = self.submit(
            document["plan_sha256"], translation="translation.json"
        )
        self.assertEqual(created.returncode, 0, created.stderr)
        artifact_bytes = (self.root / "artifact.json").read_bytes()
        artifact = json.loads(artifact_bytes)
        self.assertEqual(artifact["status"], "complete")
        self.assertEqual(
            artifact["coverage"]["translation_status"], "complete"
        )
        self.assertEqual(
            artifact["segments"][0]["translation_text"], "摘要"
        )
        self.assertEqual(
            artifact["segments"][0]["source_text"], "Abstract"
        )
        self.assertEqual(
            artifact["translation_return"]["sha256"],
            sha256((self.root / "translation.json").read_bytes()),
        )
        self.assert_no_root_path(artifact)

        verified = self.run_pt(
            "verify", translation="translation.json"
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)

        without_return = self.run_pt("verify")
        self.assertEqual(without_return.returncode, 3)
        self.assertEqual(
            without_return.stderr, b"artifact_mismatch\n"
        )

    def test_missing_translation_segment_stays_partial(self):
        document = self._translation_plan()
        self.write_json(
            "translation.json",
            translation_document(
                document["plan_sha256"], [], metadata=TRANSLATION_META
            ),
        )
        created = self.submit(
            document["plan_sha256"], translation="translation.json"
        )
        self.assertEqual(created.returncode, 1, created.stderr)
        artifact = json.loads(
            (self.root / "artifact.json").read_bytes()
        )
        self.assertEqual(artifact["status"], "partial")
        self.assertEqual(
            artifact["coverage"]["translation_status"], "partial"
        )
        self.assertEqual(
            artifact["coverage"]["segments_translation_missing"], 1
        )
        self.assertIn("translation_missing", artifact["reasons"])

        verified = self.run_pt(
            "verify", translation="translation.json"
        )
        self.assertEqual(verified.returncode, 1, verified.stderr)

    def test_translation_bindings_are_enforced(self):
        document = self._translation_plan()
        segment = document["segments"][0]
        good = {
            "id": segment["id"],
            "source_sha256": segment["source_sha256"],
            "text": "摘要",
        }
        cases = {
            "extra": (
                translation_document(
                    document["plan_sha256"],
                    [good, {**good, "id": "p9999-full"}],
                    metadata=TRANSLATION_META,
                ),
                b"translation_mismatch\n",
            ),
            "duplicate": (
                translation_document(
                    document["plan_sha256"],
                    [good, good],
                    metadata=TRANSLATION_META,
                ),
                b"translation_mismatch\n",
            ),
            "wrong_source": (
                translation_document(
                    document["plan_sha256"],
                    [{**good, "source_sha256": "b" * 64}],
                    metadata=TRANSLATION_META,
                ),
                b"translation_mismatch\n",
            ),
            "wrong_plan": (
                translation_document(
                    "c" * 64, [good], metadata=TRANSLATION_META
                ),
                b"translation_mismatch\n",
            ),
            "wrong_metadata": (
                translation_document(
                    document["plan_sha256"],
                    [good],
                    metadata={**TRANSLATION_META, "version": "v2"},
                ),
                b"translation_mismatch\n",
            ),
            "wrong_schema": (
                {
                    "schema": "wrong",
                    "plan_sha256": document["plan_sha256"],
                    "segments": [good],
                },
                b"invalid_translation\n",
            ),
        }
        for name, (value, expected) in cases.items():
            with self.subTest(case=name):
                self.write_json("translation.json", value)
                result = self.submit(
                    document["plan_sha256"],
                    translation="translation.json",
                )
                self.assertEqual(result.returncode, 3)
                self.assertEqual(result.stderr, expected)
                self.assertFalse(
                    (self.root / "artifact.json").exists()
                )

        self.write_json(
            "unexpected.json",
            translation_document(
                document["plan_sha256"], [good],
                metadata=TRANSLATION_META,
            ),
        )
        self.write_json("request.json", request_document())
        plain = self.plan()[1]
        unexpected = self.submit(
            plain["plan_sha256"], translation="unexpected.json"
        )
        self.assertEqual(unexpected.returncode, 3)
        self.assertEqual(
            unexpected.stderr, b"translation_unexpected\n"
        )

    def test_source_and_quota_errors(self):
        wrong_source = pages_document(
            [{"page": 1, "status": "ok", "text": PAGE_ONE}]
        )
        wrong_source["source_sha256"] = "d" * 64
        self.write_json("pages.json", wrong_source)
        result = self.run_pt("plan")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stderr, b"source_mismatch\n")

        self.write_json(
            "pages.json",
            pages_document(
                [{"page": 1, "status": "ok", "text": PAGE_ONE}]
            ),
        )
        self.write_json(
            "request.json",
            request_document(
                limits={
                    "max_source_chars": 2,
                    "max_translation_chars": 10_000,
                    "timeout_ms": 60_000,
                }
            ),
        )
        result = self.run_pt("plan")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            result.stderr, b"source_quota_exceeded\n"
        )

        self.write_json(
            "request.json",
            request_document(
                translation=TRANSLATION_META,
                limits={
                    "max_source_chars": 10_000,
                    "max_translation_chars": 1,
                    "timeout_ms": 60_000,
                },
            ),
        )
        document = self.plan()[1]
        segment = document["segments"][0]
        self.write_json(
            "translation.json",
            translation_document(
                document["plan_sha256"],
                [
                    {
                        "id": segment["id"],
                        "source_sha256": segment["source_sha256"],
                        "text": "太长",
                    }
                ],
                metadata=TRANSLATION_META,
            ),
        )
        result = self.submit(
            document["plan_sha256"], translation="translation.json"
        )
        self.assertEqual(result.returncode, 3)
        self.assertEqual(
            result.stderr, b"translation_quota_exceeded\n"
        )

    def test_span_out_of_range_is_an_evidence_error(self):
        self.write_json(
            "request.json",
            request_document(
                spans=[{"page": 1, "start": 0, "end": 10_000}]
            ),
        )
        result = self.run_pt("plan")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stderr, b"span_out_of_range\n")

    def test_invalid_pages_and_request_are_rejected(self):
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "blank"},
                    {"page": 1, "status": "blank"},
                ]
            ),
        )
        duplicate = self.run_pt("plan")
        self.assertEqual(duplicate.returncode, 3)
        self.assertEqual(duplicate.stderr, b"invalid_pages\n")

        self.write_json(
            "pages.json",
            pages_document([{"page": 3, "status": "blank"}]),
        )
        outside = self.run_pt("plan")
        self.assertEqual(outside.returncode, 3)
        self.assertEqual(outside.stderr, b"invalid_pages\n")

        self.write_json(
            "pages.json",
            pages_document(
                [{"page": 1, "status": "ok", "text": PAGE_ONE}]
            ),
        )
        self.write_json(
            "request.json",
            request_document(
                spans=[
                    {"page": 1, "start": 0, "end": 4},
                    {"page": 1, "start": 3, "end": 6},
                ]
            ),
        )
        overlap = self.run_pt("plan")
        self.assertEqual(overlap.returncode, 3)
        self.assertEqual(overlap.stderr, b"invalid_request\n")

    def test_non_string_status_from_cli_exits_three(self):
        self.write_json(
            "pages.json",
            pages_document([{"page": 1, "status": []}]),
        )
        result = self.run_pt("plan")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stderr, b"invalid_pages\n")

    def test_invalid_json_is_rejected_strictly(self):
        self.write(
            "pages.json",
            (
                b'{"schema":"' + pt.PAGES_SCHEMA.encode("ascii")
                + b'","schema":"again"}'
            ),
        )
        duplicate = self.run_pt("plan")
        self.assertEqual(duplicate.returncode, 3)
        self.assertEqual(duplicate.stderr, b"invalid_json\n")

        self.write(
            "pages.json",
            b"\xef\xbb\xbf" + json.dumps(
                self.pages, ensure_ascii=False
            ).encode("utf-8"),
        )
        bom = self.run_pt("plan")
        self.assertEqual(bom.returncode, 3)
        self.assertEqual(bom.stderr, b"invalid_json\n")

    # -- usage and bounds ------------------------------------------------

    def test_usage_errors_cover_aliases_and_bad_arguments(self):
        alias = self.run_pt("plan", output="PAGES.JSON")
        self.assertEqual(alias.returncode, 2)
        self.assertEqual(alias.stderr, b"usage_error\n")

        translation_alias = self.run_pt(
            "verify", translation="REQUEST.json"
        )
        self.assertEqual(translation_alias.returncode, 2)
        self.assertEqual(
            translation_alias.stderr, b"usage_error\n"
        )

        unknown = _support.run_cli("paper-text", "unknown")
        self.assertEqual(unknown.returncode, 2)
        self.assertEqual(unknown.stderr, b"usage_error\n")

    def test_timeout_is_checked_before_output(self):
        chunks: list[str] = []
        try:
            with mock.patch.object(
                pt_cli,
                "_monotonic_ns",
                side_effect=[0, 10**18],
            ), mock.patch.object(
                pt_cli,
                "_write_stderr",
                side_effect=chunks.append,
            ):
                code = pt_cli.main(self.main_args("plan"))
        finally:
            os.chdir(self._old_cwd)

        self.assertEqual(code, 3)
        self.assertEqual("".join(chunks), "timeout\n")
        self.assertFalse((self.root / "artifact.json").exists())

    def test_pdf_size_and_type_are_bounded(self):
        chunks: list[str] = []
        try:
            with mock.patch.object(
                pt_cli, "MAX_PDF_BYTES", 4
            ), mock.patch.object(
                pt_cli,
                "_write_stderr",
                side_effect=chunks.append,
            ):
                code = pt_cli.main(self.main_args("plan"))
        finally:
            os.chdir(self._old_cwd)
        self.assertEqual(code, 3)
        self.assertEqual("".join(chunks), "input_too_large\n")

        (self.root / "paper.pdf").unlink()
        (self.root / "paper.pdf").mkdir()
        result = self.run_pt("plan")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stderr, b"input_unreadable\n")

    def test_pdf_signature_is_prechecked_from_read_bytes(self):
        self.write("paper.pdf", b"")
        empty = self.run_pt("plan")
        self.assertEqual(empty.returncode, 3)
        self.assertEqual(empty.stderr, b"pdf_signature_missing\n")

        self.write("paper.pdf", b"not a pdf\n")
        wrong = self.run_pt("plan")
        self.assertEqual(wrong.returncode, 3)
        self.assertEqual(wrong.stderr, b"pdf_signature_missing\n")

        self.write("paper.pdf", b"%PD")
        short = self.run_pt("plan")
        self.assertEqual(short.returncode, 3)
        self.assertEqual(short.stderr, b"pdf_signature_missing\n")

        minimal = b"%PDF-"
        self.write("paper.pdf", minimal)
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE_ONE},
                    {"page": 2, "status": "ok", "text": PAGE_TWO},
                ],
                source=minimal,
            ),
        )
        accepted, document = self.plan()
        self.assertEqual(accepted.returncode, 0)
        self.assertEqual(
            document["inputs"]["pdf"]["bytes"], len(minimal)
        )
        self.assertEqual(
            document["inputs"]["pdf"]["sha256"], sha256(minimal)
        )

        self.write("paper.pdf", b"plain bytes now")
        changed = self.submit(document["plan_sha256"])
        self.assertEqual(changed.returncode, 3)
        self.assertEqual(
            changed.stderr, b"pdf_signature_missing\n"
        )
        self.assertFalse((self.root / "artifact.json").exists())


if __name__ == "__main__":
    unittest.main()
