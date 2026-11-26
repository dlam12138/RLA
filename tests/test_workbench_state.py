"""Synthetic-only tests for the isolated workbench durable state.

Every test creates one new synthetic workspace under the system temporary
directory. No test reads a real Zotero library, user Vault, note, attachment,
profile, or credential; no test touches the network, the read-only reference
tree, or a remote. Crash windows are simulated by patching one boundary inside
the process and reopening the same synthetic SQLite state.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import queue
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _support

from rla import _workbench_publish as publisher
from rla import _workbench_state as state


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


def request_sha256(route: str, path: str, body: dict) -> str:
    raw = json.dumps(
        body,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(
        b"POST\n"
        + route.encode("ascii")
        + b"\n"
        + path.encode("utf-8")
        + b"\n"
        + hashlib.sha256(raw).hexdigest().encode("ascii")
    ).hexdigest()


class WorkbenchCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-state-test-"
        )
        self.base = Path(self._temp.name)
        self.root = self.base / "workspace"
        self.clock = Clock()
        self.workspace_id = state.init_demo(
            self.root, clock=self.clock
        )

    def tearDown(self) -> None:
        self._temp.cleanup()

    def open(self) -> state.Workbench:
        return state.open_workspace(self.root, clock=self.clock)

    def claim(
        self,
        workbench: state.Workbench,
        key: str,
        route: str,
        path: str,
        body: dict,
    ) -> str:
        digest = request_sha256(route, path, body)
        workbench.idempotency_claim(key, "POST", path, digest)
        return digest

    def post(
        self,
        workbench: state.Workbench,
        key: str,
        route: str,
        path: str,
        body: dict,
        operation,
    ) -> dict:
        digest = request_sha256(route, path, body)
        replay = workbench.idempotency_claim(
            key, "POST", path, digest
        )
        if replay is not None:
            return replay
        result = operation(key)
        workbench.idempotency_finish(key, 200, result)
        return {"status": 200, "body": result}

    def create_approved_publish(
        self,
        workbench: state.Workbench,
        prefix: str,
    ) -> tuple[dict, dict, str, dict]:
        task = self.post(
            workbench,
            f"create-{prefix}",
            "create_task",
            "/v1/tasks",
            {"kind": "publish"},
            lambda key: workbench.create_task(
                "publish", request_key=key
            ),
        )["body"]
        task = self.post(
            workbench,
            f"approve-{prefix}",
            "task_action",
            f"/v1/tasks/{task['id']}/approve",
            {"plan_sha256": task["plan_sha256"]},
            lambda key: workbench.approve(
                task["id"], task["plan_sha256"], request_key=key
            ),
        )["body"]
        run_path = f"/v1/tasks/{task['id']}/run"
        run_body = {"plan_sha256": task["plan_sha256"]}
        return task, run_body, run_path, {"plan_sha256": task["plan_sha256"]}

    def edit_source_title(self) -> None:
        """Change the synthetic CSL file without refreshing the cache."""

        source_path = self.root / "source.csl.json"
        records = json.loads(source_path.read_bytes())
        records[0]["title"] = (
            str(records[0].get("title", "")) + " changed"
        )
        source_path.write_text(
            json.dumps(records, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def write_audit_artifact(
        self, task: dict, handoff: dict
    ) -> str:
        artifact = state.build_paper_audit_artifact(
            handoff["input"]["snapshot"],
            handoff["input"]["paper_id"],
            self.workspace_id,
        )
        raw = state.canonical_json_bytes(artifact)
        target = (
            self.root
            / "results"
            / task["id"]
            / task["attempt_id"]
            / state.AUDIT_FILE_NAME
        )
        target.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()


class PublishReplayTests(WorkbenchCase):
    def test_publish_lifecycle_replays_the_exact_attempt(self) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "publish")
            )
            run_key = "run-publish-1"
            body_digest = self.claim(
                workbench,
                run_key,
                "task_action",
                run_path,
                run_body,
            )
            result = workbench.run(
                task["id"], task["plan_sha256"], request_key=run_key
            )
            workbench.idempotency_finish(run_key, 200, result)
            self.assertEqual(result["status"], "succeeded")
            self.assertGreaterEqual(
                len(result["effects"]),
                len(task["plan"]["changes"]),
            )
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task["plan"]["batch_id"],
            )
        finally:
            workbench.close()

        workbench = self.open()
        try:
            replay = workbench.idempotency_claim(
                run_key, "POST", run_path, body_digest
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"], result)
            self.assertEqual(replay["body"]["id"], task["id"])
            self.assertEqual(
                replay["body"]["attempt_id"], task["attempt_id"]
            )
            self.assertEqual(len(workbench.list_tasks()), 1)
        finally:
            workbench.close()

    def test_interrupted_after_file_write_reconciles_on_expiry(self) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "crash")
            )
            run_key = "run-crash-1"
            body_digest = self.claim(
                workbench,
                run_key,
                "task_action",
                run_path,
                run_body,
            )
            with mock.patch.object(
                state.Workbench,
                "_finish_execution",
                side_effect=RuntimeError("synthetic crash"),
            ):
                with self.assertRaises(RuntimeError):
                    workbench.run(
                        task["id"],
                        task["plan_sha256"],
                        request_key=run_key,
                    )
            self.assertEqual(
                workbench.get_task(task["id"])["status"], "running"
            )
        finally:
            workbench.close()

        # A live bounded lease is not stolen by a second process.
        workbench = self.open()
        try:
            self.assertEqual(
                workbench.get_task(task["id"])["status"], "running"
            )
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.idempotency_claim(
                    run_key, "POST", run_path, body_digest
                )
            self.assertEqual(caught.exception.code, "idempotency_in_progress")
        finally:
            workbench.close()

        self.clock.advance(state.DEFAULT_LEASE_TTL_SECONDS + 1)
        workbench = self.open()
        try:
            reconciled = workbench.get_task(task["id"])
            self.assertEqual(reconciled["status"], "succeeded")
            self.assertEqual(reconciled["attempt_id"], task["attempt_id"])
            replay = workbench.idempotency_claim(
                run_key, "POST", run_path, body_digest
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"]["status"], "succeeded")
            self.assertEqual(
                replay["body"]["attempt_id"], task["attempt_id"]
            )
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task["plan"]["batch_id"],
            )
        finally:
            workbench.close()

    def test_interrupted_before_file_write_reconciles_for_review(
        self,
    ) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "noeffect")
            )
            run_key = "run-noeffect-1"
            body_digest = self.claim(
                workbench,
                run_key,
                "task_action",
                run_path,
                run_body,
            )
            with mock.patch.object(
                publisher, "publish", side_effect=OSError("synthetic")
            ):
                with mock.patch.object(
                    state.Workbench,
                    "_finish_execution",
                    side_effect=RuntimeError("synthetic crash"),
                ):
                    with self.assertRaises(RuntimeError):
                        workbench.run(
                            task["id"],
                            task["plan_sha256"],
                            request_key=run_key,
                        )
        finally:
            workbench.close()

        self.clock.advance(state.DEFAULT_LEASE_TTL_SECONDS + 1)
        workbench = self.open()
        try:
            reconciled = workbench.get_task(task["id"])
            self.assertEqual(reconciled["status"], "needs_review")
            self.assertEqual(
                reconciled["error"], "verification_failed"
            )
            self.assertEqual(reconciled["effects"], [])
            replay = workbench.idempotency_claim(
                run_key, "POST", run_path, body_digest
            )
            self.assertEqual(
                replay["body"]["status"], "needs_review"
            )
            self.assertEqual(
                replay["body"]["attempt_id"], task["attempt_id"]
            )
        finally:
            workbench.close()

    def test_old_run_key_does_not_follow_a_later_retry(self) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "retry")
            )
            run_key = "run-before-retry"
            body_digest = self.claim(
                workbench,
                run_key,
                "task_action",
                run_path,
                run_body,
            )
            with mock.patch.object(
                publisher, "publish", side_effect=OSError("synthetic")
            ):
                with mock.patch.object(
                    state.Workbench,
                    "_finish_execution",
                    side_effect=RuntimeError("synthetic crash"),
                ):
                    with self.assertRaises(RuntimeError):
                        workbench.run(
                            task["id"],
                            task["plan_sha256"],
                            request_key=run_key,
                        )
            old_attempt = task["attempt_id"]
        finally:
            workbench.close()

        self.clock.advance(state.DEFAULT_LEASE_TTL_SECONDS + 1)
        workbench = self.open()
        try:
            replay = workbench.idempotency_claim(
                run_key, "POST", run_path, body_digest
            )
            self.assertEqual(replay["body"]["attempt_id"], old_attempt)
            self.assertEqual(
                replay["body"]["status"], "needs_review"
            )

            retried = self.post(
                workbench,
                "retry-key",
                "task_action",
                f"/v1/tasks/{task['id']}/retry",
                {},
                lambda key: workbench.retry(
                    task["id"], request_key=key
                ),
            )["body"]
            self.assertNotEqual(retried["attempt_id"], old_attempt)
            self.assertEqual(retried["status"], "awaiting_approval")

            replay_again = workbench.idempotency_claim(
                run_key, "POST", run_path, body_digest
            )
            self.assertEqual(
                replay_again["body"]["attempt_id"], old_attempt
            )
            self.assertEqual(
                replay_again["body"]["status"], "needs_review"
            )
            self.assertEqual(
                workbench.get_task(task["id"])["attempt_id"],
                retried["attempt_id"],
            )
        finally:
            workbench.close()


class CompletionTimeTests(WorkbenchCase):
    def test_finish_events_use_the_completion_time(self) -> None:
        workbench = self.open()
        try:
            task, _, _, _ = self.create_approved_publish(
                workbench, "completion-time"
            )
            real_publish = publisher.publish

            def publish_slowly(root, plan):
                result = real_publish(root, plan)
                self.clock.advance(14)
                return result

            with mock.patch.object(
                publisher, "publish", side_effect=publish_slowly
            ):
                ran = workbench.run(
                    task["id"], task["plan_sha256"]
                )
            self.assertEqual(ran["status"], "succeeded")
            started = [
                event
                for event in ran["events"]
                if event["type"] == "run_started"
            ][-1]
            verified = [
                event
                for event in ran["events"]
                if event["type"] == "publication_verified"
            ][-1]
            finished = ran["events"][-1]
            self.assertEqual(finished["type"], "succeeded")
            self.assertNotEqual(started["at"], verified["at"])
            self.assertEqual(verified["at"], finished["at"])
            self.assertEqual(
                finished["at"],
                state._isoformat(self.clock.value),
            )
        finally:
            workbench.close()


class IdempotencyRecoveryTests(WorkbenchCase):
    def test_claim_without_a_committed_business_change_is_reclaimed(
        self,
    ) -> None:
        path = "/v1/tasks"
        body = {"kind": "paper_audit", "paper_id": "p01"}
        digest = request_sha256("create_task", path, body)
        workbench = self.open()
        try:
            self.assertIsNone(
                workbench.idempotency_claim(
                    "orphan-key", "POST", path, digest
                )
            )
        finally:
            workbench.close()

        workbench = self.open()
        try:
            self.assertIsNone(
                workbench.idempotency_claim(
                    "orphan-key", "POST", path, digest
                )
            )
            task = workbench.create_task(
                "paper_audit", "p01", request_key="orphan-key"
            )
            replay = workbench.idempotency_claim(
                "orphan-key", "POST", path, digest
            )
            self.assertEqual(replay["body"]["id"], task["id"])
            self.assertEqual(replay["body"]["status"], "awaiting_approval")
            self.assertEqual(len(workbench.list_tasks()), 1)
        finally:
            workbench.close()

    def test_same_key_with_different_input_is_rejected(self) -> None:
        path = "/v1/tasks"
        body = {"kind": "publish"}
        digest = request_sha256("create_task", path, body)
        workbench = self.open()
        try:
            self.assertIsNone(
                workbench.idempotency_claim(
                    "same-key", "POST", path, digest
                )
            )
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.idempotency_claim(
                    "same-key",
                    "POST",
                    path,
                    request_sha256(
                        "create_task", path, {"kind": "paper_audit"}
                    ),
                )
            self.assertEqual(
                caught.exception.code, "idempotency_conflict"
            )
            workbench.create_task("publish", request_key="same-key")
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.idempotency_claim(
                    "same-key", "POST", "/v1/refresh", digest
                )
            self.assertEqual(
                caught.exception.code, "idempotency_conflict"
            )
        finally:
            workbench.close()

    def test_pending_claim_in_the_same_process_is_in_progress(self) -> None:
        workbench = self.open()
        try:
            digest = request_sha256(
                "create_task", "/v1/tasks", {"kind": "publish"}
            )
            self.assertIsNone(
                workbench.idempotency_claim(
                    "pending-key", "POST", "/v1/tasks", digest
                )
            )
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.idempotency_claim(
                    "pending-key", "POST", "/v1/tasks", digest
                )
            self.assertEqual(
                caught.exception.code, "idempotency_in_progress"
            )
        finally:
            workbench.close()

    def test_bound_claim_recovers_in_the_same_process_after_expiry(
        self,
    ) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = self.create_approved_publish(
                workbench, "same-process"
            )
            run_key = "same-process-run"
            digest = self.claim(
                workbench, run_key, "task_action", run_path, run_body
            )
            with mock.patch.object(
                state.Workbench,
                "_finish_execution",
                side_effect=RuntimeError("synthetic transient"),
            ):
                with self.assertRaises(RuntimeError):
                    workbench.run(
                        task["id"],
                        task["plan_sha256"],
                        request_key=run_key,
                    )
            # The live bounded lease still blocks recovery even in the
            # process that owns the binding.
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.idempotency_claim(
                    run_key, "POST", run_path, digest
                )
            self.assertEqual(
                caught.exception.code, "idempotency_in_progress"
            )
            self.clock.advance(state.DEFAULT_LEASE_TTL_SECONDS + 1)
            replay = workbench.idempotency_claim(
                run_key, "POST", run_path, digest
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"]["status"], "succeeded")
            self.assertEqual(
                replay["body"]["attempt_id"], task["attempt_id"]
            )
            self.assertEqual(
                workbench.get_task(task["id"])["status"], "succeeded"
            )
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task["plan"]["batch_id"],
            )
        finally:
            workbench.close()

    def test_reading_response_is_persisted_exactly(self) -> None:
        workbench = self.open()
        try:
            first = self.post(
                workbench,
                "reading-1",
                "reading",
                "/v1/reading-events",
                {"paper_id": "p01", "status": "read"},
                lambda key: workbench.record_reading(
                    "p01", "read", request_key=key
                ),
            )
            self.assertEqual(first["body"]["reading"], {"p01": "read"})
            self.post(
                workbench,
                "reading-2",
                "reading",
                "/v1/reading-events",
                {"paper_id": "p02", "status": "deep_read"},
                lambda key: workbench.record_reading(
                    "p02", "deep_read", request_key=key
                ),
            )
            replay = workbench.idempotency_claim(
                "reading-1",
                "POST",
                "/v1/reading-events",
                request_sha256(
                    "reading",
                    "/v1/reading-events",
                    {"paper_id": "p01", "status": "read"},
                ),
            )
            self.assertEqual(replay["body"], first["body"])
            self.assertEqual(replay["body"]["reading"], {"p01": "read"})
        finally:
            workbench.close()


class ApprovalInvalidationTests(WorkbenchCase):
    def test_source_change_invalidates_approval_and_replays_error(
        self,
    ) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "source")
            )
            source_path = self.root / "source.csl.json"
            records = json.loads(source_path.read_bytes())
            records[0]["title"] = (
                str(records[0].get("title", "")) + " changed"
            )
            source_path.write_text(
                json.dumps(records, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            workbench.refresh(request_key="source-refresh")
            digest = self.claim(
                workbench,
                "source-run",
                "task_action",
                run_path,
                run_body,
            )
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.run(
                    task["id"],
                    task["plan_sha256"],
                    request_key="source-run",
                )
            self.assertEqual(caught.exception.code, "stale_plan")
            current = workbench.get_task(task["id"])
            self.assertEqual(current["status"], "needs_review")
            self.assertEqual(current["error"], "stale_plan")
            replay = workbench.idempotency_claim(
                "source-run", "POST", run_path, digest
            )
            self.assertEqual(replay["status"], 409)
            self.assertEqual(replay["body"], {"error": "stale_plan"})
            self.assertEqual(
                workbench.get_task(task["id"])["events"],
                current["events"],
            )
        finally:
            workbench.close()

    def test_target_drift_invalidates_approval_and_replays_error(
        self,
    ) -> None:
        workbench = self.open()
        try:
            first, _, _, _ = self.create_approved_publish(
                workbench, "target-first"
            )
            first = workbench.run(
                first["id"], first["plan_sha256"]
            )
            self.assertEqual(first["status"], "succeeded")
            active_batch = workbench.snapshot_response()["active_batch"]
            self.assertEqual(active_batch, first["plan"]["batch_id"])

            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "target-second")
            )
            generated = (
                self.root / "vault" / "Generated" / active_batch
            )
            target = sorted(generated.glob("*.md"))[0]
            with target.open("ab") as handle:
                handle.write(b"\nsynthetic drift\n")
            digest = self.claim(
                workbench,
                "target-run",
                "task_action",
                run_path,
                run_body,
            )
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.run(
                    task["id"],
                    task["plan_sha256"],
                    request_key="target-run",
                )
            self.assertEqual(caught.exception.code, "target_changed")
            current = workbench.get_task(task["id"])
            self.assertEqual(current["status"], "needs_review")
            self.assertEqual(current["error"], "target_changed")
            replay = workbench.idempotency_claim(
                "target-run", "POST", run_path, digest
            )
            self.assertEqual(replay["status"], 409)
            self.assertEqual(
                replay["body"], {"error": "target_changed"}
            )
            self.assertFalse(
                (
                    self.root
                    / "vault"
                    / "Generated"
                    / task["plan"]["batch_id"]
                ).exists()
            )
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                active_batch,
            )
        finally:
            workbench.close()


class DirectSourceDriftTests(WorkbenchCase):
    def test_approval_reads_the_source_without_a_refresh(self) -> None:
        workbench = self.open()
        try:
            task = workbench.create_task("publish")
            self.edit_source_title()
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.approve(task["id"], task["plan_sha256"])
            self.assertEqual(caught.exception.code, "stale_plan")
            current = workbench.get_task(task["id"])
            self.assertEqual(current["status"], "awaiting_approval")
            self.assertIsNone(current["approval"])
            self.assertEqual(current["plan_sha256"], task["plan_sha256"])

            workbench.refresh()
            previewed = workbench.preview(task["id"])
            self.assertEqual(previewed["status"], "awaiting_approval")
            self.assertNotEqual(
                previewed["plan_sha256"], task["plan_sha256"]
            )
            approved = workbench.approve(
                previewed["id"], previewed["plan_sha256"]
            )
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(
                approved["plan"]["source_version"],
                workbench.snapshot_response()["snapshot"]["version"],
            )
        finally:
            workbench.close()

    def test_run_rechecks_the_source_after_the_lease(self) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "unrefreshed-run")
            )
            # The cached snapshot still matches the frozen plan; only the
            # files on disk changed. The run must not activate a batch
            # built from the outdated version.
            self.edit_source_title()
            digest = self.claim(
                workbench,
                "unrefreshed-run-key",
                "task_action",
                run_path,
                run_body,
            )
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.run(
                    task["id"],
                    task["plan_sha256"],
                    request_key="unrefreshed-run-key",
                )
            self.assertEqual(caught.exception.code, "stale_plan")
            current = workbench.get_task(task["id"])
            self.assertEqual(current["status"], "needs_review")
            self.assertEqual(current["error"], "stale_plan")
            self.assertEqual(current["effects"], [])
            self.assertIsNone(
                workbench.snapshot_response()["active_batch"]
            )
            self.assertFalse(
                (
                    self.root
                    / "vault"
                    / "Generated"
                    / task["plan"]["batch_id"]
                ).exists()
            )
            replay = workbench.idempotency_claim(
                "unrefreshed-run-key",
                "POST",
                run_path,
                digest,
            )
            self.assertEqual(replay["status"], 409)
            self.assertEqual(replay["body"], {"error": "stale_plan"})

            # Refresh and a new preview recover the task; the released
            # lease does not leave it stuck as busy.
            workbench.refresh()
            previewed = workbench.preview(task["id"])
            approved = workbench.approve(
                previewed["id"], previewed["plan_sha256"]
            )
            ran = workbench.run(
                approved["id"], approved["plan_sha256"]
            )
            self.assertEqual(ran["status"], "succeeded")
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                approved["plan"]["batch_id"],
            )
        finally:
            workbench.close()

    def test_finish_keeps_effects_when_the_source_drifts(self) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "drift-finish")
            )
            digest = self.claim(
                workbench,
                "drift-finish-key",
                "task_action",
                run_path,
                run_body,
            )
            real_publish = publisher.publish

            def publish_then_drift(root, plan):
                result = real_publish(root, plan)
                self.edit_source_title()
                return result

            with mock.patch.object(
                publisher, "publish", side_effect=publish_then_drift
            ):
                ran = workbench.run(
                    task["id"],
                    task["plan_sha256"],
                    request_key="drift-finish-key",
                )
            self.assertEqual(ran["status"], "needs_review")
            self.assertEqual(ran["error"], "source_changed")
            self.assertEqual(ran["attempt_id"], task["attempt_id"])
            self.assertGreaterEqual(
                len(ran["effects"]), len(task["plan"]["changes"])
            )
            generated = (
                self.root
                / "vault"
                / "Generated"
                / task["plan"]["batch_id"]
            )
            self.assertTrue(generated.is_dir())
            self.assertIsNone(
                workbench.snapshot_response()["active_batch"]
            )
            replay = workbench.idempotency_claim(
                "drift-finish-key",
                "POST",
                run_path,
                digest,
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"], ran)
        finally:
            workbench.close()

        # Reopening must not promote the stale batch during reconciliation.
        workbench = self.open()
        try:
            self.assertEqual(
                workbench.get_task(task["id"])["status"], "needs_review"
            )
            self.assertEqual(
                workbench.get_task(task["id"])["error"], "source_changed"
            )
            self.assertIsNone(
                workbench.snapshot_response()["active_batch"]
            )
        finally:
            workbench.close()

    def test_reconcile_does_not_activate_a_changed_source(self) -> None:
        workbench = self.open()
        try:
            task, run_body, run_path, _ = (
                self.create_approved_publish(workbench, "drift-crash")
            )
            digest = self.claim(
                workbench,
                "drift-crash-key",
                "task_action",
                run_path,
                run_body,
            )
            real_publish = publisher.publish

            def publish_then_drift(root, plan):
                result = real_publish(root, plan)
                self.edit_source_title()
                return result

            with mock.patch.object(
                publisher, "publish", side_effect=publish_then_drift
            ):
                with mock.patch.object(
                    state.Workbench,
                    "_finish_execution",
                    side_effect=RuntimeError("synthetic crash"),
                ):
                    with self.assertRaises(RuntimeError):
                        workbench.run(
                            task["id"],
                            task["plan_sha256"],
                            request_key="drift-crash-key",
                        )
            self.assertEqual(
                workbench.get_task(task["id"])["status"], "running"
            )
        finally:
            workbench.close()

        self.clock.advance(state.DEFAULT_LEASE_TTL_SECONDS + 1)
        workbench = self.open()
        try:
            reconciled = workbench.get_task(task["id"])
            self.assertEqual(reconciled["status"], "needs_review")
            self.assertEqual(reconciled["error"], "source_changed")
            self.assertEqual(reconciled["attempt_id"], task["attempt_id"])
            self.assertGreaterEqual(
                len(reconciled["effects"]), len(task["plan"]["changes"])
            )
            self.assertIsNone(
                workbench.snapshot_response()["active_batch"]
            )
            replay = workbench.idempotency_claim(
                "drift-crash-key",
                "POST",
                run_path,
                digest,
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"]["status"], "needs_review")
            self.assertEqual(
                replay["body"]["error"], "source_changed"
            )
        finally:
            workbench.close()

        workbench = self.open()
        try:
            self.assertIsNone(
                workbench.snapshot_response()["active_batch"]
            )
            self.assertEqual(
                workbench.get_task(task["id"])["status"], "needs_review"
            )
        finally:
            workbench.close()


class ActivationRaceTests(WorkbenchCase):
    def test_late_reconcile_keeps_the_other_writer_active(self) -> None:
        workbench = self.open()
        try:
            task_a, run_body_a, run_path_a, _ = (
                self.create_approved_publish(workbench, "race-a")
            )
            task_b, _, _, _ = self.create_approved_publish(
                workbench, "race-b"
            )
            # Both plans were frozen against the same baseline.
            self.assertEqual(
                task_a["plan"]["previous_batch"],
                task_b["plan"]["previous_batch"],
            )
            key_a = "race-a-run"
            digest_a = self.claim(
                workbench, key_a, "task_action", run_path_a, run_body_a
            )
            # Writer A writes its batch and then stops before activation.
            with mock.patch.object(
                state.Workbench,
                "_finish_execution",
                side_effect=RuntimeError("synthetic crash"),
            ):
                with self.assertRaises(RuntimeError):
                    workbench.run(
                        task_a["id"],
                        task_a["plan_sha256"],
                        request_key=key_a,
                    )
            self.assertEqual(
                workbench.get_task(task_a["id"])["status"], "running"
            )
            self.clock.advance(state.DEFAULT_LEASE_TTL_SECONDS + 1)
            # Writer B publishes and activates from the same baseline.
            ran_b = workbench.run(
                task_b["id"], task_b["plan_sha256"]
            )
            self.assertEqual(ran_b["status"], "succeeded")
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task_b["plan"]["batch_id"],
            )

            # A's old request triggers reconciliation. Its bytes are
            # intact, but its baseline is no longer active, so it must
            # keep B's activation and leave A's effects for review.
            replay = workbench.idempotency_claim(
                key_a, "POST", run_path_a, digest_a
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"]["status"], "needs_review")
            self.assertEqual(
                replay["body"]["error"], "target_changed"
            )
            self.assertEqual(
                replay["body"]["attempt_id"], task_a["attempt_id"]
            )
            self.assertGreaterEqual(
                len(replay["body"]["effects"]),
                len(task_a["plan"]["changes"]),
            )
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task_b["plan"]["batch_id"],
            )
            self.assertTrue(
                (
                    self.root
                    / "vault"
                    / "Generated"
                    / task_a["plan"]["batch_id"]
                ).is_dir()
            )
        finally:
            workbench.close()

    def test_finish_does_not_override_a_newer_active_batch(self) -> None:
        workbench = self.open()
        try:
            task_a, _, _, _ = self.create_approved_publish(
                workbench, "finish-a"
            )
            task_b, run_body_b, run_path_b, _ = (
                self.create_approved_publish(workbench, "finish-b")
            )
            ran_a = workbench.run(
                task_a["id"], task_a["plan_sha256"]
            )
            self.assertEqual(ran_a["status"], "succeeded")
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task_a["plan"]["batch_id"],
            )
            digest_b = self.claim(
                workbench,
                "finish-b-run",
                "task_action",
                run_path_b,
                run_body_b,
            )
            # The open-time target check passes, then another writer's
            # activation lands before this run finishes.
            with mock.patch.object(
                state.Workbench,
                "_target_changed",
                side_effect=[False, True],
            ):
                ran_b = workbench.run(
                    task_b["id"],
                    task_b["plan_sha256"],
                    request_key="finish-b-run",
                )
            self.assertEqual(ran_b["status"], "needs_review")
            self.assertEqual(ran_b["error"], "target_changed")
            self.assertGreaterEqual(
                len(ran_b["effects"]),
                len(task_b["plan"]["changes"]),
            )
            self.assertEqual(
                workbench.snapshot_response()["active_batch"],
                task_a["plan"]["batch_id"],
            )
            replay = workbench.idempotency_claim(
                "finish-b-run",
                "POST",
                run_path_b,
                digest_b,
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"], ran_b)
        finally:
            workbench.close()


class RetryConcurrencyTests(WorkbenchCase):
    def test_retry_rejects_a_concurrent_replacement(self) -> None:
        workbench = self.open()
        try:
            task = workbench.create_task("paper_audit", "p01")
            approved = workbench.approve(
                task["id"], task["plan_sha256"]
            )
            waiting = workbench.run(
                approved["id"], approved["plan_sha256"]
            )
            self.assertEqual(waiting["status"], "waiting_for_acp")
            attempt_id = waiting["attempt_id"]
            retry_path = f"/v1/tasks/{task['id']}/retry"
            digest = request_sha256("task_action", retry_path, {})
            self.assertIsNone(
                workbench.idempotency_claim(
                    "retry-race", "POST", retry_path, digest
                )
            )
            real_plan = state.Workbench._audit_plan

            def plan_then_cancel(instance, *args, **kwargs):
                result = real_plan(instance, *args, **kwargs)
                workbench.cancel(task["id"])
                return result

            with mock.patch.object(
                state.Workbench, "_audit_plan", plan_then_cancel
            ):
                with self.assertRaises(state.WorkbenchError) as caught:
                    workbench.retry(
                        task["id"], request_key="retry-race"
                    )
            self.assertEqual(caught.exception.code, "invalid_state")
            current = workbench.get_task(task["id"])
            self.assertEqual(current["status"], "cancelled")
            self.assertEqual(current["attempt_id"], attempt_id)
            self.assertEqual(current["plan_sha256"], waiting["plan_sha256"])
            # The rejected request never bound the key, so it is
            # recoverable instead of replaying a stale attempt.
            workbench.idempotency_abort_unbound("retry-race")
            self.assertIsNone(workbench.idempotency_lookup("retry-race"))
            retried = workbench.retry(task["id"])
            self.assertEqual(retried["status"], "awaiting_approval")
            self.assertNotEqual(retried["attempt_id"], attempt_id)
        finally:
            workbench.close()


class AuditResultTests(WorkbenchCase):
    def test_handoff_and_verified_result_replay(self) -> None:
        workbench = self.open()
        try:
            task = self.post(
                workbench,
                "audit-create",
                "create_task",
                "/v1/tasks",
                {"kind": "paper_audit", "paper_id": "p01"},
                lambda key: workbench.create_task(
                    "paper_audit", "p01", request_key=key
                ),
            )["body"]
            task = self.post(
                workbench,
                "audit-approve",
                "task_action",
                f"/v1/tasks/{task['id']}/approve",
                {"plan_sha256": task["plan_sha256"]},
                lambda key: workbench.approve(
                    task["id"], task["plan_sha256"], request_key=key
                ),
            )["body"]
            run_path = f"/v1/tasks/{task['id']}/run"
            run_body = {"plan_sha256": task["plan_sha256"]}
            handoff = self.post(
                workbench,
                "audit-run",
                "task_action",
                run_path,
                run_body,
                lambda key: workbench.run(
                    task["id"], task["plan_sha256"], request_key=key
                ),
            )["body"]
            self.assertEqual(handoff["status"], "waiting_for_acp")
            self.assertIsNotNone(handoff["handoff"])
            self.assertEqual(
                handoff["handoff"]["attempt_id"], task["attempt_id"]
            )
            self.assertIn(
                "results/", handoff["handoff"]["artifact_path"]
            )
            replay_run = workbench.idempotency_claim(
                "audit-run",
                "POST",
                run_path,
                request_sha256(
                    "task_action", run_path, run_body
                ),
            )
            self.assertEqual(replay_run["body"], handoff)

            artifact_sha256 = self.write_audit_artifact(
                task, handoff["handoff"]
            )
            payload = {
                "task_id": task["id"],
                "attempt_id": task["attempt_id"],
                "input_sha256": task["input_sha256"],
                "artifact_sha256": artifact_sha256,
            }
            result_path = f"/v1/tasks/{task['id']}/result"
            result = self.post(
                workbench,
                "audit-result",
                "task_action",
                result_path,
                payload,
                lambda key: workbench.result(
                    task["id"], payload, request_key=key
                ),
            )["body"]
            self.assertEqual(result["status"], "succeeded")
        finally:
            workbench.close()

        workbench = self.open()
        try:
            replay = workbench.idempotency_claim(
                "audit-result",
                "POST",
                result_path,
                request_sha256(
                    "task_action", result_path, payload
                ),
            )
            self.assertEqual(replay["status"], 200)
            self.assertEqual(replay["body"]["status"], "succeeded")
            self.assertEqual(
                replay["body"]["attempt_id"], task["attempt_id"]
            )
        finally:
            workbench.close()

    def test_rejected_result_is_recorded_and_recoverable(self) -> None:
        workbench = self.open()
        try:
            task = workbench.create_task(
                "paper_audit", "p01", request_key="reject-create"
            )
            task = workbench.approve(
                task["id"],
                task["plan_sha256"],
                request_key="reject-approve",
            )
            task = workbench.run(
                task["id"],
                task["plan_sha256"],
                request_key="reject-run",
            )
            target = (
                self.root
                / "results"
                / task["id"]
                / task["attempt_id"]
                / state.AUDIT_FILE_NAME
            )
            target.write_bytes(b'{"kind":"wrong"}\n')
            raw = target.read_bytes()
            payload = {
                "task_id": task["id"],
                "attempt_id": task["attempt_id"],
                "input_sha256": task["input_sha256"],
                "artifact_sha256": hashlib.sha256(raw).hexdigest(),
            }
            result_path = f"/v1/tasks/{task['id']}/result"
            rejected = self.post(
                workbench,
                "reject-result",
                "task_action",
                result_path,
                payload,
                lambda key: workbench.result(
                    task["id"], payload, request_key=key
                ),
            )["body"]
            self.assertEqual(rejected["status"], "needs_review")
            self.assertEqual(rejected["error"], "artifact_mismatch")
            replay = workbench.idempotency_claim(
                "reject-result",
                "POST",
                result_path,
                request_sha256(
                    "task_action", result_path, payload
                ),
            )
            self.assertEqual(replay["body"], rejected)
        finally:
            workbench.close()


class AutomaticAuditStateTests(WorkbenchCase):
    def create_waiting(self, workbench, paper_id="p01"):
        task = workbench.create_task(
            "paper_audit", paper_id, executor=state.AUTO_AUDIT_EXECUTOR
        )
        self.assertEqual(task["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR)
        self.assertEqual(
            task["plan"]["result_policy"], state.AUTO_AUDIT_RESULT_POLICY
        )
        previewed = workbench.preview(task["id"])
        self.assertEqual(
            previewed["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR
        )
        approved = workbench.approve(
            task["id"], previewed["plan_sha256"]
        )
        return task, workbench.run(task["id"], approved["plan_sha256"])

    def auto_result_payload(self, task, handoff, *, mode="bridge-success-v1"):
        payload = {
            "workspace_id": self.workspace_id,
            "task_id": task["id"],
            "attempt_id": task["attempt_id"],
            "input_sha256": task["input_sha256"],
            "plan_sha256": task["plan_sha256"],
            "mode": mode,
        }
        if mode == "bridge-success-v1":
            artifact = state.build_paper_audit_artifact(
                handoff["input"]["snapshot"],
                handoff["input"]["paper_id"],
                self.workspace_id,
            )
            payload["artifact_sha256"] = state.sha256_hex(
                state.canonical_json_bytes(artifact)
            )
        else:
            payload["error"] = "worker_failed"
        return payload

    def test_automatic_handoff_carries_fixed_lease_and_rejects_after_cancel(self):
        workbench = self.open()
        try:
            task, waiting = self.create_waiting(workbench)
            handoff = waiting["handoff"]
            self.assertEqual(
                set(handoff),
                {
                    "task_id",
                    "attempt_id",
                    "input_sha256",
                    "artifact_path",
                    "instructions",
                    "input",
                    "lease_expires_at",
                },
            )
            expires = handoff["lease_expires_at"]
            self.clock.advance(10)
            self.assertEqual(workbench.handoff(task["id"])["handoff"], handoff)
            connection = workbench._connect()
            try:
                lease = connection.execute(
                    "SELECT * FROM leases WHERE name = ?",
                    ("paper_audit:" + task["id"],),
                ).fetchone()
            finally:
                connection.close()
            self.assertEqual(lease["owner"], task["attempt_id"])
            self.assertEqual(lease["attempt_id"], task["attempt_id"])
            self.assertEqual(
                lease["source_version"], task["plan"]["snapshot_version"]
            )
            self.assertEqual(
                state._isoformat(
                    datetime.fromtimestamp(lease["expires_at"], timezone.utc)
                ),
                expires,
            )
            workbench.cancel(task["id"])
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.handoff(task["id"])
            self.assertEqual(caught.exception.code, "invalid_state")
            self.assertEqual(workbench.get_task(task["id"])["status"], "cancelled")
        finally:
            workbench.close()

    def test_automatic_result_excludes_manual_payload_and_writes_one_file(self):
        workbench = self.open()
        try:
            task, waiting = self.create_waiting(workbench)
            manual_payload = {
                "task_id": task["id"],
                "attempt_id": task["attempt_id"],
                "input_sha256": task["input_sha256"],
                "artifact_sha256": "a" * 64,
            }
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.result(task["id"], manual_payload)
            self.assertEqual(caught.exception.code, "result_mode_mismatch")

            payload = self.auto_result_payload(task, waiting["handoff"])
            result = workbench.result(task["id"], payload)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(
                result["effects"], [task["plan"]["artifact_path"]]
            )
            target = (
                self.root
                / "results"
                / task["id"]
                / task["attempt_id"]
                / state.AUDIT_FILE_NAME
            )
            expected = state.canonical_json_bytes(
                state.build_paper_audit_artifact(
                    waiting["handoff"]["input"]["snapshot"],
                    "p01",
                    self.workspace_id,
                )
            )
            self.assertEqual(target.read_bytes(), expected)
            with self.assertRaises(state.WorkbenchError) as caught:
                workbench.result(task["id"], payload)
            self.assertEqual(caught.exception.code, "invalid_state")
        finally:
            workbench.close()

    def test_automatic_failure_and_retry_preserve_selected_executor(self):
        workbench = self.open()
        try:
            task, waiting = self.create_waiting(workbench)
            failed = workbench.result(
                task["id"],
                self.auto_result_payload(
                    task, waiting["handoff"], mode="bridge-failure-v1"
                ),
            )
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["error"], "worker_failed")
            retried = workbench.retry(task["id"])
            self.assertEqual(retried["status"], "awaiting_approval")
            self.assertEqual(
                retried["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR
            )
            self.assertNotEqual(retried["attempt_id"], task["attempt_id"])
            self.assertNotEqual(retried["plan_sha256"], task["plan_sha256"])
            self.assertIsNone(retried["approval"])
        finally:
            workbench.close()

    def test_crash_after_exclusive_write_is_reconciled_for_review(self):
        workbench = self.open()
        task, waiting = self.create_waiting(workbench)
        payload = self.auto_result_payload(task, waiting["handoff"])
        catalog = state._catalog()
        original_write = catalog.write_new

        def write_then_crash(path, data):
            original_write(path, data)
            raise RuntimeError("simulated process stop after file creation")

        try:
            with mock.patch.object(catalog, "write_new", write_then_crash):
                with self.assertRaises(RuntimeError):
                    workbench.result(task["id"], payload)
        finally:
            workbench.close()
        self.assertTrue(
            (
                self.root
                / "results"
                / task["id"]
                / task["attempt_id"]
                / state.AUDIT_FILE_NAME
            ).is_file()
        )
        workbench = self.open()
        try:
            reconciled = workbench.get_task(task["id"])
            self.assertEqual(reconciled["status"], "needs_review")
            self.assertEqual(reconciled["error"], "artifact_unverified")
            self.assertEqual(reconciled["effects"], [task["plan"]["artifact_path"]])
        finally:
            workbench.close()

    def test_late_manual_rejection_cannot_overwrite_cancelled_or_succeeded(self):
        workbench = self.open()
        try:
            task = workbench.create_task("paper_audit", "p01")
            approved = workbench.approve(task["id"], task["plan_sha256"])
            waiting = workbench.run(task["id"], approved["plan_sha256"])
            artifact_sha = self.write_audit_artifact(task, waiting["handoff"])
            path = waiting["handoff"]["artifact_path"]
            workbench.cancel(task["id"])
            with self.assertRaises(state.WorkbenchError) as cancelled_error:
                workbench._reject_result(
                    task["id"],
                    task["attempt_id"],
                    path,
                    "artifact_invalid",
                    state._isoformat(self.clock()),
                    input_sha256=task["input_sha256"],
                    plan_sha256=task["plan_sha256"],
                )
            self.assertEqual(cancelled_error.exception.code, "invalid_state")
            self.assertEqual(workbench.get_task(task["id"])["status"], "cancelled")

            task2 = workbench.create_task("paper_audit", "p01")
            approved2 = workbench.approve(task2["id"], task2["plan_sha256"])
            waiting2 = workbench.run(task2["id"], approved2["plan_sha256"])
            artifact_sha2 = self.write_audit_artifact(task2, waiting2["handoff"])
            payload = {
                "task_id": task2["id"],
                "attempt_id": task2["attempt_id"],
                "input_sha256": task2["input_sha256"],
                "artifact_sha256": artifact_sha2,
            }
            succeeded = workbench.result(task2["id"], payload)
            self.assertEqual(succeeded["status"], "succeeded")
            with self.assertRaises(state.WorkbenchError) as success_error:
                workbench._reject_result(
                    task2["id"],
                    task2["attempt_id"],
                    waiting2["handoff"]["artifact_path"],
                    "artifact_invalid",
                    state._isoformat(self.clock()),
                    input_sha256=task2["input_sha256"],
                    plan_sha256=task2["plan_sha256"],
                )
            self.assertEqual(success_error.exception.code, "invalid_state")
            self.assertEqual(workbench.get_task(task2["id"])["status"], "succeeded")
        finally:
            workbench.close()


def workspace_files(root: Path) -> dict[str, bytes]:
    """Snapshot files except SQLite WAL journal and SHM index side files.

    The static fixture closes its writer before this snapshot, so the main
    database holds the committed data. Side files created or retained by the
    read-only check are allowed and left in place.
    """

    sidecars = {
        state.DB_FILE_NAME + "-wal",
        state.DB_FILE_NAME + "-shm",
    }
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name in sidecars:
            continue
        files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


class StateStartupCompatibilityTests(WorkbenchCase):
    def database(self) -> Path:
        return self.root / "state" / state.DB_FILE_NAME

    def raw(self):
        return contextlib.closing(
            sqlite3.connect(self.database(), isolation_level=None)
        )

    def readonly(self):
        return contextlib.closing(
            sqlite3.connect(
                self.database().as_uri() + "?mode=ro", uri=True
            )
        )

    def delete_database(self) -> None:
        database = self.database()
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = database.with_name(database.name + suffix)
            if os.path.lexists(path):
                os.unlink(path)

    def test_v1_database_reopens_with_its_snapshot(self) -> None:
        workbench = self.open()
        try:
            response = workbench.snapshot_response()
        finally:
            workbench.close()
        self.assertEqual(response["workspace_id"], self.workspace_id)
        self.assertEqual(response["source_status"], "fresh")
        with self.readonly() as connection:
            version = connection.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()[0]
        self.assertEqual(version, "1")

    def test_missing_or_mismatched_metadata_is_rejected(self) -> None:
        with self.raw() as connection:
            connection.execute(
                "DELETE FROM meta WHERE key = 'schema_version'"
            )
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)

        with self.raw() as connection:
            connection.execute(
                "INSERT INTO meta(key, value) "
                "VALUES ('schema_version', '1')"
            )
            connection.execute(
                "UPDATE meta SET value = ? WHERE key = 'workspace_id'",
                ("0" * 32,),
            )
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)

    def test_missing_database_is_rejected_without_creating_files(
        self,
    ) -> None:
        self.delete_database()
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)
        self.assertEqual(list(self.database().parent.iterdir()), [])

    def test_unreadable_state_database_is_rejected(self) -> None:
        self.delete_database()
        self.database().write_bytes(b"not a SQLite database\n" * 16)
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)

        self.delete_database()
        with contextlib.closing(
            sqlite3.connect(self.database())
        ) as connection:
            connection.execute("CREATE TABLE other (key TEXT)")
            connection.commit()
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)

    def test_missing_required_table_is_rejected_without_recreation(
        self,
    ) -> None:
        with self.raw() as connection:
            connection.execute("DROP TABLE tasks")
        before = workspace_files(self.root)
        reconcile = mock.Mock()
        with mock.patch.object(state.Workbench, "reconcile", reconcile):
            with self.assertRaises(ValueError):
                state.open_workspace(self.root, clock=self.clock)
        reconcile.assert_not_called()
        self.assertEqual(workspace_files(self.root), before)
        with self.readonly() as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertNotIn("tasks", tables)

    def test_view_in_place_of_required_table_is_rejected(self) -> None:
        with self.raw() as connection:
            connection.execute(
                "ALTER TABLE reading RENAME TO reading_rows"
            )
            connection.execute(
                "CREATE VIEW reading AS "
                "SELECT paper_id, status, updated_at FROM reading_rows"
            )
        before = workspace_files(self.root)
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)
        self.assertEqual(workspace_files(self.root), before)

    def test_missing_required_column_is_rejected_without_schema_write(
        self,
    ) -> None:
        with self.raw() as connection:
            connection.execute("ALTER TABLE reading DROP COLUMN status")
        before = workspace_files(self.root)
        reconcile = mock.Mock()
        with mock.patch.object(state.Workbench, "reconcile", reconcile):
            with self.assertRaises(ValueError):
                state.open_workspace(self.root, clock=self.clock)
        reconcile.assert_not_called()
        self.assertEqual(workspace_files(self.root), before)
        with self.readonly() as connection:
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(reading)")
            }
        self.assertNotIn("status", columns)

    def test_startup_sqlite_errors_become_workspace_errors(self) -> None:
        for name in ("prepare", "reconcile"):
            with self.subTest(name):
                with mock.patch.object(
                    state.Workbench,
                    name,
                    side_effect=sqlite3.OperationalError("synthetic"),
                ):
                    with self.assertRaises(ValueError) as caught:
                        state.open_workspace(
                            self.root, clock=self.clock
                        )
                self.assertIsInstance(
                    caught.exception.__cause__, sqlite3.OperationalError
                )

    def test_future_version_in_committed_wal_is_rejected(self) -> None:
        with self.raw() as writer:
            writer.execute("PRAGMA journal_mode = WAL")
            writer.execute(
                "UPDATE meta SET value = '2' "
                "WHERE key = 'schema_version'"
            )
            with self.assertRaises(ValueError):
                state.open_workspace(self.root, clock=self.clock)

    def test_committed_wal_update_is_visible_to_reopen(self) -> None:
        with self.raw() as writer:
            writer.execute("PRAGMA journal_mode = WAL")
            writer.execute(
                "UPDATE meta SET value = 'stale' "
                "WHERE key = 'source_status'"
            )
            workbench = state.open_workspace(
                self.root, clock=self.clock
            )
            try:
                response = workbench.snapshot_response()
            finally:
                workbench.close()
            self.assertEqual(response["source_status"], "stale")

    def test_future_database_without_old_columns_gets_no_schema_write(
        self,
    ) -> None:
        self.delete_database()
        with contextlib.closing(
            sqlite3.connect(self.database())
        ) as connection:
            connection.execute(
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"
            )
            connection.executemany(
                "INSERT INTO meta(key, value) VALUES (?, ?)",
                [
                    ("workspace_id", self.workspace_id),
                    ("schema_version", "2"),
                ],
            )
            connection.execute(
                "CREATE TABLE idempotency ("
                "key TEXT PRIMARY KEY, method TEXT NOT NULL, "
                "path TEXT NOT NULL, request_sha256 TEXT NOT NULL, "
                "status_code INTEGER, response_json TEXT, "
                "created_at TEXT NOT NULL)"
            )
            connection.commit()

        before = workspace_files(self.root)
        with mock.patch.object(
            state.Workbench,
            "reconcile",
            side_effect=AssertionError("reconcile must not run"),
        ):
            with self.assertRaises(ValueError):
                state.open_workspace(self.root, clock=self.clock)
        self.assertEqual(workspace_files(self.root), before)
        self.assertLessEqual(
            {entry.name for entry in self.database().parent.iterdir()},
            {
                state.DB_FILE_NAME,
                state.DB_FILE_NAME + "-wal",
                state.DB_FILE_NAME + "-shm",
            },
        )

        with self.readonly() as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(idempotency)"
                )
            }
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            journal_mode = connection.execute(
                "PRAGMA journal_mode"
            ).fetchone()[0]
        self.assertFalse({"owner", "task_id", "attempt_id"} & columns)
        self.assertNotIn("tasks", tables)
        self.assertEqual(journal_mode, "delete")

    def test_v1_old_idempotency_columns_are_added(self) -> None:
        with self.raw() as connection:
            for name in ("owner", "task_id", "attempt_id"):
                connection.execute(
                    f"ALTER TABLE idempotency DROP COLUMN {name}"
                )
        workbench = self.open()
        try:
            self.assertEqual(
                workbench.snapshot_response()["workspace_id"],
                self.workspace_id,
            )
        finally:
            workbench.close()
        with self.readonly() as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(idempotency)"
                )
            }
        self.assertTrue({"owner", "task_id", "attempt_id"} <= columns)

    def test_recovery_probe_reports_legacy_columns_without_migrating_them(self) -> None:
        with self.raw() as connection:
            connection.execute("ALTER TABLE idempotency DROP COLUMN owner")
        before = workspace_files(self.root)

        projection = state.probe_recovery_readiness(self.root)

        self.assertEqual(projection["store_id"], self.workspace_id)
        self.assertEqual(projection["missing_compat_columns"], ["owner"])
        self.assertEqual(workspace_files(self.root), before)
        with self.readonly() as connection:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(idempotency)"
                )
            }
        self.assertNotIn("owner", columns)

    def test_recovery_probe_reads_committed_wal_without_changing_it(self) -> None:
        database = self.database()
        with self.raw() as writer:
            writer.execute("PRAGMA journal_mode = WAL")
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(
                "UPDATE meta SET value = value WHERE key = 'workspace_id'"
            )
            writer.execute("COMMIT")
            wal = Path(str(database) + "-wal")
            self.assertTrue(wal.exists())
            database_before = database.read_bytes()
            wal_before = wal.read_bytes()

            projection = state.probe_recovery_readiness(self.root)

            self.assertEqual(projection["store_id"], self.workspace_id)
            self.assertEqual(database.read_bytes(), database_before)
            self.assertEqual(wal.read_bytes(), wal_before)

    def test_workspace_path_with_uri_characters_reopens(self) -> None:
        root = self.base / "工作 区 %20 #1"
        workspace_id = state.init_demo(root, clock=self.clock)
        workbench = state.open_workspace(root, clock=self.clock)
        try:
            self.assertEqual(
                workbench.snapshot_response()["workspace_id"],
                workspace_id,
            )
        finally:
            workbench.close()


class StateFileSafetyTests(WorkbenchCase):
    def test_database_sidecar_hardlink_is_rejected(self) -> None:
        database = self.root / "state" / state.DB_FILE_NAME
        journal = database.with_name(database.name + "-journal")
        self.assertFalse(os.path.lexists(journal))
        os.link(database, journal)
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)

    def test_database_sidecar_symlink_is_rejected(self) -> None:
        database = self.root / "state" / state.DB_FILE_NAME
        journal = database.with_name(database.name + "-journal")
        try:
            os.symlink(database, journal)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        with self.assertRaises(ValueError):
            state.open_workspace(self.root, clock=self.clock)

    def test_each_instance_connection_rechecks_sidecars(self) -> None:
        workbench = self.open()
        try:
            database = self.root / "state" / state.DB_FILE_NAME
            journal = database.with_name(database.name + "-journal")
            os.link(database, journal)
            with self.assertRaises(ValueError):
                workbench.get_task("0" * 32)
        finally:
            workbench.close()

    def test_ordinary_empty_sidecar_is_tolerated(self) -> None:
        database = self.root / "state" / state.DB_FILE_NAME
        journal = database.with_name(database.name + "-journal")
        journal.write_bytes(b"")
        workbench = self.open()
        try:
            self.assertEqual(
                workbench.snapshot_response()["source_status"], "fresh"
            )
        finally:
            workbench.close()

    def test_missing_main_database_is_skipped_by_file_validation(self) -> None:
        workbench = object.__new__(state.Workbench)
        workbench.db_path = self.base / "not-created.sqlite3"
        workbench._validate_state_files()

    @unittest.skipUnless(
        os.name == "nt", "Windows sharing violations are platform-specific"
    )
    def test_transient_sidecar_sharing_violation_that_disappears_is_ignored(self) -> None:
        workbench = self.open()
        sidecar = workbench.db_path.with_name(workbench.db_path.name + "-wal")
        real_lstat = os.lstat
        calls = 0

        def flaky_lstat(path):
            nonlocal calls
            if Path(path) == sidecar:
                calls += 1
                if calls == 1:
                    error = PermissionError(13, "sharing violation", str(path))
                    error.winerror = 32
                    raise error
                raise FileNotFoundError(2, "file disappeared", str(path))
            return real_lstat(path)

        try:
            with mock.patch.object(state.os, "lstat", side_effect=flaky_lstat):
                workbench._validate_state_files()
            self.assertEqual(calls, 2)
        finally:
            workbench.close()

    @unittest.skipUnless(
        os.name == "nt", "Windows sharing violations are platform-specific"
    )
    def test_transient_sidecar_sharing_violation_rechecks_file_safety(self) -> None:
        workbench = self.open()
        sidecar = workbench.db_path.with_name(workbench.db_path.name + "-wal")
        sidecar.write_bytes(b"ordinary SQLite sidecar")
        real_lstat = os.lstat
        calls = 0

        def flaky_lstat(path):
            nonlocal calls
            if Path(path) == sidecar and calls == 0:
                calls += 1
                error = PermissionError(13, "sharing violation", str(path))
                error.winerror = 5
                raise error
            return real_lstat(path)

        try:
            with mock.patch.object(state.os, "lstat", side_effect=flaky_lstat):
                workbench._validate_state_files()
            self.assertEqual(calls, 1)
        finally:
            workbench.close()

    @unittest.skipUnless(
        os.name == "nt", "Windows sharing violations are platform-specific"
    )
    def test_unlinked_sidecar_is_rechecked_until_it_disappears(self) -> None:
        workbench = self.open()
        sidecar = workbench.db_path.with_name(workbench.db_path.name + "-shm")
        info = mock.Mock(
            st_mode=state.stat.S_IFREG | 0o600,
            st_nlink=0,
            st_file_attributes=0,
        )
        real_lstat = os.lstat
        calls = 0

        def flaky_lstat(path):
            nonlocal calls
            if Path(path) == sidecar:
                calls += 1
                if calls == 1:
                    return info
                raise FileNotFoundError(2, "file disappeared", str(path))
            return real_lstat(path)

        try:
            with mock.patch.object(state.os, "lstat", side_effect=flaky_lstat):
                workbench._validate_state_files()
            self.assertEqual(calls, 2)
        finally:
            workbench.close()

    @unittest.skipUnless(
        os.name == "nt", "Windows sharing violations are platform-specific"
    )
    def test_persistent_unlinked_sidecar_is_rejected(self) -> None:
        workbench = self.open()
        sidecar = workbench.db_path.with_name(workbench.db_path.name + "-shm")
        info = mock.Mock(
            st_mode=state.stat.S_IFREG | 0o600,
            st_nlink=0,
            st_file_attributes=0,
        )
        calls = 0
        real_lstat = os.lstat

        def sidecar_unlinked(path):
            nonlocal calls
            if Path(path) == sidecar:
                calls += 1
                return info
            return real_lstat(path)

        try:
            with mock.patch.object(state.os, "lstat", side_effect=sidecar_unlinked):
                with self.assertRaisesRegex(ValueError, "unsafe state file"):
                    workbench._validate_state_files()
            self.assertEqual(calls, 5)
        finally:
            workbench.close()

    @unittest.skipUnless(
        os.name == "nt", "Windows sharing violations are platform-specific"
    )
    def test_persistent_sidecar_sharing_violation_is_rejected(self) -> None:
        workbench = self.open()
        sidecar = workbench.db_path.with_name(workbench.db_path.name + "-wal")
        calls = 0

        def blocked_lstat(path):
            nonlocal calls
            if Path(path) == sidecar:
                calls += 1
                error = PermissionError(13, "sharing violation", str(path))
                error.winerror = 32
                raise error
            return os.lstat(path)

        real_lstat = os.lstat

        def safe_blocked_lstat(path):
            if Path(path) == sidecar:
                return blocked_lstat(path)
            return real_lstat(path)

        try:
            with mock.patch.object(state.os, "lstat", side_effect=safe_blocked_lstat):
                with self.assertRaisesRegex(ValueError, "state file unavailable"):
                    workbench._validate_state_files()
            self.assertEqual(calls, 5)
        finally:
            workbench.close()


class ConcurrentStateFileValidationTests(WorkbenchCase):
    def test_parallel_task_listing_and_creation_tolerates_sidecar_churn(self) -> None:
        workbench = self.open()
        barrier = threading.Barrier(8)
        failures: queue.Queue[BaseException] = queue.Queue()

        def run(action) -> None:
            try:
                barrier.wait(timeout=10)
                action()
            except BaseException as exc:
                state_path = None
                stat_info = None
                current = exc.__traceback__
                while current is not None:
                    frame = current.tb_frame
                    if frame.f_code.co_name == "_validate_state_files":
                        state_path = frame.f_locals.get("path")
                    elif frame.f_code.co_name == "_validate_state_file_info":
                        stat_info = frame.f_locals.get("info")
                    current = current.tb_next
                failures.put((exc, state_path, stat_info))

        def read_tasks() -> None:
            for _ in range(60):
                workbench.list_tasks()

        def create_tasks() -> None:
            for _ in range(12):
                workbench.create_task("publish")

        workers = [
            threading.Thread(target=run, args=(read_tasks,))
            for _ in range(4)
        ] + [
            threading.Thread(target=run, args=(create_tasks,))
            for _ in range(3)
        ]
        try:
            for worker in workers:
                worker.start()
            barrier.wait(timeout=10)
            for worker in workers:
                worker.join(timeout=30)
            alive = [worker.name for worker in workers if worker.is_alive()]
            self.assertEqual(alive, [], f"threads did not finish: {alive!r}")
            exceptions = []
            while True:
                try:
                    exceptions.append(failures.get_nowait())
                except queue.Empty:
                    break
            self.assertEqual(
                exceptions,
                [],
                "concurrent task access raised: "
                + "; ".join(
                    f"{exc!r} path={path!r} stat={info!r}"
                    for exc, path, info in exceptions
                ),
            )
            self.assertEqual(len(workbench.list_tasks()), 36)
        finally:
            workbench.close()


if __name__ == "__main__":
    unittest.main()
