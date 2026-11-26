"""Local synthetic service-to-worker end-to-end bridge checks."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _workbench_bridge as bridge
from rla import _workbench_http as http
from rla import _workbench_state as state


TOKEN = bytes.fromhex("526c612d4272696467652d53796e7468657469632d546573742d546f6b656e2d32303236").decode("ascii")


class WorkbenchBridgeE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="rla-bridge-e2e-")
        self.root = Path(self._temp.name) / "workspace"
        self.workspace_id = state.init_demo(self.root)
        self.workbench = state.open_workspace(self.root)
        self.server = http.create_server(self.workbench, TOKEN, 0)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.workbench.close()
        self._temp.cleanup()

    def approved_automatic_task(self, paper_id: str) -> dict:
        task = self.workbench.create_task(
            "paper_audit", paper_id, executor=state.AUTO_AUDIT_EXECUTOR
        )
        previewed = self.workbench.preview(task["id"])
        self.assertEqual(previewed["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR)
        approved = self.workbench.approve(
            task["id"], previewed["plan_sha256"]
        )
        waiting = self.workbench.run(
            task["id"], approved["plan_sha256"]
        )
        self.assertEqual(waiting["status"], "waiting_for_acp")
        self.assertEqual(waiting["plan"]["executor"], state.AUTO_AUDIT_EXECUTOR)
        return waiting

    def drive_once_arguments(self, task: dict) -> list[str]:
        return [
            "drive-once",
            "--port",
            str(self.port),
            "--workspace-id",
            self.workspace_id,
            "--task-id",
            task["id"],
            "--attempt-id",
            task["attempt_id"],
            "--input-sha256",
            task["input_sha256"],
            "--plan-sha256",
            task["plan_sha256"],
            "--executor",
            state.AUTO_AUDIT_EXECUTOR,
        ]

    def successful_worker_response(self, task: dict, frame: bytes) -> dict:
        request = json.loads(frame[:-1].decode("utf-8"))
        params = request["params"]
        result = {
            name: params[name]
            for name in (
                "workspace_id",
                "task_id",
                "attempt_id",
                "input_sha256",
                "plan_sha256",
            )
        }
        result["artifact_sha256"] = task["plan"]["artifact_sha256"]
        return {
            "jsonrpc": "2.0",
            "id": task["attempt_id"],
            "result": result,
        }

    def test_public_drive_once_writes_and_verifies_each_selected_paper(self) -> None:
        for paper_id in ("p01", "p05", "p21"):
            with self.subTest(paper_id=paper_id):
                task = self.approved_automatic_task(paper_id)
                handoff = task["handoff"]
                self.assertTrue(handoff["lease_expires_at"].endswith("Z"))
                self.assertEqual(
                    self.workbench.handoff(task["id"])["handoff"], handoff
                )

                command = _support.cli_command(
                    "workbench",
                    "drive-once",
                    "--port",
                    str(self.port),
                    "--workspace-id",
                    self.workspace_id,
                    "--task-id",
                    task["id"],
                    "--attempt-id",
                    task["attempt_id"],
                    "--input-sha256",
                    task["input_sha256"],
                    "--plan-sha256",
                    task["plan_sha256"],
                    "--executor",
                    "synthetic-stdio-v1",
                )
                with mock.patch.dict(
                    os.environ, {http.TOKEN_ENV: TOKEN}, clear=False
                ):
                    completed = subprocess.run(
                        command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        check=False,
                        timeout=30,
                    )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(completed.stderr, b"")
                self.assertTrue(completed.stdout.endswith(b"\n"))
                receipt = json.loads(completed.stdout[:-1].decode("utf-8"))
                self.assertEqual(
                    set(receipt),
                    {
                        "kind",
                        "executor",
                        "workspace_id",
                        "task_id",
                        "attempt_id",
                        "input_sha256",
                        "plan_sha256",
                        "status",
                        "artifact_path",
                        "artifact_sha256",
                        "error",
                    },
                )
                self.assertEqual(receipt["kind"], "rla-workbench-drive-receipt-v1")
                self.assertEqual(receipt["status"], "succeeded")
                self.assertIsNone(receipt["error"])
                self.assertEqual(receipt["task_id"], task["id"])
                self.assertEqual(receipt["attempt_id"], task["attempt_id"])
                self.assertEqual(
                    completed.stdout,
                    bridge.canonical_json_bytes(receipt) + b"\n",
                )

                target = self.root / Path(*receipt["artifact_path"].split("/"))
                raw = target.read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt["artifact_sha256"])
                envelope = task["handoff"]["input"]
                artifact = state.build_paper_audit_artifact(
                    envelope["snapshot"], paper_id, self.workspace_id
                )
                self.assertEqual(raw, state.canonical_json_bytes(artifact))
                settled = self.workbench.get_task(task["id"])
                self.assertEqual(settled["status"], "succeeded")
                self.assertEqual(settled["effects"], [receipt["artifact_path"]])

    def test_drive_failure_is_bound_to_the_attempt_and_does_not_retry(self) -> None:
        task = self.approved_automatic_task("p01")
        calls: list[tuple[str, str]] = []

        def request(port, token, method, path, **kwargs):
            calls.append((method, path))
            return bridge._service_request(
                port, token, method, path, **kwargs
            )

        def failed_worker(_frame, _timeout, _poll):
            raise bridge.BridgeError("worker_failed")

        with self.assertRaises(bridge.BridgeError) as caught:
            bridge.drive_once(
                port=self.port,
                workspace_id=self.workspace_id,
                task_id=task["id"],
                attempt_id=task["attempt_id"],
                input_sha256=task["input_sha256"],
                plan_sha256=task["plan_sha256"],
                executor=state.AUTO_AUDIT_EXECUTOR,
                token=TOKEN,
                request=request,
                worker=failed_worker,
            )
        self.assertEqual(caught.exception.code, "worker_failed")
        self.assertEqual(self.workbench.get_task(task["id"])["status"], "failed")
        self.assertTrue(
            all(not path.endswith(("/retry", "/approve", "/run")) for _, path in calls)
        )
        self.assertEqual(
            calls[-1], ("POST", f"/v1/tasks/{task['id']}/result")
        )

    def test_worker_is_stopped_when_service_reports_cancellation(self) -> None:
        task = self.approved_automatic_task("p01")
        calls: list[tuple[str, str]] = []

        def request(port, token, method, path, **kwargs):
            calls.append((method, path))
            return bridge._service_request(
                port, token, method, path, **kwargs
            )

        def cancel_then_poll(_frame, _timeout, poll_service):
            self.workbench.cancel(task["id"])
            poll_service(1.0)
            self.fail("poll should stop after cancellation")

        with self.assertRaises(bridge.BridgeError) as caught:
            bridge.drive_once(
                port=self.port,
                workspace_id=self.workspace_id,
                task_id=task["id"],
                attempt_id=task["attempt_id"],
                input_sha256=task["input_sha256"],
                plan_sha256=task["plan_sha256"],
                executor=state.AUTO_AUDIT_EXECUTOR,
                token=TOKEN,
                request=request,
                worker=cancel_then_poll,
            )
        self.assertEqual(caught.exception.code, "task_cancelled")
        self.assertEqual(self.workbench.get_task(task["id"])["status"], "cancelled")
        self.assertFalse(
            any(method == "POST" and path.endswith("/cancel") for method, path in calls)
        )
        self.assertFalse(
            any(method == "POST" and path.endswith("/result") for method, path in calls)
        )

    def test_drive_once_reports_cancelled_task_when_handoff_rejects_it(self) -> None:
        task = self.approved_automatic_task("p01")
        self.workbench.cancel(task["id"])
        stdout = mock.Mock()
        stderr = mock.Mock()
        with mock.patch.dict(os.environ, {http.TOKEN_ENV: TOKEN}, clear=False):
            with mock.patch.object(http, "_write_stdout", stdout), mock.patch.object(
                http, "_write_stderr", stderr
            ):
                exit_code = http.main(self.drive_once_arguments(task))

        self.assertEqual(exit_code, 1)
        stdout.assert_not_called()
        stderr.assert_called_once_with("task_cancelled\n")
        self.assertEqual(self.workbench.get_task(task["id"])["status"], "cancelled")

    def test_handoff_failure_propagates_bound_artifact_review_errors(self) -> None:
        for error in ("artifact_conflict", "artifact_unverified"):
            with self.subTest(error=error):
                task = self.approved_automatic_task("p01")
                self.workbench.handoff(task["id"])
                target = self.root / Path(
                    *task["plan"]["artifact_path"].split("/")
                )
                if error == "artifact_conflict":
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"pre-existing synthetic artifact")

                payload = {
                    "workspace_id": self.workspace_id,
                    "task_id": task["id"],
                    "attempt_id": task["attempt_id"],
                    "input_sha256": task["input_sha256"],
                    "plan_sha256": task["plan_sha256"],
                    "mode": "bridge-success-v1",
                    "artifact_sha256": task["plan"]["artifact_sha256"],
                }
                if error == "artifact_unverified":
                    catalog = state._catalog()
                    with mock.patch.object(
                        catalog,
                        "write_new",
                        side_effect=OSError("synthetic write failure"),
                    ):
                        review = self.workbench.result(task["id"], payload)
                else:
                    review = self.workbench.result(task["id"], payload)
                self.assertEqual(review["status"], "needs_review")
                self.assertEqual(review["error"], error)

                with self.assertRaises(bridge.BridgeError) as caught:
                    bridge.drive_once(
                        port=self.port,
                        workspace_id=self.workspace_id,
                        task_id=task["id"],
                        attempt_id=task["attempt_id"],
                        input_sha256=task["input_sha256"],
                        plan_sha256=task["plan_sha256"],
                        executor=state.AUTO_AUDIT_EXECUTOR,
                        token=TOKEN,
                        worker=lambda *_args: self.fail(
                            "worker must not start after a handoff error"
                        ),
                    )
                self.assertEqual(caught.exception.code, error)

    def test_retried_attempt_without_handoff_reports_old_attempt_mismatch(self) -> None:
        task = self.approved_automatic_task("p01")
        self.workbench.cancel(task["id"])
        retried = self.workbench.retry(task["id"])
        self.assertNotEqual(retried["attempt_id"], task["attempt_id"])
        self.assertIsNone(retried["handoff"])

        stdout = mock.Mock()
        stderr = mock.Mock()
        with mock.patch.dict(os.environ, {http.TOKEN_ENV: TOKEN}, clear=False):
            with mock.patch.object(http, "_write_stdout", stdout), mock.patch.object(
                http, "_write_stderr", stderr
            ):
                exit_code = http.main(self.drive_once_arguments(task))

        self.assertEqual(exit_code, 1)
        stdout.assert_not_called()
        stderr.assert_called_once_with("attempt_mismatch\n")

    def test_worker_response_binding_and_digest_errors_commit_failure_mode(self) -> None:
        cases = (
            ("wrong_id", "worker_protocol"),
            ("wrong_binding", "worker_binding_mismatch"),
            ("wrong_digest", "worker_digest_mismatch"),
        )
        for case, expected_error in cases:
            with self.subTest(case=case):
                task = self.approved_automatic_task("p01")
                result_posts = []

                def request(port, token, method, path, **kwargs):
                    if method == "POST" and path.endswith("/result"):
                        result_posts.append(kwargs["body"])
                    return bridge._service_request(
                        port, token, method, path, **kwargs
                    )

                def invalid_worker(frame, _timeout, _poll):
                    response = self.successful_worker_response(task, frame)
                    if case == "wrong_id":
                        response["id"] = "f" * 32
                    elif case == "wrong_binding":
                        response["result"]["workspace_id"] = "f" * 32
                    else:
                        response["result"]["artifact_sha256"] = "f" * 64
                    return response

                with self.assertRaises(bridge.BridgeError) as caught:
                    bridge.drive_once(
                        port=self.port,
                        workspace_id=self.workspace_id,
                        task_id=task["id"],
                        attempt_id=task["attempt_id"],
                        input_sha256=task["input_sha256"],
                        plan_sha256=task["plan_sha256"],
                        executor=state.AUTO_AUDIT_EXECUTOR,
                        token=TOKEN,
                        request=request,
                        worker=invalid_worker,
                    )

                self.assertEqual(caught.exception.code, expected_error)
                self.assertEqual(len(result_posts), 1)
                payload = json.loads(result_posts[0].decode("utf-8"))
                self.assertEqual(payload["mode"], "bridge-failure-v1")
                self.assertEqual(payload["error"], expected_error)
                settled = self.workbench.get_task(task["id"])
                self.assertEqual(settled["status"], "failed")
                self.assertEqual(settled["error"], expected_error)

    def test_lost_committed_result_response_is_reconciled_by_get(self) -> None:
        task = self.approved_automatic_task("p01")
        result_posts = []
        calls = []

        def request(port, token, method, path, **kwargs):
            calls.append((method, path))
            if method == "POST" and path.endswith("/result"):
                result_posts.append((kwargs["idempotency_key"], kwargs["body"]))
                bridge._service_request(port, token, method, path, **kwargs)
                raise bridge.BridgeError("service_unavailable")
            return bridge._service_request(port, token, method, path, **kwargs)

        receipt = bridge.drive_once(
            port=self.port,
            workspace_id=self.workspace_id,
            task_id=task["id"],
            attempt_id=task["attempt_id"],
            input_sha256=task["input_sha256"],
            plan_sha256=task["plan_sha256"],
            executor=state.AUTO_AUDIT_EXECUTOR,
            token=TOKEN,
            request=request,
            worker=lambda frame, _timeout, _poll: self.successful_worker_response(
                task, frame
            ),
        )

        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(self.workbench.get_task(task["id"])["status"], "succeeded")
        self.assertEqual(len(result_posts), 1)
        self.assertEqual(result_posts[0][1], bridge.canonical_json_bytes({
            "workspace_id": self.workspace_id,
            "task_id": task["id"],
            "attempt_id": task["attempt_id"],
            "input_sha256": task["input_sha256"],
            "plan_sha256": task["plan_sha256"],
            "mode": "bridge-success-v1",
            "artifact_sha256": task["plan"]["artifact_sha256"],
        }))
        self.assertEqual(calls[-1], ("GET", f"/v1/tasks/{task['id']}"))

    def test_lost_result_replay_keeps_exact_key_and_body_and_returns_receipt(self) -> None:
        task = self.approved_automatic_task("p01")
        result_posts = []
        post_count = 0

        def request(port, token, method, path, **kwargs):
            nonlocal post_count
            if method == "POST" and path.endswith("/result"):
                post_count += 1
                result_posts.append((kwargs["idempotency_key"], kwargs["body"]))
                if post_count == 1:
                    raise bridge.BridgeError("service_unavailable")
                return bridge._service_request(
                    port, token, method, path, **kwargs
                )
            return bridge._service_request(port, token, method, path, **kwargs)

        receipt = bridge.drive_once(
            port=self.port,
            workspace_id=self.workspace_id,
            task_id=task["id"],
            attempt_id=task["attempt_id"],
            input_sha256=task["input_sha256"],
            plan_sha256=task["plan_sha256"],
            executor=state.AUTO_AUDIT_EXECUTOR,
            token=TOKEN,
            request=request,
            worker=lambda frame, _timeout, _poll: self.successful_worker_response(
                task, frame
            ),
        )

        binding = {
            "workspace_id": self.workspace_id,
            "task_id": task["id"],
            "attempt_id": task["attempt_id"],
            "input_sha256": task["input_sha256"],
            "plan_sha256": task["plan_sha256"],
        }
        expected_key = "p1r-" + hashlib.sha256(
            bridge.canonical_json_bytes(binding)
        ).hexdigest()
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(len(result_posts), 2)
        self.assertEqual(result_posts[0], result_posts[1])
        self.assertEqual(result_posts[0][0], expected_key)
        self.assertEqual(
            json.loads(result_posts[0][1].decode("utf-8"))["mode"],
            "bridge-success-v1",
        )
        self.assertEqual(self.workbench.get_task(task["id"])["status"], "succeeded")

    def test_lost_result_replay_with_failed_final_get_is_outcome_unknown(self) -> None:
        task = self.approved_automatic_task("p01")
        result_posts = []
        post_count = 0

        def request(port, token, method, path, **kwargs):
            nonlocal post_count
            if method == "POST" and path.endswith("/result"):
                post_count += 1
                result_posts.append((kwargs["idempotency_key"], kwargs["body"]))
                if post_count == 1:
                    raise bridge.BridgeError("service_unavailable")
                bridge._service_request(port, token, method, path, **kwargs)
                raise bridge.BridgeError("service_unavailable")
            if (
                method == "GET"
                and path == f"/v1/tasks/{task['id']}"
                and post_count >= 2
            ):
                raise bridge.BridgeError("service_unavailable")
            return bridge._service_request(port, token, method, path, **kwargs)

        with self.assertRaises(bridge.BridgeError) as caught:
            bridge.drive_once(
                port=self.port,
                workspace_id=self.workspace_id,
                task_id=task["id"],
                attempt_id=task["attempt_id"],
                input_sha256=task["input_sha256"],
                plan_sha256=task["plan_sha256"],
                executor=state.AUTO_AUDIT_EXECUTOR,
                token=TOKEN,
                request=request,
                worker=lambda frame, _timeout, _poll: self.successful_worker_response(
                    task, frame
                ),
            )

        self.assertEqual(caught.exception.code, "outcome_unknown")
        self.assertEqual(len(result_posts), 2)
        self.assertEqual(result_posts[0], result_posts[1])
        self.assertTrue(
            all(
                json.loads(body.decode("utf-8"))["mode"] == "bridge-success-v1"
                for _, body in result_posts
            )
        )
        self.assertEqual(self.workbench.get_task(task["id"])["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
