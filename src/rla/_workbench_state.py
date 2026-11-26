"""Durable state for the isolated local workbench.

The workbench owns one SQLite database under ``<workspace>/state``. It stores
the last catalog snapshot, explicit reading confirmations, task inputs, task
events, approvals, execution intents, expiring version leases, and replay
records for idempotent requests. Generated publication itself is delegated to
:mod:`rla._workbench_publish`; this module never edits the hand-written tree.

State transitions are serialized with SQLite transactions. A publication run
persists its intent before the publisher is called, holds a bounded lease
bound to the approved source version, and switches the active batch only
after the publisher's independent inspection and the generated files have
been re-read and hashed. A process restart reconciles tasks that were running
when their lease expired. Nothing here contacts a network service, starts an
agent process, or reads user data outside the selected synthetic workspace.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ._workbench_worker import build_paper_audit_artifact

SCHEMA_VERSION = "1"
DB_FILE_NAME = "workbench.sqlite3"

# Tables and columns present in every v1 database. The idempotency columns
# owner, task_id, and attempt_id may be absent in older v1 files and are
# padded during startup.
_V1_REQUIRED_SCHEMA = {
    "meta": frozenset({"key", "value"}),
    "reading": frozenset({"paper_id", "status", "updated_at"}),
    "tasks": frozenset(
        {
            "id",
            "kind",
            "paper_id",
            "status",
            "attempt_id",
            "input_sha256",
            "input_json",
            "plan_sha256",
            "plan_json",
            "approval_json",
            "events_json",
            "effects_json",
            "handoff_json",
            "error",
            "created_at",
            "updated_at",
        }
    ),
    "intents": frozenset(
        {
            "task_id",
            "attempt_id",
            "plan_sha256",
            "source_version",
            "payload_json",
            "state",
            "created_at",
            "updated_at",
        }
    ),
    "leases": frozenset(
        {
            "name",
            "owner",
            "attempt_id",
            "source_version",
            "acquired_at",
            "expires_at",
        }
    ),
    "idempotency": frozenset(
        {
            "key",
            "method",
            "path",
            "request_sha256",
            "status_code",
            "response_json",
            "created_at",
        }
    ),
}
PUBLISH_LEASE = "publish"
DEFAULT_LEASE_TTL_SECONDS = 300.0
MAX_GENERATED_BYTES = 8 * 1024 * 1024
MAX_AUDIT_BYTES = 1024 * 1024
AUDIT_FILE_NAME = "paper-audit.json"
PAPER_AUDIT_KIND = "rla-paper-audit-v1"
PAPER_AUDIT_ENVELOPE_KIND = "rla-paper-audit-envelope-v1"
AUTO_AUDIT_EXECUTOR = "synthetic-stdio-v1"
AUTO_AUDIT_RESULT_POLICY = "create-exclusive-v1"
AUTO_FAILURE_CODES = frozenset(
    {
        "worker_start_failed",
        "worker_timeout",
        "worker_output_limit",
        "worker_failed",
        "worker_protocol",
        "worker_binding_mismatch",
        "worker_digest_mismatch",
    }
)

TASK_KINDS = ("publish", "paper_audit")
READING_STATUSES = ("read", "deep_read")
TASK_STATUSES = frozenset(
    {
        "awaiting_approval",
        "approved",
        "running",
        "waiting_for_acp",
        "needs_review",
        "succeeded",
        "partial",
        "failed",
        "cancelled",
    }
)
ATTACHMENT_STATUSES = frozenset(
    {"available", "missing", "not_expected", "unavailable"}
)
MISSING_ATTACHMENT_STATUSES = ("missing", "unavailable")

_HEX32_RE = re.compile(r"[0-9a-f]{32}")
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_SAFE_ID_RE = re.compile(r"[^\x00-\x1f]{1,128}")
_EFFECT_PATH_MAX = 512


class WorkbenchError(Exception):
    """A fixed diagnostic for the HTTP layer.

    ``code`` is a stable identifier. The exception never carries request
    content, file bytes, or exception text.
    """

    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class RecoveryReadinessError(Exception):
    """A fixed outcome for the standalone read-only recovery probe."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _catalog():
    from . import _workbench_catalog

    return _workbench_catalog


def _publisher():
    from . import _workbench_publish

    return _workbench_publish


