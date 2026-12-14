"""Authenticated loopback HTTP interface for the isolated workbench.

The server binds only to ``127.0.0.1``. Callers must present a bearer token
supplied through ``RLA_WORKBENCH_TOKEN`` at process start; the token lives in
memory only and is never written to the state database, a log, or a response.
Requests must use the exact loopback ``Host`` value and must not carry a
browser ``Origin`` header. POST bodies are limited, must be JSON objects, and
must include an idempotency key. Unknown paths, methods, and fields produce
fixed diagnostics; redirects and static file serving are not implemented.

This module coordinates :mod:`rla._workbench_state` and
:mod:`rla._workbench_publish`; it does not start an agent process and does not
touch an Obsidian or Zotero installation.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import _workbench_state
from . import _workbench_intake
from ._cli import _FixedArgumentParser, _write_stderr, _write_stdout

HOST = "127.0.0.1"
DEFAULT_PORT = 18765
TOKEN_ENV = "RLA_WORKBENCH_TOKEN"
MAX_BODY_BYTES = 64 * 1024
MAX_PATH_CHARS = 256
SOCKET_TIMEOUT_SECONDS = 10.0
TOKEN_MIN_CHARS = 32
TOKEN_MAX_CHARS = 512
IDEMPOTENCY_MIN_CHARS = 8
IDEMPOTENCY_MAX_CHARS = 128

_TOKEN_RE = re.compile(
    r"[A-Za-z0-9_-]{%d,%d}" % (TOKEN_MIN_CHARS, TOKEN_MAX_CHARS)
)
_IDEMPOTENCY_RE = re.compile(
    r"[A-Za-z0-9._:-]{%d,%d}"
    % (IDEMPOTENCY_MIN_CHARS, IDEMPOTENCY_MAX_CHARS)
)
_HEX32_RE = re.compile(r"[0-9a-f]{32}")
_CONTENT_LENGTH_RE = re.compile(r"[0-9]{1,10}")

_TASK_ACTIONS = frozenset(
    {
        "preview",
        "approve",
        "run",
        "retry",
        "cancel",
        "handoff",
        "result",
    }
)
_ACTIONS_WITH_EMPTY_BODY = frozenset(
    {"preview", "retry", "cancel", "handoff"}
)
_ACTIONS_WITH_PLAN = frozenset({"approve", "run"})

_JSON_CONTENT_TYPES = frozenset(
    {"application/json", "application/json; charset=utf-8"}
)
_DRIVE_ONCE_OPTIONS = frozenset(
    {
        "--port",
        "--workspace-id",
        "--task-id",
        "--attempt-id",
        "--input-sha256",
        "--plan-sha256",
        "--executor",
        "--timeout-ms",
        "--help",
    }
)


class _RequestError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _decimal_integer(value: str) -> int:
    if not isinstance(value, str) or re.fullmatch(r"[0-9]+", value) is None:
        raise ValueError("decimal integer required")
    return int(value)


def valid_token(token: Any) -> bool:
    """Check the injected bearer token's shape and minimum entropy."""

    if not isinstance(token, str):
        return False
    if _TOKEN_RE.fullmatch(token) is None:
        return False
    return len(set(token)) >= 8


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _message(code: str) -> dict:
    return {"error": code}


class WorkbenchHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        address: tuple[str, int],
        workbench: _workbench_state.Workbench,
        token: str,
        intake: _workbench_intake.WorkbenchIntake | None = None,
    ) -> None:
        if not valid_token(token):
            raise ValueError("invalid token")
        self.workbench = workbench
        self.token = token
        self.intake = intake
        super().__init__(address, WorkbenchRequestHandler)


