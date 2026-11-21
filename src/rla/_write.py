"""Local synthetic write-rehearsal prototype for ADR-0004.

Internal only: no CLI or public API. The module operates on one fresh,
trusted local synthetic directory created by :func:`initialize_root`. It
refuses roots without the exact marker and fixed layout, never follows links,
and never reads real user data or contacts external services.

The fixture holds one fixed object ``a``. ``a.r1.json`` is the pre-state;
``a.r2.json`` is created exclusively. Approval, lease, baseline, and the
single durable intent live under ``state/``. There is deliberately no
per-attempt log: callers receive a status and reason, while the intent and the
target/backup/restore bytes remain the durable, independently checkable
evidence.

Trust boundary: the directory and every participant are controlled by the
caller. Checks reject ordinary aliases, reparse points, hard links, remote
drives, extra entries, stale versions, and identity mismatches. They do not
defend against a hostile process racing the directory, and fsync evidence does
not prove power-loss durability.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import difflib
import hashlib
import json
import os
import re
from collections.abc import Callable

from . import _files

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover - the project targets Windows x64.
    msvcrt = None

MARKER_NAME = "synthetic.marker"
MARKER_BYTES = b"rla-synthetic-write-rehearsal-v1\n"
LOCK_NAME = "state.lock"
LOCK_BYTES = b"rla-synthetic-write-rehearsal-lock-v1\n"

OBJECT_ID = "a"
CURRENT_VERSION = "r1"
TARGET_VERSION = "r2"
R1_NAME = "a.r1.json"
R2_NAME = "a.r2.json"
NOTE_NAME = "note.handwritten.txt"
ATTACHMENT_NAME = "attachment.bin"

TARGET_DIR = "target"
BACKUP_DIR = "backup"
RESTORE_DIR = "restore"
STATE_DIR = "state"
DIR_NAMES = (TARGET_DIR, BACKUP_DIR, RESTORE_DIR, STATE_DIR)
PROTECTION_NAMES = (NOTE_NAME, ATTACHMENT_NAME)
TARGET_BEFORE = (R1_NAME, *PROTECTION_NAMES)
TARGET_AFTER = (R1_NAME, R2_NAME, *PROTECTION_NAMES)

PLAN_NAME = "plan.json"
APPROVAL_NAME = "approval.json"
DENIAL_NAME = "denial.json"
WITHDRAWAL_NAME = "withdrawal.json"
LEASES_NAME = "leases.jsonl"
BASELINE_NAME = "baseline.json"
INTENT_NAME = "intent.json"

ACTION = {
    "type": "create_version",
    "source_name": R1_NAME,
    "target_name": R2_NAME,
    "current_version": CURRENT_VERSION,
    "target_version": TARGET_VERSION,
}

PLAN_KIND = "synthetic_write_plan"
APPROVAL_KIND = "synthetic_write_approval"
DENIAL_KIND = "synthetic_write_denial"
WITHDRAWAL_KIND = "synthetic_write_withdrawal"
LEASE_KIND = "synthetic_write_lease"
BASELINE_KIND = "synthetic_write_baseline"
INTENT_KIND = "synthetic_write_intent"

STATE_ALLOWED = frozenset(
    {PLAN_NAME, APPROVAL_NAME, DENIAL_NAME, WITHDRAWAL_NAME, LEASES_NAME, BASELINE_NAME, INTENT_NAME, LOCK_NAME}
)

MAX_FILE_BYTES = 1024 * 1024
MAX_CONTENT_BYTES = 64 * 1024
MAX_PLAN_BYTES = 512 * 1024
_HEX_RE = re.compile(r"[0-9a-f]{64}")

TimeSource = dt.datetime | Callable[[], dt.datetime] | None


class RehearsalError(Exception):
    """A synthetic rehearsal precondition or evidence check failed."""

    def __init__(self, code: str, evidence: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.evidence = evidence


class _WriteError(Exception):
    """Creating or writing one evidence file failed."""

    def __init__(self, phase: str, created: bool) -> None:
        super().__init__(phase)
        self.phase = phase
        self.created = created


def _coerce_time(value: object, code: str) -> dt.datetime:
    if not isinstance(value, dt.datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise RehearsalError(code)
    return value.astimezone(dt.timezone.utc)


def _now(source: TimeSource) -> dt.datetime:
    value = source() if callable(source) else source
    if value is None:
        return dt.datetime.now(dt.timezone.utc)
    return _coerce_time(value, "invalid_clock")


def _timestamp(value: object) -> str:
    return _coerce_time(value, "invalid_clock").isoformat(timespec="seconds")


def _parse_timestamp(text: object, code: str) -> dt.datetime:
    if not isinstance(text, str):
        raise RehearsalError(code)
    try:
        value = dt.datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        raise RehearsalError(code) from exc
    return _coerce_time(value, code)


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _canonical_line(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def _parse_json(payload: bytes, code: str) -> dict:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise RehearsalError(code) from None
    if not isinstance(value, dict):
        raise RehearsalError(code)
    return value


def _decode_text(payload: bytes, code: str) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RehearsalError(code) from exc


def _encode_text(text: object, code: str) -> bytes:
    if not isinstance(text, str):
        raise RehearsalError(code)
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise RehearsalError(code) from exc


def _require_text(value: object, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RehearsalError(code)
    return value


def _require_hex(value: object, code: str) -> str:
    if not isinstance(value, str) or _HEX_RE.fullmatch(value) is None:
        raise RehearsalError(code)
    return value


def _matches(data: bytes, expected: dict) -> bool:
    return len(data) == expected["bytes"] and _digest(data) == expected["sha256"]


def _file_info(path: str, code: str) -> os.stat_result:
    try:
        info = os.lstat(path)
        _files._plain_file_stat(info)
    except (OSError, ValueError, _files.InputUnreadable) as exc:
        raise RehearsalError(code) from exc
    if info.st_size > MAX_FILE_BYTES:
        raise RehearsalError(code)
    return info


def _read_file(path: str, code: str) -> bytes:
    info = _file_info(path, code)
    try:
        stream = open(path, "rb", buffering=0)
    except (OSError, ValueError) as exc:
        raise RehearsalError(code) from exc
    try:
        try:
            handle = os.fstat(stream.fileno())
            _files._plain_file_stat(handle)
        except (OSError, _files.InputUnreadable) as exc:
            raise RehearsalError(code) from exc
        if not os.path.samestat(info, handle):
            raise RehearsalError(code)
        try:
            payload = stream.read(MAX_FILE_BYTES + 1)
        except (OSError, ValueError) as exc:
            raise RehearsalError(code) from exc
        if len(payload) > MAX_FILE_BYTES:
            raise RehearsalError(code)
        return payload
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _open_new_file(path: str):
    return open(path, "xb", buffering=0)


def _write_all(stream, payload: bytes) -> None:
    try:
        if stream.write(payload) != len(payload):
            raise _WriteError("short", True)
        stream.flush()
        os.fsync(stream.fileno())
    except _WriteError:
        raise
    except (OSError, ValueError) as exc:
        raise _WriteError("write", True) from exc


def _write_new_file(path: str, payload: bytes) -> None:
    try:
        stream = _open_new_file(path)
    except (OSError, ValueError) as exc:
        raise _WriteError("open", False) from exc
    try:
        _write_all(stream, payload)
        try:
            stream.close()
        except (OSError, ValueError) as exc:
            raise _WriteError("close", True) from exc
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _write_bytes_exclusive(path: str, payload: bytes, write_code: str, verify_code: str) -> None:
    try:
        _write_new_file(path, payload)
    except _WriteError as exc:
        raise RehearsalError(write_code) from exc
    if _read_file(path, verify_code) != payload:
        raise RehearsalError(verify_code)


def _write_json_exclusive(path: str, value: dict, write_code: str, verify_code: str) -> bytes:
    payload = _canonical(value)
    _write_bytes_exclusive(path, payload, write_code, verify_code)
    return payload


def _append_json_line(path: str, value: dict) -> None:
    payload = _canonical_line(value)
    try:
        stream = open(path, "ab", buffering=0)
    except (OSError, ValueError) as exc:
        raise _WriteError("open", False) from exc
    try:
        _write_all(stream, payload)
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    if not _read_file(path, "lease_unreadable").endswith(payload):
        raise _WriteError("verify", True)


def _directory_entries(path: str, expected: tuple[str, ...], code: str) -> list[str]:
    try:
        names = sorted(os.listdir(path))
    except OSError as exc:
        raise RehearsalError(code) from exc
    if set(names) != set(expected):
        raise RehearsalError(code)
    for name in names:
        _file_info(os.path.join(path, name), code)
    return names


def _state_path(root: str, name: str) -> str:
    return os.path.join(root, STATE_DIR, name)


def _target_path(root: str, name: str) -> str:
    return os.path.join(root, TARGET_DIR, name)


def _state_names(root: str) -> list[str]:
    path = os.path.join(root, STATE_DIR)
    try:
        names = sorted(os.listdir(path))
    except OSError as exc:
        raise RehearsalError("state_boundary") from exc
    for name in names:
        if name not in STATE_ALLOWED:
            raise RehearsalError("state_boundary")
        _file_info(os.path.join(path, name), "state_boundary")
    return names


def _open_root(root: str) -> str:
    try:
        normalized = _files._validate_root_form(root)
        _files._verify_root(normalized)
    except _files.PathUsageError as exc:
        raise RehearsalError("invalid_root") from exc

    try:
        names = sorted(os.listdir(normalized))
    except OSError as exc:
        raise RehearsalError("invalid_root") from exc
    if set(names) != {MARKER_NAME, *DIR_NAMES}:
        raise RehearsalError("root_boundary")

    marker = _read_file(os.path.join(normalized, MARKER_NAME), "invalid_marker")
    if marker != MARKER_BYTES:
        raise RehearsalError("invalid_marker")
    for name in DIR_NAMES:
        try:
            _files._directory_stat(os.path.join(normalized, name))
        except _files.PathUsageError as exc:
            raise RehearsalError("root_boundary") from exc
    return normalized


def _validated_empty_root(root: str) -> str:
    try:
        normalized = _files._validate_root_form(root)
        _files._verify_root(normalized)
    except _files.PathUsageError as exc:
        raise RehearsalError("invalid_root") from exc
    try:
        if os.listdir(normalized):
            raise RehearsalError("root_not_empty")
    except OSError as exc:
        raise RehearsalError("invalid_root") from exc
    return normalized


def _init_lock(stream, *, initialize: bool = True) -> None:
    try:
        size = os.fstat(stream.fileno()).st_size
        if size == 0:
            if not initialize:
                raise RehearsalError("state_boundary")
            os.lseek(stream.fileno(), 0, os.SEEK_SET)
            _write_all(stream, LOCK_BYTES)
        elif size != len(LOCK_BYTES):
            raise RehearsalError("state_boundary")
        os.lseek(stream.fileno(), 0, os.SEEK_SET)
        if stream.read(len(LOCK_BYTES)) != LOCK_BYTES:
            raise RehearsalError("state_boundary")
    except (OSError, _WriteError) as exc:
        raise RehearsalError("state_boundary") from exc


@contextlib.contextmanager
def _state_lock(root: str, *, create: bool = True):
    if msvcrt is None:  # pragma: no cover - project target is Windows.
        raise RehearsalError("unsupported_platform")

    _state_names(root)
    lock_path = _state_path(root, LOCK_NAME)
    if not os.path.lexists(lock_path):
        if not create:
            raise RehearsalError("state_boundary")
        try:
            _write_new_file(lock_path, LOCK_BYTES)
        except _WriteError as exc:
            if not os.path.lexists(lock_path):
                raise RehearsalError("state_boundary") from exc

    try:
        stream = open(lock_path, "r+b", buffering=0)
    except (OSError, ValueError) as exc:
        raise RehearsalError("state_boundary") from exc
    try:
        try:
            os.lseek(stream.fileno(), 0, os.SEEK_SET)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RehearsalError("state_busy") from exc
        try:
            _init_lock(stream, initialize=create)
            yield
        finally:
            try:
                os.lseek(stream.fileno(), 0, os.SEEK_SET)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _file_entry(item: object, name: str, code: str) -> dict:
    if not isinstance(item, dict) or item.get("name") != name:
        raise RehearsalError(code)
    size = item.get("bytes")
    if type(size) is not int or not 0 <= size <= MAX_CONTENT_BYTES:
        raise RehearsalError(code)
    return {"name": name, "bytes": size, "sha256": _require_hex(item.get("sha256"), code)}


def _validate_protection(value: object) -> list[dict]:
    if not isinstance(value, list) or len(value) != len(PROTECTION_NAMES):
        raise RehearsalError("plan_invalid")
    return [_file_entry(item, name, "plan_invalid") for item, name in zip(value, PROTECTION_NAMES)]


def _validate_part(value: object, name: str) -> None:
    if not isinstance(value, dict) or value.get("name") != name:
        raise RehearsalError("plan_invalid")
    payload = _encode_text(value.get("text"), "plan_invalid")
    if (
        len(payload) > MAX_CONTENT_BYTES
        or value.get("bytes") != len(payload)
        or value.get("sha256") != _digest(payload)
    ):
        raise RehearsalError("plan_invalid")


def _validate_plan(value: dict, root: str) -> dict:
    if (
        value.get("kind") != PLAN_KIND
        or value.get("schema_version") != 1
        or value.get("rehearsal_root") != root
        or value.get("marker_sha256") != _digest(MARKER_BYTES)
        or value.get("action") != ACTION
    ):
        raise RehearsalError("plan_invalid")
    obj = value.get("object")
    if not isinstance(obj, dict) or obj.get("id") != OBJECT_ID:
        raise RehearsalError("plan_invalid")
    _require_text(obj.get("owner"), "plan_invalid")
    _validate_protection(obj.get("protection"))
    _validate_part(value.get("before"), R1_NAME)
    _validate_part(value.get("after"), R2_NAME)
    if not isinstance(value.get("visible_diff"), str):
        raise RehearsalError("plan_invalid")
    return value


def _load_plan(root: str) -> tuple[dict, str]:
    path = _state_path(root, PLAN_NAME)
    if not os.path.lexists(path):
        raise RehearsalError("plan_missing")
    data = _read_file(path, "plan_unreadable")
    if len(data) > MAX_PLAN_BYTES:
        raise RehearsalError("plan_invalid")
    value = _parse_json(data, "plan_invalid")
    return _validate_plan(value, root), _digest(data)


def _load_approval(root: str) -> tuple[dict, str]:
    path = _state_path(root, APPROVAL_NAME)
    if not os.path.lexists(path):
        raise RehearsalError("approval_missing")
    data = _read_file(path, "approval_unreadable")
    value = _parse_json(data, "approval_invalid")
    if (
        value.get("kind") != APPROVAL_KIND
        or value.get("schema_version") != 1
        or value.get("status") != "active"
    ):
        raise RehearsalError("approval_invalid")
    _require_hex(value.get("plan_sha256"), "approval_invalid")
    _require_text(value.get("approver"), "approval_invalid")
    issued = _parse_timestamp(value.get("issued_at"), "approval_invalid")
    expires = _parse_timestamp(value.get("expires_at"), "approval_invalid")
    if expires <= issued:
        raise RehearsalError("approval_invalid")
    return value, _digest(data)


def _approval_for_plan(root: str, plan_sha256: str) -> tuple[dict, str]:
    if os.path.lexists(_state_path(root, DENIAL_NAME)):
        raise RehearsalError("approval_denied")
    approval, approval_sha256 = _load_approval(root)
    if approval["plan_sha256"] != plan_sha256:
        raise RehearsalError("plan_changed")
    if os.path.lexists(_state_path(root, WITHDRAWAL_NAME)):
        raise RehearsalError("approval_withdrawn")
    return approval, approval_sha256


def _require_approval(root: str, plan_sha256: str, moment: dt.datetime) -> tuple[dict, str]:
    approval, approval_sha256 = _approval_for_plan(root, plan_sha256)
    if moment >= _parse_timestamp(approval["expires_at"], "approval_invalid"):
        raise RehearsalError("approval_expired")
    return approval, approval_sha256


def _load_leases(root: str) -> list[dict]:
    path = _state_path(root, LEASES_NAME)
    if not os.path.lexists(path):
        return []
    data = _read_file(path, "lease_unreadable")
    records = []
    for line in data.splitlines():
        if not line:
            raise RehearsalError("lease_invalid")
        value = _parse_json(line, "lease_invalid")
        if value.get("kind") != LEASE_KIND or value.get("schema_version") != 1:
            raise RehearsalError("lease_invalid")
        _require_text(value.get("holder"), "lease_invalid")
        if type(value.get("generation")) is not int or value["generation"] <= 0:
            raise RehearsalError("lease_invalid")
        acquired = _parse_timestamp(value.get("acquired_at"), "lease_invalid")
        expires = _parse_timestamp(value.get("expires_at"), "lease_invalid")
        if expires <= acquired:
            raise RehearsalError("lease_invalid")
        records.append(value)
    return records


def _lease_for_holder(root: str, holder: str, generation: int) -> dict:
    records = _load_leases(root)
    if not records:
        raise RehearsalError("lease_missing")
    current = records[-1]
    if type(generation) is not int or generation <= 0:
        raise RehearsalError("invalid_generation")
    if generation < current["generation"]:
        raise RehearsalError("lease_taken_over")
    if generation > current["generation"]:
        raise RehearsalError("lease_generation")
    if holder != current["holder"]:
        raise RehearsalError("lease_holder")
    return current


def _require_lease(root: str, holder: str, generation: int, moment: dt.datetime) -> dict:
    current = _lease_for_holder(root, holder, generation)
    if moment >= _parse_timestamp(current["expires_at"], "lease_invalid"):
        raise RehearsalError("lease_expired")
    return current


def _load_baseline(root: str) -> dict:
    path = _state_path(root, BASELINE_NAME)
    if not os.path.lexists(path):
        raise RehearsalError("baseline_missing")
    value = _parse_json(_read_file(path, "baseline_unreadable"), "baseline_invalid")
    if value.get("kind") != BASELINE_KIND or value.get("schema_version") != 1:
        raise RehearsalError("baseline_invalid")
    plan_sha256 = _require_hex(value.get("plan_sha256"), "baseline_invalid")
    files = value.get("files")
    if not isinstance(files, list) or len(files) != len(TARGET_BEFORE):
        raise RehearsalError("baseline_invalid")
    found = {}
    for item in files:
        if not isinstance(item, dict):
            raise RehearsalError("baseline_invalid")
        name = item.get("name")
        if name not in TARGET_BEFORE or name in found:
            raise RehearsalError("baseline_invalid")
        entry = _file_entry(item, name, "baseline_invalid")
        found[name] = {"bytes": entry["bytes"], "sha256": entry["sha256"]}
    if set(found) != set(TARGET_BEFORE):
        raise RehearsalError("baseline_invalid")
    return {"plan_sha256": plan_sha256, "files": found}


@dataclasses.dataclass(frozen=True)
class _Authority:
    root: str
    plan: dict
    plan_sha256: str
    approval: dict
    lease: dict

    def recheck(self, now: TimeSource) -> None:
        approval, _ = _approval_for_plan(self.root, self.plan_sha256)
        lease = _lease_for_holder(
            self.root,
            self.lease["holder"],
            self.lease["generation"],
        )
        moment = _now(now)
        if moment >= _parse_timestamp(approval["expires_at"], "approval_invalid"):
            raise RehearsalError("approval_expired")
        if moment >= _parse_timestamp(lease["expires_at"], "lease_invalid"):
            raise RehearsalError("lease_expired")


def _part(name: str, payload: bytes, text: str) -> dict:
    return {"name": name, "bytes": len(payload), "sha256": _digest(payload), "text": text}


def _expected_from_plan(plan: dict) -> dict[str, dict]:
    parts = [(R1_NAME, plan["before"]), *((item["name"], item) for item in plan["object"]["protection"])]
    return {name: {"bytes": item["bytes"], "sha256": item["sha256"]} for name, item in parts}


def _file_evidence(area: str, name: str | None, expected: str | None, actual: str | None) -> dict:
    return {
        "area": area,
        "file": name,
        "expected_sha256": expected,
        "actual_sha256": actual,
    }


def _failure_fields(
    exc: RehearsalError,
    *,
    plan_sha256: str | None = None,
    approval_sha256: str | None = None,
) -> dict:
    evidence = dict(exc.evidence or {})
    if not evidence:
        return {}
    if plan_sha256 is not None:
        evidence["plan_sha256"] = plan_sha256
    if approval_sha256 is not None:
        evidence["approval_sha256"] = approval_sha256
    return {"evidence": evidence}


def _snapshot_before(root: str) -> dict[str, bytes]:
    try:
        _directory_entries(os.path.join(root, TARGET_DIR), TARGET_BEFORE, "target_boundary")
    except RehearsalError as exc:
        if exc.evidence is None:
            exc.evidence = _file_evidence("target", None, None, None)
        raise
    snapshot = {}
    for name, code in (
        (R1_NAME, "r1_unreadable"),
        (NOTE_NAME, "protection_unreadable"),
        (ATTACHMENT_NAME, "protection_unreadable"),
    ):
        try:
            snapshot[name] = _read_file(_target_path(root, name), code)
        except RehearsalError as exc:
            if exc.evidence is None:
                exc.evidence = _file_evidence("target", name, None, None)
            raise
    return snapshot


def _verify_target_against_plan(root: str, plan: dict) -> dict[str, bytes]:
    expected = _expected_from_plan(plan)
    try:
        snapshot = _snapshot_before(root)
    except RehearsalError as exc:
        name = (exc.evidence or {}).get("file")
        if name in expected:
            exc.evidence["expected_sha256"] = expected[name]["sha256"]
        raise
    for name, data in snapshot.items():
        if not _matches(data, expected[name]):
            raise RehearsalError(
                "r1_drift" if name == R1_NAME else "protection_drift",
                _file_evidence("target", name, expected[name]["sha256"], _digest(data)),
            )
    return snapshot


def _snapshot_after(root: str) -> dict[str, bytes]:
    _directory_entries(os.path.join(root, TARGET_DIR), TARGET_AFTER, "target_boundary")
    return {name: _read_file(_target_path(root, name), "control_mismatch") for name in TARGET_AFTER}


def _verify_target_after(root: str, plan: dict, baseline: dict) -> None:
    snapshot = _snapshot_after(root)
    expected = _expected_from_plan(plan)
    for name in TARGET_BEFORE:
        if not _matches(snapshot[name], baseline["files"][name]) or not _matches(snapshot[name], expected[name]):
            raise RehearsalError(
                "control_mismatch",
                _file_evidence("target", name, expected[name]["sha256"], _digest(snapshot[name])),
            )
    if not _matches(snapshot[R2_NAME], plan["after"]):
        raise RehearsalError(
            "control_mismatch",
            _file_evidence("target", R2_NAME, plan["after"]["sha256"], _digest(snapshot[R2_NAME])),
        )


def _verify_directory(path: str, expected: dict[str, dict], code: str, area: str) -> None:
    try:
        names = sorted(os.listdir(path))
    except OSError:
        raise RehearsalError(code, _file_evidence(area, None, None, None)) from None
    for name in expected:
        if name not in names:
            raise RehearsalError(
                code,
                _file_evidence(area, name, expected[name]["sha256"], None),
            )
    if set(names) != set(expected):
        raise RehearsalError(code, _file_evidence(area, None, None, None))
    for name, wanted in expected.items():
        try:
            data = _read_file(os.path.join(path, name), code)
        except RehearsalError:
            raise RehearsalError(
                code,
                _file_evidence(area, name, wanted["sha256"], None),
            ) from None
        if not _matches(data, wanted):
            raise RehearsalError(
                code,
                _file_evidence(area, name, wanted["sha256"], _digest(data)),
            )


def _verify_backup(root: str, plan: dict, plan_sha256: str) -> dict:
    baseline = _load_baseline(root)
    if baseline["plan_sha256"] != plan_sha256:
        raise RehearsalError("baseline_invalid")
    expected = _expected_from_plan(plan)
    if baseline["files"] != expected:
        raise RehearsalError("baseline_invalid")
    _verify_directory(os.path.join(root, BACKUP_DIR), expected, "backup_invalid", "backup")
    _verify_directory(os.path.join(root, RESTORE_DIR), expected, "backup_invalid", "restore")
    return baseline


def _write_verified(path: str, data: bytes, expected: dict, write_code: str, verify_code: str) -> None:
    area = os.path.basename(os.path.dirname(path))
    name = os.path.basename(path)
    if not _matches(data, expected):
        raise RehearsalError(
            "source_mismatch",
            _file_evidence(area, name, expected["sha256"], _digest(data)),
        )
    try:
        _write_new_file(path, data)
    except _WriteError as exc:
        raise RehearsalError(
            write_code,
            _file_evidence(area, name, expected["sha256"], None),
        ) from exc
    try:
        observed = _read_file(path, verify_code)
    except RehearsalError:
        raise RehearsalError(
            verify_code,
            _file_evidence(area, name, expected["sha256"], None),
        ) from None
    if not _matches(observed, expected):
        raise RehearsalError(
            verify_code,
            _file_evidence(area, name, expected["sha256"], _digest(observed)),
        )


def _visible_diff(before_text: str, after_text: str) -> str:
    return "".join(
        difflib.unified_diff(
            before_text.splitlines(keepends=True),
            after_text.splitlines(keepends=True),
            fromfile=R1_NAME,
            tofile=R2_NAME,
            lineterm="\n",
        )
    )


def _record(kind: str, **fields) -> dict:
    return {"kind": kind, "schema_version": 1, **fields}


def _result(status: str, reason: str | None = None, **extra) -> dict:
    value = {"status": status, "reason": reason}
    value.update(extra)
    return value


def _outcome(
    status: str,
    reason: str,
    plan_sha256: str,
    intent_sha256: str | None = None,
    **extra,
) -> dict:
    return _result(
        status,
        reason,
        plan_sha256=plan_sha256,
        intent_sha256=intent_sha256,
        **extra,
    )


def initialize_root(
    root: str,
    *,
    r1_content: bytes,
    note_content: bytes,
    attachment_content: bytes,
) -> str:
    """Create the fixed synthetic fixture in one empty trusted directory."""

    normalized = _validated_empty_root(root)
    for payload in (r1_content, note_content, attachment_content):
        if not isinstance(payload, bytes) or len(payload) > MAX_CONTENT_BYTES:
            raise RehearsalError("invalid_content")
    _decode_text(r1_content, "invalid_content")

    try:
        _write_new_file(os.path.join(normalized, MARKER_NAME), MARKER_BYTES)
        for name in DIR_NAMES:
            os.mkdir(os.path.join(normalized, name))
        for name, payload in (
            (R1_NAME, r1_content),
            (NOTE_NAME, note_content),
            (ATTACHMENT_NAME, attachment_content),
        ):
            _write_new_file(os.path.join(normalized, TARGET_DIR, name), payload)
    except (OSError, _WriteError) as exc:
        raise RehearsalError("initialize_failed") from exc
    return _open_root(normalized)


def freeze_plan(root: str, output_content: bytes, *, owner: str = "synthetic-owner") -> dict:
    """Freeze and store the exact reviewable plan bytes and their digest."""

    normalized = _open_root(root)
    _require_text(owner, "invalid_owner")
    if (
        not isinstance(output_content, bytes)
        or not output_content
        or len(output_content) > MAX_CONTENT_BYTES
    ):
        raise RehearsalError("invalid_content")

    with _state_lock(normalized):
        if os.path.lexists(_state_path(normalized, PLAN_NAME)):
            raise RehearsalError("plan_exists")
        snapshot = _snapshot_before(normalized)
        before = snapshot[R1_NAME]
        if len(before) > MAX_CONTENT_BYTES or any(
            len(snapshot[name]) > MAX_CONTENT_BYTES for name in PROTECTION_NAMES
        ):
            raise RehearsalError("plan_too_large")
        if before == output_content:
            raise RehearsalError("no_change")

        before_text = _decode_text(before, "r1_not_text")
        after_text = _decode_text(output_content, "output_not_text")
        protection = [
            {"name": name, "bytes": len(snapshot[name]), "sha256": _digest(snapshot[name])}
            for name in PROTECTION_NAMES
        ]
        plan = {
            "kind": PLAN_KIND,
            "schema_version": 1,
            "rehearsal_root": normalized,
            "marker_sha256": _digest(MARKER_BYTES),
            "object": {"id": OBJECT_ID, "owner": owner, "protection": protection},
            "action": ACTION,
            "before": _part(R1_NAME, before, before_text),
            "after": _part(R2_NAME, output_content, after_text),
            "visible_diff": _visible_diff(before_text, after_text),
        }
        _validate_plan(plan, normalized)
        plan_bytes = _canonical(plan)
        if len(plan_bytes) > MAX_PLAN_BYTES:
            raise RehearsalError("plan_too_large")
        _write_bytes_exclusive(
            _state_path(normalized, PLAN_NAME),
            plan_bytes,
            "plan_write_failed",
            "plan_verify_failed",
        )
    return {
        "plan": plan,
        "plan_bytes": plan_bytes,
        "plan_sha256": _digest(plan_bytes),
    }


def approve(
    root: str,
    *,
    approver: str,
    expected_plan_sha256: str,
    expires_at: dt.datetime,
    now: TimeSource = None,
) -> dict:
    """Record one active approval bound to the caller-confirmed plan digest."""

    normalized = _open_root(root)
    _require_text(approver, "invalid_approver")

    with _state_lock(normalized):
        expires = _coerce_time(expires_at, "invalid_expiry")
        if os.path.lexists(_state_path(normalized, DENIAL_NAME)):
            raise RehearsalError("approval_denied")
        if os.path.lexists(_state_path(normalized, APPROVAL_NAME)) or os.path.lexists(
            _state_path(normalized, WITHDRAWAL_NAME)
        ):
            raise RehearsalError("approval_exists")
        _, plan_sha256 = _load_plan(normalized)
        if plan_sha256 != expected_plan_sha256:
            raise RehearsalError("plan_changed")
        issued = _now(now)
        if expires <= issued:
            raise RehearsalError("approval_expired")
        record = _record(
            APPROVAL_KIND,
            plan_sha256=plan_sha256,
            approver=approver,
            issued_at=_timestamp(issued),
            expires_at=_timestamp(expires),
            status="active",
        )
        _write_json_exclusive(
            _state_path(normalized, APPROVAL_NAME),
            record,
            "approval_write_failed",
            "approval_verify_failed",
        )
    return record


def deny_plan(
    root: str,
    *,
    actor: str,
    reason: str,
    expected_plan_sha256: str,
    now: TimeSource = None,
) -> dict:
    """Record an explicit synthetic denial for the caller-confirmed plan."""

    normalized = _open_root(root)
    _require_text(actor, "invalid_approver")
    _require_text(reason, "invalid_reason")

    with _state_lock(normalized):
        if os.path.lexists(_state_path(normalized, DENIAL_NAME)):
            raise RehearsalError("approval_denied")
        if os.path.lexists(_state_path(normalized, APPROVAL_NAME)) or os.path.lexists(
            _state_path(normalized, WITHDRAWAL_NAME)
        ):
            raise RehearsalError("approval_decided")
        _, plan_sha256 = _load_plan(normalized)
        if plan_sha256 != expected_plan_sha256:
            raise RehearsalError("plan_changed")
        moment = _now(now)
        record = _record(
            DENIAL_KIND,
            plan_sha256=plan_sha256,
            actor=actor,
            reason=reason,
            denied_at=_timestamp(moment),
        )
        _write_json_exclusive(
            _state_path(normalized, DENIAL_NAME),
            record,
            "denial_write_failed",
            "denial_verify_failed",
        )
    return record


def withdraw_approval(root: str, *, actor: str, now: TimeSource = None) -> dict:
    """Withdraw the current approval without deleting its record."""

    normalized = _open_root(root)
    _require_text(actor, "invalid_approver")

    with _state_lock(normalized):
        moment = _now(now)
        if os.path.lexists(_state_path(normalized, WITHDRAWAL_NAME)):
            raise RehearsalError("already_withdrawn")
        approval, approval_sha256 = _load_approval(normalized)
        record = _record(
            WITHDRAWAL_KIND,
            plan_sha256=approval["plan_sha256"],
            approval_sha256=approval_sha256,
            actor=actor,
            withdrawn_at=_timestamp(moment),
        )
        _write_json_exclusive(
            _state_path(normalized, WITHDRAWAL_NAME),
            record,
            "withdrawal_write_failed",
            "withdrawal_verify_failed",
        )
    return record


def acquire_lease(
    root: str,
    *,
    holder: str,
    generation: int,
    ttl_seconds: int,
    now: TimeSource = None,
    takeover: bool = False,
) -> dict:
    """Append a lease record; takeover requires a newer generation."""

    normalized = _open_root(root)
    _require_text(holder, "invalid_holder")
    if type(generation) is not int or generation <= 0:
        raise RehearsalError("invalid_generation")
    if type(ttl_seconds) is not int or ttl_seconds <= 0:
        raise RehearsalError("invalid_ttl")

    with _state_lock(normalized):
        moment = _now(now)
        records = _load_leases(normalized)
        current = records[-1] if records else None
        if current is not None:
            if generation <= current["generation"]:
                raise RehearsalError("lease_generation")
            if moment < _parse_timestamp(current["expires_at"], "lease_invalid") and not takeover:
                raise RehearsalError("lease_busy")
        record = _record(
            LEASE_KIND,
            holder=holder,
            generation=generation,
            acquired_at=_timestamp(moment),
            expires_at=_timestamp(moment + dt.timedelta(seconds=ttl_seconds)),
            takeover_of=None if current is None else current["generation"],
        )
        try:
            _append_json_line(_state_path(normalized, LEASES_NAME), record)
        except _WriteError as exc:
            raise RehearsalError("lease_write_failed") from exc
    return record


def _approval_status(root: str, plan_sha256: str, moment: dt.datetime) -> dict:
    if os.path.lexists(_state_path(root, DENIAL_NAME)):
        return {"status": "denied"}
    if not os.path.lexists(_state_path(root, APPROVAL_NAME)):
        return {"status": "missing"}
    try:
        approval, _ = _load_approval(root)
    except RehearsalError as exc:
        return {"status": exc.code}
    if approval["plan_sha256"] != plan_sha256:
        return {"status": "plan_changed"}
    if os.path.lexists(_state_path(root, WITHDRAWAL_NAME)):
        return {"status": "withdrawn"}
    if moment >= _parse_timestamp(approval["expires_at"], "approval_invalid"):
        return {"status": "expired"}
    return {
        "status": "active",
        "approver": approval["approver"],
        "expires_at": approval["expires_at"],
    }


def _lease_status(root: str, moment: dt.datetime) -> dict:
    try:
        records = _load_leases(root)
    except RehearsalError as exc:
        return {"status": exc.code}
    if not records:
        return {"status": "none"}
    current = records[-1]
    status = "expired" if moment >= _parse_timestamp(current["expires_at"], "lease_invalid") else "active"
    return {
        "status": status,
        "holder": current["holder"],
        "generation": current["generation"],
        "expires_at": current["expires_at"],
        "takeover_of": current["takeover_of"],
    }


def inspect_authority(root: str, *, now: TimeSource = None) -> dict:
    """Read approval and lease status without writing any artifact."""

    normalized = _open_root(root)
    _state_names(normalized)
    moment = _now(now)
    try:
        _, plan_sha256 = _load_plan(normalized)
    except RehearsalError as exc:
        return {"plan_sha256": None, "approval": {"status": exc.code}, "lease": {"status": "none"}}
    return {
        "plan_sha256": plan_sha256,
        "approval": _approval_status(normalized, plan_sha256, moment),
        "lease": _lease_status(normalized, moment),
    }


def prepare_backup(root: str, *, now: TimeSource = None) -> dict:
    """Snapshot, back up, and restore the approved pre-state."""

    normalized = _open_root(root)
    with _state_lock(normalized):
        moment = _now(now)
        plan_sha256 = None
        approval_sha256 = None
        try:
            plan, plan_sha256 = _load_plan(normalized)
            _, approval_sha256 = _require_approval(normalized, plan_sha256, moment)
            snapshot = _verify_target_against_plan(normalized, plan)
        except RehearsalError as exc:
            return _result(
                "stopped",
                exc.code,
                plan_sha256=plan_sha256,
                **_failure_fields(
                    exc,
                    plan_sha256=plan_sha256,
                    approval_sha256=approval_sha256,
                ),
            )

        try:
            backup_entries = os.listdir(os.path.join(normalized, BACKUP_DIR))
            restore_entries = os.listdir(os.path.join(normalized, RESTORE_DIR))
        except OSError:
            return _result("stopped", "backup_boundary", plan_sha256=plan_sha256)
        if backup_entries:
            return _result("stopped", "backup_not_empty", plan_sha256=plan_sha256)
        if restore_entries:
            return _result("stopped", "restore_not_empty", plan_sha256=plan_sha256)
        if os.path.lexists(_state_path(normalized, BASELINE_NAME)):
            return _result("stopped", "already_prepared", plan_sha256=plan_sha256)

        expected = _expected_from_plan(plan)
        baseline = _record(
            BASELINE_KIND,
            plan_sha256=plan_sha256,
            created_at=_timestamp(moment),
            files=[
                {"name": name, "bytes": len(snapshot[name]), "sha256": _digest(snapshot[name])}
                for name in TARGET_BEFORE
            ],
        )
        try:
            _write_json_exclusive(
                _state_path(normalized, BASELINE_NAME), baseline, "baseline_write_failed", "baseline_verify_failed"
            )
            for name in TARGET_BEFORE:
                _write_verified(
                    os.path.join(normalized, BACKUP_DIR, name),
                    snapshot[name],
                    expected[name],
                    "backup_write_failed",
                    "backup_verify_failed",
                )
            _directory_entries(os.path.join(normalized, BACKUP_DIR), TARGET_BEFORE, "backup_boundary")
            for name in TARGET_BEFORE:
                _write_verified(
                    os.path.join(normalized, RESTORE_DIR, name),
                    _read_file(os.path.join(normalized, BACKUP_DIR, name), "backup_invalid"),
                    expected[name],
                    "restore_write_failed",
                    "restore_verify_failed",
                )
            _directory_entries(os.path.join(normalized, RESTORE_DIR), TARGET_BEFORE, "restore_boundary")
        except RehearsalError as exc:
            return _result(
                "stopped",
                exc.code,
                plan_sha256=plan_sha256,
                **_failure_fields(
                    exc,
                    plan_sha256=plan_sha256,
                    approval_sha256=approval_sha256,
                ),
            )

        return _result("prepared", None, plan_sha256=plan_sha256, baseline=baseline)


def _target_write_reason(phase: str) -> str:
    return {
        "open": "target_open_failed",
        "short": "target_short_write",
        "write": "target_write_failed",
        "close": "target_close_failure",
    }.get(phase, "target_write_failed")


def _create_target_file(path: str, payload: bytes) -> None:
    _write_new_file(path, payload)


def _reconcile_status(root: str) -> str:
    """Read-only reconciliation for a caller that already holds the lock."""

    try:
        return _reconcile_locked(root)["status"]
    except (RehearsalError, OSError, ValueError):
        return "unavailable"


def _commit_locked(
    root: str,
    holder: str,
    generation: int,
    now: TimeSource,
) -> dict:
    moment = _now(now)
    if os.path.lexists(_state_path(root, INTENT_NAME)):
        return _result(
            "refused",
            "already_claimed",
            reconcile_status=_reconcile_status(root),
        )

    try:
        plan, plan_sha256 = _load_plan(root)
        approval, approval_sha256 = _require_approval(root, plan_sha256, moment)
        lease = _require_lease(root, holder, generation, moment)
        authority = _Authority(root, plan, plan_sha256, approval, lease)
    except RehearsalError as exc:
        return _result("refused", exc.code)

    try:
        baseline = _verify_backup(root, plan, plan_sha256)
        _verify_target_against_plan(root, plan)
    except RehearsalError as exc:
        return _outcome(
            "refused",
            exc.code,
            plan_sha256,
            **_failure_fields(
                exc,
                plan_sha256=plan_sha256,
                approval_sha256=approval_sha256,
            ),
        )

    intent = _record(
        INTENT_KIND,
        plan_sha256=plan_sha256,
        approver=approval["approver"],
        lease={"holder": holder, "generation": generation},
        target={"name": R2_NAME, "bytes": plan["after"]["bytes"], "sha256": plan["after"]["sha256"]},
        created_at=_timestamp(moment),
        state="claimed",
    )
    intent_bytes = _canonical(intent)
    try:
        _write_new_file(_state_path(root, INTENT_NAME), intent_bytes)
        stored_intent = _read_file(_state_path(root, INTENT_NAME), "intent_unreadable")
    except _WriteError as exc:
        reason = "intent_close_failure" if exc.phase == "close" else "intent_write_failed"
        return _outcome("to_verify", reason, plan_sha256)
    except RehearsalError as exc:
        return _outcome("to_verify", exc.code, plan_sha256)
    if stored_intent != intent_bytes:
        return _outcome("to_verify", "intent_verify_failed", plan_sha256)
    intent_sha256 = _digest(stored_intent)

    try:
        _verify_target_against_plan(root, plan)
        target_payload = _encode_text(plan["after"]["text"], "plan_invalid")
        authority.recheck(now)
    except RehearsalError as exc:
        return _outcome(
            "refused",
            exc.code,
            plan_sha256,
            intent_sha256,
            **_failure_fields(
                exc,
                plan_sha256=plan_sha256,
                approval_sha256=approval_sha256,
            ),
        )

    try:
        _create_target_file(_target_path(root, R2_NAME), target_payload)
        actual = _read_file(_target_path(root, R2_NAME), "readback_unreadable")
    except _WriteError as exc:
        return _outcome("to_verify", _target_write_reason(exc.phase), plan_sha256, intent_sha256)
    except RehearsalError as exc:
        return _outcome("to_verify", exc.code, plan_sha256, intent_sha256)
    if not _matches(actual, plan["after"]):
        return _outcome(
            "to_verify",
            "readback_mismatch",
            plan_sha256,
            intent_sha256,
            evidence=_file_evidence(
                "target",
                R2_NAME,
                plan["after"]["sha256"],
                _digest(actual),
            ),
        )

    try:
        _verify_target_after(root, plan, baseline)
    except RehearsalError as exc:
        return _outcome(
            "to_verify",
            exc.code,
            plan_sha256,
            intent_sha256,
            **_failure_fields(
                exc,
                plan_sha256=plan_sha256,
                approval_sha256=approval_sha256,
            ),
        )
    return {
        "status": "success",
        "reason": None,
        "plan_sha256": plan_sha256,
        "intent_sha256": intent_sha256,
        "target_sha256": _digest(actual),
    }


def commit(root: str, *, holder: str, generation: int, now: TimeSource = None) -> dict:
    """Claim once and create ``a.r2.json`` if every precondition still holds."""

    normalized = _open_root(root)
    try:
        with _state_lock(normalized):
            return _commit_locked(normalized, holder, generation, now)
    except RehearsalError as exc:
        if exc.code == "state_busy":
            return _result("refused", "state_busy")
        raise


def _intent_matches(intent: dict, plan: dict, plan_sha256: str) -> bool:
    target = intent.get("target")
    return (
        intent.get("kind") == INTENT_KIND
        and intent.get("schema_version") == 1
        and intent.get("plan_sha256") == plan_sha256
        and isinstance(target, dict)
        and target.get("name") == R2_NAME
        and target.get("bytes") == plan["after"]["bytes"]
        and target.get("sha256") == plan["after"]["sha256"]
    )


def _reconciled(result: dict, status: str, reason: str | None, **extra) -> dict:
    return {**result, "status": status, "reason": reason, **extra}


def _empty_reconcile_result() -> dict:
    return {
        "status": "not_started",
        "reason": "plan_missing",
        "plan_sha256": None,
        "intent_sha256": None,
        "target": {"present": False, "bytes": None, "sha256": None},
        "checks": [],
    }


def reconcile(root: str) -> dict:
    """Read-only reconciliation serialized against writers by ``state.lock``.

    The lock is only opened when a plan exists, and it is never created here.
    Contention or a missing lock yields ``to_verify`` instead of guessing from
    bytes that a live writer may still be finishing.
    """

    normalized = _open_root(root)
    try:
        names = _state_names(normalized)
    except RehearsalError as exc:
        return _reconciled(_empty_reconcile_result(), "to_verify", exc.code)

    if PLAN_NAME not in names:
        return _empty_reconcile_result()
    try:
        with _state_lock(normalized, create=False):
            return _reconcile_locked(normalized)
    except RehearsalError as exc:
        if exc.code in ("state_busy", "state_boundary"):
            return _reconciled(_empty_reconcile_result(), "to_verify", exc.code)
        raise


def _reconcile_locked(root: str) -> dict:
    """Reconcile from durable intent and independent reads under the state lock."""

    result = _empty_reconcile_result()
    try:
        plan, plan_sha256 = _load_plan(root)
    except RehearsalError as exc:
        return _reconciled(result, "to_verify", exc.code)
    result["plan_sha256"] = plan_sha256
    approval_sha256 = None
    try:
        _, approval_sha256 = _load_approval(root)
    except RehearsalError:
        pass

    intent_present = os.path.lexists(_state_path(root, INTENT_NAME))
    intent_valid = False
    if intent_present:
        try:
            intent_bytes = _read_file(_state_path(root, INTENT_NAME), "intent_unreadable")
            if not _intent_matches(_parse_json(intent_bytes, "intent_invalid"), plan, plan_sha256):
                raise RehearsalError("intent_invalid")
            intent_valid = True
            result["intent_sha256"] = _digest(intent_bytes)
        except RehearsalError:
            pass

    target_path = _target_path(root, R2_NAME)
    target_present = os.path.lexists(target_path)
    target_data = None
    result["target"]["present"] = target_present
    if target_present:
        try:
            target_data = _read_file(target_path, "target_unreadable")
            result["target"].update(bytes=len(target_data), sha256=_digest(target_data))
        except RehearsalError:
            pass

    if not intent_present:
        if not target_present:
            return _reconciled(result, "not_written", "not_started")
        return _reconciled(result, "to_verify", "target_without_intent")
    if not intent_valid:
        return _reconciled(result, "to_verify", "intent_invalid")
    if not target_present:
        return _reconciled(result, "not_written", "target_missing")
    if target_data is None or not _matches(target_data, plan["after"]):
        return _reconciled(result, "to_verify", "target_mismatch")

    try:
        baseline = _verify_backup(root, plan, plan_sha256)
        _verify_target_after(root, plan, baseline)
    except RehearsalError as exc:
        return _reconciled(
            result,
            "to_verify",
            exc.code,
            **_failure_fields(
                exc,
                plan_sha256=plan_sha256,
                approval_sha256=approval_sha256,
            ),
        )

    result["checks"] = [{"check": name, "ok": True} for name in ("intent", "target", "controls", "backup", "restore")]
    return _reconciled(result, "success", None)