def canonical_json_bytes(value: Any) -> bytes:
    """Encode one JSON value deterministically for hashing."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _is_hex32(value: Any) -> bool:
    return isinstance(value, str) and _HEX32_RE.fullmatch(value) is not None


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _isoformat(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _reject_constant(_value: str) -> None:
    raise ValueError("non-finite number")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def parse_json_object(raw: bytes) -> dict:
    """Decode one strict UTF-8 JSON object without duplicate keys."""

    text = raw.decode("utf-8")
    value = json.loads(
        text,
        object_pairs_hook=_object_without_duplicates,
        parse_constant=_reject_constant,
    )
    if not isinstance(value, dict):
        raise ValueError("object required")
    return value


def _json_or_none(text: str | None) -> Any:
    if text is None:
        return None
    return json.loads(text)


def _safe_relative_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > _EFFECT_PATH_MAX:
        return False
    if value.startswith("/") or "\\" in value or "\x00" in value:
        return False
    if any(ord(character) < 32 for character in value):
        return False
    parts = value.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _checked_effect_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if _safe_relative_path(item)]


def _checked_paper(snapshot: dict, paper_id: str) -> dict | None:
    for paper in snapshot.get("papers", []):
        if isinstance(paper, dict) and paper.get("id") == paper_id:
            return paper
    return None


def _checked_snapshot(value: Any) -> dict:
    """Reject a catalog result that cannot drive the fixed API contract."""

    if not isinstance(value, dict):
        raise ValueError("snapshot object required")
    if not _is_sha256(value.get("version")):
        raise ValueError("snapshot version required")
    if not isinstance(value.get("source"), dict):
        raise ValueError("snapshot source required")
    counts = value.get("counts")
    if not isinstance(counts, dict):
        raise ValueError("snapshot counts required")
    categories = value.get("categories")
    if not isinstance(categories, list):
        raise ValueError("snapshot categories required")
    for category in categories:
        if not isinstance(category, dict):
            raise ValueError("invalid category")
        if not isinstance(category.get("name"), str):
            raise ValueError("invalid category name")
        if not isinstance(category.get("paper_ids"), list):
            raise ValueError("invalid category papers")
    papers = value.get("papers")
    if not isinstance(papers, list):
        raise ValueError("snapshot papers required")
    seen: set[str] = set()
    for paper in papers:
        if not isinstance(paper, dict):
            raise ValueError("invalid paper")
        identifier = paper.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise ValueError("invalid paper id")
        seen.add(identifier)
        for field in ("title", "authors", "year", "doi", "citation_key", "type"):
            if paper.get(field) is not None and not isinstance(
                paper.get(field), str
            ):
                raise ValueError("invalid paper field")
        if not isinstance(paper.get("categories"), list):
            raise ValueError("invalid paper categories")
        if not isinstance(paper.get("attachments"), list):
            raise ValueError("invalid paper attachments")
        for attachment in paper["attachments"]:
            if not isinstance(attachment, dict):
                raise ValueError("invalid attachment")
            if not isinstance(attachment.get("role"), str):
                raise ValueError("invalid attachment role")
            if attachment.get("status") not in ATTACHMENT_STATUSES:
                raise ValueError("invalid attachment status")
        note = paper.get("note")
        if note is not None and not isinstance(note, dict):
            raise ValueError("invalid paper note")
        if not isinstance(paper.get("provenance"), dict):
            raise ValueError("invalid paper provenance")
        if not isinstance(paper.get("partial"), bool):
            raise ValueError("invalid paper partial flag")
    return value


def _checked_plan(
    plan: Any, batch_id: str, snapshot_version: str
) -> dict:
    """Validate the fields the state machine depends on."""

    if not isinstance(plan, dict):
        raise ValueError("plan object required")
    if plan.get("batch_id") != batch_id:
        raise ValueError("plan batch mismatch")
    if plan.get("source_version") != snapshot_version:
        raise ValueError("plan source mismatch")
    if "previous_batch" not in plan:
        raise ValueError("plan previous batch missing")
    if not isinstance(plan.get("changes"), list):
        raise ValueError("plan changes missing")
    if not isinstance(plan.get("conflicts"), list):
        raise ValueError("plan conflicts missing")
    if not isinstance(plan.get("recovery"), dict):
        raise ValueError("plan recovery missing")
    for change in plan["changes"]:
        if not isinstance(change, dict):
            raise ValueError("invalid change")
        path = change.get("path")
        if not _valid_batch_path(path, batch_id):
            raise ValueError("invalid change path")
        after = change.get("after_sha256")
        if after is not None and not _is_sha256(after):
            raise ValueError("invalid after digest")
        before_path = change.get("before_path")
        if before_path is not None and not _valid_batch_path(
            before_path, None
        ):
            raise ValueError("invalid before path")
        before = change.get("before_sha256")
        if before is not None and not _is_sha256(before):
            raise ValueError("invalid before digest")
    return plan


def _valid_batch_path(value: Any, batch_id: str | None) -> bool:
    if not _safe_relative_path(value):
        return False
    parts = value.split("/")
    if len(parts) < 3 or parts[0] != "Generated":
        return False
    if batch_id is not None and parts[1] != batch_id:
        return False
    if not _is_hex32(parts[1]):
        return False
    return all(_safe_component(part) for part in parts[2:])


def _safe_component(component: str) -> bool:
    if component in {"", ".", ".."} or component.endswith((" ", ".")):
        return False
    if any(character in '<>:"|?*' for character in component):
        return False
    if any(ord(character) < 32 for character in component):
        return False
    basename = component.split(".", 1)[0].rstrip(" ").upper()
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CLOCK$",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
    return basename not in reserved


@contextlib.contextmanager
def _write_transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


class Workbench:
    """One opened synthetic workbench workspace."""

    def __init__(
        self,
        root: Path,
        workspace_id: str,
        *,
        clock: Callable[[], datetime] | None = None,
        lease_ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
    ) -> None:
        self.root = Path(root)
        self.workspace_id = workspace_id
        self._clock = clock or _now_utc
        self._lease_ttl = float(lease_ttl_seconds)
        self.state_dir = self.root / "state"
        self.db_path = self.state_dir / DB_FILE_NAME
        self.run_id = uuid.uuid4().hex
        self._prepared = False

    # ------------------------------------------------------------------
    # Opening and schema

    def create(self) -> None:
        """Create the state database for a newly initialized workspace.

        Only the ``init-demo`` path calls this. The catalog layer created the
        workspace root exclusively, so an existing database is rejected
        instead of reused.
        """

        catalog = _catalog()
        state_dir = catalog.validate_dir(self.state_dir)
        self.state_dir = Path(state_dir)
        self.db_path = self.state_dir / DB_FILE_NAME
        self._create_database_file()

        connection = self._connect()
        try:
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = FULL")
                self._create_schema(connection)
                with _write_transaction(connection):
                    stored = self._get_meta(connection, "workspace_id")
                    if stored not in {None, self.workspace_id}:
                        raise ValueError("workspace mismatch")
                    self._set_meta(
                        connection, "workspace_id", self.workspace_id
                    )
                    self._set_meta(
                        connection, "schema_version", SCHEMA_VERSION
                    )
            except sqlite3.Error as exc:
                raise ValueError("state database unavailable") from exc
        finally:
            connection.close()
        self._prepared = True

    def prepare(self) -> None:
        """Validate an existing state database and open it for service writes.

        A read-only connection checks the stored workspace identity and schema
        version before SQLite enables WAL or this process executes any schema
        or data write. The read-write reopen refuses to create a missing
        database file and repeats the check before the first startup write.
        """

        catalog = _catalog()
        state_dir = catalog.validate_dir(self.state_dir)
        self.state_dir = Path(state_dir)
        self.db_path = self.state_dir / DB_FILE_NAME

        connection = self._connect("ro")
        try:
            self._verify_existing_state(connection)
        finally:
            connection.close()

        connection = self._connect()
        try:
            self._verify_existing_state(connection)
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = FULL")
                self._ensure_compatible_columns(connection)
            except sqlite3.Error as exc:
                raise ValueError("state database unavailable") from exc
        finally:
            connection.close()
        self._prepared = True

    def _create_database_file(self) -> None:
        path = self.db_path
        if os.path.lexists(path):
            raise ValueError("state database already exists")
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        flags |= getattr(os, "O_BINARY", 0)
        try:
            descriptor = os.open(path, flags, 0o600)
        except OSError as exc:
            raise ValueError("state database unavailable") from exc
        os.close(descriptor)

    def _verify_existing_state(self, connection: sqlite3.Connection) -> None:
        try:
            _inspect_existing_state(connection, self.workspace_id)
        except sqlite3.Error as exc:
            raise ValueError("state database unavailable") from exc

    def _validate_state_files(self) -> None:
        """Reject sidecar aliases before SQLite opens the database.

        SQLite may create ``-wal``, ``-shm``, or ``-journal`` files next to
        the main database. Existing ordinary files of that shape are allowed
        as recovery inputs; links, reparse points, and multiply-linked files
        are rejected. This repeats before every connection because the state
        directory is the unit of trust.
        """

        for suffix in ("", "-wal", "-shm", "-journal"):
            path = self.db_path.with_name(self.db_path.name + suffix)
            info: os.stat_result | None = None
            for attempt in range(5):
                try:
                    info = os.lstat(path)
                except FileNotFoundError:
                    # A missing main file is allowed before its exclusive
                    # creation; SQLite sidecars may disappear on last close.
                    break
                except OSError as exc:
                    retryable_sidecar_race = (
                        suffix != ""
                        and os.name == "nt"
                        and isinstance(exc, PermissionError)
                        and getattr(exc, "winerror", None) in {5, 32}
                    )
                    if not retryable_sidecar_race or attempt == 4:
                        raise ValueError("state file unavailable") from exc
                    time.sleep(0.01)
                else:
                    if (
                        suffix != ""
                        and os.name == "nt"
                        and info.st_nlink == 0
                        and attempt < 4
                    ):
                        # SQLite can expose an unlinked -shm file during its
                        # Windows delete-pending window. Check its type and
                        # reparse status, then re-stat within the same bound.
                        self._validate_state_file_info(
                            info, allow_unlinked_sidecar=True
                        )
                        info = None
                        time.sleep(0.01)
                        continue
                    break
            if info is None:
                continue
            self._validate_state_file_info(info)

    @staticmethod
    def _validate_state_file(path: Path) -> None:
        try:
            info = os.lstat(path)
        except OSError as exc:
            raise ValueError("state file unavailable") from exc
        Workbench._validate_state_file_info(info)

    @staticmethod
    def _validate_state_file_info(
        info: os.stat_result, *, allow_unlinked_sidecar: bool = False
    ) -> None:
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("unsafe state file")
        if getattr(info, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
        ):
            raise ValueError("unsafe state file")
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("unsafe state file")
        if info.st_nlink != 1 and not (
            allow_unlinked_sidecar and info.st_nlink == 0
        ):
            raise ValueError("unsafe state file")

    def _connect(self, mode: str = "rw") -> sqlite3.Connection:
        self._validate_state_files()
        try:
            uri = self.db_path.as_uri() + "?mode=" + mode
            connection = sqlite3.connect(
                uri,
                uri=True,
                timeout=10.0,
                isolation_level=None,
            )
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise ValueError("state database unavailable") from exc
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @staticmethod
    def _create_schema(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS reading (
                paper_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                paper_id TEXT,
                status TEXT NOT NULL,
                attempt_id TEXT NOT NULL,
                input_sha256 TEXT,
                input_json TEXT,
                plan_sha256 TEXT,
                plan_json TEXT,
                approval_json TEXT,
                events_json TEXT NOT NULL,
                effects_json TEXT NOT NULL,
                handoff_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS intents (
                task_id TEXT PRIMARY KEY,
                attempt_id TEXT NOT NULL,
                plan_sha256 TEXT NOT NULL,
                source_version TEXT,
                payload_json TEXT NOT NULL,
                state TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS leases (
                name TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                attempt_id TEXT NOT NULL,
                source_version TEXT,
                acquired_at REAL NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS idempotency (
                key TEXT PRIMARY KEY,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                request_sha256 TEXT NOT NULL,
                status_code INTEGER,
                response_json TEXT,
                owner TEXT,
                task_id TEXT,
                attempt_id TEXT,
                created_at TEXT NOT NULL
            );
            """
        )

    @staticmethod
    def _ensure_compatible_columns(connection: sqlite3.Connection) -> None:
        with _write_transaction(connection):
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(idempotency)"
                )
            }
            for name in ("owner", "task_id", "attempt_id"):
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE idempotency ADD COLUMN {name} TEXT"
                    )

    def close(self) -> None:
        self._prepared = False

    # ------------------------------------------------------------------
    # Small durable-state helpers

    @staticmethod
    def _get_meta(connection: sqlite3.Connection, key: str) -> Any:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return None if row is None else row["value"]

    @staticmethod
    def _set_meta(
        connection: sqlite3.Connection, key: str, value: Any
    ) -> None:
        connection.execute(
            """
            INSERT INTO meta(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime):
            raise ValueError("clock must return datetime")
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _snapshot(self, connection: sqlite3.Connection) -> dict | None:
        raw = self._get_meta(connection, "snapshot")
        if raw is None:
            return None
        value = json.loads(raw)
        return value if isinstance(value, dict) else None

    def _active_plan(self, connection: sqlite3.Connection) -> dict | None:
        raw = self._get_meta(connection, "active_plan")
        if raw is None:
            return None
        value = json.loads(raw)
        return value if isinstance(value, dict) else None

    def _active_batch(self, connection: sqlite3.Connection) -> str | None:
        value = self._get_meta(connection, "active_batch")
        return value if isinstance(value, str) else None

    # ------------------------------------------------------------------
    # Snapshot and reading

    def refresh(self, *, request_key: str | None = None) -> dict:
        attempted = _isoformat(self._now())
        try:
            snapshot = _checked_snapshot(
                _catalog().read_catalog(self.root, self.workspace_id)
            )
        except (OSError, TypeError, ValueError):
            connection = self._connect()
            try:
                with _write_transaction(connection):
                    existing = self._snapshot(connection)
                    self._set_meta(
                        connection,
                        "source_status",
                        "stale" if existing is not None else "unavailable",
                    )
                    self._set_meta(connection, "attempted_at", attempted)
                    self._set_meta(connection, "error", "source_unavailable")
                    body = self._snapshot_response(connection)
                    self._complete_request(
                        connection, request_key, None, None, 200, body, attempted
                    )
            finally:
                connection.close()
            return body

        encoded = canonical_json_bytes(snapshot).decode("utf-8")
        version = snapshot["version"]
        connection = self._connect()
        try:
            with _write_transaction(connection):
                self._set_meta(connection, "snapshot", encoded)
                self._set_meta(connection, "snapshot_version", version)
                self._set_meta(connection, "source_status", "fresh")
                self._set_meta(connection, "refreshed_at", attempted)
                self._set_meta(connection, "attempted_at", attempted)
                self._set_meta(connection, "error", None)
                body = self._snapshot_response(connection)
                self._complete_request(
                    connection, request_key, None, None, 200, body, attempted
                )
        finally:
            connection.close()
        return body

    def snapshot_response(self) -> dict:
        connection = self._connect()
        try:
            return self._snapshot_response(connection)
        finally:
            connection.close()

    def _snapshot_response(self, connection: sqlite3.Connection) -> dict:
        snapshot = self._snapshot(connection)
        status = self._get_meta(connection, "source_status")
        if status not in {"fresh", "stale", "unavailable"}:
            status = "fresh" if snapshot is not None else "unavailable"
        reading = self._reading_map_from(connection)
        active_batch = self._active_batch(connection)
        active_plan = self._active_plan(connection)
        refreshed_at = self._get_meta(connection, "refreshed_at")
        attempted_at = self._get_meta(connection, "attempted_at")
        error = self._get_meta(connection, "error")
        return {
            "workspace_id": self.workspace_id,
            "source_status": status,
            "refreshed_at": refreshed_at,
            "attempted_at": attempted_at,
            "error": error,
            "snapshot": snapshot,
            "reading": reading,
            "active_batch": active_batch,
            "conflicts": self._drift(active_plan),
        }

    def _drift(self, active_plan: dict | None) -> list[dict]:
        if active_plan is None:
            return []
        try:
            conflicts = _publisher().inspect_drift(self.root, active_plan)
        except Exception:
            return []
        if not isinstance(conflicts, list):
            return []
        return [item for item in conflicts if isinstance(item, dict)]

    def record_reading(
        self,
        paper_id: str,
        status: str,
        *,
        request_key: str | None = None,
    ) -> dict:
        if (
            not isinstance(paper_id, str)
            or _SAFE_ID_RE.fullmatch(paper_id) is None
        ):
            raise WorkbenchError("invalid_request", 400)
        if status not in READING_STATUSES:
            raise WorkbenchError("invalid_request", 400)

        connection = self._connect()
        try:
            snapshot = self._snapshot(connection)
            if snapshot is None:
                raise WorkbenchError("no_snapshot", 409)
            if _checked_paper(snapshot, paper_id) is None:
                raise WorkbenchError("unknown_paper", 400)
            now = _isoformat(self._now())
            with _write_transaction(connection):
                connection.execute(
                    """
                    INSERT INTO reading(paper_id, status, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(paper_id) DO UPDATE SET
                        status = excluded.status,
                        updated_at = excluded.updated_at
                    """,
                    (paper_id, status, now),
                )
                body = {
                    "paper_id": paper_id,
                    "status": status,
                    "reading": self._reading_map_from(connection),
                }
                self._complete_request(
                    connection, request_key, None, None, 200, body, now
                )
        finally:
            connection.close()
        return body

    @staticmethod
    def _reading_map_from(connection: sqlite3.Connection) -> dict:
        return {
            row["paper_id"]: row["status"]
            for row in connection.execute(
                "SELECT paper_id, status FROM reading ORDER BY paper_id"
            )
        }

    # ------------------------------------------------------------------
    # Task presentation

    @staticmethod
    def _task_json(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "paper_id": row["paper_id"],
            "status": row["status"],
            "attempt_id": row["attempt_id"],
            "input_sha256": row["input_sha256"],
            "plan_sha256": row["plan_sha256"],
            "plan": _json_or_none(row["plan_json"]),
            "approval": _json_or_none(row["approval_json"]),
            "events": _json_or_none(row["events_json"]) or [],
            "effects": _json_or_none(row["effects_json"]) or [],
            "handoff": _json_or_none(row["handoff_json"]),
            "error": row["error"],
        }

    def _task_row(
        self, connection: sqlite3.Connection, task_id: str
    ) -> sqlite3.Row:
        if not _is_hex32(task_id):
            raise WorkbenchError("not_found", 404)
        row = connection.execute(
            "SELECT * FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise WorkbenchError("not_found", 404)
        return row

    def list_tasks(self) -> list[dict]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM tasks ORDER BY created_at, rowid"
            ).fetchall()
            return [self._task_json(row) for row in rows]
        finally:
            connection.close()

    def get_task(self, task_id: str) -> dict:
        connection = self._connect()
        try:
            return self._task_json(self._task_row(connection, task_id))
        finally:
            connection.close()

    # ------------------------------------------------------------------
    # Task creation and previews

    def create_task(
        self,
        kind: str,
        paper_id: str | None = None,
        *,
        executor: str | None = None,
        request_key: str | None = None,
    ) -> dict:
        if kind not in TASK_KINDS:
            raise WorkbenchError("invalid_request", 400)
        if executor is not None and (
            kind != "paper_audit" or executor != AUTO_AUDIT_EXECUTOR
        ):
            raise WorkbenchError("invalid_request", 400)
        if kind == "publish" and paper_id is not None:
            raise WorkbenchError("invalid_request", 400)
        if kind == "paper_audit" and (
            not isinstance(paper_id, str)
            or _SAFE_ID_RE.fullmatch(paper_id) is None
        ):
            raise WorkbenchError("invalid_request", 400)

        snapshot = self._current_snapshot()
        if snapshot is None:
            raise WorkbenchError("no_snapshot", 409)

        task_id = uuid.uuid4().hex
        attempt_id = uuid.uuid4().hex
        now = _isoformat(self._now())

        if kind == "publish":
            plan = self._publish_plan(snapshot)
            input_sha256 = snapshot["version"]
            input_json = None
            error = "conflicts" if plan["conflicts"] else None
            status = "needs_review" if plan["conflicts"] else "awaiting_approval"
        else:
            if _checked_paper(snapshot, paper_id) is None:
                raise WorkbenchError("unknown_paper", 400)
            input_json, input_sha256, plan = self._audit_plan(
                task_id, attempt_id, snapshot, paper_id, executor=executor
            )
            error = None
            status = "awaiting_approval"

        plan_sha256 = sha256_hex(canonical_json_bytes(plan))
        events = [
            {
                "type": "created",
                "at": now,
                "attempt_id": attempt_id,
                "plan_sha256": plan_sha256,
            }
        ]
        if kind == "publish":
            events.append(
                {
                    "type": "previewed",
                    "at": now,
                    "attempt_id": attempt_id,
                    "plan_sha256": plan_sha256,
                }
            )

        connection = self._connect()
        try:
            with _write_transaction(connection):
                connection.execute(
                    """
                    INSERT INTO tasks(
                        id, kind, paper_id, status, attempt_id,
                        input_sha256, input_json, plan_sha256, plan_json,
                        approval_json, events_json, effects_json,
                        handoff_json, error, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL,
                              ?, ?, ?)
                    """,
                    (
                        task_id,
                        kind,
                        paper_id,
                        status,
                        attempt_id,
                        input_sha256,
                        None
                        if input_json is None
                        else canonical_json_bytes(input_json).decode("utf-8"),
                        plan_sha256,
                        canonical_json_bytes(plan).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        "[]",
                        error,
                        now,
                        now,
                    ),
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def preview(
        self, task_id: str, *, request_key: str | None = None
    ) -> dict:
        connection = self._connect()
        try:
            row = self._task_row(connection, task_id)
            status = row["status"]
            kind = row["kind"]
            attempt_id = row["attempt_id"]
            if status not in {
                "awaiting_approval",
                "approved",
                "needs_review",
            }:
                raise WorkbenchError("invalid_state", 409)
            snapshot = self._snapshot(connection)
            if snapshot is None:
                raise WorkbenchError("no_snapshot", 409)
            input_json = _json_or_none(row["input_json"])
            current_plan = _json_or_none(row["plan_json"])
            executor = (
                current_plan.get("executor")
                if isinstance(current_plan, dict)
                else None
            )
            if executor is not None and executor != AUTO_AUDIT_EXECUTOR:
                raise WorkbenchError("invalid_state", 409)
        finally:
            connection.close()

        now = _isoformat(self._now())
        if kind == "publish":
            plan = self._publish_plan(snapshot)
            input_sha256 = snapshot["version"]
            input_json = None
            error = "conflicts" if plan["conflicts"] else None
            status = "needs_review" if plan["conflicts"] else "awaiting_approval"
        else:
            paper_id = row["paper_id"]
            if _checked_paper(snapshot, paper_id) is None:
                raise WorkbenchError("unknown_paper", 400)
            input_json, input_sha256, plan = self._audit_plan(
                task_id, attempt_id, snapshot, paper_id, executor=executor
            )
            error = None
            status = "awaiting_approval"
        plan_sha256 = sha256_hex(canonical_json_bytes(plan))

        connection = self._connect()
        try:
            with _write_transaction(connection):
                current = self._task_row(connection, task_id)
                if current["status"] not in {
                    "awaiting_approval",
                    "approved",
                    "needs_review",
                }:
                    raise WorkbenchError("invalid_state", 409)
                events = _json_or_none(current["events_json"]) or []
                events.append(
                    {
                        "type": "previewed",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": plan_sha256,
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = ?, input_sha256 = ?,
                        input_json = ?, plan_sha256 = ?, plan_json = ?,
                        approval_json = NULL, events_json = ?,
                        effects_json = '[]', handoff_json = NULL,
                        error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        status,
                        input_sha256,
                        None
                        if input_json is None
                        else canonical_json_bytes(input_json).decode("utf-8"),
                        plan_sha256,
                        canonical_json_bytes(plan).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        error,
                        now,
                        task_id,
                    ),
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def _current_snapshot(self) -> dict | None:
        connection = self._connect()
        try:
            return self._snapshot(connection)
        finally:
            connection.close()

    def _actual_snapshot(self) -> dict | None:
        """Read the source observations instead of trusting the cache.

        Approval, publication, and restart reconciliation must compare the
        frozen plan with the files currently on disk. A refresh updates the
        cached snapshot, but a user can edit the CSL file, a note, or an
        attachment without refreshing; activating a batch in that case would
        advertise stale content. A missing or unreadable source is reported
        as no match.
        """

        try:
            return _checked_snapshot(
                _catalog().read_catalog(self.root, self.workspace_id)
            )
        except (OSError, TypeError, ValueError):
            return None

    def _publish_plan(self, snapshot: dict) -> dict:
        batch_id = uuid.uuid4().hex
        connection = self._connect()
        try:
            active_plan = self._active_plan(connection)
        finally:
            connection.close()
        try:
            plan = _publisher().build_plan(
                self.root, snapshot, active_plan, batch_id
            )
            return _checked_plan(plan, batch_id, snapshot["version"])
        except WorkbenchError:
            raise
        except (OSError, TypeError, ValueError):
            raise WorkbenchError("plan_failed", 409) from None
        except Exception:
            raise WorkbenchError("plan_failed", 409) from None

    def _audit_plan(
        self,
        task_id: str,
        attempt_id: str,
        snapshot: dict,
        paper_id: str,
        *,
        executor: str | None = None,
    ) -> tuple[dict, str, dict]:
        artifact_path = f"results/{task_id}/{attempt_id}/{AUDIT_FILE_NAME}"
        envelope = self._paper_envelope(
            task_id, attempt_id, snapshot, paper_id, artifact_path
        )
        input_sha256 = sha256_hex(canonical_json_bytes(envelope))
        plan = {
            "kind": "paper_audit",
            "task_id": task_id,
            "attempt_id": attempt_id,
            "paper_id": paper_id,
            "snapshot_version": snapshot["version"],
            "input_sha256": input_sha256,
            "artifact_path": artifact_path,
            "artifact_kind": PAPER_AUDIT_KIND,
        }
        if executor is not None:
            artifact = build_paper_audit_artifact(
                snapshot, paper_id, self.workspace_id
            )
            plan.update(
                {
                    "executor": executor,
                    "result_policy": AUTO_AUDIT_RESULT_POLICY,
                    "artifact_sha256": sha256_hex(
                        canonical_json_bytes(artifact)
                    ),
                }
            )
        return envelope, input_sha256, plan

    def _automatic_audit_artifact(
        self, row: sqlite3.Row, plan: Any, envelope: Any
    ) -> tuple[dict, bytes]:
        expected_fields = {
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
        if (
            row["kind"] != "paper_audit"
            or not isinstance(plan, dict)
            or set(plan) != expected_fields
            or plan.get("executor") != AUTO_AUDIT_EXECUTOR
            or plan.get("result_policy") != AUTO_AUDIT_RESULT_POLICY
            or plan.get("kind") != "paper_audit"
            or plan.get("artifact_kind") != PAPER_AUDIT_KIND
            or plan.get("task_id") != row["id"]
            or plan.get("attempt_id") != row["attempt_id"]
            or plan.get("input_sha256") != row["input_sha256"]
            or plan.get("artifact_path")
            != f"results/{row['id']}/{row['attempt_id']}/{AUDIT_FILE_NAME}"
            or not _is_sha256(plan.get("artifact_sha256"))
            or sha256_hex(canonical_json_bytes(plan)) != row["plan_sha256"]
            or not isinstance(envelope, dict)
            or sha256_hex(canonical_json_bytes(envelope)) != row["input_sha256"]
            or envelope.get("kind") != PAPER_AUDIT_ENVELOPE_KIND
            or envelope.get("task_id") != row["id"]
            or envelope.get("attempt_id") != row["attempt_id"]
            or envelope.get("workspace_id") != self.workspace_id
            or envelope.get("paper_id") != plan.get("paper_id")
            or envelope.get("snapshot_version") != plan.get("snapshot_version")
            or envelope.get("artifact_path") != plan.get("artifact_path")
        ):
            raise WorkbenchError("invalid_state", 409)
        approval = _json_or_none(row["approval_json"])
        if (
            not isinstance(approval, dict)
            or approval.get("plan_sha256") != row["plan_sha256"]
            or approval.get("input_sha256") != row["input_sha256"]
            or approval.get("source_version") != plan.get("snapshot_version")
        ):
            raise WorkbenchError("invalid_state", 409)
        snapshot = envelope.get("snapshot")
        if not isinstance(snapshot, dict) or snapshot.get("version") != plan.get(
            "snapshot_version"
        ):
            raise WorkbenchError("invalid_state", 409)
        try:
            _checked_snapshot(snapshot)
            version_input = {
                key: value for key, value in snapshot.items() if key != "version"
            }
            if sha256_hex(canonical_json_bytes(version_input)) != snapshot["version"]:
                raise ValueError("snapshot digest mismatch")
            artifact = build_paper_audit_artifact(
                snapshot, plan["paper_id"], self.workspace_id
            )
            artifact_bytes = canonical_json_bytes(artifact)
        except (KeyError, TypeError, ValueError):
            raise WorkbenchError("invalid_state", 409) from None
        if (
            len(artifact_bytes) > MAX_AUDIT_BYTES
            or sha256_hex(artifact_bytes) != plan["artifact_sha256"]
        ):
            raise WorkbenchError("invalid_state", 409)
        return artifact, artifact_bytes

    def _paper_envelope(
        self,
        task_id: str,
        attempt_id: str,
        snapshot: dict,
        paper_id: str,
        artifact_path: str,
    ) -> dict:
        return {
            "kind": PAPER_AUDIT_ENVELOPE_KIND,
            "task_id": task_id,
            "attempt_id": attempt_id,
            "workspace_id": self.workspace_id,
            "snapshot_version": snapshot["version"],
            "paper_id": paper_id,
            "artifact_path": artifact_path,
            "snapshot": snapshot,
            "required_artifact": {
                "kind": PAPER_AUDIT_KIND,
                "fields": [
                    "kind",
                    "workspace_id",
                    "snapshot_version",
                    "paper_id",
                    "title",
                    "authors",
                    "year",
                    "doi",
                    "citation_key",
                    "type",
                    "categories",
                    "attachments",
                    "missing_attachments",
                    "note",
                    "provenance",
                    "partial",
                ],
                "attachment_fields": [
                    "role",
                    "path",
                    "status",
                    "sha256",
                    "bytes",
                ],
                "note_fields": ["path", "status", "sha256"],
                "missing_statuses": list(MISSING_ATTACHMENT_STATUSES),
            },
        }

    # ------------------------------------------------------------------
    # Approval and execution

    def approve(
        self,
        task_id: str,
        plan_sha256: str,
        *,
        request_key: str | None = None,
    ) -> dict:
        if not _is_sha256(plan_sha256):
            raise WorkbenchError("invalid_request", 400)
        now = _isoformat(self._now())
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if row["status"] != "awaiting_approval":
                    raise WorkbenchError("invalid_state", 409)
                if row["plan_sha256"] != plan_sha256:
                    raise WorkbenchError("plan_mismatch", 409)
                plan = _json_or_none(row["plan_json"])
                if not isinstance(plan, dict):
                    raise WorkbenchError("plan_mismatch", 409)
                frozen_version = plan.get("source_version") or plan.get(
                    "snapshot_version"
                )
                actual = self._actual_snapshot()
                if (
                    actual is None
                    or actual.get("version") != frozen_version
                ):
                    # The caller must refresh and preview the current source
                    # before approving a frozen plan.
                    raise WorkbenchError("stale_plan", 409)
                approval = {
                    "plan_sha256": row["plan_sha256"],
                    "input_sha256": row["input_sha256"],
                    "source_version": plan.get("source_version")
                    or plan.get("snapshot_version"),
                    "approved_at": now,
                }
                events = _json_or_none(row["events_json"]) or []
                events.append(
                    {
                        "type": "approved",
                        "at": now,
                        "attempt_id": row["attempt_id"],
                        "plan_sha256": row["plan_sha256"],
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = 'approved', approval_json = ?,
                        events_json = ?, error = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        canonical_json_bytes(approval).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        now,
                        task_id,
                    ),
                )
                self._bind_request(
                    connection, request_key, task_id, row["attempt_id"], now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    row["attempt_id"],
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def run(
        self,
        task_id: str,
        plan_sha256: str,
        *,
        request_key: str | None = None,
    ) -> dict:
        if not _is_sha256(plan_sha256):
            raise WorkbenchError("invalid_request", 400)

        opened = self._open_run(
            task_id, plan_sha256, self._now(), request_key
        )
        if opened["kind"] == "paper_audit":
            return opened["task_body"]
        return self._run_publish(opened)

    def _open_run(
        self,
        task_id: str,
        plan_sha256: str,
        now_value: datetime,
        request_key: str | None = None,
    ) -> dict:
        now = _isoformat(now_value)
        connection = self._connect()
        outcome = "started"
        task_body: dict | None = None
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if row["status"] != "approved" or row["approval_json"] is None:
                    raise WorkbenchError("invalid_state", 409)
                if row["plan_sha256"] != plan_sha256:
                    raise WorkbenchError("plan_mismatch", 409)
                approval = _json_or_none(row["approval_json"]) or {}
                if approval.get("plan_sha256") != plan_sha256:
                    raise WorkbenchError("plan_mismatch", 409)
                plan = _json_or_none(row["plan_json"])
                if not isinstance(plan, dict):
                    raise WorkbenchError("invalid_state", 409)
                attempt_id = row["attempt_id"]

                if row["kind"] == "publish":
                    snapshot = self._snapshot(connection)
                    if (
                        snapshot is None
                        or snapshot["version"] != plan.get("source_version")
                    ):
                        self._mark_needs_review(
                            connection, row, "stale_plan", now_value
                        )
                        outcome = "stale_plan"
                    elif plan.get("conflicts"):
                        self._mark_needs_review(
                            connection, row, "conflicts", now_value
                        )
                        outcome = "conflicts"
                    elif self._target_changed(connection, plan):
                        self._mark_needs_review(
                            connection, row, "target_changed", now_value
                        )
                        outcome = "target_changed"
                    elif not self._acquire_lease(
                        connection,
                        PUBLISH_LEASE,
                        attempt_id,
                        attempt_id,
                        plan.get("source_version"),
                        now_value,
                    ):
                        outcome = "busy"
                    else:
                        actual = self._actual_snapshot()
                        if (
                            actual is None
                            or actual.get("version")
                            != plan.get("source_version")
                        ):
                            # The lease is held in this transaction, but the
                            # frozen source no longer matches the files on
                            # disk. Release it and require a new preview.
                            connection.execute(
                                "DELETE FROM leases "
                                "WHERE name = ? AND attempt_id = ?",
                                (PUBLISH_LEASE, attempt_id),
                            )
                            self._mark_needs_review(
                                connection, row, "stale_plan", now_value
                            )
                            outcome = "stale_plan"
                        else:
                            intent = {
                                "kind": "publish",
                                "task_id": task_id,
                                "attempt_id": attempt_id,
                                "plan_sha256": plan_sha256,
                                "source_version": plan.get("source_version"),
                                "batch_id": plan.get("batch_id"),
                                "changes": plan.get("changes"),
                            }
                            self._save_intent(
                                connection,
                                task_id,
                                attempt_id,
                                plan_sha256,
                                plan.get("source_version"),
                                intent,
                                now,
                            )
                            events = _json_or_none(row["events_json"]) or []
                            events.append(
                                {
                                    "type": "run_started",
                                    "at": now,
                                    "attempt_id": attempt_id,
                                    "plan_sha256": plan_sha256,
                                }
                            )
                            connection.execute(
                                """
                                UPDATE tasks SET status = 'running',
                                    events_json = ?, error = NULL,
                                    updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    canonical_json_bytes(events).decode(
                                        "utf-8"
                                    ),
                                    now,
                                    task_id,
                                ),
                            )
                            self._bind_request(
                                connection,
                                request_key,
                                task_id,
                                attempt_id,
                                now,
                            )
                else:
                    automatic = "executor" in plan
                    if automatic and plan.get("executor") != AUTO_AUDIT_EXECUTOR:
                        raise WorkbenchError("invalid_state", 409)
                    source_version = plan.get("snapshot_version")
                    artifact_path = plan.get("artifact_path")
                    if automatic:
                        envelope = _json_or_none(row["input_json"])
                        self._automatic_audit_artifact(row, plan, envelope)
                        actual = self._actual_snapshot()
                        target = self.root / "results" / task_id / attempt_id / AUDIT_FILE_NAME
                        if (
                            actual is None
                            or actual.get("version") != source_version
                        ):
                            self._mark_needs_review(
                                connection, row, "stale_plan", now_value
                            )
                            outcome = "stale_plan"
                        elif os.path.lexists(target):
                            self._mark_auto_artifact_review(
                                connection,
                                row,
                                artifact_path,
                                "artifact_conflict",
                                now,
                            )
                            outcome = "artifact_conflict"
                        elif not self._acquire_lease(
                            connection,
                            "paper_audit:" + task_id,
                            attempt_id,
                            attempt_id,
                            source_version,
                            now_value,
                        ):
                            outcome = "busy"
                    if outcome == "started":
                        self._reserve_result_directory(task_id, "")
                        self._reserve_result_directory(task_id, attempt_id)
                        prior_intent = connection.execute(
                            "SELECT attempt_id FROM intents WHERE task_id = ?",
                            (task_id,),
                        ).fetchone()
                        if automatic and prior_intent is not None and prior_intent["attempt_id"] == attempt_id:
                            raise WorkbenchError("invalid_state", 409)
                        events = _json_or_none(row["events_json"]) or []
                        events.append(
                            {
                                "type": "run_started",
                                "at": now,
                                "attempt_id": attempt_id,
                                "plan_sha256": plan_sha256,
                            }
                        )
                        events.append(
                            {
                                "type": "handoff_ready",
                                "at": now,
                                "attempt_id": attempt_id,
                                "plan_sha256": plan_sha256,
                            }
                        )
                        intent = {
                            "kind": "paper_audit",
                            "task_id": task_id,
                            "attempt_id": attempt_id,
                            "plan_sha256": plan_sha256,
                            "source_version": source_version,
                            "artifact_path": artifact_path,
                        }
                        if automatic:
                            intent.update(
                                {
                                    "executor": AUTO_AUDIT_EXECUTOR,
                                    "result_policy": AUTO_AUDIT_RESULT_POLICY,
                                    "artifact_sha256": plan["artifact_sha256"],
                                }
                            )
                        self._save_intent(
                            connection,
                            task_id,
                            attempt_id,
                            plan_sha256,
                            source_version,
                            intent,
                            now,
                        )
                        connection.execute(
                            """
                            UPDATE tasks SET status = 'waiting_for_acp',
                                events_json = ?, error = NULL, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                canonical_json_bytes(events).decode("utf-8"),
                                now,
                                task_id,
                            ),
                        )
                        current = self._task_row(connection, task_id)
                        handoff = self._handoff_for(current, connection)
                        connection.execute(
                            """
                            UPDATE tasks SET handoff_json = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                canonical_json_bytes(handoff).decode("utf-8"),
                                now,
                                task_id,
                            ),
                        )
                        self._update_intent_state(
                            connection, task_id, "handoff", now
                        )
                        current = self._task_row(connection, task_id)
                        task_body = self._task_json(current)
                        self._bind_request(
                            connection,
                            request_key,
                            task_id,
                            attempt_id,
                            now,
                        )
                        self._complete_request(
                            connection,
                            request_key,
                            task_id,
                            attempt_id,
                            200,
                            task_body,
                            now,
                        )
                        outcome = "audit_waiting"

                if outcome in {
                    "stale_plan",
                    "conflicts",
                    "target_changed",
                    "artifact_conflict",
                }:
                    self._bind_request(
                        connection,
                        request_key,
                        task_id,
                        attempt_id,
                        now,
                    )
                    self._settle_pending_requests(
                        connection,
                        task_id,
                        attempt_id,
                        409,
                        {"error": outcome},
                    )
        finally:
            connection.close()

        if outcome in {
            "stale_plan",
            "conflicts",
            "target_changed",
            "artifact_conflict",
        }:
            raise WorkbenchError(outcome, 409)
        if outcome == "busy":
            raise WorkbenchError("busy", 409)
        if outcome == "audit_waiting":
            return {
                "task_id": task_id,
                "kind": "paper_audit",
                "attempt_id": attempt_id,
                "task_body": task_body,
            }
        return {
            "task_id": task_id,
            "kind": "publish",
            "attempt_id": attempt_id,
            "plan": plan,
            "now": now_value,
            "request_key": request_key,
        }

    def _run_publish(self, opened: dict) -> dict:
        task_id = opened["task_id"]
        attempt_id = opened["attempt_id"]
        plan = opened["plan"]
        request_key = opened.get("request_key")
        actual = self._actual_snapshot()
        if (
            actual is None
            or actual.get("version") != plan.get("source_version")
        ):
            # Re-check the source under the lease before the first
            # publication write so a changed CSL file cannot produce a
            # batch derived from an outdated version.
            body = self._reject_stale_run(
                task_id, attempt_id, request_key
            )
            if body is not None:
                return body
            raise WorkbenchError("stale_plan", 409)
        try:
            result = _publisher().publish(self.root, plan)
        except Exception:
            inspection = self._inspect(plan)
            effects = _checked_effect_list(inspection.get("effects"))
            status = "needs_review" if effects else "failed"
            body = self._finish_execution(
                task_id,
                attempt_id,
                status,
                effects,
                "publish_failed",
                verified=False,
                request_key=request_key,
            )
            return body if body is not None else self.get_task(task_id)

        inspection = self._inspect(plan)
        verified, effects, failure = self._verify_publication(plan, inspection)
        if verified:
            body = self._finish_execution(
                task_id,
                attempt_id,
                "succeeded",
                effects,
                None,
                verified=True,
                request_key=request_key,
            )
        else:
            status = "needs_review" if effects else "failed"
            body = self._finish_execution(
                task_id,
                attempt_id,
                status,
                effects,
                failure,
                verified=False,
                request_key=request_key,
            )
        return body if body is not None else self.get_task(task_id)

    def _reject_stale_run(
        self,
        task_id: str,
        attempt_id: str,
        request_key: str | None,
    ) -> dict | None:
        """Reject a running attempt whose frozen source no longer matches.

        Called before any publication write. The task keeps an empty effect
        list, the lease is released, and the bound request records a 409 so
        a replay cannot be mistaken for a successful run.
        """

        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if (
                    row["status"] != "running"
                    or row["attempt_id"] != attempt_id
                ):
                    return self._task_json(row)
                now_value = self._now()
                now = _isoformat(now_value)
                connection.execute(
                    "DELETE FROM leases WHERE name = ? AND owner = ?",
                    (PUBLISH_LEASE, attempt_id),
                )
                self._mark_needs_review(
                    connection, row, "stale_plan", now_value
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                self._settle_pending_requests(
                    connection,
                    task_id,
                    attempt_id,
                    409,
                    {"error": "stale_plan"},
                )
        finally:
            connection.close()
        return None

    def _finish_execution(
        self,
        task_id: str,
        attempt_id: str,
        status: str,
        effects: list[str],
        error: str | None,
        *,
        verified: bool,
        request_key: str | None = None,
    ) -> dict | None:
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if (
                    row["status"] != "running"
                    or row["attempt_id"] != attempt_id
                ):
                    return None
                plan = _json_or_none(row["plan_json"]) or {}
                # Completion events and the post-write lease decision use
                # the transaction's own time, not the run start time.
                now_value = self._now()
                now = _isoformat(now_value)
                lease_ok = self._lease_owned(
                    connection,
                    PUBLISH_LEASE,
                    attempt_id,
                    now_value,
                )
                # Compare the frozen version with the files on disk, not
                # the cached snapshot, before activating the batch.
                actual = self._actual_snapshot()
                source_ok = (
                    actual is not None
                    and actual.get("version") == plan.get("source_version")
                )
                final_status = status
                final_error = error
                events = _json_or_none(row["events_json"]) or []

                if status == "succeeded":
                    if not lease_ok:
                        final_status = "needs_review"
                        final_error = "lease_expired"
                    elif not source_ok:
                        final_status = "needs_review"
                        final_error = "source_changed"
                    elif self._target_changed(connection, plan):
                        # Another writer activated a batch after this run
                        # started. Do not overwrite that baseline switch.
                        final_status = "needs_review"
                        final_error = "target_changed"
                    else:
                        self._set_meta(
                            connection, "active_batch", plan.get("batch_id")
                        )
                        self._set_meta(
                            connection,
                            "active_plan",
                            canonical_json_bytes(plan).decode("utf-8"),
                        )
                        events.append(
                            {
                                "type": "publication_verified",
                                "at": now,
                                "attempt_id": attempt_id,
                                "plan_sha256": row["plan_sha256"],
                            }
                        )

                events.append(
                    {
                        "type": "succeeded"
                        if final_status == "succeeded"
                        else "needs_review"
                        if final_status == "needs_review"
                        else "failed",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": row["plan_sha256"],
                        "error": final_error,
                        "effect_count": len(effects),
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = ?, effects_json = ?,
                        events_json = ?, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        final_status,
                        canonical_json_bytes(effects).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        final_error,
                        now,
                        task_id,
                    ),
                )
                self._update_intent_state(
                    connection,
                    task_id,
                    "verified" if final_status == "succeeded" else "unverified",
                    now,
                )
                if lease_ok:
                    connection.execute(
                        "DELETE FROM leases WHERE name = ? AND owner = ?",
                        (PUBLISH_LEASE, attempt_id),
                    )
                settled = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._settle_pending_requests(
                    connection, task_id, attempt_id, 200, settled
                )
                return settled
        finally:
            connection.close()

    def _inspect(self, plan: dict) -> dict:
        try:
            result = _publisher().inspect_publication(self.root, plan)
        except Exception:
            return {}
        return result if isinstance(result, dict) else {}

    def _verify_publication(
        self, plan: dict, inspection: dict
    ) -> tuple[bool, list[str], str | None]:
        effects = _checked_effect_list(inspection.get("effects"))
        if inspection.get("complete") is not True:
            return False, effects, "verification_failed"
        if inspection.get("conflicts"):
            return False, effects, "verification_failed"
        catalog = _catalog()
        try:
            catalog.validate_dir(self.root / "vault")
        except (OSError, ValueError):
            return False, effects, "verification_failed"

        checked_paths: list[str] = []
        for change in plan.get("changes", []):
            path = change.get("path")
            if not _valid_batch_path(path, plan.get("batch_id")):
                return False, effects, "verification_failed"
            target = self.root / "vault" / Path(*path.split("/"))
            after_sha256 = change.get("after_sha256")
            if after_sha256 is None:
                if os.path.lexists(target):
                    return False, effects, "verification_failed"
                continue
            try:
                catalog.validate_dir(target.parent)
                data = catalog.read_file(target, MAX_GENERATED_BYTES)
            except (OSError, ValueError):
                return False, effects, "verification_failed"
            if sha256_hex(data) != after_sha256.lower():
                return False, effects, "verification_failed"

            before_path = change.get("before_path")
            before_sha256 = change.get("before_sha256")
            if before_path is not None and before_sha256 is not None:
                previous = self.root / "vault" / Path(
                    *before_path.split("/")
                )
                try:
                    catalog.validate_dir(previous.parent)
                    previous_bytes = catalog.read_file(
                        previous, MAX_GENERATED_BYTES
                    )
                except (OSError, ValueError):
                    return False, effects, "verification_failed"
                if sha256_hex(previous_bytes) != before_sha256.lower():
                    return False, effects, "verification_failed"
            checked_paths.append(path)

        observed = set(effects)
        for path in checked_paths:
            if path not in observed and f"vault/{path}" not in observed:
                return False, effects, "verification_failed"
        return True, effects, None

    def _save_intent(
        self,
        connection: sqlite3.Connection,
        task_id: str,
        attempt_id: str,
        plan_sha256: str,
        source_version: str | None,
        payload: dict,
        now: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO intents(
                task_id, attempt_id, plan_sha256, source_version,
                payload_json, state, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                attempt_id = excluded.attempt_id,
                plan_sha256 = excluded.plan_sha256,
                source_version = excluded.source_version,
                payload_json = excluded.payload_json,
                state = 'pending',
                updated_at = excluded.updated_at
            """,
            (
                task_id,
                attempt_id,
                plan_sha256,
                source_version,
                canonical_json_bytes(payload).decode("utf-8"),
                now,
                now,
            ),
        )

    @staticmethod
    def _update_intent_state(
        connection: sqlite3.Connection, task_id: str, state: str, now: str
    ) -> None:
        connection.execute(
            """
            UPDATE intents SET state = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (state, now, task_id),
        )

    def _acquire_lease(
        self,
        connection: sqlite3.Connection,
        name: str,
        owner: str,
        attempt_id: str,
        source_version: str | None,
        now_value: datetime,
    ) -> bool:
        now = now_value.timestamp()
        row = connection.execute(
            "SELECT * FROM leases WHERE name = ?", (name,)
        ).fetchone()
        if row is not None and row["expires_at"] > now:
            return False
        expires = (now_value + timedelta(seconds=self._lease_ttl)).timestamp()
        connection.execute(
            """
            INSERT INTO leases(
                name, owner, attempt_id, source_version, acquired_at,
                expires_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                owner = excluded.owner,
                attempt_id = excluded.attempt_id,
                source_version = excluded.source_version,
                acquired_at = excluded.acquired_at,
                expires_at = excluded.expires_at
            """,
            (name, owner, attempt_id, source_version, now, expires),
        )
        return True

    def _target_changed(
        self, connection: sqlite3.Connection, plan: dict
    ) -> bool:
        """Detect a changed active batch or generated-file drift."""

        active_plan = self._active_plan(connection)
        if self._active_batch(connection) != plan.get("previous_batch"):
            return True
        previous_sha256 = plan.get("previous_plan_sha256")
        if previous_sha256 is not None:
            if active_plan is None:
                return True
            observed = sha256_hex(canonical_json_bytes(active_plan))
            if observed != previous_sha256:
                return True
        try:
            drift = _publisher().inspect_drift(self.root, active_plan)
        except Exception:
            return True
        return bool(drift)

    @staticmethod
    def _claim_row(
        connection: sqlite3.Connection, key: str
    ) -> sqlite3.Row | None:
        return connection.execute(
            "SELECT * FROM idempotency WHERE key = ?", (key,)
        ).fetchone()

    def _bind_request(
        self,
        connection: sqlite3.Connection,
        request_key: str | None,
        task_id: str,
        attempt_id: str,
        now: str,
    ) -> None:
        """Bind a claimed request to the business instance it created.

        The binding is written in the same transaction as the task change.
        After a restart, a pending record with a task binding identifies a
        committed task attempt even when the HTTP response was never stored.
        """

        if request_key is None:
            return
        row = self._claim_row(connection, request_key)
        if row is None:
            connection.execute(
                """
                INSERT INTO idempotency(
                    key, method, path, request_sha256, status_code,
                    response_json, owner, task_id, attempt_id, created_at
                ) VALUES (?, 'INTERNAL', '', '', NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    request_key,
                    self.run_id,
                    task_id,
                    attempt_id,
                    now,
                ),
            )
            return
        connection.execute(
            """
            UPDATE idempotency
            SET owner = ?, task_id = ?, attempt_id = ?
            WHERE key = ? AND response_json IS NULL
            """,
            (self.run_id, task_id, attempt_id, request_key),
        )

    def _complete_request(
        self,
        connection: sqlite3.Connection,
        request_key: str | None,
        task_id: str | None,
        attempt_id: str | None,
        status: int,
        body: dict,
        now: str,
    ) -> None:
        """Persist the exact response in the caller's business transaction.

        A completed record is immutable; replay always returns the first
        response recorded for the key. The helper is a no-op without a key.
        """

        if request_key is None:
            return
        encoded = canonical_json_bytes(body).decode("utf-8")
        row = self._claim_row(connection, request_key)
        if row is None:
            connection.execute(
                """
                INSERT INTO idempotency(
                    key, method, path, request_sha256, status_code,
                    response_json, owner, task_id, attempt_id, created_at
                ) VALUES (?, 'INTERNAL', '', '', ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_key,
                    status,
                    encoded,
                    self.run_id,
                    task_id,
                    attempt_id,
                    now,
                ),
            )
            return
        connection.execute(
            """
            UPDATE idempotency
            SET status_code = ?, response_json = ?,
                task_id = COALESCE(task_id, ?),
                attempt_id = COALESCE(attempt_id, ?)
            WHERE key = ? AND response_json IS NULL
            """,
            (status, encoded, task_id, attempt_id, request_key),
        )

    @staticmethod
    def _settle_pending_requests(
        connection: sqlite3.Connection,
        task_id: str,
        attempt_id: str,
        status: int,
        body: dict,
    ) -> None:
        """Complete every request still bound to one finished task attempt."""

        if not task_id or not attempt_id:
            return
        connection.execute(
            """
            UPDATE idempotency
            SET status_code = ?, response_json = ?
            WHERE task_id = ? AND attempt_id = ?
              AND response_json IS NULL
            """,
            (
                status,
                canonical_json_bytes(body).decode("utf-8"),
                task_id,
                attempt_id,
            ),
        )

    def _handoff_for(
        self,
        row: sqlite3.Row,
        connection: sqlite3.Connection | None = None,
    ) -> dict:
        plan = _json_or_none(row["plan_json"])
        envelope = _json_or_none(row["input_json"])
        if not isinstance(plan, dict) or not isinstance(envelope, dict):
            raise WorkbenchError("invalid_state", 409)
        artifact_path = plan.get("artifact_path")
        if not isinstance(artifact_path, str):
            raise WorkbenchError("invalid_state", 409)
        handoff = {
            "task_id": row["id"],
            "attempt_id": row["attempt_id"],
            "input_sha256": row["input_sha256"],
            "artifact_path": artifact_path,
            "instructions": self._handoff_instructions(plan),
            "input": envelope,
        }
        if plan.get("executor") == AUTO_AUDIT_EXECUTOR:
            owns_connection = connection is None
            if connection is None:
                connection = self._connect()
            try:
                lease = connection.execute(
                    "SELECT * FROM leases WHERE name = ?",
                    ("paper_audit:" + row["id"],),
                ).fetchone()
                if (
                    lease is None
                    or lease["owner"] != row["attempt_id"]
                    or lease["attempt_id"] != row["attempt_id"]
                    or lease["source_version"] != plan.get("snapshot_version")
                    or lease["expires_at"] <= self._now().timestamp()
                ):
                    raise WorkbenchError("lease_expired", 409)
                handoff["lease_expires_at"] = _isoformat(
                    datetime.fromtimestamp(lease["expires_at"], timezone.utc)
                )
            finally:
                if owns_connection:
                    connection.close()
        return handoff

    @staticmethod
    def _lease_owned(
        connection: sqlite3.Connection,
        name: str,
        attempt_id: str,
        now_value: datetime,
    ) -> bool:
        row = connection.execute(
            "SELECT * FROM leases WHERE name = ?", (name,)
        ).fetchone()
        if row is None:
            return False
        if row["attempt_id"] != attempt_id:
            return False
        if row["owner"] != attempt_id:
            return False
        return row["expires_at"] > now_value.timestamp()

    def _mark_needs_review(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        error: str,
        now_value: datetime,
    ) -> None:
        now = _isoformat(now_value)
        events = _json_or_none(row["events_json"]) or []
        events.append(
            {
                "type": "needs_review",
                "at": now,
                "attempt_id": row["attempt_id"],
                "plan_sha256": row["plan_sha256"],
                "error": error,
                "effect_count": 0,
            }
        )
        connection.execute(
            """
            UPDATE tasks SET status = 'needs_review', error = ?,
                events_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (error, canonical_json_bytes(events).decode("utf-8"), now, row["id"]),
        )

    def _mark_auto_artifact_review(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        artifact_path: str | None,
        error: str,
        now: str,
    ) -> None:
        events = _json_or_none(row["events_json"]) or []
        events.append(
            {
                "type": "needs_review",
                "at": now,
                "attempt_id": row["attempt_id"],
                "plan_sha256": row["plan_sha256"],
                "error": error,
                "effect_count": 1 if artifact_path is not None else 0,
            }
        )
        connection.execute(
            """
            UPDATE tasks SET status = 'needs_review', effects_json = ?,
                events_json = ?, error = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                canonical_json_bytes(
                    [] if artifact_path is None else [artifact_path]
                ).decode("utf-8"),
                canonical_json_bytes(events).decode("utf-8"),
                error,
                now,
                row["id"],
            ),
        )
        self._update_intent_state(connection, row["id"], "unverified", now)

    # ------------------------------------------------------------------
    # Retry, cancel and handoff

    def retry(
        self, task_id: str, *, request_key: str | None = None
    ) -> dict:
        connection = self._connect()
        try:
            row = self._task_row(connection, task_id)
            status = row["status"]
            observed_status = status
            observed_attempt_id = row["attempt_id"]
            observed_plan_sha256 = row["plan_sha256"]
            observed_input_sha256 = row["input_sha256"]
            kind = row["kind"]
            paper_id = row["paper_id"]
            previous_input = _json_or_none(row["input_json"])
            previous_plan = _json_or_none(row["plan_json"])
            executor = (
                previous_plan.get("executor")
                if isinstance(previous_plan, dict)
                else None
            )
            if executor is not None and executor != AUTO_AUDIT_EXECUTOR:
                raise WorkbenchError("invalid_state", 409)
            if status not in {
                "failed",
                "partial",
                "needs_review",
                "cancelled",
                "waiting_for_acp",
            }:
                raise WorkbenchError("invalid_state", 409)
            snapshot = self._snapshot(connection)
        finally:
            connection.close()

        attempt_id = uuid.uuid4().hex
        now = _isoformat(self._now())
        if kind == "publish":
            if snapshot is None:
                raise WorkbenchError("no_snapshot", 409)
            plan = self._publish_plan(snapshot)
            input_sha256 = snapshot["version"]
            input_json = None
            error = "conflicts" if plan["conflicts"] else None
            status = "needs_review" if plan["conflicts"] else "awaiting_approval"
        else:
            snapshot_for_audit = (
                previous_input.get("snapshot")
                if isinstance(previous_input, dict)
                else None
            )
            if not isinstance(snapshot_for_audit, dict):
                raise WorkbenchError("no_snapshot", 409)
            if _checked_paper(snapshot_for_audit, paper_id) is None:
                raise WorkbenchError("unknown_paper", 400)
            input_json, input_sha256, plan = self._audit_plan(
                task_id,
                attempt_id,
                snapshot_for_audit,
                paper_id,
                executor=executor,
            )
            error = None
            status = "awaiting_approval"

        plan_sha256 = sha256_hex(canonical_json_bytes(plan))
        connection = self._connect()
        try:
            with _write_transaction(connection):
                current = self._task_row(connection, task_id)
                if (
                    current["status"] != observed_status
                    or current["attempt_id"] != observed_attempt_id
                    or current["plan_sha256"] != observed_plan_sha256
                    or current["input_sha256"] != observed_input_sha256
                ):
                    # The task changed after the retry plan was built from
                    # the old attempt. Reject instead of replacing a
                    # concurrent update with a stale plan.
                    raise WorkbenchError("invalid_state", 409)
                if executor == AUTO_AUDIT_EXECUTOR:
                    now_value = self._now()
                    now = _isoformat(now_value)
                    lease = connection.execute(
                        "SELECT * FROM leases WHERE name = ?",
                        ("paper_audit:" + task_id,),
                    ).fetchone()
                    if (
                        lease is not None
                        and lease["attempt_id"] == current["attempt_id"]
                        and lease["expires_at"] > now_value.timestamp()
                    ):
                        raise WorkbenchError("busy", 409)
                    previous_target = self.root / "results" / task_id / current["attempt_id"] / AUDIT_FILE_NAME
                    if os.path.lexists(previous_target):
                        previous_path = (
                            previous_plan.get("artifact_path")
                            if isinstance(previous_plan, dict)
                            else f"results/{task_id}/{current['attempt_id']}/{AUDIT_FILE_NAME}"
                        )
                        self._mark_auto_artifact_review(
                            connection,
                            current,
                            previous_path,
                            "artifact_unverified",
                            now,
                        )
                        connection.execute(
                            "DELETE FROM leases WHERE name = ? AND attempt_id = ?",
                            ("paper_audit:" + task_id, current["attempt_id"]),
                        )
                        self._bind_request(
                            connection,
                            request_key,
                            task_id,
                            current["attempt_id"],
                            now,
                        )
                        body = self._task_json(self._task_row(connection, task_id))
                        self._complete_request(
                            connection,
                            request_key,
                            task_id,
                            current["attempt_id"],
                            200,
                            body,
                            now,
                        )
                        return body
                # Freeze any earlier request still bound to this attempt
                # before the task starts pointing at the new one.
                self._settle_pending_requests(
                    connection,
                    task_id,
                    current["attempt_id"],
                    200,
                    self._task_json(current),
                )
                events = _json_or_none(current["events_json"]) or []
                events.append(
                    {
                        "type": "retried",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": plan_sha256,
                        "previous_attempt_id": current["attempt_id"],
                    }
                )
                events.append(
                    {
                        "type": "previewed",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": plan_sha256,
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = ?, attempt_id = ?,
                        input_sha256 = ?, input_json = ?, plan_sha256 = ?,
                        plan_json = ?, approval_json = NULL,
                        events_json = ?, effects_json = '[]',
                        handoff_json = NULL, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        status,
                        attempt_id,
                        input_sha256,
                        None
                        if input_json is None
                        else canonical_json_bytes(input_json).decode("utf-8"),
                        plan_sha256,
                        canonical_json_bytes(plan).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        error,
                        now,
                        task_id,
                    ),
                )
                self._update_intent_state(
                    connection, task_id, "retried", now
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def cancel(
        self, task_id: str, *, request_key: str | None = None
    ) -> dict:
        connection = self._connect()
        try:
            row = self._task_row(connection, task_id)
            if row["status"] in {
                "succeeded",
                "cancelled",
                "running",
            }:
                raise WorkbenchError("invalid_state", 409)
            plan = _json_or_none(row["plan_json"])
            kind = row["kind"]
            if isinstance(plan, dict) and "executor" in plan and (
                plan.get("executor") != AUTO_AUDIT_EXECUTOR
            ):
                raise WorkbenchError("invalid_state", 409)
            automatic = (
                kind == "paper_audit"
                and isinstance(plan, dict)
                and plan.get("executor") == AUTO_AUDIT_EXECUTOR
            )
            attempt_id = row["attempt_id"]
            plan_sha256 = row["plan_sha256"]
        finally:
            connection.close()

        effects: list[str] = []
        if isinstance(plan, dict):
            if kind == "publish":
                effects = _checked_effect_list(
                    self._inspect(plan).get("effects")
                )
            else:
                artifact = plan.get("artifact_path")
                if automatic and isinstance(artifact, str) and os.path.lexists(
                    self.root / "results" / task_id / attempt_id / AUDIT_FILE_NAME
                ):
                    effects = [artifact]
                elif self._artifact_present(artifact):
                    effects = [artifact]
        now = _isoformat(self._now())
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if row["status"] in {
                    "succeeded",
                    "cancelled",
                    "running",
                }:
                    raise WorkbenchError("invalid_state", 409)
                if (
                    row["attempt_id"] != attempt_id
                    or row["plan_sha256"] != plan_sha256
                ):
                    raise WorkbenchError("invalid_state", 409)
                if automatic:
                    target = self.root / "results" / task_id / attempt_id / AUDIT_FILE_NAME
                    if os.path.lexists(target):
                        current_plan = _json_or_none(row["plan_json"])
                        artifact = (
                            current_plan.get("artifact_path")
                            if isinstance(current_plan, dict)
                            else f"results/{task_id}/{attempt_id}/{AUDIT_FILE_NAME}"
                        )
                        self._mark_auto_artifact_review(
                            connection,
                            row,
                            artifact,
                            "artifact_unverified",
                            now,
                        )
                        connection.execute(
                            "DELETE FROM leases WHERE name = ? AND attempt_id = ?",
                            ("paper_audit:" + task_id, attempt_id),
                        )
                        self._bind_request(
                            connection, request_key, task_id, attempt_id, now
                        )
                        body = self._task_json(
                            self._task_row(connection, task_id)
                        )
                        self._complete_request(
                            connection,
                            request_key,
                            task_id,
                            attempt_id,
                            200,
                            body,
                            now,
                        )
                        return body
                self._settle_pending_requests(
                    connection,
                    task_id,
                    attempt_id,
                    200,
                    self._task_json(row),
                )
                events = _json_or_none(row["events_json"]) or []
                events.append(
                    {
                        "type": "cancelled",
                        "at": now,
                        "attempt_id": attempt_id,
                        "effect_count": len(effects),
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = 'cancelled', effects_json = ?,
                        events_json = ?, error = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        canonical_json_bytes(effects).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        now,
                        task_id,
                    ),
                )
                self._update_intent_state(
                    connection, task_id, "cancelled", now
                )
                connection.execute(
                    "DELETE FROM leases WHERE attempt_id = ?",
                    (attempt_id,),
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def handoff(self, task_id: str) -> dict:
        connection = self._connect()
        try:
            row = self._task_row(connection, task_id)
            if row["kind"] != "paper_audit":
                raise WorkbenchError("invalid_state", 409)
            plan = _json_or_none(row["plan_json"])
            if isinstance(plan, dict) and "executor" in plan and (
                plan.get("executor") != AUTO_AUDIT_EXECUTOR
            ):
                raise WorkbenchError("invalid_state", 409)
            if isinstance(plan, dict) and plan.get("executor") == AUTO_AUDIT_EXECUTOR:
                if row["status"] != "waiting_for_acp":
                    raise WorkbenchError("invalid_state", 409)
                lease = connection.execute(
                    "SELECT * FROM leases WHERE name = ?",
                    ("paper_audit:" + task_id,),
                ).fetchone()
                now_value = self._now()
                if (
                    lease is None
                    or lease["owner"] != row["attempt_id"]
                    or lease["attempt_id"] != row["attempt_id"]
                    or lease["source_version"] != plan.get("snapshot_version")
                    or lease["expires_at"] <= now_value.timestamp()
                ):
                    raise WorkbenchError("lease_expired", 409)
            elif row["status"] not in {"waiting_for_acp", "needs_review"}:
                raise WorkbenchError("invalid_state", 409)
            if row["handoff_json"] is None:
                raise WorkbenchError("invalid_state", 409)
            return self._task_json(row)
        finally:
            connection.close()

    def _handoff_instructions(self, plan: dict) -> str:
        path = plan.get("artifact_path")
        return (
            f"Write one UTF-8 JSON object to the workspace-relative path {path}. "
            "Use the frozen snapshot and paper in handoff.input; do not modify "
            "any other file. The object must have exactly the fields listed in "
            "required_artifact.fields, with attachments and note using the "
            "listed subfields. missing_attachments lists the sorted roles whose "
            "status is missing or unavailable. Keys must be unique. Compute the "
            "SHA-256 of the exact file bytes and submit it with the task id, "
            "attempt id, and input_sha256 shown in this handoff."
        )

    def _reserve_result_directory(self, task_id: str, attempt: str) -> None:
        catalog = _catalog()
        results = self.root / "results"
        catalog.validate_dir(results)
        parts = [task_id] if not attempt else [task_id, attempt]
        current = results
        for part in parts:
            if not _is_hex32(part):
                raise WorkbenchError("invalid_state", 409)
            current = current / part
            try:
                os.mkdir(current, 0o700)
            except FileExistsError:
                info = os.lstat(current)
                if stat.S_ISLNK(info.st_mode):
                    raise WorkbenchError("invalid_state", 409) from None
                if getattr(info, "st_file_attributes", 0) & getattr(
                    stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
                ):
                    raise WorkbenchError("invalid_state", 409) from None
                if not stat.S_ISDIR(info.st_mode):
                    raise WorkbenchError("invalid_state", 409) from None
            except OSError:
                raise WorkbenchError("invalid_state", 409) from None
        catalog.validate_dir(current)

    # ------------------------------------------------------------------
    # Manual paper-audit result

    def result(
        self,
        task_id: str,
        payload: dict,
        *,
        request_key: str | None = None,
    ) -> dict:
        if not isinstance(payload, dict):
            raise WorkbenchError("invalid_request", 400)
        connection = self._connect()
        try:
            selected_row = self._task_row(connection, task_id)
            selected_plan = _json_or_none(selected_row["plan_json"])
        finally:
            connection.close()
        if isinstance(selected_plan, dict) and "executor" in selected_plan and (
            selected_plan.get("executor") != AUTO_AUDIT_EXECUTOR
        ):
            raise WorkbenchError("invalid_state", 409)
        automatic = (
            isinstance(selected_plan, dict)
            and selected_plan.get("executor") == AUTO_AUDIT_EXECUTOR
        )
        manual_fields = {
            "task_id", "attempt_id", "input_sha256", "artifact_sha256"
        }
        automatic_binding_fields = {
            "workspace_id",
            "task_id",
            "attempt_id",
            "input_sha256",
            "plan_sha256",
            "mode",
        }
        if automatic:
            success_fields = automatic_binding_fields | {"artifact_sha256"}
            failure_fields = automatic_binding_fields | {"error"}
            if set(payload) not in (success_fields, failure_fields):
                raise WorkbenchError("result_mode_mismatch", 409)
            return self._automatic_result(
                task_id, payload, request_key=request_key
            )
        if set(payload) != manual_fields:
            raise WorkbenchError("result_mode_mismatch", 409)
        if payload.get("task_id") != task_id:
            raise WorkbenchError("task_mismatch", 409)
        attempt_id = payload.get("attempt_id")
        input_sha256 = payload.get("input_sha256")
        artifact_sha256 = payload.get("artifact_sha256")
        if not _is_hex32(attempt_id) or not _is_sha256(input_sha256):
            raise WorkbenchError("invalid_request", 400)
        if not _is_sha256(artifact_sha256):
            raise WorkbenchError("invalid_request", 400)
        artifact_sha256 = artifact_sha256.lower()

        connection = self._connect()
        try:
            row = self._task_row(connection, task_id)
            if row["kind"] != "paper_audit":
                raise WorkbenchError("invalid_state", 409)
            if row["status"] not in {"waiting_for_acp", "needs_review"}:
                raise WorkbenchError("invalid_state", 409)
            if row["attempt_id"] != attempt_id:
                raise WorkbenchError("attempt_mismatch", 409)
            if row["input_sha256"] != input_sha256:
                raise WorkbenchError("input_mismatch", 409)
            plan = _json_or_none(row["plan_json"])
            envelope = _json_or_none(row["input_json"])
            if not isinstance(plan, dict) or not isinstance(envelope, dict):
                raise WorkbenchError("invalid_state", 409)
        finally:
            connection.close()

        artifact_path = plan.get("artifact_path")
        expected_prefix = f"results/{task_id}/{attempt_id}/"
        if (
            not isinstance(artifact_path, str)
            or not artifact_path.startswith(expected_prefix)
            or artifact_path != expected_prefix + AUDIT_FILE_NAME
        ):
            raise WorkbenchError("invalid_state", 409)
        absolute = self.root / "results" / task_id / attempt_id / AUDIT_FILE_NAME
        relative_parts = ["results", task_id, attempt_id]
        if not _valid_result_layout(relative_parts):
            raise WorkbenchError("invalid_state", 409)

        catalog = _catalog()
        try:
            catalog.validate_dir(self.root / "results" / task_id / attempt_id)
            raw = catalog.read_file(absolute, MAX_AUDIT_BYTES)
        except FileNotFoundError:
            raise WorkbenchError("artifact_missing", 409) from None
        except (OSError, ValueError):
            raise WorkbenchError("artifact_invalid", 409) from None

        if sha256_hex(raw) != artifact_sha256:
            raise WorkbenchError("artifact_hash_mismatch", 409)

        now = _isoformat(self._now())
        try:
            artifact = parse_json_object(raw)
            snapshot = envelope.get("snapshot")
            paper_id = envelope.get("paper_id")
            if (
                not isinstance(snapshot, dict)
                or not isinstance(paper_id, str)
                or envelope.get("task_id") != task_id
                or envelope.get("attempt_id") != attempt_id
                or envelope.get("workspace_id") != self.workspace_id
            ):
                raise ValueError("invalid envelope")
            _checked_snapshot(snapshot)
            expected = build_paper_audit_artifact(
                snapshot, paper_id, self.workspace_id
            )
        except (TypeError, ValueError):
            return self._reject_result(
                task_id,
                attempt_id,
                artifact_path,
                "artifact_invalid",
                now,
                input_sha256=input_sha256,
                plan_sha256=row["plan_sha256"],
                request_key=request_key,
            )

        if artifact != expected:
            return self._reject_result(
                task_id,
                attempt_id,
                artifact_path,
                "artifact_mismatch",
                now,
                input_sha256=input_sha256,
                plan_sha256=row["plan_sha256"],
                request_key=request_key,
            )

        plan_sha256 = row["plan_sha256"]
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if (
                    row["attempt_id"] != attempt_id
                    or row["status"] not in {"waiting_for_acp", "needs_review"}
                    or row["input_sha256"] != input_sha256
                    or row["plan_sha256"] != plan_sha256
                ):
                    raise WorkbenchError("invalid_state", 409)
                approval = _json_or_none(row["approval_json"])
                if (
                    not isinstance(approval, dict)
                    or approval.get("plan_sha256") != plan_sha256
                    or approval.get("input_sha256") != input_sha256
                    or approval.get("source_version")
                    != plan.get("snapshot_version")
                ):
                    raise WorkbenchError("invalid_state", 409)
                events = _json_or_none(row["events_json"]) or []
                events.append(
                    {
                        "type": "result_verified",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": row["plan_sha256"],
                    }
                )
                events.append(
                    {
                        "type": "succeeded",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": row["plan_sha256"],
                        "error": None,
                        "effect_count": 1,
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = 'succeeded', effects_json = ?,
                        events_json = ?, error = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        canonical_json_bytes([artifact_path]).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        now,
                        task_id,
                    ),
                )
                self._update_intent_state(
                    connection, task_id, "verified", now
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def _automatic_result(
        self,
        task_id: str,
        payload: dict,
        *,
        request_key: str | None = None,
    ) -> dict:
        if payload.get("workspace_id") != self.workspace_id:
            raise WorkbenchError("workspace_mismatch", 409)
        if payload.get("task_id") != task_id:
            raise WorkbenchError("task_mismatch", 409)
        attempt_id = payload.get("attempt_id")
        if not _is_hex32(attempt_id):
            raise WorkbenchError("invalid_request", 400)
        input_sha256 = payload.get("input_sha256")
        plan_sha256 = payload.get("plan_sha256")
        if not _is_sha256(input_sha256) or not _is_sha256(plan_sha256):
            raise WorkbenchError("invalid_request", 400)
        mode = payload.get("mode")
        if mode == "bridge-success-v1":
            if set(payload) != {
                "workspace_id",
                "task_id",
                "attempt_id",
                "input_sha256",
                "plan_sha256",
                "mode",
                "artifact_sha256",
            }:
                raise WorkbenchError("invalid_request", 400)
            artifact_sha256 = payload.get("artifact_sha256")
            if not isinstance(artifact_sha256, str) or re.fullmatch(
                r"[0-9a-f]{64}", artifact_sha256
            ) is None:
                raise WorkbenchError("invalid_request", 400)
            failure_code = None
        elif mode == "bridge-failure-v1":
            if set(payload) != {
                "workspace_id",
                "task_id",
                "attempt_id",
                "input_sha256",
                "plan_sha256",
                "mode",
                "error",
            }:
                raise WorkbenchError("invalid_request", 400)
            failure_code = payload.get("error")
            if (
                not isinstance(failure_code, str)
                or failure_code not in AUTO_FAILURE_CODES
            ):
                raise WorkbenchError("invalid_request", 400)
            artifact_sha256 = None
        else:
            raise WorkbenchError("invalid_request", 400)

        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                if row["attempt_id"] != attempt_id:
                    raise WorkbenchError("attempt_mismatch", 409)
                if row["input_sha256"] != input_sha256:
                    raise WorkbenchError("input_mismatch", 409)
                if row["plan_sha256"] != plan_sha256:
                    raise WorkbenchError("plan_mismatch", 409)
                if row["kind"] != "paper_audit" or row["status"] != "waiting_for_acp":
                    raise WorkbenchError("invalid_state", 409)
                plan = _json_or_none(row["plan_json"])
                envelope = _json_or_none(row["input_json"])
                _artifact, artifact_bytes = self._automatic_audit_artifact(
                    row, plan, envelope
                )
                intent = connection.execute(
                    "SELECT * FROM intents WHERE task_id = ?", (task_id,)
                ).fetchone()
                if (
                    intent is None
                    or intent["attempt_id"] != attempt_id
                    or intent["plan_sha256"] != plan_sha256
                    or intent["source_version"] != plan.get("snapshot_version")
                    or intent["state"] != "handoff"
                ):
                    raise WorkbenchError("invalid_state", 409)
                intent_payload = _json_or_none(intent["payload_json"])
                if (
                    not isinstance(intent_payload, dict)
                    or intent_payload.get("executor") != AUTO_AUDIT_EXECUTOR
                    or intent_payload.get("result_policy")
                    != AUTO_AUDIT_RESULT_POLICY
                    or intent_payload.get("artifact_sha256")
                    != plan.get("artifact_sha256")
                ):
                    raise WorkbenchError("invalid_state", 409)

                now_value = self._now()
                now = _isoformat(now_value)
                lease_name = "paper_audit:" + task_id
                lease = connection.execute(
                    "SELECT * FROM leases WHERE name = ?", (lease_name,)
                ).fetchone()
                lease_ok = self._lease_owned(
                    connection, lease_name, attempt_id, now_value
                )
                if (
                    not lease_ok
                    or lease is None
                    or lease["source_version"] != plan.get("snapshot_version")
                ):
                    raise WorkbenchError("lease_expired", 409)

                artifact_path = plan["artifact_path"]
                target = (
                    self.root
                    / "results"
                    / task_id
                    / attempt_id
                    / AUDIT_FILE_NAME
                )

                def finish_failure(
                    code: str,
                    *,
                    review_path: str | None = None,
                ) -> dict:
                    if review_path is not None or code in {
                        "artifact_conflict",
                        "artifact_unverified",
                    }:
                        self._mark_auto_artifact_review(
                            connection, row, review_path, code, now
                        )
                    else:
                        events = _json_or_none(row["events_json"]) or []
                        events.append(
                            {
                                "type": "failed",
                                "at": now,
                                "attempt_id": attempt_id,
                                "plan_sha256": plan_sha256,
                                "error": code,
                                "effect_count": 0,
                            }
                        )
                        connection.execute(
                            """
                            UPDATE tasks SET status = 'failed', effects_json = '[]',
                                events_json = ?, error = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                canonical_json_bytes(events).decode("utf-8"),
                                code,
                                now,
                                task_id,
                            ),
                        )
                        self._update_intent_state(
                            connection, task_id, "failed", now
                        )
                    connection.execute(
                        "DELETE FROM leases WHERE name = ? AND attempt_id = ?",
                        (lease_name, attempt_id),
                    )
                    self._bind_request(
                        connection, request_key, task_id, attempt_id, now
                    )
                    body = self._task_json(self._task_row(connection, task_id))
                    self._complete_request(
                        connection,
                        request_key,
                        task_id,
                        attempt_id,
                        200,
                        body,
                        now,
                    )
                    return body

                if os.path.lexists(target):
                    return finish_failure(
                        "artifact_conflict", review_path=artifact_path
                    )
                if failure_code is not None:
                    return finish_failure(failure_code)
                if artifact_sha256 != plan.get("artifact_sha256") or sha256_hex(
                    artifact_bytes
                ) != plan.get("artifact_sha256"):
                    return finish_failure("worker_digest_mismatch")

                catalog = _catalog()
                try:
                    catalog.validate_dir(target.parent)
                    catalog.write_new(target, artifact_bytes)
                except FileExistsError:
                    return finish_failure(
                        "artifact_conflict", review_path=artifact_path
                    )
                except (OSError, ValueError):
                    review_path = (
                        artifact_path if os.path.lexists(target) else None
                    )
                    return finish_failure(
                        "artifact_unverified", review_path=review_path
                    )
                try:
                    observed = catalog.read_file(target, MAX_AUDIT_BYTES)
                except (OSError, ValueError):
                    observed = None
                if observed != artifact_bytes:
                    return finish_failure(
                        "artifact_unverified",
                        review_path=(
                            artifact_path if os.path.lexists(target) else None
                        ),
                    )
                after_write = self._now()
                if not self._lease_owned(
                    connection, lease_name, attempt_id, after_write
                ):
                    now = _isoformat(after_write)
                    return finish_failure(
                        "lease_expired", review_path=artifact_path
                    )

                events = _json_or_none(row["events_json"]) or []
                events.append(
                    {
                        "type": "result_verified",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": plan_sha256,
                    }
                )
                events.append(
                    {
                        "type": "succeeded",
                        "at": now,
                        "attempt_id": attempt_id,
                        "plan_sha256": plan_sha256,
                        "error": None,
                        "effect_count": 1,
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = 'succeeded', effects_json = ?,
                        events_json = ?, error = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        canonical_json_bytes([artifact_path]).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        now,
                        task_id,
                    ),
                )
                self._update_intent_state(connection, task_id, "verified", now)
                connection.execute(
                    "DELETE FROM leases WHERE name = ? AND attempt_id = ?",
                    (lease_name, attempt_id),
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(self._task_row(connection, task_id))
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
                return body
        finally:
            connection.close()

    def _reject_result(
        self,
        task_id: str,
        attempt_id: str,
        artifact_path: str,
        code: str,
        now: str,
        *,
        input_sha256: str,
        plan_sha256: str,
        request_key: str | None = None,
    ) -> dict:
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._task_row(connection, task_id)
                plan = _json_or_none(row["plan_json"])
                approval = _json_or_none(row["approval_json"])
                if (
                    row["kind"] != "paper_audit"
                    or row["status"] not in {"waiting_for_acp", "needs_review"}
                    or row["attempt_id"] != attempt_id
                    or row["input_sha256"] != input_sha256
                    or row["plan_sha256"] != plan_sha256
                    or not isinstance(plan, dict)
                    or "executor" in plan
                    or plan.get("artifact_path") != artifact_path
                    or not isinstance(approval, dict)
                    or approval.get("plan_sha256") != plan_sha256
                    or approval.get("input_sha256") != input_sha256
                    or approval.get("source_version")
                    != plan.get("snapshot_version")
                ):
                    raise WorkbenchError("invalid_state", 409)
                events = _json_or_none(row["events_json"]) or []
                events.append(
                    {
                        "type": "result_rejected",
                        "at": now,
                        "attempt_id": attempt_id,
                        "error": code,
                    }
                )
                events.append(
                    {
                        "type": "needs_review",
                        "at": now,
                        "attempt_id": attempt_id,
                        "error": code,
                        "effect_count": 1,
                    }
                )
                connection.execute(
                    """
                    UPDATE tasks SET status = 'needs_review', effects_json = ?,
                        events_json = ?, error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        canonical_json_bytes([artifact_path]).decode("utf-8"),
                        canonical_json_bytes(events).decode("utf-8"),
                        code,
                        now,
                        task_id,
                    ),
                )
                self._update_intent_state(
                    connection, task_id, "rejected", now
                )
                self._bind_request(
                    connection, request_key, task_id, attempt_id, now
                )
                body = self._task_json(
                    self._task_row(connection, task_id)
                )
                self._complete_request(
                    connection,
                    request_key,
                    task_id,
                    attempt_id,
                    200,
                    body,
                    now,
                )
        finally:
            connection.close()
        return body

    def _artifact_present(self, relative: Any) -> bool:
        if not _safe_relative_path(relative):
            return False
        parts = relative.split("/")
        if len(parts) < 4 or parts[0] != "results":
            return False
        path = self.root / "results"
        for part in parts[1:]:
            path = path / part
        try:
            info = os.lstat(path)
        except OSError:
            return False
        return stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode)

    # ------------------------------------------------------------------
    # Restart reconciliation

    def _reconcile_auto_audit(self, observed: sqlite3.Row) -> None:
        task_id = observed["id"]
        attempt_id = observed["attempt_id"]
        target = self.root / "results" / task_id / attempt_id / AUDIT_FILE_NAME
        now_value = self._now()
        now = _isoformat(now_value)
        connection = self._connect()
        try:
            with _write_transaction(connection):
                current = self._task_row(connection, task_id)
                if (
                    current["status"] != "waiting_for_acp"
                    or current["attempt_id"] != attempt_id
                    or current["plan_sha256"] != observed["plan_sha256"]
                ):
                    return
                plan = _json_or_none(current["plan_json"])
                if (
                    not isinstance(plan, dict)
                    or plan.get("executor") != AUTO_AUDIT_EXECUTOR
                    or plan.get("artifact_path")
                    != f"results/{task_id}/{attempt_id}/{AUDIT_FILE_NAME}"
                ):
                    return
                lease_name = "paper_audit:" + task_id
                lease = connection.execute(
                    "SELECT * FROM leases WHERE name = ?", (lease_name,)
                ).fetchone()
                if os.path.lexists(target):
                    self._mark_auto_artifact_review(
                        connection,
                        current,
                        plan["artifact_path"],
                        "artifact_unverified",
                        now,
                    )
                    connection.execute(
                        "DELETE FROM leases WHERE name = ?",
                        (lease_name,),
                    )
                elif (
                    lease is not None
                    and lease["owner"] == attempt_id
                    and lease["attempt_id"] == attempt_id
                    and lease["source_version"] == plan.get("snapshot_version")
                    and lease["expires_at"] > now_value.timestamp()
                ):
                    return
                else:
                    events = _json_or_none(current["events_json"]) or []
                    events.append(
                        {
                            "type": "needs_review",
                            "at": now,
                            "attempt_id": attempt_id,
                            "plan_sha256": current["plan_sha256"],
                            "error": "lease_expired",
                            "effect_count": 0,
                        }
                    )
                    connection.execute(
                        """
                        UPDATE tasks SET status = 'needs_review', effects_json = '[]',
                            events_json = ?, error = 'lease_expired', updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            canonical_json_bytes(events).decode("utf-8"),
                            now,
                            task_id,
                        ),
                    )
                    self._update_intent_state(
                        connection, task_id, "unverified", now
                    )
                    connection.execute(
                        "DELETE FROM leases WHERE name = ? AND attempt_id = ?",
                        (lease_name, attempt_id),
                    )
                settled = self._task_json(self._task_row(connection, task_id))
                self._settle_pending_requests(
                    connection, task_id, attempt_id, 200, settled
                )
        finally:
            connection.close()

    def reconcile(self) -> None:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM tasks WHERE status IN ('running', 'waiting_for_acp') ORDER BY rowid"
            ).fetchall()
        finally:
            connection.close()

        for row in rows:
            if row["status"] == "waiting_for_acp":
                plan = _json_or_none(row["plan_json"])
                if (
                    row["kind"] == "paper_audit"
                    and isinstance(plan, dict)
                    and plan.get("executor") == AUTO_AUDIT_EXECUTOR
                ):
                    self._reconcile_auto_audit(row)
                continue
            now_value = self._now()
            now = _isoformat(now_value)
            plan = _json_or_none(row["plan_json"])
            if row["kind"] == "publish" and isinstance(plan, dict):
                inspection = self._inspect(plan)
                verified, effects, failure = self._verify_publication(
                    plan, inspection
                )
                connection = self._connect()
                try:
                    with _write_transaction(connection):
                        current = self._task_row(connection, row["id"])
                        if (
                            current["status"] != "running"
                            or current["attempt_id"] != row["attempt_id"]
                            or current["plan_sha256"] != row["plan_sha256"]
                        ):
                            # The row read outside this transaction no
                            # longer names the current running attempt.
                            continue
                        # Re-read the lease and the current time inside
                        # this transaction. A lease observed by an earlier
                        # read can belong to a writer that has since
                        # finished or changed.
                        now_value = self._now()
                        now = _isoformat(now_value)
                        lease = connection.execute(
                            "SELECT * FROM leases WHERE name = ?",
                            (PUBLISH_LEASE,),
                        ).fetchone()
                        if (
                            lease is not None
                            and lease["expires_at"] > now_value.timestamp()
                        ):
                            # Another live writer still holds the lease.
                            continue
                        actual = self._actual_snapshot()
                        source_ok = (
                            actual is not None
                            and actual.get("version")
                            == plan.get("source_version")
                        )
                        target_changed = (
                            verified
                            and self._target_changed(connection, plan)
                        )
                        events = _json_or_none(current["events_json"]) or []
                        if verified and source_ok and not target_changed:
                            events.append(
                                {
                                    "type": "reconciled",
                                    "at": now,
                                    "attempt_id": current["attempt_id"],
                                    "outcome": "succeeded",
                                }
                            )
                            events.append(
                                {
                                    "type": "succeeded",
                                    "at": now,
                                    "attempt_id": current["attempt_id"],
                                    "plan_sha256": current["plan_sha256"],
                                    "error": None,
                                    "effect_count": len(effects),
                                }
                            )
                            self._set_meta(
                                connection,
                                "active_batch",
                                plan.get("batch_id"),
                            )
                            self._set_meta(
                                connection,
                                "active_plan",
                                canonical_json_bytes(plan).decode("utf-8"),
                            )
                            connection.execute(
                                """
                                UPDATE tasks SET status = 'succeeded',
                                    effects_json = ?, events_json = ?,
                                    error = NULL, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    canonical_json_bytes(effects).decode(
                                        "utf-8"
                                    ),
                                    canonical_json_bytes(events).decode(
                                        "utf-8"
                                    ),
                                    now,
                                    row["id"],
                                ),
                            )
                            self._update_intent_state(
                                connection, row["id"], "verified", now
                            )
                            self._settle_pending_requests(
                                connection,
                                row["id"],
                                current["attempt_id"],
                                200,
                                self._task_json(
                                    self._task_row(connection, row["id"])
                                ),
                            )
                        else:
                            if verified and not source_ok:
                                code = "source_changed"
                            elif target_changed:
                                # Another writer activated a batch from
                                # the same baseline. Keep that batch and
                                # the effects already on disk.
                                code = "target_changed"
                            else:
                                code = failure or "interrupted"
                            events.append(
                                {
                                    "type": "reconciled",
                                    "at": now,
                                    "attempt_id": current["attempt_id"],
                                    "outcome": "needs_review",
                                }
                            )
                            events.append(
                                {
                                    "type": "needs_review",
                                    "at": now,
                                    "attempt_id": current["attempt_id"],
                                    "error": code,
                                    "effect_count": len(effects),
                                }
                            )
                            connection.execute(
                                """
                                UPDATE tasks SET status = 'needs_review',
                                    effects_json = ?, events_json = ?,
                                    error = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    canonical_json_bytes(effects).decode(
                                        "utf-8"
                                    ),
                                    canonical_json_bytes(events).decode(
                                        "utf-8"
                                    ),
                                    code,
                                    now,
                                    row["id"],
                                ),
                            )
                            self._update_intent_state(
                                connection, row["id"], "unverified", now
                            )
                            self._settle_pending_requests(
                                connection,
                                row["id"],
                                current["attempt_id"],
                                200,
                                self._task_json(
                                    self._task_row(connection, row["id"])
                                ),
                            )
                        connection.execute(
                            "DELETE FROM leases WHERE attempt_id = ?",
                            (current["attempt_id"],),
                        )
                finally:
                    connection.close()
            else:
                connection = self._connect()
                try:
                    with _write_transaction(connection):
                        current = self._task_row(connection, row["id"])
                        if (
                            current["status"] != "running"
                            or current["attempt_id"] != row["attempt_id"]
                            or current["plan_sha256"] != row["plan_sha256"]
                        ):
                            # Skip an attempt that was cancelled or
                            # replaced after the outer snapshot.
                            continue
                        events = _json_or_none(current["events_json"]) or []
                        events.append(
                            {
                                "type": "reconciled",
                                "at": now,
                                "attempt_id": current["attempt_id"],
                                "outcome": "waiting_for_acp",
                            }
                        )
                        connection.execute(
                            """
                            UPDATE tasks SET status = 'waiting_for_acp',
                                events_json = ?, error = NULL, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                canonical_json_bytes(events).decode("utf-8"),
                                now,
                                row["id"],
                            ),
                        )
                        self._settle_pending_requests(
                            connection,
                            row["id"],
                            current["attempt_id"],
                            200,
                            self._task_json(
                                self._task_row(connection, row["id"])
                            ),
                        )
                finally:
                    connection.close()

        connection = self._connect()
        try:
            with _write_transaction(connection):
                connection.execute(
                    "DELETE FROM leases WHERE expires_at <= ?",
                    (self._now().timestamp(),),
                )
        finally:
            connection.close()

    # ------------------------------------------------------------------
    # Idempotent request replay

    def _insert_claim(
        self,
        connection: sqlite3.Connection,
        key: str,
        method: str,
        path: str,
        request_sha256: str,
        now: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO idempotency(
                key, method, path, request_sha256, status_code,
                response_json, owner, task_id, attempt_id, created_at
            ) VALUES (?, ?, ?, ?, NULL, NULL, ?, NULL, NULL, ?)
            """,
            (key, method, path, request_sha256, self.run_id, now),
        )

    @staticmethod
    def _replay_row(row: sqlite3.Row) -> dict:
        return {
            "status": row["status_code"],
            "body": json.loads(row["response_json"]),
        }

    def idempotency_claim(
        self,
        key: str,
        method: str,
        path: str,
        request_sha256: str,
    ) -> dict | None:
        """Claim a key or return its recorded response.

        A pending record owned by another process with no bound task means
        the previous process stopped before any business transaction
        committed, so the key is reclaimed. A pending record bound to a task
        attempt is recovered after reconciliation; it is never executed a
        second time. Matching method, path, and body digest is required for
        every reuse.
        """

        recover: tuple[str, str | None] | None = None
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._claim_row(connection, key)
                now = _isoformat(self._now())
                if row is None:
                    self._insert_claim(
                        connection, key, method, path, request_sha256, now
                    )
                    return None
                if (
                    row["method"] != method
                    or row["path"] != path
                    or row["request_sha256"] != request_sha256
                ):
                    raise WorkbenchError("idempotency_conflict", 409)
                if row["response_json"] is not None:
                    return self._replay_row(row)
                if row["task_id"] is None:
                    if row["owner"] == self.run_id:
                        raise WorkbenchError(
                            "idempotency_in_progress", 409
                        )
                    connection.execute(
                        "DELETE FROM idempotency WHERE key = ?", (key,)
                    )
                    self._insert_claim(
                        connection, key, method, path, request_sha256, now
                    )
                    return None
                # A bound pending row may be recovered even by the process
                # that claimed it: a transient finish error must not strand
                # the key until restart. Reconciliation and the live lease
                # decide whether the attempt is still in flight.
                recover = (row["task_id"], row["attempt_id"])
        finally:
            connection.close()

        self._recover_claim(
            key,
            method,
            path,
            request_sha256,
            recover[0],
            recover[1],
        )
        replay = self.idempotency_lookup(key)
        if replay is None:
            raise WorkbenchError("idempotency_in_progress", 409)
        return replay

    def _recover_claim(
        self,
        key: str,
        method: str,
        path: str,
        request_sha256: str,
        task_id: str,
        attempt_id: str | None,
    ) -> None:
        """Finish a claimed request whose process stopped after a commit."""

        self.reconcile()
        now = _isoformat(self._now())
        connection = self._connect()
        try:
            with _write_transaction(connection):
                row = self._claim_row(connection, key)
                if row is None or row["response_json"] is not None:
                    return
                if (
                    row["method"] != method
                    or row["path"] != path
                    or row["request_sha256"] != request_sha256
                    or row["task_id"] != task_id
                ):
                    raise WorkbenchError("idempotency_conflict", 409)
                current = self._task_row(connection, task_id)
                if current["status"] == "running":
                    # A bounded live lease still belongs to another writer.
                    raise WorkbenchError("idempotency_in_progress", 409)
                if attempt_id is None or current["attempt_id"] != attempt_id:
                    # Never expose a later retry attempt under the old key.
                    self._complete_request(
                        connection,
                        key,
                        task_id,
                        attempt_id,
                        409,
                        {"error": "attempt_superseded"},
                        now,
                    )
                    return
                if (
                    current["kind"] == "paper_audit"
                    and current["status"] == "waiting_for_acp"
                    and current["handoff_json"] is None
                ):
                    handoff = self._handoff_for(current)
                    connection.execute(
                        """
                        UPDATE tasks SET handoff_json = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            canonical_json_bytes(handoff).decode("utf-8"),
                            now,
                            task_id,
                        ),
                    )
                    current = self._task_row(connection, task_id)
                self._complete_request(
                    connection,
                    key,
                    task_id,
                    attempt_id,
                    200,
                    self._task_json(current),
                    now,
                )
        finally:
            connection.close()

    def idempotency_lookup(self, key: str) -> dict | None:
        connection = self._connect()
        try:
            row = self._claim_row(connection, key)
            if row is None or row["response_json"] is None:
                return None
            return self._replay_row(row)
        finally:
            connection.close()

    def idempotency_finish(
        self, key: str, status: int, body: dict
    ) -> None:
        """Record a response if the business method did not already do so."""

        connection = self._connect()
        try:
            with _write_transaction(connection):
                connection.execute(
                    """
                    UPDATE idempotency
                    SET status_code = ?, response_json = ?
                    WHERE key = ? AND response_json IS NULL
                    """,
                    (
                        status,
                        canonical_json_bytes(body).decode("utf-8"),
                        key,
                    ),
                )
        finally:
            connection.close()

    def idempotency_abort_unbound(self, key: str) -> None:
        """Release a key whose request produced no committed business state.

        Bound pending records are retained for reconciliation and replay, and
        completed records are immutable.
        """

        connection = self._connect()
        try:
            with _write_transaction(connection):
                connection.execute(
                    """
                    DELETE FROM idempotency
                    WHERE key = ? AND response_json IS NULL
                      AND task_id IS NULL AND owner = ?
                    """,
                    (key, self.run_id),
                )
        finally:
            connection.close()


