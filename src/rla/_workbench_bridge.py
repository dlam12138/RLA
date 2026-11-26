"""One-shot, fixed-worker bridge for approved P1 paper-audit tasks."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import _workbench_state

MAX_HTTP_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_HTTP_REQUEST_BYTES = 64 * 1024
MAX_WORKER_STDOUT_BYTES = 4 * 1024
MAX_WORKER_STDERR_BYTES = 4 * 1024
HTTP_DEADLINE_SECONDS = 2.0
POLL_INTERVAL_SECONDS = 0.250

_HEX32_RE = re.compile(r"[0-9a-f]{32}")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_CONTENT_LENGTH_RE = re.compile(r"[0-9]{1,10}")
_TASK_FIELDS = frozenset(
    {
        "id",
        "kind",
        "paper_id",
        "status",
        "attempt_id",
        "input_sha256",
        "plan_sha256",
        "plan",
        "approval",
        "events",
        "effects",
        "handoff",
        "error",
    }
)
_PLAN_FIELDS = frozenset(
    {
        "kind",
        "task_id",
        "attempt_id",
        "paper_id",
        "snapshot_version",
        "input_sha256",
        "artifact_path",
        "artifact_kind",
        "executor",
        "result_policy",
        "artifact_sha256",
    }
)
_ENVELOPE_FIELDS = frozenset(
    {
        "kind",
        "task_id",
        "attempt_id",
        "workspace_id",
        "snapshot_version",
        "paper_id",
        "artifact_path",
        "snapshot",
        "required_artifact",
    }
)
_PAPER_FIELDS = (
    "id",
    "title",
    "authors",
    "year",
    "doi",
    "citation_key",
    "type",
    "categories",
    "attachments",
    "note",
    "provenance",
    "partial",
)
_BINDING_FIELDS = (
    "workspace_id",
    "task_id",
    "attempt_id",
    "input_sha256",
    "plan_sha256",
)
_RESULT_ERRORS = _workbench_state.AUTO_FAILURE_CODES | frozenset(
    {"artifact_conflict", "artifact_unverified", "lease_expired"}
)


class BridgeError(Exception):
    """A fixed bridge outcome safe for one-line CLI diagnostics."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def canonical_json_bytes(value: Any) -> bytes:
    return _workbench_state.canonical_json_bytes(value)


def _reject_constant(_value: str) -> None:
    raise ValueError("non-finite number")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _depth_ok(value: Any, limit: int = 32) -> bool:
    pending = [(value, 1)]
    while pending:
        current, depth = pending.pop()
        if depth > limit:
            return False
        if isinstance(current, dict):
            pending.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            pending.extend((item, depth + 1) for item in current)
    return True


def _decode_json(raw: bytes) -> Any:
    value = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_object_without_duplicates,
        parse_constant=_reject_constant,
    )
    if not _depth_ok(value):
        raise ValueError("JSON nesting limit")
    return value


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _binding(
    workspace_id: str,
    task_id: str,
    attempt_id: str,
    input_sha256: str,
    plan_sha256: str,
) -> dict[str, str]:
    return {
        "workspace_id": workspace_id,
        "task_id": task_id,
        "attempt_id": attempt_id,
        "input_sha256": input_sha256,
        "plan_sha256": plan_sha256,
    }


