"""Pure validation and deterministic reporting for offline P5 observations.

This module consumes one already selected ledger value and its original bytes.
It does not discover files, access services, or authorize workflow changes.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from typing import Any

from ._strict_json import json_bytes

LEDGER_KIND = "rla_workflow_observation_ledger"
REPORT_KIND = "rla_workflow_observation_report"
VERIFICATION_KIND = "rla_workflow_observation_verification"
SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 1024 * 1024

WORKFLOWS = frozenset(
    {
        "workbench_review",
        "intake_review",
        "paper_text_review",
        "research_review",
        "plugin_result_review",
        "checkpoint_review",
    }
)
METRIC_FIELDS = (
    "completed",
    "failed",
    "human_seconds",
    "corrections",
    "model_cost_micros",
)
_LEDGER_KEYS = frozenset(
    {
        "kind",
        "schema_version",
        "evidence_kind",
        "currency",
        "start_date",
        "closed_before",
        "workflows",
        "observations",
    }
)
_WORKFLOW_KEYS = frozenset({"workflow", "limits"})
_LIMIT_KEYS = frozenset(
    {
        "min_completed",
        "max_human_seconds_per_completed",
        "max_corrections_per_100_completed",
        "max_model_cost_micros",
    }
)
_OBSERVATION_KEYS = frozenset(
    {
        "date",
        "workflow",
        "completed",
        "failed",
        "human_seconds",
        "corrections",
        "cost_basis",
        "model_cost_micros",
    }
)
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class ContractError(ValueError):
    """A ledger violates v1 or names an unsupported schema version."""

    def __init__(self, code: str = "ledger_invalid") -> None:
        super().__init__(code)
        self.code = code


def _object(value: Any, keys: frozenset[str]) -> bool:
    return type(value) is dict and set(value) == keys


def _integer(value: Any, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _date(value: Any) -> date:
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise ContractError
    try:
        result = date.fromisoformat(value)
    except ValueError:
        raise ContractError from None
    if result.isoformat() != value:
        raise ContractError
    return result


def _validate_limits(value: Any) -> None:
    if value is None:
        return
    if not _object(value, _LIMIT_KEYS):
        raise ContractError
    if not _integer(value["min_completed"], 1, 14_000_000):
        raise ContractError
    if not _integer(
        value["max_human_seconds_per_completed"], 0, 1_209_600
    ):
        raise ContractError
    if not _integer(
        value["max_corrections_per_100_completed"], 0, 1_400_000_000
    ):
        raise ContractError
    if not _integer(value["max_model_cost_micros"], 0, 14_000_000_000_000):
        raise ContractError


def validate_ledger(value: Any) -> dict[str, Any]:
    """Validate and return one exact-shape workflow observation ledger."""

    if type(value) is not dict or value.get("kind") != LEDGER_KIND:
        raise ContractError

    version = value.get("schema_version")
    if type(version) is int and version != SCHEMA_VERSION:
        raise ContractError("unsupported_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise ContractError
    if not _object(value, _LEDGER_KEYS):
        raise ContractError

    if (
        not isinstance(value["evidence_kind"], str)
        or value["evidence_kind"] not in {"synthetic", "operator_declared"}
    ):
        raise ContractError
    if (
        not isinstance(value["currency"], str)
        or value["currency"] not in {"CNY", "USD"}
    ):
        raise ContractError

    start = _date(value["start_date"])
    try:
        end = start + timedelta(days=14)
    except OverflowError:
        raise ContractError from None
    closed_before = _date(value["closed_before"])
    if not start <= closed_before <= end:
        raise ContractError

    workflows = value["workflows"]
    if type(workflows) is not list or not 1 <= len(workflows) <= 6:
        raise ContractError
    workflow_names: set[str] = set()
    for item in workflows:
        if not _object(item, _WORKFLOW_KEYS):
            raise ContractError
        name = item["workflow"]
        if not isinstance(name, str) or name not in WORKFLOWS:
            raise ContractError
        if name in workflow_names:
            raise ContractError
        workflow_names.add(name)
        _validate_limits(item["limits"])

    observations = value["observations"]
    if (
        type(observations) is not list
        or len(observations) > 14 * len(workflow_names)
    ):
        raise ContractError

    seen: set[tuple[date, str]] = set()
    daily_human_seconds: dict[date, int] = {}
    for item in observations:
        if not _object(item, _OBSERVATION_KEYS):
            raise ContractError
        observed_date = _date(item["date"])
        workflow = item["workflow"]
        if (
            observed_date < start
            or observed_date >= closed_before
            or not isinstance(workflow, str)
            or workflow not in workflow_names
        ):
            raise ContractError
        identity = (observed_date, workflow)
        if identity in seen:
            raise ContractError
        seen.add(identity)

        if item["completed"] is not None and not _integer(
            item["completed"], 0, 1_000_000
        ):
            raise ContractError
        if item["failed"] is not None and not _integer(
            item["failed"], 0, 1_000_000
        ):
            raise ContractError
        if item["corrections"] is not None and not _integer(
            item["corrections"], 0, 1_000_000
        ):
            raise ContractError
        if item["human_seconds"] is not None:
            if not _integer(item["human_seconds"], 0, 86_400):
                raise ContractError
            daily_human_seconds[observed_date] = (
                daily_human_seconds.get(observed_date, 0)
                + item["human_seconds"]
            )
        basis = item["cost_basis"]
        cost = item["model_cost_micros"]
        if basis == "no_model":
            if type(cost) is not int or cost != 0:
                raise ContractError
        elif basis == "reported":
            if not _integer(cost, 0, 1_000_000_000_000):
                raise ContractError
        elif basis == "unknown":
            if cost is not None:
                raise ContractError
        else:
            raise ContractError

    if any(total > 86_400 for total in daily_human_seconds.values()):
        raise ContractError
    return value


def _metric(values: list[int | None], expected_cells: int) -> dict[str, Any]:
    known = [value for value in values if value is not None]
    known_sum = sum(known) if known else None
    complete = len(known) == expected_cells
    return {
        "expected_cells": expected_cells,
        "known_cells": len(known),
        "known_sum": known_sum,
        "total": known_sum if complete else None,
    }


def _metrics(
    observations: list[dict[str, Any]], expected_cells: int
) -> dict[str, dict[str, Any]]:
    return {
        field: _metric(
            [item[field] for item in observations], expected_cells
        )
        for field in METRIC_FIELDS
    }


def _days(start: date, stop: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((stop - start).days)]


def build_report(value: Any, ledger_bytes: bytes) -> dict[str, Any]:
    """Validate a ledger and build the deterministic report data structure."""

    ledger = validate_ledger(value)
    start = _date(ledger["start_date"])
    end = start + timedelta(days=14)
    closed_before = _date(ledger["closed_before"])
    observations = ledger["observations"]
    by_workflow: dict[str, list[dict[str, Any]]] = {
        item["workflow"]: [] for item in ledger["workflows"]
    }
    for item in observations:
        by_workflow[item["workflow"]].append(item)

    report_workflows: list[dict[str, Any]] = []
    all_metrics: list[dict[str, dict[str, Any]]] = []
    for declaration in sorted(ledger["workflows"], key=lambda item: item["workflow"]):
        name = declaration["workflow"]
        rows = sorted(by_workflow[name], key=lambda item: item["date"])
        rows_by_date = {_date(item["date"]): item for item in rows}
        observed_dates = sorted(rows_by_date)
        closed_dates = _days(start, closed_before)
        observed_set = set(observed_dates)
        missing_dates = [day for day in closed_dates if day not in observed_set]
        pending_dates = _days(closed_before, end)
        unknown_metrics = []
        for day in observed_dates:
            row = rows_by_date[day]
            unknown = sorted(
                field for field in METRIC_FIELDS if row[field] is None
            )
            if unknown:
                unknown_metrics.append(
                    {"date": day.isoformat(), "fields": unknown}
                )

        metrics = _metrics(rows, 14)
        all_metrics.append(metrics)
        limits = declaration["limits"]
        reasons: set[str] = set()
        if missing_dates:
            reasons.add("missing_days")
        if pending_dates:
            reasons.add("pending_days")
        if unknown_metrics:
            reasons.add("unknown_metrics")
        if limits is None:
            reasons.add("limits_missing")
        if (
            metrics["failed"]["known_sum"] is not None
            and metrics["failed"]["known_sum"] > 0
        ):
            reasons.add("failed_cases")
        if limits is not None:
            known_cost = metrics["model_cost_micros"]["known_sum"]
            if (
                known_cost is not None
                and known_cost > limits["max_model_cost_micros"]
            ):
                reasons.add("cost_over_limit")
            completed_total = metrics["completed"]["total"]
            if (
                completed_total is not None
                and completed_total < limits["min_completed"]
            ):
                reasons.add("sample_too_small")

            data_complete = all(
                metrics[field]["known_cells"] == 14 for field in METRIC_FIELDS
            )
            if (
                data_complete
                and completed_total is not None
                and completed_total >= limits["min_completed"]
            ):
                if metrics["human_seconds"]["total"] > (
                    completed_total
                    * limits["max_human_seconds_per_completed"]
                ):
                    reasons.add("time_over_limit")
                if 100 * metrics["corrections"]["total"] > (
                    completed_total
                    * limits["max_corrections_per_100_completed"]
                ):
                    reasons.add("corrections_over_limit")

        ordered_reasons = sorted(reasons)
        if reasons & {
            "failed_cases",
            "cost_over_limit",
            "time_over_limit",
            "corrections_over_limit",
        }:
            assessment = "review_required"
        elif reasons:
            assessment = "insufficient_evidence"
        else:
            assessment = "within_limits"
        report_workflows.append(
            {
                "workflow": name,
                "limits": limits,
                "coverage": {
                    "observed_days": [day.isoformat() for day in observed_dates],
                    "missing_days": [day.isoformat() for day in missing_dates],
                    "pending_days": [day.isoformat() for day in pending_dates],
                    "unknown_metrics": unknown_metrics,
                },
                "metrics": metrics,
                "assessment": assessment,
                "reasons": ordered_reasons,
            }
        )

    totals = {
        field: _metric(
            [
                item[field]
                for workflow_rows in by_workflow.values()
                for item in workflow_rows
            ],
            14 * len(by_workflow),
        )
        for field in METRIC_FIELDS
    }
    complete = all(
        metrics[field]["known_cells"] == 14
        for metrics in all_metrics
        for field in METRIC_FIELDS
    )
    return {
        "kind": REPORT_KIND,
        "schema_version": SCHEMA_VERSION,
        "evidence_kind": ledger["evidence_kind"],
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        "currency": ledger["currency"],
        "start_date": ledger["start_date"],
        "end_exclusive": end.isoformat(),
        "closed_before": ledger["closed_before"],
        "status": "complete" if complete else "partial",
        "workflows": report_workflows,
        "totals": totals,
    }


def report_bytes(value: Any, ledger_bytes: bytes) -> bytes:
    """Validate and render a report in the shared deterministic byte form."""

    return json_bytes(build_report(value, ledger_bytes))


def verification_receipt(
    report: dict[str, Any], expected_report: bytes
) -> dict[str, Any]:
    """Build the fixed receipt for a byte-matched deterministic report."""

    return {
        "kind": VERIFICATION_KIND,
        "schema_version": SCHEMA_VERSION,
        "status": "matched",
        "evidence_kind": report["evidence_kind"],
        "ledger_sha256": report["ledger_sha256"],
        "report_sha256": hashlib.sha256(expected_report).hexdigest(),
        "report_status": report["status"],
    }