def _valid_result_layout(parts: list[str]) -> bool:
    return (
        len(parts) == 3
        and parts[0] == "results"
        and _is_hex32(parts[1])
        and _is_hex32(parts[2])
    )


def init_demo(
    root: Path,
    *,
    clock: Callable[[], datetime] | None = None,
    lease_ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
) -> str:
    """Create one synthetic workspace and its initial cached snapshot."""

    root_path = Path(root)
    workspace_id = _catalog().init_demo(root_path)
    workbench = Workbench(
        root_path,
        workspace_id,
        clock=clock,
        lease_ttl_seconds=lease_ttl_seconds,
    )
    workbench.create()
    try:
        workbench.refresh()
    finally:
        workbench.close()
    return workspace_id


def open_workspace(
    root: Path,
    *,
    clock: Callable[[], datetime] | None = None,
    lease_ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
) -> Workbench:
    """Open an initialized workspace without contacting the catalog source."""

    root_path = Path(root)
    workspace_id = _catalog().open_workspace(root_path)
    workbench = Workbench(
        root_path,
        workspace_id,
        clock=clock,
        lease_ttl_seconds=lease_ttl_seconds,
    )
    try:
        workbench.prepare()
        workbench.reconcile()
    except sqlite3.Error as exc:
        raise ValueError("state database unavailable") from exc
    return workbench