def _service_request(
    port: int,
    token: str,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    idempotency_key: str | None = None,
    timeout: float = HTTP_DEADLINE_SECONDS,
) -> tuple[int, bytes]:
    """Send one bounded HTTP/1.1 request directly to the fixed IPv4 loopback."""

    if method not in {"GET", "POST"} or not path.startswith("/v1/"):
        raise BridgeError("invalid_response")
    if body is not None and len(body) > MAX_HTTP_REQUEST_BYTES:
        raise BridgeError("invalid_response")
    deadline = time.monotonic() + min(timeout, HTTP_DEADLINE_SECONDS)
    try:
        connection = socket.create_connection(
            ("127.0.0.1", port), timeout=max(0.001, deadline - time.monotonic())
        )
    except (OSError, TimeoutError):
        raise BridgeError("service_unavailable") from None

    def receive(size: int) -> bytes:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        connection.settimeout(remaining)
        try:
            return connection.recv(size)
        except (OSError, TimeoutError):
            raise BridgeError("service_unavailable") from None

    try:
        lines = [
            f"{method} {path} HTTP/1.1\r\n",
            f"Host: 127.0.0.1:{port}\r\n",
            f"Authorization: Bearer {token}\r\n",
            "Accept: application/json\r\n",
            "Connection: close\r\n",
        ]
        if body is not None:
            lines.extend(
                (
                    "Content-Type: application/json\r\n",
                    f"Content-Length: {len(body)}\r\n",
                )
            )
            if idempotency_key is None:
                raise BridgeError("invalid_response")
            lines.append(f"Idempotency-Key: {idempotency_key}\r\n")
        elif idempotency_key is not None:
            raise BridgeError("invalid_response")
        request = "".join(lines).encode("ascii") + b"\r\n"
        if body is not None:
            request += body
        connection.settimeout(max(0.001, deadline - time.monotonic()))
        connection.sendall(request)

        header = bytearray()
        while b"\r\n\r\n" not in header:
            if len(header) > 16 * 1024:
                raise BridgeError("invalid_response")
            chunk = receive(4096)
            if not chunk:
                raise BridgeError("invalid_response")
            header.extend(chunk)
        raw_header, remainder = bytes(header).split(b"\r\n\r\n", 1)
        try:
            header_lines = raw_header.decode("ascii").split("\r\n")
            status_parts = header_lines[0].split(" ")
            if (
                len(status_parts) != 3
                or status_parts[0] != "HTTP/1.1"
                or not status_parts[1].isdigit()
                or not status_parts[2]
            ):
                raise ValueError("status line")
            status = int(status_parts[1])
            response_headers: dict[str, list[str]] = {}
            for line in header_lines[1:]:
                name, separator, value = line.partition(":")
                if not separator or not name or any(ord(c) < 33 for c in name):
                    raise ValueError("header")
                response_headers.setdefault(name.casefold(), []).append(
                    value.strip()
                )
            if "transfer-encoding" in response_headers:
                raise ValueError("transfer encoding")
            lengths = response_headers.get("content-length", [])
            if len(lengths) != 1 or _CONTENT_LENGTH_RE.fullmatch(lengths[0]) is None:
                raise ValueError("content length")
            length = int(lengths[0])
            if length > MAX_HTTP_RESPONSE_BYTES:
                raise ValueError("response too large")
            content_types = response_headers.get("content-type", [])
            if len(content_types) != 1 or content_types[0].casefold() not in {
                "application/json",
                "application/json; charset=utf-8",
            }:
                raise ValueError("content type")
        except (UnicodeError, ValueError):
            raise BridgeError("invalid_response") from None

        payload = bytearray(remainder)
        if len(payload) > length:
            raise BridgeError("invalid_response")
        while len(payload) < length:
            chunk = receive(min(64 * 1024, length - len(payload)))
            if not chunk:
                raise BridgeError("invalid_response")
            payload.extend(chunk)
        extra = receive(1)
        if extra:
            raise BridgeError("invalid_response")
        return status, bytes(payload)
    except BridgeError:
        raise
    except (OSError, TimeoutError):
        raise BridgeError("service_unavailable") from None
    finally:
        connection.close()


def _response_json(
    response: tuple[int, bytes], *, expected_status: int = 200
) -> dict:
    status, raw = response
    if status >= 500:
        raise BridgeError("service_unavailable")
    if status in {401, 403}:
        raise BridgeError("service_denied")
    try:
        value = _decode_json(raw)
    except (UnicodeError, ValueError, RecursionError):
        raise BridgeError("invalid_response") from None
    if status != expected_status:
        if 300 <= status < 400 or 400 <= status < 500:
            error = value.get("error") if isinstance(value, dict) else None
            if isinstance(error, str) and error in {
                "task_cancelled",
                "lease_expired",
                "invalid_state",
                "workspace_mismatch",
                "task_mismatch",
                "attempt_mismatch",
                "input_mismatch",
                "plan_mismatch",
                "artifact_conflict",
                "artifact_unverified",
            }:
                raise BridgeError(error)
            raise BridgeError("service_denied")
        if status >= 500:
            raise BridgeError("service_unavailable")
        raise BridgeError("invalid_response")
    if not isinstance(value, dict):
        raise BridgeError("invalid_response")
    return value


def _parse_lease(value: Any) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise BridgeError("invalid_response")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise BridgeError("invalid_response") from None
    if parsed.tzinfo is None:
        raise BridgeError("invalid_response")
    return parsed.astimezone(timezone.utc)


def _verify_task_shape(task: Any) -> dict:
    if not isinstance(task, dict) or set(task) != _TASK_FIELDS:
        raise BridgeError("invalid_response")
    if not isinstance(task.get("plan"), dict) or not isinstance(
        task.get("handoff"), (dict, type(None))
    ):
        raise BridgeError("invalid_response")
    return task


