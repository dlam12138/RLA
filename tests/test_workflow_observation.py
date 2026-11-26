"""Synthetic-only tests for the offline P5 workflow observation contract."""

from __future__ import annotations

import copy
import hashlib
import unittest
from datetime import date, timedelta

import _support  # noqa: F401 - selects the source tree for isolated tests

from rla import _audit, _strict_json
from rla import _workflow_observation as wo

LIMITS = {
    "min_completed": 2,
    "max_human_seconds_per_completed": 120,
    "max_corrections_per_100_completed": 50,
    "max_model_cost_micros": 250_000,
}


def row(day: str, **overrides):
    value = {
        "date": day,
        "workflow": "intake_review",
        "completed": 0,
        "failed": 0,
        "human_seconds": 0,
        "corrections": 0,
        "cost_basis": "no_model",
        "model_cost_micros": 0,
    }
    value.update(overrides)
    return value


def ledger(*, limits=LIMITS, closed_before="2026-11-15", rows=None):
    return {
        "kind": wo.LEDGER_KIND,
        "schema_version": 1,
        "evidence_kind": "synthetic",
        "currency": "CNY",
        "start_date": "2026-11-01",
        "closed_before": closed_before,
        "workflows": [
            {"workflow": "intake_review", "limits": copy.deepcopy(limits)}
        ],
        "observations": (
            [row((date(2026, 11, 1) + timedelta(days=i)).isoformat())
             for i in range(14)]
            if rows is None
            else copy.deepcopy(rows)
        ),
    }


def sample_ledger():
    rows = [
        row(
            "2026-11-01",
            completed=2,
            human_seconds=240,
            corrections=1,
            cost_basis="reported",
            model_cost_micros=250_000,
        )
    ]
    rows.extend(
        row((date(2026, 11, 1) + timedelta(days=i)).isoformat())
        for i in range(1, 14)
    )
    return ledger(rows=rows)


def report_for(value):
    source = _strict_json.json_bytes(value)
    return wo.build_report(value, source)


class ExactSampleTests(unittest.TestCase):
    def test_hand_calculated_report_bytes_and_digests(self):
        value = sample_ledger()
        ledger_bytes = _strict_json.json_bytes(value)
        self.assertEqual(len(ledger_bytes), 3670)
        self.assertEqual(
            hashlib.sha256(ledger_bytes).hexdigest(),
            "0bba22f5db1f6b9827853c794e3636f0f7045dc409016fb6b482ce951a610f09",
        )

        report = wo.build_report(value, ledger_bytes)
        payload = _strict_json.json_bytes(report)
        self.assertEqual(len(payload), 2532)
        self.assertEqual(
            hashlib.sha256(payload).hexdigest(),
            "763ab53d7c69d264f9b6bbbcf17aea6f5b695c16df8fc5da1e5cac67d5c29de4",
        )
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["workflows"][0]["assessment"], "within_limits")
        self.assertEqual(report["workflows"][0]["reasons"], [])
        self.assertEqual(payload[-1:], b"\n")
        self.assertNotIn(b"\r", payload)
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(set(report), {
            "kind", "schema_version", "evidence_kind", "ledger_sha256",
            "currency", "start_date", "end_exclusive", "closed_before",
            "status", "workflows", "totals",
        })

    def test_report_and_receipt_shapes(self):
        value = sample_ledger()
        source = _strict_json.json_bytes(value)
        report = wo.build_report(value, source)
        payload = _strict_json.json_bytes(report)
        item = report["workflows"][0]
        self.assertEqual(
            set(item), {"workflow", "limits", "coverage", "metrics", "assessment", "reasons"}
        )
        self.assertEqual(
            set(item["coverage"]),
            {"observed_days", "missing_days", "pending_days", "unknown_metrics"},
        )
        for metrics in (item["metrics"], report["totals"]):
            self.assertEqual(set(metrics), set(wo.METRIC_FIELDS))
            for summary in metrics.values():
                self.assertEqual(
                    set(summary), {"expected_cells", "known_cells", "known_sum", "total"}
                )
        receipt = wo.verification_receipt(report, payload)
        self.assertEqual(
            set(receipt),
            {"kind", "schema_version", "status", "evidence_kind", "ledger_sha256", "report_sha256", "report_status"},
        )
        self.assertEqual(receipt["report_sha256"], hashlib.sha256(payload).hexdigest())


