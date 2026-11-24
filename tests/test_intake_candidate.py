"""Synthetic-only tests for the P2 offline intake candidate core."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

import _support  # noqa: F401  (selects the source tree when requested)

from rla import _intake_candidate as candidate

_HEX64 = re.compile(r"[0-9a-f]{64}")


def _pdf_bytes(body: bytes = b"Synthetic body\n") -> bytes:
    return b"%PDF-1.7\n" + body


def _record(**overrides):
    value = {
        "id": "record-1",
        "citation-key": "key-1",
        "title": "Synthetic paper",
        "type": "article-journal",
        "DOI": "10.1/base",
        "URL": "https://example.invalid/paper",
        "author": [{"family": "Zhang", "given": "San"}],
        "issued": {"date-parts": [[2026]]},
    }
    value.update(overrides)
    return value


def _without(record, *keys):
    value = dict(record)
    for key in keys:
        value.pop(key, None)
    return value


def _existing(record_id: str, **overrides):
    value = {
        "record_id": record_id,
        "revision": 1,
        "fields": {},
        "doi_key": None,
        "version": {"kind": "published", "edition": None},
        "original_pdf_sha256": None,
        "category": "Inbox",
        "attachments": [],
    }
    value.update(overrides)
    return value


def _difference(result, field: str):
    for item in result["field_differences"]:
        if item["field"] == field:
            return item
    raise AssertionError(f"missing field difference: {field}")


class IntakeCandidateTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-intake-candidate-"
        )
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "中文 目录"
        self.root.mkdir()
        self.pdf = self.root / "论文 一.pdf"
        self.pdf.write_bytes(_pdf_bytes())
        self.pdf_hash = hashlib.sha256(self.pdf.read_bytes()).hexdigest()

    def _write_pdf(self, name: str = "论文 二.pdf", data=None):
        path = self.root / name
        path.write_bytes(_pdf_bytes() if data is None else data)
        return path

    def _write_csl(self, records, name: str = "导出 一.json"):
        path = self.root / name
        path.write_text(
            json.dumps(records, ensure_ascii=False), encoding="utf-8"
        )
        return path

    def _scan(
        self,
        *,
        pdf=None,
        doi=None,
        csl=None,
        csl_records=None,
        index: int = 0,
        **kwargs,
    ):
        if csl_records is not None:
            csl = self._write_csl(csl_records)
        if csl is None:
            index = None
        return candidate.scan_candidate(
            pdf=pdf, doi=doi, csl=csl, index=index, **kwargs
        )

    # -- ready baseline and field cleaning --------------------------------

    def test_ready_candidate_with_pdf_and_csl(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
        )
        self.assertEqual(result["status"], candidate.STATUS_READY)
        self.assertEqual(result["blocking_reasons"], [])
        self.assertEqual(result["review_reasons"], [])
        self.assertEqual(result["doi_key"], "10.1/base")
        self.assertEqual(
            result["version"], {"kind": "published", "edition": None}
        )
        self.assertEqual(result["original_pdf_sha256"], self.pdf_hash)
        self.assertEqual(
            [source["kind"] for source in result["sources"]],
            ["pdf", "csl"],
        )
        self.assertTrue(
            all(
                source["status"] == candidate.SOURCE_AVAILABLE
                for source in result["sources"]
            )
        )
        self.assertEqual(result["sources"][0]["path"], str(self.pdf))
        self.assertEqual(result["fields"]["title"], "Synthetic paper")
        self.assertEqual(
            result["fields"]["author"],
            [{"family": "Zhang", "given": "San"}],
        )
        self.assertEqual(result["fields"]["issued.date-parts"], [2026])
        self.assertRegex(result["candidate_id"], _HEX64)
        json.dumps(result, ensure_ascii=False)

    def test_field_cleaning_is_ascii_only_and_preserves_structure(self):
        record = _record(
            id=7,
            title="  Synthetic title\t",
            type=" article-journal ",
            DOI="10.1/Base",
            URL=" https://example.invalid/x ",
            author=[
                {
                    "family": "Zhang",
                    "given": "San",
                    "ignored": "not projected",
                }
            ],
            issued={"date-parts": [[2026, 1]]},
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
        )
        self.assertEqual(result["fields"]["id"], 7)
        self.assertEqual(result["fields"]["title"], "Synthetic title")
        self.assertEqual(result["fields"]["type"], "article-journal")
        self.assertEqual(result["fields"]["URL"], "https://example.invalid/x")
        self.assertEqual(
            result["fields"]["author"],
            [{"family": "Zhang", "given": "San"}],
        )
        self.assertEqual(result["fields"]["issued.date-parts"], [2026, 1])
        self.assertEqual(result["doi_key"], "10.1/base")
        self.assertEqual(result["fields"]["DOI"], "10.1/Base")
        self.assertTrue(_difference(result, "title")["changed"])
        self.assertFalse(_difference(result, "author")["changed"])
        self.assertFalse(_difference(result, "issued.date-parts")["changed"])
        self.assertFalse(_difference(result, "id")["changed"])

    def test_unicode_whitespace_is_not_normalized(self):
        record = _record(
            title="　Title　",
            DOI="10.1/Α",
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
        )
        self.assertEqual(result["fields"]["title"], "　Title　")
        self.assertFalse(_difference(result, "title")["changed"])
        self.assertEqual(result["doi_key"], "10.1/Α")
        self.assertEqual(result["fields"]["DOI"], "10.1/Α")

    def test_unsupported_field_structure_needs_review(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record(author=[{"family": 1}])],
            version_kind="published",
        )
        self.assertEqual(
            _difference(result, "author")["state"], "review"
        )
        self.assertIsNone(result["fields"]["author"])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertTrue(
            any(
                "CSL 字段 author" in reason
                for reason in result["review_reasons"]
            )
        )

    def test_missing_title_never_uses_pdf_filename(self):
        path = self._write_pdf("A Great Paper.pdf")
        record = _without(_record(), "title")
        result = self._scan(
            pdf=path,
            csl_records=[record],
            version_kind="published",
        )
        self.assertIsNone(result["fields"]["title"])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertTrue(
            any(
                "不从文件名" in reason
                for reason in result["review_reasons"]
            )
        )

    # -- DOI input --------------------------------------------------------

    def test_bare_doi_preserves_original_and_ascii_only_key(self):
        cases = (
            ("10.1/S", "10.1/s"),
            ("10.1/s.", "10.1/s."),
            ("10.1/Ä", "10.1/Ä"),
            ("10.1/１０", "10.1/１０"),
        )
        for raw, key in cases:
            with self.subTest(raw=raw):
                result = self._scan(
                    doi=raw, version_kind="published"
                )
                self.assertEqual(result["doi_key"], key)
                self.assertEqual(result["fields"]["DOI"], raw)
                self.assertEqual(result["blocking_reasons"], [])

    def test_doi_only_is_review_without_blocking(self):
        result = self._scan(doi="10.1/s", version_kind="published")
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["blocking_reasons"], [])
        self.assertIn(
            "未提供 CSL",
            " ".join(result["review_reasons"]),
        )
        self.assertEqual(result["fields"]["DOI"], "10.1/s")
        self.assertIsNone(result["original_pdf_sha256"])

    def test_doi_whitespace_or_unknown_prefix_is_rejected(self):
        for raw in (
            " 10.1/s",
            "10.1/s ",
            "10.1/ s",
            "10.1/s　",
            "doi:10.1/s",
        ):
            with self.subTest(raw=raw):
                result = self._scan(
                    doi=raw, version_kind="published"
                )
                self.assertIsNone(result["doi_key"])
                self.assertIsNone(result["fields"]["DOI"])
                self.assertEqual(
                    result["blocking_reasons"],
                    [candidate.BLOCKING_EXPLICIT_DOI_INVALID],
                )
                self.assertTrue(
                    any(
                        "DOI 输入边界不明确" in reason
                        and "请更正选定输入" in reason
                        for reason in result["review_reasons"]
                    )
                )

    def test_doi_org_url_decodes_once(self):
        cases = (
            (
                "https://doi.org/10.1/%E4%B8%AD",
                "10.1/中",
                "10.1/中",
            ),
            ("https://doi.org/10.1/a%252Fb", "10.1/a%2Fb", "10.1/a%2fb"),
            ("https://doi.org/10.1/a%2Fb", "10.1/a/b", "10.1/a/b"),
            ("HTTP://DOI.ORG/10.1/S", "10.1/S", "10.1/s"),
        )
        for raw, doi, key in cases:
            with self.subTest(raw=raw):
                result = self._scan(
                    doi=raw, version_kind="published"
                )
                self.assertEqual(result["fields"]["DOI"], doi)
                self.assertEqual(result["doi_key"], key)
                self.assertEqual(result["blocking_reasons"], [])

    def test_doi_org_url_boundary_forms_are_rejected(self):
        for raw in (
            "https://doi.org/10.1/s?x=1",
            "https://doi.org/10.1/s#fragment",
            "https://doi.org/10.1/%FF",
            "https://doi.org/10.1/%",
            "https://doi.org/10.1/中",
            "https://www.doi.org/10.1/s",
            "https://doi.org:443/10.1/s",
            "https://user@doi.org/10.1/s",
            "ftp://doi.org/10.1/s",
            "https://doi.org/",
            "https://doi.org",
        ):
            with self.subTest(raw=raw):
                result = self._scan(
                    doi=raw, version_kind="published"
                )
                self.assertIsNone(result["doi_key"])
                self.assertIsNone(result["fields"]["DOI"])
                self.assertEqual(
                    result["blocking_reasons"],
                    [candidate.BLOCKING_EXPLICIT_DOI_INVALID],
                )
                self.assertTrue(result["review_reasons"])

    def test_invalid_explicit_doi_blocks_even_with_valid_csl(self):
        result = self._scan(
            pdf=self.pdf,
            doi="doi:10.1/base",
            csl_records=[_record()],
            version_kind="published",
        )
        self.assertEqual(
            result["blocking_reasons"],
            [candidate.BLOCKING_EXPLICIT_DOI_INVALID],
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["doi_key"], "10.1/base")
        self.assertEqual(result["fields"]["DOI"], "10.1/base")
        self.assertIn(
            "请更正选定输入", " ".join(result["review_reasons"])
        )

    def test_explicit_doi_populates_fields_when_csl_has_no_doi(self):
        record = _without(_record(), "DOI")
        result = self._scan(
            pdf=self.pdf,
            doi="10.2/X",
            csl_records=[record],
            version_kind="published",
        )
        self.assertEqual(result["doi_key"], "10.2/x")
        self.assertEqual(result["fields"]["DOI"], "10.2/X")
        difference = _difference(result, "DOI")
        self.assertEqual(difference["state"], "missing")
        self.assertIsNone(difference["original"])
        self.assertEqual(difference["suggestion"], "10.2/X")
        self.assertTrue(difference["changed"])
        self.assertIn("显式 DOI", difference["reason"])
        self.assertEqual(result["blocking_reasons"], [])
        self.assertEqual(result["status"], candidate.STATUS_READY)

    def test_explicit_doi_populates_fields_for_doi_only(self):
        result = self._scan(doi="10.2/X", version_kind="published")
        self.assertEqual(result["fields"]["DOI"], "10.2/X")
        self.assertEqual(_difference(result, "DOI")["state"], "missing")
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)

    def test_explicit_doi_fills_when_csl_doi_is_invalid(self):
        result = self._scan(
            pdf=self.pdf,
            doi="10.2/X",
            csl_records=[_record(DOI="10.1/ s")],
            version_kind="published",
        )
        self.assertEqual(result["fields"]["DOI"], "10.2/X")
        self.assertTrue(
            any(
                "CSL DOI" in reason
                for reason in result["review_reasons"]
            )
        )
        self.assertEqual(result["blocking_reasons"], [])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)

    def test_explicit_and_csl_doi_mismatch_blocks(self):
        result = self._scan(
            pdf=self.pdf,
            doi="10.1/a",
            csl_records=[_record(DOI="10.1/b")],
            version_kind="published",
        )
        self.assertEqual(
            result["blocking_reasons"],
            [candidate.BLOCKING_DOI_MISMATCH],
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["doi_key"], "10.1/a")
        self.assertEqual(result["fields"]["DOI"], "10.1/b")
        self.assertTrue(result["provenance"]["doi"]["conflict"])

    # -- sources and blocking cases ---------------------------------------

    def test_pdf_without_header_withholds_identity(self):
        fake_data = b"not a pdf"
        fake = self._write_pdf("伪装.pdf", fake_data)
        fake_hash = hashlib.sha256(fake_data).hexdigest()
        existing = _existing(
            "rec-hash", original_pdf_sha256=fake_hash
        )
        result = self._scan(
            pdf=fake,
            doi="10.1/other",
            version_kind="published",
            records=(existing,),
        )
        self.assertEqual(
            result["blocking_reasons"],
            [candidate.BLOCKING_PDF_SIGNATURE_MISSING],
        )
        self.assertIsNone(result["original_pdf_sha256"])
        self.assertEqual(result["sources"][0]["sha256"], fake_hash)
        self.assertEqual(
            result["sources"][0]["status"],
            candidate.SOURCE_AVAILABLE,
        )
        self.assertEqual(
            result["provenance"]["pdf"]["source_sha256"], fake_hash
        )
        self.assertIsNone(
            result["provenance"]["pdf"]["original_identity_sha256"]
        )
        self.assertEqual(
            result["provenance"]["pdf"]["identity_withheld_reasons"],
            [candidate.BLOCKING_PDF_SIGNATURE_MISSING],
        )
        self.assertEqual(result["duplicate_candidates"], [])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)

    def test_csl_parse_error_blocks_and_keeps_source_bytes(self):
        bad = self.root / "坏导出.json"
        bad.write_bytes(b"{")
        result = self._scan(
            doi="10.1/s",
            csl=bad,
            version_kind="published",
        )
        self.assertEqual(
            result["blocking_reasons"],
            [candidate.BLOCKING_CSL_PARSE_ERROR],
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["sources"][0]["kind"], "csl")
        self.assertEqual(
            result["sources"][0]["status"],
            candidate.SOURCE_AVAILABLE,
        )
        self.assertEqual(
            result["sources"][0]["sha256"],
            hashlib.sha256(b"{").hexdigest(),
        )
        self.assertEqual(result["fields"]["DOI"], "10.1/s")
        self.assertIsNone(result["provenance"]["csl"]["record"])

    def test_missing_source_is_missing_status(self):
        absent = self.root / "不存在.pdf"
        result = self._scan(
            pdf=absent,
            doi="10.1/s",
            version_kind="published",
        )
        self.assertEqual(result["status"], candidate.STATUS_MISSING)
        self.assertEqual(
            result["sources"][0]["status"], candidate.SOURCE_MISSING
        )
        self.assertIsNone(result["sources"][0]["sha256"])
        self.assertIsNone(result["sources"][0]["bytes"])
        self.assertEqual(result["blocking_reasons"], [])

    def test_missing_takes_precedence_over_blocking(self):
        bad = self.root / "坏导出.json"
        bad.write_bytes(b"{")
        absent = self.root / "不存在.pdf"
        result = self._scan(
            pdf=absent,
            csl=bad,
            version_kind="published",
        )
        self.assertEqual(result["status"], candidate.STATUS_MISSING)
        self.assertEqual(
            result["blocking_reasons"],
            [candidate.BLOCKING_CSL_PARSE_ERROR],
        )
        self.assertEqual(
            [source["status"] for source in result["sources"]],
            [candidate.SOURCE_MISSING, candidate.SOURCE_AVAILABLE],
        )

    def test_csl_index_and_pairing_errors(self):
        csl = self._write_csl([_record()])
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", csl=csl)
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", index=0)
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", csl=csl, index=1)
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", csl=csl, index=-1)
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", csl=csl, index=True)

    # -- review-only cases ------------------------------------------------

    def test_no_doi_is_review_without_blocking(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_without(_record(), "DOI")],
            version_kind="published",
        )
        self.assertIsNone(result["doi_key"])
        self.assertIsNone(result["fields"]["DOI"])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["blocking_reasons"], [])
        self.assertIn(
            "缺少 DOI", " ".join(result["review_reasons"])
        )

    def test_unknown_version_is_review_without_blocking(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
        )
        self.assertEqual(
            result["version"], {"kind": "unknown", "edition": None}
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["blocking_reasons"], [])
        self.assertIn(
            "版别未知", " ".join(result["review_reasons"])
        )

    # -- categories -------------------------------------------------------

    def test_category_match_is_exact_after_normalization(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            labels=("ＡＩ", "ai "),
            categories=(
                {"name": "AI", "labels": ("机器学习",)},
                {"name": "Chemistry", "labels": ()},
            ),
        )
        self.assertEqual(
            result["category_candidates"],
            [{"name": "AI", "matched_labels": ["ＡＩ"]}],
        )
        self.assertEqual(result["status"], candidate.STATUS_READY)

    def test_category_overlap_returns_all_candidates(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            labels=("A",),
            categories=(
                {"name": "A"},
                {"name": "B", "labels": ("a",)},
            ),
        )
        self.assertEqual(
            [item["name"] for item in result["category_candidates"]],
            ["A", "B"],
        )
        self.assertEqual(
            [item["matched_labels"] for item in result["category_candidates"]],
            [["A"], ["A"]],
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertIn(
            "多个已有分类", " ".join(result["review_reasons"])
        )

    def test_unmatched_category_hint_does_not_create_category(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            labels=("新分类",),
            categories=("Existing",),
        )
        self.assertEqual(result["category_candidates"], [])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertIn(
            "不会自动新建分类", " ".join(result["review_reasons"])
        )

    # -- duplicate evidence -----------------------------------------------

    def test_duplicate_evidence_priority(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            records=(
                _existing(
                    "rec-bib",
                    fields={
                        "title": "Synthetic paper",
                        "year": "2026",
                    },
                ),
                _existing("rec-doi", doi_key="10.1/base"),
                _existing(
                    "rec-hash",
                    original_pdf_sha256=self.pdf_hash,
                ),
                _existing(
                    "rec-version",
                    doi_key="10.1/base",
                    version={"kind": "preprint", "edition": None},
                ),
                _existing("rec-none", fields={"title": "Other"}),
            ),
        )
        entries = result["duplicate_candidates"]
        self.assertEqual(
            [entry["record_id"] for entry in entries],
            ["rec-version", "rec-doi", "rec-hash", "rec-bib"],
        )
        self.assertEqual(
            [entry["priority"] for entry in entries],
            [1, 2, 3, 4],
        )
        self.assertEqual(
            entries[0]["match_kinds"], ["doi", "version"]
        )
        self.assertEqual(
            entries[2]["match_kinds"], ["original_pdf_sha256"]
        )
        self.assertEqual(
            entries[3]["match_kinds"], ["bibliographic"]
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)

    def test_attachments_are_never_identity(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            records=(
                _existing(
                    "rec-attach",
                    attachments=(
                        {"sha256": self.pdf_hash, "role": "pdf"},
                        {"sha256": self.pdf_hash, "role": "si"},
                    ),
                ),
                _existing(
                    "rec-original",
                    original_pdf_sha256=self.pdf_hash,
                ),
            ),
        )
        self.assertEqual(
            [entry["record_id"] for entry in result["duplicate_candidates"]],
            ["rec-original"],
        )
        self.assertEqual(
            result["duplicate_candidates"][0]["match_kinds"],
            ["original_pdf_sha256"],
        )

    def test_bibliographic_agreement_needs_title_and_second_component(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            records=(
                _existing(
                    "title-only",
                    fields={"title": "Synthetic paper"},
                ),
                _existing(
                    "title-year",
                    fields={
                        "title": "Synthetic paper",
                        "year": "2026",
                    },
                ),
                _existing(
                    "title-author",
                    fields={
                        "title": "Synthetic paper",
                        "author": [
                            {"family": "Zhang", "given": "San"}
                        ],
                    },
                ),
                _existing(
                    "wrong",
                    fields={
                        "title": "Synthetic paper",
                        "year": "2025",
                        "author": "Li Si",
                    },
                ),
            ),
        )
        self.assertEqual(
            [entry["record_id"] for entry in result["duplicate_candidates"]],
            ["title-year", "title-author"],
        )

    # -- typed relations --------------------------------------------------

    def test_explicit_version_relation_is_evidence_only(self):
        record = _record(
            relations=[
                {
                    "type": "is-version-of",
                    "target": "10.1/other",
                    "source": "synthetic-export",
                }
            ]
        )
        existing = _existing(
            "rec-other",
            doi_key="10.1/other",
            version={"kind": "preprint", "edition": None},
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
            records=(existing,),
        )
        entries = result["duplicate_candidates"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["record_id"], "rec-other")
        self.assertEqual(entries[0]["priority"], 0)
        self.assertEqual(
            entries[0]["match_kinds"], ["relation", "version"]
        )
        self.assertEqual(
            entries[0]["evidence"][0]["type"], "is-version-of"
        )
        self.assertEqual(
            entries[0]["evidence"][0]["source"], "synthetic-export"
        )
        self.assertEqual(entries[0]["evidence"][0]["role"], "version")
        self.assertEqual(
            entries[0]["evidence"][0]["direction"],
            "candidate_is_version_of",
        )
        self.assertTrue(
            entries[0]["evidence"][0]["related_version_evidence"]
        )
        self.assertEqual(
            entries[0]["version_relation"]["stage"],
            "candidate_later",
        )
        self.assertEqual(result["fields"]["DOI"], "10.1/base")

    def test_relation_forms_are_direction_preserving_version_evidence(self):
        cases = (
            ("is-version-of", "version", "candidate_is_version_of"),
            ("has-version", "version", "candidate_has_version"),
            ("is-preprint-of", "preprint", "candidate_is_preprint_of"),
            ("isPreprintOf", "preprint", "candidate_is_preprint_of"),
            ("has-preprint", "preprint", "candidate_has_preprint"),
            ("hasPreprint", "preprint", "candidate_has_preprint"),
        )
        for type_value, role, direction in cases:
            with self.subTest(type=type_value):
                record = _record(
                    DOI="10.1/candidate",
                    relations=[
                        {
                            "type": type_value,
                            "target": "10.1/target",
                            "source": "crossref-export",
                        }
                    ],
                )
                existing = _existing(
                    "rec-target",
                    fields={
                        "title": "Dissimilar target record",
                        "year": "1999",
                        "author": "Other Person",
                    },
                    doi_key="10.1/target",
                    version={"kind": "unknown", "edition": None},
                )
                result = self._scan(
                    pdf=self.pdf,
                    csl_records=[record],
                    records=(existing,),
                )
                self.assertEqual(
                    result["doi_key"], "10.1/candidate"
                )
                self.assertEqual(
                    result["version"],
                    {"kind": "unknown", "edition": None},
                )
                self.assertEqual(result["blocking_reasons"], [])
                self.assertEqual(
                    result["status"], candidate.STATUS_NEEDS_REVIEW
                )
                entries = result["duplicate_candidates"]
                self.assertEqual(len(entries), 1)
                entry = entries[0]
                self.assertEqual(entry["record_id"], "rec-target")
                self.assertEqual(entry["doi_key"], "10.1/target")
                self.assertEqual(entry["priority"], 0)
                self.assertEqual(entry["match_kinds"], ["relation"])
                self.assertEqual(
                    entry["version_relation"]["stage"], "unknown"
                )
                self.assertEqual(len(entry["evidence"]), 1)
                evidence = entry["evidence"][0]
                self.assertEqual(evidence["kind"], "relation")
                self.assertEqual(evidence["type"], type_value)
                self.assertEqual(evidence["source"], "crossref-export")
                self.assertEqual(evidence["role"], role)
                self.assertEqual(evidence["direction"], direction)
                self.assertTrue(evidence["related_version_evidence"])
                relation = result["provenance"]["csl"]["relations"][0]
                self.assertEqual(relation["type"], type_value)
                self.assertEqual(relation["target"], "10.1/target")
                self.assertEqual(relation["source"], "crossref-export")
                self.assertEqual(relation["direction"], direction)
                self.assertTrue(relation["related_version_evidence"])

    def test_mixed_relation_entries_keep_valid_review_evidence(self):
        record = _record(
            DOI="10.1/candidate",
            relations=[
                {
                    "type": "is-preprint-of",
                    "target": "10.1/target",
                    "source": "crossref-export",
                },
                {"type": "is-version-of"},
                "not-an-object",
            ],
        )
        existing = _existing(
            "rec-target",
            fields={
                "title": "Dissimilar target record",
                "year": "1999",
                "author": "Other Person",
            },
            doi_key="10.1/target",
            version={"kind": "unknown", "edition": None},
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            records=(existing,),
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["blocking_reasons"], [])
        csl_provenance = result["provenance"]["csl"]
        self.assertFalse(csl_provenance["relations_valid"])
        self.assertEqual(csl_provenance["relations_skipped"], 2)
        relations = csl_provenance["relations"]
        self.assertEqual(len(relations), 1)
        relation = relations[0]
        self.assertEqual(relation["type"], "is-preprint-of")
        self.assertEqual(relation["target"], "10.1/target")
        self.assertEqual(relation["source"], "crossref-export")
        self.assertEqual(
            relation["direction"], "candidate_is_preprint_of"
        )
        reasons = " ".join(result["review_reasons"])
        self.assertIn("2 个畸形条目已跳过", reasons)
        self.assertIn("有效关系保留并作为待审证据", reasons)
        self.assertNotIn("未用于判断", reasons)
        entries = result["duplicate_candidates"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["record_id"], "rec-target")
        self.assertEqual(entries[0]["match_kinds"], ["relation"])
        self.assertEqual(
            entries[0]["evidence"][0]["direction"],
            "candidate_is_preprint_of",
        )
        self.assertEqual(
            result["version"],
            {"kind": "unknown", "edition": None},
        )

    def test_all_malformed_relation_entries_are_reported(self):
        record = _record(
            relations=[
                {"type": "is-version-of"},
                {"target": "10.1/target"},
            ]
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
        )
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(result["blocking_reasons"], [])
        csl_provenance = result["provenance"]["csl"]
        self.assertFalse(csl_provenance["relations_valid"])
        self.assertEqual(csl_provenance["relations_skipped"], 2)
        self.assertEqual(csl_provenance["relations"], [])
        reasons = " ".join(result["review_reasons"])
        self.assertIn("2 个畸形条目已跳过", reasons)
        self.assertIn("没有可用的有效关系", reasons)
        self.assertNotIn("未用于判断", reasons)

    def test_preprint_relation_does_not_change_selected_version(self):
        record = _record(
            DOI="10.1/candidate",
            relations=[
                {"type": "is-preprint-of", "target": "10.1/target"}
            ],
        )
        existing = _existing(
            "rec-target",
            fields={"title": "Other record"},
            doi_key="10.1/target",
            version={"kind": "published", "edition": "2nd"},
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
            edition="2nd",
            records=(existing,),
        )
        self.assertEqual(
            result["version"], {"kind": "published", "edition": "2nd"}
        )
        self.assertEqual(result["blocking_reasons"], [])
        self.assertEqual(result["status"], candidate.STATUS_NEEDS_REVIEW)
        self.assertEqual(
            result["duplicate_candidates"][0]["match_kinds"],
            ["relation"],
        )

    def test_unknown_relation_is_preserved(self):
        record = _record(
            relations=[
                {"type": "custom-relation", "target": "anything"}
            ]
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
        )
        relation = result["provenance"]["csl"]["relations"][0]
        self.assertEqual(relation["type"], "custom-relation")
        self.assertFalse(relation["known"])
        self.assertIsNone(relation["direction"])
        self.assertFalse(relation["related_version_evidence"])
        self.assertEqual(result["duplicate_candidates"], [])
        self.assertEqual(result["blocking_reasons"], [])
        self.assertIn(
            "custom-relation", " ".join(result["review_reasons"])
        )

    def test_supplement_declaration_withholds_identity(self):
        record = _record(
            DOI="10.1/si",
            relations=[
                {"type": "is-supplement-to", "target": "10.1/base"}
            ],
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
            records=(
                _existing(
                    "rec-hash",
                    original_pdf_sha256=self.pdf_hash,
                ),
                _existing("rec-si-doi", doi_key="10.1/si"),
            ),
        )
        self.assertEqual(
            result["blocking_reasons"],
            [candidate.BLOCKING_CANDIDATE_DECLARED_SUPPLEMENT],
        )
        self.assertIsNone(result["original_pdf_sha256"])
        self.assertIsNone(result["doi_key"])
        self.assertEqual(result["duplicate_candidates"], [])
        self.assertEqual(result["sources"][0]["sha256"], self.pdf_hash)
        self.assertEqual(
            result["provenance"]["pdf"]["source_sha256"],
            self.pdf_hash,
        )

    def test_non_list_relations_are_review_only(self):
        record = _record(
            relations={"is-version-of": "10.1/other"}
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
        )
        self.assertFalse(
            result["provenance"]["csl"]["relations_valid"]
        )
        self.assertIn(
            "关系结构", " ".join(result["review_reasons"])
        )
        self.assertEqual(result["blocking_reasons"], [])

    def test_only_relations_field_is_read(self):
        record = _record(
            relation=[
                {"type": "is-version-of", "target": "10.1/other"}
            ]
        )
        result = self._scan(
            pdf=self.pdf,
            csl_records=[record],
            version_kind="published",
        )
        self.assertEqual(
            result["provenance"]["csl"]["relations"], []
        )
        self.assertEqual(result["status"], candidate.STATUS_READY)

    # -- version evidence -------------------------------------------------

    def test_version_stage_and_edition_evidence(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
            edition="1st",
            records=(
                _existing(
                    "same",
                    doi_key="10.1/base",
                    version={"kind": "published", "edition": "1st"},
                ),
                _existing(
                    "edition",
                    doi_key="10.1/base",
                    version={"kind": "published", "edition": "2nd"},
                ),
                _existing(
                    "preprint",
                    doi_key="10.1/base",
                    version={"kind": "preprint", "edition": "1st"},
                ),
                _existing(
                    "unknown",
                    doi_key="10.1/base",
                    version=None,
                ),
            ),
        )
        entries = {
            entry["record_id"]: entry
            for entry in result["duplicate_candidates"]
        }
        self.assertEqual(
            entries["same"]["version_relation"]["stage"], "same"
        )
        self.assertEqual(
            entries["same"]["version_relation"]["edition"], "same"
        )
        self.assertEqual(entries["same"]["priority"], 2)
        self.assertEqual(
            entries["edition"]["version_relation"]["edition"],
            "different",
        )
        self.assertEqual(entries["edition"]["priority"], 1)
        self.assertEqual(
            entries["preprint"]["version_relation"]["stage"],
            "candidate_later",
        )
        self.assertEqual(entries["preprint"]["priority"], 1)
        self.assertEqual(
            entries["unknown"]["version_relation"]["stage"], "unknown"
        )
        self.assertEqual(
            entries["unknown"]["version_relation"]["edition"], "unknown"
        )
        self.assertEqual(entries["unknown"]["priority"], 2)

    # -- candidate identity and recheck -----------------------------------

    def test_candidate_id_is_stable_and_excludes_context(self):
        csl = self._write_csl(
            [
                _record(),
                _record(id="record-2", DOI="10.1/second"),
            ]
        )
        kwargs = {
            "pdf": self.pdf,
            "csl": csl,
            "index": 0,
            "version_kind": "published",
        }
        first = candidate.scan_candidate(**kwargs)
        second = candidate.scan_candidate(**kwargs)
        third = candidate.scan_candidate(**kwargs)
        self.assertEqual(first["candidate_id"], second["candidate_id"])
        self.assertEqual(first["candidate_id"], third["candidate_id"])
        self.assertRegex(first["candidate_id"], _HEX64)

        context = candidate.scan_candidate(
            **kwargs,
            labels=("AI",),
            categories=({"name": "AI"},),
            records=(_existing("rec", doi_key="10.1/base"),),
        )
        self.assertEqual(first["candidate_id"], context["candidate_id"])

        changed_version = candidate.scan_candidate(
            **{**kwargs, "version_kind": "preprint"}
        )
        self.assertNotEqual(
            first["candidate_id"], changed_version["candidate_id"]
        )
        changed_index = candidate.scan_candidate(
            **{**kwargs, "index": 1}
        )
        self.assertNotEqual(
            first["candidate_id"], changed_index["candidate_id"]
        )
        changed_doi = candidate.scan_candidate(
            **{**kwargs, "doi": "10.1/BASE"}
        )
        self.assertNotEqual(
            first["candidate_id"], changed_doi["candidate_id"]
        )

        self.pdf.write_bytes(b"%PDF-1.7\nChanged body\n")
        changed_pdf = candidate.scan_candidate(**kwargs)
        self.assertNotEqual(
            first["candidate_id"], changed_pdf["candidate_id"]
        )

    def test_recheck_sources_detects_changes(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
        )
        candidate.recheck_sources(result["sources"])
        self.assertIsNone(
            candidate.recheck_sources(result["sources"])
        )

        original = self.pdf.read_bytes()
        changed = bytearray(original)
        changed[-1] = ord("!") if changed[-1] != ord("!") else ord("?")
        self.pdf.write_bytes(bytes(changed))
        with self.assertRaises(ValueError):
            candidate.recheck_sources(result["sources"])

        csl = self._write_csl([_record()], name="recheck.json")
        result = candidate.scan_candidate(
            pdf=self.pdf,
            csl=csl,
            index=0,
            version_kind="published",
        )
        csl.unlink()
        with self.assertRaises((OSError, ValueError)):
            candidate.recheck_sources(result["sources"])

    def test_recheck_sources_handles_missing_and_malformed(self):
        missing_pdf = self.root / "later.pdf"
        result = candidate.scan_candidate(
            pdf=missing_pdf,
            doi="10.1/s",
            version_kind="published",
        )
        self.assertIsNone(
            candidate.recheck_sources(result["sources"])
        )
        missing_pdf.write_bytes(_pdf_bytes())
        with self.assertRaises(ValueError):
            candidate.recheck_sources(result["sources"])

        self.assertIsNone(candidate.recheck_sources([]))
        for sources in (
            "not-a-list",
            [{}],
            [
                {
                    "kind": "pdf",
                    "path": "relative.pdf",
                    "sha256": None,
                    "bytes": None,
                    "status": candidate.SOURCE_MISSING,
                }
            ],
            [
                {
                    "kind": "pdf",
                    "path": str(self.pdf),
                    "sha256": None,
                    "bytes": None,
                    "status": candidate.SOURCE_AVAILABLE,
                }
            ],
            [
                {
                    "kind": "pdf",
                    "path": str(self.pdf),
                    "sha256": "a" * 64,
                    "bytes": 1,
                    "status": candidate.SOURCE_MISSING,
                }
            ],
        ):
            with self.subTest(sources=sources):
                with self.assertRaises(ValueError):
                    candidate.recheck_sources(sources)

    def test_chinese_source_paths_are_preserved(self):
        result = self._scan(
            pdf=self.pdf,
            csl_records=[_record()],
            version_kind="published",
        )
        for source in result["sources"]:
            self.assertTrue(Path(source["path"]).is_absolute())
            self.assertIn("中文", source["path"])
        candidate.recheck_sources(result["sources"])

    # -- argument validation ---------------------------------------------

    def test_argument_validation(self):
        csl = self._write_csl([_record()])
        with self.assertRaises(ValueError):
            candidate.scan_candidate()
        with self.assertRaises(ValueError):
            candidate.scan_candidate(pdf="not-a-path", doi="10.1/s")
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                pdf=Path("relative.pdf"), doi="10.1/s"
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="   ")
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s", version_kind="journal"
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", edition="  ")
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", csl=csl)
        with self.assertRaises(ValueError):
            candidate.scan_candidate(doi="10.1/s", index=0)
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s", labels="AI"
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s", categories=({},)
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s",
                categories=({"name": "A", "labels": "x"},),
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s", records=({},)
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s",
                records=(
                    _existing("same"),
                    _existing("same"),
                ),
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s",
                records=(_existing("r", attachments=(1,)),),
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s",
                records=(
                    _existing(
                        "r", original_pdf_sha256="A" * 64
                    ),
                ),
            )
        with self.assertRaises(ValueError):
            candidate.scan_candidate(
                doi="10.1/s",
                records=(
                    _existing(
                        "r", version={"kind": "journal"}
                    ),
                ),
            )


if __name__ == "__main__":
    unittest.main()