def _project_worker_paper(snapshot: dict, paper_id: str) -> dict:
    paper = next(
        (
            item
            for item in snapshot["papers"]
            if isinstance(item, dict) and item.get("id") == paper_id
        ),
        None,
    )
    if paper is None:
        raise BridgeError("invalid_response")
    projected = {name: paper.get(name) for name in _PAPER_FIELDS}
    projected["attachments"] = [
        {
            "role": item.get("role"),
            "path": item.get("path"),
            "status": item.get("status"),
            "sha256": item.get("sha256"),
            "bytes": item.get("bytes"),
        }
        for item in paper.get("attachments", [])
        if isinstance(item, dict)
    ]
    note = paper.get("note")
    projected["note"] = (
        None
        if note is None
        else {
            "path": note.get("path"),
            "status": note.get("status"),
            "sha256": note.get("sha256"),
        }
    )
    provenance = paper.get("provenance")
    if not isinstance(provenance, dict):
        raise BridgeError("invalid_response")
    projected["provenance"] = {
        name: provenance.get(name)
        for name in (
            "export_sha256",
            "index",
            "source_match",
            "observed_index",
            "record_sha256",
        )
    }
    return projected


def _validate_binding(
    handoff_task: Any,
    current: Any,
    binding: dict[str, str],
) -> tuple[dict, dict, dict, dict]:
    handoff_task = _verify_task_shape(handoff_task)
    current = _verify_task_shape(current)
    handoff = handoff_task["handoff"]
    current_handoff = current["handoff"]
    if not isinstance(handoff, dict) or set(handoff) != {
        "task_id",
        "attempt_id",
        "input_sha256",
        "artifact_path",
        "instructions",
        "input",
        "lease_expires_at",
    }:
        raise BridgeError("invalid_response")
    envelope = handoff.get("input")
    plan = current.get("plan")
    approval = current.get("approval")
    if not isinstance(envelope, dict) or set(envelope) != _ENVELOPE_FIELDS:
        raise BridgeError("invalid_response")

    # The specified order is kept stable so one failed binding has one
    # deterministic diagnostic even if several returned fields are wrong.
    if envelope.get("workspace_id") != binding["workspace_id"]:
        raise BridgeError("workspace_mismatch")
    if (
        current.get("id") != binding["task_id"]
        or handoff_task.get("id") != binding["task_id"]
        or handoff.get("task_id") != binding["task_id"]
        or (
            isinstance(current_handoff, dict)
            and current_handoff.get("task_id") != binding["task_id"]
        )
    ):
        raise BridgeError("task_mismatch")
    if (
        current.get("attempt_id") != binding["attempt_id"]
        or handoff_task.get("attempt_id") != binding["attempt_id"]
        or handoff.get("attempt_id") != binding["attempt_id"]
        or (
            isinstance(current_handoff, dict)
            and current_handoff.get("attempt_id") != binding["attempt_id"]
        )
    ):
        raise BridgeError("attempt_mismatch")
    if (
        current.get("input_sha256") != binding["input_sha256"]
        or handoff_task.get("input_sha256") != binding["input_sha256"]
        or handoff.get("input_sha256") != binding["input_sha256"]
        or (
            isinstance(current_handoff, dict)
            and current_handoff.get("input_sha256") != binding["input_sha256"]
        )
    ):
        raise BridgeError("input_mismatch")
    if _sha256(canonical_json_bytes(envelope)) != binding["input_sha256"]:
        raise BridgeError("input_mismatch")
    if (
        current.get("plan_sha256") != binding["plan_sha256"]
        or not isinstance(plan, dict)
        or _sha256(canonical_json_bytes(plan)) != binding["plan_sha256"]
        or not isinstance(approval, dict)
        or approval.get("plan_sha256") != binding["plan_sha256"]
        or approval.get("input_sha256") != binding["input_sha256"]
        or approval.get("source_version") != plan.get("snapshot_version")
    ):
        raise BridgeError("plan_mismatch")

    if set(plan) != _PLAN_FIELDS:
        raise BridgeError("invalid_response")
    if (
        plan.get("executor") != "synthetic-stdio-v1"
        or plan.get("result_policy") != "create-exclusive-v1"
        or plan.get("kind") != "paper_audit"
        or plan.get("task_id") != binding["task_id"]
        or plan.get("attempt_id") != binding["attempt_id"]
        or plan.get("input_sha256") != binding["input_sha256"]
        or plan.get("artifact_kind") != "rla-paper-audit-v1"
        or not isinstance(plan.get("paper_id"), str)
        or not isinstance(plan.get("snapshot_version"), str)
        or not isinstance(plan.get("artifact_sha256"), str)
        or _SHA256_RE.fullmatch(plan["artifact_sha256"]) is None
    ):
        raise BridgeError("plan_mismatch")

    expected_path = (
        f"results/{binding['task_id']}/{binding['attempt_id']}/paper-audit.json"
    )
    if plan.get("artifact_path") != expected_path or handoff.get(
        "artifact_path"
    ) != expected_path:
        raise BridgeError("invalid_response")
    if (
        envelope.get("kind") != "rla-paper-audit-envelope-v1"
        or envelope.get("task_id") != binding["task_id"]
        or envelope.get("attempt_id") != binding["attempt_id"]
        or envelope.get("paper_id") != plan["paper_id"]
        or envelope.get("snapshot_version") != plan["snapshot_version"]
        or envelope.get("artifact_path") != expected_path
    ):
        raise BridgeError("input_mismatch")
    snapshot = envelope.get("snapshot")
    if not isinstance(snapshot, dict):
        raise BridgeError("invalid_response")
    try:
        _workbench_state._checked_snapshot(snapshot)
    except (TypeError, ValueError):
        raise BridgeError("invalid_response") from None
    version_body = {key: value for key, value in snapshot.items() if key != "version"}
    if (
        snapshot.get("version") != plan["snapshot_version"]
        or _sha256(canonical_json_bytes(version_body)) != snapshot.get("version")
    ):
        raise BridgeError("input_mismatch")
    if handoff_task.get("status") == "cancelled" or current.get("status") == "cancelled":
        raise BridgeError("task_cancelled")
    if current.get("status") != "waiting_for_acp":
        error = current.get("error")
        if (
            current.get("status") == "needs_review"
            and isinstance(error, str)
            and error in _RESULT_ERRORS
        ):
            raise BridgeError(error)
        raise BridgeError("invalid_state")
    if current_handoff != handoff:
        raise BridgeError("invalid_response")
    expires = _parse_lease(handoff.get("lease_expires_at"))
    if expires <= datetime.now(timezone.utc):
        raise BridgeError("lease_expired")
    if not isinstance(handoff.get("instructions"), str):
        raise BridgeError("invalid_response")
    paper = _project_worker_paper(snapshot, plan["paper_id"])
    return current, plan, envelope, paper