class WorkbenchRequestHandler(BaseHTTPRequestHandler):
    server_version = "rla-workbench"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = SOCKET_TIMEOUT_SECONDS

    # Never emit request paths, bodies, headers, or tokens to a log.
    def log_message(self, format: str, *args: Any) -> None:
        return

    def log_error(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    # ------------------------------------------------------------------
    # Request gate and responses

    def _dispatch(self, method: str) -> None:
        try:
            if not self._host_allowed():
                return
            if self.headers.get_all("Origin"):
                self._error(403, "forbidden_origin")
                return
            if not self._authorized():
                return
            route = self._route(method)
            if route is None:
                self._error(404, "not_found")
                return
            if route[0] == "method_not_allowed":
                self._error(405, "method_not_allowed")
                return
            if method == "GET":
                self._get(route)
            elif method == "POST":
                self._post(route)
            else:
                self._error(405, "method_not_allowed")
        except _RequestError as exc:
            try:
                self._error(exc.status, exc.code)
            except OSError:
                pass
        except _workbench_state.WorkbenchError as exc:
            try:
                self._error(exc.status, exc.code)
            except OSError:
                pass
        except _workbench_intake.WorkbenchIntakeError as exc:
            try:
                self._error(exc.status, exc.code)
            except OSError:
                pass
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except OSError:
            try:
                self._error(500, "internal_error")
            except OSError:
                pass
        except Exception:
            try:
                self._error(500, "internal_error")
            except Exception:
                pass

    def _host_allowed(self) -> bool:
        hosts = self.headers.get_all("Host") or []
        expected = f"{HOST}:{self.server.server_address[1]}"
        if len(hosts) != 1 or hosts[0] != expected:
            self._error(403, "invalid_host")
            return False
        return True

    def _authorized(self) -> bool:
        values = self.headers.get_all("Authorization") or []
        if len(values) != 1:
            self._error(401, "unauthorized")
            return False
        scheme, separator, token = values[0].partition(" ")
        if separator != " " or scheme.lower() != "bearer" or not token:
            self._error(401, "unauthorized")
            return False
        try:
            allowed = hmac.compare_digest(
                token.encode("utf-8"), self.server.token.encode("ascii")
            )
        except (UnicodeError, TypeError):
            allowed = False
        if not allowed:
            self._error(401, "unauthorized")
            return False
        return True

    def _route(self, method: str) -> tuple | None:
        raw = self.path
        if (
            not isinstance(raw, str)
            or len(raw) > MAX_PATH_CHARS
            or not raw.startswith("/")
            or raw.startswith("//")
            or any(character in raw for character in "?#%\\")
            or "\x00" in raw
        ):
            return None
        segments = raw[1:].split("/")
        if any(segment == "" for segment in segments):
            return None
        if segments == ["v1", "snapshot"]:
            return self._allowed(method, "GET", "snapshot")
        if segments == ["v1", "refresh"]:
            return self._allowed(method, "POST", "refresh")
        if segments == ["v1", "intake"]:
            return self._allowed(method, "GET", "intake_root")
        if (
            len(segments) >= 4
            and segments[:2] == ["v1", "intake"]
            and _HEX32_RE.fullmatch(segments[2]) is not None
            and self.server.intake is not None
        ):
            intake_id = segments[2]
            resource = segments[3]
            if len(segments) == 4 and resource == "inputs":
                return self._allowed(
                    method, "GET", "intake_inputs", intake_id
                )
            if len(segments) == 4 and resource == "records":
                return self._allowed(
                    method, "GET", "intake_records", intake_id
                )
            if (
                len(segments) == 6
                and resource == "records"
                and segments[4] == "after"
                and _HEX32_RE.fullmatch(segments[5]) is not None
            ):
                return self._allowed(
                    method,
                    "GET",
                    "intake_records_after",
                    intake_id,
                    segments[5],
                )
            if (
                len(segments) == 5
                and resource == "records"
                and _HEX32_RE.fullmatch(segments[4]) is not None
            ):
                return self._allowed(
                    method,
                    "GET",
                    "intake_record",
                    intake_id,
                    segments[4],
                )
            if len(segments) == 4 and resource == "scan":
                return self._allowed(
                    method, "POST", "intake_scan", intake_id
                )
            if len(segments) == 4 and resource == "plans":
                if method == "GET":
                    return ("intake_plans", intake_id)
                if method == "POST":
                    return ("intake_plans_create", intake_id)
                return ("method_not_allowed",)
            if (
                len(segments) == 5
                and resource == "plans"
                and re.fullmatch(r"[0-9a-f]{64}", segments[4]) is not None
            ):
                return self._allowed(
                    method,
                    "GET",
                    "intake_plan",
                    intake_id,
                    segments[4],
                )
            if (
                len(segments) == 6
                and resource == "plans"
                and re.fullmatch(r"[0-9a-f]{64}", segments[4]) is not None
                and segments[5] in {"approve", "apply", "reconcile"}
            ):
                return self._allowed(
                    method,
                    "POST",
                    "intake_" + segments[5],
                    intake_id,
                    segments[4],
                )
            if len(segments) == 5 and resource == "requests":
                request_key = segments[4]
                if re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", request_key):
                    return self._allowed(
                        method,
                        "GET",
                        "intake_request",
                        intake_id,
                        request_key,
                    )
        if segments == ["v1", "reading-events"]:
            return self._allowed(method, "POST", "reading")
        if segments == ["v1", "tasks"]:
            if method == "GET":
                return ("tasks",)
            if method == "POST":
                return ("create_task",)
            return ("method_not_allowed",)
        if len(segments) == 3 and segments[:2] == ["v1", "tasks"]:
            task_id = segments[2]
            if _HEX32_RE.fullmatch(task_id) is None:
                return None
            return self._allowed(method, "GET", "task", task_id)
        if len(segments) == 4 and segments[:2] == ["v1", "tasks"]:
            task_id = segments[2]
            action = segments[3]
            if (
                _HEX32_RE.fullmatch(task_id) is None
                or action not in _TASK_ACTIONS
            ):
                return None
            return self._allowed(
                method, "POST", "task_action", task_id, action
            )
        return None

    @staticmethod
    def _allowed(method: str, expected: str, name: str, *extra: str) -> tuple:
        if method == expected:
            return (name, *extra)
        return ("method_not_allowed",)

    def _error(self, status: int, code: str) -> None:
        self._send_json(status, _message(code))

    def _send_json(self, status: int, body: Any) -> None:
        payload = _json_bytes(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command == "HEAD":
            return
        self.wfile.write(payload)
        self.wfile.flush()

    # ------------------------------------------------------------------
    # GET routes

    def _get(self, route: tuple) -> None:
        if route[0].startswith("intake_"):
            intake = self.server.intake
            if intake is None:
                self._error(404, "not_found")
                return
            self._send_json(200, intake.get(route))
            return
        if route[0] == "snapshot":
            self._send_json(200, self.server.workbench.snapshot_response())
            return
        if route[0] == "tasks":
            self._send_json(
                200, {"tasks": self.server.workbench.list_tasks()}
            )
            return
        if route[0] == "task":
            self._send_json(200, self.server.workbench.get_task(route[1]))
            return
        self._error(405, "method_not_allowed")

    # ------------------------------------------------------------------
    # POST routes

    def _post(self, route: tuple) -> None:
        raw, body = self._read_json_body()
        key = self._idempotency_key()
        if route[0].startswith("intake_"):
            intake = self.server.intake
            if intake is None:
                self._error(404, "not_found")
                return
            result = intake.post(route, body, key, self.path, raw)
            self._send_json(200, result)
            return
        request_sha256 = _workbench_state.sha256_hex(
            b"POST\n"
            + route[0].encode("ascii")
            + b"\n"
            + self.path.encode("utf-8")
            + b"\n"
            + _workbench_state.sha256_hex(raw).encode("ascii")
        )
        workbench = self.server.workbench
        replay = workbench.idempotency_claim(
            key, "POST", self.path, request_sha256
        )
        if replay is not None:
            self._send_json(replay["status"], replay["body"])
            return

        try:
            result = self._execute_post(route, body, key)
        except Exception:
            # A request that changed durable state records its response in
            # the same transaction as the change. Replay that response even
            # when the error path lost it; otherwise release the key only
            # when no task instance was bound.
            replay = workbench.idempotency_lookup(key)
            if replay is not None:
                self._send_json(replay["status"], replay["body"])
                return
            workbench.idempotency_abort_unbound(key)
            raise
        workbench.idempotency_finish(key, 200, result)
        self._send_json(200, result)

    def _execute_post(self, route: tuple, body: dict, key: str) -> dict:
        name = route[0]
        workbench = self.server.workbench
        if name == "refresh":
            _require_fields(body, set())
            return workbench.refresh(request_key=key)
        if name == "reading":
            _require_fields(body, {"paper_id", "status"})
            paper_id = body.get("paper_id")
            status = body.get("status")
            if not isinstance(paper_id, str) or not isinstance(status, str):
                raise _RequestError(400, "invalid_request")
            return workbench.record_reading(
                paper_id, status, request_key=key
            )
        if name == "create_task":
            if not set(body).issubset({"kind", "paper_id", "executor"}):
                raise _RequestError(400, "invalid_request")
            kind = body.get("kind")
            paper_id = body.get("paper_id")
            executor = body.get("executor")
            if not isinstance(kind, str):
                raise _RequestError(400, "invalid_request")
            if paper_id is not None and not isinstance(paper_id, str):
                raise _RequestError(400, "invalid_request")
            if "executor" in body and not isinstance(executor, str):
                raise _RequestError(400, "invalid_request")
            return workbench.create_task(
                kind, paper_id, executor=executor, request_key=key
            )
        if name == "task_action":
            task_id = route[1]
            action = route[2]
            return self._execute_action(task_id, action, body, key)
        raise _RequestError(404, "not_found")

    def _execute_action(
        self, task_id: str, action: str, body: dict, key: str
    ) -> dict:
        workbench = self.server.workbench
        if action in _ACTIONS_WITH_EMPTY_BODY:
            _require_fields(body, set())
            if action == "preview":
                return workbench.preview(task_id, request_key=key)
            if action == "retry":
                return workbench.retry(task_id, request_key=key)
            if action == "cancel":
                return workbench.cancel(task_id, request_key=key)
            return workbench.handoff(task_id)
        if action in _ACTIONS_WITH_PLAN:
            _require_fields(body, {"plan_sha256"})
            plan_sha256 = body.get("plan_sha256")
            if not isinstance(plan_sha256, str):
                raise _RequestError(400, "invalid_request")
            if action == "approve":
                return workbench.approve(
                    task_id, plan_sha256, request_key=key
                )
            return workbench.run(
                task_id, plan_sha256, request_key=key
            )
        if action == "result":
            manual_fields = {
                "task_id", "attempt_id", "input_sha256", "artifact_sha256"
            }
            automatic_fields = {
                "workspace_id",
                "task_id",
                "attempt_id",
                "input_sha256",
                "plan_sha256",
                "mode",
            }
            if set(body) not in (
                manual_fields,
                automatic_fields | {"artifact_sha256"},
                automatic_fields | {"error"},
            ):
                raise _RequestError(400, "invalid_request")
            for value in body.values():
                if not isinstance(value, str):
                    raise _RequestError(400, "invalid_request")
            return workbench.result(task_id, body, request_key=key)
        raise _RequestError(404, "not_found")

    # ------------------------------------------------------------------
    # Strict request body handling

    def _read_json_body(self) -> tuple[bytes, dict]:
        if self.headers.get_all("Transfer-Encoding"):
            raise _RequestError(400, "invalid_request")
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or _CONTENT_LENGTH_RE.fullmatch(lengths[0]) is None:
            raise _RequestError(400, "invalid_request")
        length = int(lengths[0])
        if length <= 0:
            raise _RequestError(400, "invalid_json")
        if length > MAX_BODY_BYTES:
            raise _RequestError(413, "payload_too_large")

        chunks = []
        remaining = length
        while remaining:
            chunk = self.rfile.read(remaining)
            if not chunk:
                raise _RequestError(400, "invalid_json")
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        content_type = self.headers.get("Content-Type")
        if (
            content_type is None
            or content_type.strip().lower() not in _JSON_CONTENT_TYPES
        ):
            raise _RequestError(415, "unsupported_media_type")
        try:
            body = _workbench_state.parse_json_object(raw)
        except (UnicodeError, ValueError):
            raise _RequestError(400, "invalid_json") from None
        return raw, body

    def _idempotency_key(self) -> str:
        values = self.headers.get_all("Idempotency-Key") or []
        if len(values) != 1 or _IDEMPOTENCY_RE.fullmatch(values[0]) is None:
            raise _RequestError(400, "invalid_idempotency_key")
        return values[0]


def _require_fields(body: dict, expected: set[str]) -> None:
    if set(body) != expected:
        raise _RequestError(400, "invalid_request")


def create_server(
    workbench: _workbench_state.Workbench,
    token: str,
    port: int = 0,
    *,
    intake: _workbench_intake.WorkbenchIntake | None = None,
) -> WorkbenchHTTPServer:
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("invalid port")
    return WorkbenchHTTPServer((HOST, port), workbench, token, intake=intake)


def _build_parser() -> _FixedArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla workbench",
        description=(
            "Create a synthetic workbench workspace or serve its "
            "authenticated loopback API."
        ),
        epilog=(
            "The serve command requires a bearer token in "
            "RLA_WORKBENCH_TOKEN."
        ),
        allow_abbrev=False,
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    init_parser = subcommands.add_parser(
        "init-demo",
        help="create one isolated synthetic workspace",
        allow_abbrev=False,
    )
    init_parser.add_argument(
        "--workspace",
        required=True,
        help="new workspace root (absolute local drive path)",
    )
    serve_parser = subcommands.add_parser(
        "serve",
        help="serve the workspace API on 127.0.0.1",
        allow_abbrev=False,
    )
    serve_parser.add_argument(
        "--workspace",
        required=True,
        help="initialized workspace root (absolute local drive path)",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"loopback port (default: {DEFAULT_PORT}; 0 selects one)",
    )
    serve_parser.add_argument(
        "--intake-root",
        help="optional bound synthetic P2 intake workspace root",
    )
    drive_parser = subcommands.add_parser(
        "drive-once",
        help="run one already approved synthetic stdio paper audit",
        allow_abbrev=False,
    )
    drive_parser.add_argument(
        "--port", required=True, type=_decimal_integer,
        help="authenticated service port (1–65535)",
    )
    drive_parser.add_argument(
        "--workspace-id", required=True,
        help="32-character lower-case workspace UUID",
    )
    drive_parser.add_argument(
        "--task-id", required=True,
        help="32-character lower-case task UUID",
    )
    drive_parser.add_argument(
        "--attempt-id", required=True,
        help="32-character lower-case attempt UUID",
    )
    drive_parser.add_argument(
        "--input-sha256", required=True,
        help="64-character lower-case frozen input SHA-256",
    )
    drive_parser.add_argument(
        "--plan-sha256", required=True,
        help="64-character lower-case approved plan SHA-256",
    )
    drive_parser.add_argument(
        "--executor", required=True, choices=("synthetic-stdio-v1",),
        help="fixed installed worker",
    )
    drive_parser.add_argument(
        "--timeout-ms", type=_decimal_integer, default=10000,
        help="worker wall-clock limit in milliseconds (1000–30000; default 10000)",
    )
    return parser


def _print_startup_line(host: str, port: int, workspace_id: str) -> None:
    payload = _json_bytes(
        {"host": host, "port": port, "workspace_id": workspace_id}
    )
    _write_stdout(payload + b"\n")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["drive-once"]:
        seen: set[str] = set()
        for argument in arguments[1:]:
            option = argument.partition("=")[0]
            if option in _DRIVE_ONCE_OPTIONS:
                if option in seen:
                    _write_stderr("usage_error\n")
                    return 2
                seen.add(option)
    parser = _build_parser()
    try:
        parsed = parser.parse_args(arguments)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    command = parsed.command
    if command == "init-demo":
        try:
            workspace_id = _workbench_state.init_demo(
                Path(parsed.workspace)
            )
        except (OSError, ValueError):
            _write_stderr("workspace_error\n")
            return 1
        try:
            _write_stdout(_json_bytes({"workspace_id": workspace_id}) + b"\n")
        except (OSError, ValueError):
            _write_stderr("output_error\n")
            return 4
        return 0

    if command == "drive-once":
        if (
            not 1 <= parsed.port <= 65535
            or not 1000 <= parsed.timeout_ms <= 30000
            or re.fullmatch(r"[0-9a-f]{32}", parsed.workspace_id) is None
            or re.fullmatch(r"[0-9a-f]{32}", parsed.task_id) is None
            or re.fullmatch(r"[0-9a-f]{32}", parsed.attempt_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", parsed.input_sha256) is None
            or re.fullmatch(r"[0-9a-f]{64}", parsed.plan_sha256) is None
            or parsed.executor != "synthetic-stdio-v1"
        ):
            _write_stderr("usage_error\n")
            return 2
        token = os.environ.get(TOKEN_ENV)
        if not valid_token(token):
            _write_stderr("token_error\n")
            return 2
        from . import _workbench_bridge

        try:
            receipt = _workbench_bridge.drive_once(
                port=parsed.port,
                workspace_id=parsed.workspace_id,
                task_id=parsed.task_id,
                attempt_id=parsed.attempt_id,
                input_sha256=parsed.input_sha256,
                plan_sha256=parsed.plan_sha256,
                executor=parsed.executor,
                token=token,
                timeout_ms=parsed.timeout_ms,
            )
        except _workbench_bridge.BridgeError as exc:
            if exc.code == "usage_error":
                _write_stderr("usage_error\n")
                return 2
            _write_stderr(exc.code + "\n")
            return 1
        try:
            if (
                receipt.get("status") != "succeeded"
                or receipt.get("workspace_id") != parsed.workspace_id
                or receipt.get("task_id") != parsed.task_id
                or receipt.get("attempt_id") != parsed.attempt_id
                or receipt.get("input_sha256") != parsed.input_sha256
                or receipt.get("plan_sha256") != parsed.plan_sha256
            ):
                _write_stderr("invalid_response\n")
                return 1
            _write_stdout(_workbench_bridge.canonical_json_bytes(receipt) + b"\n")
        except (OSError, ValueError):
            _write_stderr("output_error\n")
            return 4
        return 0

    if command != "serve":
        _write_stderr("usage_error\n")
        return 2
    port = parsed.port
    if type(port) is not int or not 0 <= port <= 65535:
        _write_stderr("usage_error\n")
        return 2
    token = os.environ.get(TOKEN_ENV)
    if not valid_token(token):
        _write_stderr("token_error\n")
        return 2
    if parsed.intake_root is not None:
        try:
            _workbench_intake.validate_workbench_roots(
                Path(parsed.workspace), Path(parsed.intake_root)
            )
        except (OSError, ValueError):
            _write_stderr("server_error\n")
            return 1
    try:
        workbench = _workbench_state.open_workspace(Path(parsed.workspace))
    except (OSError, ValueError):
        _write_stderr("workspace_error\n")
        return 1
    try:
        intake = None
        if parsed.intake_root is not None:
            try:
                intake = _workbench_intake.WorkbenchIntake(
                    workbench.root,
                    Path(parsed.intake_root),
                    workbench.workspace_id,
                )
            except (OSError, ValueError):
                _write_stderr("server_error\n")
                return 1
        try:
            workbench.refresh()
        except Exception:
            pass
        try:
            server = create_server(
                workbench, token, port, intake=intake
            )
        except (OSError, ValueError):
            _write_stderr("server_error\n")
            return 1
        try:
            bound_port = int(server.server_address[1])
            try:
                _print_startup_line(HOST, bound_port, workbench.workspace_id)
            except (OSError, ValueError):
                _write_stderr("output_error\n")
                return 4
            try:
                server.serve_forever(poll_interval=0.2)
            except KeyboardInterrupt:
                pass
        finally:
            server.server_close()
    finally:
        workbench.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
