"""Synthetic tests for the fixed stdio paper-audit bridge and worker."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

import _support

from rla import _workbench_bridge as bridge
from rla import _workbench_catalog as catalog
from rla import _workbench_http as http
from rla import _workbench_state as state
from rla import _workbench_worker as worker


WORKSPACE_ID = "0" * 32
TASK_ID = "1" * 32
ATTEMPT_ID = "2" * 32


def _worker_frame(paper: dict, *, request_id: str = ATTEMPT_ID) -> bytes:
    params = {
        "workspace_id": WORKSPACE_ID,
        "task_id": TASK_ID,
        "attempt_id": ATTEMPT_ID,
        "input_sha256": "3" * 64,
        "plan_sha256": "4" * 64,
        "snapshot_version": "5" * 64,
        "paper": paper,
    }
    request = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "rla.paperAudit.v1",
        "params": params,
    }
    return worker.canonical_json_bytes(request) + b"\n"


class FixedVectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="rla-bridge-vector-")
        self.root = Path(self._temp.name) / "workspace"
        with mock.patch.object(
            catalog.uuid, "uuid4", return_value=uuid.UUID(int=0)
        ):
            self.assertEqual(state.init_demo(self.root), WORKSPACE_ID)
        self.workbench = state.open_workspace(self.root)

    def tearDown(self) -> None:
        self.workbench.close()
        self._temp.cleanup()

    def test_audited_paper_artifact_and_plan_hashes_match_fixed_vectors(self) -> None:
        snapshot = self.workbench._current_snapshot()
        self.assertEqual(
            snapshot["version"],
            "b23e720d80b925be9f5f167a9a5d5c4b6d8864ea9a86d491837ed97bd70a5278",
        )
        expected = {
            "p01": (
                "9fbaefb48b5a494a55c53d8b5ed7e2618ed651ed06c3ee44a15ee2d53070f5e8",
                1333,
                "e0f9bd08eee86f960d8c5d354705f81fe9b4081c875646a6bdb86be33dae5b48",
                "d28f6f842d7ace8ac7402e4be09101a6c1892725970c6919808efde5c347ccc8",
                [],
                False,
                True,
            ),
            "p05": (
                "472e2d0483f98aa7dde70001d264b78193e2db768ff2ed564764b23d988eac88",
                1263,
                "d58a1606e74242665e221631fec8304a4730f86d26f262d4446a4fb701d5b71f",
                None,
                ["translation"],
                True,
                True,
            ),
            "p21": (
                "4b1dfbf3b8324f10899ff862e0941f5435d40f76a92ee688ff8d4446063fbfe1",
                974,
                "56f8a5c9dbaddbde93d76f97306afd1dc1712592a14091d28752798360944eb6",
                None,
                ["original"],
                True,
                False,
            ),
        }
        for paper_id, wanted in expected.items():
            with self.subTest(paper_id=paper_id):
                envelope, input_sha, plan = self.workbench._audit_plan(
                    TASK_ID,
                    ATTEMPT_ID,
                    snapshot,
                    paper_id,
                    executor=state.AUTO_AUDIT_EXECUTOR,
                )
                artifact = state.build_paper_audit_artifact(
                    snapshot, paper_id, WORKSPACE_ID
                )
                input_bytes = state.canonical_json_bytes(envelope)
                artifact_bytes = state.canonical_json_bytes(artifact)
                self.assertEqual(len(input_bytes), 26815)
                self.assertEqual(input_sha, wanted[0])
                self.assertEqual(len(artifact_bytes), wanted[1])
                self.assertEqual(hashlib.sha256(artifact_bytes).hexdigest(), wanted[2])
                if wanted[3] is not None:
                    self.assertEqual(
                        hashlib.sha256(
                            state.canonical_json_bytes(plan)
                        ).hexdigest(),
                        wanted[3],
                    )
                self.assertEqual(artifact["missing_attachments"], wanted[4])
                self.assertIs(artifact["partial"], wanted[5])
                self.assertEqual(artifact["note"] is not None, wanted[6])


class WorkerProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="rla-worker-test-")
        self.root = Path(self._temp.name) / "workspace"
        self.workspace_id = state.init_demo(self.root)
        self.workbench = state.open_workspace(self.root)
        self.snapshot = self.workbench._current_snapshot()
        self.paper = bridge._project_worker_paper(self.snapshot, "p01")

    def tearDown(self) -> None:
        self.workbench.close()
        self._temp.cleanup()

    def run_worker(self, frame: bytes) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [
                os.fspath(Path(sys.executable).resolve()),
                "-I",
                "-S",
                "-B",
                os.fspath(Path(worker.__file__).resolve()),
            ],
            input=frame,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=10,
        )

    def test_worker_returns_one_canonical_success_frame(self) -> None:
        completed = self.run_worker(_worker_frame(self.paper))
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stderr, b"")
        self.assertEqual(completed.stdout.count(b"\n"), 1)
        self.assertTrue(completed.stdout.endswith(b"\n"))
        response = json.loads(completed.stdout[:-1].decode("utf-8"))
        self.assertEqual(set(response), {"jsonrpc", "id", "result"})
        self.assertEqual(response["id"], ATTEMPT_ID)
        artifact = worker.build_paper_audit_artifact(
            {"version": "5" * 64, "papers": [self.paper]},
            "p01",
            WORKSPACE_ID,
        )
        self.assertEqual(
            response["result"]["artifact_sha256"],
            hashlib.sha256(worker.canonical_json_bytes(artifact)).hexdigest(),
        )

    def test_worker_reports_invalid_params_for_unhashable_role(self) -> None:
        paper = json.loads(json.dumps(self.paper))
        paper["attachments"][0]["role"] = []
        completed = self.run_worker(_worker_frame(paper))
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stderr, b"")
        self.assertEqual(
            completed.stdout,
            worker.canonical_json_bytes(
                {
                    "jsonrpc": "2.0",
                    "id": ATTEMPT_ID,
                    "error": {"code": -32602, "message": "invalid_params"},
                }
            )
            + b"\n",
        )

    def test_protocol_decoder_rejects_duplicate_nonfinite_and_deep_json(self) -> None:
        for raw in (
            b'{"id":"a","id":"b"}',
            b'{"value":NaN}',
            b'{"value":' + b"[" * 33 + b"0" + b"]" * 33 + b"}",
        ):
            with self.subTest(raw=raw[:24]), self.assertRaises(ValueError):
                bridge._decode_json(raw)

    def test_worker_response_requires_canonical_single_frame(self) -> None:
        canonical = b'{"id":"attempt","jsonrpc":"2.0","result":{}}\n'
        self.assertEqual(
            bridge._parse_worker_response(canonical)["id"], "attempt"
        )
        for raw in (
            b'{ "id":"attempt","jsonrpc":"2.0","result":{} }\n',
            canonical + b'{}\n',
            b'{"id":"attempt","id":"attempt","jsonrpc":"2.0","result":{}}\n',
        ):
            with self.subTest(raw=raw), self.assertRaises(bridge.BridgeError) as caught:
                bridge._parse_worker_response(raw)
            self.assertEqual(caught.exception.code, "worker_protocol")

    def test_http_server_error_is_unavailable_even_with_malformed_body(self) -> None:
        with self.assertRaises(bridge.BridgeError) as caught:
            bridge._response_json((503, b"not-json"))
        self.assertEqual(caught.exception.code, "service_unavailable")

    def test_retry_cleared_handoff_still_reports_attempt_mismatch(self) -> None:
        task = self.workbench.create_task(
            "paper_audit", "p01", executor=state.AUTO_AUDIT_EXECUTOR
        )
        approved = self.workbench.approve(task["id"], task["plan_sha256"])
        waiting = self.workbench.run(task["id"], approved["plan_sha256"])
        current = json.loads(json.dumps(waiting))
        current["attempt_id"] = "f" * 32
        current["handoff"] = None
        binding = {
            "workspace_id": self.workspace_id,
            "task_id": waiting["id"],
            "attempt_id": waiting["attempt_id"],
            "input_sha256": waiting["input_sha256"],
            "plan_sha256": waiting["plan_sha256"],
        }
        with self.assertRaises(bridge.BridgeError) as caught:
            bridge._validate_binding(waiting, current, binding)
        self.assertEqual(caught.exception.code, "attempt_mismatch")


class CommandLineValidationTests(unittest.TestCase):
    def valid_args(self) -> list[str]:
        return [
            "drive-once",
            "--port",
            "18765",
            "--workspace-id",
            WORKSPACE_ID,
            "--task-id",
            TASK_ID,
            "--attempt-id",
            ATTEMPT_ID,
            "--input-sha256",
            "3" * 64,
            "--plan-sha256",
            "4" * 64,
            "--executor",
            "synthetic-stdio-v1",
        ]

    def test_duplicate_options_are_usage_errors_before_token_lookup(self) -> None:
        stderr = mock.Mock()
        args = self.valid_args() + ["--port=18765"]
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            http, "_write_stderr", stderr
        ):
            self.assertEqual(http.main(args), 2)
        stderr.assert_called_once_with("usage_error\n")

    def test_missing_token_is_reported_after_valid_argument_checks(self) -> None:
        stderr = mock.Mock()
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            http, "_write_stderr", stderr
        ):
            self.assertEqual(http.main(self.valid_args()), 2)
        stderr.assert_called_once_with("token_error\n")

    def test_invalid_range_precedes_token_lookup(self) -> None:
        stderr = mock.Mock()
        args = self.valid_args()
        args[args.index("18765")] = "65536"
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            http, "_write_stderr", stderr
        ):
            self.assertEqual(http.main(args), 2)
        stderr.assert_called_once_with("usage_error\n")


@unittest.skipUnless(os.name == "nt", "Windows Job Object behavior is Windows-only")
class WindowsWorkerProcessTests(unittest.TestCase):
    _SENSITIVE_ENV = (
        "RLA_WORKBENCH_TOKEN",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "PYTHONPATH",
        "USERPROFILE",
    )

    def run_script(
        self,
        source: str,
        *,
        timeout_ms: int = 1000,
        environment: dict[str, str] | None = None,
        job_error: OSError | None = None,
    ) -> tuple[str | None, dict | None, list[tuple[subprocess.Popen, list[float | None]]], Path]:
        temporary = tempfile.TemporaryDirectory(prefix="rla-worker-process-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        script = root / "test_worker.py"
        marker = root / "marker.json"
        script.write_text(source, encoding="utf-8")
        base_python = Path(
            getattr(sys, "_base_executable", None) or sys.executable
        ).resolve()
        processes: list[tuple[subprocess.Popen, list[float | None]]] = []
        real_popen = subprocess.Popen

        def tracked_popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            waits: list[float | None] = []
            original_wait = process.wait

            def tracked_wait(*wait_args, **wait_kwargs):
                waits.append(wait_kwargs.get("timeout"))
                return original_wait(*wait_args, **wait_kwargs)

            process.wait = tracked_wait
            processes.append((process, waits))
            return process

        outcome = None
        response = None
        patches = [
            mock.patch.object(
                bridge,
                "_resolve_worker_paths",
                return_value=(base_python, script.resolve()),
            ),
            mock.patch.object(bridge.subprocess, "Popen", new=tracked_popen),
            mock.patch.dict(
                os.environ,
                environment or {},
                clear=False,
            ),
        ]
        if job_error is not None:
            patches.append(
                mock.patch.object(
                    bridge,
                    "_job_object_for",
                    side_effect=job_error,
                )
            )
        with patches[0], patches[1], patches[2]:
            if len(patches) == 4:
                with patches[3]:
                    outcome, response = self._invoke(script, timeout_ms)
            else:
                outcome, response = self._invoke(script, timeout_ms)
        return outcome, response, processes, marker

    @staticmethod
    def _invoke(script: Path, timeout_ms: int) -> tuple[str | None, dict | None]:
        del script
        try:
            response = bridge._run_worker(
                b"synthetic-test-frame\n",
                timeout_ms,
                lambda _timeout: None,
            )
        except bridge.BridgeError as exc:
            return exc.code, None
        return None, response

    def assert_reaped(self, processes) -> None:
        self.assertEqual(len(processes), 1)
        process, waits = processes[0]
        self.assertIsNotNone(process.poll())
        self.assertTrue(waits, "worker Popen.wait() was not called")

    def test_job_creation_or_binding_failure_stops_before_sending_frame(self) -> None:
        for failure_stage in ("create_job", "assign_process"):
            with self.subTest(failure_stage=failure_stage):
                marker_name = None
                with tempfile.TemporaryDirectory(prefix="rla-job-marker-") as root:
                    marker_name = Path(root) / "received.bin"
                    source = (
                        "import pathlib, sys\n"
                        "raw = sys.stdin.buffer.read()\n"
                        f"if raw: pathlib.Path({str(marker_name)!r}).write_bytes(raw)\n"
                    )
                    outcome, _response, processes, _marker = self.run_script(
                        source,
                        job_error=OSError(f"synthetic {failure_stage} failure"),
                    )
                    self.assertEqual(outcome, "worker_start_failed")
                    self.assert_reaped(processes)
                    self.assertFalse(marker_name.exists())

    def test_timeout_kills_and_reaps_real_worker_process(self) -> None:
        source = "import sys, time\nsys.stdin.buffer.read()\ntime.sleep(30)\n"
        outcome, _response, processes, _marker = self.run_script(
            source, timeout_ms=1000
        )
        self.assertEqual(outcome, "worker_timeout")
        self.assert_reaped(processes)

    def test_stdout_and_stderr_limits_kill_and_reap_real_worker_processes(self) -> None:
        sources = {
            "stdout": (
                "import sys, time\nsys.stdin.buffer.read()\n"
                "sys.stdout.buffer.write(b'x' * 8192)\n"
                "sys.stdout.buffer.flush()\ntime.sleep(30)\n"
            ),
            "stderr": (
                "import sys, time\nsys.stdin.buffer.read()\n"
                "sys.stderr.buffer.write(b'x' * 8192)\n"
                "sys.stderr.buffer.flush()\ntime.sleep(30)\n"
            ),
        }
        for stream_name, source in sources.items():
            with self.subTest(stream=stream_name):
                outcome, _response, processes, _marker = self.run_script(source)
                self.assertEqual(outcome, "worker_output_limit")
                self.assert_reaped(processes)

    def test_child_environment_excludes_tokens_proxies_and_python_paths(self) -> None:
        marker = Path(tempfile.gettempdir()) / (
            "rla-worker-env-" + uuid.uuid4().hex + ".json"
        )
        environment = {
            name: "synthetic-parent-marker-" + name.casefold()
            for name in self._SENSITIVE_ENV
        }
        keys_literal = repr(list(self._SENSITIVE_ENV))
        source = (
            "import json, os, sys\n"
            f"keys = {keys_literal}\n"
            "found = {key: key in os.environ for key in keys}\n"
            f"open({str(marker)!r}, 'w', encoding='utf-8').write(json.dumps(found))\n"
            "sys.stdin.buffer.read()\n"
            "sys.stdout.buffer.write(b'{\"id\":\"probe\",\"jsonrpc\":\"2.0\",\"result\":{}}\\n')\n"
        )
        outcome, response, processes, _marker = self.run_script(
            source, environment=environment
        )
        try:
            self.assertIsNone(outcome)
            self.assertEqual(response, {
                "id": "probe",
                "jsonrpc": "2.0",
                "result": {},
            })
            self.assert_reaped(processes)
            found = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(found, {name: False for name in self._SENSITIVE_ENV})
        finally:
            marker.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