class LedgerContractTests(unittest.TestCase):
    def assert_invalid(self, value, code="ledger_invalid"):
        with self.assertRaises(wo.ContractError) as caught:
            wo.validate_ledger(value)
        self.assertEqual(caught.exception.code, code)

    def test_exact_top_level_keys_and_schema_version_priority(self):
        extra = ledger()
        extra["other"] = 1
        self.assert_invalid(extra)
        missing = ledger()
        del missing["currency"]
        self.assert_invalid(missing)
        wrong_kind = ledger()
        wrong_kind["kind"] = "other"
        self.assert_invalid(wrong_kind)
        for version in (0, -1, 2, 999):
            value = ledger()
            value["schema_version"] = version
            self.assert_invalid(value, "unsupported_version")
        for version in (None, True, False, 1.0, 1e2, "1"):
            value = ledger()
            value["schema_version"] = version
            self.assert_invalid(value)

    def test_evidence_currency_and_ascii_dates(self):
        for field, bad in (
            ("evidence_kind", "unverified"),
            ("evidence_kind", []),
            ("currency", "EUR"),
            ("currency", []),
            ("start_date", "２０２６-11-01"),
            ("start_date", "2026-02-29"),
            ("start_date", "2026-1-01"),
            ("closed_before", "2026-10-31"),
            ("closed_before", "2026-11-16"),
        ):
            with self.subTest(field=field, value=bad):
                value = ledger()
                value[field] = bad
                self.assert_invalid(value)
        overflow = ledger()
        overflow["start_date"] = "9999-12-20"
        overflow["closed_before"] = "9999-12-20"
        self.assert_invalid(overflow)
        accepted_end = ledger(closed_before="2026-11-15")
        wo.validate_ledger(accepted_end)
        accepted_start = ledger(closed_before="2026-11-01", rows=[])
        wo.validate_ledger(accepted_start)
        declared = ledger()
        declared["evidence_kind"] = "operator_declared"
        declared["currency"] = "USD"
        wo.validate_ledger(declared)

    def test_workflow_bounds_uniqueness_and_exact_keys(self):
        for workflows in ([], [ledger()["workflows"][0]] * 7):
            value = ledger()
            value["workflows"] = workflows
            self.assert_invalid(value)
        duplicate = ledger()
        duplicate["workflows"].append(copy.deepcopy(duplicate["workflows"][0]))
        self.assert_invalid(duplicate)
        bad_name = ledger()
        bad_name["workflows"][0]["workflow"] = "unknown"
        self.assert_invalid(bad_name)
        extra = ledger()
        extra["workflows"][0]["extra"] = 1
        self.assert_invalid(extra)
        missing = ledger()
        del missing["workflows"][0]["limits"]
        self.assert_invalid(missing)

    def test_limit_ranges_and_integer_types(self):
        invalid = (
            ("min_completed", 0), ("min_completed", 14_000_001),
            ("max_human_seconds_per_completed", -1),
            ("max_human_seconds_per_completed", 1_209_601),
            ("max_corrections_per_100_completed", -1),
            ("max_corrections_per_100_completed", 1_400_000_001),
            ("max_model_cost_micros", -1),
            ("max_model_cost_micros", 14_000_000_000_001),
            ("min_completed", True), ("min_completed", 1.0),
            ("max_model_cost_micros", 1e2),
        )
        for key, value_bad in invalid:
            with self.subTest(key=key, value=value_bad):
                value = ledger()
                value["workflows"][0]["limits"][key] = value_bad
                self.assert_invalid(value)
        for key in wo._LIMIT_KEYS:
            value = ledger()
            del value["workflows"][0]["limits"][key]
            self.assert_invalid(value)
        valid = ledger(limits=None)
        wo.validate_ledger(valid)

    def test_observation_shape_bounds_dates_and_identity(self):
        base = ledger()
        cases = []
        missing = ledger()
        del missing["observations"][0]["completed"]
        cases.append(missing)
        extra = ledger()
        extra["observations"][0]["extra"] = 1
        cases.append(extra)
        outside = ledger()
        outside["observations"][0]["date"] = "2026-11-15"
        cases.append(outside)
        undeclared = ledger()
        undeclared["observations"][0]["workflow"] = "research_review"
        cases.append(undeclared)
        duplicate = ledger()
        duplicate["observations"].append(copy.deepcopy(duplicate["observations"][0]))
        cases.append(duplicate)
        over_limit = ledger()
        over_limit["observations"].append(row("2026-11-01", workflow="checkpoint_review"))
        cases.append(over_limit)
        for index, value in enumerate(cases):
            with self.subTest(case=index):
                self.assert_invalid(value)
        self.assertEqual(len(base["observations"]), 14)

    def test_all_integer_metrics_reject_bool_float_and_out_of_range(self):
        ranges = {
            "completed": (0, 1_000_000),
            "failed": (0, 1_000_000),
            "corrections": (0, 1_000_000),
            "human_seconds": (0, 86_400),
        }
        for field, (minimum, maximum) in ranges.items():
            for bad in (True, False, 1.0, 1e2, -1, maximum + 1):
                with self.subTest(field=field, value=bad):
                    value = ledger()
                    value["observations"][0][field] = bad
                    self.assert_invalid(value)
            value = ledger()
            value["observations"][0][field] = minimum
            wo.validate_ledger(value)
            value["observations"][0][field] = maximum
            wo.validate_ledger(value)

    def test_cost_basis_combinations_and_daily_human_cap(self):
        bad_costs = (
            ("no_model", None), ("no_model", False), ("no_model", 1),
            ("reported", None), ("reported", -1),
            ("reported", 1_000_000_000_001), ("reported", True),
            ("reported", 1.0), ("unknown", 0), ("other", None),
        )
        for basis, amount in bad_costs:
            with self.subTest(basis=basis, amount=amount):
                value = ledger()
                value["observations"][0]["cost_basis"] = basis
                value["observations"][0]["model_cost_micros"] = amount
                self.assert_invalid(value)
        unknown = ledger()
        unknown["observations"][0]["cost_basis"] = "unknown"
        unknown["observations"][0]["model_cost_micros"] = None
        wo.validate_ledger(unknown)
        allowed_corrections = ledger()
        allowed_corrections["observations"][0]["corrections"] = 10
        wo.validate_ledger(allowed_corrections)
        day_sum = ledger()
        day_sum["workflows"].append(
            {"workflow": "research_review", "limits": None}
        )
        day_sum["observations"][0]["human_seconds"] = 86_400
        day_sum["observations"].append(
            row("2026-11-01", workflow="research_review", human_seconds=1)
        )
        self.assert_invalid(day_sum)


