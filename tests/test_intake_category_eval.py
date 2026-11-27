"""Synthetic-only tests for the offline category evaluator."""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import unittest
from unittest import mock

import _support  # noqa: F401

from rla import _intake_candidate, _intake_category_eval as evaluation
from rla import _intake_cli, _strict_json


RULES = {
    "kind": evaluation.RULES_KIND,
    "schema_version": 1,
    "categories": [
        {
            "key": "method",
            "p2_name": "理论与方法",
            "terms": [
                {"key": "cat", "phrase": "cat"},
                {"key": "model", "phrase": "density model"},
            ],
        },
        {
            "key": "evidence",
            "p2_name": "实验与证据",
            "terms": [{"key": "probe", "phrase": "probe"}],
        },
    ],
}

GROUPS = {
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
    "C": [
        ("c1", "ＣＡＴ cat", "Cat", ["density model", "density model"], "cat", ["method"]),
        ("c2", "probe and density-model", "probe", ["cat"], "", ["evidence", "method"]),
        ("c3", "catalysis", "", ["density", "model"], "probe", []),
    ],
}


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _rules_bytes(value=None) -> bytes:
    return _strict_json.json_bytes(RULES if value is None else value)


def _benchmark_value(group="A", *, rules_sha256=None, gold_rows=None):
    rules_payload = _rules_bytes()
    digest = _sha256(rules_payload) if rules_sha256 is None else rules_sha256
    rows = GROUPS[group]
    if gold_rows is not None:
        rows = [(*row[:5], gold) for row, gold in zip(rows, gold_rows, strict=True)]
    return {
        "kind": evaluation.BENCHMARK_KIND,
        "schema_version": 1,
        "evidence_kind": "synthetic",
        "split": "held_out",
        "rules_sha256": digest,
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


def _benchmark_bytes(group="A", **kwargs) -> bytes:
    return _strict_json.json_bytes(_benchmark_value(group, **kwargs))


class CategoryEvalFixtureTests(unittest.TestCase):
    def test_twelve_frozen_byte_truths_and_legacy_p2_anchor(self):
        rules_payload = _rules_bytes()
        self.assertEqual((len(rules_payload), _sha256(rules_payload)), (510, "37d333f3bb9c63dd2a5e1888ed54e0d2c5c68ae3788e3452719f8d59e9b8753b"))

        truths = {
            "A": (
                (897, "3c1e180cba7f020f98729fa8a6883236bcdc6d9461674366ce1a949d86d5449d"),
                (2496, "96ad6343450f2f03684c41291cd592ec77e2ecc6c7c749105a49fd35e58b8fa2"),
                (324, "e0ac1f221a666203b31503e06f8ea37ac2cb3b29122ce9b513c4a2017eef3910"),
            ),
            "B": (
                (885, "4da3cb5237ece87d91db1eabd37d79b08a8d580c2216383283420d5d47c29e1f"),
                (2645, "f7b6d84e6e92bf6ae2b966bed73b1e8224dce5e378f29105690ae3e44703cb7b"),
                (337, "004ca68b9bc7f90b4f2bae518b4fbe9d8ccf589cd23dc21820d1436ba719d7e8"),
            ),
            "C": (
                # The supplied C tuple hashes to ...8fca...; the handoff's
                # benchmark digest has the adjacent c/f transposed, while its
                # report digest matches this tuple-derived raw input hash.
                (873, "704aafadc0bc551aa36e0acc8fca9f2675391a36a38c05742eb639f61f3056bf"),
                (2890, "8a053e948059f3d403a3ca0418bd643f9eafd517357211a5fe9c622f30ce5475"),
                (337, "15b46e3f1fa1f7765e8de51060cd96aa20e09124de32c21efd9b7e1ed9e55d88"),
            ),
        }
        for group, (benchmark_truth, report_truth, receipt_truth) in truths.items():
            with self.subTest(group=group):
                benchmark_payload = _benchmark_bytes(group)
                report, report_payload = evaluation.parse_and_evaluate(
                    rules_payload, benchmark_payload
                )
                receipt = evaluation.verification_receipt(
                    report, report_payload, len(report_payload)
                )
                self.assertEqual((len(benchmark_payload), _sha256(benchmark_payload)), benchmark_truth)
                self.assertEqual((len(report_payload), _sha256(report_payload)), report_truth)
                self.assertEqual((len(receipt), _sha256(receipt)), receipt_truth)

        report_c, _ = evaluation.parse_and_evaluate(
            rules_payload, _benchmark_bytes("C")
        )
        samples_payload = _strict_json.json_bytes(report_c["samples"])
        self.assertEqual((len(samples_payload), _sha256(samples_payload)), (1491, "62150d00e6a9368e14446b31228087685ed65e5f3d9817d81e17a5f6a6e3af93"))

        legacy = _intake_candidate.scan_candidate(
            doi="10.1/category-eval",
            version_kind="published",
            labels=("ＡＩ", "ai "),
            categories=(
                {"name": "AI", "labels": ("machine learning",)},
                {"name": "Other"},
            ),
        )
        legacy_payload = _intake_cli._json_bytes(legacy)
        self.assertEqual((len(legacy_payload), _sha256(legacy_payload)), (3373, "2347decb4a2240173eb43b325f9b5a22a67eae114375119cffb0b94e5af40500"))

    def test_report_contract_metrics_order_and_privacy(self):
        rules_payload = _rules_bytes()
        report, payload = evaluation.parse_and_evaluate(
            rules_payload, _benchmark_bytes("A")
        )
        self.assertEqual(
            set(report),
            {
                "kind", "schema_version", "evidence_kind", "split", "rules_sha256",
                "benchmark_sha256", "decision_boundary", "auto_write_authorized",
                "status", "blockers", "gates", "metrics", "per_category", "samples", "errors",
            },
        )
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["blockers"], [])
        self.assertFalse(report["auto_write_authorized"])
        self.assertEqual(report["decision_boundary"], "human_review_required")
        self.assertEqual([row["id"] for row in report["samples"]], ["a1", "a2", "a3", "a4"])
        self.assertEqual([row["category"] for row in report["per_category"]], ["evidence", "method"])
        self.assertEqual(
            report["metrics"],
            {
                "samples": 4, "exact": 4, "abstain": 1, "overlap_review": 1,
                "tp": 4, "fp": 0, "fn": 0, "precision_bp": 10000,
                "recall_bp": 10000, "f1_bp": 10000, "exact_bp": 10000,
                "abstain_bp": 2500, "overlap_bp": 2500,
            },
        )
        self.assertEqual(len(payload), 2496)
        for private_value in ("ＣＡＴ", "density model", "Probe", "a1 title"):
            self.assertNotIn(private_value.encode("utf-8"), payload)
        for row in report["samples"]:
            self.assertEqual(
                set(row), {"id", "state", "predicted", "candidates"}
            )
            for candidate in row["candidates"]:
                self.assertEqual(set(candidate), {"category", "score", "hits"})
                self.assertEqual(candidate["hits"], sorted(candidate["hits"], key=lambda hit: (hit["field"], hit["term"])))

        mismatch = evaluation.parse_and_evaluate(
            rules_payload, _benchmark_bytes("B")
        )[0]
        self.assertEqual(mismatch["status"], "attention_required")
        self.assertEqual(mismatch["blockers"], sorted(mismatch["blockers"]))
        self.assertEqual(
            set(mismatch["errors"][0]), {"id", "missing", "extra"}
        )

    def test_empty_benchmark_has_six_null_metrics_and_fixed_blockers(self):
        rules_payload = _rules_bytes()
        empty_benchmark = _benchmark_value("A")
        empty_benchmark["samples"] = []
        benchmark_payload = _strict_json.json_bytes(empty_benchmark)
        report, _ = evaluation.parse_and_evaluate(rules_payload, benchmark_payload)
        metrics = report["metrics"]
        for name in (
            "precision_bp", "recall_bp", "f1_bp", "exact_bp", "abstain_bp", "overlap_bp"
        ):
            self.assertIsNone(metrics[name], name)
        self.assertEqual(
            report["blockers"],
            ["category_without_gold", "sample_too_small", "undefined_metric"],
        )
        self.assertEqual(report["status"], "attention_required")

    def test_all_inclusive_metric_gate_boundaries_pass(self):
        rules_payload = _rules_bytes()
        value = _benchmark_value("A")
        value["samples"] = [
            {"id": "g1", "title": "cat", "abstract": "", "keywords": [], "journal": "", "gold": ["method"]},
            {"id": "g2", "title": "probe", "abstract": "", "keywords": [], "journal": "", "gold": ["evidence"]},
            {"id": "g3", "title": "cat probe", "abstract": "", "keywords": [], "journal": "", "gold": ["evidence", "method"]},
            {"id": "g4", "title": "probe", "abstract": "", "keywords": [], "journal": "", "gold": ["method"]},
        ]
        value["rules_sha256"] = _sha256(rules_payload)
        report, _ = evaluation.parse_and_evaluate(
            rules_payload, _strict_json.json_bytes(value)
        )
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["metrics"]["precision_bp"], 8000)
        self.assertEqual(report["metrics"]["recall_bp"], 8000)
        self.assertEqual(report["metrics"]["exact_bp"], 7500)

        overlap_boundary = _benchmark_value("A")
        overlap_boundary["samples"] = [
            {"id": "o1", "title": "cat", "abstract": "", "keywords": [], "journal": "", "gold": ["method"]},
            {"id": "o2", "title": "probe", "abstract": "", "keywords": [], "journal": "", "gold": ["evidence"]},
            {"id": "o3", "title": "cat probe", "abstract": "", "keywords": [], "journal": "", "gold": ["evidence", "method"]},
            {"id": "o4", "title": "cat probe", "abstract": "", "keywords": [], "journal": "", "gold": ["evidence", "method"]},
        ]
        overlap_boundary["rules_sha256"] = _sha256(rules_payload)
        overlap_report, _ = evaluation.parse_and_evaluate(
            rules_payload, _strict_json.json_bytes(overlap_boundary)
        )
        self.assertEqual(overlap_report["status"], "ready")
        self.assertEqual(overlap_report["metrics"]["overlap_bp"], 5000)

    def test_scorer_uses_only_four_fields_and_has_frozen_weights(self):
        rules, _ = evaluation.parse_rules(_rules_bytes())
        scorer = evaluation.make_scorer(rules["categories"])
        self.assertEqual(
            tuple(inspect.signature(scorer).parameters),
            ("title", "abstract", "keywords", "journal"),
        )
        candidates = scorer("ＣＡＴ cat cat", "cat", ["cat", "cat"], "cat")
        self.assertEqual(candidates[0]["category"], "method")
        cat_hit = next(
            candidate for candidate in candidates if candidate["category"] == "method"
        )
        self.assertEqual(cat_hit["score"], 10)
        self.assertEqual(
            cat_hit["hits"],
            [
                {"field": "abstract", "term": "cat"},
                {"field": "journal", "term": "cat"},
                {"field": "keywords", "term": "cat"},
                {"field": "title", "term": "cat"},
            ],
        )

        self.assertEqual(scorer("catalysis", "", [], ""), [])
        self.assertEqual(scorer("density-model", "", [], "")[0]["score"], 4)
        self.assertEqual(scorer("", "", ["density", "model"], ""), [])
        self.assertEqual(scorer("", "", ["density model", "density model"], "")[0]["score"], 3)

        self.assertEqual(scorer("", "", ["cat"], "")[0]["score"], 3)
        self.assertEqual(scorer("cat", "", [], "")[0]["score"], 4)
        self.assertEqual(scorer("cat", "", [], "cat")[0]["score"], 5)

    def test_all_44_gold_replacements_leave_predictions_unchanged(self):
        rules_payload = _rules_bytes()
        all_gold = ([], ["method"], ["evidence"], ["evidence", "method"])
        replacements = 0
        for group in GROUPS:
            original_benchmark = _benchmark_value(group)
            baseline, _ = evaluation.parse_and_evaluate(
                rules_payload, _strict_json.json_bytes(original_benchmark)
            )
            expected_predictions = baseline["samples"]
            for sample_index, original_sample in enumerate(original_benchmark["samples"]):
                alternatives = [gold for gold in all_gold if gold != original_sample["gold"]]
                alternatives.append(alternatives[0])
                for gold in alternatives:
                    changed = copy.deepcopy(original_benchmark)
                    changed["samples"][sample_index]["gold"] = gold
                    report, _ = evaluation.parse_and_evaluate(
                        rules_payload, _strict_json.json_bytes(changed)
                    )
                    self.assertEqual(report["samples"], expected_predictions)
                    replacements += 1
        self.assertEqual(replacements, 44)


