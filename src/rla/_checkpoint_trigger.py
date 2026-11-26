"""One-shot checkpoint verification triggers with a local SQLite ledger.

``checkpoint-trigger init`` binds one existing portable P2 checkpoint to one
exclusively created control directory. ``checkpoint-trigger tick`` handles one
explicit UTC slot at a time. ``checkpoint-trigger due`` evaluates one wake
against a bounded schedule. Both call the frozen
``_intake_recovery.verify_checkpoint`` reader when a new slot needs it.
Nothing here schedules, loops, opens the source library, or executes arbitrary
commands.

Binding and ledger
------------------

The control directory contains one exclusively created ``binding.json`` and
one ordinary main database, ``trigger.sqlite3``. ``init`` is the only creation
entry. It admits the new location, verifies the selected checkpoint, creates
the directory, writes the binding exclusively, creates the database
exclusively, writes the ledger metadata, and then reads both back with the
same loader ``tick`` uses.

``binding.json`` holds the immutable binding in canonical JSON. It records
``kind``, ``schema_version``, ``trigger_id``, the absolute ``control_path``,
the absolute ``checkpoint_path``, ``checkpoint_sha256`` and ``workspace_id``.
The SQLite ``meta`` table records only the ledger ``kind``, the ledger
``schema_version`` and the SHA-256 of the exact binding file bytes. The
attempts table records only append-only receipts. There is no second copy of
the checkpoint identity in SQLite.

A reopen never creates a binding or a database. Before any SQLite call, it
checks the control directory and its ancestors, rejects any P1/P2 reserved
marker ancestor, reads ``binding.json`` through the shared ordinary-file,
bounded-read boundary, requires canonical bytes and validated path text,
requires the stored control path to match the reopened path, requires the
control directory and checkpoint not to contain each other, and only then
checks the main database and its ``-wal``/``-shm``/``-journal`` side files
with the shared plain-file boundary. Links, reparse points, multiply linked
files and non-regular files are refused. Side files are neither deleted nor
rewritten. A side file that disappears during inspection is treated as normal
contention, while a missing main database is still rejected. A moved control
directory is a fixed rejection. A caller that needs another location or
checkpoint starts from a new control directory and a new binding.

After opening SQLite with ``mode=rw``, every tick begins one
``BEGIN IMMEDIATE`` transaction, checks the fixed tables, checks the metadata
version and compares the stored binding digest with the digest just read from
``binding.json``, and only then queries state. Rows are appended in commit
order and the latest row is the current state. A latest ``verified`` row means
the trigger is active. A latest ``failed`` row means it is paused and that
row's receipt digest is the retry credential. ``last_slot`` is the latest
row's slot. Each tick reads only the requested ``(slot, retry_of)`` row and
the latest row. Older history is neither rescanned nor capped.

Canonical documents
-------------------

``init`` and ``tick`` outputs are canonical JSON documents on stdout. They use
UTF-8, sorted keys, two-space indentation, ASCII escapes, ``allow_nan=False``
and one trailing LF. A receipt's ``receipt_sha256`` is the SHA-256 of the
canonical body with the ``receipt_sha256`` field removed. The complete receipt
is stored as those exact bytes and replayed byte for byte with its original
exit code, even when the trigger is paused or has advanced to a later slot.

Tick semantics
--------------

The unique request key is ``(slot, retry_of)``. The first attempt of a slot
uses the fixed empty ``retry_of`` sentinel. An already committed key replays
its stored receipt before any clock, pause or checkpoint check. A future slot
returns ``not_due``. An unhit slot older than the latest committed slot
returns ``obsolete``. Neither is recorded. A due and newer slot is verified
only when the trigger is active. A new due slot while paused returns
``paused`` without reading the checkpoint or appending a row.

All decisions and the checkpoint read run inside a single ``BEGIN IMMEDIATE``
transaction. That transaction commits the receipt, so a successful
verification or one of the two fixed checkpoint rejections is atomic with the
state change. A ``checkpoint_changed`` or ``checkpoint_invalid`` result
commits a failure receipt, which is also the pause state. Only an explicit
``--retry-of`` equal to the latest failed receipt digest for that same failed
slot may execute again. Every other retry request is refused before any
checkpoint read. A successful retry appends a verified row and lifts the
pause. A failed retry appends a new failure receipt with a new digest, so two
identical diagnostics stay distinguishable. Reusing an older ``retry-of``
only replays that request's committed receipt. It is never a credential for
another execution.

Each request key commits at most one receipt. A process that exits or fails
before commit leaves no receipt for that key, so resending the identical
command may verify again. A committed key is never verified again.

Failure codes (``TriggerError.code``)
-------------------------------------

``usage_error``           Invalid argument form, path text or slot text.
``state_missing``         The control directory or its main database is gone.
``state_exists``          ``init`` found the requested control path already.
``state_invalid``         Unsafe or inconsistent control directory, binding,
                          database, schema, metadata or selected receipt row.
``retry_invalid``         No current failed receipt matches the slot and
                          ``--retry-of`` digest.
``checkpoint_changed``    The checkpoint manifest digest differs.
``checkpoint_invalid``    The checkpoint layout, manifest, snapshot or bytes
                          are malformed or inconsistent.
``ledger_error``          A ledger read or write could not be completed.
``output_error``          A result document could not be serialized.

``TriggerError.exit_code`` is the CLI exit code. ``2`` is a usage error, ``3``
is a state, retry or checkpoint rejection, and ``4`` is a ledger or output
failure. A stored failure receipt uses exit code ``3``. ``busy`` and
``paused`` documents use ``1``. ``verified``, ``not_due`` and ``obsolete``
documents use ``0``. ``busy`` means the bounded SQLite lock wait expired and
the identical command may be sent again.

SQLite failures are classified before they reach a caller. Busy and locked
results are resendable. A non-database or corrupt ledger is a fixed control
state rejection. A write or commit failure such as a read-only, full or I/O
error is a ledger failure with exit code ``4`` and is rolled back.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Callable

from . import _files
from . import _intake_recovery as _recovery
from . import _intake_state_compat as _state_compat

LEDGER_KIND = "rla_checkpoint_trigger_ledger"
RECEIPT_KIND = "rla_checkpoint_trigger_receipt"
BINDING_KIND = "rla_checkpoint_trigger_binding"
LEDGER_VERSION = 1
RECEIPT_SCHEMA_VERSION = 1
BINDING_SCHEMA_VERSION = 1

BINDING_NAME = "binding.json"
STATE_DB_NAME = "trigger.sqlite3"
INITIAL_RETRY = ""
BUSY_TIMEOUT_SECONDS = 2.0
# The binding holds the control path (at most MAX_LOCATION_CHARS), the
# checkpoint path (at most _import.MAX_PATH_CHARS) and the workspace identity.
# Canonical JSON escapes one code point with at most 12 bytes, so this bound
# covers every binding the init admission rules can produce.
MAX_BINDING_BYTES = (
    12
    * (
        _recovery.MAX_LOCATION_CHARS
        + _recovery._import.MAX_PATH_CHARS
        + _recovery.MAX_WORKSPACE_ID_CHARS
    )
    + 4096
)
MAX_RECEIPT_BYTES = 256 * 1024
_MAX_ATTEMPT = 2**63 - 2

_META_KEYS = frozenset({"kind", "schema_version", "binding_sha256"})
_BINDING_KEYS = frozenset(
    {
        "kind",
        "schema_version",
        "trigger_id",
        "control_path",
        "checkpoint_path",
        "checkpoint_sha256",
        "workspace_id",
    }
)
_COMMON_RECEIPT_KEYS = frozenset(
    {
        "kind",
        "schema_version",
        "trigger_id",
        "slot",
        "attempt",
        "checkpoint_sha256",
        "status",
        "receipt_sha256",
    }
)
_VERIFIED_RECEIPT_KEYS = _COMMON_RECEIPT_KEYS | {"verification"}
_FAILED_RECEIPT_KEYS = _COMMON_RECEIPT_KEYS | {"diagnostic"}
_VERIFICATION_KEYS = frozenset(
    {"workspace_id", "checkpoint_schema_version", "counts"}
)
_FAILURE_CODES = frozenset({"checkpoint_changed", "checkpoint_invalid"})

_SLOT_RE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})"
    r"T([0-9]{2}):([0-9]{2}):([0-9]{2})Z"
)
_HEX_RE = re.compile(r"[0-9a-f]{64}")
_TRIGGER_ID_RE = re.compile(r"[0-9a-f]{32}")
_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_SQLITE_BUSY = 5
_SQLITE_LOCKED = 6
_SQLITE_CORRUPT = 11
_SQLITE_NOTADB = 26
_ROW_COLUMNS = (
    "SELECT id, slot, retry_of, attempt, receipt_sha256, "
    "receipt_json, exit_code, status FROM attempts"
)


class TriggerError(Exception):
    """One fixed trigger failure; ``code`` is safe for CLI diagnostics."""

    def __init__(self, code: str, exit_code: int = 3) -> None:
        super().__init__(code)
        self.code = code
        self.exit_code = exit_code


@dataclasses.dataclass(frozen=True)
class TriggerOutput:
    """One canonical stdout document and its CLI exit code."""

    payload: bytes
    exit_code: int


@dataclasses.dataclass(frozen=True)
class _Receipt:
    payload: bytes
    exit_code: int
    status: str
    sha256: str


@dataclasses.dataclass(frozen=True)
class _Row:
    slot: str
    retry_of: str
    attempt: int
    receipt_sha256: str
    payload: bytes
    exit_code: int
    status: str


# ---------------------------------------------------------------------------
# Canonical documents and small validators
# ---------------------------------------------------------------------------


def _canonical_document(value: object) -> bytes:
    text = (
        json.dumps(
            value,
            ensure_ascii=True,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    return text.encode("utf-8")


def _document_output(value: object) -> bytes:
    try:
        return _canonical_document(value)
    except (TypeError, ValueError, RecursionError):
        raise TriggerError("output_error", 4) from None


def _status_output(
    status: str, exit_code: int, **fields: object
) -> TriggerOutput:
    document = {"status": status}
    document.update(fields)
    return TriggerOutput(_document_output(document), exit_code)


def _busy_output() -> TriggerOutput:
    return _status_output("busy", 1)


def _is_busy(exc: sqlite3.Error) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int):
        return (code & 0xFF) in {_SQLITE_BUSY, _SQLITE_LOCKED}
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def _sqlite_failure(exc: sqlite3.Error, *, write: bool) -> TriggerOutput:
    if _is_busy(exc):
        return _busy_output()
    code = getattr(exc, "sqlite_errorcode", None)
    base = code & 0xFF if isinstance(code, int) else None
    if base in {_SQLITE_CORRUPT, _SQLITE_NOTADB}:
        raise TriggerError("state_invalid", 3)
    if write:
        raise TriggerError("ledger_error", 4)
    raise TriggerError("state_invalid", 3)


def _rollback(connection: sqlite3.Connection) -> None:
    try:
        connection.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def _safe_code(value: object, fallback: str) -> str:
    if isinstance(value, str) and _CODE_RE.fullmatch(value) is not None:
        return value
    return fallback


def _sha256_text(value: object, exit_code: int) -> str:
    if not isinstance(value, str) or _HEX_RE.fullmatch(value) is None:
        raise TriggerError("usage_error", exit_code)
    return value


def _slot_datetime(value: object) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    match = _SLOT_RE.fullmatch(value)
    if match is None:
        return None
    try:
        return dt.datetime(
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
            int(match.group(4)),
            int(match.group(5)),
            int(match.group(6)),
            tzinfo=dt.timezone.utc,
        )
    except ValueError:
        return None


def _parse_slot(value: object) -> tuple[str, dt.datetime]:
    slot_time = _slot_datetime(value)
    if slot_time is None:
        raise TriggerError("usage_error", 2)
    return value, slot_time


def _now(clock: Callable[[], dt.datetime] | None) -> dt.datetime:
    value = (clock or _utc_now)()
    if not isinstance(value, dt.datetime):
        raise TypeError("clock must return datetime")
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _path_text(value: object, code: str) -> str:
    try:
        return _recovery._path_text(value, code)
    except _recovery.RecoveryError as exc:
        if exc.code == "usage_error" or code == "usage_error":
            raise TriggerError("usage_error", 2) from None
        raise TriggerError(code, 3) from None


# ---------------------------------------------------------------------------
# Binding file
# ---------------------------------------------------------------------------


def _binding_output(binding: dict) -> bytes:
    try:
        payload = _canonical_document(binding)
    except (TypeError, ValueError, RecursionError):
        raise TriggerError("ledger_error", 4) from None
    if len(payload) > MAX_BINDING_BYTES:
        raise TriggerError("ledger_error", 4)
    return payload


def _read_binding(
    state_path: str, *, compatibility_probe: bool = False
) -> tuple[bytes, dict]:
    """Read and validate the immutable binding before any SQLite call."""

    binding_path = os.path.join(state_path, BINDING_NAME)
    try:
        payload = _recovery._import._read_bytes(
            binding_path, MAX_BINDING_BYTES, "state_invalid"
        )
    except _recovery._import.ImportFailure as exc:
        if compatibility_probe:
            cause = exc
            while cause is not None:
                if isinstance(cause, FileNotFoundError):
                    raise TriggerError("state_missing", 3) from None
                if isinstance(cause, OSError):
                    raise TriggerError("state_unavailable", 3) from None
                cause = cause.__cause__
        raise TriggerError("state_invalid", 3) from None
    try:
        value = _recovery._decode_json(
            payload, "state_invalid", MAX_BINDING_BYTES
        )
        canonical = _canonical_document(value)
    except _recovery.RecoveryError:
        raise TriggerError("state_invalid", 3) from None
    except (TypeError, ValueError, RecursionError):
        raise TriggerError("state_invalid", 3) from None
    if canonical != payload or set(value) != _BINDING_KEYS:
        raise TriggerError("state_invalid", 3)
    if value["kind"] != BINDING_KIND:
        raise TriggerError("state_invalid", 3)
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != BINDING_SCHEMA_VERSION
    ):
        raise TriggerError("state_invalid", 3)
    if (
        not isinstance(value["trigger_id"], str)
        or _TRIGGER_ID_RE.fullmatch(value["trigger_id"]) is None
    ):
        raise TriggerError("state_invalid", 3)
    if (
        not isinstance(value["checkpoint_sha256"], str)
        or _HEX_RE.fullmatch(value["checkpoint_sha256"]) is None
    ):
        raise TriggerError("state_invalid", 3)
    try:
        _recovery._text(
            value["workspace_id"],
            "state_invalid",
            limit=_recovery.MAX_WORKSPACE_ID_CHARS,
        )
        control_path = _recovery._path_text(
            value["control_path"], "state_invalid"
        )
        checkpoint_path = _recovery._path_text(
            value["checkpoint_path"], "state_invalid"
        )
    except _recovery.RecoveryError:
        raise TriggerError("state_invalid", 3) from None
    # The control path keeps the limit init admission enforces. The
    # checkpoint path keeps the shared checkpoint reader's existing absolute
    # path range, so every path init accepted can be read back here.
    if (
        len(control_path) > _recovery.MAX_LOCATION_CHARS
        or os.path.normcase(control_path) != os.path.normcase(state_path)
        or _recovery._is_within(state_path, checkpoint_path)
        or _recovery._is_within(checkpoint_path, state_path)
    ):
        raise TriggerError("state_invalid", 3)
    return payload, value


def _check_reserved_ancestor(state_path: str) -> None:
    if _recovery._reserved_marker_ancestor(state_path):
        raise TriggerError("state_invalid", 3)


# ---------------------------------------------------------------------------
# Control directory and database boundary
# ---------------------------------------------------------------------------


def _validate_database_files(
    db_path: str, *, compatibility_probe: bool = False
) -> None:
    """Check the main database and its side files before SQLite opens them.

    SQLite may create or retain ``-wal``, ``-shm`` and ``-journal`` files.
    Ordinary single-link regular files are accepted and never deleted. Any
    link, reparse point, alias, directory or other non-regular entry is a
    fixed control-state rejection, so SQLite cannot follow a planted alias.
    A side file that vanishes during inspection is normal contention; a
    missing main database is a fixed rejection.
    """

    for suffix in ("", "-wal", "-shm", "-journal"):
        path = db_path + suffix
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            if not suffix:
                raise TriggerError("state_missing", 3) from None
            continue
        except PermissionError:
            if compatibility_probe:
                raise TriggerError("state_unavailable", 3) from None
            raise TriggerError("state_invalid", 3) from None
        except (OSError, ValueError):
            if compatibility_probe:
                raise TriggerError("state_unavailable", 3) from None
            raise TriggerError("state_invalid", 3) from None
        try:
            _files._plain_file_stat(info)
        except _files.InputUnreadable:
            raise TriggerError("state_invalid", 3) from None


def _connect(db_path: str) -> sqlite3.Connection:
    try:
        uri = Path(db_path).as_uri() + "?mode=rw"
        connection = sqlite3.connect(
            uri,
            uri=True,
            timeout=BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
        )
    except (OSError, ValueError):
        raise TriggerError("state_invalid", 3) from None
    connection.row_factory = sqlite3.Row
    connection.execute(
        "PRAGMA busy_timeout = %d" % int(BUSY_TIMEOUT_SECONDS * 1000)
    )
    return connection


def _open_existing(state_path: str) -> sqlite3.Connection:
    db_path = os.path.join(state_path, STATE_DB_NAME)
    _validate_database_files(db_path)
    return _connect(db_path)


# ---------------------------------------------------------------------------
# Ledger schema, binding digest and selected rows
# ---------------------------------------------------------------------------


def _create_schema(connection: sqlite3.Connection) -> None:
    # Individual statements keep the caller's BEGIN IMMEDIATE transaction;
    # executescript would implicitly commit before running the script.
    connection.execute(
        "CREATE TABLE meta ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE attempts ("
        "id INTEGER PRIMARY KEY, "
        "slot TEXT NOT NULL, "
        "retry_of TEXT NOT NULL, "
        "attempt INTEGER NOT NULL, "
        "receipt_sha256 TEXT NOT NULL UNIQUE, "
        "receipt_json BLOB NOT NULL, "
        "exit_code INTEGER NOT NULL, "
        "status TEXT NOT NULL, "
        "UNIQUE(slot, retry_of), "
        "UNIQUE(slot, attempt))"
    )


def _check_schema(connection: sqlite3.Connection) -> None:
    if not _state_compat.layout_matches(connection, "checkpoint_trigger"):
        raise TriggerError("state_invalid", 3)
    tables = {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    if tables != {"meta", "attempts"}:
        raise TriggerError("state_invalid", 3)
    expected = {
        "meta": {"key", "value"},
        "attempts": {
            "id",
            "slot",
            "retry_of",
            "attempt",
            "receipt_sha256",
            "receipt_json",
            "exit_code",
            "status",
        },
    }
    columns = {}
    for table, names in expected.items():
        columns[table] = {
            row["name"]: row
            for row in connection.execute(f'PRAGMA table_info("{table}")')
        }
        if set(columns[table]) != names:
            raise TriggerError("state_invalid", 3)
    if (
        columns["meta"]["key"]["pk"] != 1
        or columns["attempts"]["id"]["pk"] != 1
        or columns["attempts"]["id"]["type"] != "INTEGER"
    ):
        raise TriggerError("state_invalid", 3)


def _read_meta(connection: sqlite3.Connection) -> dict:
    rows = connection.execute("SELECT key, value FROM meta").fetchall()
    meta: dict[str, str] = {}
    for row in rows:
        key = row["key"]
        value = row["value"]
        if (
            not isinstance(key, str)
            or not isinstance(value, str)
            or key in meta
        ):
            raise TriggerError("state_invalid", 3)
        meta[key] = value
    if set(meta) != _META_KEYS:
        raise TriggerError("state_invalid", 3)
    if meta["kind"] != LEDGER_KIND:
        raise TriggerError("state_invalid", 3)
    if meta["schema_version"] != str(LEDGER_VERSION):
        raise TriggerError("state_invalid", 3)
    if _HEX_RE.fullmatch(meta["binding_sha256"]) is None:
        raise TriggerError("state_invalid", 3)
    return meta


def _load_binding(
    connection: sqlite3.Connection, binding: dict, binding_sha256: str
) -> dict:
    _check_schema(connection)
    meta = _read_meta(connection)
    if meta["binding_sha256"] != binding_sha256:
        raise TriggerError("state_invalid", 3)
    return binding


def _readonly_compatibility_state(
    state: object, *, include_latest: bool
) -> dict | TriggerOutput:
    """Check the binding and ledger in one read-only SQLite transaction."""

    state_path = _path_text(state, "usage_error")
    if len(state_path) > _recovery.MAX_LOCATION_CHARS:
        raise TriggerError("usage_error", 2)
    try:
        _recovery._import._verify_directory(state_path, "state_invalid")
    except _recovery._import.ImportFailure as exc:
        cause = exc
        while cause is not None:
            if isinstance(cause, FileNotFoundError):
                raise TriggerError("state_missing", 3) from None
            if isinstance(cause, OSError):
                raise TriggerError("state_unavailable", 3) from None
            cause = cause.__cause__
        raise TriggerError("state_invalid", 3) from None

    try:
        entries = set(os.listdir(state_path))
    except PermissionError:
        raise TriggerError("state_unavailable", 3) from None
    except OSError:
        raise TriggerError("state_unavailable", 3) from None
    allowed = {
        BINDING_NAME,
        STATE_DB_NAME,
        STATE_DB_NAME + "-wal",
        STATE_DB_NAME + "-shm",
        STATE_DB_NAME + "-journal",
    }
    if not entries.issubset(allowed):
        raise TriggerError("state_invalid", 3)
    if BINDING_NAME not in entries or STATE_DB_NAME not in entries:
        raise TriggerError("state_missing", 3)

    binding_path = os.path.join(state_path, BINDING_NAME)
    try:
        binding_info = os.lstat(binding_path)
    except FileNotFoundError:
        raise TriggerError("state_missing", 3) from None
    except PermissionError:
        raise TriggerError("state_unavailable", 3) from None
    except OSError:
        raise TriggerError("state_unavailable", 3) from None
    try:
        _files._plain_file_stat(binding_info)
    except _files.InputUnreadable:
        raise TriggerError("state_invalid", 3) from None

    _check_reserved_ancestor(state_path)
    binding_payload, binding = _read_binding(
        state_path, compatibility_probe=True
    )
    binding_sha256 = hashlib.sha256(binding_payload).hexdigest()
    database_path = os.path.join(state_path, STATE_DB_NAME)
    _validate_database_files(database_path, compatibility_probe=True)

    connection = None
    latest = None
    try:
        connection = _state_compat.open_readonly_database(
            database_path, timeout=BUSY_TIMEOUT_SECONDS
        )
        _state_compat.begin_readonly_snapshot(connection)
        _load_binding(connection, binding, binding_sha256)
        if include_latest:
            try:
                latest = _fetch_latest(connection, binding)
            except TriggerError:
                raise TriggerError("trigger_checkpoint_mismatch", 3) from None
        connection.execute("COMMIT")
    except TriggerError:
        if connection is not None:
            _rollback(connection)
        raise
    except sqlite3.Error as exc:
        if connection is not None:
            _rollback(connection)
        if _is_busy(exc):
            return _busy_output()
        code = getattr(exc, "sqlite_errorcode", None)
        base = code & 0xFF if isinstance(code, int) else None
        if base in {_SQLITE_CORRUPT, _SQLITE_NOTADB}:
            raise TriggerError("state_invalid", 3) from None
        raise TriggerError("state_unavailable", 3) from None
    except (OSError, ValueError):
        if connection is not None:
            _rollback(connection)
        raise TriggerError("state_unavailable", 3) from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    baseline = _state_compat.CHECKPOINT_TRIGGER_LAYOUT
    return {
        "binding": binding,
        "binding_sha256": binding_sha256,
        "layout_sha256": baseline.sha256,
        "latest": latest,
    }


def check_compatibility(state: object) -> TriggerOutput:
    """Read-only compatibility report; deliberately does not read receipts."""

    result = _readonly_compatibility_state(state, include_latest=False)
    if isinstance(result, TriggerOutput):
        return result
    baseline = _state_compat.CHECKPOINT_TRIGGER_LAYOUT
    return TriggerOutput(
        _document_output(
            {
                "kind": "rla_intake_state_check",
                "layout_sha256": baseline.sha256,
                "schema_version": 1,
                "status": "compatible",
                "store": baseline.store,
                "store_id": result["binding"]["trigger_id"],
                "store_schema_version": LEDGER_VERSION,
            }
        ),
        0,
    )


def probe_recovery_readiness(state: object) -> dict:
    """Return validated binding and latest-receipt evidence from one snapshot."""

    result = _readonly_compatibility_state(state, include_latest=True)
    if isinstance(result, TriggerOutput):
        raise TriggerError("busy", 1)
    binding = result["binding"]
    latest = result["latest"]
    return {
        "store_id": binding["trigger_id"],
        "store_schema_version": LEDGER_VERSION,
        "layout_sha256": result["layout_sha256"],
        "binding_sha256": result["binding_sha256"],
        "workspace_id": binding["workspace_id"],
        "checkpoint_sha256": binding["checkpoint_sha256"],
        "checkpoint_path": binding["checkpoint_path"],
        "latest_status": "none" if latest is None else latest.status,
        "latest_receipt_sha256": (
            None if latest is None else latest.receipt_sha256
        ),
    }


def _nonnegative_int(value: object) -> bool:
    return type(value) is int and value >= 0


def _valid_receipt(
    payload: object,
    binding: dict,
    *,
    slot: str,
    attempt: int,
    digest: str,
    exit_code: int,
    status: str,
) -> bool:
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_RECEIPT_BYTES:
        return False
    try:
        value = json.loads(payload.decode("utf-8"))
        if type(value) is not dict:
            return False
        if _canonical_document(value) != payload:
            return False
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        TypeError,
        ValueError,
        RecursionError,
    ):
        return False
    expected = (
        _VERIFIED_RECEIPT_KEYS if status == "verified" else _FAILED_RECEIPT_KEYS
    )
    if set(value) != expected:
        return False
    if value["kind"] != RECEIPT_KIND:
        return False
    if type(value["schema_version"]) is not int:
        return False
    if value["schema_version"] != RECEIPT_SCHEMA_VERSION:
        return False
    if value["trigger_id"] != binding["trigger_id"]:
        return False
    if value["slot"] != slot:
        return False
    if value["attempt"] != attempt:
        return False
    if value["checkpoint_sha256"] != binding["checkpoint_sha256"]:
        return False
    if value["status"] != status:
        return False
    if value["receipt_sha256"] != digest:
        return False
    body = {key: item for key, item in value.items() if key != "receipt_sha256"}
    try:
        expected_digest = hashlib.sha256(_canonical_document(body)).hexdigest()
    except (TypeError, ValueError, RecursionError):
        return False
    if expected_digest != digest:
        return False
    if status == "verified":
        if exit_code != 0:
            return False
        verification = value["verification"]
        if type(verification) is not dict:
            return False
        if set(verification) != _VERIFICATION_KEYS:
            return False
        workspace_id = verification["workspace_id"]
        if (
            not isinstance(workspace_id, str)
            or not 1 <= len(workspace_id) <= _recovery.MAX_WORKSPACE_ID_CHARS
            or workspace_id != binding["workspace_id"]
        ):
            return False
        if type(verification["checkpoint_schema_version"]) is not int:
            return False
        if verification["checkpoint_schema_version"] != 1:
            return False
        counts = verification["counts"]
        if type(counts) is not dict or set(counts) != _recovery.COUNTS_KEYS:
            return False
        if not all(_nonnegative_int(item) for item in counts.values()):
            return False
    else:
        if exit_code != 3:
            return False
        diagnostic = value["diagnostic"]
        if (
            not isinstance(diagnostic, str)
            or diagnostic not in _FAILURE_CODES
        ):
            return False
    return True


def _validate_row(row: sqlite3.Row, binding: dict) -> _Row:
    slot = row["slot"]
    retry_of = row["retry_of"]
    attempt = row["attempt"]
    digest = row["receipt_sha256"]
    payload = row["receipt_json"]
    exit_code = row["exit_code"]
    status = row["status"]
    if not isinstance(slot, str) or _slot_datetime(slot) is None:
        raise TriggerError("state_invalid", 3)
    if retry_of != INITIAL_RETRY and (
        not isinstance(retry_of, str) or _HEX_RE.fullmatch(retry_of) is None
    ):
        raise TriggerError("state_invalid", 3)
    if type(attempt) is not int or not 1 <= attempt <= _MAX_ATTEMPT:
        raise TriggerError("state_invalid", 3)
    if not isinstance(digest, str) or _HEX_RE.fullmatch(digest) is None:
        raise TriggerError("state_invalid", 3)
    if type(exit_code) is not int or exit_code not in {0, 3}:
        raise TriggerError("state_invalid", 3)
    if not isinstance(status, str) or status not in {"verified", "failed"}:
        raise TriggerError("state_invalid", 3)
    if not _valid_receipt(
        payload,
        binding,
        slot=slot,
        attempt=attempt,
        digest=digest,
        exit_code=exit_code,
        status=status,
    ):
        raise TriggerError("state_invalid", 3)
    return _Row(
        slot=slot,
        retry_of=retry_of,
        attempt=attempt,
        receipt_sha256=digest,
        payload=payload,
        exit_code=exit_code,
        status=status,
    )


def _fetch_one(
    connection: sqlite3.Connection,
    binding: dict,
    slot: str,
    retry_of: str,
) -> _Row | None:
    rows = connection.execute(
        _ROW_COLUMNS
        + " WHERE slot = ? AND retry_of = ? ORDER BY id LIMIT 2",
        (slot, retry_of),
    ).fetchall()
    if len(rows) > 1:
        raise TriggerError("state_invalid", 3)
    return None if not rows else _validate_row(rows[0], binding)


def _fetch_latest(
    connection: sqlite3.Connection, binding: dict
) -> _Row | None:
    row = connection.execute(
        _ROW_COLUMNS + " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return None if row is None else _validate_row(row, binding)


# ---------------------------------------------------------------------------
# Init
# ---------------------------------------------------------------------------


def _checkpoint_identity(
    checkpoint: object, checkpoint_sha256: object
) -> tuple[str, str, str]:
    checkpoint_path = _path_text(checkpoint, "usage_error")
    approved = _sha256_text(checkpoint_sha256, 2)
    try:
        verified = _recovery.verify_checkpoint(checkpoint_path, approved)
    except _recovery.RecoveryError as exc:
        raise TriggerError(_safe_code(exc.code, "checkpoint_invalid"), 3) from None
    if type(verified) is not dict:
        raise TriggerError("checkpoint_invalid", 3)
    if verified.get("checkpoint_sha256") != approved:
        raise TriggerError("checkpoint_invalid", 3)
    try:
        workspace_id = _recovery._text(
            verified.get("workspace_id"),
            "checkpoint_invalid",
            limit=_recovery.MAX_WORKSPACE_ID_CHARS,
        )
    except _recovery.RecoveryError:
        raise TriggerError("checkpoint_invalid", 3) from None
    return checkpoint_path, approved, workspace_id


def _insert_meta(connection: sqlite3.Connection, meta: dict) -> None:
    connection.executemany(
        "INSERT INTO meta(key, value) VALUES (?, ?)",
        sorted(meta.items()),
    )


def init_trigger(
    state: object, checkpoint: object, checkpoint_sha256: object
) -> TriggerOutput:
    """Bind one verified checkpoint to one new control directory.

    The requested control path must not exist and must not be inside the
    checkpoint or contain it. P1/P2 workspace markers and unsafe local path
    forms are rejected by the shared recovery helpers. The checkpoint is
    verified before the control directory, binding file or database is
    created. A later failure leaves the partial control directory in place
    for inspection; it is never rebuilt or overwritten.
    """

    state_path = _path_text(state, "usage_error")
    if os.path.lexists(state_path):
        raise TriggerError("state_exists", 3)
    checkpoint_path = _path_text(checkpoint, "usage_error")
    try:
        admitted = _recovery._admit_new_location(
            state_path, forbidden=(checkpoint_path,), code="output_error"
        )
    except _recovery.RecoveryError as exc:
        if exc.code == "usage_error":
            raise TriggerError("usage_error", 2) from None
        raise TriggerError("state_invalid", 3) from None
    checkpoint_path, approved, workspace_id = _checkpoint_identity(
        checkpoint_path, checkpoint_sha256
    )
    trigger_id = uuid.uuid4().hex
    binding = {
        "kind": BINDING_KIND,
        "schema_version": BINDING_SCHEMA_VERSION,
        "trigger_id": trigger_id,
        "control_path": admitted,
        "checkpoint_path": checkpoint_path,
        "checkpoint_sha256": approved,
        "workspace_id": workspace_id,
    }
    binding_payload = _binding_output(binding)
    binding_sha256 = hashlib.sha256(binding_payload).hexdigest()

    try:
        os.mkdir(admitted)
    except FileExistsError:
        raise TriggerError("state_exists", 3) from None
    except (OSError, ValueError):
        raise TriggerError("ledger_error", 4) from None
    binding_path = os.path.join(admitted, BINDING_NAME)
    try:
        _recovery._write_new_file(
            binding_path, binding_payload, partial=True
        )
    except _recovery.RecoveryError:
        raise TriggerError("ledger_error", 4) from None

    db_path = os.path.join(admitted, STATE_DB_NAME)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    flags |= getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(db_path, flags, 0o600)
        os.close(descriptor)
    except FileExistsError:
        raise TriggerError("state_exists", 3) from None
    except (OSError, ValueError):
        raise TriggerError("ledger_error", 4) from None

    connection = None
    try:
        connection = _connect(db_path)
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute("BEGIN IMMEDIATE")
        _create_schema(connection)
        _insert_meta(
            connection,
            {
                "kind": LEDGER_KIND,
                "schema_version": str(LEDGER_VERSION),
                "binding_sha256": binding_sha256,
            },
        )
        connection.execute("COMMIT")
        read_payload, read_binding = _read_binding(admitted)
        if read_payload != binding_payload:
            raise TriggerError("state_invalid", 3)
        _load_binding(connection, read_binding, binding_sha256)
    except TriggerError:
        raise TriggerError("ledger_error", 4) from None
    except (
        sqlite3.Error,
        OSError,
        ValueError,
        _recovery.RecoveryError,
        _recovery._import.ImportFailure,
    ):
        raise TriggerError("ledger_error", 4) from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    return TriggerOutput(
        _document_output(
            {
                "status": "initialized",
                "trigger_id": trigger_id,
                "ledger_version": LEDGER_VERSION,
                "checkpoint_sha256": approved,
                "workspace_id": workspace_id,
            }
        ),
        0,
    )


# ---------------------------------------------------------------------------
# Tick
# ---------------------------------------------------------------------------


def _status_document(
    binding: dict, status: str, exit_code: int, slot: str | None
) -> TriggerOutput:
    return _status_output(
        status,
        exit_code,
        trigger_id=binding["trigger_id"],
        slot=slot,
    )


def _retry_allowed(latest: _Row, slot: str, retry: str) -> bool:
    return (
        latest.status == "failed"
        and latest.slot == slot
        and latest.receipt_sha256 == retry
    )


def _verification(result: dict) -> dict:
    try:
        workspace_id = _recovery._text(
            result.get("workspace_id"),
            "checkpoint_invalid",
            limit=_recovery.MAX_WORKSPACE_ID_CHARS,
        )
        schema_version = _recovery._uint(
            result.get("checkpoint_schema_version"), "checkpoint_invalid"
        )
        raw_counts = result.get("counts")
        if (
            not isinstance(raw_counts, dict)
            or set(raw_counts) != _recovery.COUNTS_KEYS
        ):
            raise _recovery.RecoveryError("checkpoint_invalid")
        counts = {
            name: _recovery._uint(raw_counts[name], "checkpoint_invalid")
            for name in sorted(raw_counts)
        }
    except _recovery.RecoveryError:
        raise TriggerError("checkpoint_invalid", 3) from None
    if schema_version != 1:
        raise TriggerError("checkpoint_invalid", 3)
    return {
        "workspace_id": workspace_id,
        "checkpoint_schema_version": schema_version,
        "counts": counts,
    }


def _seal_receipt(body: dict, *, status: str, exit_code: int) -> _Receipt:
    try:
        digest = hashlib.sha256(_canonical_document(body)).hexdigest()
    except (TypeError, ValueError, RecursionError):
        raise TriggerError("output_error", 4) from None
    complete = dict(body)
    complete["receipt_sha256"] = digest
    return _Receipt(
        payload=_document_output(complete),
        exit_code=exit_code,
        status=status,
        sha256=digest,
    )


def _verify_receipt(binding: dict, slot: str, attempt: int) -> _Receipt:
    body = {
        "kind": RECEIPT_KIND,
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "trigger_id": binding["trigger_id"],
        "slot": slot,
        "attempt": attempt,
        "checkpoint_sha256": binding["checkpoint_sha256"],
    }
    try:
        result = _recovery.verify_checkpoint(
            binding["checkpoint_path"], binding["checkpoint_sha256"]
        )
    except _recovery.RecoveryError as exc:
        code = exc.code
        if not isinstance(code, str) or code not in _FAILURE_CODES:
            raise TriggerError(
                _safe_code(code, "checkpoint_invalid"), 3
            ) from None
        failed = dict(body)
        failed["status"] = "failed"
        failed["diagnostic"] = code
        return _seal_receipt(failed, status="failed", exit_code=3)
    if type(result) is not dict:
        raise TriggerError("checkpoint_invalid", 3)
    verified = dict(body)
    verified["status"] = "verified"
    verified["verification"] = _verification(result)
    if verified["verification"]["workspace_id"] != binding["workspace_id"]:
        raise TriggerError("checkpoint_invalid", 3)
    return _seal_receipt(verified, status="verified", exit_code=0)


def _commit_receipt(
    connection: sqlite3.Connection,
    binding: dict,
    slot: str,
    retry: str | None,
    attempt: int,
) -> TriggerOutput:
    receipt = _verify_receipt(binding, slot, attempt)
    connection.execute(
        "INSERT INTO attempts("
        "slot, retry_of, attempt, receipt_sha256, receipt_json, "
        "exit_code, status"
        ") VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            slot,
            INITIAL_RETRY if retry is None else retry,
            attempt,
            receipt.sha256,
            receipt.payload,
            receipt.exit_code,
            receipt.status,
        ),
    )
    connection.execute("COMMIT")
    return TriggerOutput(receipt.payload, receipt.exit_code)


def _run_tick(
    connection: sqlite3.Connection,
    binding: dict,
    binding_sha256: str,
    slot: str,
    slot_time: dt.datetime,
    retry: str | None,
    now: dt.datetime,
) -> TriggerOutput:
    """Run one tick inside a single BEGIN IMMEDIATE transaction.

    Reads use the binding digest, at most the requested row and the latest
    row. A status or replay result rolls back instead of committing. Checkpoint
    verification happens after the write stage begins. Either its receipt or
    its fixed failure receipt commits together with the attempt row.
    """

    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        return _sqlite_failure(exc, write=True)
    stage_write = False
    try:
        bound = _load_binding(connection, binding, binding_sha256)
        request_retry = INITIAL_RETRY if retry is None else retry
        row = _fetch_one(connection, bound, slot, request_retry)
        if row is not None:
            connection.execute("ROLLBACK")
            return TriggerOutput(row.payload, row.exit_code)
        latest = _fetch_latest(connection, bound)
        if retry is not None:
            if latest is None or not _retry_allowed(latest, slot, retry):
                raise TriggerError("retry_invalid", 3)
            stage_write = True
            return _commit_receipt(
                connection, bound, slot, retry, latest.attempt + 1
            )
        if slot_time > now:
            connection.execute("ROLLBACK")
            return _status_document(bound, "not_due", 0, slot)
        if latest is not None and slot < latest.slot:
            connection.execute("ROLLBACK")
            return _status_document(bound, "obsolete", 0, slot)
        if latest is not None and slot == latest.slot:
            raise TriggerError("state_invalid", 3)
        if latest is not None and latest.status == "failed":
            connection.execute("ROLLBACK")
            return _status_document(bound, "paused", 1, slot)
        stage_write = True
        return _commit_receipt(connection, bound, slot, None, 1)
    except sqlite3.Error as exc:
        _rollback(connection)
        return _sqlite_failure(exc, write=stage_write)
    except BaseException:
        _rollback(connection)
        raise


def tick(
    state: object,
    slot: object,
    retry_of: object = None,
    *,
    clock: Callable[[], dt.datetime] | None = None,
) -> TriggerOutput:
    """Process one explicit UTC slot against the existing control ledger.

    The clock is injectable for tests. The control path, reserved ancestors
    and binding file are checked before SQLite is opened. Every decision and
    the checkpoint read happen after acquiring ``BEGIN IMMEDIATE`` against
    committed rows, so a concurrent commit is replayed rather than repeated.
    ``busy`` results are safe to resend unchanged. A committed receipt is
    stored before its bytes are returned.
    """

    slot_text, slot_time = _parse_slot(slot)
    retry = None if retry_of is None else _sha256_text(retry_of, 2)
    now = _now(clock)
    opened = _open_state(state)
    if isinstance(opened, TriggerOutput):
        return opened
    connection, binding, binding_sha256 = opened
    try:
        return _run_tick(
            connection,
            binding,
            binding_sha256,
            slot_text,
            slot_time,
            retry,
            now,
        )
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass


def _open_state(state: object) -> tuple[sqlite3.Connection, dict, str] | TriggerOutput:
    state_path = _path_text(state, "usage_error")
    if len(state_path) > _recovery.MAX_LOCATION_CHARS:
        raise TriggerError("state_invalid", 3)
    try:
        state_path, _ = _recovery._existing_directory(state_path, "state_invalid")
    except _recovery.RecoveryError as exc:
        if not os.path.lexists(state_path):
            raise TriggerError("state_missing", 3) from None
        if exc.code == "usage_error":
            raise TriggerError("usage_error", 2) from None
        raise TriggerError("state_invalid", 3) from None

    _check_reserved_ancestor(state_path)
    binding_payload, binding = _read_binding(state_path)
    binding_sha256 = hashlib.sha256(binding_payload).hexdigest()

    try:
        connection = _open_existing(state_path)
    except sqlite3.Error as exc:
        return _sqlite_failure(exc, write=False)
    return connection, binding, binding_sha256


def due(
    state: object, start: object, every_seconds: object, slots: object,
    wake: object, *, clock: Callable[[], dt.datetime] | None = None,
) -> TriggerOutput:
    """Process one explicit wake against an existing trigger ledger."""
    _, start_time = _parse_slot(start)
    _, wake_time = _parse_slot(wake)
    if type(every_seconds) is not int or not 1 <= every_seconds <= 86400:
        raise TriggerError("usage_error", 2)
    if type(slots) is not int or not 1 <= slots <= 64:
        raise TriggerError("usage_error", 2)
    try:
        end = start_time + dt.timedelta(seconds=every_seconds * slots)
    except OverflowError:
        raise TriggerError("usage_error", 2) from None
    slot_time = None
    slot = None
    if start_time <= wake_time < end:
        offset = (wake_time - start_time) // dt.timedelta(seconds=every_seconds)
        slot_time = start_time + dt.timedelta(seconds=offset * every_seconds)
        slot = slot_time.isoformat(timespec="seconds").replace("+00:00", "Z")
    opened = _open_state(state)
    if isinstance(opened, TriggerOutput):
        return opened
    connection, binding, binding_sha256 = opened
    try:
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            return _sqlite_failure(exc, write=True)
        stage_write = False
        try:
            now = _now(clock)
            bound = _load_binding(connection, binding, binding_sha256)
            latest = _fetch_latest(connection, bound)
            if latest is not None and latest.status == "failed":
                connection.execute("ROLLBACK")
                return TriggerOutput(latest.payload, latest.exit_code)
            if slot is not None:
                row = connection.execute(
                    _ROW_COLUMNS + " WHERE slot = ? ORDER BY attempt DESC LIMIT 1",
                    (slot,),
                ).fetchone()
                if row is not None:
                    receipt = _validate_row(row, bound)
                    connection.execute("ROLLBACK")
                    return TriggerOutput(receipt.payload, receipt.exit_code)
            status = None
            if latest is not None and _slot_datetime(latest.slot) > now:
                status, code = "clock_behind", 1
            elif wake_time > now or wake_time < start_time:
                status, code = "not_due", 0
            elif now >= end:
                status, code = "window_closed", 0
            elif slot_time is not None and now >= slot_time + dt.timedelta(seconds=every_seconds):
                status, code = "missed", 0
            elif latest is not None and slot is not None and latest.slot > slot:
                status, code = "obsolete", 0
            if status is not None:
                connection.execute("ROLLBACK")
                return _status_document(bound, status, code, slot)
            # A wake outside the window has already returned not_due or
            # window_closed, so reaching the commit requires a planned slot.
            assert slot is not None
            stage_write = True
            return _commit_receipt(connection, bound, slot, None, 1)
        except sqlite3.Error as exc:
            _rollback(connection)
            return _sqlite_failure(exc, write=stage_write)
        except BaseException:
            _rollback(connection)
            raise
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            pass
