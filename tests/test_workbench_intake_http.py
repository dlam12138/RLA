"""Synthetic-only regressions for the bound P1/P2 intake HTTP routes."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

import _support

from rla import _intake_gateway, _workbench_http, _workbench_intake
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

    def _write_csl(self, doi: str = "10.5555/synthetic-paper") -> None:
        record = {
            "id": "synthetic-paper-1",
            "citation-key": "synthetic-paper-1",
            "type": "article-journal",
            "title": "Synthetic HTTP intake paper",
            "DOI": doi,
            "author": [{"family": "Example", "given": "Researcher"}],
            "issued": {"date-parts": [[2026]]},
        }
        (self.intake_root / "Inbox" / self.csl_name).write_bytes(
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

    def scan_body(self) -> dict:
        return {
            "workspace_id": self.workspace_id,
            "pdf_name": self.pdf_name,
            "csl_name": self.csl_name,
            "index": 0,
            "version": "published",
            "category_hints": ["Theory"],
        }

    def scan(self, key: str = "scan-key-0001") -> tuple[int, dict]:
        return self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/scan",
            body=self.scan_body(),
            key=key,
        )

    def create_plan(self, candidate_id: str, key: str = "plan-key-0001"):
        return self.request(
            "POST",
            f"/v1/intake/{self.intake_id}/plans",
            body={
                "workspace_id": self.workspace_id,
                "operation": "create",
                "candidate_id": candidate_id,
                "category": "Theory",
            },
            key=key,
        )

    def test_complete_flow_has_safe_stable_projections_and_replays(self):
        status, state = self.request("GET", "/v1/intake")
        self.assertEqual(status, 200)
        self.assertEqual(state["workspace_id"], self.workspace_id)
        self.assertEqual(state["categories"], ["Theory"])

        status, inputs = self.request(
            "GET", f"/v1/intake/{state['intake_id']}/inputs"
        )
        self.assertEqual(status, 200, inputs)
        self.assertIn(self.pdf_name, inputs["pdf_names"])
        self.assertIn(self.csl_name, inputs["csl_names"])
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
        status, plan = self.create_plan(candidate["candidate_id"])
        self.assertEqual(status, 200, plan)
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

        status, projection = self.scan("scan-key-0002")
        self.assertEqual(status, 200, projection)
        self.assertFalse(projection["can_freeze"])
        self.assertEqual(projection["candidate_id"], candidate["candidate_id"])
        self.assertEqual(candidate["duplicate_candidates"], [])
        self.assertIn("duplicate_conflict", projection["blocking_reasons"])
        self.assertTrue(projection["duplicate_candidates"])
        self.assertIn(
            "候选标识已存在；本次只返回更新的复核证据，保留原候选",
            projection["review_reasons"],
        )

        status, request = self.request(
            "GET",
            f"/v1/intake/{self.intake_id}/requests/scan-key-0002",
        )
        self.assertEqual(status, 200, request)
        self.assertEqual(request["request_status"], "recorded")
        self.assertEqual(request["result"], projection)
        self.restart_server()
        status, replay = self.scan("scan-key-0002")
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay, projection)

        after = _intake_gateway.IntakeGateway(self.intake_root).export_snapshot()
        self.assertEqual(after["candidates"], [stored])
        self.assertEqual(len(after["records"]), 1)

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
