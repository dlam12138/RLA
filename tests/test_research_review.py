"""Synthetic-only tests for the P4 offline research evidence review CLI.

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

import _support

from rla import _research_review as rr

PDF_BYTES = b"%PDF-1.7\nsynthetic research review bytes\n"
PAGE1 = (
    "Authors: Alice Example and Bob Sample. "
    "Affiliation: Unit Alpha. "
    "Corresponding author: Alice Example."
)
PAGE2 = (
    "Group Gamma lists PI Alice Example. "
    "Sample S1 experiment E1 yields catalyst Pd/C at 80 C, "
    "selectivity 95 %. "
    "DFT calculation CAL-1 uses functional PBE0 and "
    "cutoff energy 400 eV."
)
AFF_TEXT = "Alice Example is currently Professor at Unit Alpha."
GROUP_PI_TEXT = "Group Gamma PI is Alice Example."
GROUP_UNIT_TEXT = "Group Gamma belongs to Unit Alpha."
PUBLICATION_DATE = "2024-05-01"
OBSERVED_ON = "2026-11-25"
AS_OF = "2026-11-25"
# Produced by the actual dev9 wheel
# (.tools/verify-p0-test-20261125T031411Z-1730c86dc7e9) from the default
# synthetic fixture below, with BINDING_VERSION
# "rla-research-review-binding-v1".
DEV9_V1_CASE_SHA256 = (
    "365271886176602750c6cdd941ae7ce5e5af1c17efe826ed779727c04e02e083"
)


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def span(text: str, sub: str) -> tuple[int, int]:
    start = text.index(sub)
    return start, start + len(sub)


def pages_document(pages, *, source=PDF_BYTES):
    return {
        "schema": rr._paper_text.PAGES_SCHEMA,
        "source_sha256": sha256(source),
        "source_bytes": len(source),
        "parser": {"name": "synthetic-offline", "version": "1.0"},
        "pages": pages,
    }


def page_evidence(
    evidence_id,
    claim_id,
    text,
    page,
    sub,
    identity,
    applicable_on,
    *,
    stance="support",
    direct=True,
    basis="contextual",
    quote=None,
):
    start, end = span(text, sub)
    return {
        "evidence_id": evidence_id,
        "claim_id": claim_id,
        "stance": stance,
        "direct": direct,
        "location": {
            "kind": "page",
            "page": page,
            "start": start,
            "end": end,
        },
        "identity": {
            "kind": identity[0],
            "id": identity[1],
            "basis": basis,
        },
        "applicable_on": applicable_on,
        "quote": sub if quote is None else quote,
    }


def snapshot_evidence(
    evidence_id,
    claim_id,
    source_id,
    fragment_id,
    text,
    sub,
    identity,
    applicable_on,
    *,
    stance="support",
    direct=True,
    basis="explicit_id",
    quote=None,
):
    start, end = span(text, sub)
    return {
        "evidence_id": evidence_id,
        "claim_id": claim_id,
        "stance": stance,
        "direct": direct,
        "location": {
            "kind": "snapshot",
            "source_id": source_id,
            "fragment_id": fragment_id,
            "start": start,
            "end": end,
        },
        "identity": {
            "kind": identity[0],
            "id": identity[1],
            "basis": basis,
        },
        "applicable_on": applicable_on,
        "quote": sub if quote is None else quote,
    }


def base_claims():
    return [
        {
            "claim_id": "c-auth",
            "type": "authorship_affiliation",
            "author_id": "a1",
            "unit_id": "u1",
        },
        {
            "claim_id": "c-curr",
            "type": "current_affiliation",
            "author_id": "a1",
            "unit_id": "u1",
            "as_of": AS_OF,
        },
        {
            "claim_id": "c-pi",
            "type": "group_pi",
            "author_id": "a1",
            "group_id": "g1",
        },
        {
            "claim_id": "c-corr",
            "type": "corresponding_author",
            "author_id": "a1",
        },
        {
            "claim_id": "c-grpunit",
            "type": "group_unit",
            "group_id": "g1",
            "unit_id": "u1",
        },
        {
            "claim_id": "c-cat",
            "type": "catalyst",
            "sample_id": "s1",
            "experiment_id": "e1",
            "field": "selectivity",
            "value": "95",
            "unit": "%",
        },
        {
            "claim_id": "c-dft",
            "type": "dft",
            "calculation_id": "cal-1",
            "field": "cutoff_energy",
            "value": "400",
            "unit": "eV",
        },
    ]


def base_evidence():
    return [
        page_evidence(
            "e-auth",
            "c-auth",
            PAGE1,
            1,
            "Affiliation: Unit Alpha",
            ("author", "a1"),
            PUBLICATION_DATE,
        ),
        snapshot_evidence(
            "e-curr",
            "c-curr",
            "src-aff",
            "f1",
            AFF_TEXT,
            "Alice Example is currently Professor at Unit Alpha",
            ("author", "a1"),
            AS_OF,
        ),
        snapshot_evidence(
            "e-pi",
            "c-pi",
            "src-group",
            "f1",
            GROUP_PI_TEXT,
            GROUP_PI_TEXT,
            ("author", "a1"),
            AS_OF,
        ),
        page_evidence(
            "e-corr",
            "c-corr",
            PAGE1,
            1,
            "Corresponding author: Alice Example",
            ("author", "a1"),
            PUBLICATION_DATE,
        ),
        snapshot_evidence(
            "e-grpunit",
            "c-grpunit",
            "src-group",
            "f2",
            GROUP_UNIT_TEXT,
            GROUP_UNIT_TEXT,
            ("group", "g1"),
            AS_OF,
        ),
        page_evidence(
            "e-cat",
            "c-cat",
            PAGE2,
            2,
            "selectivity 95 %",
            ("experiment", "e1"),
            PUBLICATION_DATE,
        ),
        page_evidence(
            "e-dft",
            "c-dft",
            PAGE2,
            2,
            "cutoff energy 400 eV",
            ("calculation", "cal-1"),
            PUBLICATION_DATE,
        ),
    ]


def base_case(root: Path) -> dict:
    pages_bytes = (root / "pages.json").read_bytes()
    aff_bytes = (root / "aff.json").read_bytes()
    group_bytes = (root / "group.json").read_bytes()
    return {
        "schema": rr.CASE_SCHEMA,
        "case_id": "case-synthetic",
        "paper": {
            "paper_id": "paper-synthetic",
            "title": "Synthetic Catalysis and DFT Paper",
            "publication_date": PUBLICATION_DATE,
            "observed_on": OBSERVED_ON,
            "as_of": AS_OF,
        },
        "page_count": 2,
        "pdf_sha256": sha256(PDF_BYTES),
        "pages_sha256": sha256(pages_bytes),
        "sources": [
            {
                "source_id": "src-aff",
                "file_sha256": sha256(aff_bytes),
            },
            {
                "source_id": "src-group",
                "file_sha256": sha256(group_bytes),
            },
        ],
        "authors": [
            {"author_id": "a1", "name": "Alice Example", "kind": "person"},
            {"author_id": "a2", "name": "Bob Sample", "kind": "person"},
            {"author_id": "a3", "name": "Alice Example", "kind": "person"},
            {
                "author_id": "org1",
                "name": "Example Institute",
                "kind": "organization",
            },
        ],
        "units": [
            {"unit_id": "u1", "name": "Unit Alpha"},
            {"unit_id": "u2", "name": "Unit Beta"},
        ],
        "groups": [
            {"group_id": "g1", "name": "Group Gamma"},
            {"group_id": "g2", "name": "Group Delta"},
        ],
        "claims": base_claims(),
        "evidence": base_evidence(),
    }


def tree_snapshot(root: Path) -> dict[str, tuple]:
    result: dict[str, tuple] = {}
    for path in sorted(root.iterdir()):
        if path.is_file():
            info = path.stat()
            result[path.name] = (
                info.st_size,
                info.st_mtime_ns,
                sha256(path.read_bytes()),
            )
    return result


def binding_sha256(root: Path, version: str) -> str:
    """Independent oracle for the binding material of the default fixture."""

    pages_bytes = (root / "pages.json").read_bytes()
    case_bytes = (root / "case.json").read_bytes()
    sources = []
    for name, source_id in (
        ("aff.json", "src-aff"),
        ("group.json", "src-group"),
    ):
        payload = (root / name).read_bytes()
        sources.append(
            {
                "source_id": source_id,
                "sha256": sha256(payload),
                "bytes": len(payload),
            }
        )
    material = {
        "version": version,
        "pdf": {
            "sha256": sha256(PDF_BYTES),
            "bytes": len(PDF_BYTES),
        },
        "pages": {
            "sha256": sha256(pages_bytes),
            "bytes": len(pages_bytes),
        },
        "case": {
            "sha256": sha256(case_bytes),
            "bytes": len(case_bytes),
        },
        "sources": sources,
    }
    canonical = json.dumps(
        material,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return sha256(canonical)


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self._old_cwd = os.getcwd()
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-research-review-"
        )
        self.root = Path(self._temp.name)
        self.write("paper.pdf", PDF_BYTES)
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {"page": 2, "status": "ok", "text": PAGE2},
                ]
            ),
        )
        self.write_json(
            "aff.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-aff",
                "kind": "affiliation_page",
                "provenance": "institution:unit-alpha-directory",
                "observed_on": OBSERVED_ON,
                "fragments": [{"fragment_id": "f1", "text": AFF_TEXT}],
            },
        )
        self.write_json(
            "group.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-group",
                "kind": "group_page",
                "provenance": "group:gamma-page",
                "observed_on": OBSERVED_ON,
                "fragments": [
                    {"fragment_id": "f1", "text": GROUP_PI_TEXT},
                    {"fragment_id": "f2", "text": GROUP_UNIT_TEXT},
                ],
            },
        )
        self.write_case(base_case(self.root))

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._temp.cleanup()

    # -- helpers ---------------------------------------------------------

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.write_bytes(data)
        return path

    def write_json(self, name: str, value) -> Path:
        return self.write(
            name,
            json.dumps(value, ensure_ascii=False).encode("utf-8"),
        )

    def write_case(self, case) -> Path:
        return self.write_json("case.json", case)

    def refresh_digests(self, case):
        case["pdf_sha256"] = sha256(
            (self.root / "paper.pdf").read_bytes()
        )
        case["pages_sha256"] = sha256(
            (self.root / "pages.json").read_bytes()
        )
        for entry in case["sources"]:
            name = {
                "src-aff": "aff.json",
                "src-group": "group.json",
            }[entry["source_id"]]
            entry["file_sha256"] = sha256(
                (self.root / name).read_bytes()
            )
        return case

    def report_args(self, *, sources=None, review=None):
        if sources is None:
            sources = ("aff.json", "group.json")
        values = [
            "research-review",
            "report",
            "--root",
            str(self.root),
            "--pdf",
            "paper.pdf",
            "--pages",
            "pages.json",
            "--case",
            "case.json",
        ]
        for name in sources:
            values.extend(["--source", name])
        if review is not None:
            values.extend(["--review", review])
        return values

    def verify_args(self, *, candidate, sources=None, review=None):
        values = self.report_args(sources=sources, review=review)
        values[1] = "verify"
        values.extend(["--candidate", candidate])
        return values

    def run_report(self, *, sources=None, review=None):
        return _support.run_cli(
            *self.report_args(sources=sources, review=review)
        )

    def document(self, *, sources=None, review=None):
        result = self.run_report(sources=sources, review=review)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertEqual(result.stderr, b"")
        return result, json.loads(result.stdout)

    def write_review(self, decisions, *, case_sha256=None, reviewer=None):
        if case_sha256 is None:
            _, document = self.document()
            case_sha256 = document["case_sha256"]
        value = {
            "schema": rr.ADJUDICATION_SCHEMA,
            "case_sha256": case_sha256,
            "reviewer": reviewer or "Synthetic Reviewer",
            "reviewed_on": AS_OF,
            "decisions": decisions,
        }
        self.write_json("review.json", value)
        return value

    def confirm_all(self, document, claim_ids=None):
        ids = (
            [claim["claim_id"] for claim in document["claims"]]
            if claim_ids is None
            else claim_ids
        )
        return self.write_review(
            [
                {"claim_id": claim_id, "decision": "confirm"}
                for claim_id in ids
            ],
            case_sha256=document["case_sha256"],
        )

    def claim(self, document, claim_id):
        for claim in document["claims"]:
            if claim["claim_id"] == claim_id:
                return claim
        raise AssertionError(claim_id)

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

    def fixed_stderr(self, result, code):
        self.assertEqual(result.returncode, 2 if code == "usage_error" else 3)
        self.assertEqual(result.stderr, (code + "\n").encode("ascii"))
        self.assertNotIn(str(self.root).encode("utf-8"), result.stderr)

    # -- complete and partial --------------------------------------------

    def test_complete_report_and_verify(self):
        before = tree_snapshot(self.root)
        first, document = self.document()
        second, _ = self.document()

        self.assertEqual(first.returncode, 1)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(document["schema"], rr.REPORT_SCHEMA)
        self.assertEqual(
            document["binding_version"],
            "rla-research-review-binding-v2",
        )
        self.assertEqual(
            rr.REPORT_SCHEMA, "rla-research-review-report-v1"
        )
        self.assertEqual(
            rr.CASE_SCHEMA, "rla-research-review-case-v1"
        )
        self.assertEqual(
            rr.ADJUDICATION_SCHEMA,
            "rla-research-review-adjudication-v1",
        )
        self.assertEqual(
            rr.SOURCE_SCHEMA, "rla-research-review-source-v1"
        )
        self.assertEqual(
            rr.RESULT_SCHEMA, "rla-research-review-result-v1"
        )
        self.assertEqual(document["status"], "partial")
        self.assertEqual(
            document["status_reasons"], ["review_pending"]
        )
        self.assertEqual(document["summary"]["claims"], 7)
        self.assertEqual(document["summary"]["review_pending"], 7)
        self.assertEqual(document["coverage"]["complete"], True)
        for claim in document["claims"]:
            self.assertEqual(claim["conclusion"], "review_pending")
        self.assertFalse(first.stdout.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", first.stdout)
        self.assert_no_root_path(document)

        self.confirm_all(document)
        reviewed, report = self.document(review="review.json")
        self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["status_reasons"], [])
        self.assertEqual(report["summary"]["reviewer_confirmed"], 7)
        self.assertEqual(
            report["adjudication"]["reviewer"], "Synthetic Reviewer"
        )

        candidate = self.write("candidate.json", reviewed.stdout)
        tree_before_verify = tree_snapshot(self.root)
        verified = _support.run_cli(
            *self.verify_args(candidate=candidate.name, review="review.json")
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(verified.stderr, b"")
        self.assertEqual(tree_snapshot(self.root), tree_before_verify)
        receipt = json.loads(verified.stdout)
        self.assertEqual(receipt["schema"], rr.RESULT_SCHEMA)
        self.assertEqual(receipt["status"], "matched")
        self.assertEqual(receipt["report_status"], "complete")
        self.assertEqual(
            receipt["report_sha256"], sha256(reviewed.stdout)
        )
        self.assertEqual(
            receipt["case_sha256"], report["case_sha256"]
        )

    def test_unverified_claim_makes_the_report_partial(self):
        case = base_case(self.root)
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["claim_id"] != "c-grpunit"
        ]
        self.write_case(case)

        result, document = self.document()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(document["status"], "partial")
        self.assertEqual(
            document["status_reasons"],
            ["review_pending", "unverified_claim"],
        )
        claim = self.claim(document, "c-grpunit")
        self.assertEqual(claim["conclusion"], "unverified")
        self.assertEqual(claim["conclusion_reasons"], ["no_evidence"])

        case["evidence"].append(
            page_evidence(
                "e-grpunit",
                "c-grpunit",
                PAGE1,
                1,
                "Affiliation: Unit Alpha",
                ("author", "a1"),
                PUBLICATION_DATE,
            )
        )
        self.write_case(case)
        result, document = self.document()
        claim = self.claim(document, "c-grpunit")
        self.assertEqual(claim["conclusion"], "unverified")
        self.assertEqual(
            claim["conclusion_reasons"], ["support_unsuitable"]
        )

    def test_unlocatable_evidence_forces_evidence_gap(self):
        case = base_case(self.root)
        for evidence in case["evidence"]:
            if evidence["evidence_id"] == "e-auth":
                evidence["quote"] = "Affiliation: Unit Omega"
                start, end = span(PAGE1, "Affiliation: Unit Alpha")
                evidence["location"]["start"] = start
                evidence["location"]["end"] = end
        self.write_case(case)

        result, document = self.document()
        self.assertEqual(result.returncode, 1)
        self.assertIn("evidence_gap", document["status_reasons"])
        self.assertIn("review_pending", document["status_reasons"])
        claim = self.claim(document, "c-auth")
        self.assertEqual(claim["conclusion"], "unverified")
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-auth"
        ][0]
        self.assertEqual(evidence["location_status"], "unlocatable")
        self.assertEqual(evidence["location_reason"], "quote_mismatch")
        self.assertIsNone(evidence["located_text"])

        self.confirm_all(document)
        result, reviewed = self.document(review="review.json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            self.claim(reviewed, "c-auth")["conclusion"], "unverified"
        )

    # -- identity, relations, and time -----------------------------------

    def test_same_name_authors_keep_separate_ids(self):
        case = base_case(self.root)
        case["claims"].append(
            {
                "claim_id": "c-same",
                "type": "authorship_affiliation",
                "author_id": "a3",
                "unit_id": "u2",
            }
        )
        case["evidence"].append(
            page_evidence(
                "e-same",
                "c-same",
                PAGE1,
                1,
                "Alice Example",
                ("author", "a3"),
                PUBLICATION_DATE,
                basis="name_only",
            )
        )
        self.write_case(case)

        _, document = self.document()
        alices = [
            author
            for author in document["authors"]
            if author["name"] == "Alice Example"
        ]
        self.assertEqual(
            {author["author_id"] for author in alices}, {"a1", "a3"}
        )
        self.assertEqual(
            self.claim(document, "c-auth")["conclusion"],
            "review_pending",
        )
        same = self.claim(document, "c-same")
        self.assertEqual(same["author_id"], "a3")
        self.assertEqual(same["conclusion"], "unverified")
        self.assertEqual(
            same["conclusion_reasons"], ["support_unsuitable"]
        )
        self.assertEqual(
            document["summary"]["review_pending"], 7
        )

    def test_multiple_units_and_groups_do_not_infer_roles(self):
        case = base_case(self.root)
        case["claims"].extend(
            [
                {
                    "claim_id": "c-auth2",
                    "type": "authorship_affiliation",
                    "author_id": "a1",
                    "unit_id": "u2",
                },
                {
                    "claim_id": "c-member2",
                    "type": "group_member",
                    "author_id": "a1",
                    "group_id": "g2",
                },
            ]
        )
        case["evidence"].extend(
            [
                page_evidence(
                    "e-auth2",
                    "c-auth2",
                    PAGE1,
                    1,
                    "Alice Example",
                    ("author", "a1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-member2",
                    "c-member2",
                    PAGE1,
                    1,
                    "Alice Example",
                    ("author", "a1"),
                    AS_OF,
                ),
            ]
        )
        self.write_case(case)

        _, document = self.document()
        self.assertEqual(
            self.claim(document, "c-auth2")["conclusion"],
            "review_pending",
        )
        self.assertEqual(
            self.claim(document, "c-member2")["conclusion"],
            "review_pending",
        )
        # A corresponding-author claim never creates a PI or membership claim.
        self.assertEqual(
            sorted(
                claim["type"]
                for claim in document["claims"]
                if claim["type"] in {"group_pi", "group_member"}
            ),
            ["group_member", "group_pi"],
        )
        pi_claims = [
            claim
            for claim in document["claims"]
            if claim["type"] == "group_pi"
        ]
        self.assertEqual(len(pi_claims), 1)
        self.assertEqual(pi_claims[0]["author_id"], "a1")

    def test_old_paper_and_wrong_dates_do_not_confirm_current(self):
        case = base_case(self.root)
        for evidence in case["evidence"]:
            if evidence["evidence_id"] == "e-curr":
                evidence["location"] = page_evidence(
                    "e-curr",
                    "c-curr",
                    PAGE1,
                    1,
                    "Affiliation: Unit Alpha",
                    ("author", "a1"),
                    PUBLICATION_DATE,
                )["location"]
                evidence["quote"] = "Affiliation: Unit Alpha"
                evidence["applicable_on"] = PUBLICATION_DATE
        self.write_case(case)
        _, document = self.document()
        current = self.claim(document, "c-curr")
        self.assertEqual(current["conclusion"], "unverified")
        self.assertEqual(
            current["conclusion_reasons"], ["support_unsuitable"]
        )
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-curr"
        ][0]
        self.assertEqual(evidence["location_status"], "located")
        self.assertFalse(evidence["source_suitable"])
        self.assertFalse(evidence["time_suitable"])

        case = base_case(self.root)
        case["evidence"][1]["applicable_on"] = "2025-01-01"
        self.write_case(case)
        _, document = self.document()
        self.assertEqual(
            self.claim(document, "c-curr")["conclusion"], "unverified"
        )
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-curr"
        ][0]
        self.assertTrue(evidence["location_status"] == "located")
        self.assertFalse(evidence["time_suitable"])

    def test_observation_before_applicable_date_is_unsuitable(self):
        source = json.loads(
            (self.root / "aff.json").read_text(encoding="utf-8")
        )
        source["observed_on"] = "2026-11-24"
        self.write_json("aff.json", source)
        case = self.refresh_digests(base_case(self.root))
        self.write_case(case)

        _, document = self.document()
        claim = self.claim(document, "c-curr")
        self.assertEqual(claim["conclusion"], "unverified")
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-curr"
        ][0]
        self.assertTrue(evidence["location_status"] == "located")
        self.assertFalse(evidence["time_suitable"])

    def test_contradiction_stays_conflict_after_adjudication(self):
        case = base_case(self.root)
        case["evidence"].append(
            page_evidence(
                "e-auth-oppose",
                "c-auth",
                PAGE1,
                1,
                "Bob Sample",
                ("author", "a1"),
                PUBLICATION_DATE,
                stance="oppose",
            )
        )
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-auth")
        self.assertEqual(claim["conclusion"], "conflict")
        self.assertIn("conflicting_evidence", claim["conclusion_reasons"])
        self.assertEqual(document["summary"]["conflict"], 1)

        self.confirm_all(document)
        result, reviewed = self.document(review="review.json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            self.claim(reviewed, "c-auth")["conclusion"], "conflict"
        )
        self.assertEqual(
            self.claim(reviewed, "c-auth")["adjudication"], "confirm"
        )

    def test_unlocated_oppose_blocks_confirmation(self):
        case = base_case(self.root)
        oppose = page_evidence(
            "e-corr-oppose",
            "c-corr",
            PAGE1,
            1,
            "Bob Sample",
            ("author", "a1"),
            PUBLICATION_DATE,
            stance="oppose",
        )
        oppose["quote"] = "not on the page"
        case["evidence"].append(oppose)
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-corr")
        self.assertEqual(claim["conclusion"], "review_pending")
        self.assertIn("oppose_unlocated", claim["conclusion_reasons"])
        self.assertIn("evidence_gap", document["status_reasons"])

        self.confirm_all(document)
        _, reviewed = self.document(review="review.json")
        self.assertEqual(
            self.claim(reviewed, "c-corr")["conclusion"],
            "review_pending",
        )

    def test_name_only_oppose_requires_disambiguation(self):
        case = base_case(self.root)
        case["evidence"].append(
            page_evidence(
                "e-corr-name-only",
                "c-corr",
                PAGE1,
                1,
                "Bob Sample",
                ("author", "a1"),
                PUBLICATION_DATE,
                stance="oppose",
                basis="name_only",
            )
        )
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-corr")
        self.assertEqual(claim["conclusion"], "review_pending")
        self.assertIn("oppose_ambiguous", claim["conclusion_reasons"])
        self.assertNotIn("oppose_unlocated", claim["conclusion_reasons"])
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-corr-name-only"
        ][0]
        self.assertEqual(evidence["location_status"], "located")
        self.assertTrue(evidence["identity_suitable"])
        self.assertTrue(evidence["time_suitable"])
        self.assertFalse(evidence["usable_oppose"])

        self.confirm_all(document)
        _, reviewed = self.document(review="review.json")
        self.assertEqual(
            self.claim(reviewed, "c-corr")["conclusion"],
            "review_pending",
        )
        self.assertIn(
            "oppose_ambiguous",
            self.claim(reviewed, "c-corr")["conclusion_reasons"],
        )

    def test_wrong_subject_or_date_oppose_is_not_pending(self):
        case = base_case(self.root)
        case["evidence"].extend(
            [
                page_evidence(
                    "e-oppose-other-author",
                    "c-corr",
                    PAGE1,
                    1,
                    "Bob Sample",
                    ("author", "a2"),
                    PUBLICATION_DATE,
                    stance="oppose",
                ),
                page_evidence(
                    "e-oppose-other-date",
                    "c-corr",
                    PAGE1,
                    1,
                    "Bob Sample",
                    ("author", "a1"),
                    "2023-01-01",
                    stance="oppose",
                ),
            ]
        )
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-corr")
        self.assertEqual(claim["conclusion"], "review_pending")
        self.assertNotIn(
            "oppose_ambiguous", claim["conclusion_reasons"]
        )
        self.assertNotIn(
            "oppose_unlocated", claim["conclusion_reasons"]
        )
        records = {
            item["evidence_id"]: item
            for item in document["evidence"]
            if item["claim_id"] == "c-corr"
        }
        self.assertFalse(
            records["e-oppose-other-author"]["identity_suitable"]
        )
        self.assertFalse(
            records["e-oppose-other-date"]["time_suitable"]
        )

    def test_reviewer_rejection_blocks_confirmation(self):
        _, document = self.document()
        self.write_review(
            [{"claim_id": "c-auth", "decision": "reject"}],
            case_sha256=document["case_sha256"],
        )
        _, reviewed = self.document(review="review.json")
        claim = self.claim(reviewed, "c-auth")
        self.assertEqual(claim["conclusion"], "unverified")
        self.assertIn("reviewer_rejected", claim["conclusion_reasons"])

    # -- domain extraction ------------------------------------------------

    def test_domain_values_must_appear_in_the_located_text(self):
        case = base_case(self.root)
        case["evidence"].append(
            page_evidence(
                "e-cat-wrong",
                "c-cat",
                PAGE2,
                2,
                "catalyst Pd/C",
                ("experiment", "e1"),
                PUBLICATION_DATE,
            )
        )
        case["claims"][5]["value"] = "99"
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-cat")
        self.assertEqual(claim["conclusion"], "unverified")
        self.assertEqual(
            claim["conclusion_reasons"], ["support_unsuitable"]
        )
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-cat"
        ][0]
        self.assertFalse(evidence["value_present"])

    def test_numeric_unit_must_appear_and_no_unit_conversion(self):
        case = base_case(self.root)
        for evidence in case["evidence"]:
            if evidence["evidence_id"] == "e-dft":
                evidence["quote"] = "cutoff energy 400"
                start, end = span(PAGE2, "cutoff energy 400")
                evidence["location"]["start"] = start
                evidence["location"]["end"] = end
        self.write_case(case)
        _, document = self.document()
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-dft"
        ][0]
        self.assertTrue(evidence["value_present"])
        self.assertFalse(evidence["unit_present"])
        self.assertFalse(evidence["content_suitable"])
        self.assertEqual(
            self.claim(document, "c-dft")["conclusion"], "unverified"
        )

        case = base_case(self.root)
        case["claims"][6]["unit"] = "meV"
        self.write_case(case)
        _, document = self.document()
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-dft"
        ][0]
        self.assertFalse(evidence["unit_present"])
        self.assertEqual(
            self.claim(document, "c-dft")["conclusion"], "unverified"
        )

    def test_typographic_gap_rules_are_literal(self):
        cases = [
            ("520 eV", "520", "eV", True, True),
            ("100 °C", "100", "°C", True, True),
            ("85 %", "85", "%", True, True),
            ("220 V", "220", "V", True, True),
            ("300　K", "300", "K", True, True),
            ("250\teV", "250", "eV", True, True),
            ("520 eV", "520", "eV", True, False),
            ("520 eV", "520", "eV", True, False),
            ("520\neV", "520", "eV", True, False),
            ("520\r\neV", "520", "eV", True, False),
            ("520 mV", "520", "eV", True, False),
            ("520 eV/atom", "520", "eV", True, False),
            ("520 eV", "520", "ＥＶ", True, False),
            ("1520 eV", "520", "eV", False, False),
            ("520 eV", "20", "eV", False, False),
            ("−100 °C", "100", "°C", False, False),
            ("１００ °C", "100", "°C", False, False),
        ]
        for text, value, unit, value_ok, unit_ok in cases:
            with self.subTest(
                text=text, value=value, unit=unit
            ):
                self.assertEqual(
                    rr._numeric_presence(text, value, unit),
                    (value_ok, unit_ok),
                )

    def test_typographic_spaces_support_domain_values(self):
        page2 = (
            "Group Gamma lists PI Alice Example. "
            "Sample S1 experiment E1 yields catalyst Pd/C "
            "at 100 °C, selectivity 95 %. "
            "DFT calculation CAL-1 uses functional PBE0 and "
            "cutoff energy 520 eV."
        )
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {"page": 2, "status": "ok", "text": page2},
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        for claim in case["claims"]:
            if claim["claim_id"] == "c-dft":
                claim["value"] = "520"
        case["claims"].append(
            {
                "claim_id": "c-temp",
                "type": "catalyst",
                "sample_id": "s1",
                "experiment_id": "e1",
                "field": "temperature",
                "value": "100",
                "unit": "°C",
            }
        )
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["evidence_id"] not in {"e-cat", "e-dft"}
        ]
        case["evidence"].extend(
            [
                page_evidence(
                    "e-cat",
                    "c-cat",
                    page2,
                    2,
                    "selectivity 95 %",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-dft",
                    "c-dft",
                    page2,
                    2,
                    "cutoff energy 520 eV",
                    ("calculation", "cal-1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-temp",
                    "c-temp",
                    page2,
                    2,
                    "100 °C",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
            ]
        )
        self.write_case(case)
        _, document = self.document()
        for claim_id in ("c-cat", "c-dft", "c-temp"):
            self.assertEqual(
                self.claim(document, claim_id)["conclusion"],
                "review_pending",
            )
        for evidence_id in ("e-cat", "e-dft", "e-temp"):
            record = [
                item
                for item in document["evidence"]
                if item["evidence_id"] == evidence_id
            ][0]
            self.assertTrue(record["value_present"])
            self.assertTrue(record["unit_present"])
            self.assertTrue(record["content_suitable"])
            self.assertIn(" ", record["located_text"])

    def test_numeric_literals_need_tokens_and_adjacent_units(self):
        text = (
            "selectivity 195 % and 95 mV; ratio % and 95.5 % "
            "and 95 %\n95\n%"
        )
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {"page": 2, "status": "ok", "text": text},
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["claim_id"] != "c-cat"
        ]
        case["evidence"].extend(
            [
                page_evidence(
                    "e-cat-195",
                    "c-cat",
                    text,
                    2,
                    "195 %",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-cat-split",
                    "c-cat",
                    text,
                    2,
                    "95 mV; ratio %",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-cat-decimal",
                    "c-cat",
                    text,
                    2,
                    "95.5 %",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-cat-ok",
                    "c-cat",
                    text,
                    2,
                    "95 %",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
            ]
        )
        ok = [
            item
            for item in case["evidence"]
            if item["evidence_id"] == "e-cat-ok"
        ][0]
        ok["location"]["start"] = text.rindex("95 %")
        ok["location"]["end"] = text.rindex("95 %") + len("95 %")
        newline = page_evidence(
            "e-cat-newline",
            "c-cat",
            text,
            2,
            "95",
            ("experiment", "e1"),
            PUBLICATION_DATE,
        )
        newline["location"]["start"] = text.rindex("95")
        newline["location"]["end"] = text.rindex("95") + 2
        case["evidence"].append(newline)
        self.write_case(case)

        _, document = self.document()
        records = {
            item["evidence_id"]: item
            for item in document["evidence"]
            if item["claim_id"] == "c-cat"
        }
        for evidence_id in ("e-cat-195", "e-cat-decimal"):
            self.assertFalse(records[evidence_id]["value_present"])
            self.assertFalse(records[evidence_id]["unit_present"])
            self.assertFalse(records[evidence_id]["usable_support"])
        self.assertTrue(records["e-cat-split"]["value_present"])
        self.assertFalse(records["e-cat-split"]["unit_present"])
        self.assertFalse(records["e-cat-split"]["usable_support"])
        self.assertTrue(records["e-cat-newline"]["value_present"])
        self.assertFalse(records["e-cat-newline"]["unit_present"])
        self.assertTrue(records["e-cat-ok"]["value_present"])
        self.assertTrue(records["e-cat-ok"]["unit_present"])
        self.assertTrue(records["e-cat-ok"]["usable_support"])
        self.assertEqual(
            self.claim(document, "c-cat")["conclusion"],
            "review_pending",
        )

    def test_unicode_minus_and_tight_unit_boundaries(self):
        text = "selectivity −95 % and 400eV"
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {"page": 2, "status": "ok", "text": text},
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["claim_id"] not in {"c-cat", "c-dft"}
        ]
        case["evidence"].extend(
            [
                page_evidence(
                    "e-cat-negative",
                    "c-cat",
                    text,
                    2,
                    "−95 %",
                    ("experiment", "e1"),
                    PUBLICATION_DATE,
                ),
                page_evidence(
                    "e-dft-tight",
                    "c-dft",
                    text,
                    2,
                    "400eV",
                    ("calculation", "cal-1"),
                    PUBLICATION_DATE,
                ),
            ]
        )
        self.write_case(case)
        _, document = self.document()
        negative = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-cat-negative"
        ][0]
        tight = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-dft-tight"
        ][0]
        self.assertFalse(negative["value_present"])
        self.assertFalse(negative["unit_present"])
        self.assertEqual(
            self.claim(document, "c-cat")["conclusion"], "unverified"
        )
        self.assertTrue(tight["value_present"])
        self.assertTrue(tight["unit_present"])
        self.assertTrue(tight["usable_support"])
        self.assertEqual(
            self.claim(document, "c-dft")["conclusion"],
            "review_pending",
        )

        for claim in case["claims"]:
            if claim["claim_id"] == "c-cat":
                claim["value"] = "−95"
        self.write_case(case)
        _, document = self.document()
        negative = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-cat-negative"
        ][0]
        self.assertTrue(negative["value_present"])
        self.assertTrue(negative["unit_present"])
        self.assertEqual(
            self.claim(document, "c-cat")["conclusion"],
            "review_pending",
        )

        for claim in case["claims"]:
            if claim["claim_id"] == "c-cat":
                claim["value"] = "-95"
        self.write_case(case)
        _, document = self.document()
        negative = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-cat-negative"
        ][0]
        self.assertFalse(negative["value_present"])
        self.assertEqual(
            self.claim(document, "c-cat")["conclusion"], "unverified"
        )

    def test_term_fields_also_require_complete_tokens(self):
        case = base_case(self.root)
        case["claims"].append(
            {
                "claim_id": "c-functional",
                "type": "dft",
                "calculation_id": "cal-1",
                "field": "functional",
                "value": "PBE",
                "unit": "functional",
            }
        )
        case["evidence"].append(
            page_evidence(
                "e-functional",
                "c-functional",
                PAGE2,
                2,
                "functional PBE0",
                ("calculation", "cal-1"),
                PUBLICATION_DATE,
            )
        )
        self.write_case(case)
        _, document = self.document()
        record = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-functional"
        ][0]
        self.assertFalse(record["value_present"])
        self.assertEqual(
            self.claim(document, "c-functional")["conclusion"],
            "unverified",
        )

        for claim in case["claims"]:
            if claim["claim_id"] == "c-functional":
                claim["value"] = "PBE0"
        self.write_case(case)
        _, document = self.document()
        record = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-functional"
        ][0]
        self.assertTrue(record["value_present"])
        self.assertEqual(
            self.claim(document, "c-functional")["conclusion"],
            "review_pending",
        )

    def test_competing_values_conflict_only_in_one_context(self):
        case = base_case(self.root)
        case["claims"].append(
            {
                "claim_id": "c-cat-2",
                "type": "catalyst",
                "sample_id": "s1",
                "experiment_id": "e1",
                "field": "selectivity",
                "value": "96",
                "unit": "%",
            }
        )
        case["evidence"].append(
            page_evidence(
                "e-cat-2",
                "c-cat-2",
                PAGE2,
                2,
                "selectivity 95 %",
                ("experiment", "e1"),
                PUBLICATION_DATE,
            )
        )
        case["claims"].append(
            {
                "claim_id": "c-cat-3",
                "type": "catalyst",
                "sample_id": "s1",
                "experiment_id": "e2",
                "field": "selectivity",
                "value": "96",
                "unit": "%",
            }
        )
        case["evidence"].append(
            page_evidence(
                "e-cat-3",
                "c-cat-3",
                PAGE2,
                2,
                "selectivity 95 %",
                ("experiment", "e2"),
                PUBLICATION_DATE,
            )
        )
        self.write_case(case)
        _, document = self.document()
        self.assertEqual(
            self.claim(document, "c-cat")["conclusion"], "conflict"
        )
        self.assertEqual(
            self.claim(document, "c-cat-2")["conclusion"], "conflict"
        )
        contexts = {
            context["context_id"]: context
            for context in document["contexts"]
        }
        self.assertTrue(contexts["catalyst:s1:e1:selectivity"]["conflict"])
        self.assertFalse(contexts["catalyst:s1:e2:selectivity"]["conflict"])
        self.assertEqual(document["summary"]["conflict"], 2)

    def test_unicode_locations_count_code_points(self):
        unicode_page = "A\U0001F600B 中文 80 C"
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": unicode_page},
                    {"page": 2, "status": "ok", "text": PAGE2},
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        case["claims"] = [
            {
                "claim_id": "c-cat",
                "type": "catalyst",
                "sample_id": "s1",
                "experiment_id": None,
                "field": "temperature",
                "value": "80",
                "unit": "C",
            }
        ]
        start, end = span(unicode_page, "\U0001F600B")
        case["evidence"] = [
            {
                "evidence_id": "e-emoji",
                "claim_id": "c-cat",
                "stance": "support",
                "direct": True,
                "location": {
                    "kind": "page",
                    "page": 1,
                    "start": start,
                    "end": end,
                },
                "identity": {
                    "kind": "sample",
                    "id": "s1",
                    "basis": "contextual",
                },
                "applicable_on": PUBLICATION_DATE,
                "quote": "\U0001F600B",
            }
        ]
        self.write_case(case)
        _, document = self.document()
        evidence = document["evidence"][0]
        self.assertEqual(evidence["located_text"], "\U0001F600B")
        self.assertEqual(evidence["location"]["start"], 1)
        self.assertEqual(evidence["location"]["end"], 3)
        self.assertTrue(evidence["value_present"] is False)
        self.assertEqual(
            self.claim(document, "c-cat")["conclusion"], "unverified"
        )

    # -- sources, coverage, and evidence independence --------------------

    def test_source_mapping_and_digest_errors(self):
        self.fixed_stderr(
            self.run_report(sources=("group.json",)), "source_missing"
        )

        self.write_json(
            "extra.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-extra",
                "kind": "registry",
                "provenance": "registry:extra",
                "observed_on": OBSERVED_ON,
                "fragments": [{"fragment_id": "f1", "text": "text"}],
            },
        )
        self.fixed_stderr(
            self.run_report(
                sources=("aff.json", "group.json", "extra.json")
            ),
            "source_unexpected",
        )

        self.write_json(
            "aff.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-aff",
                "kind": "affiliation_page",
                "provenance": "institution:changed",
                "observed_on": OBSERVED_ON,
                "fragments": [{"fragment_id": "f1", "text": AFF_TEXT}],
            },
        )
        self.fixed_stderr(self.run_report(), "source_mismatch")

        self.write_json(
            "aff.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-aff",
                "kind": "affiliation_page",
                "provenance": "institution:unit-alpha-directory",
                "observed_on": OBSERVED_ON,
                "fragments": [{"fragment_id": "f1", "text": AFF_TEXT}],
            },
        )
        case = self.refresh_digests(base_case(self.root))
        self.write_case(case)
        self.write("paper.pdf", b"%PDF-1.7\nother bytes\n")
        self.fixed_stderr(self.run_report(), "source_mismatch")

    def test_pages_and_pdf_cross_checks(self):
        case = base_case(self.root)
        case["pdf_sha256"] = "0" * 64
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "source_mismatch")

        case = base_case(self.root)
        case["pages_sha256"] = "1" * 64
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "source_mismatch")

        self.write("paper.pdf", b"not a pdf\n")
        self.fixed_stderr(self.run_report(), "pdf_signature_missing")

        self.write("paper.pdf", PDF_BYTES)
        pages = pages_document(
            [
                {"page": 1, "status": "ok", "text": PAGE1},
                {"page": 2, "status": "ok", "text": PAGE2},
            ],
            source=b"%PDF-1.7\nanother paper\n",
        )
        self.write_json("pages.json", pages)
        case = self.refresh_digests(base_case(self.root))
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "source_mismatch")

    def test_invalid_pages_document_is_a_fixed_diagnostic(self):
        self.write_json("pages.json", {"schema": "not-a-pages-document"})
        self.write_case(self.refresh_digests(base_case(self.root)))
        result = self.run_report()
        self.fixed_stderr(result, "invalid_pages")
        self.assertEqual(result.stdout, b"")

        self.write(
            "pages.json",
            json.dumps({"schema": rr._paper_text.PAGES_SCHEMA}).encode(
                "utf-8"
            ),
        )
        self.write_case(self.refresh_digests(base_case(self.root)))
        self.fixed_stderr(self.run_report(), "invalid_pages")

    def test_duplicate_relation_assertion_is_rejected(self):
        case = base_case(self.root)
        duplicate = dict(case["claims"][0])
        duplicate["claim_id"] = "c-auth-duplicate"
        case["claims"].append(duplicate)
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "invalid_case")

        for claim in case["claims"]:
            if claim["claim_id"] == "c-auth-duplicate":
                claim["unit_id"] = "u2"
        self.write_case(case)
        _, document = self.document()
        self.assertEqual(
            self.claim(document, "c-auth-duplicate")["conclusion"],
            "unverified",
        )

    def test_source_count_is_bounded_before_reads(self):
        names = [
            f"absent-{index}.json"
            for index in range(rr.MAX_SOURCES + 1)
        ]
        result = self.run_report(sources=tuple(names))
        self.fixed_stderr(result, "usage_error")
        self.assertEqual(result.stdout, b"")

    def test_page_coverage_states_are_reported_honestly(self):
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {"page": 2, "status": "blank"},
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["evidence_id"] != "e-cat"
        ]
        case["evidence"].append(
            {
                "evidence_id": "e-cat",
                "claim_id": "c-cat",
                "stance": "support",
                "direct": True,
                "location": {
                    "kind": "page",
                    "page": 2,
                    "start": 0,
                    "end": 5,
                },
                "identity": {
                    "kind": "experiment",
                    "id": "e1",
                    "basis": "explicit_id",
                },
                "applicable_on": PUBLICATION_DATE,
                "quote": "blank",
            }
        )
        self.write_case(case)
        _, document = self.document()
        coverage = document["coverage"]
        self.assertTrue(coverage["complete"])
        self.assertEqual(coverage["counts"]["blank"], 1)
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-cat"
        ][0]
        self.assertEqual(evidence["location_reason"], "blank_page")
        self.assertIn("evidence_gap", document["status_reasons"])
        self.assertNotIn("coverage_gap", document["status_reasons"])

        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {
                        "page": 2,
                        "status": "failed",
                        "reason": "no_text_layer",
                    },
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        case["page_count"] = 3
        self.write_case(case)
        _, document = self.document()
        self.assertFalse(document["coverage"]["complete"])
        self.assertEqual(
            [gap["page"] for gap in document["coverage"]["gaps"]],
            [2, 3],
        )
        self.assertIn("coverage_gap", document["status_reasons"])
        self.assertIn("evidence_gap", document["status_reasons"])

    def test_truncated_page_is_partial_and_locatable_prefix(self):
        text = "prefix only"
        self.write_json(
            "pages.json",
            pages_document(
                [
                    {"page": 1, "status": "ok", "text": PAGE1},
                    {"page": 2, "status": "truncated", "text": text},
                ]
            ),
        )
        case = self.refresh_digests(base_case(self.root))
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["evidence_id"] != "e-cat"
        ]
        start, end = span(text, "prefix")
        case["evidence"].append(
            {
                "evidence_id": "e-cat",
                "claim_id": "c-cat",
                "stance": "support",
                "direct": True,
                "location": {
                    "kind": "page",
                    "page": 2,
                    "start": start,
                    "end": end,
                },
                "identity": {
                    "kind": "experiment",
                    "id": "e1",
                    "basis": "explicit_id",
                },
                "applicable_on": PUBLICATION_DATE,
                "quote": "prefix",
            }
        )
        case["claims"][5]["value"] = "prefix"
        case["claims"][5]["unit"] = "words"
        self.write_case(case)
        _, document = self.document()
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-cat"
        ][0]
        self.assertEqual(evidence["location_status"], "located")
        self.assertEqual(evidence["page_status"], "truncated")
        self.assertIn("coverage_gap", document["status_reasons"])
        self.assertFalse(document["coverage"]["complete"])

    def test_duplicate_origin_is_not_independent_corroboration(self):
        case = base_case(self.root)
        case["evidence"].append(
            page_evidence(
                "e-auth-2",
                "c-auth",
                PAGE1,
                1,
                "Affiliation: Unit Alpha",
                ("author", "a1"),
                PUBLICATION_DATE,
            )
        )
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-auth")
        self.assertEqual(
            claim["evidence"]["independent_support_sources"], 1
        )
        self.assertFalse(
            claim["evidence"]["corroborated_independently"]
        )

        self.write_json(
            "group.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-group",
                "kind": "group_page",
                "provenance": "group:gamma-page",
                "observed_on": OBSERVED_ON,
                "fragments": [
                    {"fragment_id": "f1", "text": GROUP_PI_TEXT},
                    {"fragment_id": "f2", "text": GROUP_UNIT_TEXT},
                    {
                        "fragment_id": "f3",
                        "text": "Affiliation: Unit Alpha",
                    },
                ],
            },
        )
        case = self.refresh_digests(base_case(self.root))
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["evidence_id"] != "e-pi"
        ]
        case["evidence"].append(
            snapshot_evidence(
                "e-paper-copy",
                "c-auth",
                "src-group",
                "f3",
                "Affiliation: Unit Alpha",
                "Affiliation: Unit Alpha",
                ("author", "a1"),
                PUBLICATION_DATE,
            )
        )
        self.write_case(case)
        _, document = self.document()
        claim = self.claim(document, "c-auth")
        self.assertEqual(
            claim["evidence"]["independent_support_sources"], 1
        )

    def test_independent_sources_are_counted(self):
        case = base_case(self.root)
        case["evidence"].append(
            snapshot_evidence(
                "e-curr-2",
                "c-curr",
                "src-aff",
                "f1",
                AFF_TEXT,
                "Professor at Unit Alpha",
                ("author", "a1"),
                AS_OF,
            )
        )
        case["evidence"].append(
            page_evidence(
                "e-curr-3",
                "c-curr",
                PAGE1,
                1,
                "Affiliation: Unit Alpha",
                ("author", "a1"),
                PUBLICATION_DATE,
            )
        )
        self.write_case(case)
        _, document = self.document()
        evidence_records = [
            item
            for item in document["evidence"]
            if item["claim_id"] == "c-curr"
        ]
        self.assertGreaterEqual(len(evidence_records), 2)

        self.write_json(
            "registry.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-registry",
                "kind": "registry",
                "provenance": "registry:faculty-list",
                "observed_on": OBSERVED_ON,
                "fragments": [
                    {
                        "fragment_id": "f1",
                        "text": (
                            "Alice Example holds a current post "
                            "in Unit Alpha."
                        ),
                    }
                ],
            },
        )
        case = self.refresh_digests(base_case(self.root))
        case["sources"].append(
            {
                "source_id": "src-registry",
                "file_sha256": sha256(
                    (self.root / "registry.json").read_bytes()
                ),
            }
        )
        case["evidence"].append(
            snapshot_evidence(
                "e-curr-reg",
                "c-curr",
                "src-registry",
                "f1",
                "Alice Example holds a current post in Unit Alpha.",
                "current post in Unit Alpha",
                ("author", "a1"),
                AS_OF,
            )
        )
        self.write_case(case)
        _, document = self.document(
            sources=("aff.json", "group.json", "registry.json")
        )
        claim = self.claim(document, "c-curr")
        self.assertEqual(
            claim["evidence"]["independent_support_sources"], 2
        )
        self.assertTrue(
            claim["evidence"]["corroborated_independently"]
        )

    # -- verification, adjudication, and diagnostics ---------------------

    def test_verify_detects_tampering_and_missing_candidate(self):
        result, _ = self.document()
        self.write("candidate.json", result.stdout)
        tampered = bytearray(result.stdout)
        tampered[-2] = ord(" ")
        self.write("candidate.json", bytes(tampered))
        verify = _support.run_cli(
            *self.verify_args(candidate="candidate.json")
        )
        self.fixed_stderr(verify, "candidate_mismatch")

        self.write("candidate.json", result.stdout[:-1])
        verify = _support.run_cli(
            *self.verify_args(candidate="candidate.json")
        )
        self.fixed_stderr(verify, "candidate_mismatch")

        (self.root / "candidate.json").unlink()
        verify = _support.run_cli(
            *self.verify_args(candidate="candidate.json")
        )
        self.fixed_stderr(verify, "candidate_unreadable")

    def test_verify_rebuilds_from_changed_inputs(self):
        result, _ = self.document()
        self.write("candidate.json", result.stdout)
        case = base_case(self.root)
        case["paper"]["title"] = "Changed Synthetic Title"
        self.write_case(case)
        verify = _support.run_cli(
            *self.verify_args(candidate="candidate.json")
        )
        self.fixed_stderr(verify, "candidate_mismatch")

    def test_adjudication_binding_is_enforced(self):
        _, document = self.document()
        dev9_sha256 = binding_sha256(
            self.root, "rla-research-review-binding-v1"
        )
        self.assertEqual(dev9_sha256, DEV9_V1_CASE_SHA256)
        self.assertEqual(
            binding_sha256(self.root, rr.BINDING_VERSION),
            document["case_sha256"],
        )
        self.assertNotEqual(dev9_sha256, document["case_sha256"])
        self.write_review(
            [{"claim_id": "c-auth", "decision": "confirm"}],
            case_sha256=dev9_sha256,
        )
        self.fixed_stderr(
            self.run_report(review="review.json"),
            "adjudication_mismatch",
        )

        self.write_review(
            [{"claim_id": "c-auth", "decision": "confirm"}],
            case_sha256="f" * 64,
        )
        self.fixed_stderr(
            self.run_report(review="review.json"),
            "adjudication_mismatch",
        )

        self.write_review(
            [{"claim_id": "c-missing", "decision": "confirm"}],
            case_sha256=document["case_sha256"],
        )
        self.fixed_stderr(
            self.run_report(review="review.json"),
            "invalid_adjudication",
        )

        self.write_review(
            [
                {"claim_id": "c-auth", "decision": "confirm"},
                {"claim_id": "c-auth", "decision": "reject"},
            ],
            case_sha256=document["case_sha256"],
        )
        self.fixed_stderr(
            self.run_report(review="review.json"),
            "invalid_adjudication",
        )

        self.write_json(
            "review.json",
            {
                "schema": rr.ADJUDICATION_SCHEMA,
                "case_sha256": document["case_sha256"],
                "reviewer": "",
                "reviewed_on": AS_OF,
                "decisions": [],
            },
        )
        self.fixed_stderr(
            self.run_report(review="review.json"),
            "invalid_adjudication",
        )

    def test_confirm_without_usable_support_stays_unverified(self):
        case = base_case(self.root)
        case["evidence"] = [
            evidence
            for evidence in case["evidence"]
            if evidence["claim_id"] != "c-auth"
        ]
        self.write_case(case)
        _, document = self.document()
        self.write_review(
            [{"claim_id": "c-auth", "decision": "confirm"}],
            case_sha256=document["case_sha256"],
        )
        _, reviewed = self.document(review="review.json")
        claim = self.claim(reviewed, "c-auth")
        self.assertEqual(claim["conclusion"], "unverified")
        self.assertEqual(claim["adjudication"], "confirm")

    def test_invalid_types_duplicates_and_unknown_fields(self):
        cases = []

        case = base_case(self.root)
        case["page_count"] = True
        cases.append(case)

        case = base_case(self.root)
        case["paper"]["publication_date"] = "2024-13-40"
        cases.append(case)

        case = base_case(self.root)
        case["claims"].append(dict(case["claims"][0]))
        cases.append(case)

        case = base_case(self.root)
        case["authors"].append(dict(case["authors"][0]))
        cases.append(case)

        case = base_case(self.root)
        case["evidence"][0]["claim_id"] = "c-missing"
        cases.append(case)

        case = base_case(self.root)
        case["unexpected"] = 1
        cases.append(case)

        for case in cases:
            with self.subTest(case=case):
                self.write_case(case)
                self.fixed_stderr(self.run_report(), "invalid_case")

        self.write_case(base_case(self.root))
        self.write(
            "case.json",
            b'{"schema":"' + rr.CASE_SCHEMA.encode("ascii")
            + b'","schema":"again"}',
        )
        self.fixed_stderr(self.run_report(), "invalid_json")

    def test_quote_and_fragment_bounds(self):
        case = base_case(self.root)
        case["evidence"][0]["quote"] = "x" * (rr.MAX_QUOTE_CHARS + 1)
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "invalid_case")

        case = base_case(self.root)
        case["evidence"].append(
            {
                "evidence_id": "e-dangling",
                "claim_id": "c-corr",
                "stance": "clue",
                "direct": False,
                "location": {
                    "kind": "snapshot",
                    "source_id": "src-aff",
                    "fragment_id": "f-missing",
                    "start": 0,
                    "end": 4,
                },
                "identity": {
                    "kind": "author",
                    "id": "a1",
                    "basis": "name_only",
                },
                "applicable_on": AS_OF,
                "quote": "text",
            }
        )
        self.write_case(case)
        _, document = self.document()
        evidence = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-dangling"
        ][0]
        self.assertEqual(evidence["location_reason"], "fragment_missing")
        self.assertIn("evidence_gap", document["status_reasons"])

    def test_usage_and_file_boundaries(self):
        alias = _support.run_cli(
            "research-review",
            "report",
            "--root",
            str(self.root),
            "--pdf",
            "paper.pdf",
            "--pages",
            "pages.json",
            "--case",
            "case.json",
            "--source",
            "CASE.JSON",
        )
        self.fixed_stderr(alias, "usage_error")

        for name in ("..\\paper.pdf", "sub/paper.pdf", "CON", ""):
            result = _support.run_cli(
                "research-review",
                "report",
                "--root",
                str(self.root),
                "--pdf",
                name,
                "--pages",
                "pages.json",
                "--case",
                "case.json",
            )
            self.fixed_stderr(result, "usage_error")

        result, _ = self.document()
        self.write("candidate.json", result.stdout)
        same = _support.run_cli(
            *self.verify_args(candidate="case.json")
        )
        self.fixed_stderr(same, "usage_error")

        unknown = _support.run_cli("research-review", "unknown")
        self.fixed_stderr(unknown, "usage_error")

        relative = _support.run_cli(
            "research-review",
            "report",
            "--root",
            "relative-root",
            "--pdf",
            "paper.pdf",
            "--pages",
            "pages.json",
            "--case",
            "case.json",
        )
        self.fixed_stderr(relative, "usage_error")

    def test_input_size_and_invalid_source_documents(self):
        self.write("pages.json", b"{" + b" " * (1024 * 1024))
        self.fixed_stderr(self.run_report(), "input_too_large")

        self.write(
            "pages.json",
            json.dumps(
                pages_document(
                    [
                        {"page": 1, "status": "ok", "text": PAGE1},
                        {"page": 2, "status": "ok", "text": PAGE2},
                    ]
                ),
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        self.write_json(
            "aff.json",
            {
                "schema": rr.SOURCE_SCHEMA,
                "source_id": "src-wrong",
                "kind": "affiliation_page",
                "provenance": "institution:unit-alpha-directory",
                "observed_on": OBSERVED_ON,
                "fragments": [{"fragment_id": "f1", "text": AFF_TEXT}],
            },
        )
        case = self.refresh_digests(base_case(self.root))
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "source_unexpected")

    def test_help_is_available(self):
        result = _support.run_cli("research-review", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertIn(b"research-review", result.stdout)

        root_help = _support.run_cli("--help")
        self.assertEqual(root_help.returncode, 0)
        self.assertIn(b"research-review", root_help.stdout)

    # -- pure contract checks --------------------------------------------

    def test_canonical_json_and_binding_are_deterministic(self):
        value = {"b": "中文", "a": [1, None]}
        self.assertEqual(
            rr.canonical_bytes(value), rr.canonical_bytes(value)
        )
        payload = rr.json_bytes(value)
        self.assertTrue(payload.endswith(b"\n"))
        self.assertNotIn(b"\r", payload)
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertLess(payload.index(b'"a"'), payload.index(b'"b"'))

    def test_supported_identity_kinds_are_fixed(self):
        self.assertEqual(
            rr.IDENTITY_KINDS,
            ("author", "group", "sample", "experiment", "calculation"),
        )
        case = base_case(self.root)
        case["evidence"][0]["identity"]["kind"] = "unit"
        self.write_case(case)
        self.fixed_stderr(self.run_report(), "invalid_case")

    def test_digest_only_quote_is_accepted(self):
        case = base_case(self.root)
        evidence = case["evidence"][0]
        evidence.pop("quote")
        evidence["quote_sha256"] = sha256(
            "Affiliation: Unit Alpha".encode("utf-8")
        )
        self.write_case(case)
        _, document = self.document()
        record = [
            item
            for item in document["evidence"]
            if item["evidence_id"] == "e-auth"
        ][0]
        self.assertEqual(record["location_status"], "located")
        self.assertIsNone(record["declared_quote"])
        self.assertEqual(
            record["located_text"], "Affiliation: Unit Alpha"
        )
        self.assertEqual(
            self.claim(document, "c-auth")["conclusion"],
            "review_pending",
        )


if __name__ == "__main__":
    unittest.main()