def _validate_task_binding_for_handoff_error(
    value: Any, binding: dict[str, str]
) -> dict:
    """Check fields available on the current task before requiring handoff."""

    task = _verify_task_shape(value)
    handoff = task["handoff"]
    envelope = handoff.get("input") if isinstance(handoff, dict) else None
    if (
        isinstance(envelope, dict)
        and "workspace_id" in envelope
        and envelope["workspace_id"] != binding["workspace_id"]
    ):
        raise BridgeError("workspace_mismatch")
    if task.get("id") != binding["task_id"] or (
        isinstance(handoff, dict)
        and "task_id" in handoff
        and handoff["task_id"] != binding["task_id"]
    ):
        raise BridgeError("task_mismatch")
    if task.get("attempt_id") != binding["attempt_id"] or (
        isinstance(handoff, dict)
        and "attempt_id" in handoff
        and handoff["attempt_id"] != binding["attempt_id"]
    ):
        raise BridgeError("attempt_mismatch")
    if task.get("input_sha256") != binding["input_sha256"] or (
        isinstance(handoff, dict)
        and "input_sha256" in handoff
        and handoff["input_sha256"] != binding["input_sha256"]
    ):
        raise BridgeError("input_mismatch")
    if isinstance(envelope, dict) and _sha256(
        canonical_json_bytes(envelope)
    ) != binding["input_sha256"]:
        raise BridgeError("input_mismatch")
    if task.get("plan_sha256") != binding["plan_sha256"]:
        raise BridgeError("plan_mismatch")
    try:
        plan_sha256 = _sha256(canonical_json_bytes(task["plan"]))
    except (TypeError, ValueError, RecursionError):
        raise BridgeError("invalid_response") from None
    if plan_sha256 != binding["plan_sha256"]:
        raise BridgeError("plan_mismatch")
    return task


def _diagnose_handoff_error_task(
    value: Any, binding: dict[str, str]
) -> None:
    task = _validate_task_binding_for_handoff_error(value, binding)
    if task["handoff"] is not None:
        _validate_binding(task, task, binding)
        return
    if task.get("status") == "cancelled":
        raise BridgeError("task_cancelled")
    error = task.get("error")
    if (
        task.get("status") == "needs_review"
        and isinstance(error, str)
        and error in _RESULT_ERRORS
    ):
        raise BridgeError(error)
    raise BridgeError("invalid_state")


