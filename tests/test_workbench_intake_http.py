"""Synthetic-only regressions for the bound P1/P2 intake HTTP routes."""

from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

import _support

from rla import (
    _intake_candidate,
    _intake_gateway,
    _workbench_http,
    _workbench_intake,
)
from rla import _workbench_state

TOKEN = "".join(chr(code) for code in (65, 98, 99, 100, 69, 70, 71, 72)) * 4
JSON_TYPE = "application/json"


def _encode(value: dict) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


class WorkbenchIntakeHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-workbench-intake-http-"
        )
        self.base = Path(self._temp.name)
        self.workbench_root = self.base / "p1-workbench"
        self.intake_root = self.base / "p2-intake"
        self.workspace_id = _workbench_state.init_demo(self.workbench_root)
        _intake_gateway.init_workspace(
            self.intake_root,
            ["Theory"],
            {
                "workspace_id": self.workspace_id,
                "catalog_sha256": "a" * 64,
            },
            paused=False,
        )
        self.pdf_name = "synthetic-paper.pdf"
        self.csl_name = "书目快照.json"
        (self.intake_root / "Inbox" / self.pdf_name).write_bytes(
            b"%PDF-1.7\nSynthetic PDF fingerprint only.\n"
        )
        self._write_csl()
        self.server = None
        self.workbench = None
        self.intake = None
        self.start_server()

    def tearDown(self) -> None:
        self.stop_server()
        self._temp.cleanup()

    def _write_csl(
        self,
        doi: str = "10.5555/synthetic-paper",
        title: str = "Synthetic HTTP intake paper",
        *,
        name: str | None = None,
        entry_id: str = "synthetic-paper-1",
    ) -> None:
        record = {
            "id": entry_id,
            "citation-key": entry_id,
            "type": "article-journal",
            "title": title,
            "DOI": doi,
            "author": [{"family": "Example", "given": "Researcher"}],
            "issued": {"date-parts": [[2026]]},
        }
        (self.intake_root / "Inbox" / (name or self.csl_name)).write_bytes(
            _encode([record])
        )

    def start_server(self) -> None:
        self.workbench = _workbench_state.open_workspace(
            self.workbench_root
        )
        self.intake = _workbench_intake.WorkbenchIntake(
            self.workbench_root,
            self.intake_root,
            self.workspace_id,
        )
        self.server = _workbench_http.create_server(
            self.workbench,
            TOKEN,
            0,
            intake=self.intake,
        )
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()

    def stop_server(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(5.0)
            self.server = None
        if self.workbench is not None:
            self.workbench.close()
            self.workbench = None

    def restart_server(self) -> None:
        self.stop_server()
        self.start_server()

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict | None = None,
        raw_body: bytes | None = None,
        key: str | None = None,
    ) -> tuple[int, dict]:
        headers = {
            "Host": f"127.0.0.1:{self.port}",
            "Authorization": f"Bearer {TOKEN}",
        }
        payload = raw_body
        if body is not None:
            payload = _encode(body)
        if payload is not None:
            headers["Content-Type"] = JSON_TYPE
        if key is not None:
            headers["Idempotency-Key"] = key
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=10
        )
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            status = response.status
            raw = response.read()
        finally:
            connection.close()
        return status, json.loads(raw.decode("utf-8")) if raw else {}

    @property
    def intake_id(self) -> str:
        status, value = self.request("GET", "/v1/intake")
        self.assertEqual(status, 200, value)
        return value["intake_id"]

    def scan_body(
        self,
        *,
        csl_name: str | None = None,
        pdf_name: str | None = None,
        category_hints: list[str] | None = None,
    ) -> dict:
        body = {
            "workspace_id": self.workspace_id,
            "pdf_name": pdf_name or self.pdf_name,
            "csl_name": csl_name or self.csl_name,
            "index": 0,
            "version": "published",
            "category_hints": (
                ["Theory"] if category_hints is None else category_hints
            ),
        }
        return body

    def scan(
        self,
        key: str = "scan-key-0001",
        *,
        csl_name: str | None = None,
        pdf_name: str | None = None,
        category_hints: list[str] | None = None,
    ) -> tuple[int, dict]:
        return self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/scan",
            body=self.scan_body(
                csl_name=csl_name,
                pdf_name=pdf_name,
                category_hints=category_hints,
            ),
            key=key,
        )

    def create_plan(
        self,
        candidate_id: str,
        key: str = "plan-key-0001",
        *,
        category: str | None = "Theory",
    ):
        return self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans",
            body={
                "workspace_id": self.workspace_id,
                "operation": "create",
                "candidate_id": candidate_id,
                "category": category,
            },
            key=key,
        )

    def create_http_record(
        self, candidate_id: str, *, suffix: str
    ) -> tuple[dict, dict, dict]:
        status, plan = self.create_plan(
            candidate_id, f"plan-{suffix}-0001"
        )
        self.assertEqual(status, 200, plan)
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan["plan_sha256"],
        }
        status, approved = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}/approve",
            body=action,
            key=f"approve-{suffix}-0001",
        )
        self.assertEqual(status, 200, approved)
        status, applied = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}/apply",
            body=action,
            key=f"apply-{suffix}-0001",
        )
        self.assertEqual(status, 200, applied)
        return plan, approved, applied

    def record_detail(self, record_id: str) -> dict:
        status, record = self.request(
            "GET", f"/v1/intake/{self.intake_id}/records/{record_id}"
        )
        self.assertEqual(status, 200, record)
        return record

    def update_plan(
        self,
        candidate: dict,
        record: dict,
        *,
        key: str,
        category: str | None = None,
    ) -> tuple[int, dict]:
        return self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans",
            body={
                "workspace_id": self.workspace_id,
                "operation": "update",
                "candidate_id": candidate["candidate_id"],
                "category": category,
                "record_id": record["record_id"],
                "expected_revision": record["revision"],
                "expected_record_sha256": record["record_sha256"],
                "candidate_evidence_sha256": candidate[
                    "candidate_evidence_sha256"
                ],
            },
            key=key,
        )

    def test_complete_flow_has_safe_stable_projections_and_replays(self):
        status, state = self.request("GET", "/v1/intake")
        self.assertEqual(status, 200)
        self.assertEqual(state["workspace_id"], self.workspace_id)
        self.assertEqual(state["categories"], ["Theory"])
        self.assertEqual(
            state["plan_operations"], ["create", "update", "link-attachment"]
        )

        status, inputs = self.request(
            "GET", f"/v1/intake/{state['intake_id']}/inputs"
        )
        self.assertEqual(status, 200, inputs)
        self.assertIn(self.pdf_name, inputs["pdf_names"])
        self.assertIn(self.csl_name, inputs["csl_names"])
        self.assertIn(self.pdf_name, inputs["attachment_names"])
        self.assertIn(self.csl_name, inputs["attachment_names"])
        self.assertFalse(inputs["truncated"])

        status, candidate = self.scan()
        self.assertEqual(status, 200, candidate)
        self.assertEqual(candidate["workspace_id"], self.workspace_id)
        self.assertEqual(candidate["intake_id"], state["intake_id"])
        self.assertTrue(candidate["can_freeze"], candidate)
        self.assertEqual(
            [(source["kind"], source["name"]) for source in candidate["sources"]],
            [("csl", self.csl_name), ("pdf", self.pdf_name)],
        )
        self.assertNotIn("path", candidate["sources"][0])

        status, plan = self.create_plan(candidate["candidate_id"])
        self.assertEqual(status, 200, plan)
        self.assertEqual(plan["category"], "Theory")
        self.assertTrue(plan["target"].startswith("library/records/"))
        self.assertTrue(plan["backup"].startswith("backups/"))
        self.assertNotIn(str(self.intake_root), json.dumps(plan))
        plan_id = plan["plan_id"]
        plan_sha = plan["plan_sha256"]

        status, plans = self.request(
            "GET", f"/v1/intake/{state['intake_id']}/plans"
        )
        self.assertEqual(status, 200, plans)
        self.assertTrue(
            all(
                item["workspace_id"] == self.workspace_id
                and item["intake_id"] == state["intake_id"]
                for item in plans["plans"]
            )
        )

        status, detail = self.request(
            "GET", f"/v1/intake/{state['intake_id']}/plans/{plan_id}"
        )
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["category"], "Theory")
        self.assertIsNone(detail["approval"])
        self.assertIsNone(detail["execution"])

        action_body = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha,
        }
        status, approved = self.request(
            "POST",
            f"/v1/intake/{state['intake_id']}/plans/{plan_id}/approve",
            body=action_body,
            key="approval-key-0001",
        )
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["approval"]["plan_sha256"], plan_sha)

        apply_path = (
            f"/v1/intake/{state['intake_id']}/plans/{plan_id}/apply"
        )
        apply_body = action_body
        apply_key = "apply-key-0001"
        status, applied = self.request(
            "POST", apply_path, body=apply_body, key=apply_key
        )
        self.assertEqual(status, 200, applied)
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(applied["request_key"], apply_key)
        self.assertNotIn(str(self.intake_root), json.dumps(applied))

        status, receipt = self.request(
            "GET",
            f"/v1/intake/{state['intake_id']}/requests/{apply_key}",
        )
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt["request_status"], "recorded")
        self.assertEqual(receipt["result"], applied)

        self.restart_server()
        status, replay = self.request(
            "POST", apply_path, body=apply_body, key=apply_key
        )
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, applied)

    def test_explicit_same_key_retry_recovers_a_pretransaction_claim(self):
        intake_id = self.intake_id
        path = f"/v1/intake/{intake_id}/scan"
        body = self.scan_body()
        raw = _encode(body)
        key = "recovery-key-01"
        request = self.intake._request_record(key, path, raw, "scan", None)
        self.assertIsNone(
            self.intake.gateway.claim_workbench_http_request(request)
        )

        status, pending = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{key}"
        )
        self.assertEqual(status, 200, pending)
        self.assertEqual(pending["request_status"], "in_progress")
        self.assertEqual(pending["recovery_action"], "retry_same_request")
        self.assertIsNone(pending["result"])

        self.restart_server()
        status, recovered = self.request(
            "POST", path, raw_body=raw, key=key
        )
        self.assertEqual(status, 200, recovered)
        status, recorded = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{key}"
        )
        self.assertEqual(status, 200, recorded)
        self.assertEqual(recorded["request_status"], "recorded")
        self.assertEqual(recorded["result"], recovered)

    def test_repeated_selection_returns_review_projection_without_replacing_candidate(self):
        status, candidate = self.scan()
        self.assertEqual(status, 200, candidate)
        status, plan = self.create_plan(
            candidate["candidate_id"], category=None
        )
        self.assertEqual(status, 200, plan)
        self.assertEqual(plan["category"], "Theory")
        plan_path = (
            f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}"
        )
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan["plan_sha256"],
        }
        status, _ = self.request(
            "POST",
            plan_path + "/approve",
            body=action,
            key="approval-key-0002",
        )
        self.assertEqual(status, 200)
        status, _ = self.request(
            "POST",
            plan_path + "/apply",
            body=action,
            key="apply-key-0002",
        )
        self.assertEqual(status, 200)

        before = _intake_gateway.IntakeGateway(self.intake_root).export_snapshot()
        self.assertEqual(len(before["candidates"]), 1)
        stored = before["candidates"][0]

        status, projection = self.scan(
            "scan-key-0002", category_hints=["unmatched category hint"]
        )
        self.assertEqual(status, 200, projection)
        self.assertFalse(projection["can_freeze"])
        self.assertTrue(projection["can_update"], projection)
        self.assertEqual(projection["update_blocking_reasons"], [])
        self.assertRegex(
            projection["candidate_evidence_sha256"], r"^[0-9a-f]{64}$"
        )
        self.assertEqual(projection["candidate_id"], candidate["candidate_id"])
        self.assertEqual(projection["status"], stored["status"])
        self.assertEqual(projection["fields"], stored["fields"])
        self.assertEqual(
            projection["candidate_evidence_sha256"],
            _intake_gateway._candidate_evidence(stored),
        )
        self.assertEqual(
            projection["category_candidates"],
            candidate["category_candidates"],
            "a review-only rescan keeps category choices aligned with the immutable create candidate",
        )
        self.assertEqual(candidate["duplicate_candidates"], [])
        self.assertEqual(projection["duplicate_candidates"], stored["duplicate_candidates"])
        self.assertEqual(projection["review_reasons"], stored["review_reasons"])
        self.assertIn("duplicate_conflict", projection["blocking_reasons"])
        live_review = projection["review_projection"]
        self.assertTrue(live_review["duplicate_candidates"])
        self.assertEqual(live_review["category_candidates"], [])
        self.assertIn(
            "存在重复或版本候选，需人工确认；未自动合并",
            live_review["review_reasons"],
        )

        status, request = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/scan-key-0002",
        )
        self.assertEqual(status, 200, request)
        self.assertEqual(request["request_status"], "recorded")
        self.assertEqual(request["result"], projection)
        self.restart_server()
        status, replay = self.scan(
            "scan-key-0002", category_hints=["unmatched category hint"]
        )
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, projection)

        after = _intake_gateway.IntakeGateway(self.intake_root).export_snapshot()
        self.assertEqual(after["candidates"], [stored])
        self.assertEqual(len(after["records"]), 1)

    def test_update_same_doi_targets_selected_record_and_returns_frozen_evidence(self):
        status, candidate = self.scan("scan-update-create-0001")
        self.assertEqual(status, 200, candidate)
        _plan, _approval, created = self.create_http_record(
            candidate["candidate_id"], suffix="update-create"
        )
        record_id = created["record"]["record_id"]

        status, listed = self.request(
            "GET", f"/v1/intake/{self.intake_id}/records"
        )
        self.assertEqual(status, 200, listed)
        self.assertIsNone(listed["next_after"])
        self.assertEqual(len(listed["records"]), 1)
        before = listed["records"][0]
        self.assertEqual(before["record_id"], record_id)
        self.assertEqual(before["revision"], 1)
        self.assertEqual(before["version"], {"kind": "published", "edition": None})

        details = self.record_detail(record_id)
        self.assertEqual(details["record_sha256"], before["record_sha256"])
        self.assertEqual(details["fields"]["title"], "Synthetic HTTP intake paper")
        self.assertEqual(details["attachments"], [])
        self.assertNotIn(str(self.intake_root), json.dumps(details))

        self._write_csl(title="Synthetic HTTP intake paper revised")
        status, update_candidate = self.scan("scan-update-target-0001")
        self.assertEqual(status, 200, update_candidate)
        self.assertFalse(update_candidate["can_freeze"])
        self.assertIn("duplicate_conflict", update_candidate["blocking_reasons"])
        self.assertTrue(update_candidate["can_update"], update_candidate)
        self.assertEqual(update_candidate["update_blocking_reasons"], [])

        status, plan = self.update_plan(
            update_candidate, before, key="plan-update-target-01"
        )
        self.assertEqual(status, 200, plan)
        self.assertEqual(plan["operation"], "update")
        self.assertTrue(plan["changed"])
        self.assertIsNone(plan["no_op"])
        self.assertEqual(plan["revision_before"], 1)
        self.assertEqual(plan["revision_after"], 2)
        self.assertEqual(plan["fields_before"]["title"], "Synthetic HTTP intake paper")
        self.assertEqual(plan["fields_after"]["title"], "Synthetic HTTP intake paper revised")
        self.assertEqual(plan["record_sha256_before"], before["record_sha256"])
        self.assertEqual(
            plan["candidate_evidence_sha256"],
            update_candidate["candidate_evidence_sha256"],
        )
        self.assertEqual(
            [(source["kind"], source["name"]) for source in plan["sources"]],
            [("csl", self.csl_name), ("pdf", self.pdf_name)],
        )
        self.assertNotIn(str(self.intake_root), json.dumps(plan))

        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan["plan_sha256"],
        }
        plan_path = (
            f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}"
        )
        status, approval = self.request(
            "POST",
            plan_path + "/approve",
            body=action,
            key="approve-update-target-01",
        )
        self.assertEqual(status, 200, approval)
        self.assertEqual(approval["fields_before"], plan["fields_before"])
        self.assertEqual(approval["sources"], plan["sources"])
        status, applied = self.request(
            "POST",
            plan_path + "/apply",
            body=action,
            key="apply-update-target-01",
        )
        self.assertEqual(status, 200, applied)
        self.assertEqual(applied["operation"], "update")
        self.assertEqual(applied["record"]["revision"], 2)
        self.assertEqual(applied["fields_after"]["title"], "Synthetic HTTP intake paper revised")
        after = self.record_detail(record_id)
        self.assertEqual(after["revision"], 2)
        self.assertEqual(after["fields"]["title"], "Synthetic HTTP intake paper revised")

    def test_update_rejects_another_records_doi_and_a_stale_target_snapshot(self):
        status, initial = self.scan("scan-update-conflict-base-01")
        self.assertEqual(status, 200, initial)
        _plan, _approval, first_created = self.create_http_record(
            initial["candidate_id"], suffix="update-conflict-base"
        )
        first_id = first_created["record"]["record_id"]

        second_name = "second-record.json"
        second_pdf_name = "second-record.pdf"
        (self.intake_root / "Inbox" / second_pdf_name).write_bytes(
            b"%PDF-1.7\nSecond synthetic record fingerprint.\n"
        )
        self._write_csl(
            doi="10.5555/second-record",
            title="Second synthetic record",
            name=second_name,
            entry_id="second-record",
        )
        status, second_candidate = self.scan(
            "scan-update-conflict-second-01",
            csl_name=second_name,
            pdf_name=second_pdf_name,
        )
        self.assertEqual(status, 200, second_candidate)
        _plan, _approval, second_created = self.create_http_record(
            second_candidate["candidate_id"], suffix="update-conflict-second"
        )

        conflict_name = "doi-conflict.json"
        self._write_csl(
            doi="10.5555/second-record",
            title="Conflicting DOI update",
            name=conflict_name,
            entry_id="doi-conflict",
        )
        status, conflict_candidate = self.scan(
            "scan-update-conflict-other-01", csl_name=conflict_name
        )
        self.assertEqual(status, 200, conflict_candidate)
        self.assertTrue(conflict_candidate["can_update"], conflict_candidate)
        first = self.record_detail(first_id)
        status, conflict = self.update_plan(
            conflict_candidate, first, key="plan-update-conflict-01"
        )
        self.assertEqual(status, 409, conflict)
        self.assertEqual(conflict["error"], "duplicate_conflict")
        self.assertEqual(
            self.record_detail(first_id)["record_sha256"],
            first["record_sha256"],
        )
        self.assertEqual(
            self.record_detail(second_created["record"]["record_id"])["doi"],
            "10.5555/second-record",
        )

        stale_name = "stale-update.json"
        current_name = "current-update.json"
        self._write_csl(
            title="Stale selected update",
            name=stale_name,
            entry_id="stale-update",
        )
        status, stale_candidate = self.scan(
            "scan-update-stale-01", csl_name=stale_name
        )
        self.assertEqual(status, 200, stale_candidate)
        self._write_csl(
            title="Newer selected update",
            name=current_name,
            entry_id="current-update",
        )
        status, current_candidate = self.scan(
            "scan-update-current-01", csl_name=current_name
        )
        self.assertEqual(status, 200, current_candidate)
        target_snapshot = self.record_detail(first_id)
        status, current_plan = self.update_plan(
            current_candidate,
            target_snapshot,
            key="plan-update-current-01",
        )
        self.assertEqual(status, 200, current_plan)
        current_action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": current_plan["plan_sha256"],
        }
        current_path = (
            f"/v1/intake/{self.intake_id}/plans/{current_plan['plan_id']}"
        )
        status, _ = self.request(
            "POST",
            current_path + "/approve",
            body=current_action,
            key="approve-update-current-01",
        )
        self.assertEqual(status, 200)
        status, applied = self.request(
            "POST",
            current_path + "/apply",
            body=current_action,
            key="apply-update-current-01",
        )
        self.assertEqual(status, 200, applied)
        status, drift = self.update_plan(
            stale_candidate,
            target_snapshot,
            key="plan-update-stale-01",
        )
        self.assertEqual(status, 409, drift)
        self.assertEqual(drift["error"], "target_changed")
        latest = self.record_detail(first_id)
        self.assertEqual(latest["revision"], 2)
        self.assertEqual(latest["fields"]["title"], "Newer selected update")

    def test_noop_update_reuses_plan_across_seconds_and_cannot_be_approved(self):
        status, candidate = self.scan("scan-noop-create-0001")
        self.assertEqual(status, 200, candidate)
        _plan, _approval, created = self.create_http_record(
            candidate["candidate_id"], suffix="noop-create"
        )
        record = self.record_detail(created["record"]["record_id"])

        # A repeat selection is read-only, but preserves an existing HTTP
        # admission and returns evidence for the persistent candidate.
        status, selected = self.scan("scan-noop-refresh-01")
        self.assertEqual(status, 200, selected)
        self.assertTrue(selected["can_update"], selected)
        self.assertRegex(selected["candidate_evidence_sha256"], r"^[0-9a-f]{64}$")
        status, first = self.update_plan(
            selected, record, key="plan-noop-first-01"
        )
        self.assertEqual(status, 200, first)
        self.assertFalse(first["changed"])
        self.assertEqual(first["no_op"], "unchanged")
        self.assertEqual(first["revision_before"], first["revision_after"])

        clock_value = [dt.datetime.now(dt.timezone.utc).replace(microsecond=0)]
        self.intake.gateway._clock = lambda: clock_value[0]
        clock_value[0] += dt.timedelta(seconds=3)
        status, repeated = self.update_plan(
            selected, record, key="plan-noop-repeat-01"
        )
        self.assertEqual(status, 200, repeated)
        self.assertEqual(repeated, first)

        plan_path = (
            f"/v1/intake/{self.intake_id}/plans/{first['plan_id']}"
        )
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": first["plan_sha256"],
        }
        for action_name in ("approve", "apply", "reconcile"):
            key = f"noop-{action_name}-0001"
            status, rejected = self.request(
                "POST",
                plan_path + "/" + action_name,
                body=action,
                key=key,
            )
            self.assertEqual(status, 409, rejected)
            self.assertEqual(rejected["error"], "no_changes")

    def test_explicit_scan_admits_matching_cli_candidate_not_its_old_plan(self):
        status, initial = self.scan("scan-cli-admission-base-01")
        self.assertEqual(status, 200, initial)
        _plan, _approval, created = self.create_http_record(
            initial["candidate_id"], suffix="cli-admission-base"
        )
        record_id = created["record"]["record_id"]

        old_plan_pdf = "cli-old-plan.pdf"
        old_plan_csl = "cli-old-plan.json"
        (self.intake_root / "Inbox" / old_plan_pdf).write_bytes(
            b"%PDF-1.7\nIndependent old CLI plan source.\n"
        )
        self._write_csl(
            doi="10.5555/cli-old-plan",
            title="Unscanned CLI plan candidate",
            name=old_plan_csl,
            entry_id="cli-old-plan",
        )
        old_context = self.intake.gateway.workbench_http_scan_context()
        old_candidate = _intake_candidate.scan_candidate(
            pdf=self.intake_root / "Inbox" / old_plan_pdf,
            csl=self.intake_root / "Inbox" / old_plan_csl,
            index=0,
            version_kind="published",
            labels=["Theory"],
            categories=old_context["categories"],
            records=old_context["records"],
        )
        old_stored = self.intake.gateway.store_candidate(old_candidate)
        self.assertTrue(old_stored["created"])
        cli_plan = self.intake.gateway.plan(
            "create",
            candidate_id=old_stored["candidate_id"],
            category="Theory",
        )
        cli_approval = self.intake.gateway.approve(
            cli_plan["plan_id"], cli_plan["plan_sha256"]
        )
        self.assertEqual(cli_approval["status"], "approved")
        status, rejected = self.create_plan(
            old_stored["candidate_id"], key="cli-old-plan-http-0001"
        )
        self.assertEqual(status, 409, rejected)
        self.assertEqual(rejected["error"], "candidate_not_http_admitted")

        cli_name = "cli-update.json"
        self._write_csl(
            title="CLI only update candidate",
            name=cli_name,
            entry_id="cli-update",
        )
        selected_path = self.intake_root / "Inbox" / cli_name
        context = self.intake.gateway.workbench_http_scan_context()
        cli_candidate = _intake_candidate.scan_candidate(
            pdf=self.intake_root / "Inbox" / self.pdf_name,
            doi=None,
            csl=selected_path,
            index=0,
            version_kind="published",
            edition=None,
            labels=["Theory"],
            categories=context["categories"],
            records=context["records"],
        )
        stored = self.intake.gateway.store_candidate(cli_candidate)
        self.assertTrue(stored["created"])

        evidence_sha = _intake_gateway._candidate_evidence(stored)
        record = self.record_detail(record_id)
        candidate_for_http = {
            "candidate_id": stored["candidate_id"],
            "candidate_evidence_sha256": evidence_sha,
        }
        status, rejected = self.update_plan(
            candidate_for_http,
            record,
            key="cli-update-blocked-0001",
        )
        self.assertEqual(status, 409, rejected)
        self.assertEqual(rejected["error"], "candidate_not_http_admitted")

        status, drifted = self.scan(
            "scan-cli-admission-drift-01",
            csl_name=cli_name,
            category_hints=["unmatched category hint"],
        )
        self.assertEqual(status, 200, drifted)
        self.assertEqual(drifted["candidate_id"], stored["candidate_id"])
        self.assertIsNone(drifted["candidate_evidence_sha256"])
        self.assertIn(
            "candidate_review_evidence_changed", drifted["blocking_reasons"]
        )
        self.assertFalse(drifted["can_update"])

        status, projection = self.scan(
            "scan-cli-admission-refresh-01",
            csl_name=cli_name,
        )
        self.assertEqual(status, 200, projection)
        self.assertEqual(projection["candidate_id"], stored["candidate_id"])
        self.assertTrue(projection["can_update"], projection)
        self.assertFalse(projection["can_freeze"])
        self.assertIn("duplicate_conflict", projection["blocking_reasons"])
        self.assertEqual(projection["candidate_evidence_sha256"], evidence_sha)
        self.assertNotIn("review_projection", projection)

        status, plan = self.update_plan(
            candidate_for_http,
            record,
            key="cli-update-plan-0001",
        )
        self.assertEqual(status, 200, plan)
        self.assertEqual(plan["operation"], "update")
        self.assertEqual(plan["record_id"], record_id)
        self.assertEqual(plan["revision_before"], record["revision"])
        self.assertEqual(
            plan["record_sha256_before"], record["record_sha256"]
        )
        self.assertEqual(plan["candidate_evidence_sha256"], evidence_sha)
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan["plan_sha256"],
        }
        plan_path = f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}"
        status, approved = self.request(
            "POST",
            plan_path + "/approve",
            body=action,
            key="cli-update-approve-0001",
        )
        self.assertEqual(status, 200, approved)
        status, applied = self.request(
            "POST",
            plan_path + "/apply",
            body=action,
            key="cli-update-apply-0001",
        )
        self.assertEqual(status, 200, applied)
        self.assertEqual(applied["record"]["revision"], 2)
        self.assertEqual(
            applied["fields_after"]["title"], "CLI only update candidate"
        )

        status, plans = self.request(
            "GET", f"/v1/intake/{self.intake_id}/plans"
        )
        self.assertEqual(status, 200, plans)
        self.assertNotIn(
            cli_plan["plan_id"],
            [plan["plan_id"] for plan in plans["plans"]],
        )
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": cli_plan["plan_sha256"],
        }
        status, rejected = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans/{cli_plan['plan_id']}/approve",
            body=action,
            key="cli-old-plan-approve-0001",
        )
        self.assertEqual(status, 409, rejected)
        self.assertEqual(rejected["error"], "plan_not_http_admitted")

    def test_same_named_cli_source_outside_inbox_is_not_admitted(self):
        outside_pdf = self.base / self.pdf_name
        outside_pdf.write_bytes(
            (self.intake_root / "Inbox" / self.pdf_name).read_bytes()
        )
        context = self.intake.gateway.workbench_http_scan_context()
        external = _intake_candidate.scan_candidate(
            pdf=outside_pdf,
            doi=None,
            csl=self.intake_root / "Inbox" / self.csl_name,
            index=0,
            version_kind="published",
            edition=None,
            labels=["Theory"],
            categories=context["categories"],
            records=context["records"],
        )
        stored = self.intake.gateway.store_candidate(external)
        self.assertTrue(stored["created"])

        status, selected = self.scan("scan-inside-same-name-01")
        self.assertEqual(status, 200, selected)
        self.assertNotEqual(selected["candidate_id"], stored["candidate_id"])
        self.assertTrue(selected["can_freeze"], selected)

        status, rejected = self.create_plan(
            stored["candidate_id"], key="external-candidate-plan-01"
        )
        self.assertEqual(status, 409, rejected)
        self.assertEqual(rejected["error"], "candidate_not_http_admitted")
        self.assertNotIn(str(self.base), json.dumps(rejected))

    def test_explicit_scan_admits_matching_cli_doi_candidate_without_files(self):
        doi = "10.5555/cli-doi-only"
        context = self.intake.gateway.workbench_http_scan_context()
        cli_candidate = _intake_candidate.scan_candidate(
            doi=doi,
            version_kind="published",
            labels=["Theory"],
            categories=context["categories"],
            records=context["records"],
        )
        stored = self.intake.gateway.store_candidate(cli_candidate)
        self.assertTrue(stored["created"])

        status, selected = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/scan",
            body={
                "workspace_id": self.workspace_id,
                "doi": doi,
                "version": "published",
                "category_hints": ["Theory"],
            },
            key="doi-only-scan-0001",
        )
        self.assertEqual(status, 200, selected)
        self.assertEqual(selected["candidate_id"], stored["candidate_id"])
        self.assertTrue(selected["can_freeze"], selected)
        self.assertEqual(
            selected["candidate_evidence_sha256"],
            _intake_gateway._candidate_evidence(stored),
        )
        status, plan = self.create_plan(
            stored["candidate_id"], key="doi-only-plan-0001"
        )
        self.assertEqual(status, 200, plan)

    def test_attachment_role_must_be_a_string_before_request_registration(self):
        for suffix, role in (("list", []), ("object", {"role": "si"})):
            key = f"invalid-role-{suffix}-0001"
            status, rejected = self.request(
                "POST",
                f"/v1/intake/{self.intake_id}/plans",
                body={
                    "workspace_id": self.workspace_id,
                    "operation": "link-attachment",
                    "record_id": "b" * 32,
                    "expected_revision": 1,
                    "expected_record_sha256": "a" * 64,
                    "file_name": "supplement.txt",
                    "role": role,
                },
                key=key,
            )
            self.assertEqual(status, 400, rejected)
            self.assertEqual(rejected["error"], "invalid_request")

            status, receipt = self.request(
                "GET",
                f"/v1/intake/{self.intake_id}/requests/{key}",
            )
            self.assertEqual(status, 200, receipt)
            self.assertEqual(receipt["request_status"], "unknown")

    def test_supplementary_links_isolate_backup_names_and_gate_package_readback(self):
        status, candidate = self.scan("scan-link-create-0001")
        self.assertEqual(status, 200, candidate)
        _plan, _approval, created = self.create_http_record(
            candidate["candidate_id"], suffix="link-create"
        )
        record_id = created["record"]["record_id"]

        names = ("before.json", "evidence.json", "restore")
        source_payloads = {
            name: f"synthetic SI bytes for {name}\n".encode("utf-8")
            for name in names
        }
        for name, payload in source_payloads.items():
            (self.intake_root / "Inbox" / name).write_bytes(payload)
        status, inputs = self.request(
            "GET", f"/v1/intake/{self.intake_id}/inputs"
        )
        self.assertEqual(status, 200, inputs)
        for name in names:
            self.assertIn(name, inputs["attachment_names"])

        first_plan = None
        first_apply_key = None
        first_reconcile_key = None
        first_reconcile_response = None
        first_apply_response = None
        first_package_payload = None
        for index, name in enumerate(names):
            before = self.record_detail(record_id)
            body = {
                "workspace_id": self.workspace_id,
                "operation": "link-attachment",
                "record_id": record_id,
                "expected_revision": before["revision"],
                "expected_record_sha256": before["record_sha256"],
                "file_name": name,
                "role": "si",
            }
            status, plan = self.request(
                "POST",
                f"/v1/intake/{self.intake_id}/plans",
                body=body,
                key=f"plan-link-name-{index:02d}-0001",
            )
            self.assertEqual(status, 200, plan)
            self.assertEqual(plan["operation"], "link-attachment")
            self.assertTrue(plan["changed"])
            self.assertIsNone(plan["no_op"])
            self.assertEqual(plan["candidate_id"], None)
            self.assertEqual(plan["attachment"]["role"], "si")
            self.assertEqual(plan["attachment"]["name"], name)
            self.assertEqual(plan["attachment"]["bytes"], len(source_payloads[name]))
            self.assertEqual(
                plan["attachment"]["sha256"],
                hashlib.sha256(source_payloads[name]).hexdigest(),
            )
            self.assertRegex(
                plan["attachment"]["plan_sha256"], r"^[0-9a-f]{64}$"
            )
            self.assertTrue(
                plan["attachment"]["package_path"].startswith("library/packages/")
            )
            self.assertNotIn(str(self.intake_root), json.dumps(plan))
            if first_plan is None:
                first_plan = plan

            action = {
                "workspace_id": self.workspace_id,
                "plan_sha256": plan["plan_sha256"],
            }
            plan_path = (
                f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}"
            )
            status, approval = self.request(
                "POST",
                plan_path + "/approve",
                body=action,
                key=f"approve-link-name-{index:02d}-0001",
            )
            self.assertEqual(status, 200, approval)
            self.assertEqual(approval["attachment"], plan["attachment"])

            apply_key = f"apply-link-name-{index:02d}-0001"
            reconcile_key = f"reconcile-link-name-{index:02d}-0001"
            self.intake.gateway._fault_hook = self._fail_apply_before_commit
            status, interrupted = self.request(
                "POST",
                plan_path + "/apply",
                body=action,
                key=apply_key,
            )
            self.intake.gateway._fault_hook = None
            self.assertEqual(status, 503, interrupted)
            self.assertEqual(interrupted["error"], "write_failed")

            status, recovered = self.request(
                "POST",
                plan_path + "/reconcile",
                body=action,
                key=reconcile_key,
            )
            self.assertEqual(status, 200, recovered)
            self.assertEqual(recovered["status"], "complete")
            expected_effect = {
                "payload_sha256": plan["attachment"]["sha256"],
                "package_path": plan["attachment"]["package_path"],
            }
            self.assertEqual(recovered["link_effect"], expected_effect)
            status, nested_reconcile = self.request(
                "POST",
                plan_path + "/reconcile",
                body=action,
                key=f"reconcile-link-replay-{index:02d}-0001",
            )
            self.assertEqual(status, 200, nested_reconcile)
            self.assertEqual(
                nested_reconcile["result"]["link_effect"], expected_effect
            )

            status, receipt = self.request(
                "GET",
                f"/v1/intake/{self.intake_id}/requests/{apply_key}",
            )
            self.assertEqual(status, 200, receipt)
            self.assertEqual(receipt["request_status"], "recorded")
            self.assertEqual(receipt["result"]["link_effect"], expected_effect)
            status, replay = self.request(
                "POST",
                plan_path + "/apply",
                body=action,
                key=apply_key,
            )
            self.assertEqual(status, 200, replay)
            self.assertEqual(replay, receipt["result"])

            status, details = self.request(
                "GET", f"/v1/intake/{self.intake_id}/records/{record_id}"
            )
            self.assertEqual(status, 200, details)
            self.assertEqual(details["revision"], index + 2)
            member = next(
                attachment
                for attachment in details["attachments"]
                if attachment["sha256"] == expected_effect["payload_sha256"]
            )
            self.assertEqual(member["source_name"], name)
            self.assertEqual(member["package_path"], expected_effect["package_path"])
            package_payload = (
                self.intake_root.joinpath(
                    *expected_effect["package_path"].split("/"),
                    "attachment",
                    name,
                )
            )
            self.assertEqual(package_payload.read_bytes(), source_payloads[name])
            backup_root = self.intake_root.joinpath(*plan["backup"].split("/"))
            attempts = [path for path in backup_root.iterdir() if path.is_dir()]
            self.assertEqual(len(attempts), 1)
            backup_attempt = attempts[0]
            source_backup = backup_attempt / "source" / name
            before_backup = backup_attempt / "before.json"
            evidence_backup = backup_attempt / "evidence.json"
            self.assertEqual(source_backup.read_bytes(), source_payloads[name])
            self.assertEqual(
                json.loads(before_backup.read_text("utf-8"))["plan_id"],
                plan["plan_id"],
            )
            self.assertEqual(
                json.loads(evidence_backup.read_text("utf-8"))["plan_id"],
                plan["plan_id"],
            )
            self.assertTrue((backup_attempt / "restore").is_dir())
            if name == "before.json":
                self.assertNotEqual(
                    before_backup.read_bytes(), source_payloads[name]
                )
            if index == 0:
                first_apply_key = apply_key
                first_reconcile_key = reconcile_key
                first_reconcile_response = recovered
                first_apply_response = receipt["result"]
                first_package_payload = package_payload

            self.restart_server()
            status, restarted = self.request(
                "GET",
                f"/v1/intake/{self.intake_id}/requests/{apply_key}",
            )
            self.assertEqual(status, 200, restarted)
            self.assertEqual(restarted["result"], receipt["result"])

        linked_record = self.record_detail(record_id)
        status, no_op = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans",
            body={
                "workspace_id": self.workspace_id,
                "operation": "link-attachment",
                "record_id": record_id,
                "expected_revision": linked_record["revision"],
                "expected_record_sha256": linked_record["record_sha256"],
                "file_name": names[0],
                "role": "si",
            },
            key="plan-link-noop-already-01",
        )
        self.assertEqual(status, 200, no_op)
        self.assertFalse(no_op["changed"])
        self.assertEqual(no_op["no_op"], "already_linked")
        self.assertIsNone(no_op["attachment"]["plan_sha256"])
        no_op_path = (
            f"/v1/intake/{self.intake_id}/plans/{no_op['plan_id']}"
        )
        no_op_action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": no_op["plan_sha256"],
        }
        for action_name in ("approve", "apply", "reconcile"):
            status, rejected = self.request(
                "POST",
                no_op_path + "/" + action_name,
                body=no_op_action,
                key=f"link-noop-{action_name}-01",
            )
            self.assertEqual(status, 409, rejected)
            self.assertEqual(rejected["error"], "no_changes")

        # The direct-child source path was used by older backup receipts. Its
        # projection remains valid while new link backups use the source/ area.
        legacy_attempt = self.intake_root.joinpath(
            *first_plan["backup"].split("/")
        )
        legacy_attempt = next(
            path for path in legacy_attempt.iterdir() if path.is_dir()
        )
        legacy_source = legacy_attempt / "legacy.si"
        projected_legacy = self.intake._project_execution(
            {
                "backup": {
                    "directory": str(legacy_attempt),
                    "before": str(legacy_attempt / "before.json"),
                    "source": str(legacy_source),
                    "evidence": str(legacy_attempt / "evidence.json"),
                }
            }
        )
        self.assertEqual(
            projected_legacy["backup"]["source"],
            first_plan["backup"]
            + "/"
            + legacy_attempt.name
            + "/legacy.si",
        )

        post_link_name = "post-link-update.json"
        self._write_csl(
            title="Record revised after supplementary links",
            name=post_link_name,
            entry_id="post-link-update",
        )
        status, update_candidate = self.scan(
            "scan-link-history-update-01", csl_name=post_link_name
        )
        self.assertEqual(status, 200, update_candidate)
        current = self.record_detail(record_id)
        status, update = self.update_plan(
            update_candidate,
            current,
            key="plan-link-history-update-01",
        )
        self.assertEqual(status, 200, update)
        update_action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": update["plan_sha256"],
        }
        update_path = (
            f"/v1/intake/{self.intake_id}/plans/{update['plan_id']}"
        )
        status, _ = self.request(
            "POST",
            update_path + "/approve",
            body=update_action,
            key="approve-link-history-update-01",
        )
        self.assertEqual(status, 200)
        status, update_result = self.request(
            "POST",
            update_path + "/apply",
            body=update_action,
            key="apply-link-history-update-01",
        )
        self.assertEqual(status, 200, update_result)
        self.assertEqual(update_result["record"]["revision"], 5)

        status, historical = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/{first_apply_key}",
        )
        self.assertEqual(status, 200, historical)
        self.assertEqual(historical["result"], first_apply_response)
        status, historical_reconcile = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/{first_reconcile_key}",
        )
        self.assertEqual(status, 200, historical_reconcile)
        self.assertEqual(
            historical_reconcile["result"], first_reconcile_response
        )
        self.assertEqual(
            historical_reconcile["result"]["link_effect"]["payload_sha256"],
            first_plan["attachment"]["sha256"],
        )
        status, replayed_reconcile = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans/{first_plan['plan_id']}/reconcile",
            body={
                "workspace_id": self.workspace_id,
                "plan_sha256": first_plan["plan_sha256"],
            },
            key=first_reconcile_key,
        )
        self.assertEqual(status, 200, replayed_reconcile)
        self.assertEqual(replayed_reconcile, first_reconcile_response)
        status, historical_plan = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/plans/{first_plan['plan_id']}",
        )
        self.assertEqual(status, 200, historical_plan)
        self.assertEqual(
            historical_plan["execution"]["link_effect"],
            {
                "payload_sha256": first_plan["attachment"]["sha256"],
                "package_path": first_plan["attachment"]["package_path"],
            },
        )

        first_package_payload.write_bytes(b"corrupted synthetic payload")
        status, unverified = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/{first_apply_key}",
        )
        self.assertEqual(status, 200, unverified)
        self.assertEqual(unverified["request_status"], "in_progress")
        self.assertEqual(unverified["recovery_action"], "verify_effect")
        self.assertIsNone(unverified["result"])
        self.assertNotIn(str(self.intake_root), json.dumps(unverified))
        status, unverified_reconcile = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/{first_reconcile_key}",
        )
        self.assertEqual(status, 200, unverified_reconcile)
        self.assertEqual(
            unverified_reconcile["recovery_action"], "verify_effect"
        )
        status, blocked_replay = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans/{first_plan['plan_id']}/apply",
            body={
                "workspace_id": self.workspace_id,
                "plan_sha256": first_plan["plan_sha256"],
            },
            key=first_apply_key,
        )
        self.assertEqual(status, 503, blocked_replay)
        self.assertEqual(blocked_replay["error"], "readback_unverified")
        status, plan_state = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/plans/{first_plan['plan_id']}",
        )
        self.assertEqual(status, 200, plan_state)
        self.assertEqual(plan_state["execution"]["status"], "verification_pending")
        self.assertNotIn("link_effect", plan_state["execution"])

    def test_plan_detail_projects_pdf_and_si_effect_only_after_package_readback(self):
        status, candidate = self.scan("scan-plan-readback-create-01")
        self.assertEqual(status, 200, candidate)
        _create_plan, _approval, created = self.create_http_record(
            candidate["candidate_id"], suffix="plan-readback-create"
        )
        record_id = created["record"]["record_id"]
        sources = (
            ("pdf", self.pdf_name),
            ("si", "plan-readback-supplement.txt"),
        )
        plans = []
        for index, (role, name) in enumerate(sources):
            payload_path = self.intake_root / "Inbox" / name
            if role == "si":
                payload_path.write_bytes(b"synthetic supplementary bytes\n")
            payload = payload_path.read_bytes()
            before = self.record_detail(record_id)
            status, plan = self.request(
                "POST",
                f"/v1/intake/{self.intake_id}/plans",
                body={
                    "workspace_id": self.workspace_id,
                    "operation": "link-attachment",
                    "record_id": record_id,
                    "expected_revision": before["revision"],
                    "expected_record_sha256": before["record_sha256"],
                    "file_name": name,
                    "role": role,
                },
                key=f"plan-readback-{role}-{index:02d}",
            )
            self.assertEqual(status, 200, plan)
            action = {
                "workspace_id": self.workspace_id,
                "plan_sha256": plan["plan_sha256"],
            }
            plan_path = (
                f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}"
            )
            status, _approval = self.request(
                "POST",
                plan_path + "/approve",
                body=action,
                key=f"approve-readback-{role}-{index:02d}",
            )
            self.assertEqual(status, 200)
            apply_key = f"apply-readback-{role}-{index:02d}"
            status, applied = self.request(
                "POST",
                plan_path + "/apply",
                body=action,
                key=apply_key,
            )
            self.assertEqual(status, 200, applied)
            expected_effect = {
                "payload_sha256": hashlib.sha256(payload).hexdigest(),
                "package_path": plan["attachment"]["package_path"],
            }
            self.assertEqual(applied["link_effect"], expected_effect)
            plans.append((plan, apply_key, expected_effect, name))
            self.restart_server()
            status, detail = self.request("GET", plan_path)
            self.assertEqual(status, 200, detail)
            self.assertEqual(detail["execution"]["link_effect"], expected_effect)

        first_plan, first_apply_key, first_effect, first_name = plans[0]
        first_detail_path = (
            f"/v1/intake/{self.intake_id}/plans/{first_plan['plan_id']}"
        )
        status, historical_detail = self.request("GET", first_detail_path)
        self.assertEqual(status, 200, historical_detail)
        self.assertEqual(
            historical_detail["execution"]["link_effect"], first_effect
        )

        package_payload = self.intake_root.joinpath(
            *first_effect["package_path"].split("/"),
            "attachment",
            first_name,
        )
        package_payload.write_bytes(b"damaged synthetic package")
        status, unverified_detail = self.request("GET", first_detail_path)
        self.assertEqual(status, 200, unverified_detail)
        self.assertEqual(
            unverified_detail["execution"]["status"], "verification_pending"
        )
        self.assertNotIn("link_effect", unverified_detail["execution"])
        status, receipt = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/{first_apply_key}",
        )
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt["request_status"], "in_progress")
        self.assertIsNone(receipt["result"])

    def test_roots_must_be_disjoint_and_catalog_binding_must_match(self):
        with self.assertRaises(ValueError):
            _workbench_intake.validate_workbench_roots(
                self.workbench_root, self.workbench_root
            )
        nested = self.workbench_root / "nested-intake"
        nested.mkdir()
        with self.assertRaises(ValueError):
            _workbench_intake.validate_workbench_roots(
                self.workbench_root, nested
            )

        bad_root = self.base / "bad-p2"
        _intake_gateway.init_workspace(
            bad_root,
            ["Theory"],
            {
                "workspace_id": "0" * 32,
                "catalog_sha256": "b" * 64,
            },
            paused=False,
        )
        with self.assertRaises(ValueError):
            _workbench_intake.WorkbenchIntake(
                self.workbench_root, bad_root, self.workspace_id
            )

    def test_inbox_listing_accepts_json_and_ignores_nonordinary_entries(self):
        (self.intake_root / "Inbox" / "ignored.txt").write_text(
            "not a CSL file", encoding="utf-8"
        )
        status, inputs = self.request(
            "GET", f"/v1/intake/{self.intake_id}/inputs"
        )
        self.assertEqual(status, 200, inputs)
        self.assertEqual(inputs["pdf_names"], [self.pdf_name])
        self.assertEqual(inputs["csl_names"], [self.csl_name])
        self.assertIn("ignored.txt", inputs["attachment_names"])

    def test_bound_p2_identity_is_checked_by_reads_and_request_claims(self):
        intake_id = self.intake_id
        other_root = self.base / "other-p2"
        _intake_gateway.init_workspace(
            other_root,
            ["Theory"],
            {
                "workspace_id": self.workspace_id,
                "catalog_sha256": "c" * 64,
            },
            paused=False,
        )
        original_gateway_root = self.intake.gateway._root
        self.intake.gateway._root = str(other_root)
        try:
            status, response = self.request(
                "GET", f"/v1/intake/{intake_id}/inputs"
            )
            self.assertEqual(status, 409, response)
            self.assertEqual(response["error"], "workspace_binding_mismatch")

            status, response = self.request(
                "POST",
                f"/v1/intake/{intake_id}/scan",
                body=self.scan_body(),
                key="wrong-root-key-01",
            )
            self.assertEqual(status, 409, response)
            self.assertEqual(response["error"], "workspace_binding_mismatch")
            snapshot = _intake_gateway.IntakeGateway(other_root).export_snapshot()
            self.assertEqual(snapshot["candidates"], [])
        finally:
            self.intake.gateway._root = original_gateway_root

    def _create_approved_plan(self, *, suffix: str) -> tuple[str, str, str]:
        status, candidate = self.scan(f"scan-{suffix}-0001")
        self.assertEqual(status, 200, candidate)
        status, plan = self.create_plan(
            candidate["candidate_id"], f"plan-{suffix}-0001"
        )
        self.assertEqual(status, 200, plan)
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan["plan_sha256"],
        }
        status, approved = self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans/{plan['plan_id']}/approve",
            body=action,
            key=f"approve-{suffix}-0001",
        )
        self.assertEqual(status, 200, approved)
        return plan["plan_id"], plan["plan_sha256"], self.intake_id

    def _fail_apply_after_record(self, moment: str) -> None:
        if moment == "after_record":
            raise _intake_gateway.GatewayError(
                "write_failed", partial=True
            )

    def _fail_apply_before_commit(self, moment: str) -> None:
        if moment == "before_commit":
            raise _intake_gateway.GatewayError(
                "write_failed", partial=True
            )

    def test_post_commit_response_loss_requires_and_passes_effect_proof(self):
        plan_id, plan_sha256, intake_id = self._create_approved_plan(
            suffix="lost"
        )
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha256,
        }
        path = f"/v1/intake/{intake_id}/plans/{plan_id}/apply"
        key = "apply-lost-response-0001"

        def fail_after_commit(moment: str) -> None:
            if moment == "after_commit":
                raise _intake_gateway.GatewayError(
                    "write_failed", partial=True
                )

        self.intake.gateway._fault_hook = fail_after_commit
        status, applied = self.request(
            "POST", path, body=action, key=key
        )
        self.assertEqual(status, 200, applied)
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(applied["request_key"], key)

        self.restart_server()
        status, receipt = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{key}"
        )
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt["request_status"], "recorded")
        self.assertEqual(receipt["result"], applied)

        status, replay = self.request("POST", path, body=action, key=key)
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, applied)

    def test_failed_post_commit_readback_stays_pending_and_blocks_writes(self):
        plan_id, plan_sha256, intake_id = self._create_approved_plan(
            suffix="badread"
        )
        status, plan = self.request(
            "GET", f"/v1/intake/{intake_id}/plans/{plan_id}"
        )
        self.assertEqual(status, 200, plan)
        target_path = self.intake_root / Path(plan["target"])
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha256,
        }
        apply_path = f"/v1/intake/{intake_id}/plans/{plan_id}/apply"
        key = "apply-readback-fail-0001"

        def corrupt_after_commit(moment: str) -> None:
            if moment == "after_commit":
                target_path.write_bytes(b"not the frozen record")

        self.intake.gateway._fault_hook = corrupt_after_commit
        status, failure = self.request(
            "POST", apply_path, body=action, key=key
        )
        self.assertEqual(status, 503, failure)
        self.assertEqual(failure["error"], "readback_failed")
        self.intake.gateway._fault_hook = None

        self.restart_server()
        status, pending = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{key}"
        )
        self.assertEqual(status, 200, pending)
        self.assertEqual(pending["request_status"], "in_progress")
        self.assertEqual(pending["recovery_action"], "verify_effect")
        self.assertEqual(pending["plan_status"], "applied")
        saved_before = self.intake.gateway.get_workbench_http_request(key)
        self.assertEqual(saved_before["state"], "verification_pending")

        status, retry = self.request(
            "POST", apply_path, body=action, key=key
        )
        self.assertEqual(status, 503, retry)
        self.assertEqual(retry["error"], "readback_unverified")
        status, blocked = self.scan("blocked-after-readback-01")
        self.assertEqual(status, 503, blocked)
        self.assertEqual(blocked["error"], "readback_unverified")

        with self.intake.gateway._open() as (conn, _meta):
            _row, stored_plan, _sha = self.intake.gateway._fetch_plan(
                conn, plan_id
            )
        target_path.write_bytes(
            _intake_gateway._pretty(stored_plan["after"])
        )
        status, recovered = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{key}"
        )
        self.assertEqual(status, 200, recovered)
        self.assertEqual(recovered["request_status"], "recorded")
        saved_after_get = self.intake.gateway.get_workbench_http_request(key)
        self.assertEqual(saved_after_get["state"], "verification_pending")
        self.assertTrue(saved_after_get["effect_verified"])

        status, replay = self.request(
            "POST", apply_path, body=action, key=key
        )
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, recovered["result"])

    def test_completed_apply_rejects_a_new_key_without_poisoning_reconcile(self):
        plan_id, plan_sha256, intake_id = self._create_approved_plan(
            suffix="owner"
        )
        plan_path = f"/v1/intake/{intake_id}/plans/{plan_id}"
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha256,
        }
        original_key = "apply-original-owner-01"
        apply_path = plan_path + "/apply"

        status, applied = self.request(
            "POST", apply_path, body=action, key=original_key
        )
        self.assertEqual(status, 200, applied)
        status, replay = self.request(
            "POST", apply_path, body=action, key=original_key
        )
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, applied)

        rejected_key = "apply-different-owner-01"
        status, rejected = self.request(
            "POST", apply_path, body=action, key=rejected_key
        )
        self.assertEqual(status, 409, rejected)
        self.assertEqual(rejected["error"], "intent_key_mismatch")
        status, unknown = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{rejected_key}"
        )
        self.assertEqual(status, 200, unknown)
        self.assertEqual(unknown["request_status"], "unknown")

        self.restart_server()
        status, original_receipt = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{original_key}"
        )
        self.assertEqual(status, 200, original_receipt)
        self.assertEqual(original_receipt["request_status"], "recorded")
        self.assertEqual(original_receipt["result"], applied)
        status, replay = self.request(
            "POST", apply_path, body=action, key=original_key
        )
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, applied)

        status, rescanned = self.scan("scan-after-intent-key-reject-01")
        self.assertEqual(status, 200, rescanned)

        reconcile_key = "reconcile-after-intent-key-reject-01"
        status, reconciled = self.request(
            "POST",
            plan_path + "/reconcile",
            body=action,
            key=reconcile_key,
        )
        self.assertEqual(status, 200, reconciled)
        self.assertEqual(reconciled["status"], "complete")
        historical_apply = reconciled["result"]
        self.assertIsInstance(historical_apply, dict)
        self.assertTrue(
            historical_apply["record_path"].startswith("library/records/")
        )
        historical_backup = historical_apply["backup"]
        self.assertTrue(historical_backup["directory"].startswith("backups/"))
        self.assertTrue(historical_backup["before"].startswith("backups/"))
        self.assertTrue(historical_backup["evidence"].startswith("backups/"))
        post_json = json.dumps(reconciled, ensure_ascii=False)
        self.assertNotIn(str(self.intake_root), post_json)
        self.assertNotIn(str(self.workbench_root), post_json)

        self.restart_server()
        status, reconcile_receipt = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{reconcile_key}"
        )
        self.assertEqual(status, 200, reconcile_receipt)
        self.assertEqual(reconcile_receipt["request_status"], "recorded")
        self.assertEqual(reconcile_receipt["result"], reconciled)
        get_json = json.dumps(reconcile_receipt, ensure_ascii=False)
        self.assertNotIn(str(self.intake_root), get_json)
        self.assertNotIn(str(self.workbench_root), get_json)

    def test_claimed_competing_apply_key_is_rejected_after_owner_completes(self):
        plan_id, plan_sha256, intake_id = self._create_approved_plan(
            suffix="claim-race"
        )
        plan_path = f"/v1/intake/{intake_id}/plans/{plan_id}"
        apply_path = plan_path + "/apply"
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha256,
        }
        losing_key = "apply-claimed-before-owner-01"
        losing_request = self.intake._request_record(
            losing_key,
            apply_path,
            _encode(action),
            "apply",
            plan_id,
            plan_sha256=plan_sha256,
        )
        self.assertIsNone(
            self.intake.gateway.claim_workbench_http_request(losing_request)
        )

        original_key = "apply-race-original-01"
        status, applied = self.request(
            "POST", apply_path, body=action, key=original_key
        )
        self.assertEqual(status, 200, applied)

        self.restart_server()
        status, rejected = self.request(
            "POST", apply_path, body=action, key=losing_key
        )
        self.assertEqual(status, 409, rejected)
        self.assertEqual(rejected["error"], "intent_key_mismatch")
        status, unknown = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{losing_key}"
        )
        self.assertEqual(status, 200, unknown)
        self.assertEqual(unknown["request_status"], "unknown")
        status, receipt = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{original_key}"
        )
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt["request_status"], "recorded")
        self.assertEqual(receipt["result"], applied)
        status, rescanned = self.scan("scan-after-claim-race-01")
        self.assertEqual(status, 200, rescanned)

    def test_reconcile_records_original_apply_key_atomically_after_file_write(self):
        plan_id, plan_sha256, intake_id = self._create_approved_plan(
            suffix="recover"
        )
        path = f"/v1/intake/{intake_id}/plans/{plan_id}"
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha256,
        }
        original_key = "apply-recover-0001"
        self.intake.gateway._fault_hook = self._fail_apply_after_record
        status, failed = self.request(
            "POST", path + "/apply", body=action, key=original_key
        )
        self.assertEqual(status, 503, failed)
        self.assertEqual(failed["error"], "write_failed")
        self.intake.gateway._fault_hook = None

        status, pending = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{original_key}"
        )
        self.assertEqual(status, 200, pending)
        self.assertEqual(pending["request_status"], "in_progress")
        self.assertEqual(pending["recovery_action"], "reconcile_plan")
        self.assertEqual(pending["plan_status"], "partial")

        self.restart_server()
        status, reconciled = self.request(
            "POST",
            path + "/reconcile",
            body=action,
            key="reconcile-recover-0001",
        )
        self.assertEqual(status, 200, reconciled)
        self.assertEqual(reconciled["status"], "complete")

        status, recovered = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{original_key}"
        )
        self.assertEqual(status, 200, recovered)
        self.assertEqual(recovered["request_status"], "recorded")
        self.assertEqual(recovered["operation"], "apply")
        self.assertEqual(recovered["plan_id"], plan_id)
        self.assertEqual(recovered["result"]["plan_sha256"], plan_sha256)
        self.assertEqual(recovered["result"]["request_key"], original_key)
        self.assertEqual(recovered["result"]["status"], "complete")
        self.assertEqual(recovered["result"]["workspace_id"], self.workspace_id)
        self.assertEqual(recovered["result"]["intake_id"], intake_id)

        status, other = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/other-apply-key-01"
        )
        self.assertEqual(status, 200, other)
        self.assertEqual(other["request_status"], "unknown")

        status, reconcile_receipt = self.request(
            "GET",
            f"/v1/intake/{intake_id}/requests/reconcile-recover-0001",
        )
        self.assertEqual(status, 200, reconcile_receipt)
        self.assertEqual(reconcile_receipt["request_status"], "recorded")
        self.assertEqual(reconcile_receipt["result"], reconciled)

    def test_reconcile_does_not_attribute_another_clients_apply_key(self):
        plan_id, plan_sha256, intake_id = self._create_approved_plan(
            suffix="foreign"
        )
        path = f"/v1/intake/{intake_id}/plans/{plan_id}/apply"
        action = {
            "workspace_id": self.workspace_id,
            "plan_sha256": plan_sha256,
        }
        unrelated_key = "http-unrelated-0001"
        request = self.intake._request_record(
            unrelated_key,
            path,
            _encode(action),
            "apply",
            plan_id,
            plan_sha256=plan_sha256,
        )
        self.assertIsNone(
            self.intake.gateway.claim_workbench_http_request(request)
        )

        self.intake.gateway._fault_hook = self._fail_apply_after_record
        with self.assertRaises(_intake_gateway.GatewayError) as caught:
            self.intake.gateway.apply(
                plan_id,
                "cli-other-client-0001",
                _expected_plan_sha256=plan_sha256,
            )
        self.assertTrue(caught.exception.partial)
        self.intake.gateway._fault_hook = None

        status, reconciled = self.request(
            "POST",
            f"/v1/intake/{intake_id}/plans/{plan_id}/reconcile",
            body=action,
            key="reconcile-foreign-0001",
        )
        self.assertEqual(status, 200, reconciled)
        self.assertEqual(reconciled["status"], "complete")

        status, pending = self.request(
            "GET", f"/v1/intake/{intake_id}/requests/{unrelated_key}"
        )
        self.assertEqual(status, 200, pending)
        self.assertEqual(pending["request_status"], "in_progress")
        self.assertNotEqual(pending.get("result"), reconciled)
        status, other = self.request(
            "GET",
            f"/v1/intake/{intake_id}/requests/cli-other-client-0001",
        )
        self.assertEqual(status, 200, other)
        self.assertEqual(other["request_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