class ReportEvaluationTests(unittest.TestCase):
    def test_coverage_missing_pending_unknown_and_global_expected_cells(self):
        value = ledger(
            closed_before="2026-11-04",
            rows=[
                row("2026-11-01", completed=1),
                row("2026-11-03", completed=None),
            ],
        )
        report = report_for(value)
        item = report["workflows"][0]
        self.assertEqual(item["coverage"]["observed_days"], ["2026-11-01", "2026-11-03"])
        self.assertEqual(item["coverage"]["missing_days"], ["2026-11-02"])
        self.assertEqual(
            item["coverage"]["pending_days"],
            [f"2026-11-{day:02d}" for day in range(4, 15)],
        )
        self.assertEqual(
            item["coverage"]["unknown_metrics"],
            [{"date": "2026-11-03", "fields": ["completed"]}],
        )
        self.assertEqual(item["metrics"]["completed"], {
            "expected_cells": 14, "known_cells": 1, "known_sum": 1, "total": None
        })
        self.assertEqual(report["totals"]["completed"]["expected_cells"], 14)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(item["assessment"], "insufficient_evidence")

    def test_complete_metrics_require_all_fourteen_known_cells(self):
        value = ledger()
        report = report_for(value)
        self.assertEqual(report["status"], "complete")
        for metric in report["workflows"][0]["metrics"].values():
            self.assertEqual(metric["known_cells"], 14)
            self.assertEqual(metric["total"], metric["known_sum"])
        self.assertEqual(report["workflows"][0]["assessment"], "insufficient_evidence")
        self.assertEqual(report["workflows"][0]["reasons"], ["sample_too_small"])

    def test_multiple_workflows_sort_and_scale_global_expected_cells(self):
        value = ledger()
        value["workflows"].append(
            {"workflow": "research_review", "limits": None}
        )
        value["workflows"].reverse()
        value["observations"].extend(
            row(
                (date(2026, 11, 1) + timedelta(days=index)).isoformat(),
                workflow="research_review",
                completed=1,
            )
            for index in range(14)
        )
        report = report_for(value)
        self.assertEqual(
            [item["workflow"] for item in report["workflows"]],
            ["intake_review", "research_review"],
        )
        self.assertEqual(report["totals"]["completed"]["expected_cells"], 28)
        self.assertEqual(report["totals"]["completed"]["known_cells"], 28)
        self.assertEqual(report["totals"]["completed"]["total"], 14)

    def test_limits_use_exact_integer_thresholds_and_plus_one(self):
        exact = ledger()
        exact["observations"][0].update(
            completed=2, human_seconds=240, corrections=1,
            cost_basis="reported", model_cost_micros=250_000,
        )
        report = report_for(exact)
        self.assertEqual(report["workflows"][0]["assessment"], "within_limits")
        self.assertEqual(report["workflows"][0]["reasons"], [])

        too_much_time = copy.deepcopy(exact)
        too_much_time["observations"][0]["human_seconds"] = 241
        self.assertIn("time_over_limit", report_for(too_much_time)["workflows"][0]["reasons"])

        too_many_corrections = copy.deepcopy(exact)
        too_many_corrections["observations"][0]["corrections"] = 2
        self.assertIn(
            "corrections_over_limit",
            report_for(too_many_corrections)["workflows"][0]["reasons"],
        )

        too_much_cost = copy.deepcopy(exact)
        too_much_cost["observations"][0]["model_cost_micros"] = 250_001
        self.assertIn("cost_over_limit", report_for(too_much_cost)["workflows"][0]["reasons"])

    def test_failure_and_partial_cost_findings_are_immediate(self):
        failed = ledger(closed_before="2026-11-02", rows=[row("2026-11-01", failed=1)])
        item = report_for(failed)["workflows"][0]
        self.assertIn("failed_cases", item["reasons"])
        self.assertEqual(item["assessment"], "review_required")

        costly = ledger(
            closed_before="2026-11-02",
            rows=[row("2026-11-01", cost_basis="reported", model_cost_micros=250_001)],
        )
        item = report_for(costly)["workflows"][0]
        self.assertIn("cost_over_limit", item["reasons"])
        self.assertIn("pending_days", item["reasons"])
        self.assertEqual(item["assessment"], "review_required")

    def test_unknown_cost_zero_cost_and_missing_limits(self):
        zero = ledger(rows=[row("2026-11-01", cost_basis="reported", model_cost_micros=0)] + [
            row((date(2026, 11, 1) + timedelta(days=i)).isoformat())
            for i in range(1, 14)
        ])
        self.assertEqual(report_for(zero)["workflows"][0]["metrics"]["model_cost_micros"]["total"], 0)

        unknown = ledger()
        unknown["observations"][0]["cost_basis"] = "unknown"
        unknown["observations"][0]["model_cost_micros"] = None
        item = report_for(unknown)["workflows"][0]
        self.assertIsNone(item["metrics"]["model_cost_micros"]["total"])
        self.assertIn("unknown_metrics", item["reasons"])

        no_limits = ledger(limits=None)
        item = report_for(no_limits)["workflows"][0]
        self.assertIn("limits_missing", item["reasons"])
        self.assertEqual(item["assessment"], "insufficient_evidence")

    def test_small_sample_is_added_only_when_completed_total_is_complete(self):
        incomplete = ledger(closed_before="2026-11-02", rows=[row("2026-11-01", completed=0)])
        self.assertNotIn("sample_too_small", report_for(incomplete)["workflows"][0]["reasons"])
        complete = ledger()
        item = report_for(complete)["workflows"][0]
        self.assertIn("sample_too_small", item["reasons"])


class StrictJsonTests(unittest.TestCase):
    def test_strict_decoder_rejections_and_integer_literal_types(self):
        for payload in (
            b"\xef\xbb\xbf{}",
            b'{"a":1,"a":2}',
            b'{"a":1,"\\u0061":2}',
            b'{"x":"\\ud800"}',
            b'{"x":NaN}',
            b'{"x":Infinity}',
            b'{"x":-Infinity}',
            b"\xff",
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(_audit._InvalidJson):
                    _audit.decode_json(payload)
        for literal in ("true", "false", "1.0", "1e2", "1e999"):
            payload = (
                '{"completed":' + literal + "}"
            ).encode("ascii")
            decoded = _audit.decode_json(payload)
            value = ledger()
            value["observations"][0]["completed"] = decoded["completed"]
            with self.assertRaises(wo.ContractError):
                wo.validate_ledger(value)


if __name__ == "__main__":
    unittest.main()