def _job_object_for(process: subprocess.Popen[bytes]) -> int:
    if os.name != "nt":
        raise OSError("Windows job objects are required")
    from ctypes import wintypes

    class BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimit),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    info = ExtendedLimit()
    info.BasicLimitInformation.LimitFlags = 0x2000 | 0x0008
    info.BasicLimitInformation.ActiveProcessLimit = 1
    if not kernel32.SetInformationJobObject(
        handle,
        9,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise OSError(error, "SetInformationJobObject failed")
    process_handle = wintypes.HANDLE(int(process._handle))
    if not kernel32.AssignProcessToJobObject(handle, process_handle):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise OSError(error, "AssignProcessToJobObject failed")
    return int(handle)


def _close_job(handle: int | None) -> None:
    if handle is None or os.name != "nt":
        return
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(wintypes.HANDLE(handle))


def _resolve_worker_paths() -> tuple[Path, Path]:
    base_executable = getattr(sys, "_base_executable", None) or sys.executable
    python = Path(base_executable).resolve(strict=True)
    script_source = Path(__file__).with_name("_workbench_worker.py").absolute()
    info = os.lstat(script_source)
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & 0x400
    ):
        raise OSError("worker script is linked")
    script = script_source.resolve(strict=True)
    if (
        not script.is_file()
        or not python.is_absolute()
        or not script.is_absolute()
    ):
        raise OSError("worker executable unavailable")
    return python, script


def _parse_worker_response(raw: bytes) -> dict:
    if not raw.endswith(b"\n") or raw.count(b"\n") != 1:
        raise BridgeError("worker_protocol")
    payload = raw[:-1]
    try:
        response = _decode_json(payload)
    except (UnicodeError, ValueError, RecursionError):
        raise BridgeError("worker_protocol") from None
    try:
        canonical = canonical_json_bytes(response)
    except (TypeError, ValueError, UnicodeError):
        raise BridgeError("worker_protocol") from None
    if (
        not isinstance(response, dict)
        or set(response)
        not in ({"jsonrpc", "id", "result"}, {"jsonrpc", "id", "error"})
        or response.get("jsonrpc") != "2.0"
        or not isinstance(response.get("id"), str)
        or canonical != payload
    ):
        raise BridgeError("worker_protocol")
    if "error" in response and response["error"] != {
        "code": -32602,
        "message": "invalid_params",
    }:
        raise BridgeError("worker_protocol")
    return response


def _run_worker(
    request_frame: bytes,
    timeout_ms: int,
    poll_service: Callable[[float], None],
) -> dict:
    if len(request_frame) > MAX_HTTP_REQUEST_BYTES:
        raise BridgeError("worker_output_limit")
    if os.name != "nt":
        raise BridgeError("worker_start_failed")
    try:
        python, script = _resolve_worker_paths()
    except OSError:
        raise BridgeError("worker_start_failed") from None

    environment: dict[str, str] = {}
    system_root = os.environ.get("SystemRoot")
    if not isinstance(system_root, str) or not os.path.isabs(system_root):
        raise BridgeError("worker_start_failed")
    if not os.path.isdir(system_root):
        raise BridgeError("worker_start_failed")
    environment["SystemRoot"] = system_root

    try:
        proc = subprocess.Popen(
            [str(python), "-I", "-S", "-B", str(script)],
            cwd=system_root,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError):
        raise BridgeError("worker_start_failed") from None

    job: int | None = None
    stdout = bytearray()
    stderr = bytearray()
    overflow: list[str] = []
    writer_error = threading.Event()
    output_overflow = threading.Event()

    def kill_process() -> None:
        try:
            proc.kill()
        except OSError:
            pass

    try:
        try:
            job = _job_object_for(proc)
        except OSError:
            kill_process()
            proc.wait(timeout=2)
            raise BridgeError("worker_start_failed") from None

        def reader(stream, destination: bytearray, limit: int, label: str) -> None:
            while True:
                try:
                    chunk = stream.read(min(1024, limit + 1 - len(destination)))
                except OSError:
                    return
                if not chunk:
                    return
                destination.extend(chunk)
                if len(destination) > limit:
                    overflow.append(label)
                    output_overflow.set()
                    kill_process()
                    return

        def write_input() -> None:
            try:
                assert proc.stdin is not None
                proc.stdin.write(request_frame)
                proc.stdin.flush()
            except (OSError, ValueError):
                writer_error.set()
            finally:
                if proc.stdin is not None:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass

        out_thread = threading.Thread(
            target=reader,
            args=(proc.stdout, stdout, MAX_WORKER_STDOUT_BYTES, "stdout"),
            daemon=True,
        )
        err_thread = threading.Thread(
            target=reader,
            args=(proc.stderr, stderr, MAX_WORKER_STDERR_BYTES, "stderr"),
            daemon=True,
        )
        out_thread.start()
        err_thread.start()
        writer_thread = threading.Thread(target=write_input, daemon=True)
        writer_thread.start()

        deadline = time.monotonic() + timeout_ms / 1000
        next_poll = time.monotonic()
        reason: str | None = None
        while proc.poll() is None:
            now = time.monotonic()
            if output_overflow.is_set():
                reason = "worker_output_limit"
                break
            if writer_error.is_set():
                reason = "worker_failed"
                break
            if now >= deadline:
                reason = "worker_timeout"
                break
            if now >= next_poll:
                remaining = max(0.001, min(HTTP_DEADLINE_SECONDS, deadline - now))
                try:
                    poll_service(remaining)
                except BridgeError as exc:
                    reason = exc.code
                    break
                next_poll = time.monotonic() + POLL_INTERVAL_SECONDS
            time.sleep(0.01)

        if reason is not None:
            kill_process()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if job is not None:
                    _close_job(job)
                    job = None
                proc.wait(timeout=2)
            raise BridgeError(reason)

        return_code = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        out_thread.join(timeout=1)
        err_thread.join(timeout=1)
        writer_thread.join(timeout=1)
        if output_overflow.is_set():
            raise BridgeError("worker_output_limit")
        if return_code != 0:
            raise BridgeError("worker_failed")
        if stderr:
            raise BridgeError("worker_failed")
        response = _parse_worker_response(bytes(stdout))
        if "error" in response:
            raise BridgeError("worker_protocol")
        return response
    except BridgeError:
        raise
    except (OSError, ValueError, UnicodeError, RecursionError, subprocess.TimeoutExpired):
        kill_process()
        raise BridgeError("worker_failed") from None
    finally:
        if proc.poll() is None:
            kill_process()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        _close_job(job)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