def _inspect_existing_state(
    connection: sqlite3.Connection, expected_workspace_id: str
) -> list[str]:
    """Check the shared P1 identity/version/required-column contract."""

    tables = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM main.sqlite_schema WHERE type = 'table'"
        )
    }
    columns_by_table: dict[str, set[str]] = {}
    for name, required in _V1_REQUIRED_SCHEMA.items():
        if name not in tables:
            raise ValueError("incomplete schema")
        columns = {
            row["name"]
            for row in connection.execute(
                f'PRAGMA main.table_info("{name}")'
            )
        }
        if not required <= columns:
            raise ValueError("incomplete schema")
        columns_by_table[name] = columns
    rows = connection.execute(
        "SELECT key, value FROM main.meta "
        "WHERE key IN ('workspace_id', 'schema_version')"
    ).fetchall()
    stored = {row["key"]: row["value"] for row in rows}
    if stored.get("workspace_id") != expected_workspace_id:
        raise ValueError("workspace mismatch")
    if stored.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported schema version")
    return sorted(
        {"attempt_id", "owner", "task_id"}
        - columns_by_table["idempotency"]
    )


def _required_schema_sha256() -> str:
    value = {
        name: sorted(columns) for name, columns in _V1_REQUIRED_SCHEMA.items()
    }
    payload = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ).encode("ascii") + b"\n"
    return hashlib.sha256(payload).hexdigest()