class CategoryEvalValidationTests(unittest.TestCase):
    def assert_code(self, code, operation):
        with self.assertRaises(evaluation.CategoryEvalError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)

    def test_json_and_version_error_priority(self):
        malformed = (
            b"\xef\xbb\xbf{}",
            b"\xff",
            b'{"a":1,"a":2}',
            b'{"a":NaN}',
            b'{"a":Infinity}',
            b'{"a":"\\ud800"}',
        )
        for payload in malformed:
            with self.subTest(payload=payload):
                self.assert_code("invalid_json", lambda payload=payload: evaluation.parse_rules(payload))

        future = _strict_json.json_bytes(
            {"kind": evaluation.RULES_KIND, "schema_version": 2, "extra": 1}
        )
        self.assert_code("unsupported_version", lambda: evaluation.parse_rules(future))
        boolean_version = _strict_json.json_bytes(
            {"kind": evaluation.RULES_KIND, "schema_version": True, "categories": []}
        )
        self.assert_code("rules_invalid", lambda: evaluation.parse_rules(boolean_version))
        wrong_kind_version = _strict_json.json_bytes(
            {"kind": "other", "schema_version": 2, "categories": []}
        )
        self.assert_code("rules_invalid", lambda: evaluation.parse_rules(wrong_kind_version))
        self.assert_code(
            "rules_unreadable",
            lambda: evaluation.parse_rules(b" " * (evaluation.MAX_INPUT_BYTES + 1)),
        )

    def test_rules_exact_keys_normalization_uniqueness_and_limits(self):
        base = copy.deepcopy(RULES)
        cases = []
        value = copy.deepcopy(base); value["extra"] = 1; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["extra"] = 1; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["key"] = "Method"; cases.append(value)
        value = copy.deepcopy(base); value["categories"][1]["key"] = "method"; cases.append(value)
        value = copy.deepcopy(base); value["categories"][1]["p2_name"] = " 理论与方法 "; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["terms"][1]["key"] = "cat"; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["terms"][1]["phrase"] = "CAT"; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["p2_name"] = " \u00a0 "; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["terms"][0]["phrase"] = "cat\n"; cases.append(value)
        value = copy.deepcopy(base); value["categories"][0]["terms"][0]["phrase"] = "\u200e"; cases.append(value)
        for index, invalid in enumerate(cases):
            with self.subTest(index=index):
                self.assert_code("rules_invalid", lambda invalid=invalid: evaluation.parse_rules(_rules_bytes(invalid)))

        same_phrase_other_category = copy.deepcopy(base)
        same_phrase_other_category["categories"][1]["terms"][0]["phrase"] = "cat"
        evaluation.parse_rules(_rules_bytes(same_phrase_other_category))

        for count in (0, 17):
            invalid = copy.deepcopy(base)
            invalid["categories"] = invalid["categories"][:count] if count == 0 else invalid["categories"] * 9
            self.assert_code("rules_invalid", lambda invalid=invalid: evaluation.parse_rules(_rules_bytes(invalid)))

    def test_benchmark_gold_text_and_exact_key_validation(self):
        rules_payload = _rules_bytes()
        rules, _ = evaluation.parse_rules(rules_payload)
        base = _benchmark_value()
        mutations = (
            lambda value: value.update(extra=1),
            lambda value: value.update(evidence_kind="real"),
            lambda value: value.update(split="training"),
            lambda value: value["samples"][0].update(extra=1),
            lambda value: value["samples"][0].pop("gold"),
            lambda value: value["samples"][0].update(gold=None),
            lambda value: value["samples"][0].update(gold=["unknown"]),
            lambda value: value["samples"][0].update(gold=["method", "method"]),
            lambda value: value["samples"][0].update(id="Upper"),
            lambda value: value["samples"][1].update(id="a1"),
            lambda value: value["samples"][0].update(title="x\u2028y"),
            lambda value: value["samples"][0].update(keywords=["\u200e"]),
            lambda value: value["samples"][0].update(keywords=["\t\r\n"]),
        )
        for index, mutate in enumerate(mutations):
            value = copy.deepcopy(base)
            mutate(value)
            with self.subTest(index=index):
                self.assert_code(
                    "benchmark_invalid",
                    lambda value=value: evaluation.parse_benchmark(
                        _strict_json.json_bytes(value), rules["category_keys"]
                    ),
                )

        wrong_digest = _benchmark_bytes(rules_sha256="A" * 64)
        self.assert_code(
            "benchmark_invalid",
            lambda: evaluation.parse_benchmark(wrong_digest, rules["category_keys"]),
        )
        self.assert_code(
            "benchmark_unreadable",
            lambda: evaluation.parse_benchmark(
                b" " * (evaluation.MAX_INPUT_BYTES + 1), rules["category_keys"]
            ),
        )

    def test_digest_and_gold_validation_precede_derived_budget(self):
        rules_payload = _rules_bytes()
        oversized = _benchmark_value("A", rules_sha256="0" * 64)
        oversized["samples"] = [
            {
                "id": f"s{index:03d}", "title": "", "abstract": "x " * 1024,
                "keywords": [], "journal": "", "gold": [],
            }
            for index in range(65)
        ]
        payload = _strict_json.json_bytes(oversized)
        self.assert_code(
            "rules_digest_mismatch",
            lambda: evaluation.parse_and_evaluate(rules_payload, payload),
        )

        invalid_gold = _benchmark_value("A", rules_sha256="0" * 64)
        invalid_gold["samples"][0]["gold"] = ["missing"]
        self.assert_code(
            "benchmark_invalid",
            lambda: evaluation.parse_and_evaluate(
                rules_payload, _strict_json.json_bytes(invalid_gold)
            ),
        )

        over_budget = _benchmark_value("A")
        over_budget["samples"] = [
            {
                "id": f"s{index:03d}", "title": "", "abstract": "y " * 1024,
                "keywords": [], "journal": "", "gold": [],
            }
            for index in range(65)
        ]
        report_data = _strict_json.json_bytes(over_budget)
        self.assert_code(
            "evaluation_limit",
            lambda: evaluation.parse_and_evaluate(rules_payload, report_data),
        )

    def test_exact_derived_budget_edges(self):
        rules_payload = _rules_bytes()
        benchmark_payload = _benchmark_bytes("A")
        rules, rules_sha = evaluation.parse_rules(rules_payload)
        benchmark, benchmark_sha, _ = evaluation.parse_benchmark(
            benchmark_payload, rules["category_keys"]
        )
        evaluation.evaluate(
            rules,
            benchmark,
            rules_sha,
            benchmark_sha,
            token_count=evaluation.MAX_TOKEN_COUNT,
        )
        self.assert_code(
            "evaluation_limit",
            lambda: evaluation.evaluate(
                rules,
                benchmark,
                rules_sha,
                benchmark_sha,
                token_count=evaluation.MAX_TOKEN_COUNT + 1,
            ),
        )

        term_chars = [chr(0x4E00 + index) for index in range(64)]
        categories = [
            {
                "key": f"cat{group}",
                "p2_name": f"Category {group}",
                "terms": [
                    {"key": f"t{index:02d}", "phrase": term_chars[index]}
                    for index in range(group * 8, group * 8 + 8)
                ],
            }
            for group in range(8)
        ]
        dense_rules = {
            "kind": evaluation.RULES_KIND,
            "schema_version": 1,
            "categories": categories,
        }
        dense_rules_payload = _strict_json.json_bytes(dense_rules)
        dense_digest = _sha256(dense_rules_payload)
        all_terms = " ".join(term_chars)
        keyword_parts = [" ".join(term_chars[offset : offset + 16]) for offset in range(0, 64, 16)]
        samples = [
            {
                "id": f"s{index:03d}",
                "title": all_terms,
                "abstract": all_terms,
                "keywords": keyword_parts,
                "journal": all_terms,
                "gold": [],
            }
            for index in range(8)
        ]
        dense_benchmark = {
            "kind": evaluation.BENCHMARK_KIND,
            "schema_version": 1,
            "evidence_kind": "synthetic",
            "split": "held_out",
            "rules_sha256": dense_digest,
            "samples": samples,
        }
        dense_rules, dense_digest = evaluation.parse_rules(dense_rules_payload)
        dense_benchmark_payload = _strict_json.json_bytes(dense_benchmark)
        parsed_benchmark, benchmark_digest, token_count = evaluation.parse_benchmark(
            dense_benchmark_payload, dense_rules["category_keys"]
        )
        report, _ = evaluation.evaluate(
            dense_rules,
            parsed_benchmark,
            dense_digest,
            benchmark_digest,
            token_count=token_count,
        )
        self.assertEqual(sum(len(row["hits"]) for sample in report["samples"] for row in sample["candidates"]), 2048)

        dense_benchmark["samples"].append(
            {
                "id": "s008",
                "title": term_chars[0],
                "abstract": "",
                "keywords": [],
                "journal": "",
                "gold": [],
            }
        )
        over_benchmark_payload = _strict_json.json_bytes(dense_benchmark)
        parsed_over, over_sha, over_tokens = evaluation.parse_benchmark(
            over_benchmark_payload, dense_rules["category_keys"]
        )
        self.assert_code(
            "evaluation_limit",
            lambda: evaluation.evaluate(
                dense_rules,
                parsed_over,
                dense_digest,
                over_sha,
                token_count=over_tokens,
            ),
        )

        with mock.patch.object(
            evaluation._strict_json,
            "json_bytes",
            side_effect=lambda _: b"x" * evaluation.MAX_REPORT_BYTES,
        ):
            evaluation.evaluate(
                rules,
                benchmark,
                rules_sha,
                benchmark_sha,
                token_count=0,
            )
        with mock.patch.object(
            evaluation._strict_json,
            "json_bytes",
            side_effect=lambda _: b"x" * (evaluation.MAX_REPORT_BYTES + 1),
        ):
            self.assert_code(
                "evaluation_limit",
                lambda: evaluation.evaluate(
                    rules,
                    benchmark,
                    rules_sha,
                    benchmark_sha,
                    token_count=0,
                ),
            )


if __name__ == "__main__":
    unittest.main()