def _check_current_task(
    port: int,
    token: str,
    binding: dict[str, str],
    timeout: float = HTTP_DEADLINE_SECONDS,
    request: Callable[..., tuple[int, bytes]] = _service_request,
) -> dict:
    task = _fetch_current_task(port, token, binding, timeout, request)
    if task.get("status") == "cancelled":
        raise BridgeError("task_cancelled")
    if task.get("status") != "waiting_for_acp":
        error = task.get("error")
        if (
            task.get("status") in ("needs_review", "failed")
            and isinstance(error, str)
            and error in _RESULT_ERRORS
        ):
            raise BridgeError(error)
        raise BridgeError("invalid_state")
    handoff = task.get("handoff")
    if not isinstance(handoff, dict):
        raise BridgeError("invalid_response")
    if _parse_lease(handoff.get("lease_expires_at")) <= datetime.now(timezone.utc):
        raise BridgeError("lease_expired")
    return task


def _fetch_current_task(
    port: int,
    token: str,
    binding: dict[str, str],
    timeout: float = HTTP_DEADLINE_SECONDS,
    request: Callable[..., tuple[int, bytes]] = _service_request,
) -> dict:
    body = _response_json(
        request(
            port,
            token,
            "GET",
            f"/v1/tasks/{binding['task_id']}",
            timeout=timeout,
        )
    )
    task = _verify_task_shape(body)
    handoff = task.get("handoff")
    envelope = handoff.get("input") if isinstance(handoff, dict) else None
    if isinstance(envelope, dict) and envelope.get("workspace_id") != binding["workspace_id"]:
        raise BridgeError("workspace_mismatch")
    if task.get("id") != binding["task_id"]:
        raise BridgeError("task_mismatch")
    if isinstance(handoff, dict) and handoff.get("task_id") != binding["task_id"]:
        raise BridgeError("task_mismatch")
    if task.get("attempt_id") != binding["attempt_id"]:
        raise BridgeError("attempt_mismatch")
    if isinstance(handoff, dict) and handoff.get("attempt_id") != binding["attempt_id"]:
        raise BridgeError("attempt_mismatch")
    if task.get("input_sha256") != binding["input_sha256"]:
        raise BridgeError("input_mismatch")
    if isinstance(handoff, dict) and handoff.get("input_sha256") != binding["input_sha256"]:
        raise BridgeError("input_mismatch")
    if task.get("plan_sha256") != binding["plan_sha256"]:
        raise BridgeError("plan_mismatch")
    if (
        _sha256(canonical_json_bytes(task["plan"])) != binding["plan_sha256"]
        or not isinstance(task.get("approval"), dict)
        or task["approval"].get("plan_sha256") != binding["plan_sha256"]
        or task["approval"].get("input_sha256") != binding["input_sha256"]
        or task["approval"].get("source_version")
        != task["plan"].get("snapshot_version")
    ):
        raise BridgeError("plan_mismatch")
    return task


def _worker_result_matches(response: dict, binding: dict[str, str]) -> str:
    result = response.get("result")
    if not isinstance(result, dict) or set(result) != set(_BINDING_FIELDS) | {
        "artifact_sha256"
    }:
        raise BridgeError("worker_protocol")
    for name in _BINDING_FIELDS:
        if result.get(name) != binding[name]:
            raise BridgeError("worker_binding_mismatch")
    digest = result.get("artifact_sha256")
    if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
        raise BridgeError("worker_protocol")
    return digest