def probe_recovery_readiness(root: str | Path) -> dict[str, Any]:
    """Read one P1 workspace snapshot without preparing or migrating it."""

    root_path = Path(root)
    try:
        workspace_id = _catalog().open_workspace(root_path)
    except FileNotFoundError:
        raise RecoveryReadinessError("state_missing") from None
    except NotADirectoryError:
        raise RecoveryReadinessError("state_invalid") from None
    except PermissionError:
        raise RecoveryReadinessError("state_unavailable") from None
    except ValueError:
        raise RecoveryReadinessError("state_invalid") from None
    except OSError:
        raise RecoveryReadinessError("state_unavailable") from None

    database = root_path / "state" / DB_FILE_NAME
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = database.with_name(database.name + suffix)
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            if suffix:
                continue
            raise RecoveryReadinessError("state_missing") from None
        except NotADirectoryError:
            raise RecoveryReadinessError("state_invalid") from None
        except PermissionError:
            raise RecoveryReadinessError("state_unavailable") from None
        except OSError:
            raise RecoveryReadinessError("state_unavailable") from None
        try:
            Workbench._validate_state_file(path)
        except ValueError:
            raise RecoveryReadinessError("state_invalid") from None
        if info.st_ino == 0:
            raise RecoveryReadinessError("state_invalid")

    connection: sqlite3.Connection | None = None
    try:
        # Always use an ordinary read-only connection so SQLite sees commits
        # that may reach the WAL after the side-file checks above. immutable=1
        # could otherwise suppress the WAL and produce a stale observation.
        connection = sqlite3.connect(
            database.as_uri() + "?mode=ro",
            uri=True,
            timeout=10.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN DEFERRED")
        missing_compat_columns = _inspect_existing_state(
            connection, workspace_id
        )
        connection.execute("COMMIT")
    except ValueError:
        if connection is not None and connection.in_transaction:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise RecoveryReadinessError("state_invalid") from None
    except sqlite3.Error as exc:
        if connection is not None and connection.in_transaction:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        code = getattr(exc, "sqlite_errorcode", None)
        base = code & 0xFF if isinstance(code, int) else None
        if base in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise RecoveryReadinessError("busy") from None
        if base in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
            raise RecoveryReadinessError("state_invalid") from None
        raise RecoveryReadinessError("state_unavailable") from None
    except OSError:
        if connection is not None and connection.in_transaction:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise RecoveryReadinessError("state_unavailable") from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    return {
        "store_id": workspace_id,
        "store_schema_version": int(SCHEMA_VERSION),
        "required_schema_sha256": _required_schema_sha256(),
        "missing_compat_columns": missing_compat_columns,
    }
