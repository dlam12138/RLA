"""Synthetic-only tests for the isolated loopback workbench API.

Each test creates a new synthetic workspace under the system temporary
directory and serves it on an ephemeral loopback port. Tests never contact a
real Zotero library, Obsidian Vault, user note, attachment, credential, the
network, or the read-only reference tree. A raw socket that closes before
reading its response simulates a lost HTTP response; a new ``Workbench`` plus
server instance simulates a process restart over the same synthetic state.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client as http_client
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _workbench_http as http
from rla import _workbench_state as state

TOKEN = "synthetic-workbench-test-token-0123456789"
JSON_TYPE = "application/json"


def encode_json(value) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


class HTTPCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-http-test-"
        )
        self.root = Path(self._temp.name) / "workspace"
        self.workspace_id = state.init_demo(self.root)
        self.workbench = state.open_workspace(self.root)
        self.server = None
        self.start_server()

    def tearDown(self) -> None:
        self.stop_server()
        self._temp.cleanup()

    def start_server(self) -> None:
        self.server = http.create_server(self.workbench, TOKEN, 0)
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

    def restart(self) -> None:
        self.stop_server()
        self.workbench = state.open_workspace(self.root)
        self.start_server()

    def request(
        self,
        method: str,
        path: str,
        *,
        body=None,
        key=None,
        raw_body: bytes | None = None,
        token=TOKEN,
        host: str | None = None,
        origin: str | None = None,
        content_type: str = JSON_TYPE,
    ) -> tuple[int, object]:
        headers = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if host is not None:
            headers["Host"] = host
        if origin is not None:
            headers["Origin"] = origin
        if key is not None:
            headers["Idempotency-Key"] = key
        payload = (
            raw_body
            if raw_body is not None
            else encode_json(body)
            if body is not None
            else None
        )
        if payload is not None:
            headers["Content-Type"] = content_type
        connection = http_client.HTTPConnection(
            "127.0.0.1", self.port, timeout=10
        )
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            status = response.status
            raw = response.read()
        finally:
            connection.close()
        parsed = json.loads(raw.decode("utf-8")) if raw else None
        return status, parsed

    def raw_exchange(self, request_bytes: bytes) -> tuple[int, object]:
        sock = socket.create_connection(
            ("127.0.0.1", self.port), timeout=10
        )
        try:
            if request_bytes:
                sock.sendall(request_bytes)
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        finally:
            sock.close()
        data = b"".join(chunks)
        head, _, body = data.partition(b"\r\n\r\n")
        self.assertTrue(head, "server returned no HTTP response")
        status = int(head.split(b" ", 2)[1])
        parsed = json.loads(body.decode("utf-8")) if body else None
        return status, parsed

    def raw_header_block(
        self,
        path: str,
        *,
        key: str,
        length: int | None,
        content_type: str = JSON_TYPE,
        extra: tuple[str, ...] = (),
    ) -> bytes:
        lines = [
            f"POST {path} HTTP/1.1",
            f"Host: 127.0.0.1:{self.port}",
            f"Authorization: Bearer {TOKEN}",
            f"Idempotency-Key: {key}",
        ]
        if length is not None:
            lines.append(f"Content-Length: {length}")
        if content_type is not None:
            lines.append(f"Content-Type: {content_type}")
        lines.extend(extra)
        lines.extend(["Connection: close", "", ""])
        return "\r\n".join(lines).encode("ascii")

    def wait_for_tasks(
        self, expected: int, timeout: float = 15.0
    ) -> list[dict]:
        deadline = time.monotonic() + timeout
        while True:
            status, payload = self.request("GET", "/v1/tasks")
            self.assertEqual(status, 200, f"HTTP response body: {payload!r}")
            if len(payload["tasks"]) >= expected:
                return payload["tasks"]
            if time.monotonic() > deadline:
                self.fail("timed out waiting for a committed task")
            time.sleep(0.02)

    def create_publish(self, prefix: str) -> dict:
        status, created = self.request(
            "POST",
            "/v1/tasks",
            body={"kind": "publish"},
            key=f"{prefix}-create",
        )
        self.assertEqual(status, 200, created)
        return created

    def approve(self, task: dict, prefix: str) -> dict:
        status, approved = self.request(
            "POST",
            f"/v1/tasks/{task['id']}/approve",
            body={"plan_sha256": task["plan_sha256"]},
            key=f"{prefix}-approve",
        )
        self.assertEqual(status, 200, approved)
        return approved

    def create_audit(self, prefix: str) -> dict:
        status, task = self.request(
            "POST",
            "/v1/tasks",
            body={"kind": "paper_audit", "paper_id": "p01"},
            key=f"{prefix}-create",
        )
        self.assertEqual(status, 200, task)
        task = self.approve(task, prefix)
        status, task = self.request(
            "POST",
            f"/v1/tasks/{task['id']}/run",
            body={"plan_sha256": task["plan_sha256"]},
            key=f"{prefix}-run",
        )
        self.assertEqual(status, 200, task)
        self.assertEqual(task["status"], "waiting_for_acp")
        return task


class GateTests(HTTPCase):
    def test_authentication_host_and_origin_gates(self) -> None:
        status, body = self.request("GET", "/v1/snapshot", token=None)
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "unauthorized"})

        status, body = self.request(
            "GET", "/v1/snapshot", token=TOKEN + "x"
        )
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "unauthorized"})

        status, body = self.request(
            "GET", "/v1/snapshot", host="127.0.0.1:1"
        )
        self.assertEqual(status, 403)
        self.assertEqual(body, {"error": "invalid_host"})

        status, body = self.request(
            "GET",
            "/v1/snapshot",
            origin="http://127.0.0.1",
        )
        self.assertEqual(status, 403)
        self.assertEqual(body, {"error": "forbidden_origin"})

        status, body = self.request("GET", "/v1/snapshot")
        self.assertEqual(status, 200)
        self.assertEqual(body["workspace_id"], self.workspace_id)
        self.assertEqual(body["source_status"], "fresh")

    def test_method_and_path_restrictions(self) -> None:
        status, body = self.request("PUT", "/v1/snapshot")
        self.assertEqual(status, 405)
        self.assertEqual(body, {"error": "method_not_allowed"})

        status, body = self.request("POST", "/v1/snapshot")
        self.assertEqual(status, 405)

        status, body = self.request(
            "GET", "/v1/tasks/" + "0" * 32 + "/preview"
        )
        self.assertEqual(status, 405)

        status, body = self.request("GET", "/v1/%73napshot")
        self.assertEqual(status, 404)

        status, body = self.request("GET", "/v1//snapshot")
        self.assertEqual(status, 404)

        status, body = self.request("GET", "/v1/tasks/not-hex")
        self.assertEqual(status, 404)

        status, body = self.request("GET", "/v1/tasks/" + "0" * 32)
        self.assertEqual(status, 404)
        self.assertEqual(body, {"error": "not_found"})

        status, body = self.request("HEAD", "/v1/snapshot")
        self.assertEqual(status, 405)
        self.assertIsNone(body)


class BodyValidationTests(HTTPCase):
    def test_idempotency_key_is_required_and_well_formed(self) -> None:
        status, body = self.request("POST", "/v1/refresh", body={})
        self.assertEqual(status, 400)
        self.assertEqual(
            body, {"error": "invalid_idempotency_key"}
        )

        status, body = self.request(
            "POST", "/v1/refresh", body={}, key="short"
        )
        self.assertEqual(status, 400)
        self.assertEqual(
            body, {"error": "invalid_idempotency_key"}
        )

        status, body = self.request(
            "POST", "/v1/refresh", body={}, key="bad/key/one"
        )
        self.assertEqual(status, 400)
        self.assertEqual(
            body, {"error": "invalid_idempotency_key"}
        )

    def test_json_body_must_be_one_object(self) -> None:
        key = "body-check-1"

        status, body = self.request(
            "POST",
            "/v1/refresh",
            key=key,
            raw_body=b'{"a":1,"a":2}',
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_json"})

        status, body = self.request(
            "POST", "/v1/refresh", key=key, raw_body=b"[]"
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_json"})

        status, body = self.request(
            "POST", "/v1/refresh", key=key, raw_body=b""
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_json"})

        status, body = self.request(
            "POST",
            "/v1/refresh",
            body={},
            key=key,
            content_type="text/plain",
        )
        self.assertEqual(status, 415)
        self.assertEqual(body, {"error": "unsupported_media_type"})

        status, body = self.request(
            "POST", "/v1/refresh", body={"extra": True}, key=key
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_request"})

    def test_oversized_and_streamed_bodies_are_rejected(self) -> None:
        headers = self.raw_header_block(
            "/v1/refresh",
            key="oversized-body-1",
            length=http.MAX_BODY_BYTES + 1,
        )
        status, body = self.raw_exchange(headers)
        self.assertEqual(status, 413)
        self.assertEqual(body, {"error": "payload_too_large"})

        headers = self.raw_header_block(
            "/v1/refresh",
            key="streamed-body-1",
            length=None,
            extra=("Transfer-Encoding: chunked",),
        )
        status, body = self.raw_exchange(headers)
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_request"})

        headers = self.raw_header_block(
            "/v1/refresh", key="no-length-1", length=None
        )
        status, body = self.raw_exchange(headers)
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_request"})


class SnapshotAndReadingTests(HTTPCase):
    def test_refresh_replays_the_exact_response(self) -> None:
        status, refreshed = self.request(
            "POST", "/v1/refresh", body={}, key="refresh-once"
        )
        self.assertEqual(status, 200)
        self.assertEqual(refreshed["source_status"], "fresh")
        self.assertIsNotNone(refreshed["snapshot"])
        self.assertIsNotNone(refreshed["refreshed_at"])

        status, replay = self.request(
            "POST", "/v1/refresh", body={}, key="refresh-once"
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay, refreshed)

        status, conflict = self.request(
            "POST",
            "/v1/refresh",
            body={"different": True},
            key="refresh-once",
        )
        self.assertEqual(status, 409)
        self.assertEqual(
            conflict, {"error": "idempotency_conflict"}
        )

    def test_reading_events_are_persisted_and_replayed(self) -> None:
        status, first = self.request(
            "POST",
            "/v1/reading-events",
            body={"paper_id": "p01", "status": "read"},
            key="reading-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(first["reading"], {"p01": "read"})

        status, second = self.request(
            "POST",
            "/v1/reading-events",
            body={"paper_id": "p02", "status": "deep_read"},
            key="reading-two",
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            second["reading"], {"p01": "read", "p02": "deep_read"}
        )

        status, replay = self.request(
            "POST",
            "/v1/reading-events",
            body={"paper_id": "p01", "status": "read"},
            key="reading-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay, first)

        status, body = self.request(
            "POST",
            "/v1/reading-events",
            body={"paper_id": "p99", "status": "read"},
            key="reading-unknown",
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "unknown_paper"})

        status, body = self.request(
            "POST",
            "/v1/reading-events",
            body={"paper_id": "p01", "status": "skim"},
            key="reading-bad-status",
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_request"})


class IdempotencyWindowTests(HTTPCase):
    def test_lost_response_create_replays_one_task(self) -> None:
        body = {"kind": "publish"}
        payload = encode_json(body)
        headers = self.raw_header_block(
            "/v1/tasks",
            key="lost-response-create",
            length=len(payload),
        )
        sock = socket.create_connection(
            ("127.0.0.1", self.port), timeout=10
        )
        try:
            sock.sendall(headers + payload)
            # Keep the connection open but never read its response. The
            # committed task must be visible before the client gives up.
            tasks = self.wait_for_tasks(1)
        finally:
            sock.close()
        self.assertEqual(len(tasks), 1)
        task_id = tasks[0]["id"]

        status, replay = self.request(
            "POST",
            "/v1/tasks",
            body=body,
            key="lost-response-create",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay["id"], task_id)
        self.assertEqual(replay["status"], "awaiting_approval")

        status, tasks_body = self.request("GET", "/v1/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(len(tasks_body["tasks"]), 1)
        self.assertEqual(tasks_body["tasks"][0]["id"], task_id)

    def test_completed_responses_survive_a_restart(self) -> None:
        created = self.create_publish("restart")
        approved = self.approve(created, "restart")
        run_body = {"plan_sha256": approved["plan_sha256"]}
        status, ran = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/run",
            body=run_body,
            key="restart-run",
        )
        self.assertEqual(status, 200)
        self.assertEqual(ran["status"], "succeeded")

        self.restart()

        status, replay_create = self.request(
            "POST",
            "/v1/tasks",
            body={"kind": "publish"},
            key="restart-create",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay_create, created)

        status, replay_approve = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/approve",
            body={"plan_sha256": created["plan_sha256"]},
            key="restart-approve",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay_approve, approved)

        status, replay_run = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/run",
            body=run_body,
            key="restart-run",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay_run, ran)

        status, task = self.request(
            "GET", f"/v1/tasks/{created['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(len(task["events"]), len(ran["events"]))

    def test_failure_without_side_effect_is_recoverable(self) -> None:
        task = self.create_audit("recover")
        artifact = state.build_paper_audit_artifact(
            task["handoff"]["input"]["snapshot"],
            task["handoff"]["input"]["paper_id"],
            self.workspace_id,
        )
        raw = state.canonical_json_bytes(artifact)
        artifact_sha256 = hashlib.sha256(raw).hexdigest()
        payload = {
            "task_id": task["id"],
            "attempt_id": task["attempt_id"],
            "input_sha256": task["input_sha256"],
            "artifact_sha256": artifact_sha256,
        }
        result_path = f"/v1/tasks/{task['id']}/result"

        status, missing = self.request(
            "POST", result_path, body=payload, key="recover-result"
        )
        self.assertEqual(status, 409)
        self.assertEqual(missing, {"error": "artifact_missing"})

        status, missing_again = self.request(
            "POST", result_path, body=payload, key="recover-result"
        )
        self.assertEqual(status, 409)
        self.assertEqual(
            missing_again, {"error": "artifact_missing"}
        )

        target = (
            self.root
            / "results"
            / task["id"]
            / task["attempt_id"]
            / state.AUDIT_FILE_NAME
        )
        target.write_bytes(raw)
        status, succeeded = self.request(
            "POST", result_path, body=payload, key="recover-result"
        )
        self.assertEqual(status, 200)
        self.assertEqual(succeeded["status"], "succeeded")

        status, replay = self.request(
            "POST", result_path, body=payload, key="recover-result"
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay, succeeded)

        status, conflict = self.request(
            "POST",
            result_path,
            body={**payload, "artifact_sha256": "0" * 64},
            key="recover-result",
        )
        self.assertEqual(status, 409)
        self.assertEqual(
            conflict, {"error": "idempotency_conflict"}
        )


class TaskLifecycleTests(HTTPCase):
    def test_preview_approve_run_and_replay(self) -> None:
        created = self.create_publish("lifecycle")
        self.assertEqual(len(created["plan"]["changes"]), 28)

        status, previewed = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/preview",
            body={},
            key="lifecycle-preview",
        )
        self.assertEqual(status, 200)
        self.assertEqual(previewed["status"], "awaiting_approval")
        self.assertNotEqual(
            previewed["plan"]["batch_id"],
            created["plan"]["batch_id"],
        )

        approved = self.approve(previewed, "lifecycle")
        run_body = {"plan_sha256": approved["plan_sha256"]}
        status, ran = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/run",
            body=run_body,
            key="lifecycle-run",
        )
        self.assertEqual(status, 200)
        self.assertEqual(ran["status"], "succeeded")
        self.assertEqual(
            ran["attempt_id"], previewed["attempt_id"]
        )

        status, replay = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/run",
            body=run_body,
            key="lifecycle-run",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay, ran)

        status, task = self.request(
            "GET", f"/v1/tasks/{created['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(task["effects"], ran["effects"])

        status, body = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/retry",
            body={},
            key="lifecycle-retry",
        )
        self.assertEqual(status, 409)
        self.assertEqual(body, {"error": "invalid_state"})

        status, body = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/cancel",
            body={},
            key="lifecycle-cancel",
        )
        self.assertEqual(status, 409)
        self.assertEqual(body, {"error": "invalid_state"})

    def test_cancel_replay_does_not_follow_a_retry(self) -> None:
        created = self.create_publish("cancel")
        status, cancelled = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/cancel",
            body={},
            key="cancel-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["effects"], [])

        status, cancelled_replay = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/cancel",
            body={},
            key="cancel-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(cancelled_replay, cancelled)

        status, retried = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/retry",
            body={},
            key="cancel-retry",
        )
        self.assertEqual(status, 200)
        self.assertEqual(retried["status"], "awaiting_approval")
        self.assertNotEqual(
            retried["attempt_id"], cancelled["attempt_id"]
        )

        status, cancelled_again = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/cancel",
            body={},
            key="cancel-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(cancelled_again, cancelled)

        status, task = self.request(
            "GET", f"/v1/tasks/{created['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["attempt_id"], retried["attempt_id"])

    def test_source_change_replays_recorded_409(self) -> None:
        created = self.create_publish("stale")
        approved = self.approve(created, "stale")
        source = self.root / "source.csl.json"
        records = json.loads(source.read_bytes())
        records[0]["title"] = (
            str(records[0].get("title", "")) + " changed"
        )
        source.write_text(
            json.dumps(records, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        status, refreshed = self.request(
            "POST", "/v1/refresh", body={}, key="stale-refresh"
        )
        self.assertEqual(status, 200)
        self.assertEqual(refreshed["source_status"], "fresh")

        run_body = {"plan_sha256": approved["plan_sha256"]}
        run_path = f"/v1/tasks/{created['id']}/run"
        status, body = self.request(
            "POST", run_path, body=run_body, key="stale-run"
        )
        self.assertEqual(status, 409)
        self.assertEqual(body, {"error": "stale_plan"})

        status, replay = self.request(
            "POST", run_path, body=run_body, key="stale-run"
        )
        self.assertEqual(status, 409)
        self.assertEqual(replay, {"error": "stale_plan"})

        status, task = self.request(
            "GET", f"/v1/tasks/{created['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "needs_review")
        self.assertEqual(task["error"], "stale_plan")

    def test_run_without_refresh_rejects_the_changed_source(self) -> None:
        created = self.create_publish("unrefreshed-http")
        approved = self.approve(created, "unrefreshed-http")
        source = self.root / "source.csl.json"
        records = json.loads(source.read_bytes())
        records[0]["title"] = (
            str(records[0].get("title", "")) + " changed"
        )
        source.write_text(
            json.dumps(records, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        run_body = {"plan_sha256": approved["plan_sha256"]}
        run_path = f"/v1/tasks/{created['id']}/run"
        status, body = self.request(
            "POST",
            run_path,
            body=run_body,
            key="unrefreshed-http-run",
        )
        self.assertEqual(status, 409)
        self.assertEqual(body, {"error": "stale_plan"})

        status, replay = self.request(
            "POST",
            run_path,
            body=run_body,
            key="unrefreshed-http-run",
        )
        self.assertEqual(status, 409)
        self.assertEqual(replay, {"error": "stale_plan"})

        status, task = self.request(
            "GET", f"/v1/tasks/{created['id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(task["status"], "needs_review")
        self.assertEqual(task["error"], "stale_plan")
        self.assertEqual(task["effects"], [])
        self.assertFalse(
            (
                self.root
                / "vault"
                / "Generated"
                / approved["plan"]["batch_id"]
            ).exists()
        )
        status, snapshot = self.request("GET", "/v1/snapshot")
        self.assertEqual(status, 200)
        self.assertIsNone(snapshot["active_batch"])

    def test_handoff_route_returns_the_frozen_payload(self) -> None:
        task = self.create_audit("handoff")
        status, handed = self.request(
            "POST",
            f"/v1/tasks/{task['id']}/handoff",
            body={},
            key="handoff-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(handed["handoff"], task["handoff"])
        self.assertEqual(
            handed["handoff"]["attempt_id"], task["attempt_id"]
        )

        status, replay = self.request(
            "POST",
            f"/v1/tasks/{task['id']}/handoff",
            body={},
            key="handoff-once",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay, handed)

    def test_automatic_audit_selects_its_result_mode_at_the_http_boundary(self) -> None:
        status, created = self.request(
            "POST",
            "/v1/tasks",
            body={
                "kind": "paper_audit",
                "paper_id": "p01",
                "executor": state.AUTO_AUDIT_EXECUTOR,
            },
            key="auto-audit-create",
        )
        self.assertEqual(status, 200, created)
        self.assertEqual(created["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR)
        self.assertEqual(
            created["plan"]["result_policy"],
            state.AUTO_AUDIT_RESULT_POLICY,
        )

        previewed_status, previewed = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/preview",
            body={},
            key="auto-audit-preview",
        )
        self.assertEqual(previewed_status, 200, previewed)
        self.assertEqual(previewed["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR)
        approved = self.approve(previewed, "auto-audit")
        status, waiting = self.request(
            "POST",
            f"/v1/tasks/{created['id']}/run",
            body={"plan_sha256": approved["plan_sha256"]},
            key="auto-audit-run",
        )
        self.assertEqual(status, 200, waiting)
        self.assertEqual(waiting["status"], "waiting_for_acp")
        self.assertIn("lease_expires_at", waiting["handoff"])

        result_path = f"/v1/tasks/{created['id']}/result"
        manual_payload = {
            "task_id": created["id"],
            "attempt_id": created["attempt_id"],
            "input_sha256": created["input_sha256"],
            "artifact_sha256": "a" * 64,
        }
        status, rejected = self.request(
            "POST",
            result_path,
            body=manual_payload,
            key="auto-audit-manual-result",
        )
        self.assertEqual(status, 409)
        self.assertEqual(rejected, {"error": "result_mode_mismatch"})

        automatic_payload = {
            "workspace_id": self.workspace_id,
            "task_id": created["id"],
            "attempt_id": created["attempt_id"],
            "input_sha256": created["input_sha256"],
            "plan_sha256": created["plan_sha256"],
            "mode": "bridge-success-v1",
            "artifact_sha256": created["plan"]["artifact_sha256"],
        }
        status, settled = self.request(
            "POST",
            result_path,
            body=automatic_payload,
            key="auto-audit-result",
        )
        self.assertEqual(status, 200, settled)
        self.assertEqual(settled["status"], "succeeded")
        artifact_path = (
            self.root
            / "results"
            / created["id"]
            / created["attempt_id"]
            / state.AUDIT_FILE_NAME
        )
        artifact = state.build_paper_audit_artifact(
            waiting["handoff"]["input"]["snapshot"],
            "p01",
            self.workspace_id,
        )
        self.assertEqual(artifact_path.read_bytes(), state.canonical_json_bytes(artifact))

    def test_manual_task_rejects_automatic_result_mode(self) -> None:
        task = self.create_audit("manual-mode")
        payload = {
            "workspace_id": self.workspace_id,
            "task_id": task["id"],
            "attempt_id": task["attempt_id"],
            "input_sha256": task["input_sha256"],
            "plan_sha256": task["plan_sha256"],
            "mode": "bridge-failure-v1",
            "error": "worker_failed",
        }
        status, body = self.request(
            "POST",
            f"/v1/tasks/{task['id']}/result",
            body=payload,
            key="manual-mode-auto-result",
        )
        self.assertEqual(status, 409)
        self.assertEqual(body, {"error": "result_mode_mismatch"})


class StartupCompatibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-http-startup-test-"
        )
        self.base = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def run_rejected(self, root: Path) -> None:
        stdout = mock.Mock()
        stderr = mock.Mock()
        server = mock.Mock()
        refresh = mock.Mock()
        reconcile = mock.Mock()
        with mock.patch.dict(
            os.environ, {http.TOKEN_ENV: TOKEN}, clear=False
        ), mock.patch.object(
            http, "_write_stdout", stdout
        ), mock.patch.object(
            http, "_write_stderr", stderr
        ), mock.patch.object(
            http, "create_server", server
        ), mock.patch.object(
            state.Workbench, "refresh", refresh
        ), mock.patch.object(
            state.Workbench, "reconcile", reconcile
        ):
            code = http.main(
                ["serve", "--workspace", str(root), "--port", "0"]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stderr.call_args.args[0], "workspace_error\n")
        stdout.assert_not_called()
        server.assert_not_called()
        refresh.assert_not_called()
        reconcile.assert_not_called()

    def test_serve_rejects_future_version_before_refresh_or_listen(
        self,
    ) -> None:
        root = self.base / "future-database"
        state.init_demo(root)
        database = root / "state" / state.DB_FILE_NAME
        with contextlib.closing(
            sqlite3.connect(database, isolation_level=None)
        ) as connection:
            connection.execute(
                "UPDATE meta SET value = '2' "
                "WHERE key = 'schema_version'"
            )
        before = database.read_bytes()
        self.run_rejected(root)
        self.assertEqual(database.read_bytes(), before)

    def test_serve_rejects_incomplete_v1_schema_before_listen(
        self,
    ) -> None:
        mutations = {
            "missing-table": "DROP TABLE tasks",
            "missing-column": (
                "ALTER TABLE reading DROP COLUMN status"
            ),
        }
        for name, statement in mutations.items():
            with self.subTest(name):
                root = self.base / name
                state.init_demo(root)
                database = root / "state" / state.DB_FILE_NAME
                with contextlib.closing(
                    sqlite3.connect(database, isolation_level=None)
                ) as connection:
                    connection.execute(statement)
                before = database.read_bytes()
                self.run_rejected(root)
                self.assertEqual(database.read_bytes(), before)


class CommandLineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-http-cli-test-"
        )
        self.base = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_valid_token_shape(self) -> None:
        self.assertTrue(http.valid_token(TOKEN))
        self.assertFalse(http.valid_token(None))
        self.assertFalse(http.valid_token("x" * 31))
        self.assertFalse(http.valid_token("x" * 40))
        self.assertFalse(http.valid_token(TOKEN + "!"))
        self.assertFalse(http.valid_token(TOKEN * 20))

    def test_init_demo_creates_a_new_workspace_only_once(self) -> None:
        root = self.base / "demo"
        output = mock.Mock()
        with mock.patch.object(
            http, "_write_stdout", output
        ), mock.patch.object(http, "_write_stderr", mock.Mock()):
            code = http.main(
                ["init-demo", "--workspace", str(root)]
            )
        self.assertEqual(code, 0)
        printed = json.loads(output.call_args.args[0].decode("utf-8"))
        self.assertRegex(printed["workspace_id"], r"^[0-9a-f]{32}$")
        self.assertTrue(
            (root / "state" / state.DB_FILE_NAME).is_file()
        )

        error = mock.Mock()
        with mock.patch.object(
            http, "_write_stdout", mock.Mock()
        ), mock.patch.object(http, "_write_stderr", error):
            code = http.main(
                ["init-demo", "--workspace", str(root)]
            )
        self.assertEqual(code, 1)
        self.assertEqual(error.call_args.args[0], "workspace_error\n")

    def test_serve_rejects_bad_token_or_port(self) -> None:
        error = mock.Mock()
        with mock.patch.dict(
            os.environ, {http.TOKEN_ENV: "short"}, clear=False
        ), mock.patch.object(http, "_write_stderr", error):
            code = http.main(
                ["serve", "--workspace", str(self.base / "missing")]
            )
        self.assertEqual(code, 2)
        self.assertEqual(error.call_args.args[0], "token_error\n")

        error = mock.Mock()
        with mock.patch.dict(
            os.environ, {http.TOKEN_ENV: TOKEN}, clear=False
        ), mock.patch.object(http, "_write_stderr", error):
            code = http.main(
                [
                    "serve",
                    "--workspace",
                    str(self.base / "missing"),
                    "--port",
                    "70000",
                ]
            )
        self.assertEqual(code, 2)
        self.assertEqual(error.call_args.args[0], "usage_error\n")

    def test_serve_reports_an_unopened_workspace(self) -> None:
        error = mock.Mock()
        with mock.patch.dict(
            os.environ, {http.TOKEN_ENV: TOKEN}, clear=False
        ), mock.patch.object(http, "_write_stderr", error):
            code = http.main(
                ["serve", "--workspace", str(self.base / "missing")]
            )
        self.assertEqual(code, 1)
        self.assertEqual(error.call_args.args[0], "workspace_error\n")

    def test_create_server_rejects_invalid_arguments(self) -> None:
        root = self.base / "workspace"
        state.init_demo(root)
        workbench = state.open_workspace(root)
        try:
            with self.assertRaises(ValueError):
                http.create_server(workbench, "short")
            with self.assertRaises(ValueError):
                http.create_server(workbench, TOKEN, 70000)
        finally:
            workbench.close()


if __name__ == "__main__":
    unittest.main()