def _task_receipt(
    task: dict,
    binding: dict[str, str],
    artifact_path: str,
    artifact_sha256: str | None,
) -> dict:
    status = task.get("status")
    error = task.get("error")
    if status != "succeeded":
        if status == "cancelled":
            raise BridgeError("task_cancelled")
        if (
            status in ("needs_review", "failed")
            and isinstance(error, str)
            and error in _RESULT_ERRORS
        ):
            raise BridgeError(error)
        if status in ("waiting_for_acp", "running"):
            raise BridgeError("outcome_unknown")
        raise BridgeError("invalid_state")
    if (
        task.get("id") != binding["task_id"]
        or task.get("attempt_id") != binding["attempt_id"]
        or task.get("input_sha256") != binding["input_sha256"]
        or task.get("plan_sha256") != binding["plan_sha256"]
        or not isinstance(task.get("plan"), dict)
        or task["plan"].get("artifact_path") != artifact_path
        or task.get("effects") != [artifact_path]
        or artifact_sha256 is None
        or task["plan"].get("artifact_sha256") != artifact_sha256
    ):
        raise BridgeError("worker_binding_mismatch")
    return {
        "kind": "rla-workbench-drive-receipt-v1",
        "executor": "synthetic-stdio-v1",
        "workspace_id": binding["workspace_id"],
        "task_id": binding["task_id"],
        "attempt_id": binding["attempt_id"],
        "input_sha256": binding["input_sha256"],
        "plan_sha256": binding["plan_sha256"],
        "status": "succeeded",
        "artifact_path": artifact_path,
        "artifact_sha256": artifact_sha256,
        "error": None,
    }


def _submit_result(
    port: int,
    token: str,
    binding: dict[str, str],
    payload: dict,
    artifact_path: str,
    artifact_sha256: str | None,
    request: Callable[..., tuple[int, bytes]] = _service_request,
) -> dict:
    path = f"/v1/tasks/{binding['task_id']}/result"
    body = canonical_json_bytes(payload)
    request_key = "p1r-" + _sha256(canonical_json_bytes(binding))

    def post_once() -> dict:
        response = request(
            port,
            token,
            "POST",
            path,
            body=body,
            idempotency_key=request_key,
        )
        return _response_json(response)

    try:
        task = _verify_task_shape(post_once())
        return _task_receipt(task, binding, artifact_path, artifact_sha256)
    except BridgeError as first:
        # Only transport or malformed-response uncertainty can be reconciled
        # with a GET and one exact-byte replay. A fixed service rejection is
        # already a determinate outcome.
        if first.code not in {"service_unavailable", "invalid_response"}:
            raise
        try:
            current = _fetch_current_task(port, token, binding, request=request)
        except BridgeError as current_error:
            if current_error.code in {
                "task_cancelled",
                "attempt_mismatch",
                "input_mismatch",
                "plan_mismatch",
                "lease_expired",
            }:
                raise current_error
            if current_error.code not in {"service_unavailable", "invalid_response"}:
                raise current_error
            raise BridgeError("outcome_unknown") from None
        if current.get("status") == "succeeded":
            return _task_receipt(current, binding, artifact_path, artifact_sha256)
        if current.get("status") == "failed" or current.get("status") == "needs_review":
            _task_receipt(current, binding, artifact_path, artifact_sha256)
        if current.get("status") != "waiting_for_acp":
            if current.get("status") == "cancelled":
                raise BridgeError("task_cancelled")
            raise BridgeError("outcome_unknown")
        current = _check_current_task(port, token, binding, request=request)
        try:
            task = _verify_task_shape(post_once())
            return _task_receipt(task, binding, artifact_path, artifact_sha256)
        except BridgeError as second:
            if second.code not in {"service_unavailable", "invalid_response"}:
                raise
        try:
            current = _fetch_current_task(port, token, binding, request=request)
        except BridgeError as current_error:
            if current_error.code in {
                "task_cancelled",
                "attempt_mismatch",
                "input_mismatch",
                "plan_mismatch",
                "lease_expired",
            }:
                raise current_error
            raise BridgeError("outcome_unknown") from None
        if current.get("status") == "succeeded":
            return _task_receipt(current, binding, artifact_path, artifact_sha256)
        if current.get("status") == "failed" or current.get("status") == "needs_review":
            _task_receipt(current, binding, artifact_path, artifact_sha256)
        raise BridgeError("outcome_unknown") from None


def drive_once(
    *,
    port: int,
    workspace_id: str,
    task_id: str,
    attempt_id: str,
    input_sha256: str,
    plan_sha256: str,
    executor: str,
    token: str,
    timeout_ms: int = 10_000,
    request: Callable[..., tuple[int, bytes]] = _service_request,
    worker: Callable[[bytes, int, Callable[[float], None]], dict] = _run_worker,
) -> dict:
    if executor != "synthetic-stdio-v1":
        raise BridgeError("usage_error")
    binding = _binding(
        workspace_id, task_id, attempt_id, input_sha256, plan_sha256
    )
    for name in ("workspace_id", "task_id", "attempt_id"):
        if _HEX32_RE.fullmatch(binding[name]) is None:
            raise BridgeError("usage_error")
    for name in ("input_sha256", "plan_sha256"):
        if _SHA256_RE.fullmatch(binding[name]) is None:
            raise BridgeError("usage_error")
    if type(port) is not int or not 1 <= port <= 65535:
        raise BridgeError("usage_error")
    if type(timeout_ms) is not int or not 1000 <= timeout_ms <= 30000:
        raise BridgeError("usage_error")

    handoff_key = "p1h-" + _sha256(canonical_json_bytes(binding))
    handoff_body = b"{}"
    handoff_response = request(
        port,
        token,
        "POST",
        f"/v1/tasks/{task_id}/handoff",
        body=handoff_body,
        idempotency_key=handoff_key,
    )
    try:
        handoff_task = _response_json(handoff_response)
    except BridgeError as handoff_error:
        if handoff_error.code not in {"invalid_state", "lease_expired"}:
            raise
        try:
            current_body = _response_json(
                request(
                    port,
                    token,
                    "GET",
                    f"/v1/tasks/{task_id}",
                    timeout=HTTP_DEADLINE_SECONDS,
                )
            )
            _diagnose_handoff_error_task(current_body, binding)
        except BridgeError as current_error:
            if current_error.code in {
                "workspace_mismatch",
                "task_mismatch",
                "attempt_mismatch",
                "input_mismatch",
                "plan_mismatch",
                "task_cancelled",
                "invalid_state",
            } or current_error.code in _RESULT_ERRORS:
                raise current_error
        raise handoff_error
    current_body = _response_json(
        request(port, token, "GET", f"/v1/tasks/{task_id}")
    )
    current, plan, envelope, paper = _validate_binding(
        handoff_task, current_body, binding
    )
    if current.get("status") == "cancelled":
        raise BridgeError("task_cancelled")
    if current.get("status") != "waiting_for_acp":
        raise BridgeError("invalid_state")

    params = dict(binding)
    params.update(
        {"snapshot_version": plan["snapshot_version"], "paper": paper}
    )
    frame = canonical_json_bytes(
        {
            "jsonrpc": "2.0",
            "id": attempt_id,
            "method": "rla.paperAudit.v1",
            "params": params,
        }
    ) + b"\n"
    if len(frame) > MAX_HTTP_REQUEST_BYTES:
        raise BridgeError("worker_output_limit")

    def poll_service(request_timeout: float) -> None:
        latest = _check_current_task(
            port, token, binding, request_timeout, request
        )
        if latest.get("status") != "waiting_for_acp":
            if latest.get("status") == "cancelled":
                raise BridgeError("task_cancelled")
            raise BridgeError("invalid_state")

    try:
        worker_response = worker(frame, timeout_ms, poll_service)
        _check_current_task(port, token, binding, request=request)
        if (
            not isinstance(worker_response, dict)
            or worker_response.get("jsonrpc") != "2.0"
            or worker_response.get("id") != attempt_id
            or set(worker_response) != {"jsonrpc", "id", "result"}
        ):
            raise BridgeError("worker_protocol")
        artifact_sha256 = _worker_result_matches(worker_response, binding)
        if artifact_sha256 != plan["artifact_sha256"]:
            raise BridgeError("worker_digest_mismatch")
    except BridgeError as exc:
        # A task cancellation, superseding attempt or returned lease outranks
        # a concurrent worker or response-validation failure.
        try:
            _check_current_task(port, token, binding, request=request)
        except BridgeError as state_error:
            if state_error.code in {
                "task_cancelled",
                "attempt_mismatch",
                "input_mismatch",
                "plan_mismatch",
                "lease_expired",
            }:
                raise state_error
            if state_error.code in {"service_unavailable", "invalid_response"}:
                raise exc
            raise state_error
        worker_error = exc.code
        if worker_error not in _workbench_state.AUTO_FAILURE_CODES:
            raise
        failure_payload = dict(binding)
        failure_payload.update(
            {"mode": "bridge-failure-v1", "error": worker_error}
        )
        return _submit_result(
            port,
            token,
            binding,
            failure_payload,
            plan["artifact_path"],
            None,
            request,
        )

    success_payload = dict(binding)
    success_payload.update(
        {"mode": "bridge-success-v1", "artifact_sha256": artifact_sha256}
    )
    return _submit_result(
        port,
        token,
        binding,
        success_payload,
        plan["artifact_path"],
        artifact_sha256,
        request,
    )
