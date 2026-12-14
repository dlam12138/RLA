"""P2 synthetic literature intake write gateway.

The gateway owns one dedicated workspace root marked by ``RLA-Intake.json``.
It keeps candidates, append-only record revisions, active pointers, frozen
plans, exact approvals, intents, a library-wide write lease, idempotency and
pause state in one short-lived SQLite database. Every real change is backed up
and restored into a separate directory, independently read back, and only the
single P0 attachment entry may publish an attachment package.

Only synthetic workspaces initialized by this module are written. The P0
attachment module refuses an ordinary ``apply`` below an intake marker unless
this gateway entered its private process-local authority context. The gateway
never reads Zotero SQLite, contacts a service, or writes outside its root.

The module also exposes a portable snapshot and a staged restore path. A
snapshot contains the complete public record bytes and package members but no
P0 plan digests, so restoring the same record bytes into a new root does not
depend on the old root identity. See :mod:`rla._intake_cli` and the recovery
module for the caller-side checkpoint/restore orchestration.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Callable

from . import _attachment_import
from . import _intake_candidate
from . import _intake_state_compat as _state_compat

MARKER_NAME = _attachment_import.INTAKE_MARKER_NAME
MARKER_KIND = _attachment_import.INTAKE_MARKER_KIND
SCHEMA_VERSION = 1
RECORD_KIND = "rla-intake-record"
PLAN_KIND = "rla-intake-plan"
BACKUP_KIND = "rla-intake-backup"
EVIDENCE_KIND = "rla-intake-evidence"
RESTORE_EVIDENCE_KIND = "rla-intake-restore-evidence"
ATTACHMENT_KIND = "rla-intake-attachment-v1"

INBOX_DIR = "Inbox"
LIBRARY_DIR = "library"
RECORDS_DIR = "records"
PACKAGES_DIR = "packages"
BACKUPS_DIR = "backups"
STATE_DIR = "state"
DB_NAME = "intake.sqlite3"
RESTORE_PLAN_NAME = "restore-plan.json"

OPERATIONS = ("create", "update", "link-attachment")
CANDIDATE_STATUSES = ("ready", "needs_review", "missing")
SOURCE_KINDS = ("pdf", "csl")
SOURCE_STATUSES = ("available", "missing")
VERSION_KINDS = (
    "unknown",
    "preprint",
    "accepted_manuscript",
    "published",
)
FIELD_KEYS = (
    "id",
    "citation-key",
    "title",
    "type",
    "DOI",
    "URL",
    "author",
    "issued.date-parts",
)
RECORD_KEYS = (
    "kind",
    "schema_version",
    "record_id",
    "revision",
    "fields",
    "doi_key",
    "version",
    "original_pdf_sha256",
    "category",
    "attachments",
    "created_at",
    "updated_at",
    "source_candidate_id",
)
ATTACHMENT_KEYS = (
    "attachment_id",
    "role",
    "sha256",
    "bytes",
    "package",
    "source_name",
)
SNAPSHOT_KEYS = (
    "workspace_id",
    "categories",
    "catalog_source",
    "candidates",
    "records",
    "active_revisions",
)
RESTORE_STATES = ("none", "staged", "in_progress", "partial", "complete", "resumed")
RESTORE_INTENT_PLAN_ID = "restore"
RESTORE_PLAN_KIND = "rla_intake_restore_plan"
PLAN_ATTEMPT_PREFIX = "attempt-"

MAX_JSON_BYTES = _attachment_import.MAX_JSON_BYTES
MAX_RECORD_BYTES = _attachment_import.MAX_JSON_BYTES
MAX_PLAN_BYTES = 8 * 1024 * 1024
MAX_CANDIDATE_BYTES = 1024 * 1024
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_ATTACHMENT_BYTES = _attachment_import.MAX_ATTACHMENT_BYTES
MAX_REASON_CHARS = 2000
MAX_HTTP_PENDING_VERIFICATIONS = 128
MAX_DOI_CHARS = 512
MAX_EDITION_CHARS = 256
MAX_NAME_CHARS = 256
LEASE_SECONDS = 300

_SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """
    CREATE TABLE candidates (
        candidate_id TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        identity_sha256 TEXT NOT NULL,
        payload TEXT NOT NULL,
        digest TEXT NOT NULL,
        created_at TEXT NOT NULL,
        stored_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE records (
        record_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        digest TEXT NOT NULL,
        record_json TEXT NOT NULL,
        category TEXT NOT NULL,
        candidate_id TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (record_id, revision)
    )
    """,
    """
    CREATE TABLE pointers (
        record_id TEXT PRIMARY KEY,
        revision INTEGER NOT NULL,
        digest TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE plans (
        plan_id TEXT PRIMARY KEY,
        seed_sha256 TEXT NOT NULL,
        operation TEXT NOT NULL,
        candidate_id TEXT,
        target TEXT,
        plan_sha256 TEXT NOT NULL,
        plan_json TEXT NOT NULL,
        status TEXT NOT NULL,
        result_json TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE approvals (
        plan_id TEXT PRIMARY KEY,
        plan_sha256 TEXT NOT NULL,
        approved_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE intents (
        plan_id TEXT PRIMARY KEY,
        request_key TEXT NOT NULL,
        plan_sha256 TEXT NOT NULL,
        state TEXT NOT NULL,
        lease_generation INTEGER,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        result_json TEXT
    )
    """,
    """
    CREATE TABLE leases (
        generation INTEGER PRIMARY KEY,
        holder TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        acquired_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        released_at TEXT
    )
    """,
    """
    CREATE TABLE request_keys (
        request_key TEXT PRIMARY KEY,
        plan_id TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX intents_request_key ON intents(request_key)",
)


class GatewayError(Exception):
    """A fixed diagnostic code; it never carries paths, contents, or text."""

    def __init__(
        self, code: str, *, partial: bool = False, evidence: Any = None
    ) -> None:
        super().__init__(code)
        self.code = code
        self.partial = bool(partial)
        self.evidence = evidence


# ---------------------------------------------------------------------------
# Small validated helpers
# ---------------------------------------------------------------------------


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value: Any, code: str) -> dt.datetime:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 64
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise GatewayError(code)
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError:
        raise GatewayError(code) from None
    if parsed.tzinfo is None:
        raise GatewayError(code)
    return parsed.astimezone(dt.timezone.utc)


def _text(value: Any, code: str, *, limit: int = 512) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > limit
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
        or _attachment_import._unpaired_surrogate(value)
    ):
        raise GatewayError(code)
    return value


def _token(value: Any, code: str, *, limit: int = 128) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= limit
        or any(not 0x21 <= ord(character) <= 0x7E for character in value)
    ):
        raise GatewayError(code)
    return value


def _hex64(value: Any, code: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise GatewayError(code)
    if any(character not in "0123456789abcdef" for character in value):
        raise GatewayError(code)
    return value


def _hex32(value: Any, code: str) -> str:
    if not isinstance(value, str) or len(value) != 32:
        raise GatewayError(code)
    if any(character not in "0123456789abcdef" for character in value):
        raise GatewayError(code)
    return value


def _uint(value: Any, code: str) -> int:
    if type(value) is not int or value < 0:
        raise GatewayError(code)
    return value


def _safe_child(value: Any, code: str) -> str:
    try:
        return _attachment_import._child(value, "usage_error")
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _compact(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (
        TypeError,
        ValueError,
        UnicodeEncodeError,
        RecursionError,
    ) as exc:
        raise GatewayError("state_invalid") from exc


def _pretty(value: Any) -> bytes:
    try:
        return (
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
    except (
        TypeError,
        ValueError,
        UnicodeEncodeError,
        RecursionError,
    ) as exc:
        raise GatewayError("state_invalid") from exc


def _json_copy(value: Any, code: str, *, limit: int = MAX_JSON_BYTES) -> Any:
    try:
        payload = _compact(value)
    except GatewayError:
        raise GatewayError(code) from None
    if len(payload) > limit:
        raise GatewayError(code)
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise GatewayError(code) from None


def _join(root: str, *parts: str) -> str:
    return _attachment_import._path_module().join(root, *parts)


def _dirname(path: str) -> str:
    return _attachment_import._path_module().dirname(path)


def _basename(path: str) -> str:
    return _attachment_import._path_module().basename(path)


def _root_argument(root: Any) -> str:
    if isinstance(root, Path):
        value = str(root)
    elif isinstance(root, os.PathLike):
        value = os.fspath(root)
    else:
        value = root
    if not isinstance(value, str):
        raise GatewayError("usage_error")
    try:
        return _attachment_import._normalize_absolute(
            value, allow_root=False, code="usage_error"
        )
    except _attachment_import.ImportFailure:
        raise GatewayError("usage_error") from None


def _path_argument(value: Any, code: str) -> str:
    if isinstance(value, Path):
        text = str(value)
    elif isinstance(value, os.PathLike):
        text = os.fspath(value)
    else:
        text = value
    if not isinstance(text, str):
        raise GatewayError(code)
    try:
        return _attachment_import._normalize_absolute(
            text, allow_root=False, code=code
        )
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None


def _record_path(root: str, record_id: str, revision: int) -> str:
    return _join(
        root,
        LIBRARY_DIR,
        RECORDS_DIR,
        record_id,
        f"r{revision}.json",
    )


def _record_dir(root: str, record_id: str) -> str:
    return _join(root, LIBRARY_DIR, RECORDS_DIR, record_id)


def _packages_root(root: str) -> str:
    return _join(root, LIBRARY_DIR, PACKAGES_DIR)


def _db_path(root: str) -> str:
    return _join(root, STATE_DIR, DB_NAME)


def _marker_path(root: str) -> str:
    return _join(root, MARKER_NAME)


def _backup_dir(root: str, plan_id: str) -> str:
    return _join(root, BACKUPS_DIR, plan_id)


def _attachment_id(record_id: str, role: str, sha256: str) -> str:
    return _digest(
        _compact(
            {
                "kind": ATTACHMENT_KIND,
                "record_id": record_id,
                "role": role,
                "sha256": sha256,
            }
        )
    )[:32]


def _package_name(record_id: str, role: str, sha256: str) -> str:
    return f"pkg-{record_id[:12]}-{role}-{sha256[:16]}"


def _validate_categories(value: Any, code: str) -> list[str]:
    if not isinstance(value, list):
        raise GatewayError(code)
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        name = _text(item, code, limit=MAX_NAME_CHARS)
        if name in seen:
            raise GatewayError(code)
        seen.add(name)
        result.append(name)
    return result


def _validate_reason_list(value: Any, code: str) -> list[str]:
    if not isinstance(value, list):
        raise GatewayError(code)
    result: list[str] = []
    for entry in value:
        if (
            not isinstance(entry, str)
            or not entry
            or len(entry) > MAX_REASON_CHARS
            or "\x00" in entry
            or _attachment_import._unpaired_surrogate(entry)
        ):
            raise GatewayError(code)
        result.append(entry)
    return result


def _validate_version(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise GatewayError(code)
    kind = value.get("kind")
    edition = value.get("edition")
    if kind not in VERSION_KINDS:
        raise GatewayError(code)
    if edition is not None:
        edition = _text(edition, code, limit=MAX_EDITION_CHARS)
    return {"kind": kind, "edition": edition}


def _validate_doi_key(value: Any, code: str) -> str | None:
    if value is None:
        return None
    text = _text(value, code, limit=MAX_DOI_CHARS)
    return text


def _validate_sha_or_none(value: Any, code: str) -> str | None:
    if value is None:
        return None
    return _hex64(value, code)


def _validate_attachment(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(ATTACHMENT_KEYS):
        raise GatewayError(code)
    role = value.get("role")
    if not isinstance(role, str) or role not in _attachment_import.ROLES:
        raise GatewayError(code)
    sha256 = _hex64(value.get("sha256"), code)
    size = _uint(value.get("bytes"), code)
    if size > MAX_ATTACHMENT_BYTES:
        raise GatewayError(code)
    record_id = _hex32(value.get("attachment_id"), code)
    package = _safe_child(value.get("package"), code)
    source_name = _safe_child(value.get("source_name"), code)
    return {
        "attachment_id": record_id,
        "role": role,
        "sha256": sha256,
        "bytes": size,
        "package": package,
        "source_name": source_name,
    }


def _validate_fields(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(FIELD_KEYS):
        raise GatewayError(code)
    return copy.deepcopy(value)


def _validate_record(
    value: Any,
    *,
    code: str,
    record_id: str | None = None,
    revision: int | None = None,
    categories: list[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(RECORD_KEYS):
        raise GatewayError(code)
    if value.get("kind") != RECORD_KIND:
        raise GatewayError(code)
    if value.get("schema_version") != SCHEMA_VERSION:
        raise GatewayError(code)
    rid = _hex32(value.get("record_id"), code)
    if record_id is not None and rid != record_id:
        raise GatewayError(code)
    rev = _uint(value.get("revision"), code)
    if rev < 1:
        raise GatewayError(code)
    if revision is not None and rev != revision:
        raise GatewayError(code)
    fields = _validate_fields(value.get("fields"), code)
    doi_key = _validate_doi_key(value.get("doi_key"), code)
    version = _validate_version(value.get("version"), code)
    original = _validate_sha_or_none(value.get("original_pdf_sha256"), code)
    category = _text(value.get("category"), code, limit=MAX_NAME_CHARS)
    if categories is not None and category not in categories:
        raise GatewayError(code)
    attachments_in = value.get("attachments")
    if not isinstance(attachments_in, list):
        raise GatewayError(code)
    attachments: list[dict[str, Any]] = []
    ids: set[str] = set()
    packages: set[str] = set()
    for entry in attachments_in:
        member = _validate_attachment(entry, code)
        if member["attachment_id"] in ids:
            raise GatewayError(code)
        ids.add(member["attachment_id"])
        if member["package"] in packages:
            raise GatewayError(code)
        packages.add(member["package"])
        if member["attachment_id"] != _attachment_id(
            rid, member["role"], member["sha256"]
        ):
            raise GatewayError(code)
        if member["package"] != _package_name(
            rid, member["role"], member["sha256"]
        ):
            raise GatewayError(code)
        attachments.append(member)
    attachments.sort(key=lambda member: (member["role"], member["attachment_id"]))
    created = _parse_iso(value.get("created_at"), code)
    updated = _parse_iso(value.get("updated_at"), code)
    if updated < created:
        raise GatewayError(code)
    source_candidate_id = value.get("source_candidate_id")
    if source_candidate_id is not None:
        _hex64(source_candidate_id, code)
    return {
        "kind": RECORD_KIND,
        "schema_version": SCHEMA_VERSION,
        "record_id": rid,
        "revision": rev,
        "fields": fields,
        "doi_key": doi_key,
        "version": version,
        "original_pdf_sha256": original,
        "category": category,
        "attachments": attachments,
        "created_at": _iso(created),
        "updated_at": _iso(updated),
        "source_candidate_id": source_candidate_id,
    }


def _validate_member_for_record(
    member: dict[str, Any], record_id: str, category: str | None = None
) -> dict[str, Any]:
    if member["attachment_id"] != _attachment_id(
        record_id, member["role"], member["sha256"]
    ):
        raise GatewayError("state_invalid")
    if member["package"] != _package_name(
        record_id, member["role"], member["sha256"]
    ):
        raise GatewayError("state_invalid")
    return member


def _changes(
    before: dict[str, Any] | None, after: dict[str, Any]
) -> list[dict[str, Any]]:
    if before is None:
        return [
            {
                "field": "record",
                "action": "create",
                "revision": after["revision"],
            }
        ]
    changes = []
    for key in (
        "fields",
        "doi_key",
        "version",
        "original_pdf_sha256",
        "category",
        "attachments",
    ):
        if before[key] != after[key]:
            changes.append(
                {
                    "field": key,
                    "before": copy.deepcopy(before[key]),
                    "after": copy.deepcopy(after[key]),
                }
            )
    return changes


# ---------------------------------------------------------------------------
# Candidate normalization and gate
# ---------------------------------------------------------------------------


def _normalize_candidate(candidate: Any) -> dict[str, Any]:
    code = "candidate_invalid"
    if not isinstance(candidate, dict):
        raise GatewayError(code)
    copied = _json_copy(candidate, code, limit=MAX_CANDIDATE_BYTES)
    candidate_id = _hex64(copied.get("candidate_id"), code)
    status = copied.get("status")
    if status not in CANDIDATE_STATUSES:
        raise GatewayError(code)

    fields_in = copied.get("fields")
    if not isinstance(fields_in, dict):
        raise GatewayError(code)
    fields = {key: copy.deepcopy(fields_in.get(key)) for key in FIELD_KEYS}

    doi_key = _validate_doi_key(copied.get("doi_key"), code)
    version = _validate_version(copied.get("version"), code)
    original = _validate_sha_or_none(copied.get("original_pdf_sha256"), code)

    sources_in = copied.get("sources")
    if not isinstance(sources_in, list):
        raise GatewayError(code)
    sources: list[dict[str, Any]] = []
    kinds: set[str] = set()
    for entry in sources_in:
        if not isinstance(entry, dict):
            raise GatewayError(code)
        kind = entry.get("kind")
        if kind not in SOURCE_KINDS or kind in kinds:
            raise GatewayError(code)
        kinds.add(kind)
        status_value = entry.get("status")
        if status_value not in SOURCE_STATUSES:
            raise GatewayError(code)
        path = entry.get("path")
        if not isinstance(path, str):
            raise GatewayError(code)
        try:
            path = _attachment_import._normalize_absolute(
                path, allow_root=False, code=code
            )
        except _attachment_import.ImportFailure:
            raise GatewayError(code) from None
        sha256 = entry.get("sha256")
        length = entry.get("bytes")
        if status_value == "available":
            sha256 = _hex64(sha256, code)
            length = _uint(length, code)
            if length > _intake_candidate.MAX_PDF_BYTES:
                raise GatewayError(code)
        else:
            if sha256 is not None or length is not None:
                raise GatewayError(code)
        sources.append(
            {
                "kind": kind,
                "path": path,
                "sha256": sha256,
                "bytes": length,
                "status": status_value,
            }
        )
    sources.sort(key=lambda entry: entry["kind"])

    categories_in = copied.get("category_candidates")
    if not isinstance(categories_in, list):
        raise GatewayError(code)
    category_candidates: list[dict[str, Any]] = []
    seen_categories: set[str] = set()
    for entry in categories_in:
        if not isinstance(entry, dict):
            raise GatewayError(code)
        name = _text(entry.get("name"), code, limit=MAX_NAME_CHARS)
        if name in seen_categories:
            continue
        seen_categories.add(name)
        labels = entry.get("matched_labels", [])
        if not isinstance(labels, list):
            raise GatewayError(code)
        for label in labels:
            _text(label, code, limit=MAX_NAME_CHARS)
        category_candidates.append(
            {"name": name, "matched_labels": list(labels)}
        )

    duplicates_in = copied.get("duplicate_candidates")
    if not isinstance(duplicates_in, list):
        raise GatewayError(code)
    duplicate_candidates: list[dict[str, Any]] = []
    for entry in duplicates_in:
        if not isinstance(entry, dict):
            raise GatewayError(code)
        _hex32(entry.get("record_id"), code)
        _uint(entry.get("revision"), code)
        if type(entry.get("priority")) is not int:
            raise GatewayError(code)
        match_kinds = entry.get("match_kinds")
        if not isinstance(match_kinds, list) or not all(
            isinstance(item, str) for item in match_kinds
        ):
            raise GatewayError(code)
        relation = entry.get("version_relation")
        if not isinstance(relation, dict):
            raise GatewayError(code)
        if relation.get("stage") not in (
            "same",
            "unknown",
            "candidate_earlier",
            "candidate_later",
        ):
            raise GatewayError(code)
        if relation.get("edition") not in ("same", "unknown", "different"):
            raise GatewayError(code)
        duplicate_candidates.append(copy.deepcopy(entry))

    review_in = copied.get("review_reasons")
    if review_in is None:
        review_in = []
    review_reasons = _validate_reason_list(review_in, code)

    blocking: list[str] | None
    if "blocking_reasons" in copied:
        blocking = _validate_reason_list(copied.get("blocking_reasons"), code)
    else:
        blocking = None

    field_differences = copied.get("field_differences", [])
    if not isinstance(field_differences, list):
        raise GatewayError(code)
    provenance = copied.get("provenance")
    if provenance is not None and not isinstance(provenance, dict):
        raise GatewayError(code)

    normalized = dict(copied)
    normalized["candidate_id"] = candidate_id
    normalized["status"] = status
    normalized["fields"] = fields
    normalized["doi_key"] = doi_key
    normalized["version"] = version
    normalized["original_pdf_sha256"] = original
    normalized["sources"] = sources
    normalized["category_candidates"] = category_candidates
    normalized["duplicate_candidates"] = duplicate_candidates
    normalized["review_reasons"] = review_reasons
    if blocking is None:
        normalized.pop("blocking_reasons", None)
    else:
        normalized["blocking_reasons"] = blocking
    normalized["field_differences"] = copy.deepcopy(field_differences)
    if provenance is not None:
        normalized["provenance"] = copy.deepcopy(provenance)
    return normalized


def _candidate_identity(candidate: dict[str, Any]) -> str:
    return _digest(
        _compact(
            {
                "kind": _intake_candidate.CANDIDATE_KIND,
                "fields": {
                    key: candidate["fields"].get(key) for key in FIELD_KEYS
                },
                "doi_key": candidate["doi_key"],
                "version": candidate["version"],
                "original_pdf_sha256": candidate["original_pdf_sha256"],
            }
        )
    )


def _candidate_evidence(candidate: dict[str, Any]) -> str:
    duplicates = []
    for entry in candidate["duplicate_candidates"]:
        duplicates.append(
            {
                "record_id": entry.get("record_id"),
                "revision": entry.get("revision"),
                "match_kinds": entry.get("match_kinds"),
                "version_relation": entry.get("version_relation"),
            }
        )
    return _digest(
        _compact(
            {
                "status": candidate["status"],
                "blocking_reasons": _candidate_blocking(candidate),
                "category_candidates": candidate["category_candidates"],
                "duplicate_candidates": duplicates,
                "review_reasons": candidate["review_reasons"],
            }
        )
    )


def _candidate_blocking(candidate: dict[str, Any]) -> list[str]:
    """Return explicit blocking reasons, deriving them for older candidates."""

    if "blocking_reasons" in candidate:
        value = candidate.get("blocking_reasons")
        if not isinstance(value, list) or not all(
            isinstance(entry, str) and entry for entry in value
        ):
            raise GatewayError("candidate_invalid")
        return list(value)
    derived: list[str] = []
    provenance = candidate.get("provenance")
    if isinstance(provenance, dict):
        doi = provenance.get("doi")
        if isinstance(doi, dict) and doi.get("conflict") is True:
            derived.append("doi_mismatch")
        csl = provenance.get("csl")
        if isinstance(csl, dict):
            status = csl.get("status")
            if status == "invalid" and csl.get("read") is not False:
                derived.append("csl_parse_error")
        pdf = provenance.get("pdf")
        if isinstance(pdf, dict) and pdf.get("signature") == "not_pdf":
            derived.append("pdf_signature_missing")
        if provenance.get("candidate_is_supplement") is True:
            derived.append("candidate_declared_supplement")
    ordered = (
        "doi_mismatch",
        "csl_parse_error",
        "pdf_signature_missing",
        "candidate_declared_supplement",
    )
    return [code for code in ordered if code in set(derived)]


def _candidate_has_content(candidate: dict[str, Any]) -> bool:
    if candidate["doi_key"] or candidate["original_pdf_sha256"]:
        return True
    return any(candidate["fields"].get(key) is not None for key in FIELD_KEYS)


def _validate_candidate_gate(candidate: dict[str, Any]) -> None:
    if candidate["status"] == "missing":
        raise GatewayError(
            "source_missing",
            evidence={
                "sources": [
                    {"kind": entry["kind"], "status": entry["status"]}
                    for entry in candidate["sources"]
                ]
            },
        )
    blocking = _candidate_blocking(candidate)
    if blocking:
        raise GatewayError(
            "candidate_blocked", evidence={"blocking_reasons": blocking}
        )
    if not _candidate_has_content(candidate):
        raise GatewayError("candidate_invalid")


def _versions_independent(
    left: dict[str, Any], right: dict[str, Any]
) -> bool:
    left_kind = left.get("kind")
    right_kind = right.get("kind")
    if (
        left_kind in VERSION_KINDS
        and right_kind in VERSION_KINDS
        and left_kind != "unknown"
        and right_kind != "unknown"
        and left_kind != right_kind
    ):
        return True
    left_edition = left.get("edition")
    right_edition = right.get("edition")
    if (
        left_edition is not None
        and right_edition is not None
        and left_edition != right_edition
    ):
        return True
    return False


def _identity_conflicts(
    candidate: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    exclude: str | None = None,
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    for record in records:
        if exclude is not None and record["record_id"] == exclude:
            continue
        same_doi = (
            candidate["doi_key"] is not None
            and record["doi_key"] is not None
            and candidate["doi_key"] == record["doi_key"]
        )
        same_pdf = (
            candidate["original_pdf_sha256"] is not None
            and record["original_pdf_sha256"] is not None
            and candidate["original_pdf_sha256"]
            == record["original_pdf_sha256"]
        )
        if not (same_doi or same_pdf):
            continue
        if _versions_independent(candidate["version"], record["version"]):
            continue
        conflicts.append(
            {"record_id": record["record_id"], "revision": record["revision"]}
        )
    return conflicts


# ---------------------------------------------------------------------------
# Metadata, marker and layout
# ---------------------------------------------------------------------------


def _read_meta_json(value: str, code: str) -> Any:
    try:
        return json.loads(value)
    except (json.JSONDecodeError, ValueError, RecursionError):
        raise GatewayError(code) from None


def _read_meta(
    conn: sqlite3.Connection, *, sqlite_error_code: str | None = "state_missing"
) -> dict[str, Any]:
    code = "state_mismatch"
    try:
        rows = {
            row["key"]: row["value"]
            for row in conn.execute("SELECT key, value FROM meta")
        }
    except sqlite3.Error:
        if sqlite_error_code is None:
            raise
        raise GatewayError(sqlite_error_code) from None
    required = {
        "schema_version",
        "workspace_id",
        "categories",
        "catalog_source",
        "catalog_source_sha256",
        "paused",
        "restore_state",
        "restore_digest",
        "restore_result",
        "created_at",
    }
    if not required.issubset(rows):
        raise GatewayError("state_missing")
    if rows["schema_version"] != str(SCHEMA_VERSION):
        raise GatewayError(code)
    workspace_id = _hex32(rows["workspace_id"], code)
    categories_value = _read_meta_json(rows["categories"], code)
    categories = _validate_categories(categories_value, code)
    source = _read_meta_json(rows["catalog_source"], code)
    if not isinstance(source, dict):
        raise GatewayError(code)
    source_digest = _hex64(rows["catalog_source_sha256"], code)
    if _digest(_compact(source)) != source_digest:
        raise GatewayError(code)
    paused_value = rows["paused"]
    if paused_value not in ("0", "1"):
        raise GatewayError(code)
    restore_state = rows["restore_state"]
    if restore_state not in RESTORE_STATES:
        raise GatewayError(code)
    restore_digest = rows["restore_digest"]
    if restore_digest:
        _hex64(restore_digest, code)
    restore_result_value = rows["restore_result"]
    restore_result = None
    if restore_result_value:
        parsed = _read_meta_json(restore_result_value, code)
        if not isinstance(parsed, dict):
            raise GatewayError(code)
        restore_result = parsed
    created_at = _parse_iso(rows["created_at"], code)
    return {
        "workspace_id": workspace_id,
        "categories": categories,
        "catalog_source": source,
        "catalog_source_sha256": source_digest,
        "paused": paused_value == "1",
        "restore_state": restore_state,
        "restore_digest": restore_digest or None,
        "restore_result": restore_result,
        "created_at": _iso(created_at),
    }


def _load_marker(root: str) -> dict[str, Any]:
    path = _marker_path(root)
    if not os.path.lexists(path):
        if os.path.lexists(_db_path(root)):
            raise GatewayError("invalid_marker")
        raise GatewayError("workspace_uninitialized")
    try:
        payload, value = _attachment_import._read_json(path, "invalid_marker")
    except _attachment_import.ImportFailure as exc:
        raise GatewayError("invalid_marker") from exc
    try:
        expected = _pretty(value)
    except GatewayError:
        raise GatewayError("invalid_marker") from None
    if payload != expected:
        raise GatewayError("invalid_marker")
    if value.get("kind") != MARKER_KIND:
        raise GatewayError("invalid_marker")
    if value.get("schema_version") != SCHEMA_VERSION:
        raise GatewayError("state_mismatch")
    _hex32(value.get("workspace_id"), "invalid_marker")
    _validate_categories(value.get("categories"), "invalid_marker")
    source = value.get("catalog_source")
    if not isinstance(source, dict):
        raise GatewayError("invalid_marker")
    digest = _hex64(value.get("catalog_source_sha256"), "invalid_marker")
    if _digest(_compact(source)) != digest:
        raise GatewayError("invalid_marker")
    _parse_iso(value.get("created_at"), "invalid_marker")
    return value


def _compatibility_import_error_code(exc: Exception) -> str:
    """Classify wrapped filesystem failures without exposing their details."""

    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, FileNotFoundError):
            return "state_missing"
        if isinstance(cause, NotADirectoryError):
            return "state_invalid"
        if isinstance(cause, OSError):
            return "state_unavailable"
        cause = cause.__cause__
    return "state_invalid"


def _sqlite_compatibility_error_code(exc: sqlite3.Error) -> str:
    code = getattr(exc, "sqlite_errorcode", None)
    base = code & 0xFF if isinstance(code, int) else None
    if base in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
        return "state_mismatch"
    return "state_error"


def _check_layout(root: str) -> None:
    code = "state_mismatch"
    try:
        entries = set(os.listdir(root))
    except OSError:
        raise GatewayError("invalid_root") from None
    expected = {MARKER_NAME, INBOX_DIR, LIBRARY_DIR, STATE_DIR, BACKUPS_DIR}
    if entries != expected:
        raise GatewayError(code)
    for name in (INBOX_DIR, LIBRARY_DIR, STATE_DIR, BACKUPS_DIR):
        try:
            _attachment_import._verify_directory(_join(root, name), code)
        except _attachment_import.ImportFailure:
            raise GatewayError(code) from None
    try:
        library_entries = set(os.listdir(_join(root, LIBRARY_DIR)))
    except OSError:
        raise GatewayError(code) from None
    if library_entries != {RECORDS_DIR, PACKAGES_DIR}:
        raise GatewayError(code)
    for name in (RECORDS_DIR, PACKAGES_DIR):
        try:
            _attachment_import._verify_directory(
                _join(root, LIBRARY_DIR, name), code
            )
        except _attachment_import.ImportFailure:
            raise GatewayError(code) from None
    try:
        state_entries = set(os.listdir(_join(root, STATE_DIR)))
    except OSError:
        raise GatewayError(code) from None
    allowed_state = {
        DB_NAME,
        DB_NAME + "-wal",
        DB_NAME + "-shm",
        DB_NAME + "-journal",
        RESTORE_PLAN_NAME,
    }
    if DB_NAME not in state_entries or not state_entries.issubset(allowed_state):
        raise GatewayError(code)
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = _join(root, STATE_DIR, DB_NAME + suffix)
        if not os.path.lexists(path):
            if not suffix:
                raise GatewayError("state_missing")
            continue
        try:
            _attachment_import._plain(path, code)
        except _attachment_import.ImportFailure:
            raise GatewayError(code) from None
    if os.path.lexists(_join(root, STATE_DIR, RESTORE_PLAN_NAME)):
        try:
            _attachment_import._plain(
                _join(root, STATE_DIR, RESTORE_PLAN_NAME), code
            )
        except _attachment_import.ImportFailure:
            raise GatewayError(code) from None


def _connect(root: str) -> sqlite3.Connection:
    path = _db_path(root)
    if not os.path.lexists(path):
        raise GatewayError("state_missing")
    try:
        _attachment_import._plain(path, "state_missing")
    except _attachment_import.ImportFailure:
        raise GatewayError("state_missing") from None
    try:
        uri = Path(path).as_uri() + "?mode=rw"
        conn = sqlite3.connect(
            uri, uri=True, timeout=10.0, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    except sqlite3.Error:
        try:
            conn.close()  # type: ignore[possibly-undefined]
        except (sqlite3.Error, UnboundLocalError):
            pass
        raise GatewayError("state_error") from None
    if str(mode).lower() != "wal":
        conn.close()
        raise GatewayError("state_mismatch")
    return conn


@contextlib.contextmanager
def _transaction(conn: sqlite3.Connection):
    if conn.in_transaction:
        yield
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.Error:
        raise GatewayError("state_error") from None
    try:
        yield
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    else:
        try:
            conn.execute("COMMIT")
        except sqlite3.Error:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise GatewayError("state_error") from None


def _compare_marker(marker: dict[str, Any], meta: dict[str, Any]) -> None:
    if marker.get("workspace_id") != meta["workspace_id"]:
        raise GatewayError("state_mismatch")
    if marker.get("categories") != meta["categories"]:
        raise GatewayError("state_mismatch")
    source = marker.get("catalog_source")
    if not isinstance(source, dict) or _compact(source) != _compact(
        meta["catalog_source"]
    ):
        raise GatewayError("state_mismatch")
    if marker.get("catalog_source_sha256") != meta["catalog_source_sha256"]:
        raise GatewayError("state_mismatch")


# ---------------------------------------------------------------------------
# File writes and reads
# ---------------------------------------------------------------------------


def _write_new_bytes(
    path: str, payload: bytes, code: str, *, partial: bool = False
) -> None:
    try:
        _attachment_import._verify_directory(_dirname(path), code)
    except _attachment_import.ImportFailure:
        raise GatewayError(code, partial=partial) from None
    try:
        stream = open(path, "xb", buffering=0)
    except (OSError, ValueError):
        raise GatewayError(code, partial=partial) from None
    try:
        offset = 0
        while offset < len(payload):
            try:
                written = stream.write(payload[offset:])
            except (OSError, ValueError):
                raise GatewayError(code, partial=partial) from None
            if not isinstance(written, int) or written <= 0:
                raise GatewayError(code, partial=partial)
            offset += written
        try:
            stream.flush()
            os.fsync(stream.fileno())
        except (OSError, ValueError):
            raise GatewayError(code, partial=partial) from None
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    try:
        readback = _attachment_import._read_bytes(path, max(len(payload), 1), code)
    except _attachment_import.ImportFailure:
        raise GatewayError(code, partial=partial) from None
    if readback != payload:
        raise GatewayError(code, partial=partial)


def _read_file_bytes(path: str, limit: int, code: str) -> bytes:
    try:
        return _attachment_import._read_bytes(path, limit, code)
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None


def _ensure_dir(path: str, code: str) -> bool:
    if os.path.lexists(path):
        try:
            _attachment_import._verify_directory(path, code)
        except _attachment_import.ImportFailure:
            raise GatewayError(code) from None
        return False
    try:
        _attachment_import._verify_directory(_dirname(path), code)
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None
    try:
        os.mkdir(path)
    except FileExistsError:
        pass
    except (OSError, ValueError):
        raise GatewayError(code) from None
    try:
        _attachment_import._verify_directory(path, code)
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None
    return True


def _ensure_record_dir(root: str, record_id: str, *, create: bool) -> bool:
    path = _record_dir(root, record_id)
    if not os.path.lexists(path):
        if not create:
            raise GatewayError("record_missing")
        try:
            _attachment_import._verify_directory(
                _join(root, LIBRARY_DIR, RECORDS_DIR), "target_changed"
            )
        except _attachment_import.ImportFailure:
            raise GatewayError("target_changed") from None
        try:
            os.mkdir(path)
        except FileExistsError:
            pass
        except (OSError, ValueError):
            raise GatewayError("target_changed") from None
        try:
            _attachment_import._verify_directory(path, "target_changed")
        except _attachment_import.ImportFailure:
            raise GatewayError("target_changed") from None
        return True
    try:
        _attachment_import._verify_directory(path, "target_changed")
        entries = os.listdir(path)
    except (OSError, ValueError):
        raise GatewayError("target_changed") from None
    except _attachment_import.ImportFailure:
        raise GatewayError("target_changed") from None
    if create and entries:
        raise GatewayError("target_changed")
    return False


def _ensure_restore_record_dir(
    root: str, record_id: str, allowed: set[str]
) -> bool:
    """Open a record directory for restore without refusing verified history.

    A normal ``create`` refuses a non-empty record directory. A restore adds
    revisions of one record across several writes, so the directory may
    already hold earlier verified revisions. Only expected revision files may
    be present; unknown entries keep the restore closed.
    """
    path = _record_dir(root, record_id)
    if not os.path.lexists(path):
        try:
            _attachment_import._verify_directory(
                _join(root, LIBRARY_DIR, RECORDS_DIR), "restore_failed"
            )
        except _attachment_import.ImportFailure:
            raise GatewayError("restore_failed") from None
        try:
            os.mkdir(path)
        except FileExistsError:
            pass
        except (OSError, ValueError):
            raise GatewayError("restore_failed") from None
    try:
        _attachment_import._verify_directory(path, "restore_failed")
        entries = set(os.listdir(path))
    except (OSError, ValueError):
        raise GatewayError("restore_failed") from None
    except _attachment_import.ImportFailure:
        raise GatewayError("restore_failed") from None
    if not entries <= allowed:
        raise GatewayError("restore_drift")
    return True


def _read_record_file(
    root: str,
    record_id: str,
    revision: int,
    code: str,
    *,
    categories: list[str] | None = None,
) -> tuple[bytes, dict[str, Any], str]:
    path = _record_path(root, record_id, revision)
    try:
        _attachment_import._verify_directory(_dirname(path), code)
        payload, value = _attachment_import._read_json(path, code)
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None
    try:
        if _pretty(value) != payload:
            raise GatewayError(code)
        record = _validate_record(
            value,
            code=code,
            record_id=record_id,
            revision=revision,
            categories=categories,
        )
    except GatewayError:
        raise GatewayError(code) from None
    return payload, record, _digest(payload)


# ---------------------------------------------------------------------------
# P0 synthetic client and package projection
# ---------------------------------------------------------------------------


class _SyntheticClient:
    """A network-free relationship/locator source for the P0 planner."""

    def __init__(
        self,
        server_id: str,
        item_key: str,
        item_version: int,
        attachment_key: str,
        source_path: str,
    ) -> None:
        self._server_id = server_id
        self._item_key = item_key
        self._item_version = item_version
        self._attachment_key = attachment_key
        self._source_path = source_path

    def _require(
        self, server_id: object, item_key: object, attachment_key: object
    ) -> None:
        if (server_id, item_key, attachment_key) != (
            self._server_id,
            self._item_key,
            self._attachment_key,
        ):
            raise ValueError("unexpected relationship")

    def inspect(
        self, server_id: object, item_key: object, attachment_key: object
    ) -> dict[str, Any]:
        self._require(server_id, item_key, attachment_key)
        return {
            "api_version": _attachment_import.API_VERSION,
            "host": _attachment_import.LOOPBACK_HOST,
            "port": 1,
            "server_id": self._server_id,
            "library": {"type": "user", "id": 1},
            "item": {
                "key": self._item_key,
                "version": self._item_version,
                "item_type": "document",
            },
            "attachment": {
                "key": self._attachment_key,
                "parent_key": self._item_key,
                "version": 1,
                "link_mode": "imported_file",
                "content_type": None,
            },
        }

    def file_location(
        self, server_id: object, attachment_key: object
    ) -> str:
        if (server_id, attachment_key) != (
            self._server_id,
            self._attachment_key,
        ):
            raise ValueError("unexpected relationship")
        return Path(self._source_path).as_uri()


def _map_import_failure(
    exc: _attachment_import.ImportFailure, *, default: str = "write_failed"
) -> GatewayError:
    if exc.code == "usage_error":
        return GatewayError("usage_error", partial=exc.partial)
    if exc.code in (
        "source_error",
        "plan_changed",
        "source_changed",
        "locator_mismatch",
        "locator_invalid",
        "inspect_failed",
        "inspect_invalid",
    ):
        return GatewayError("source_changed", partial=exc.partial)
    if exc.code == "reserved_root":
        return GatewayError("root_unavailable", partial=exc.partial)
    if exc.code == "output_error":
        return GatewayError(default, partial=exc.partial)
    return GatewayError(default, partial=exc.partial)


def _validate_p0_envelope(
    envelope: Any,
    *,
    member: dict[str, Any],
    record_id: str,
    item_version: int,
    packages_root: str,
    source_path: str,
    server_id: str,
    package_name: str,
    code: str,
) -> dict[str, Any]:
    if not isinstance(envelope, dict):
        raise GatewayError(code)
    if envelope.get("kind") != _attachment_import.PLAN_KIND:
        raise GatewayError(code)
    plan_sha256 = _hex64(envelope.get("plan_sha256"), code)
    plan = envelope.get("plan")
    if not isinstance(plan, dict):
        raise GatewayError(code)
    try:
        canonical = _attachment_import._canonical(plan)
    except (UnicodeEncodeError, RecursionError):
        raise GatewayError(code) from None
    if _digest(canonical) != plan_sha256:
        raise GatewayError(code)
    if plan.get("kind") != _attachment_import.PLAN_KIND:
        raise GatewayError(code)
    if plan.get("schema_version") != _attachment_import.SCHEMA_VERSION:
        raise GatewayError(code)
    instance = plan.get("instance")
    item = plan.get("item")
    attachment = plan.get("attachment")
    source = plan.get("source")
    output_root = plan.get("output_root")
    package = plan.get("package")
    if not all(
        isinstance(value, dict)
        for value in (
            instance,
            item,
            attachment,
            source,
            output_root,
            package,
        )
    ):
        raise GatewayError(code)
    if instance.get("server_id") != server_id:
        raise GatewayError(code)
    if item.get("key") != record_id or item.get("version") != item_version:
        raise GatewayError(code)
    if (
        attachment.get("key") != member["attachment_id"]
        or attachment.get("parent_key") != record_id
    ):
        raise GatewayError(code)
    if plan.get("role") != member["role"]:
        raise GatewayError(code)
    if (
        source.get("path") != source_path
        or source.get("name") != member["source_name"]
        or source.get("bytes") != member["bytes"]
        or source.get("sha256") != member["sha256"]
    ):
        raise GatewayError(code)
    if output_root.get("path") != packages_root:
        raise GatewayError(code)
    if (
        package.get("name") != package_name
        or package.get("path") != _join(packages_root, package_name)
    ):
        raise GatewayError(code)
    return plan


def _verify_package(
    packages_root: str,
    *,
    member: dict[str, Any],
    record_id: str,
    item_version: int,
    code: str = "package_unverified",
) -> dict[str, Any]:
    try:
        projection = _attachment_import._verify_intake_package(
            packages_root, member["package"]
        )
    except _attachment_import.ImportFailure:
        raise GatewayError(code) from None
    if (
        projection.get("role") != member["role"]
        or projection.get("source_name") != member["source_name"]
        or projection.get("source", {}).get("bytes") != member["bytes"]
        or projection.get("source", {}).get("sha256") != member["sha256"]
        or projection.get("item", {}).get("key") != record_id
        or projection.get("item", {}).get("version") != item_version
        or projection.get("attachment", {}).get("key")
        != member["attachment_id"]
        or projection.get("attachment", {}).get("parent_key") != record_id
        or projection.get("payload", {}).get("bytes") != member["bytes"]
        or projection.get("payload", {}).get("sha256") != member["sha256"]
    ):
        raise GatewayError(code)
    return projection


# ---------------------------------------------------------------------------
# Workspace initialization
# ---------------------------------------------------------------------------


def init_workspace(
    root: Any,
    categories: Any,
    catalog_source: Any,
    *,
    paused: bool = False,
) -> dict[str, Any]:
    """Create one exclusive, marked synthetic intake workspace."""

    root_path = _root_argument(root)
    category_list = _validate_categories(categories, "usage_error")
    if type(paused) is not bool:
        raise GatewayError("usage_error")
    source = _json_copy(catalog_source, "usage_error", limit=MAX_JSON_BYTES)
    if not isinstance(source, dict):
        raise GatewayError("usage_error")
    source_digest = _digest(_compact(source))

    if os.path.lexists(root_path):
        try:
            _attachment_import._verify_directory(root_path, "invalid_root")
            entries = os.listdir(root_path)
        except (OSError, ValueError):
            raise GatewayError("invalid_root") from None
        except _attachment_import.ImportFailure:
            raise GatewayError("invalid_root") from None
        if entries:
            raise GatewayError("workspace_exists")
    else:
        try:
            _attachment_import._verify_directory(
                _dirname(root_path), "invalid_root"
            )
        except _attachment_import.ImportFailure:
            raise GatewayError("invalid_root") from None
        try:
            os.mkdir(root_path)
        except FileExistsError:
            raise GatewayError("workspace_exists") from None
        except (OSError, ValueError):
            raise GatewayError("initialize_failed") from None
        try:
            _attachment_import._verify_directory(root_path, "initialize_failed")
        except _attachment_import.ImportFailure:
            raise GatewayError("initialize_failed") from None

    try:
        for name in (INBOX_DIR, LIBRARY_DIR, BACKUPS_DIR, STATE_DIR):
            os.mkdir(_join(root_path, name))
        os.mkdir(_join(root_path, LIBRARY_DIR, RECORDS_DIR))
        os.mkdir(_join(root_path, LIBRARY_DIR, PACKAGES_DIR))
    except (OSError, ValueError):
        raise GatewayError("initialize_failed") from None

    workspace_id = uuid.uuid4().hex
    created_at = _iso(_utc_now())
    restore_state = "staged" if paused else "none"
    _create_database(
        root_path,
        workspace_id=workspace_id,
        categories=category_list,
        source=source,
        source_digest=source_digest,
        paused=paused,
        restore_state=restore_state,
        created_at=created_at,
    )

    marker = {
        "kind": MARKER_KIND,
        "schema_version": SCHEMA_VERSION,
        "workspace_id": workspace_id,
        "categories": list(category_list),
        "catalog_source": source,
        "catalog_source_sha256": source_digest,
        "created_at": created_at,
    }
    try:
        payload = _pretty(marker)
    except GatewayError:
        raise GatewayError("initialize_failed") from None
    try:
        _write_new_bytes(_marker_path(root_path), payload, "initialize_failed")
    except GatewayError:
        raise GatewayError("initialize_failed") from None
    return {
        "workspace_id": workspace_id,
        "root": root_path,
        "categories": list(category_list),
        "catalog_source_sha256": source_digest,
        "paused": paused,
        "restore_state": restore_state,
    }


def _create_database(
    root: str,
    *,
    workspace_id: str,
    categories: list[str],
    source: dict[str, Any],
    source_digest: str,
    paused: bool,
    restore_state: str,
    created_at: str,
) -> None:
    path = _db_path(root)
    try:
        conn = sqlite3.connect(path, timeout=10.0, isolation_level=None)
    except sqlite3.Error:
        raise GatewayError("initialize_failed") from None
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        for statement in _SCHEMA:
            conn.execute(statement)
        values = {
            "schema_version": str(SCHEMA_VERSION),
            "workspace_id": workspace_id,
            "categories": _compact(categories).decode("utf-8"),
            "catalog_source": _compact(source).decode("utf-8"),
            "catalog_source_sha256": source_digest,
            "paused": "1" if paused else "0",
            "restore_state": restore_state,
            "restore_digest": "",
            "restore_result": "",
            "created_at": created_at,
        }
        conn.executemany(
            "INSERT INTO meta(key, value) VALUES(?, ?)", values.items()
        )
        conn.execute("COMMIT")
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        if str(mode).lower() != "wal":
            raise sqlite3.OperationalError("journal mode")
    except (sqlite3.Error, UnicodeEncodeError, GatewayError):
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise GatewayError("initialize_failed") from None
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


# ---------------------------------------------------------------------------
# Gateway
# ---------------------------------------------------------------------------


class IntakeGateway:
    """One opened intake workspace.

    ``clock`` and ``fault_hook`` are internal test hooks; the public contract is
    ``IntakeGateway(root)``.
    """

    def __init__(
        self,
        root: Any,
        *,
        clock: Callable[[], dt.datetime] | None = None,
        fault_hook: Callable[[str], None] | None = None,
        expected_catalog_workspace_id: str | None = None,
        expected_intake_workspace_id: str | None = None,
    ) -> None:
        self._root = _root_argument(root)
        self._clock = clock
        self._fault_hook = fault_hook
        self._expected_catalog_workspace_id = (
            None
            if expected_catalog_workspace_id is None
            else _hex32(expected_catalog_workspace_id, "usage_error")
        )
        self._expected_intake_workspace_id = (
            None
            if expected_intake_workspace_id is None
            else _hex32(expected_intake_workspace_id, "usage_error")
        )

    @property
    def root(self) -> str:
        return self._root

    def _now(self) -> dt.datetime:
        value = _utc_now() if self._clock is None else self._clock()
        if not isinstance(value, dt.datetime) or value.tzinfo is None:
            raise GatewayError("invalid_clock")
        return value.astimezone(dt.timezone.utc)

    def _hook(self, moment: str) -> None:
        if self._fault_hook is not None:
            self._fault_hook(moment)

    def _check_database_compatibility(
        self, conn: sqlite3.Connection, marker: dict[str, Any]
    ) -> dict[str, Any]:
        if not _state_compat.layout_matches(conn, "intake"):
            raise GatewayError("state_mismatch")
        try:
            meta = _read_meta(conn, sqlite_error_code=None)
        except GatewayError as exc:
            if exc.code in {"state_missing", "state_mismatch"}:
                raise GatewayError("state_mismatch") from None
            raise
        _compare_marker(marker, meta)
        return meta

    def _probe_readonly(
        self, marker: dict[str, Any]
    ) -> dict[str, Any]:
        conn = None
        try:
            conn = _state_compat.open_readonly_database(
                _db_path(self._root), timeout=10.0
            )
            _state_compat.begin_readonly_snapshot(conn)
            meta = self._check_database_compatibility(conn, marker)
            conn.execute("COMMIT")
            return meta
        except GatewayError:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise GatewayError(_sqlite_compatibility_error_code(exc)) from None
        except (OSError, ValueError):
            raise GatewayError("state_error") from None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def _assert_write_compatibility(
        self, conn: sqlite3.Connection
    ) -> None:
        marker = _load_marker(self._root)
        try:
            meta = self._check_database_compatibility(conn, marker)
        except sqlite3.Error as exc:
            raise GatewayError(
                _sqlite_compatibility_error_code(exc)
            ) from None
        self._assert_catalog_workspace(meta)

    def _assert_catalog_workspace(self, meta: dict[str, Any]) -> None:
        expected_intake = self._expected_intake_workspace_id
        if (
            expected_intake is not None
            and meta.get("workspace_id") != expected_intake
        ):
            raise GatewayError("workspace_binding_mismatch")
        expected = self._expected_catalog_workspace_id
        if expected is None:
            return
        source = meta.get("catalog_source")
        if (
            not isinstance(source, dict)
            or source.get("workspace_id") != expected
        ):
            raise GatewayError("workspace_binding_mismatch")

    def bind_workbench_http_intake(self, intake_id: str) -> None:
        """Fix the P2 identity observed at server startup for later opens."""

        identity = _hex32(intake_id, "usage_error")
        current = self._expected_intake_workspace_id
        if current is not None and current != identity:
            raise GatewayError("workspace_binding_mismatch")
        self._expected_intake_workspace_id = identity
        with self._open() as (_conn, _meta):
            pass

    def _http_admission_key(self, kind: str, identifier: str) -> str:
        if kind not in {"candidate", "plan"}:
            raise GatewayError("state_mismatch")
        return f"rla.workbench.http.v1.{kind}.{identifier}"

    @staticmethod
    def _http_request_meta_key(key: str) -> str:
        return "rla.workbench.http.v1.request." + _digest(
            key.encode("ascii", "strict")
        )

    @staticmethod
    def _http_verification_meta_key(key: str) -> str:
        return "rla.workbench.http.v1.verify." + _digest(
            key.encode("ascii", "strict")
        )

    def _http_admission(
        self,
        conn: sqlite3.Connection,
        kind: str,
        identifier: str,
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        key = self._http_admission_key(kind, identifier)
        row = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            raise GatewayError(f"{kind}_not_http_admitted")
        value = _read_meta_json(row["value"], "state_mismatch")
        expected_keys = {
            "kind",
            "identifier",
            "workspace_id",
            "catalog_workspace_id",
        }
        if kind == "plan":
            expected_keys.add("candidate_id")
            full_plan_keys = expected_keys | {
                "operation",
                "plan_sha256",
                "target_record_id",
                "revision_before",
                "record_sha256_before",
            }
        if (
            not isinstance(value, dict)
            or (
                set(value) != expected_keys
                and not (
                    kind == "plan" and set(value) == full_plan_keys
                )
            )
            or value.get("kind") != kind
            or value.get("identifier") != identifier
            or value.get("workspace_id") != meta["workspace_id"]
            or value.get("catalog_workspace_id")
            != self._expected_catalog_workspace_id
        ):
            raise GatewayError("state_mismatch")
        if kind == "plan":
            if "operation" in value:
                _text(value.get("operation"), "state_mismatch", limit=32)
                _hex64(value.get("plan_sha256"), "state_mismatch")
                if value.get("candidate_id") is not None:
                    _hex64(value.get("candidate_id"), "state_mismatch")
                if value.get("target_record_id") is not None:
                    _hex32(value.get("target_record_id"), "state_mismatch")
                _uint(value.get("revision_before"), "state_mismatch")
                if value.get("record_sha256_before") is not None:
                    _hex64(value.get("record_sha256_before"), "state_mismatch")
            else:
                _hex64(value.get("candidate_id"), "state_mismatch")
        return value

    def mark_workbench_http_admission(
        self,
        conn: sqlite3.Connection,
        kind: str,
        identifier: str,
        meta: dict[str, Any],
        *,
        candidate_id: str | None = None,
        plan_result: dict[str, Any] | None = None,
    ) -> None:
        self._assert_catalog_workspace(meta)
        key = self._http_admission_key(kind, identifier)
        if kind == "candidate":
            value = {
                "kind": kind,
                "identifier": _hex64(identifier, "state_mismatch"),
                "workspace_id": meta["workspace_id"],
                "catalog_workspace_id": self._expected_catalog_workspace_id,
            }
        else:
            if plan_result is None:
                if candidate_id is None:
                    raise GatewayError("state_mismatch")
                value = {
                    "kind": kind,
                    "identifier": _hex64(identifier, "state_mismatch"),
                    "workspace_id": meta["workspace_id"],
                    "catalog_workspace_id": self._expected_catalog_workspace_id,
                    "candidate_id": _hex64(candidate_id, "state_mismatch"),
                }
            else:
                if not isinstance(plan_result, dict):
                    raise GatewayError("state_mismatch")
                plan = plan_result.get("plan")
                if not isinstance(plan, dict):
                    raise GatewayError("state_mismatch")
                record = plan.get("record")
                if not isinstance(record, dict):
                    raise GatewayError("state_mismatch")
                value = {
                    "kind": kind,
                    "identifier": _hex64(identifier, "state_mismatch"),
                    "workspace_id": meta["workspace_id"],
                    "catalog_workspace_id": self._expected_catalog_workspace_id,
                    "candidate_id": (
                        None
                        if plan.get("candidate_id") is None
                        else _hex64(plan["candidate_id"], "state_mismatch")
                    ),
                    "operation": _text(
                        plan.get("operation"), "state_mismatch", limit=32
                    ),
                    "plan_sha256": _hex64(
                        plan_result.get("plan_sha256"), "state_mismatch"
                    ),
                    "target_record_id": _hex32(
                        record.get("record_id"), "state_mismatch"
                    ),
                    "revision_before": _uint(
                        record.get("revision_before"), "state_mismatch"
                    ),
                    "record_sha256_before": (
                        None
                        if plan.get("target_digest") is None
                        else _hex64(plan["target_digest"], "state_mismatch")
                    ),
                }
        text = _compact(value).decode("utf-8")
        existing = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        if existing is not None:
            if existing["value"] != text:
                raise GatewayError("state_mismatch")
            return
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?)", (key, text)
        )

    def _validate_workbench_candidate_sources(
        self,
        candidate: dict[str, Any],
        *,
        recheck_sources: bool,
    ) -> None:
        inbox = os.path.normcase(os.path.abspath(_join(self._root, INBOX_DIR)))
        for source in candidate["sources"]:
            path = source["path"]
            if (
                os.path.normcase(os.path.dirname(os.path.abspath(path)))
                != inbox
            ):
                raise GatewayError("source_outside_inbox")
            name = _basename(path)
            try:
                _safe_child(name, "candidate_invalid")
            except GatewayError:
                raise GatewayError("candidate_invalid") from None
            if source["kind"] == "pdf":
                valid_suffix = name.casefold().endswith(".pdf")
            else:
                valid_suffix = name.casefold().endswith(".json")
            if not valid_suffix:
                raise GatewayError("candidate_invalid")
        if recheck_sources:
            try:
                _intake_candidate.recheck_sources(candidate["sources"])
            except OSError:
                raise GatewayError("source_unreadable") from None
            except ValueError:
                raise GatewayError("source_changed") from None

    def require_workbench_http_candidate(
        self,
        conn: sqlite3.Connection,
        candidate: dict[str, Any],
        meta: dict[str, Any],
        *,
        recheck_sources: bool,
    ) -> None:
        candidate_id = _hex64(
            candidate.get("candidate_id"), "candidate_invalid"
        )
        self._http_admission(conn, "candidate", candidate_id, meta)
        self._validate_workbench_candidate_sources(
            candidate, recheck_sources=recheck_sources
        )

    def workbench_http_candidate_admitted(
        self,
        conn: sqlite3.Connection,
        candidate_id: str,
        meta: dict[str, Any],
    ) -> bool:
        try:
            self._http_admission(conn, "candidate", candidate_id, meta)
        except GatewayError as exc:
            if exc.code == "candidate_not_http_admitted":
                return False
            raise
        return True

    def require_workbench_http_plan(
        self,
        conn: sqlite3.Connection,
        plan_id: str,
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        admission = self._http_admission(conn, "plan", plan_id, meta)
        row, plan, plan_sha = self._fetch_plan(conn, plan_id)
        self._validate_plan(plan, row, meta)
        if admission.get("candidate_id") != plan.get("candidate_id"):
            raise GatewayError("state_mismatch")
        if plan.get("candidate_id") is not None:
            self._http_admission(conn, "candidate", plan["candidate_id"], meta)
            candidate = self._fetch_candidate(conn, plan["candidate_id"])
            if (
                _candidate_identity(candidate)
                != plan["candidate_identity_sha256"]
                or _candidate_evidence(candidate)
                != plan["candidate_evidence_sha256"]
            ):
                raise GatewayError("candidate_changed")
        if "operation" in admission:
            record = plan["record"]
            if (
                admission.get("operation") != plan["operation"]
                or admission.get("plan_sha256") != plan_sha
                or admission.get("target_record_id") != record["record_id"]
                or admission.get("revision_before")
                != record["revision_before"]
                or admission.get("record_sha256_before")
                != plan["target_digest"]
            ):
                raise GatewayError("state_mismatch")
        elif plan["operation"] != "create":
            raise GatewayError("state_mismatch")
        if plan["operation"] == "link-attachment":
            source = plan.get("source")
            if (
                not isinstance(source, dict)
                or source.get("path") is None
                or os.path.normcase(os.path.dirname(source["path"]))
                != os.path.normcase(os.path.abspath(_join(self._root, INBOX_DIR)))
                or _basename(source["path"]) != source.get("name")
            ):
                raise GatewayError("state_mismatch")
        return admission

    def claim_workbench_http_request(
        self, request: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Durably reserve one authenticated workbench POST without replay."""

        required = {
            "key",
            "method",
            "path",
            "request_sha256",
            "workspace_id",
            "intake_id",
            "operation",
            "plan_id",
            "plan_sha256",
        }
        if not isinstance(request, dict) or set(request) != required:
            raise GatewayError("usage_error")
        key = _token(request.get("key"), "usage_error", limit=128)
        if not 8 <= len(key) <= 128:
            raise GatewayError("usage_error")
        if request.get("method") != "POST":
            raise GatewayError("usage_error")
        _text(request.get("path"), "usage_error", limit=MAX_REASON_CHARS)
        _hex64(request.get("request_sha256"), "usage_error")
        _hex32(request.get("workspace_id"), "usage_error")
        _hex32(request.get("intake_id"), "usage_error")
        _text(request.get("operation"), "usage_error", limit=64)
        if request["operation"] not in {
            "scan",
            "plan.create",
            "plan.update",
            "plan.link-attachment",
            "approve",
            "apply",
            "reconcile",
        }:
            raise GatewayError("usage_error")
        if request.get("plan_id") is not None:
            _hex64(request["plan_id"], "usage_error")
        if request.get("plan_sha256") is not None:
            _hex64(request["plan_sha256"], "usage_error")
        if request["operation"] in {"approve", "apply", "reconcile"}:
            if request.get("plan_id") is None or request.get("plan_sha256") is None:
                raise GatewayError("usage_error")
        elif request.get("plan_sha256") is not None:
            raise GatewayError("usage_error")
        meta_key = "rla.workbench.http.v1.request." + _digest(
            key.encode("ascii", "strict")
        )
        with self._open() as (conn, meta):
            self._assert_catalog_workspace(meta)
            with self._write_transaction(conn):
                self._require_writable(meta)
                self._resolve_workbench_http_verifications(conn, meta)
                if request["operation"] in {"approve", "apply", "reconcile"}:
                    if request.get("plan_id") is None:
                        raise GatewayError("usage_error")
                    self.require_workbench_http_plan(
                        conn, request["plan_id"], meta
                    )
                    _plan_row, selected_plan, _plan_sha = self._fetch_plan(
                        conn, request["plan_id"]
                    )
                    if not selected_plan["changed"]:
                        raise GatewayError("no_changes")
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?", (meta_key,)
                ).fetchone()
                if row is not None:
                    saved = _read_meta_json(row["value"], "state_mismatch")
                    if not isinstance(saved, dict):
                        raise GatewayError("state_mismatch")
                    bound = (
                        "key", "method", "path", "request_sha256",
                        "workspace_id", "intake_id", "operation", "plan_id",
                        "plan_sha256",
                    )
                    if any(saved.get(name) != request.get(name) for name in bound):
                        raise GatewayError("idempotency_conflict")
                    if saved.get("state") == "recorded":
                        status = saved.get("http_status")
                        result = saved.get("result")
                        if type(status) is not int or not isinstance(result, dict):
                            raise GatewayError("state_mismatch")
                        if saved.get("effect_verification") is True and not (
                            self._workbench_http_request_effect_proven(
                                conn, meta, saved
                            )
                        ):
                            raise GatewayError("readback_unverified")
                        return {
                            "state": "recorded",
                            "http_status": status,
                            "result": copy.deepcopy(result),
                            "effect_verification": (
                                saved.get("effect_verification") is True
                            ),
                        }
                    if saved.get("state") == "in_progress":
                        return {"state": "in_progress"}
                    raise GatewayError("state_mismatch")
                value = {
                    **{
                        name: request[name]
                        for name in (
                            "key",
                            "method",
                            "path",
                            "request_sha256",
                            "workspace_id",
                            "intake_id",
                            "operation",
                            "plan_id",
                            "plan_sha256",
                        )
                    },
                    "state": "in_progress",
                    "http_status": None,
                    "result_plan_id": None,
                    "result": None,
                }
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?)",
                    (meta_key, _compact(value).decode("utf-8")),
                )
        return None

    def finish_workbench_http_request(
        self,
        conn: sqlite3.Connection,
        request: dict[str, Any],
        result: dict[str, Any],
        meta: dict[str, Any],
        *,
        http_status: int = 200,
        plan_id: str | None = None,
        verification_required: bool = False,
    ) -> None:
        """Record one HTTP result in the caller's P2 write transaction."""

        self._assert_catalog_workspace(meta)
        key = request["key"]
        meta_key = "rla.workbench.http.v1.request." + _digest(
            key.encode("ascii", "strict")
        )
        row = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (meta_key,)
        ).fetchone()
        if row is None:
            raise GatewayError("state_mismatch")
        saved = _read_meta_json(row["value"], "state_mismatch")
        if (
            not isinstance(saved, dict)
            or saved.get("state") != "in_progress"
            or any(
                saved.get(name) != request.get(name)
                for name in (
                    "key", "method", "path", "request_sha256",
                    "workspace_id", "intake_id", "operation", "plan_id",
                    "plan_sha256",
                )
            )
        ):
            raise GatewayError("state_mismatch")
        if type(verification_required) is not bool:
            raise GatewayError("usage_error")
        if verification_required and (
            request.get("operation") not in {"apply", "reconcile"}
            or request.get("plan_id") is None
            or request.get("plan_sha256") is None
            or plan_id != request.get("plan_id")
        ):
            raise GatewayError("state_mismatch")
        stored = copy.deepcopy(saved)
        stored.update(
            {
                "state": (
                    "verification_pending"
                    if verification_required
                    else "recorded"
                ),
                "effect_verification": verification_required,
                "http_status": http_status,
                "result": _json_copy(
                    result, "state_mismatch", limit=MAX_PLAN_BYTES
                ),
                "result_plan_id": (
                    _hex64(plan_id, "state_mismatch")
                    if plan_id is not None
                    else saved.get("result_plan_id")
                ),
            }
        )
        if verification_required:
            verify_key = self._http_verification_meta_key(key)
            verification = {
                "key": key,
                "plan_id": request["plan_id"],
                "plan_sha256": request["plan_sha256"],
                "workspace_id": request["workspace_id"],
                "intake_id": request["intake_id"],
            }
            existing_verify = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (verify_key,)
            ).fetchone()
            if existing_verify is not None:
                if existing_verify["value"] != _compact(verification).decode(
                    "utf-8"
                ):
                    raise GatewayError("state_mismatch")
            else:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?)",
                    (verify_key, _compact(verification).decode("utf-8")),
                )
        conn.execute(
            "UPDATE meta SET value = ? WHERE key = ?",
            (_compact(stored).decode("utf-8"), meta_key),
        )

    def abort_workbench_http_request(self, request: dict[str, Any]) -> None:
        """Release a failed request whose business path is transaction-only."""

        if request.get("operation") not in {
            "scan",
            "plan.create",
            "plan.update",
            "plan.link-attachment",
            "approve",
        }:
            raise GatewayError("state_mismatch")
        key = request.get("key")
        if not isinstance(key, str):
            raise GatewayError("usage_error")
        meta_key = "rla.workbench.http.v1.request." + _digest(
            key.encode("ascii", "strict")
        )
        with self._open() as (conn, meta):
            self._assert_catalog_workspace(meta)
            with self._write_transaction(conn):
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?", (meta_key,)
                ).fetchone()
                if row is None:
                    return
                saved = _read_meta_json(row["value"], "state_mismatch")
                if (
                    not isinstance(saved, dict)
                    or saved.get("state") != "in_progress"
                    or any(
                        saved.get(name) != request.get(name)
                        for name in (
                            "key",
                            "method",
                            "path",
                            "request_sha256",
                            "workspace_id",
                            "intake_id",
                            "operation",
                            "plan_id",
                            "plan_sha256",
                        )
                    )
                ):
                    raise GatewayError("state_mismatch")
                conn.execute("DELETE FROM meta WHERE key = ?", (meta_key,))

    def _discard_rejected_workbench_http_apply(
        self,
        conn: sqlite3.Connection,
        request_key: str,
        plan_id: str,
        plan_sha256: str,
        meta: dict[str, Any],
    ) -> None:
        """Remove a claimed HTTP key that lost ownership to a completed intent."""

        meta_key = self._http_request_meta_key(request_key)
        row = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (meta_key,)
        ).fetchone()
        if row is None:
            return
        saved = _read_meta_json(row["value"], "state_mismatch")
        expected_path = (
            f"/v1/intake/{self._expected_intake_workspace_id}"
            f"/plans/{plan_id}/apply"
        )
        if (
            not isinstance(saved, dict)
            or saved.get("state") != "in_progress"
            or saved.get("key") != request_key
            or saved.get("method") != "POST"
            or saved.get("path") != expected_path
            or saved.get("operation") != "apply"
            or saved.get("plan_id") != plan_id
            or saved.get("plan_sha256") != plan_sha256
            or saved.get("workspace_id")
            != self._expected_catalog_workspace_id
            or saved.get("intake_id") != self._expected_intake_workspace_id
            or saved.get("result") is not None
            or saved.get("result_plan_id") is not None
        ):
            raise GatewayError("state_mismatch")
        _hex64(saved.get("request_sha256"), "state_mismatch")
        conn.execute("DELETE FROM meta WHERE key = ?", (meta_key,))

    def get_workbench_http_request(self, key: str) -> dict[str, Any] | None:
        meta_key = "rla.workbench.http.v1.request." + _digest(
            key.encode("ascii", "strict")
        )
        with self._workbench_http_read() as (conn, _meta):
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (meta_key,)
            ).fetchone()
            if row is None:
                result = None
            else:
                result = _read_meta_json(row["value"], "state_mismatch")
                if not isinstance(result, dict) or result.get("key") != key:
                    raise GatewayError("state_mismatch")
                if result.get("effect_verification") is True:
                    result["effect_verified"] = (
                        self._workbench_http_request_effect_proven(
                            conn, _meta, result
                        )
                    )
                elif result.get("state") == "verification_pending":
                    result["effect_verified"] = False
        return copy.deepcopy(result)

    def workbench_http_recovery_apply(
        self,
        conn: sqlite3.Connection,
        plan_id: str,
        plan_sha256: str,
        result: dict[str, Any],
        meta: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Find the exact pending HTTP apply request adopted by this intent."""

        self._assert_catalog_workspace(meta)
        expected_sha = _hex64(plan_sha256, "state_mismatch")
        self.require_workbench_http_plan(conn, plan_id, meta)
        _row, plan, current_sha = self._fetch_plan(conn, plan_id)
        if current_sha != expected_sha:
            return None
        intent = self._fetch_intent(conn, plan_id)
        if (
            intent is None
            or intent["state"] != "complete"
            or intent["plan_sha256"] != expected_sha
        ):
            return None
        intent_result = self._load_result(
            intent["result_json"], "state_mismatch"
        )
        if (
            intent_result != result
            or intent_result.get("status") != "complete"
            or intent_result.get("operation") != plan["operation"]
            or intent_result.get("plan_id") != plan_id
            or intent_result.get("plan_sha256") != expected_sha
        ):
            return None

        key = _token(intent["request_key"], "state_mismatch", limit=128)
        meta_key = "rla.workbench.http.v1.request." + _digest(
            key.encode("ascii", "strict")
        )
        row = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (meta_key,)
        ).fetchone()
        if row is None:
            return None
        saved = _read_meta_json(row["value"], "state_mismatch")
        if not isinstance(saved, dict):
            raise GatewayError("state_mismatch")
        expected_path = (
            f"/v1/intake/{meta['workspace_id']}/plans/{plan_id}/apply"
        )
        if saved.get("state") != "in_progress":
            return None
        if any(
            saved.get(name) != expected
            for name, expected in (
                ("key", key),
                ("method", "POST"),
                ("path", expected_path),
                ("workspace_id", self._expected_catalog_workspace_id),
                ("intake_id", self._expected_intake_workspace_id),
                ("operation", "apply"),
                ("plan_id", plan_id),
                ("plan_sha256", expected_sha),
                ("result_plan_id", None),
                ("result", None),
            )
        ):
            return None
        _hex64(saved.get("request_sha256"), "state_mismatch")
        key_row = conn.execute(
            "SELECT plan_id FROM request_keys WHERE request_key = ?", (key,)
        ).fetchone()
        if key_row is None or key_row["plan_id"] != plan_id:
            return None
        request = {
            name: saved[name]
            for name in (
                "key",
                "method",
                "path",
                "request_sha256",
                "workspace_id",
                "intake_id",
                "operation",
                "plan_id",
                "plan_sha256",
            )
        }
        return request, intent_result

    @contextlib.contextmanager
    def _workbench_http_read(self):
        """Hold one stable read snapshot for the workbench projection."""
        try:
            _attachment_import._verify_directory(self._root, "invalid_root")
        except _attachment_import.ImportFailure:
            raise GatewayError("invalid_root") from None
        marker = _load_marker(self._root)
        _check_layout(self._root)
        conn = None
        try:
            conn = _state_compat.open_readonly_database(
                _db_path(self._root), timeout=10.0
            )
            _state_compat.begin_readonly_snapshot(conn)
            meta = self._check_database_compatibility(conn, marker)
            self._assert_catalog_workspace(meta)
            yield conn, meta
            conn.execute("COMMIT")
        except GatewayError:
            if conn is not None and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        except sqlite3.Error as exc:
            if conn is not None and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise GatewayError(_sqlite_compatibility_error_code(exc)) from None
        except (OSError, ValueError):
            if conn is not None and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise GatewayError("state_unavailable") from None
        except BaseException:
            if conn is not None and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def _workbench_http_p2_effect_proven(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan_id: str,
        plan_sha256: str,
        *,
        intent_key: str | None = None,
    ) -> bool:
        """Read-only proof of one committed HTTP plan effect and its files."""

        try:
            plan_sha = _hex64(plan_sha256, "state_mismatch")
            self.require_workbench_http_plan(conn, plan_id, meta)
            plan_row, plan, stored_sha = self._fetch_plan(conn, plan_id)
            self._validate_plan(plan, plan_row, meta)
            if stored_sha != plan_sha or plan_row["status"] != "applied":
                return False
            intent = self._fetch_intent(conn, plan_id)
            if (
                intent is None
                or intent["state"] != "complete"
                or intent["plan_sha256"] != plan_sha
                or (intent_key is not None and intent["request_key"] != intent_key)
            ):
                return False
            generation = intent["lease_generation"]
            if type(generation) is not int:
                return False
            lease = conn.execute(
                "SELECT plan_id, released_at FROM leases WHERE generation = ?",
                (generation,),
            ).fetchone()
            if (
                lease is None
                or lease["plan_id"] != plan_id
                or lease["released_at"] is None
            ):
                return False
            key_row = conn.execute(
                "SELECT plan_id FROM request_keys WHERE request_key = ?",
                (intent["request_key"],),
            ).fetchone()
            if key_row is None or key_row["plan_id"] != plan_id:
                return False
            intent_result = self._load_result(
                intent["result_json"], "state_mismatch"
            )
            after_bytes = _pretty(plan["after"])
            after_digest = _digest(after_bytes)
            record_id = plan["record"]["record_id"]
            revision = plan["record"]["revision_after"]
            if (
                intent_result.get("status") not in {"applied", "complete"}
                or intent_result.get("plan_id") != plan_id
                or intent_result.get("plan_sha256") != plan_sha
                or intent_result.get("operation") != plan["operation"]
                or intent_result.get("record_id") != record_id
                or intent_result.get("revision_after") != revision
                or intent_result.get("record_sha256") != after_digest
                or intent_result.get("record") != plan["after"]
            ):
                return False
            record_row = self._record_row(conn, record_id, revision)
            if (
                record_row is None
                or record_row["digest"] != after_digest
                or record_row["record_json"] != after_bytes.decode("utf-8")
            ):
                return False
            pointer = conn.execute(
                "SELECT revision, digest FROM pointers WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if pointer is None or pointer["revision"] < revision:
                return False
            if pointer["revision"] == revision:
                if pointer["digest"] != after_digest:
                    return False
                payload, record, digest = _read_record_file(
                    self._root,
                    record_id,
                    revision,
                    "readback_failed",
                    categories=meta["categories"],
                )
                if (
                    payload != after_bytes
                    or record != plan["after"]
                    or digest != after_digest
                ):
                    return False
            elif not self._verify_superseded_chain(
                conn,
                meta,
                plan,
                after_bytes,
                after_digest,
                pointer["revision"],
                pointer["digest"],
            ):
                return False
            if not self._workbench_http_packages_proven(conn, meta, plan):
                return False
            if plan["operation"] == "link-attachment":
                member = plan["attachment"]
                subplan = plan.get("attachment_plan")
                package = intent_result.get("package")
                adopted_reconcile = (
                    intent_result.get("status") == "complete"
                    and intent_result.get("adopted") is True
                    and intent_result.get("attachment") is None
                    and package is None
                )
                if not adopted_reconcile and (
                    intent_result.get("attachment") != member
                    or not isinstance(subplan, dict)
                    or not isinstance(package, dict)
                    or package.get("name") != member["package"]
                    or package.get("plan_sha256")
                    != subplan.get("plan_sha256")
                    or package.get("source_sha256") != member["sha256"]
                    or package.get("bytes") != member["bytes"]
                ):
                    return False
            elif (
                intent_result.get("attachment") is not None
                or intent_result.get("package") is not None
            ):
                return False
            return True
        except (GatewayError, KeyError, TypeError, ValueError):
            return False

    def _workbench_http_packages_proven(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
    ) -> bool:
        expected: dict[str, tuple[int, str]] = {}
        for entry in plan["package_evidence"]:
            expected[entry["attachment_id"]] = (
                entry["revision"], entry["plan_sha256"]
            )
        if plan["operation"] == "link-attachment":
            subplan = plan.get("attachment_plan")
            if not isinstance(subplan, dict):
                return False
            member = plan["attachment"]
            if member["attachment_id"] in expected:
                return False
            expected[member["attachment_id"]] = (
                plan["record"]["revision_after"],
                _hex64(subplan.get("plan_sha256"), "state_mismatch"),
            )
        members = {
            member["attachment_id"]: member
            for member in plan["after"]["attachments"]
        }
        if set(expected) != set(members):
            return False
        for attachment_id, (revision, expected_sha) in expected.items():
            projection = _verify_package(
                _packages_root(self._root),
                member=members[attachment_id],
                record_id=plan["record"]["record_id"],
                item_version=revision,
                code="package_unverified",
            )
            if projection.get("plan_sha256") != expected_sha:
                return False
        return True

    def _workbench_http_project_path(self, value: str) -> str:
        if not isinstance(value, str):
            raise GatewayError("state_mismatch")
        root = os.path.normcase(os.path.abspath(self._root))
        absolute = os.path.normcase(os.path.abspath(value))
        try:
            if os.path.commonpath((root, absolute)) != root:
                raise GatewayError("state_mismatch")
            relative = os.path.relpath(absolute, root)
        except ValueError:
            raise GatewayError("state_mismatch") from None
        parts = relative.replace("\\", "/").split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise GatewayError("state_mismatch")
        return "/".join(parts)

    def _workbench_http_project_execution(
        self, value: dict[str, Any]
    ) -> dict[str, Any]:
        result = copy.deepcopy(value)
        if "record_path" in result:
            result["record_path"] = self._workbench_http_project_path(
                result["record_path"]
            )
        backup = result.get("backup")
        if isinstance(backup, dict):
            for name in ("directory", "before", "source", "evidence"):
                if backup.get(name) is not None:
                    backup[name] = self._workbench_http_project_path(
                        backup[name]
                    )
            if isinstance(backup.get("restore"), list):
                backup["restore"] = [
                    self._workbench_http_project_path(path)
                    for path in backup["restore"]
                ]
        if isinstance(result.get("result"), dict):
            result["result"] = self._workbench_http_project_execution(
                result["result"]
            )
        return result

    def _workbench_http_request_effect_proven(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        request: dict[str, Any],
    ) -> bool:
        if (
            request.get("effect_verification") is not True
            or request.get("state") not in {"recorded", "verification_pending"}
            or request.get("operation") not in {"apply", "reconcile"}
        ):
            return False
        key = request.get("key")
        plan_id = request.get("plan_id")
        plan_sha = request.get("plan_sha256")
        if (
            not isinstance(key, str)
            or not isinstance(plan_id, str)
            or not isinstance(plan_sha, str)
            or request.get("method") != "POST"
            or request.get("workspace_id") != self._expected_catalog_workspace_id
            or request.get("intake_id") != self._expected_intake_workspace_id
            or request.get("path")
            != f"/v1/intake/{request.get('intake_id')}/plans/{plan_id}/{request.get('operation')}"
            or request.get("http_status") != 200
            or not isinstance(request.get("result"), dict)
        ):
            return False
        try:
            _token(key, "state_mismatch", limit=128)
            _hex64(request.get("request_sha256"), "state_mismatch")
            _hex32(request.get("workspace_id"), "state_mismatch")
            _hex32(request.get("intake_id"), "state_mismatch")
            _hex64(plan_id, "state_mismatch")
            _hex64(plan_sha, "state_mismatch")
        except GatewayError:
            return False
        result = request["result"]
        if (
            result.get("workspace_id") != request["workspace_id"]
            or result.get("intake_id") != request["intake_id"]
            or result.get("plan_id") != plan_id
            or result.get("plan_sha256") != plan_sha
            or result.get("status") not in {"applied", "complete"}
        ):
            return False
        try:
            _row, plan, current_sha = self._fetch_plan(conn, plan_id)
            if current_sha != plan_sha or result.get("operation") != plan["operation"]:
                return False
            intent = self._fetch_intent(conn, plan_id)
            if intent is None or intent["state"] != "complete":
                return False
            intent_result = self._load_result(
                intent["result_json"], "state_mismatch"
            )
            expected = self._workbench_http_project_execution(intent_result)
            if request["operation"] == "apply":
                expected["request_key"] = key
            expected.update(
                {
                    "workspace_id": request["workspace_id"],
                    "intake_id": request["intake_id"],
                }
            )
            view = None
            frozen = None
            if plan["operation"] != "create":
                view = self._workbench_http_plan_view(conn, meta, plan_id)
                frozen_names = (
                    "changed",
                    "no_op",
                    "fields_before",
                    "fields_after",
                    "category_before",
                    "record_sha256_before",
                    "record_sha256_after",
                    "candidate_evidence_sha256",
                    "sources",
                    "attachment",
                )
                frozen = {name: view[name] for name in frozen_names}
                expected.update(frozen)
                if plan["operation"] == "link-attachment":
                    expected["link_effect"] = {
                        "payload_sha256": plan["attachment"]["sha256"],
                        "package_path": view["attachment"]["package_path"],
                    }
            if request["operation"] == "apply":
                if (
                    intent["request_key"] != key
                    or result.get("request_key") != key
                ):
                    return False
            if result.get("replayed") not in (True, False):
                return False
            expected["replayed"] = result["replayed"]
            nested_result = result.get("result")
            if request["operation"] == "reconcile" and isinstance(
                nested_result, dict
            ):
                expected_nested = self._workbench_http_project_execution(
                    intent_result
                )
                if nested_result.get("replayed") not in (True, False):
                    return False
                expected_nested["replayed"] = nested_result["replayed"]
                if frozen is not None:
                    expected_nested.update(frozen)
                    if plan["operation"] == "link-attachment":
                        expected_nested["link_effect"] = {
                            "payload_sha256": plan["attachment"]["sha256"],
                            "package_path": view["attachment"]["package_path"],
                        }
                if nested_result != expected_nested:
                    return False
                pointer = conn.execute(
                    "SELECT revision FROM pointers WHERE record_id = ?",
                    (plan["record"]["record_id"],),
                ).fetchone()
                if pointer is None:
                    return False
                superseded_snapshot = result.get("superseded")
                if type(superseded_snapshot) is not bool:
                    return False
                if (
                    superseded_snapshot
                    and pointer["revision"]
                    <= plan["record"]["revision_after"]
                ):
                    return False
                expected_outer = {
                    "status": "complete",
                    "plan_id": plan_id,
                    "plan_sha256": plan_sha,
                    "operation": plan["operation"],
                    "record_id": plan["record"]["record_id"],
                    "revision_after": plan["record"]["revision_after"],
                    # This is the result recorded when reconciliation ran.
                    # The current pointer may have advanced since then; the
                    # full revision chain is verified below by the P2 effect
                    # proof, but cannot reconstruct this historical snapshot.
                    "superseded": superseded_snapshot,
                    "result": expected_nested,
                    "replayed": True,
                    "adopted": False,
                    "workspace_id": request["workspace_id"],
                    "intake_id": request["intake_id"],
                }
                if frozen is not None:
                    expected_outer.update(frozen)
                if plan["operation"] == "link-attachment" and result.get(
                    "link_effect"
                ) is None:
                    return False
                if plan["operation"] == "link-attachment":
                    expected_outer["link_effect"] = {
                        "payload_sha256": plan["attachment"]["sha256"],
                        "package_path": view["attachment"]["package_path"],
                    }
                if result != expected_outer:
                    return False
            elif result != expected:
                return False
        except (GatewayError, KeyError, TypeError, ValueError):
            return False
        expected_intent_key = key if request["operation"] == "apply" else None
        if not self._workbench_http_p2_effect_proven(
            conn,
            meta,
            plan_id,
            plan_sha,
            intent_key=expected_intent_key,
        ):
            return False
        return True

    def _resolve_workbench_http_verifications(
        self, conn: sqlite3.Connection, meta: dict[str, Any]
    ) -> None:
        prefix = "rla.workbench.http.v1.verify."
        rows = conn.execute(
            "SELECT key, value FROM meta WHERE key GLOB ? "
            "ORDER BY key LIMIT ?",
            (prefix + "*", MAX_HTTP_PENDING_VERIFICATIONS + 1),
        ).fetchall()
        if len(rows) > MAX_HTTP_PENDING_VERIFICATIONS:
            raise GatewayError("readback_unverified")
        for marker_row in rows:
            marker = _read_meta_json(marker_row["value"], "state_mismatch")
            if not isinstance(marker, dict) or set(marker) != {
                "key", "plan_id", "plan_sha256", "workspace_id", "intake_id"
            }:
                raise GatewayError("state_mismatch")
            key = _token(marker.get("key"), "state_mismatch", limit=128)
            if marker_row["key"] != self._http_verification_meta_key(key):
                raise GatewayError("state_mismatch")
            request_row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (self._http_request_meta_key(key),),
            ).fetchone()
            if request_row is None:
                raise GatewayError("state_mismatch")
            saved = _read_meta_json(request_row["value"], "state_mismatch")
            if (
                not isinstance(saved, dict)
                or saved.get("state") != "verification_pending"
                or saved.get("effect_verification") is not True
                or any(
                    saved.get(name) != marker.get(name)
                    for name in (
                        "key", "plan_id", "plan_sha256", "workspace_id", "intake_id"
                    )
                )
            ):
                raise GatewayError("state_mismatch")
            if not self._workbench_http_request_effect_proven(
                conn, meta, saved
            ):
                raise GatewayError("readback_unverified")
            saved["state"] = "recorded"
            conn.execute(
                "UPDATE meta SET value = ? WHERE key = ?",
                (
                    _compact(saved).decode("utf-8"),
                    self._http_request_meta_key(key),
                ),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ?", (marker_row["key"],)
            )

    def confirm_workbench_http_request(self, key: str) -> None:
        """Persist a successful readback proof without changing P2 business data."""

        _token(key, "usage_error", limit=128)
        request_key = self._http_request_meta_key(key)
        verify_key = self._http_verification_meta_key(key)
        with self._open() as (conn, meta):
            with self._write_transaction(conn):
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?", (request_key,)
                ).fetchone()
                if row is None:
                    raise GatewayError("state_mismatch")
                saved = _read_meta_json(row["value"], "state_mismatch")
                if not isinstance(saved, dict) or saved.get("key") != key:
                    raise GatewayError("state_mismatch")
                if saved.get("effect_verification") is not True:
                    return
                if not self._workbench_http_request_effect_proven(
                    conn, meta, saved
                ):
                    raise GatewayError("readback_unverified")
                if saved.get("state") == "verification_pending":
                    saved["state"] = "recorded"
                    conn.execute(
                        "UPDATE meta SET value = ? WHERE key = ?",
                        (_compact(saved).decode("utf-8"), request_key),
                    )
                elif saved.get("state") != "recorded":
                    raise GatewayError("state_mismatch")
                conn.execute("DELETE FROM meta WHERE key = ?", (verify_key,))

    def _workbench_http_candidate_gate(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        candidate: dict[str, Any],
        *,
        require_admitted: bool = True,
    ) -> dict[str, Any]:
        candidate_id = _hex64(
            candidate.get("candidate_id"), "candidate_invalid"
        )
        if require_admitted:
            self._http_admission(conn, "candidate", candidate_id, meta)
        self._validate_workbench_candidate_sources(
            candidate, recheck_sources=False
        )
        reasons = _candidate_blocking(candidate)
        if candidate["status"] == "missing":
            reasons.append("source_missing")
        if not _candidate_has_content(candidate):
            reasons.append("candidate_invalid")
        update_reasons = list(dict.fromkeys(reasons))
        conflicts = _identity_conflicts(
            candidate, self._load_active_records(conn, meta)
        )
        if conflicts:
            reasons.append("duplicate_conflict")
        return {
            "candidate": copy.deepcopy(candidate),
            "can_freeze": not reasons,
            "blocking_reasons": list(dict.fromkeys(reasons)),
            "can_update": bool(require_admitted and not update_reasons),
            "update_blocking_reasons": update_reasons,
            "candidate_evidence_sha256": (
                _candidate_evidence(candidate)
                if require_admitted and not update_reasons
                else None
            ),
            "identity_conflicts": conflicts,
        }

    def workbench_http_intake(self) -> dict[str, Any]:
        with self._workbench_http_read() as (_conn, meta):
            return {
                "intake_id": meta["workspace_id"],
                "categories": list(meta["categories"]),
                "plan_operations": list(OPERATIONS),
                "paused": meta["paused"],
                "restore_state": meta["restore_state"],
            }

    def workbench_http_scan_context(self) -> dict[str, Any]:
        with self._workbench_http_read() as (conn, meta):
            return {
                "categories": list(meta["categories"]),
                "records": copy.deepcopy(
                    self._load_active_records(conn, meta)
                ),
            }

    def workbench_http_candidate(self, candidate_id: str) -> dict[str, Any]:
        candidate_id = _hex64(candidate_id, "usage_error")
        with self._workbench_http_read() as (conn, meta):
            candidate = self._fetch_candidate(conn, candidate_id)
            return self._workbench_http_candidate_gate(
                conn, meta, candidate
            )

    def workbench_http_records(
        self, *, after: str | None = None, limit: int = 100
    ) -> dict[str, Any]:
        if after is not None:
            after = _hex32(after, "usage_error")
        _uint(limit, "usage_error")
        if not 1 <= limit <= 100:
            raise GatewayError("usage_error")
        with self._workbench_http_read() as (conn, meta):
            if after is None:
                rows = conn.execute(
                    "SELECT record_id FROM pointers "
                    "ORDER BY record_id LIMIT ?",
                    (limit + 1,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT record_id FROM pointers WHERE record_id > ? "
                    "ORDER BY record_id LIMIT ?",
                    (after, limit + 1),
                ).fetchall()
            truncated = len(rows) > limit
            rows = rows[:limit]
            records = []
            for row in rows:
                record = self._load_active_record(
                    conn, meta, row["record_id"]
                )
                if record is None:
                    raise GatewayError("record_unverified")
                records.append(self._workbench_http_record_row(record))
            return {
                "records": records,
                "next_after": (
                    records[-1]["record_id"]
                    if truncated and records
                    else None
                ),
            }

    def workbench_http_record(self, record_id: str) -> dict[str, Any]:
        record_id = _hex32(record_id, "usage_error")
        with self._workbench_http_read() as (conn, meta):
            record = self._load_active_record(conn, meta, record_id)
            if record is None:
                raise GatewayError("record_missing")
            attachments = []
            for member in record["attachments"]:
                attachments.append(
                    {
                        "attachment_id": member["attachment_id"],
                        "role": member["role"],
                        "source_name": member["source_name"],
                        "bytes": member["bytes"],
                        "sha256": member["sha256"],
                        "package_path": "/".join(
                            (
                                LIBRARY_DIR,
                                PACKAGES_DIR,
                                _safe_child(member["package"], "state_invalid"),
                            )
                        ),
                    }
                )
            return {
                **self._workbench_http_record_row(record),
                "fields": copy.deepcopy(record["fields"]),
                "version": copy.deepcopy(record["version"]),
                "attachments": attachments,
            }

    @staticmethod
    def _workbench_http_record_row(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "record_id": record["record_id"],
            "revision": record["revision"],
            "record_sha256": _digest(_pretty(record)),
            "title": record["fields"].get("title"),
            "doi": record["fields"].get("DOI") or record["doi_key"],
            "category": record["category"],
            "version": copy.deepcopy(record["version"]),
            "attachment_count": len(record["attachments"]),
        }

    def _workbench_http_plan_view(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan_id: str,
    ) -> dict[str, Any]:
        self.require_workbench_http_plan(conn, plan_id, meta)
        row, plan, plan_sha = self._fetch_plan(conn, plan_id)
        self._validate_plan(plan, row, meta)
        before = plan["before"]
        candidate_sources = None
        if plan["candidate_id"] is not None:
            candidate = self._fetch_candidate(conn, plan["candidate_id"])
            candidate_sources = [
                {
                    "kind": source["kind"],
                    "name": _basename(source["path"]),
                    "bytes": source["bytes"],
                    "sha256": source["sha256"],
                    "status": source["status"],
                }
                for source in candidate["sources"]
            ]
        attachment = None
        if plan["operation"] == "link-attachment":
            member = plan["attachment"]
            subplan = plan.get("attachment_plan")
            attachment = {
                "attachment_id": member["attachment_id"],
                "role": member["role"],
                "name": member["source_name"],
                "bytes": member["bytes"],
                "sha256": member["sha256"],
                "package_path": "/".join(
                    (
                        LIBRARY_DIR,
                        PACKAGES_DIR,
                        _safe_child(member["package"], "plan_invalid"),
                    )
                ),
                "plan_sha256": (
                    subplan.get("plan_sha256")
                    if isinstance(subplan, dict)
                    else None
                ),
            }
        approval_row = self._fetch_approval(conn, plan_id)
        approval = (
            None
            if approval_row is None
            else {
                "plan_sha256": approval_row["plan_sha256"],
                "approved_at": approval_row["approved_at"],
            }
        )
        intent = self._fetch_intent(conn, plan_id)
        if intent is None:
            execution = None
        elif intent["result_json"] is None:
            execution = {
                "status": intent["state"],
                "plan_sha256": intent["plan_sha256"],
                "generation": intent["lease_generation"],
            }
        else:
            execution = self._load_result(
                intent["result_json"], "state_mismatch"
            )
        effect_proven = False
        if (
            intent is not None
            and intent["state"] == "complete"
            and row["status"] == "applied"
        ):
            effect_proven = self._workbench_http_p2_effect_proven(
                conn, meta, plan_id, plan_sha
            )
            if not effect_proven:
                execution = {
                    "status": "verification_pending",
                    "plan_sha256": plan_sha,
                    "generation": intent["lease_generation"],
                }
            elif plan["operation"] == "link-attachment":
                member = plan["attachment"]
                execution = copy.deepcopy(execution)
                execution["link_effect"] = {
                    "payload_sha256": member["sha256"],
                    "package_path": attachment["package_path"],
                }
        return {
            "plan_id": plan_id,
            "plan_sha256": plan_sha,
            "operation": plan["operation"],
            "candidate_id": plan["candidate_id"],
            "record_id": plan["record"]["record_id"],
            "revision_before": plan["record"]["revision_before"],
            "revision_after": plan["record"]["revision_after"],
            "category": plan["category"],
            "category_before": (
                None if before is None else before["category"]
            ),
            "fields_before": (
                None if before is None else copy.deepcopy(before["fields"])
            ),
            "fields_after": copy.deepcopy(plan["after"]["fields"]),
            "record_sha256_before": plan["target_digest"],
            "record_sha256_after": plan["after_digest"],
            "candidate_evidence_sha256": plan[
                "candidate_evidence_sha256"
            ],
            "sources": candidate_sources,
            "attachment": attachment,
            "changed": plan["changed"],
            "no_op": plan.get("no_op")
            or (
                "unchanged"
                if not plan["changed"] and plan["operation"] == "update"
                else (
                    "already_linked"
                    if not plan["changed"]
                    and plan["operation"] == "link-attachment"
                    else None
                )
            ),
            "changes": copy.deepcopy(plan["changes"]),
            "target_path": plan["record"]["path"],
            "backup_path": plan["backup"]["directory"],
            "status": row["status"],
            "approval": approval,
            "execution": execution,
            "created_at": plan["created_at"],
        }

    def workbench_http_plan(self, plan_id: str) -> dict[str, Any]:
        plan_id = _hex64(plan_id, "usage_error")
        with self._workbench_http_read() as (conn, meta):
            return self._workbench_http_plan_view(conn, meta, plan_id)

    def workbench_http_plans(
        self, *, limit: int = 100
    ) -> dict[str, Any]:
        _uint(limit, "usage_error")
        if not 1 <= limit <= 500:
            raise GatewayError("usage_error")
        with self._workbench_http_read() as (conn, meta):
            rows = conn.execute(
                "SELECT p.plan_id FROM plans AS p "
                "JOIN meta AS a ON a.key = "
                "'rla.workbench.http.v1.plan.' || p.plan_id "
                "ORDER BY p.created_at DESC, p.plan_id DESC LIMIT ?",
                (limit + 1,),
            ).fetchall()
            truncated = len(rows) > limit
            plans = [
                self._workbench_http_plan_view(
                    conn, meta, row["plan_id"]
                )
                for row in rows[:limit]
            ]
            return {"plans": plans, "truncated": truncated}

    @contextlib.contextmanager
    def _write_transaction(self, conn: sqlite3.Connection):
        # The hook deliberately runs before BEGIN IMMEDIATE so regression
        # tests can commit a concurrent schema change in this narrow window.
        self._hook("before_write_lock")
        with _transaction(conn):
            self._assert_write_compatibility(conn)
            yield

    def _readonly_compatibility_state(
        self, *, include_pending: bool = False
    ) -> dict[str, Any]:
        """Shared read-only marker, layout and metadata check for P2 state."""

        root = self._root
        try:
            _attachment_import._verify_directory(root, "state_invalid")
        except _attachment_import.ImportFailure as exc:
            raise GatewayError(
                _compatibility_import_error_code(exc)
            ) from None

        marker_path = _marker_path(root)
        database_path = _db_path(root)
        try:
            marker_info = os.lstat(marker_path)
        except FileNotFoundError:
            raise GatewayError("state_missing") from None
        except OSError:
            raise GatewayError("state_unavailable") from None
        try:
            _attachment_import._files._plain_file_stat(marker_info)
        except _attachment_import._files.InputUnreadable:
            raise GatewayError("state_invalid") from None

        try:
            _attachment_import._verify_directory(
                _join(root, STATE_DIR), "state_invalid"
            )
        except _attachment_import.ImportFailure as exc:
            raise GatewayError(
                _compatibility_import_error_code(exc)
            ) from None

        try:
            database_info = os.lstat(database_path)
        except FileNotFoundError:
            raise GatewayError("state_missing") from None
        except NotADirectoryError:
            raise GatewayError("state_invalid") from None
        except PermissionError:
            raise GatewayError("state_unavailable") from None
        except OSError:
            raise GatewayError("state_unavailable") from None
        try:
            _attachment_import._files._plain_file_stat(database_info)
        except _attachment_import._files.InputUnreadable:
            raise GatewayError("state_invalid") from None

        try:
            entries = set(os.listdir(root))
            expected = {
                MARKER_NAME, INBOX_DIR, LIBRARY_DIR, STATE_DIR, BACKUPS_DIR
            }
            if entries != expected:
                raise GatewayError("state_invalid")
            for name in (INBOX_DIR, LIBRARY_DIR, STATE_DIR, BACKUPS_DIR):
                _attachment_import._verify_directory(
                    _join(root, name), "state_invalid"
                )
            if set(os.listdir(_join(root, LIBRARY_DIR))) != {
                RECORDS_DIR, PACKAGES_DIR
            }:
                raise GatewayError("state_invalid")
            for name in (RECORDS_DIR, PACKAGES_DIR):
                _attachment_import._verify_directory(
                    _join(root, LIBRARY_DIR, name), "state_invalid"
                )
            state_dir = _join(root, STATE_DIR)
            state_entries = set(os.listdir(state_dir))
            allowed = {
                DB_NAME,
                DB_NAME + "-wal",
                DB_NAME + "-shm",
                DB_NAME + "-journal",
                RESTORE_PLAN_NAME,
            }
            if DB_NAME not in state_entries or not state_entries.issubset(allowed):
                raise GatewayError("state_invalid")
            for suffix in ("", "-wal", "-shm", "-journal"):
                path = _join(state_dir, DB_NAME + suffix)
                try:
                    info = os.lstat(path)
                except FileNotFoundError:
                    if suffix:
                        continue
                    raise GatewayError("state_missing") from None
                except PermissionError:
                    raise GatewayError("state_unavailable") from None
                except OSError:
                    raise GatewayError("state_unavailable") from None
                try:
                    _attachment_import._files._plain_file_stat(info)
                except _attachment_import._files.InputUnreadable:
                    raise GatewayError("state_invalid") from None
            restore_plan = _join(state_dir, RESTORE_PLAN_NAME)
            if os.path.lexists(restore_plan):
                info = os.lstat(restore_plan)
                try:
                    _attachment_import._files._plain_file_stat(info)
                except _attachment_import._files.InputUnreadable:
                    raise GatewayError("state_invalid") from None
        except GatewayError:
            raise
        except PermissionError:
            raise GatewayError("state_unavailable") from None
        except OSError:
            raise GatewayError("state_unavailable") from None
        except _attachment_import.ImportFailure as exc:
            raise GatewayError(
                _compatibility_import_error_code(exc)
            ) from None

        try:
            marker = _load_marker(root)
        except GatewayError as exc:
            if exc.code == "workspace_uninitialized":
                raise GatewayError("state_missing") from None
            if exc.code == "invalid_marker":
                raise GatewayError(
                    _compatibility_import_error_code(exc)
                ) from None
            if exc.code == "state_mismatch":
                raise GatewayError("state_invalid") from None
            raise
        conn = None
        pending_writes = False
        try:
            conn = _state_compat.open_readonly_database(
                database_path, timeout=10.0
            )
            _state_compat.begin_readonly_snapshot(conn)
            if not _state_compat.layout_matches(conn, "intake"):
                raise GatewayError("state_invalid")
            try:
                meta = _read_meta(conn, sqlite_error_code=None)
                _compare_marker(marker, meta)
            except GatewayError:
                raise GatewayError("state_invalid") from None
            if include_pending:
                pending_writes = (
                    conn.execute(
                        "SELECT 1 FROM intents "
                        "WHERE state IN ('claimed', 'partial') LIMIT 1"
                    ).fetchone()
                    is not None
                    or conn.execute(
                        "SELECT 1 FROM plans "
                        "WHERE status = 'applying' LIMIT 1"
                    ).fetchone()
                    is not None
                )
            conn.execute("COMMIT")
        except GatewayError:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            code = getattr(exc, "sqlite_errorcode", None)
            base = code & 0xFF if isinstance(code, int) else None
            if base in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise GatewayError("busy") from None
            if base in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
                raise GatewayError("state_invalid") from None
            raise GatewayError("state_unavailable") from None
        except (OSError, ValueError):
            raise GatewayError("state_unavailable") from None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

        baseline = _state_compat.INTAKE_LAYOUT
        return {
            "marker": marker,
            "meta": meta,
            "layout_sha256": baseline.sha256,
            "pending_writes": pending_writes,
        }

    def check_compatibility(self) -> dict[str, Any]:
        """Read-only compatibility report with the original seven fields."""

        state = self._readonly_compatibility_state()
        baseline = _state_compat.INTAKE_LAYOUT
        return {
            "kind": "rla_intake_state_check",
            "layout_sha256": baseline.sha256,
            "schema_version": 1,
            "status": "compatible",
            "store": baseline.store,
            "store_id": state["marker"]["workspace_id"],
            "store_schema_version": SCHEMA_VERSION,
        }

    def probe_recovery_readiness(self) -> dict[str, Any]:
        """Project recovery state from the same read-only compatibility view."""

        state = self._readonly_compatibility_state(include_pending=True)
        meta = state["meta"]
        source = meta["catalog_source"]
        catalog_workspace_id = None
        try:
            catalog_workspace_id = _hex32(
                source.get("workspace_id"), "state_mismatch"
            )
        except GatewayError:
            pass
        return {
            "store_id": state["marker"]["workspace_id"],
            "store_schema_version": SCHEMA_VERSION,
            "layout_sha256": state["layout_sha256"],
            "catalog_workspace_id": catalog_workspace_id,
            "catalog_source_sha256": meta["catalog_source_sha256"],
            "paused": meta["paused"],
            "restore_state": meta["restore_state"],
            "pending_writes": state["pending_writes"],
        }

    @contextlib.contextmanager
    def _open(self):
        try:
            _attachment_import._verify_directory(self._root, "invalid_root")
        except _attachment_import.ImportFailure:
            raise GatewayError("invalid_root") from None
        marker = _load_marker(self._root)
        _check_layout(self._root)
        self._probe_readonly(marker)
        conn = _connect(self._root)
        try:
            try:
                conn.execute("BEGIN DEFERRED")
                meta = self._check_database_compatibility(conn, marker)
                self._assert_catalog_workspace(meta)
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                if conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise GatewayError(
                    _sqlite_compatibility_error_code(exc)
                ) from None
            except BaseException:
                if conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise
            yield conn, meta
        finally:
            conn.close()

    def _require_writable(self, meta: dict[str, Any]) -> None:
        if meta["paused"]:
            raise GatewayError("workspace_paused")
        if meta["restore_state"] in ("staged", "in_progress", "partial"):
            raise GatewayError("restore_pending")

    # -- reads -------------------------------------------------------------

    def categories(self) -> list[str]:
        with self._open() as (_, meta):
            return list(meta["categories"])

    def _load_active_record(
        self, conn: sqlite3.Connection, meta: dict[str, Any], record_id: str
    ) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT revision, digest FROM pointers WHERE record_id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return None
        _, record, digest = _read_record_file(
            self._root,
            record_id,
            row["revision"],
            "record_unverified",
            categories=meta["categories"],
        )
        if digest != row["digest"]:
            raise GatewayError("record_drift")
        return record

    def _load_active_records(
        self, conn: sqlite3.Connection, meta: dict[str, Any]
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT record_id FROM pointers ORDER BY record_id"
        ).fetchall()
        records = []
        for row in rows:
            record = self._load_active_record(conn, meta, row["record_id"])
            if record is not None:
                records.append(record)
        return records

    def records(self) -> list[dict[str, Any]]:
        with self._open() as (conn, meta):
            return copy.deepcopy(self._load_active_records(conn, meta))

    def status(self) -> dict[str, Any]:
        with self._open() as (conn, meta):
            counts: dict[str, int] = {}
            for key, statement in (
                ("candidates", "SELECT COUNT(*) FROM candidates"),
                ("records", "SELECT COUNT(DISTINCT record_id) FROM records"),
                ("record_versions", "SELECT COUNT(*) FROM records"),
                ("plans", "SELECT COUNT(*) FROM plans"),
                ("approvals", "SELECT COUNT(*) FROM approvals"),
                ("intents", "SELECT COUNT(*) FROM intents"),
                ("leases", "SELECT COUNT(*) FROM leases"),
            ):
                counts[key] = int(conn.execute(statement).fetchone()[0])
            pointers = conn.execute(
                "SELECT record_id, revision FROM pointers ORDER BY record_id"
            ).fetchall()
            last_plan_row = conn.execute(
                "SELECT plan_id, operation, status, created_at FROM plans "
                "ORDER BY created_at DESC, plan_id DESC LIMIT 1"
            ).fetchone()
            last_plan = (
                {
                    "plan_id": last_plan_row["plan_id"],
                    "operation": last_plan_row["operation"],
                    "status": last_plan_row["status"],
                }
                if last_plan_row is not None
                else None
            )
            return {
                "workspace_id": meta["workspace_id"],
                "paused": meta["paused"],
                "restore_state": meta["restore_state"],
                "restore_digest": meta["restore_digest"],
                "restore_result": copy.deepcopy(meta["restore_result"]),
                "categories": list(meta["categories"]),
                "catalog_source_sha256": meta["catalog_source_sha256"],
                "counts": counts,
                "active_revisions": {
                    row["record_id"]: row["revision"] for row in pointers
                },
                "last_plan": last_plan,
            }

    # -- candidates --------------------------------------------------------

    def store_candidate(
        self,
        candidate: Any,
        *,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        normalized = _normalize_candidate(candidate)
        payload = _compact(normalized)
        digest = _digest(payload)
        identity = _candidate_identity(normalized)
        now = _iso(self._now())
        text = payload.decode("utf-8")
        with self._open() as (conn, meta):
            self._require_writable(meta)
            with self._write_transaction(conn):
                if _http_commit is not None:
                    self._assert_catalog_workspace(meta)
                    self._validate_workbench_candidate_sources(
                        normalized, recheck_sources=True
                    )
                row = conn.execute(
                    "SELECT status, identity_sha256, payload, digest, stored_at "
                    "FROM candidates WHERE candidate_id = ?",
                    (normalized["candidate_id"],),
                ).fetchone()
                if row is not None:
                    differs = (
                        row["payload"] != text
                        or row["digest"] != digest
                        or row["status"] != normalized["status"]
                    )
                    if differs:
                        if _http_commit is None:
                            raise GatewayError("candidate_conflict")
                        previous = self._fetch_candidate(
                            conn, normalized["candidate_id"]
                        )
                        if (
                            row["identity_sha256"] != identity
                            or _candidate_identity(previous) != identity
                        ):
                            raise GatewayError("candidate_conflict")
                        # Candidate rows are immutable. A repeated explicit
                        # selection may have newer duplicate/category review
                        # evidence; return that projection without replacing
                        # the stored candidate or admitting it as a new plan.
                        stored = copy.deepcopy(normalized)
                        review_projection = True
                        created = False
                        stored_at = row["stored_at"]
                    else:
                        if row["identity_sha256"] != identity:
                            raise GatewayError("candidate_conflict")
                        stored = json.loads(row["payload"])
                        review_projection = False
                        created = False
                        stored_at = row["stored_at"]
                else:
                    conn.execute(
                        "INSERT INTO candidates(candidate_id, status, "
                        "identity_sha256, payload, digest, created_at, stored_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)",
                        (
                            normalized["candidate_id"],
                            normalized["status"],
                            identity,
                            text,
                            digest,
                            now,
                            now,
                        ),
                    )
                    stored = copy.deepcopy(normalized)
                    review_projection = False
                    created = True
                    stored_at = now
                stored["created"] = created
                stored["stored_at"] = stored_at
                if _http_commit is not None:
                    stored["http_review_projection"] = review_projection
                    _http_commit(conn, copy.deepcopy(stored), meta)
        return stored

    def _fetch_candidate(
        self, conn: sqlite3.Connection, candidate_id: str
    ) -> dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if row is None:
            raise GatewayError("candidate_missing")
        try:
            payload = row["payload"].encode("utf-8")
        except UnicodeEncodeError:
            raise GatewayError("candidate_invalid") from None
        if _digest(payload) != row["digest"]:
            raise GatewayError("candidate_invalid")
        try:
            value = json.loads(row["payload"])
        except (json.JSONDecodeError, ValueError, RecursionError):
            raise GatewayError("candidate_invalid") from None
        normalized = _normalize_candidate(value)
        if _compact(normalized) != payload:
            raise GatewayError("candidate_invalid")
        if normalized["candidate_id"] != row["candidate_id"]:
            raise GatewayError("candidate_invalid")
        if normalized["status"] != row["status"]:
            raise GatewayError("candidate_invalid")
        if _candidate_identity(normalized) != row["identity_sha256"]:
            raise GatewayError("candidate_invalid")
        return normalized

    # -- planning ----------------------------------------------------------

    def plan(
        self,
        operation: Any,
        *,
        candidate_id: Any = None,
        target: Any = None,
        category: Any = None,
        file: Any = None,
        role: Any = None,
        expected_revision: Any = None,
        expected_record_sha256: Any = None,
        expected_candidate_evidence_sha256: Any = None,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        op = _text(operation, "usage_error", limit=32)
        if op not in OPERATIONS:
            raise GatewayError("usage_error")
        cid: str | None = None
        target_value: str | None = None
        category_value: str | None = None
        file_value: str | None = None
        role_value: str | None = None
        expected_revision_value: int | None = None
        expected_record_sha_value: str | None = None
        expected_candidate_evidence_value: str | None = None
        if op in ("create", "update"):
            cid = _hex64(candidate_id, "usage_error")
            if op == "create":
                if target is not None or file is not None or role is not None:
                    raise GatewayError("usage_error")
            else:
                if file is not None or role is not None:
                    raise GatewayError("usage_error")
                target_value = _hex32(target, "usage_error")
                if expected_revision is not None:
                    expected_revision_value = _uint(
                        expected_revision, "usage_error"
                    )
                if expected_record_sha256 is not None:
                    expected_record_sha_value = _hex64(
                        expected_record_sha256, "usage_error"
                    )
                if expected_candidate_evidence_sha256 is not None:
                    expected_candidate_evidence_value = _hex64(
                        expected_candidate_evidence_sha256, "usage_error"
                    )
            if category is not None:
                category_value = _text(category, "usage_error", limit=MAX_NAME_CHARS)
        else:
            if candidate_id is not None or category is not None:
                raise GatewayError("usage_error")
            if target is None or file is None or role is None:
                raise GatewayError("usage_error")
            target_value = _hex32(target, "usage_error")
            role_value = (
                role
                if isinstance(role, str)
                and role in _attachment_import.ROLES
                else None
            )
            if role_value is None:
                raise GatewayError("usage_error")
            file_value = _path_argument(file, "usage_error")
            if expected_revision is not None:
                expected_revision_value = _uint(
                    expected_revision, "usage_error"
                )
            if expected_record_sha256 is not None:
                expected_record_sha_value = _hex64(
                    expected_record_sha256, "usage_error"
                )

        if _http_commit is not None:
            if op == "create":
                if any(
                    value is not None
                    for value in (
                        expected_revision_value,
                        expected_record_sha_value,
                        expected_candidate_evidence_value,
                    )
                ):
                    raise GatewayError("usage_error")
            else:
                if (
                    expected_revision_value is None
                    or expected_revision_value < 1
                    or expected_record_sha_value is None
                ):
                    raise GatewayError("usage_error")
                if op == "update" and expected_candidate_evidence_value is None:
                    raise GatewayError("usage_error")
                if op == "link-attachment" and (
                    expected_candidate_evidence_value is not None
                ):
                    raise GatewayError("usage_error")

        with self._open() as (conn, meta):
            self._require_writable(meta)
            now = self._now()
            now_text = _iso(now)
            if _http_commit is not None:
                with self._write_transaction(conn):
                    if op in ("create", "update"):
                        candidate = self._fetch_candidate(conn, cid)
                        self.require_workbench_http_candidate(
                            conn,
                            candidate,
                            meta,
                            recheck_sources=True,
                        )
                        if (
                            op == "update"
                            and _candidate_evidence(candidate)
                            != expected_candidate_evidence_value
                        ):
                            raise GatewayError("candidate_changed")
                    if op in ("update", "link-attachment"):
                        selected = self._load_active_record(
                            conn, meta, target_value
                        )
                        if (
                            selected is None
                            or selected["revision"] != expected_revision_value
                            or _digest(_pretty(selected))
                            != expected_record_sha_value
                        ):
                            raise GatewayError("target_changed")
                    if op == "create":
                        plan_doc = self._build_create_plan(
                            conn, meta, cid, category_value, now_text
                        )
                    elif op == "update":
                        plan_doc = self._build_update_plan(
                            conn, meta, cid, target_value, category_value, now_text
                        )
                    else:
                        plan_doc = self._build_link_plan(
                            conn,
                            meta,
                            target_value,
                            file_value,
                            role_value,
                            now_text,
                        )
                    return self._store_plan(
                        conn, plan_doc, _http_commit=_http_commit, meta=meta
                    )
            if op == "create":
                plan_doc = self._build_create_plan(
                    conn, meta, cid, category_value, now_text
                )
            elif op == "update":
                plan_doc = self._build_update_plan(
                    conn, meta, cid, target_value, category_value, now_text
                )
            else:
                plan_doc = self._build_link_plan(
                    conn,
                    meta,
                    target_value,
                    file_value,
                    role_value,
                    now_text,
                )
            return self._store_plan(conn, plan_doc)

    def _category_from_candidate(
        self,
        meta: dict[str, Any],
        category: str | None,
        candidate: dict[str, Any],
    ) -> str:
        if category is not None:
            return self._existing_category(meta, category)
        matches: list[str] = []
        seen: set[str] = set()
        for entry in candidate["category_candidates"]:
            name = entry["name"]
            if name in meta["categories"] and name not in seen:
                seen.add(name)
                matches.append(name)
        if len(matches) == 1:
            return matches[0]
        raise GatewayError(
            "category_required", evidence={"candidates": matches}
        )

    def _existing_category(
        self, meta: dict[str, Any], category: Any
    ) -> str:
        value = _text(category, "usage_error", limit=MAX_NAME_CHARS)
        if value not in meta["categories"]:
            raise GatewayError("unknown_category")
        return value

    def _package_evidence(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        record: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        if record is None:
            return []
        evidence: list[dict[str, Any]] = []
        for member in record["attachments"]:
            first = self._first_attachment_revision(
                conn,
                meta,
                record["record_id"],
                member["attachment_id"],
                record["revision"],
            )
            projection = _verify_package(
                _packages_root(self._root),
                member=member,
                record_id=record["record_id"],
                item_version=first,
                code="package_unverified",
            )
            evidence.append(
                {
                    "attachment_id": member["attachment_id"],
                    "role": member["role"],
                    "package": member["package"],
                    "sha256": member["sha256"],
                    "bytes": member["bytes"],
                    "revision": first,
                    "plan_sha256": projection["plan_sha256"],
                }
            )
        return evidence

    def _build_create_plan(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        candidate_id: str,
        category: str | None,
        now: str,
    ) -> dict[str, Any]:
        candidate = self._fetch_candidate(conn, candidate_id)
        _validate_candidate_gate(candidate)
        chosen = self._category_from_candidate(meta, category, candidate)
        active = self._load_active_records(conn, meta)
        conflicts = _identity_conflicts(candidate, active)
        if conflicts:
            raise GatewayError(
                "duplicate_conflict",
                evidence={"conflicts": conflicts},
            )
        record_id = candidate_id[:32]
        if any(record["record_id"] == record_id for record in active):
            raise GatewayError("record_conflict")
        path = _record_dir(self._root, record_id)
        if os.path.lexists(path):
            try:
                _attachment_import._verify_directory(path, "record_conflict")
                if os.listdir(path):
                    raise GatewayError("record_conflict")
            except (OSError, ValueError):
                raise GatewayError("record_conflict") from None
            except _attachment_import.ImportFailure:
                raise GatewayError("record_conflict") from None

        after = _validate_record(
            {
                "kind": RECORD_KIND,
                "schema_version": SCHEMA_VERSION,
                "record_id": record_id,
                "revision": 1,
                "fields": copy.deepcopy(candidate["fields"]),
                "doi_key": candidate["doi_key"],
                "version": copy.deepcopy(candidate["version"]),
                "original_pdf_sha256": candidate["original_pdf_sha256"],
                "category": chosen,
                "attachments": [],
                "created_at": now,
                "updated_at": now,
                "source_candidate_id": candidate_id,
            },
            code="candidate_invalid",
            categories=meta["categories"],
        )
        seed = self._plan_seed(
            meta,
            operation="create",
            candidate=candidate,
            target=None,
            target_record=None,
            category=chosen,
            after=after,
            source=None,
        )
        return self._plan_document(
            meta,
            seed,
            operation="create",
            candidate=candidate,
            target=None,
            category=chosen,
            before=None,
            after=after,
            changes=_changes(None, after),
            changed=True,
            created_at=now,
            package_evidence=[],
            extra={},
        )

    def _build_update_plan(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        candidate_id: str,
        target: str,
        category: str | None,
        now: str,
    ) -> dict[str, Any]:
        candidate = self._fetch_candidate(conn, candidate_id)
        _validate_candidate_gate(candidate)
        before = self._load_active_record(conn, meta, target)
        if before is None:
            raise GatewayError("record_missing")
        active = self._load_active_records(conn, meta)
        conflicts = _identity_conflicts(candidate, active, exclude=target)
        if conflicts:
            raise GatewayError(
                "duplicate_conflict",
                evidence={"conflicts": conflicts},
            )
        chosen = (
            before["category"]
            if category is None
            else self._existing_category(meta, category)
        )

        fields = copy.deepcopy(before["fields"])
        for key in FIELD_KEYS:
            value = candidate["fields"].get(key)
            if value is not None:
                fields[key] = copy.deepcopy(value)

        doi_key = before["doi_key"]
        if candidate["doi_key"] is not None:
            if (
                before["doi_key"] is not None
                and candidate["doi_key"] != before["doi_key"]
            ):
                raise GatewayError("doi_conflict")
            doi_key = candidate["doi_key"]

        candidate_version = candidate["version"]
        before_version = before["version"]
        if (
            candidate_version["kind"] != "unknown"
            and before_version["kind"] != "unknown"
            and candidate_version["kind"] != before_version["kind"]
        ):
            raise GatewayError("version_conflict")
        if (
            candidate_version["edition"] is not None
            and before_version["edition"] is not None
            and candidate_version["edition"] != before_version["edition"]
        ):
            raise GatewayError("version_conflict")
        version_kind = (
            candidate_version["kind"]
            if candidate_version["kind"] != "unknown"
            else before_version["kind"]
        )
        edition = (
            candidate_version["edition"]
            if candidate_version["edition"] is not None
            else before_version["edition"]
        )
        version = {"kind": version_kind, "edition": edition}

        original = before["original_pdf_sha256"]
        if candidate["original_pdf_sha256"] is not None:
            if (
                before["original_pdf_sha256"] is not None
                and candidate["original_pdf_sha256"]
                != before["original_pdf_sha256"]
            ):
                raise GatewayError("pdf_conflict")
            original = candidate["original_pdf_sha256"]

        merged = {
            "kind": RECORD_KIND,
            "schema_version": SCHEMA_VERSION,
            "record_id": target,
            "revision": before["revision"] + 1,
            "fields": fields,
            "doi_key": doi_key,
            "version": version,
            "original_pdf_sha256": original,
            "category": chosen,
            "attachments": copy.deepcopy(before["attachments"]),
            "created_at": before["created_at"],
            "updated_at": now,
            "source_candidate_id": candidate_id,
        }
        changes = _changes(before, merged)
        if not changes:
            after = copy.deepcopy(before)
            changed = False
        else:
            after = _validate_record(
                merged,
                code="state_invalid",
                categories=meta["categories"],
            )
            changed = True
        evidence = self._package_evidence(conn, meta, before)
        seed = self._plan_seed(
            meta,
            operation="update",
            candidate=candidate,
            target=target,
            target_record=before,
            category=chosen,
            after=after,
            source=None,
        )
        return self._plan_document(
            meta,
            seed,
            operation="update",
            candidate=candidate,
            target=target,
            category=chosen,
            before=before,
            after=after,
            changes=[] if not changed else changes,
            changed=changed,
            created_at=now,
            package_evidence=evidence,
            extra={"no_op": "unchanged"} if not changed else {},
        )

    def _build_link_plan(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        target: str,
        file_path: str,
        role: str,
        now: str,
    ) -> dict[str, Any]:
        before = self._load_active_record(conn, meta, target)
        if before is None:
            raise GatewayError("record_missing")
        inbox = _join(self._root, INBOX_DIR)
        if _dirname(file_path) != inbox:
            raise GatewayError("file_invalid")
        source_name = _safe_child(_basename(file_path), "file_invalid")
        if not os.path.lexists(file_path):
            raise GatewayError("file_missing")
        try:
            measured = _attachment_import._measure_source(file_path)
        except _attachment_import.ImportFailure:
            raise GatewayError("file_invalid") from None
        if measured["bytes"] > MAX_ATTACHMENT_BYTES:
            raise GatewayError("file_invalid")

        attachment_id = _attachment_id(
            target, role, measured["sha256"]
        )
        existing = [
            member
            for member in before["attachments"]
            if member["attachment_id"] == attachment_id
        ]
        evidence = self._package_evidence(conn, meta, before)
        if existing:
            member = existing[0]
            first = self._first_attachment_revision(
                conn, meta, target, attachment_id, before["revision"]
            )
            _verify_package(
                _packages_root(self._root),
                member=member,
                record_id=target,
                item_version=first,
                code="package_unverified",
            )
            source = {
                "path": file_path,
                "name": source_name,
                "bytes": measured["bytes"],
                "sha256": measured["sha256"],
                "role": role,
            }
            seed = self._plan_seed(
                meta,
                operation="link-attachment",
                candidate=None,
                target=target,
                target_record=before,
                category=before["category"],
                after=before,
                source=source,
            )
            return self._plan_document(
                meta,
                seed,
                operation="link-attachment",
                candidate=None,
                target=target,
                category=before["category"],
                before=before,
                after=before,
                changes=[],
                changed=False,
                created_at=now,
                package_evidence=evidence,
                extra={
                    "attachment": member,
                    "source": source,
                    "attachment_plan": None,
                    "no_op": "already_linked",
                },
            )

        package = _package_name(target, role, measured["sha256"])
        member = {
            "attachment_id": _attachment_id(
                target, role, measured["sha256"]
            ),
            "role": role,
            "sha256": measured["sha256"],
            "bytes": measured["bytes"],
            "package": package,
            "source_name": source_name,
        }
        attachments = copy.deepcopy(before["attachments"]) + [member]
        attachments.sort(
            key=lambda entry: (entry["role"], entry["attachment_id"])
        )
        merged = {
            "kind": RECORD_KIND,
            "schema_version": SCHEMA_VERSION,
            "record_id": target,
            "revision": before["revision"] + 1,
            "fields": copy.deepcopy(before["fields"]),
            "doi_key": before["doi_key"],
            "version": copy.deepcopy(before["version"]),
            "original_pdf_sha256": before["original_pdf_sha256"],
            "category": before["category"],
            "attachments": attachments,
            "created_at": before["created_at"],
            "updated_at": now,
            "source_candidate_id": before["source_candidate_id"],
        }
        after = _validate_record(
            merged, code="state_invalid", categories=meta["categories"]
        )
        envelope = self._freeze_link_package(
            meta,
            record_id=target,
            revision=after["revision"],
            member=member,
            source_path=file_path,
            source_name=source_name,
            role=role,
        )
        source = {
            "path": file_path,
            "name": source_name,
            "bytes": measured["bytes"],
            "sha256": measured["sha256"],
            "role": role,
        }
        seed = self._plan_seed(
            meta,
            operation="link-attachment",
            candidate=None,
            target=target,
            target_record=before,
            category=before["category"],
            after=after,
            source=source,
        )
        return self._plan_document(
            meta,
            seed,
            operation="link-attachment",
            candidate=None,
            target=target,
            category=before["category"],
            before=before,
            after=after,
            changes=_changes(before, after),
            changed=True,
            created_at=now,
            package_evidence=evidence,
            extra={
                "attachment": member,
                "source": source,
                "attachment_plan": envelope,
            },
        )

    def _freeze_link_package(
        self,
        meta: dict[str, Any],
        *,
        record_id: str,
        revision: int,
        member: dict[str, Any],
        source_path: str,
        source_name: str,
        role: str,
    ) -> dict[str, Any]:
        packages_root = _packages_root(self._root)
        try:
            _attachment_import._verify_directory(packages_root, "package_failed")
        except _attachment_import.ImportFailure:
            raise GatewayError("package_failed") from None
        client = _SyntheticClient(
            meta["workspace_id"],
            record_id,
            revision,
            member["attachment_id"],
            source_path,
        )
        try:
            envelope = _attachment_import.freeze(
                client,
                meta["workspace_id"],
                record_id,
                member["attachment_id"],
                source_path,
                packages_root,
                member["package"],
                role,
            )
        except _attachment_import.ImportFailure as exc:
            if exc.code == "output_error":
                raise GatewayError("package_conflict") from None
            raise _map_import_failure(exc, default="package_failed") from None
        _validate_p0_envelope(
            envelope,
            member=member,
            record_id=record_id,
            item_version=revision,
            packages_root=packages_root,
            source_path=source_path,
            server_id=meta["workspace_id"],
            package_name=member["package"],
            code="package_failed",
        )
        if envelope["plan"]["source"].get("name") != source_name:
            raise GatewayError("package_failed")
        return envelope

    def _plan_seed(
        self,
        meta: dict[str, Any],
        *,
        operation: str,
        candidate: dict[str, Any] | None,
        target: str | None,
        target_record: dict[str, Any] | None,
        category: str,
        after: dict[str, Any],
        source: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            "kind": PLAN_KIND,
            "schema_version": SCHEMA_VERSION,
            "workspace_id": meta["workspace_id"],
            "operation": operation,
            "candidate_id": (
                candidate["candidate_id"] if candidate is not None else None
            ),
            "candidate_identity_sha256": (
                _candidate_identity(candidate)
                if candidate is not None
                else None
            ),
            "candidate_evidence_sha256": (
                _candidate_evidence(candidate)
                if candidate is not None
                else None
            ),
            "target": target,
            "target_revision": (
                target_record["revision"] if target_record is not None else 0
            ),
            "target_digest": (
                _digest(_pretty(target_record))
                if target_record is not None
                else None
            ),
            "category": category,
            "after_digest": _digest(_pretty(after)),
            "source": (
                {
                    "path": source["path"],
                    "name": source["name"],
                    "bytes": source["bytes"],
                    "sha256": source["sha256"],
                    "role": source["role"],
                }
                if source is not None
                else None
            ),
        }

    def _plan_document(
        self,
        meta: dict[str, Any],
        seed: dict[str, Any],
        *,
        operation: str,
        candidate: dict[str, Any] | None,
        target: str | None,
        category: str,
        before: dict[str, Any] | None,
        after: dict[str, Any],
        changes: list[dict[str, Any]],
        changed: bool,
        created_at: str,
        package_evidence: list[dict[str, Any]],
        extra: dict[str, Any],
    ) -> dict[str, Any]:
        plan_id = _digest(_compact(seed))
        seed_digest = plan_id
        revision_before = before["revision"] if before is not None else 0
        revision_after = after["revision"]
        if not changed:
            revision_after = revision_before
        record_id = after["record_id"]
        plan = {
            "kind": PLAN_KIND,
            "schema_version": SCHEMA_VERSION,
            "plan_id": plan_id,
            "seed_sha256": seed_digest,
            "workspace_id": meta["workspace_id"],
            "operation": operation,
            "created_at": created_at,
            "candidate_id": (
                candidate["candidate_id"] if candidate is not None else None
            ),
            "candidate_identity_sha256": seed["candidate_identity_sha256"],
            "candidate_evidence_sha256": seed["candidate_evidence_sha256"],
            "target": target,
            "category": category,
            "before": copy.deepcopy(before),
            "after": copy.deepcopy(after),
            "changes": copy.deepcopy(changes),
            "changed": changed,
            "package_evidence": copy.deepcopy(package_evidence),
            "record": {
                "record_id": record_id,
                "revision_before": revision_before,
                "revision_after": revision_after,
                "path": _record_path(self._root, record_id, revision_after),
                "baseline": "empty" if before is None else "record",
            },
            "backup": {
                "directory": _backup_dir(self._root, plan_id),
                "attempt_prefix": PLAN_ATTEMPT_PREFIX,
            },
            "target_digest": seed["target_digest"],
            "after_digest": seed["after_digest"],
        }
        plan.update(copy.deepcopy(extra))
        return plan

    def _store_plan(
        self,
        conn: sqlite3.Connection,
        plan: dict[str, Any],
        *,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = _pretty(plan)
        if len(payload) > MAX_PLAN_BYTES:
            raise GatewayError("plan_invalid")
        plan_sha256 = _digest(payload)
        plan_id = plan["plan_id"]
        seed_digest = plan["seed_sha256"]
        text = payload.decode("utf-8")
        with self._write_transaction(conn):
            if _http_commit is not None:
                if meta is None:
                    raise GatewayError("state_mismatch")
                if plan["candidate_id"] is not None:
                    self._http_admission(
                        conn,
                        "candidate",
                        plan["candidate_id"],
                        meta,
                    )
            row = conn.execute(
                "SELECT * FROM plans WHERE plan_id = ?", (plan_id,)
            ).fetchone()
            if row is not None:
                if _http_commit is not None:
                    try:
                        self._http_admission(conn, "plan", plan_id, meta)
                    except GatewayError as exc:
                        if exc.code == "plan_not_http_admitted":
                            raise GatewayError("plan_not_http_admitted") from None
                        raise
                if row["seed_sha256"] != seed_digest:
                    raise GatewayError("plan_conflict")
                if row["plan_sha256"] == plan_sha256 and row["plan_json"] == text:
                    stored_plan = plan
                    stored_sha = plan_sha256
                elif not plan["changed"]:
                    _existing_row, existing_plan, existing_sha = self._fetch_plan(
                        conn, plan_id
                    )
                    current_semantic = copy.deepcopy(plan)
                    existing_semantic = copy.deepcopy(existing_plan)
                    for value in (current_semantic, existing_semantic):
                        value.pop("created_at", None)
                        value.pop("no_op", None)
                    if (
                        existing_plan.get("changed") is not False
                        or existing_plan.get("operation") != plan["operation"]
                        or current_semantic != existing_semantic
                    ):
                        raise GatewayError("plan_conflict")
                    stored_plan = existing_plan
                    stored_sha = existing_sha
                else:
                    raise GatewayError("plan_conflict")
                status = row["status"]
            else:
                status = (
                    "unchanged" if not plan["changed"] else "planned"
                )
                conn.execute(
                    "INSERT INTO plans(plan_id, seed_sha256, operation, "
                    "candidate_id, target, plan_sha256, plan_json, status, "
                    "result_json, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                    (
                        plan_id,
                        seed_digest,
                        plan["operation"],
                        plan["candidate_id"],
                        plan["target"],
                        plan_sha256,
                        text,
                        status,
                        plan["created_at"],
                    ),
                )
                stored_plan = plan
                stored_sha = plan_sha256
            result = {
            "plan_id": plan_id,
            "plan_sha256": stored_sha,
            "status": status,
            "operation": stored_plan["operation"],
            "candidate_id": stored_plan["candidate_id"],
            "target": stored_plan["target"],
            "changed": stored_plan["changed"],
            "record_id": stored_plan["record"]["record_id"],
            "revision_before": stored_plan["record"]["revision_before"],
            "revision_after": stored_plan["record"]["revision_after"],
            "changes": copy.deepcopy(stored_plan["changes"]),
            "plan": copy.deepcopy(stored_plan),
            }
            if _http_commit is not None:
                _http_commit(conn, copy.deepcopy(result), meta)
        return result

    # -- approval ----------------------------------------------------------

    def approve(
        self,
        plan_id: Any,
        plan_sha256: Any,
        *,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        plan_value = _token(plan_id, "usage_error")
        approval_sha = _hex64(plan_sha256, "usage_error")
        with self._open() as (conn, meta):
            self._require_writable(meta)
            row, plan, stored_sha = self._fetch_plan(conn, plan_value)
            self._validate_plan(plan, row, meta)
            if approval_sha != stored_sha:
                raise GatewayError("plan_mismatch")
            now = _iso(self._now())
            with self._write_transaction(conn):
                if _http_commit is not None:
                    self.require_workbench_http_plan(
                        conn, plan_value, meta
                    )
                    if plan["candidate_id"] is not None:
                        self.require_workbench_http_candidate(
                            conn,
                            self._fetch_candidate(
                                conn, plan["candidate_id"]
                            ),
                            meta,
                            recheck_sources=True,
                        )
                existing = conn.execute(
                    "SELECT plan_sha256, approved_at FROM approvals "
                    "WHERE plan_id = ?",
                    (plan_value,),
                ).fetchone()
                if existing is not None:
                    if existing["plan_sha256"] != stored_sha:
                        raise GatewayError("approval_conflict")
                    approved_at = existing["approved_at"]
                    replayed = True
                else:
                    conn.execute(
                        "INSERT INTO approvals(plan_id, plan_sha256, "
                        "approved_at) VALUES(?, ?, ?)",
                        (plan_value, stored_sha, now),
                    )
                    approved_at = now
                    replayed = False
                result = {
            "status": "approved",
            "plan_id": plan_value,
            "plan_sha256": stored_sha,
            "approved_at": approved_at,
            "replayed": replayed,
                }
                if _http_commit is not None:
                    _http_commit(conn, copy.deepcopy(result), meta)
        return result

    def _fetch_plan(
        self, conn: sqlite3.Connection, plan_id: str
    ) -> tuple[sqlite3.Row, dict[str, Any], str]:
        row = conn.execute(
            "SELECT * FROM plans WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        if row is None:
            raise GatewayError("plan_missing")
        text = row["plan_json"]
        if not isinstance(text, str):
            raise GatewayError("plan_invalid")
        try:
            payload = text.encode("utf-8")
        except UnicodeEncodeError:
            raise GatewayError("plan_invalid") from None
        if len(payload) > MAX_PLAN_BYTES:
            raise GatewayError("plan_invalid")
        if _digest(payload) != row["plan_sha256"]:
            raise GatewayError("plan_invalid")
        try:
            plan = json.loads(text)
        except (json.JSONDecodeError, ValueError, RecursionError):
            raise GatewayError("plan_invalid") from None
        if not isinstance(plan, dict):
            raise GatewayError("plan_invalid")
        try:
            if _pretty(plan) != payload:
                raise GatewayError("plan_invalid")
        except GatewayError:
            raise GatewayError("plan_invalid") from None
        return row, plan, row["plan_sha256"]

    def _validate_plan(
        self,
        plan: dict[str, Any],
        row: sqlite3.Row,
        meta: dict[str, Any],
    ) -> None:
        code = "plan_invalid"
        required = {
            "kind",
            "schema_version",
            "plan_id",
            "seed_sha256",
            "workspace_id",
            "operation",
            "created_at",
            "candidate_id",
            "candidate_identity_sha256",
            "candidate_evidence_sha256",
            "target",
            "category",
            "before",
            "after",
            "changes",
            "changed",
            "record",
            "backup",
            "target_digest",
            "after_digest",
            "package_evidence",
        }
        if not required.issubset(plan):
            raise GatewayError(code)
        if plan.get("kind") != PLAN_KIND:
            raise GatewayError(code)
        if plan.get("schema_version") != SCHEMA_VERSION:
            raise GatewayError(code)
        if plan.get("plan_id") != row["plan_id"]:
            raise GatewayError(code)
        if plan.get("seed_sha256") != row["seed_sha256"]:
            raise GatewayError(code)
        if plan.get("workspace_id") != meta["workspace_id"]:
            raise GatewayError(code)
        operation = plan.get("operation")
        if operation not in OPERATIONS or operation != row["operation"]:
            raise GatewayError(code)
        if plan.get("candidate_id") != row["candidate_id"]:
            raise GatewayError(code)
        if plan.get("target") != row["target"]:
            raise GatewayError(code)
        if plan.get("candidate_id") is not None:
            _hex64(plan.get("candidate_id"), code)
            _hex64(plan.get("candidate_identity_sha256"), code)
            _hex64(plan.get("candidate_evidence_sha256"), code)
        elif (
            plan.get("candidate_identity_sha256") is not None
            or plan.get("candidate_evidence_sha256") is not None
        ):
            raise GatewayError(code)
        created = _parse_iso(plan.get("created_at"), code)
        if _iso(created) != plan.get("created_at"):
            raise GatewayError(code)
        changed = plan.get("changed")
        if changed is not True and changed is not False:
            raise GatewayError(code)
        record = plan.get("record")
        if not isinstance(record, dict):
            raise GatewayError(code)
        record_id = _hex32(record.get("record_id"), code)
        revision_before = _uint(record.get("revision_before"), code)
        revision_after = _uint(record.get("revision_after"), code)
        if record.get("path") != _record_path(
            self._root, record_id, revision_after
        ):
            raise GatewayError(code)
        if record.get("baseline") not in ("empty", "record"):
            raise GatewayError(code)
        before = plan.get("before")
        after = plan.get("after")
        if changed:
            if operation == "create":
                if (
                    before is not None
                    or record.get("baseline") != "empty"
                    or revision_before != 0
                    or revision_after != 1
                ):
                    raise GatewayError(code)
            else:
                if (
                    before is None
                    or record.get("baseline") != "record"
                    or revision_before < 1
                    or revision_after != revision_before + 1
                ):
                    raise GatewayError(code)
                validated_before = _validate_record(
                    before,
                    code=code,
                    record_id=record_id,
                    revision=revision_before,
                    categories=meta["categories"],
                )
                if validated_before != before:
                    raise GatewayError(code)
            validated_after = _validate_record(
                after,
                code=code,
                record_id=record_id,
                revision=revision_after,
                categories=meta["categories"],
            )
            if validated_after != after:
                raise GatewayError(code)
            if plan.get("after_digest") != _digest(_pretty(after)):
                raise GatewayError(code)
            if operation == "update" and plan.get("target_digest") != _digest(
                _pretty(before)
            ):
                raise GatewayError(code)
            if operation == "create" and plan.get("target_digest") is not None:
                raise GatewayError(code)
        else:
            if before is None or after != before:
                raise GatewayError(code)
            _validate_record(
                before,
                code=code,
                record_id=record_id,
                revision=revision_before,
                categories=meta["categories"],
            )
            if revision_after != revision_before:
                raise GatewayError(code)
            if operation == "create":
                raise GatewayError(code)
            if record.get("baseline") != "record":
                raise GatewayError(code)
            if plan.get("after_digest") != _digest(_pretty(after)):
                raise GatewayError(code)
            if plan.get("target_digest") != _digest(_pretty(before)):
                raise GatewayError(code)
        if operation == "create":
            if plan.get("target") is not None:
                raise GatewayError(code)
        else:
            if plan.get("target") != record_id:
                raise GatewayError(code)
        category = plan.get("category")
        if not isinstance(category, str) or category not in meta["categories"]:
            raise GatewayError(code)
        if after["category"] != category:
            raise GatewayError(code)
        changes = plan.get("changes")
        if not isinstance(changes, list):
            raise GatewayError(code)
        if not changed and changes:
            raise GatewayError(code)
        if changed and not changes:
            raise GatewayError(code)
        backup = plan.get("backup")
        if not isinstance(backup, dict):
            raise GatewayError(code)
        if backup.get("directory") != _backup_dir(
            self._root, plan["plan_id"]
        ):
            raise GatewayError(code)
        if backup.get("attempt_prefix") != PLAN_ATTEMPT_PREFIX:
            raise GatewayError(code)
        evidence = plan.get("package_evidence")
        if not isinstance(evidence, list):
            raise GatewayError(code)
        before_members = [] if before is None else before["attachments"]
        if len(evidence) != len(before_members):
            raise GatewayError(code)
        seen_evidence: set[str] = set()
        for entry in evidence:
            if not isinstance(entry, dict) or set(entry) != {
                "attachment_id",
                "role",
                "package",
                "sha256",
                "bytes",
                "revision",
                "plan_sha256",
            }:
                raise GatewayError(code)
            attachment_id = _hex32(entry.get("attachment_id"), code)
            if attachment_id in seen_evidence:
                raise GatewayError(code)
            seen_evidence.add(attachment_id)
            member = next(
                (
                    candidate
                    for candidate in before_members
                    if candidate["attachment_id"] == attachment_id
                ),
                None,
            )
            if member is None:
                raise GatewayError(code)
            for key in ("role", "package", "sha256", "bytes"):
                if entry.get(key) != member[key]:
                    raise GatewayError(code)
            evidence_revision = _uint(entry.get("revision"), code)
            if not 1 <= evidence_revision <= revision_before:
                raise GatewayError(code)
            _hex64(entry.get("plan_sha256"), code)
        if operation == "link-attachment":
            member = plan.get("attachment")
            if not isinstance(member, dict):
                raise GatewayError(code)
            member = _validate_attachment(member, code)
            if member not in after["attachments"]:
                raise GatewayError(code)
            source = plan.get("source")
            if not isinstance(source, dict):
                raise GatewayError(code)
            if (
                source.get("role") != member["role"]
                or source.get("bytes") != member["bytes"]
                or source.get("sha256") != member["sha256"]
                or not isinstance(source.get("name"), str)
                or not isinstance(source.get("path"), str)
            ):
                raise GatewayError(code)
            if changed and source.get("name") != member["source_name"]:
                raise GatewayError(code)
            _safe_child(source.get("name"), code)
            try:
                source_path = _attachment_import._normalize_absolute(
                    source.get("path"), allow_root=False, code=code
                )
            except _attachment_import.ImportFailure:
                raise GatewayError(code) from None
            if source_path != source.get("path"):
                raise GatewayError(code)
            if changed:
                _validate_p0_envelope(
                    plan.get("attachment_plan"),
                    member=member,
                    record_id=record_id,
                    item_version=revision_after,
                    packages_root=_packages_root(self._root),
                    source_path=source_path,
                    server_id=meta["workspace_id"],
                    package_name=member["package"],
                    code=code,
                )
            else:
                if plan.get("attachment_plan") is not None:
                    raise GatewayError(code)
                if plan.get("no_op") != "already_linked":
                    raise GatewayError(code)
        else:
            if plan.get("attachment") is not None:
                raise GatewayError(code)
            if plan.get("attachment_plan") is not None:
                raise GatewayError(code)

    # -- apply -------------------------------------------------------------

    def _fetch_approval(
        self, conn: sqlite3.Connection, plan_id: str
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM approvals WHERE plan_id = ?", (plan_id,)
        ).fetchone()

    def _fetch_intent(
        self, conn: sqlite3.Connection, plan_id: str
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM intents WHERE plan_id = ?", (plan_id,)
        ).fetchone()

    def _check_request_key(
        self, conn: sqlite3.Connection, plan_id: str, request_key: str
    ) -> None:
        row = conn.execute(
            "SELECT plan_id FROM request_keys WHERE request_key = ?",
            (request_key,),
        ).fetchone()
        if row is not None and row["plan_id"] != plan_id:
            raise GatewayError("idempotency_conflict")

    def _bind_request_key(
        self, conn: sqlite3.Connection, plan_id: str, request_key: str
    ) -> None:
        self._check_request_key(conn, plan_id, request_key)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO request_keys(request_key, plan_id, "
                "created_at) VALUES(?, ?, ?)",
                (request_key, plan_id, _iso(self._now())),
            )
        except sqlite3.IntegrityError:
            raise GatewayError("idempotency_conflict") from None

    def _load_result(self, value: Any, code: str) -> dict[str, Any]:
        if not isinstance(value, str) or not value:
            raise GatewayError(code)
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, ValueError, RecursionError):
            raise GatewayError(code) from None
        if not isinstance(parsed, dict):
            raise GatewayError(code)
        return parsed

    def apply(
        self,
        plan_id: Any,
        request_key: Any,
        *,
        _expected_plan_sha256: str | None = None,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        plan_value = _token(plan_id, "usage_error")
        request_value = _text(request_key, "usage_error", limit=512)
        expected_sha = (
            None
            if _expected_plan_sha256 is None
            else _hex64(_expected_plan_sha256, "usage_error")
        )
        with self._open() as (conn, meta):
            self._require_writable(meta)
            row, plan, plan_sha = self._fetch_plan(conn, plan_value)
            self._validate_plan(plan, row, meta)
            if expected_sha is not None and expected_sha != plan_sha:
                raise GatewayError("plan_mismatch")
            if _http_commit is not None:
                self.require_workbench_http_plan(conn, plan_value, meta)
            approval = self._fetch_approval(conn, plan_value)
            if approval is None:
                raise GatewayError("approval_missing")
            if approval["plan_sha256"] != plan_sha:
                raise GatewayError("plan_mismatch")
            self._check_request_key(conn, plan_value, request_value)
            intent = self._fetch_intent(conn, plan_value)
            if intent is not None:
                state = intent["state"]
                if state in ("complete", "unchanged"):
                    rejected_http_key = False
                    result = None
                    with self._write_transaction(conn):
                        current_row, current_plan, current_sha = (
                            self._fetch_plan(conn, plan_value)
                        )
                        if (
                            current_sha != plan_sha
                            or current_plan != plan
                            or (
                                expected_sha is not None
                                and current_sha != expected_sha
                            )
                        ):
                            raise GatewayError("plan_mismatch")
                        if _http_commit is not None:
                            self.require_workbench_http_plan(
                                conn, plan_value, meta
                            )
                        current = self._fetch_intent(conn, plan_value)
                        if current is None or current["state"] != state:
                            raise GatewayError("in_progress")
                        if (
                            _http_commit is not None
                            and current["request_key"] != request_value
                        ):
                            self._discard_rejected_workbench_http_apply(
                                conn,
                                request_value,
                                plan_value,
                                plan_sha,
                                meta,
                            )
                            rejected_http_key = True
                        else:
                            self._bind_request_key(
                                conn, plan_value, request_value
                            )
                            result = self._load_result(
                                current["result_json"], "state_mismatch"
                            )
                            result = copy.deepcopy(result)
                            result["replayed"] = True
                            if _http_commit is not None:
                                _http_commit(conn, result, meta)
                    if rejected_http_key:
                        raise GatewayError("intent_key_mismatch")
                    return result
                if state == "claimed":
                    raise GatewayError("in_progress")
                if state == "partial":
                    raise GatewayError("reconcile_required", partial=True)
                if state != "aborted":
                    raise GatewayError("state_mismatch")
            if row["status"] not in ("planned", "unchanged"):
                raise GatewayError("state_mismatch")
            if not plan["changed"]:
                if intent is not None:
                    raise GatewayError("state_mismatch")
                return self._apply_unchanged(
                    conn,
                    meta,
                    plan_value,
                    plan,
                    plan_sha,
                    request_value,
                    expected_sha=expected_sha,
                    _http_commit=_http_commit,
                )
            self._recheck_preconditions(conn, meta, plan)
            generation, holder = self._claim(
                conn,
                plan_value,
                request_value,
                plan_sha,
                plan,
                meta=meta,
                expected_plan_sha256=expected_sha,
                require_http_admission=_http_commit is not None,
            )
            try:
                result = self._execute(
                    conn,
                    meta,
                    plan,
                    plan_value,
                    plan_sha,
                    request_value,
                    generation,
                    holder,
                    _http_commit=_http_commit,
                )
            except BaseException as exc:
                effects = self._effects_present(plan)
                self._record_failure(
                    conn, plan_value, generation, holder, effects
                )
                if isinstance(exc, GatewayError):
                    if effects and not exc.partial:
                        raise GatewayError(
                            exc.code,
                            partial=True,
                            evidence=exc.evidence,
                        ) from None
                    raise
                raise
            self._readback(plan, plan_sha, generation)
            return result

    def _apply_unchanged(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan_id: str,
        plan: dict[str, Any],
        plan_sha: str,
        request_key: str,
        *,
        expected_sha: str | None = None,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        self._recheck_unchanged(conn, meta, plan)
        now = _iso(self._now())
        result = {
            "status": "unchanged",
            "plan_id": plan_id,
            "plan_sha256": plan_sha,
            "operation": plan["operation"],
            "request_key": request_key,
            "record_id": plan["record"]["record_id"],
            "revision": plan["record"]["revision_before"],
            "record": copy.deepcopy(plan["before"]),
            "changed": False,
            "replayed": False,
        }
        text = _compact(result).decode("utf-8")
        rejected_http_key = False
        replay_result = None
        with self._write_transaction(conn):
            if expected_sha is not None:
                current_plan = conn.execute(
                    "SELECT plan_sha256 FROM plans WHERE plan_id = ?",
                    (plan_id,),
                ).fetchone()
                if (
                    current_plan is None
                    or current_plan["plan_sha256"] != expected_sha
                ):
                    raise GatewayError("plan_mismatch")
            if _http_commit is not None:
                self.require_workbench_http_plan(conn, plan_id, meta)
            current = self._fetch_intent(conn, plan_id)
            if current is not None:
                if current["state"] in ("unchanged", "complete"):
                    if (
                        _http_commit is not None
                        and current["request_key"] != request_key
                    ):
                        self._discard_rejected_workbench_http_apply(
                            conn, request_key, plan_id, plan_sha, meta
                        )
                        rejected_http_key = True
                    else:
                        self._bind_request_key(conn, plan_id, request_key)
                        replay_result = self._load_result(
                            current["result_json"], "state_mismatch"
                        )
                        replay_result = copy.deepcopy(replay_result)
                        replay_result["replayed"] = True
                        if _http_commit is not None:
                            _http_commit(conn, replay_result, meta)
                else:
                    raise GatewayError("state_mismatch")
            else:
                self._bind_request_key(conn, plan_id, request_key)
                conn.execute(
                    "INSERT INTO intents(plan_id, request_key, plan_sha256, "
                    "state, lease_generation, created_at, updated_at, result_json) "
                    "VALUES(?, ?, ?, 'unchanged', NULL, ?, ?, ?)",
                    (plan_id, request_key, plan_sha, now, now, text),
                )
                conn.execute(
                    "UPDATE plans SET status = 'unchanged' WHERE plan_id = ?",
                    (plan_id,),
                )
                if _http_commit is not None:
                    _http_commit(conn, result, meta)
        if rejected_http_key:
            raise GatewayError("intent_key_mismatch")
        if replay_result is not None:
            return replay_result
        self._hook("after_commit")
        return result

    def _claim(
        self,
        conn: sqlite3.Connection,
        plan_id: str,
        request_key: str,
        plan_sha: str,
        plan: dict[str, Any],
        *,
        meta: dict[str, Any],
        expected_plan_sha256: str | None = None,
        require_http_admission: bool = False,
    ) -> tuple[int, str]:
        now = self._now()
        now_text = _iso(now)
        with self._write_transaction(conn):
            row, current_plan, current_sha = self._fetch_plan(conn, plan_id)
            if current_sha != plan_sha or current_plan != plan:
                raise GatewayError("plan_invalid")
            if (
                expected_plan_sha256 is not None
                and current_sha != expected_plan_sha256
            ):
                raise GatewayError("plan_mismatch")
            if require_http_admission:
                self.require_workbench_http_plan(conn, plan_id, meta)
                if plan["candidate_id"] is not None:
                    self.require_workbench_http_candidate(
                        conn,
                        self._fetch_candidate(conn, plan["candidate_id"]),
                        meta,
                        recheck_sources=False,
                    )
            approval = self._fetch_approval(conn, plan_id)
            if approval is None or approval["plan_sha256"] != plan_sha:
                raise GatewayError("approval_missing")
            intent = self._fetch_intent(conn, plan_id)
            if intent is not None and intent["state"] != "aborted":
                raise GatewayError("in_progress")
            self._bind_request_key(conn, plan_id, request_key)
            generation, holder = self._acquire_lease(conn, now, plan_id)
            if intent is None:
                conn.execute(
                    "INSERT INTO intents(plan_id, request_key, plan_sha256, "
                    "state, lease_generation, created_at, updated_at, "
                    "result_json) VALUES(?, ?, ?, 'claimed', ?, ?, ?, NULL)",
                    (
                        plan_id,
                        request_key,
                        plan_sha,
                        generation,
                        now_text,
                        now_text,
                    ),
                )
            else:
                updated = conn.execute(
                    "UPDATE intents SET request_key = ?, plan_sha256 = ?, "
                    "state = 'claimed', lease_generation = ?, updated_at = ?, "
                    "result_json = NULL WHERE plan_id = ? "
                    "AND state = 'aborted'",
                    (
                        request_key,
                        plan_sha,
                        generation,
                        now_text,
                        plan_id,
                    ),
                ).rowcount
                if updated != 1:
                    raise GatewayError("in_progress")
            conn.execute(
                "UPDATE plans SET status = 'applying' WHERE plan_id = ?",
                (plan_id,),
            )
        return generation, holder

    def _latest_lease(self, conn: sqlite3.Connection) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM leases ORDER BY generation DESC LIMIT 1"
        ).fetchone()

    def _lease_live(self, row: sqlite3.Row | None, now: dt.datetime) -> bool:
        if row is None or row["released_at"] is not None:
            return False
        return now < _parse_iso(row["expires_at"], "state_mismatch")

    def _acquire_lease(
        self, conn: sqlite3.Connection, now: dt.datetime, plan_id: str
    ) -> tuple[int, str]:
        last = self._latest_lease(conn)
        if self._lease_live(last, now):
            if last is not None and last["plan_id"] == plan_id:
                raise GatewayError("in_progress")
            raise GatewayError("lease_busy")
        generation = (last["generation"] + 1) if last is not None else 1
        holder = uuid.uuid4().hex
        expires = now + dt.timedelta(seconds=LEASE_SECONDS)
        conn.execute(
            "INSERT INTO leases(generation, holder, plan_id, acquired_at, "
            "expires_at, released_at) VALUES(?, ?, ?, ?, ?, NULL)",
            (
                generation,
                holder,
                plan_id,
                _iso(now),
                _iso(expires),
            ),
        )
        return generation, holder

    def _require_lease(
        self,
        conn: sqlite3.Connection,
        generation: int,
        holder: str,
        now: dt.datetime,
    ) -> None:
        row = conn.execute(
            "SELECT * FROM leases WHERE generation = ?", (generation,)
        ).fetchone()
        if (
            row is None
            or row["holder"] != holder
            or row["released_at"] is not None
            or now >= _parse_iso(row["expires_at"], "state_mismatch")
        ):
            raise GatewayError("lease_lost")

    def _release_lease(
        self,
        conn: sqlite3.Connection,
        generation: int,
        holder: str,
        now: dt.datetime,
    ) -> None:
        conn.execute(
            "UPDATE leases SET released_at = ? WHERE generation = ? "
            "AND holder = ? AND released_at IS NULL",
            (_iso(now), generation, holder),
        )

    def _recheck_preconditions(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
    ) -> None:
        operation = plan["operation"]
        record_id = plan["record"]["record_id"]
        active = self._load_active_records(conn, meta)
        if operation in ("create", "update"):
            candidate = self._fetch_candidate(conn, plan["candidate_id"])
            if _candidate_identity(candidate) != plan[
                "candidate_identity_sha256"
            ]:
                raise GatewayError("candidate_changed")
            if _candidate_evidence(candidate) != plan[
                "candidate_evidence_sha256"
            ]:
                raise GatewayError("candidate_changed")
            _validate_candidate_gate(candidate)
            try:
                _intake_candidate.recheck_sources(candidate["sources"])
            except OSError:
                raise GatewayError("source_unreadable") from None
            except ValueError:
                raise GatewayError("source_changed") from None
            if operation == "create":
                conflicts = _identity_conflicts(candidate, active)
                if conflicts:
                    raise GatewayError(
                        "duplicate_conflict",
                        evidence={"conflicts": conflicts},
                    )
                if os.path.lexists(_record_dir(self._root, record_id)):
                    try:
                        _attachment_import._verify_directory(
                            _record_dir(self._root, record_id),
                            "target_changed",
                        )
                        if os.listdir(_record_dir(self._root, record_id)):
                            raise GatewayError("target_changed")
                    except (OSError, ValueError):
                        raise GatewayError("target_changed") from None
                    except _attachment_import.ImportFailure:
                        raise GatewayError("target_changed") from None
                return
            conflicts = _identity_conflicts(
                candidate, active, exclude=record_id
            )
            if conflicts:
                raise GatewayError(
                    "duplicate_conflict", evidence={"conflicts": conflicts}
                )
        before = plan["before"]
        current = self._load_active_record(conn, meta, record_id)
        if current is None or current != before:
            raise GatewayError("target_changed")
        if _digest(_pretty(current)) != plan["target_digest"]:
            raise GatewayError("target_changed")
        target_path = _record_path(
            self._root, record_id, plan["record"]["revision_after"]
        )
        if os.path.lexists(target_path) and plan["changed"]:
            try:
                existing = _read_file_bytes(
                    target_path, MAX_RECORD_BYTES, "target_changed"
                )
            except GatewayError:
                raise GatewayError("target_changed") from None
            if existing != _pretty(plan["after"]):
                raise GatewayError("target_changed")
        self._verify_package_evidence(conn, plan)
        if operation == "link-attachment":
            member = plan["attachment"]
            if any(
                entry["attachment_id"] == member["attachment_id"]
                for entry in before["attachments"]
            ):
                raise GatewayError("target_changed")
            source = plan["source"]
            if not os.path.lexists(source["path"]):
                raise GatewayError("source_changed")
            try:
                measured = _attachment_import._measure_source(source["path"])
            except _attachment_import.ImportFailure:
                raise GatewayError("source_changed") from None
            p0_source = plan["attachment_plan"]["plan"]["source"]
            if (
                measured["bytes"] != source["bytes"]
                or measured["sha256"] != source["sha256"]
                or measured["identity"] != p0_source["identity"]
            ):
                raise GatewayError("source_changed")
            package_path = _join(_packages_root(self._root), member["package"])
            if os.path.lexists(package_path):
                raise GatewayError("package_conflict")

    def _verify_package_evidence(
        self, conn: sqlite3.Connection, plan: dict[str, Any]
    ) -> None:
        record = plan["before"]
        evidence = plan["package_evidence"]
        if record is None:
            if evidence:
                raise GatewayError("plan_invalid")
            return
        members = {
            member["attachment_id"]: member
            for member in record["attachments"]
        }
        seen: set[str] = set()
        for entry in evidence:
            member = members.get(entry["attachment_id"])
            if member is None or entry["attachment_id"] in seen:
                raise GatewayError("plan_invalid")
            seen.add(entry["attachment_id"])
            projection = _verify_package(
                _packages_root(self._root),
                member=member,
                record_id=record["record_id"],
                item_version=entry["revision"],
                code="package_unverified",
            )
            if projection["plan_sha256"] != entry["plan_sha256"]:
                raise GatewayError("package_unverified")
        if seen != set(members):
            raise GatewayError("package_unverified")

    def _recheck_unchanged(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
    ) -> None:
        record_id = plan["record"]["record_id"]
        current = self._load_active_record(conn, meta, record_id)
        if (
            current is None
            or current != plan["before"]
            or _digest(_pretty(current)) != plan["target_digest"]
        ):
            raise GatewayError("target_changed")
        self._verify_package_evidence(conn, plan)
        if plan["operation"] != "link-attachment":
            return
        member = plan["attachment"]
        first = self._first_attachment_revision(
            conn,
            meta,
            record_id,
            member["attachment_id"],
            current["revision"],
        )
        _verify_package(
            _packages_root(self._root),
            member=member,
            record_id=record_id,
            item_version=first,
            code="package_unverified",
        )
        source = plan["source"]
        if not os.path.lexists(source["path"]):
            raise GatewayError("source_changed")
        try:
            measured = _attachment_import._measure_source(source["path"])
        except _attachment_import.ImportFailure:
            raise GatewayError("source_changed") from None
        if (
            measured["bytes"] != member["bytes"]
            or measured["sha256"] != member["sha256"]
        ):
            raise GatewayError("source_changed")

    # -- execution ---------------------------------------------------------

    def _apply_package(
        self, meta: dict[str, Any], plan: dict[str, Any]
    ) -> dict[str, Any]:
        member = plan["attachment"]
        source = plan["source"]
        envelope = plan["attachment_plan"]
        p0_plan = envelope["plan"]
        packages_root = _packages_root(self._root)
        client = _SyntheticClient(
            meta["workspace_id"],
            plan["record"]["record_id"],
            p0_plan["item"]["version"],
            member["attachment_id"],
            source["path"],
        )
        try:
            with _attachment_import._intake_authority(
                packages_root, member["package"]
            ):
                result = _attachment_import.apply(
                    client,
                    meta["workspace_id"],
                    plan["record"]["record_id"],
                    member["attachment_id"],
                    source["path"],
                    packages_root,
                    member["package"],
                    member["role"],
                    envelope["plan_sha256"],
                )
        except _attachment_import.ImportFailure as exc:
            if exc.code == "output_error":
                raise GatewayError(
                    "package_failed", partial=exc.partial
                ) from None
            raise _map_import_failure(
                exc, default="package_failed"
            ) from None
        projection = _verify_package(
            packages_root,
            member=member,
            record_id=plan["record"]["record_id"],
            item_version=p0_plan["item"]["version"],
            code="package_unverified",
        )
        if (
            result.get("plan_sha256") != envelope["plan_sha256"]
            or projection.get("plan_sha256") != envelope["plan_sha256"]
        ):
            raise GatewayError("package_unverified", partial=True)
        return result

    def _write_backup(
        self, meta: dict[str, Any], plan: dict[str, Any], generation: int
    ) -> dict[str, Any]:
        plan_dir = plan["backup"]["directory"]
        _ensure_dir(plan_dir, "write_failed")
        attempt = _join(plan_dir, f"{PLAN_ATTEMPT_PREFIX}{generation}")
        try:
            os.mkdir(attempt)
        except FileExistsError:
            raise GatewayError("backup_conflict") from None
        except (OSError, ValueError):
            raise GatewayError("write_failed") from None
        try:
            _attachment_import._verify_directory(attempt, "write_failed")
        except _attachment_import.ImportFailure:
            raise GatewayError("write_failed") from None
        restore_dir = _join(attempt, "restore")
        try:
            os.mkdir(restore_dir)
        except (OSError, ValueError):
            raise GatewayError("write_failed") from None

        before = plan["before"]
        before_doc = {
            "kind": BACKUP_KIND,
            "schema_version": SCHEMA_VERSION,
            "plan_id": plan["plan_id"],
            "operation": plan["operation"],
            "record_id": plan["record"]["record_id"],
            "revision_before": plan["record"]["revision_before"],
            "baseline": "empty" if before is None else "record",
            "record": copy.deepcopy(before),
            "packages": copy.deepcopy(plan["package_evidence"]),
        }
        before_path = _join(attempt, "before.json")
        _write_new_bytes(before_path, _pretty(before_doc), "write_failed")
        try:
            _, stored = _attachment_import._read_json(
                before_path, "write_failed"
            )
        except _attachment_import.ImportFailure:
            raise GatewayError("backup_conflict") from None
        if (
            stored.get("kind") != BACKUP_KIND
            or stored.get("schema_version") != SCHEMA_VERSION
            or stored.get("plan_id") != plan["plan_id"]
            or stored.get("record_id") != plan["record"]["record_id"]
            or stored.get("baseline")
            != ("empty" if before is None else "record")
            or stored.get("packages") != plan["package_evidence"]
        ):
            raise GatewayError("backup_conflict")
        restore_paths: list[str] = []
        restore_sha256 = None
        if before is not None:
            try:
                restored_bytes = _pretty(stored.get("record"))
            except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
                raise GatewayError("backup_conflict") from None
            if (
                restored_bytes != _pretty(before)
                or stored.get("record") != before
            ):
                raise GatewayError("backup_conflict")
            try:
                source_payload, _, source_digest = _read_record_file(
                    self._root,
                    plan["record"]["record_id"],
                    before["revision"],
                    "backup_conflict",
                    categories=meta["categories"],
                )
            except GatewayError:
                raise GatewayError("backup_conflict") from None
            if (
                source_payload != restored_bytes
                or source_digest != _digest(restored_bytes)
            ):
                raise GatewayError("backup_conflict")
            restore_path = _join(
                restore_dir, f"r{before['revision']}.json"
            )
            _write_new_bytes(restore_path, restored_bytes, "write_failed")
            if (
                _read_file_bytes(
                    restore_path, MAX_RECORD_BYTES, "backup_conflict"
                )
                != restored_bytes
            ):
                raise GatewayError("backup_conflict")
            restore_paths.append(restore_path)
            restore_sha256 = _digest(restored_bytes)
        source_backup = None
        if plan["operation"] == "link-attachment":
            source = plan["source"]
            p0_source = plan["attachment_plan"]["plan"]["source"]
            source_dir = _join(attempt, "source")
            try:
                os.mkdir(source_dir)
                _attachment_import._verify_directory(
                    source_dir, "write_failed"
                )
            except (OSError, ValueError):
                raise GatewayError("write_failed") from None
            except _attachment_import.ImportFailure:
                raise GatewayError("write_failed") from None
            source_backup = _join(source_dir, source["name"])
            try:
                _attachment_import._copy_new(
                    source["path"],
                    source_backup,
                    expected={
                        "bytes": source["bytes"],
                        "sha256": source["sha256"],
                    },
                    code="file_invalid",
                    drift="source_changed",
                    identity=p0_source["identity"],
                    partial=False,
                    check_parent=True,
                )
            except _attachment_import.ImportFailure as exc:
                raise _map_import_failure(
                    exc, default="write_failed"
                ) from None
            try:
                measured = _attachment_import._walk(
                    source_backup, code="write_failed"
                )
            except _attachment_import.ImportFailure:
                raise GatewayError("write_failed") from None
            if (
                measured["bytes"] != source["bytes"]
                or measured["sha256"] != source["sha256"]
            ):
                raise GatewayError("write_failed")
        return {
            "directory": attempt,
            "before_path": before_path,
            "before_sha256": _digest(_read_file_bytes(
                before_path, MAX_RECORD_BYTES, "write_failed"
            )),
            "restore_paths": restore_paths,
            "restore_sha256": restore_sha256,
            "source_backup": source_backup,
        }

    def _write_evidence(
        self,
        plan: dict[str, Any],
        plan_sha: str,
        request_key: str,
        generation: int,
        backup: dict[str, Any],
        member: dict[str, Any] | None,
        p0_result: dict[str, Any] | None,
        after_digest: str,
    ) -> dict[str, Any]:
        evidence = {
            "kind": EVIDENCE_KIND,
            "schema_version": SCHEMA_VERSION,
            "plan_id": plan["plan_id"],
            "plan_sha256": plan_sha,
            "request_key": request_key,
            "generation": generation,
            "operation": plan["operation"],
            "record_id": plan["record"]["record_id"],
            "revision_before": plan["record"]["revision_before"],
            "revision_after": plan["record"]["revision_after"],
            "record_path": plan["record"]["path"],
            "record_sha256": after_digest,
            "attachment": copy.deepcopy(member),
            "package": (
                {
                    "name": member["package"],
                    "plan_sha256": p0_result["plan_sha256"],
                    "receipt_sha256": p0_result.get("receipt_sha256"),
                }
                if member is not None and p0_result is not None
                else None
            ),
            "backup": {
                "directory": backup["directory"],
                "before": backup["before_path"],
                "restore": list(backup["restore_paths"]),
                "source": backup["source_backup"],
            },
            "created_at": _iso(self._now()),
        }
        payload = _pretty(evidence)
        path = _join(backup["directory"], "evidence.json")
        _write_new_bytes(path, payload, "write_failed")
        return {
            "path": path,
            "sha256": _digest(payload),
            "value": evidence,
        }

    def _fence_apply(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
        plan_id: str,
        plan_sha: str,
        generation: int,
        holder: str,
    ) -> None:
        self._require_lease(conn, generation, holder, self._now())
        approval = self._fetch_approval(conn, plan_id)
        if approval is None or approval["plan_sha256"] != plan_sha:
            raise GatewayError("plan_mismatch")
        intent = self._fetch_intent(conn, plan_id)
        if (
            intent is None
            or intent["state"] != "claimed"
            or intent["lease_generation"] != generation
        ):
            raise GatewayError("state_mismatch")
        plan_row = conn.execute(
            "SELECT status, plan_sha256 FROM plans WHERE plan_id = ?",
            (plan_id,),
        ).fetchone()
        if (
            plan_row is None
            or plan_row["status"] != "applying"
            or plan_row["plan_sha256"] != plan_sha
        ):
            raise GatewayError("state_mismatch")
        self._recheck_preconditions(conn, meta, plan)

    def _execute(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
        plan_id: str,
        plan_sha: str,
        request_key: str,
        generation: int,
        holder: str,
        *,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        operation = plan["operation"]
        record_id = plan["record"]["record_id"]
        after = plan["after"]
        after_bytes = _pretty(after)
        after_digest = _digest(after_bytes)

        with self._write_transaction(conn):
            if _http_commit is not None:
                self.require_workbench_http_plan(conn, plan_id, meta)
                if plan["candidate_id"] is not None:
                    self.require_workbench_http_candidate(
                        conn,
                        self._fetch_candidate(conn, plan["candidate_id"]),
                        meta,
                        recheck_sources=False,
                    )
            backup = self._write_backup(meta, plan, generation)
            self._hook("after_backup")
            self._fence_apply(
                conn, meta, plan, plan_id, plan_sha, generation, holder
            )

            member = None
            p0_result = None
            if operation == "link-attachment":
                member = plan["attachment"]
                p0_result = self._apply_package(meta, plan)
                self._hook("after_package")

            _ensure_record_dir(
                self._root, record_id, create=(operation == "create")
            )
            path = _record_path(
                self._root, record_id, plan["record"]["revision_after"]
            )
            if os.path.lexists(path):
                existing = _read_file_bytes(
                    path, MAX_RECORD_BYTES, "target_changed"
                )
                if existing != after_bytes:
                    raise GatewayError("target_changed")
            else:
                _write_new_bytes(path, after_bytes, "target_changed")
            self._hook("after_record")
            if _read_file_bytes(
                path, MAX_RECORD_BYTES, "readback_failed"
            ) != after_bytes:
                raise GatewayError("readback_failed", partial=True)
            if operation == "link-attachment":
                _verify_package(
                    _packages_root(self._root),
                    member=member,
                    record_id=record_id,
                    item_version=plan["record"]["revision_after"],
                    code="package_unverified",
                )

            evidence = self._write_evidence(
                plan,
                plan_sha,
                request_key,
                generation,
                backup,
                member,
                p0_result,
                after_digest,
            )
            self._hook("before_commit")

            result = {
                "status": "applied",
                "plan_id": plan_id,
                "plan_sha256": plan_sha,
                "operation": operation,
                "request_key": request_key,
                "generation": generation,
                "record_id": record_id,
                "revision_before": plan["record"]["revision_before"],
                "revision_after": plan["record"]["revision_after"],
                "record": copy.deepcopy(after),
                "record_sha256": after_digest,
                "record_path": path,
                "attachment": copy.deepcopy(member),
                "package": (
                    {
                        "name": member["package"],
                        "plan_sha256": p0_result["plan_sha256"],
                        "source_sha256": member["sha256"],
                        "bytes": member["bytes"],
                    }
                    if member is not None and p0_result is not None
                    else None
                ),
                "backup": {
                    "directory": backup["directory"],
                    "before": backup["before_path"],
                    "restore": list(backup["restore_paths"]),
                    "source": backup["source_backup"],
                    "evidence": evidence["path"],
                    "evidence_sha256": evidence["sha256"],
                },
                "replayed": False,
            }
            result_text = _compact(result).decode("utf-8")

            now = self._now()
            now_text = _iso(now)
            lease = conn.execute(
                "SELECT holder, released_at FROM leases WHERE generation = ?",
                (generation,),
            ).fetchone()
            if (
                lease is None
                or lease["holder"] != holder
                or lease["released_at"] is not None
            ):
                raise GatewayError("lease_lost")
            existing = conn.execute(
                "SELECT digest FROM records WHERE record_id = ? "
                "AND revision = ?",
                (record_id, plan["record"]["revision_after"]),
            ).fetchone()
            if existing is not None:
                if existing["digest"] != after_digest:
                    raise GatewayError("state_mismatch")
            else:
                conn.execute(
                    "INSERT INTO records(record_id, revision, digest, "
                    "record_json, category, candidate_id, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        record_id,
                        plan["record"]["revision_after"],
                        after_digest,
                        after_bytes.decode("utf-8"),
                        after["category"],
                        after["source_candidate_id"],
                        after["created_at"],
                    ),
                )
            pointer = conn.execute(
                "SELECT revision FROM pointers WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if pointer is None:
                if plan["record"]["revision_before"] != 0:
                    raise GatewayError("target_changed")
                conn.execute(
                    "INSERT INTO pointers(record_id, revision, digest, "
                    "updated_at) VALUES(?, ?, ?, ?)",
                    (
                        record_id,
                        plan["record"]["revision_after"],
                        after_digest,
                        now_text,
                    ),
                )
            else:
                if pointer["revision"] != plan["record"]["revision_before"]:
                    raise GatewayError("target_changed")
                conn.execute(
                    "UPDATE pointers SET revision = ?, digest = ?, "
                    "updated_at = ? WHERE record_id = ? AND revision = ?",
                    (
                        plan["record"]["revision_after"],
                        after_digest,
                        now_text,
                        record_id,
                        plan["record"]["revision_before"],
                    ),
                )
            conn.execute(
                "UPDATE plans SET status = 'applied', result_json = ? "
                "WHERE plan_id = ?",
                (result_text, plan_id),
            )
            conn.execute(
                "UPDATE intents SET state = 'complete', result_json = ?, "
                "updated_at = ? WHERE plan_id = ? AND state = 'claimed' "
                "AND lease_generation = ?",
                (result_text, now_text, plan_id, generation),
            )
            self._release_lease(conn, generation, holder, now)
            if _http_commit is not None:
                _http_commit(conn, result, meta)
        self._hook("after_commit")
        return result

    def _readback(
        self, plan: dict[str, Any], plan_sha: str, generation: int
    ) -> None:
        record_id = plan["record"]["record_id"]
        revision = plan["record"]["revision_after"]
        expected = _pretty(plan["after"])
        expected_digest = _digest(expected)
        with self._open() as (conn, meta):
            pointer = conn.execute(
                "SELECT revision, digest FROM pointers WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if (
                pointer is None
                or pointer["revision"] != revision
                or pointer["digest"] != expected_digest
            ):
                raise GatewayError("readback_failed")
            row = conn.execute(
                "SELECT digest FROM records WHERE record_id = ? AND revision = ?",
                (record_id, revision),
            ).fetchone()
            if row is None or row["digest"] != expected_digest:
                raise GatewayError("readback_failed")
            plan_row = conn.execute(
                "SELECT plan_sha256, status FROM plans WHERE plan_id = ?",
                (plan["plan_id"],),
            ).fetchone()
            if (
                plan_row is None
                or plan_row["plan_sha256"] != plan_sha
                or plan_row["status"] != "applied"
            ):
                raise GatewayError("readback_failed")
            intent = self._fetch_intent(conn, plan["plan_id"])
            if intent is None or intent["state"] != "complete":
                raise GatewayError("readback_failed")
            lease = conn.execute(
                "SELECT released_at FROM leases WHERE generation = ?",
                (generation,),
            ).fetchone()
            if lease is None or lease["released_at"] is None:
                raise GatewayError("readback_failed")
            if meta["paused"]:
                raise GatewayError("readback_failed")
        payload, _, digest = _read_record_file(
            self._root, record_id, revision, "readback_failed"
        )
        if payload != expected or digest != expected_digest:
            raise GatewayError("readback_failed")
        if plan["operation"] == "link-attachment":
            member = plan["attachment"]
            _verify_package(
                _packages_root(self._root),
                member=member,
                record_id=record_id,
                item_version=revision,
                code="readback_failed",
            )

    def _readback_superseded(
        self, plan: dict[str, Any], plan_sha: str, generation: int
    ) -> None:
        record_id = plan["record"]["record_id"]
        revision = plan["record"]["revision_after"]
        expected = _pretty(plan["after"])
        expected_digest = _digest(expected)
        with self._open() as (conn, meta):
            pointer = conn.execute(
                "SELECT revision, digest FROM pointers WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if pointer is None or pointer["revision"] <= revision:
                raise GatewayError("readback_failed")
            if not self._verify_superseded_chain(
                conn,
                meta,
                plan,
                expected,
                expected_digest,
                pointer["revision"],
                pointer["digest"],
            ):
                raise GatewayError("readback_failed")
            plan_row = conn.execute(
                "SELECT plan_sha256, status FROM plans WHERE plan_id = ?",
                (plan["plan_id"],),
            ).fetchone()
            if (
                plan_row is None
                or plan_row["plan_sha256"] != plan_sha
                or plan_row["status"] != "applied"
            ):
                raise GatewayError("readback_failed")
            intent = self._fetch_intent(conn, plan["plan_id"])
            if intent is None or intent["state"] != "complete":
                raise GatewayError("readback_failed")
            lease = conn.execute(
                "SELECT released_at FROM leases WHERE generation = ?",
                (generation,),
            ).fetchone()
            if lease is None or lease["released_at"] is None:
                raise GatewayError("readback_failed")
            if meta["paused"]:
                raise GatewayError("readback_failed")
        if plan["operation"] == "link-attachment":
            member = plan["attachment"]
            _verify_package(
                _packages_root(self._root),
                member=member,
                record_id=record_id,
                item_version=revision,
                code="readback_failed",
            )

    def _effects_present(self, plan: dict[str, Any]) -> bool:
        record_id = plan["record"]["record_id"]
        path = _record_path(
            self._root, record_id, plan["record"]["revision_after"]
        )
        if plan["changed"] and os.path.lexists(path):
            return True
        if plan["operation"] == "link-attachment":
            member = plan["attachment"]
            if os.path.lexists(
                _join(_packages_root(self._root), member["package"])
            ):
                return True
        return False

    def _record_failure(
        self,
        conn: sqlite3.Connection,
        plan_id: str,
        generation: int,
        holder: str,
        effects: bool,
    ) -> None:
        now = self._now()
        now_text = _iso(now)
        try:
            with self._write_transaction(conn):
                intent = self._fetch_intent(conn, plan_id)
                if (
                    intent is not None
                    and intent["state"] == "claimed"
                    and intent["lease_generation"] == generation
                ):
                    state = "partial" if effects else "aborted"
                    conn.execute(
                        "UPDATE intents SET state = ?, updated_at = ? "
                        "WHERE plan_id = ? AND state = 'claimed' "
                        "AND lease_generation = ?",
                        (state, now_text, plan_id, generation),
                    )
                    conn.execute(
                        "UPDATE plans SET status = ? WHERE plan_id = ? "
                        "AND status = 'applying'",
                        ("partial" if effects else "planned", plan_id),
                    )
                self._release_lease(conn, generation, holder, now)
        except GatewayError:
            pass
        except sqlite3.Error:
            pass

    # -- reconcile ---------------------------------------------------------

    def reconcile(
        self,
        plan_id: Any,
        *,
        _expected_plan_sha256: str | None = None,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        plan_value = _token(plan_id, "usage_error")
        expected_sha = (
            None
            if _expected_plan_sha256 is None
            else _hex64(_expected_plan_sha256, "usage_error")
        )
        with self._open() as (conn, meta):
            self._require_writable(meta)
            row, plan, plan_sha = self._fetch_plan(conn, plan_value)
            self._validate_plan(plan, row, meta)
            if expected_sha is not None and expected_sha != plan_sha:
                raise GatewayError("plan_mismatch")
            if _http_commit is not None:
                self.require_workbench_http_plan(conn, plan_value, meta)
            finalized = [False]

            def finalize(
                active_conn: sqlite3.Connection,
                result: dict[str, Any],
                active_meta: dict[str, Any],
            ) -> None:
                if _http_commit is None:
                    return
                self.require_workbench_http_plan(
                    active_conn, plan_value, active_meta
                )
                _http_commit(active_conn, result, active_meta)
                finalized[0] = True

            def finish(result: dict[str, Any]) -> None:
                if _http_commit is None:
                    return
                with self._write_transaction(conn):
                    current_row, _current_plan, current_sha = self._fetch_plan(
                        conn, plan_value
                    )
                    if (
                        current_sha != plan_sha
                        or (
                            expected_sha is not None
                            and current_sha != expected_sha
                        )
                    ):
                        raise GatewayError("plan_mismatch")
                    finalize(conn, result, meta)

            if self._live_lease(conn) is not None:
                # A live library lease proves another execution or recovery
                # owns the workspace. Reconcile must not read the effect as a
                # verdict, change the active intent or release that lease.
                result = self._in_progress_report(
                    plan_value, plan_sha, "lease_live"
                )
                finish(result)
                return result
            try:
                generation, holder = self._acquire_reconcile_lease(
                    conn,
                    plan_value,
                    plan,
                    plan_sha,
                    meta=meta,
                    expected_plan_sha256=expected_sha,
                    require_http_admission=_http_commit is not None,
                )
            except GatewayError as exc:
                if exc.code in ("in_progress", "lease_busy"):
                    result = self._in_progress_report(
                        plan_value, plan_sha, exc.code
                    )
                    finish(result)
                    return result
                raise
            try:
                result = self._reconcile_under_lease(
                    conn,
                    meta,
                    plan,
                    plan_sha,
                    generation,
                    holder,
                    _http_commit=finalize if _http_commit is not None else None,
                )
                if _http_commit is not None:
                    # Effect adoption commits the response alongside its P2
                    # state. Read-only or no-effect outcomes are recorded
                    # before releasing the reconciliation lease.
                    if not finalized[0]:
                        finish(result)
                return result
            finally:
                self._release_recovery_lease(conn, generation, holder)

    def _reconcile_under_lease(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
        plan_sha: str,
        generation: int,
        holder: str,
        *,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        plan_id = plan["plan_id"]
        intent = self._fetch_intent(conn, plan_id)
        if not plan["changed"]:
            inspection = self._inspect_unchanged(conn, meta, plan)
            if inspection["state"] != "unchanged":
                return self._drift_report(
                    plan, plan_sha, inspection["detail"]
                )
            if intent is None:
                current = inspection["record"]
                return {
                    "status": "unchanged",
                    "plan_id": plan_id,
                    "plan_sha256": plan_sha,
                    "operation": plan["operation"],
                    "record_id": current["record_id"],
                    "revision": current["revision"],
                    "record": copy.deepcopy(current),
                    "changed": False,
                    "replayed": False,
                    "adopted": False,
                }
            if intent["state"] not in ("unchanged", "complete"):
                return self._drift_report(
                    plan, plan_sha, "unexpected_intent_state"
                )
            stored = self._load_result(
                intent["result_json"], "state_mismatch"
            )
            stored = copy.deepcopy(stored)
            stored["replayed"] = True
            return stored

        record_effect = self._inspect_record_effect(conn, meta, plan)
        package_effect = (
            self._inspect_package_effect(meta, plan)
            if plan["operation"] == "link-attachment"
            else None
        )
        record_state = record_effect["state"]
        package_state = (
            None if package_effect is None else package_effect["state"]
        )
        if package_state == "partial":
            # Keep the incomplete package, the intent and the plan untouched:
            # only a person can decide how to repair this target.
            return {
                "status": "partial",
                "plan_id": plan_id,
                "plan_sha256": plan_sha,
                "detail": package_effect.get(
                    "detail", "package_incomplete"
                ),
                "retry": False,
                "manual": True,
                "replayed": False,
                "adopted": False,
            }
        complete = record_state in ("complete", "superseded") and (
            package_effect is None or package_state == "complete"
        )
        if complete:
            if intent is None:
                return self._drift_report(
                    plan, plan_sha, "effect_without_intent"
                )
            if intent["state"] in ("complete", "unchanged"):
                stored = self._load_result(
                    intent["result_json"], "state_mismatch"
                )
                return {
                    "status": "complete",
                    "plan_id": plan_id,
                    "plan_sha256": plan_sha,
                    "operation": plan["operation"],
                    "record_id": plan["record"]["record_id"],
                    "revision_after": plan["record"]["revision_after"],
                    "superseded": record_state == "superseded",
                    "result": copy.deepcopy(stored),
                    "replayed": True,
                    "adopted": False,
                }
            if intent["state"] not in ("claimed", "partial", "aborted"):
                return self._drift_report(
                    plan, plan_sha, "unexpected_intent_state"
                )
            self._adopt_recovery(
                conn, plan, plan_sha, generation, holder
            )
            try:
                result = self._commit_reconciled_effect(
                    conn,
                    plan,
                    plan_sha,
                    generation,
                    holder,
                    record_effect,
                    _http_commit=_http_commit,
                    meta=meta,
                )
            except BaseException:
                self._record_failure(
                    conn, plan_id, generation, holder, True
                )
                raise
            if record_effect.get("state") == "superseded":
                self._readback_superseded(plan, plan_sha, generation)
            else:
                self._readback(plan, plan_sha, generation)
            return result

        if intent is not None and intent["state"] in (
            "complete",
            "unchanged",
        ):
            return self._drift_report(plan, plan_sha, "effect_missing")

        if record_state == "missing" and package_state in (
            None,
            "missing",
            "complete",
        ):
            # The next revision is absent whether the P0 package was never
            # written ("missing") or was written before the interruption
            # ("complete"); only an incomplete package stays manual.
            return self._reconcile_missing_record(
                conn,
                meta,
                plan,
                plan_sha,
                generation,
                holder,
                intent,
                package_effect,
                _http_commit=_http_commit,
            )

        if package_state == "missing" and record_state in (
            "complete",
            "superseded",
        ):
            return {
                "status": "partial",
                "plan_id": plan_id,
                "plan_sha256": plan_sha,
                "detail": "package_missing",
                "retry": False,
                "manual": True,
                "replayed": False,
                "adopted": False,
            }

        if record_state == "conflict":
            return self._conflict_report(
                plan,
                plan_sha,
                record_effect.get("detail", "record_chain"),
            )

        self._mark_recovery_partial(conn, plan, generation, holder)
        return self._drift_report(plan, plan_sha, record_state)

    def _reconcile_missing_record(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
        plan_sha: str,
        generation: int,
        holder: str,
        intent: sqlite3.Row | None,
        package_effect: dict[str, Any] | None,
        *,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
    ) -> dict[str, Any]:
        plan_id = plan["plan_id"]
        if intent is None:
            if (
                package_effect is not None
                and package_effect["state"] == "complete"
            ):
                return self._drift_report(
                    plan, plan_sha, "effect_without_intent"
                )
            return {
                "status": "not_started",
                "plan_id": plan_id,
                "plan_sha256": plan_sha,
                "retry": True,
                "manual": False,
                "replayed": False,
                "adopted": False,
            }
        if intent["state"] in ("complete", "unchanged"):
            return self._drift_report(plan, plan_sha, "effect_missing")
        if intent["state"] not in ("claimed", "partial", "aborted"):
            return self._drift_report(
                plan, plan_sha, "unexpected_intent_state"
            )
        if package_effect is None or package_effect["state"] == "missing":
            # Both the next revision file and the P0 package (when the plan
            # has one) are absent: this attempt produced no effect, and a
            # retry with the same request key can enter execution again.
            self._abort_recovery(conn, plan, generation, holder)
            return {
                "status": "not_written",
                "plan_id": plan_id,
                "plan_sha256": plan_sha,
                "retry": True,
                "manual": False,
                "replayed": False,
                "adopted": False,
            }
        after_bytes = _pretty(plan["after"])
        after_digest = _digest(after_bytes)
        self._adopt_recovery(conn, plan, plan_sha, generation, holder)
        try:
            result = self._commit_reconciled_effect(
                conn,
                plan,
                plan_sha,
                generation,
                holder,
                {"state": "complete", "digest": after_digest},
                write_record_file=True,
                _http_commit=_http_commit,
                meta=meta,
            )
        except BaseException:
            self._record_failure(conn, plan_id, generation, holder, True)
            raise
        self._readback(plan, plan_sha, generation)
        return result

    def _inspect_unchanged(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
    ) -> dict[str, Any]:
        record_id = plan["record"]["record_id"]
        current = self._load_active_record(conn, meta, record_id)
        if (
            current is None
            or current != plan["before"]
            or _digest(_pretty(current)) != plan["target_digest"]
        ):
            return {"state": "drift", "detail": "target_changed"}
        if plan["operation"] == "link-attachment":
            member = plan["attachment"]
            try:
                first = self._first_attachment_revision(
                    conn,
                    meta,
                    record_id,
                    member["attachment_id"],
                    current["revision"],
                )
                _verify_package(
                    _packages_root(self._root),
                    member=member,
                    record_id=record_id,
                    item_version=first,
                    code="package_unverified",
                )
            except GatewayError:
                return {
                    "state": "drift",
                    "detail": "package_unverified",
                }
        return {"state": "unchanged", "record": current}

    def _inspect_record_effect(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
    ) -> dict[str, Any]:
        record_id = plan["record"]["record_id"]
        revision_before = plan["record"]["revision_before"]
        revision_after = plan["record"]["revision_after"]
        after_bytes = _pretty(plan["after"])
        after_digest = _digest(after_bytes)
        pointer = conn.execute(
            "SELECT revision, digest FROM pointers WHERE record_id = ?",
            (record_id,),
        ).fetchone()
        if pointer is None:
            if plan["operation"] != "create":
                return {"state": "missing_target"}
            if not os.path.lexists(plan["record"]["path"]):
                return {"state": "missing"}
            try:
                payload = _read_file_bytes(
                    plan["record"]["path"],
                    MAX_RECORD_BYTES,
                    "record_invalid",
                )
            except GatewayError:
                return {"state": "invalid"}
            if payload != after_bytes:
                return {"state": "mismatch"}
            row = self._record_row(conn, record_id, revision_after)
            if row is not None and row["digest"] != after_digest:
                return {"state": "mismatch"}
            return {"state": "complete", "digest": after_digest}
        current_revision = pointer["revision"]
        if (
            plan["operation"] != "create"
            and current_revision == revision_before
        ):
            if (
                plan["before"] is None
                or pointer["digest"] != plan["target_digest"]
            ):
                return {"state": "drift"}
            if not os.path.lexists(plan["record"]["path"]):
                return {"state": "missing"}
            try:
                payload = _read_file_bytes(
                    plan["record"]["path"],
                    MAX_RECORD_BYTES,
                    "record_invalid",
                )
            except GatewayError:
                return {"state": "invalid"}
            if payload != after_bytes:
                return {"state": "mismatch"}
            row = self._record_row(conn, record_id, revision_after)
            if row is not None and row["digest"] != after_digest:
                return {"state": "mismatch"}
            return {"state": "complete", "digest": after_digest}
        if current_revision == revision_after:
            return self._inspect_current_effect(
                conn, meta, plan, after_bytes, after_digest, pointer
            )
        if current_revision > revision_after:
            if self._verify_superseded_chain(
                conn,
                meta,
                plan,
                after_bytes,
                after_digest,
                current_revision,
                pointer["digest"],
            ):
                return {"state": "superseded", "digest": after_digest}
            return {
                "state": "conflict",
                "detail": "superseded_chain",
            }
        return {"state": "drift"}

    def _inspect_current_effect(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
        after_bytes: bytes,
        after_digest: str,
        pointer: sqlite3.Row,
    ) -> dict[str, Any]:
        record_id = plan["record"]["record_id"]
        revision_after = plan["record"]["revision_after"]
        if pointer["digest"] != after_digest:
            return {"state": "drift"}
        row = self._record_row(conn, record_id, revision_after)
        if row is None:
            return {"state": "drift", "detail": "record_row_missing"}
        if (
            row["digest"] != after_digest
            or row["record_json"] != after_bytes.decode("utf-8")
        ):
            return {"state": "mismatch"}
        try:
            payload, record, digest = _read_record_file(
                self._root,
                record_id,
                revision_after,
                "record_invalid",
                categories=meta["categories"],
            )
        except GatewayError:
            return {"state": "invalid"}
        if (
            payload != after_bytes
            or digest != after_digest
            or record != plan["after"]
        ):
            return {"state": "mismatch"}
        return {"state": "complete", "digest": after_digest}

    def _verify_superseded_chain(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        plan: dict[str, Any],
        after_bytes: bytes,
        after_digest: str,
        current_revision: int,
        pointer_digest: str,
    ) -> bool:
        record_id = plan["record"]["record_id"]
        revision_after = plan["record"]["revision_after"]
        row = self._record_row(conn, record_id, revision_after)
        if (
            row is None
            or row["digest"] != after_digest
            or row["record_json"] != after_bytes.decode("utf-8")
        ):
            return False
        if not os.path.lexists(plan["record"]["path"]):
            return False
        try:
            payload = _read_file_bytes(
                plan["record"]["path"],
                MAX_RECORD_BYTES,
                "record_invalid",
            )
        except GatewayError:
            return False
        if payload != after_bytes:
            return False
        digest = after_digest
        for revision in range(revision_after + 1, current_revision + 1):
            row = self._record_row(conn, record_id, revision)
            if row is None:
                return False
            try:
                payload, _, file_digest = _read_record_file(
                    self._root,
                    record_id,
                    revision,
                    "record_invalid",
                    categories=meta["categories"],
                )
            except GatewayError:
                return False
            if file_digest != row["digest"]:
                return False
            try:
                stored = payload.decode("utf-8")
            except UnicodeDecodeError:
                return False
            if row["record_json"] != stored:
                return False
            digest = row["digest"]
        return pointer_digest == digest

    @staticmethod
    def _record_row(
        conn: sqlite3.Connection, record_id: str, revision: int
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT digest, record_json FROM records "
            "WHERE record_id = ? AND revision = ?",
            (record_id, revision),
        ).fetchone()

    def _inspect_package_effect(
        self, meta: dict[str, Any], plan: dict[str, Any]
    ) -> dict[str, Any]:
        member = plan["attachment"]
        packages_root = _packages_root(self._root)
        path = _join(packages_root, member["package"])
        if not os.path.lexists(path):
            return {"state": "missing"}
        try:
            projection = _verify_package(
                packages_root,
                member=member,
                record_id=plan["record"]["record_id"],
                item_version=plan["record"]["revision_after"],
                code="package_unverified",
            )
        except GatewayError:
            return {
                "state": "partial",
                "detail": "package_incomplete",
            }
        if projection.get("plan_sha256") != plan["attachment_plan"][
            "plan_sha256"
        ]:
            return {"state": "partial", "detail": "package_incomplete"}
        return {"state": "complete"}

    def _live_lease(
        self, conn: sqlite3.Connection
    ) -> sqlite3.Row | None:
        row = self._latest_lease(conn)
        if self._lease_live(row, self._now()):
            return row
        return None

    def _in_progress_report(
        self, plan_id: str, plan_sha: str, detail: str
    ) -> dict[str, Any]:
        return {
            "status": "in_progress",
            "plan_id": plan_id,
            "plan_sha256": plan_sha,
            "detail": detail,
            "retry": True,
            "manual": False,
            "replayed": False,
            "adopted": False,
        }

    def _drift_report(
        self, plan: dict[str, Any], plan_sha: str, detail: str
    ) -> dict[str, Any]:
        return {
            "status": "drift",
            "plan_id": plan["plan_id"],
            "plan_sha256": plan_sha,
            "detail": detail,
            "retry": False,
            "manual": True,
            "replayed": False,
            "adopted": False,
        }

    def _conflict_report(
        self, plan: dict[str, Any], plan_sha: str, detail: str
    ) -> dict[str, Any]:
        return {
            "status": "conflict",
            "plan_id": plan["plan_id"],
            "plan_sha256": plan_sha,
            "detail": detail,
            "retry": False,
            "manual": True,
            "replayed": False,
            "adopted": False,
        }

    def _acquire_reconcile_lease(
        self,
        conn: sqlite3.Connection,
        plan_id: str,
        plan: dict[str, Any],
        plan_sha: str,
        *,
        meta: dict[str, Any],
        expected_plan_sha256: str | None = None,
        require_http_admission: bool = False,
    ) -> tuple[int, str]:
        now = self._now()
        with self._write_transaction(conn):
            row, current_plan, current_sha = self._fetch_plan(conn, plan_id)
            if current_sha != plan_sha or current_plan != plan:
                raise GatewayError("plan_invalid")
            if (
                expected_plan_sha256 is not None
                and current_sha != expected_plan_sha256
            ):
                raise GatewayError("plan_mismatch")
            if require_http_admission:
                self.require_workbench_http_plan(conn, plan_id, meta)
                if plan["candidate_id"] is not None:
                    self.require_workbench_http_candidate(
                        conn,
                        self._fetch_candidate(conn, plan["candidate_id"]),
                        meta,
                        recheck_sources=False,
                    )
            return self._acquire_lease(conn, now, plan_id)

    def _release_recovery_lease(
        self,
        conn: sqlite3.Connection,
        generation: int,
        holder: str,
    ) -> None:
        try:
            with self._write_transaction(conn):
                self._release_lease(
                    conn, generation, holder, self._now()
                )
        except GatewayError:
            pass
        except sqlite3.Error:
            pass

    def _adopt_recovery(
        self,
        conn: sqlite3.Connection,
        plan: dict[str, Any],
        plan_sha: str,
        generation: int,
        holder: str,
    ) -> None:
        now = self._now()
        now_text = _iso(now)
        with self._write_transaction(conn):
            self._require_lease(conn, generation, holder, now)
            row, current_plan, current_sha = self._fetch_plan(
                conn, plan["plan_id"]
            )
            if current_sha != plan_sha or current_plan != plan:
                raise GatewayError("plan_invalid")
            intent = self._fetch_intent(conn, plan["plan_id"])
            if intent is None or intent["state"] not in (
                "claimed",
                "partial",
                "aborted",
            ):
                raise GatewayError("state_mismatch")
            updated = conn.execute(
                "UPDATE intents SET state = 'claimed', "
                "lease_generation = ?, updated_at = ? WHERE plan_id = ? "
                "AND state IN ('claimed', 'partial', 'aborted')",
                (generation, now_text, plan["plan_id"]),
            ).rowcount
            if updated != 1:
                raise GatewayError("state_mismatch")
            conn.execute(
                "UPDATE plans SET status = 'applying' WHERE plan_id = ?",
                (plan["plan_id"],),
            )

    def _abort_recovery(
        self,
        conn: sqlite3.Connection,
        plan: dict[str, Any],
        generation: int,
        holder: str,
    ) -> None:
        now = self._now()
        now_text = _iso(now)
        with self._write_transaction(conn):
            self._require_lease(conn, generation, holder, now)
            intent = self._fetch_intent(conn, plan["plan_id"])
            if intent is not None and intent["state"] in (
                "claimed",
                "partial",
            ):
                conn.execute(
                    "UPDATE intents SET state = 'aborted', "
                    "updated_at = ? WHERE plan_id = ? "
                    "AND state IN ('claimed', 'partial')",
                    (now_text, plan["plan_id"]),
                )
                conn.execute(
                    "UPDATE plans SET status = 'planned' "
                    "WHERE plan_id = ? AND status IN ('applying', 'partial')",
                    (plan["plan_id"],),
                )

    def _mark_recovery_partial(
        self,
        conn: sqlite3.Connection,
        plan: dict[str, Any],
        generation: int,
        holder: str,
    ) -> None:
        now = self._now()
        now_text = _iso(now)
        with self._write_transaction(conn):
            self._require_lease(conn, generation, holder, now)
            intent = self._fetch_intent(conn, plan["plan_id"])
            if intent is None or intent["state"] not in (
                "claimed",
                "partial",
            ):
                return
            conn.execute(
                "UPDATE intents SET state = 'partial', updated_at = ? "
                "WHERE plan_id = ? AND state IN ('claimed', 'partial')",
                (now_text, plan["plan_id"]),
            )
            conn.execute(
                "UPDATE plans SET status = 'partial' WHERE plan_id = ? "
                "AND status = 'applying'",
                (plan["plan_id"],),
            )

    def _commit_reconciled_effect(
        self,
        conn: sqlite3.Connection,
        plan: dict[str, Any],
        plan_sha: str,
        generation: int,
        holder: str,
        record_effect: dict[str, Any],
        *,
        write_record_file: bool = False,
        _http_commit: Callable[
            [sqlite3.Connection, dict[str, Any], dict[str, Any]], None
        ]
        | None = None,
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        now = self._now()
        now_text = _iso(now)
        record_id = plan["record"]["record_id"]
        revision_after = plan["record"]["revision_after"]
        after_bytes = _pretty(plan["after"])
        after_digest = _digest(after_bytes)
        superseded = record_effect.get("state") == "superseded"
        result = {
            "status": "complete",
            "plan_id": plan["plan_id"],
            "plan_sha256": plan_sha,
            "operation": plan["operation"],
            "record_id": record_id,
            "revision_after": revision_after,
            "record": copy.deepcopy(plan["after"]),
            "record_sha256": after_digest,
            "superseded": superseded,
            "generation": generation,
            "replayed": False,
            "adopted": True,
        }
        result_text = _compact(result).decode("utf-8")
        with self._write_transaction(conn):
            self._require_lease(conn, generation, holder, now)
            intent = self._fetch_intent(conn, plan["plan_id"])
            if (
                intent is None
                or intent["state"] != "claimed"
                or intent["lease_generation"] != generation
            ):
                raise GatewayError("state_mismatch")
            if write_record_file:
                path = plan["record"]["path"]
                if os.path.lexists(path):
                    if (
                        _read_file_bytes(
                            path, MAX_RECORD_BYTES, "target_changed"
                        )
                        != after_bytes
                    ):
                        raise GatewayError("target_changed")
                else:
                    _ensure_record_dir(
                        self._root,
                        record_id,
                        create=plan["operation"] == "create",
                    )
                    _write_new_bytes(path, after_bytes, "target_changed")
            existing = conn.execute(
                "SELECT digest FROM records WHERE record_id = ? "
                "AND revision = ?",
                (record_id, revision_after),
            ).fetchone()
            if existing is not None:
                if existing["digest"] != after_digest:
                    raise GatewayError("state_mismatch")
            else:
                conn.execute(
                    "INSERT INTO records(record_id, revision, digest, "
                    "record_json, category, candidate_id, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        record_id,
                        revision_after,
                        after_digest,
                        after_bytes.decode("utf-8"),
                        plan["after"]["category"],
                        plan["after"]["source_candidate_id"],
                        plan["after"]["created_at"],
                    ),
                )
            pointer = conn.execute(
                "SELECT revision FROM pointers WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            if not superseded:
                if pointer is None:
                    if plan["record"]["revision_before"] != 0:
                        raise GatewayError("target_changed")
                    conn.execute(
                        "INSERT INTO pointers(record_id, revision, digest, "
                        "updated_at) VALUES(?, ?, ?, ?)",
                        (record_id, revision_after, after_digest, now_text),
                    )
                elif (
                    pointer["revision"]
                    == plan["record"]["revision_before"]
                ):
                    conn.execute(
                        "UPDATE pointers SET revision = ?, digest = ?, "
                        "updated_at = ? WHERE record_id = ? AND revision = ?",
                        (
                            revision_after,
                            after_digest,
                            now_text,
                            record_id,
                            plan["record"]["revision_before"],
                        ),
                    )
                elif pointer["revision"] != revision_after:
                    raise GatewayError("target_changed")
            conn.execute(
                "UPDATE plans SET status = 'applied', result_json = ? "
                "WHERE plan_id = ?",
                (result_text, plan["plan_id"]),
            )
            conn.execute(
                "UPDATE intents SET state = 'complete', result_json = ?, "
                "updated_at = ? WHERE plan_id = ? AND state = 'claimed'",
                (result_text, now_text, plan["plan_id"]),
            )
            self._release_lease(conn, generation, holder, now)
            if _http_commit is not None:
                _http_commit(conn, result, meta)
        return result

    # -- resume ------------------------------------------------------------

    def resume(self) -> dict[str, Any]:
        with self._open() as (conn, meta):
            state = meta["restore_state"]
            if state == "staged":
                raise GatewayError("restore_staged")
            if state == "in_progress":
                raise GatewayError("restore_in_progress")
            if state == "partial":
                raise GatewayError("restore_partial")
            if not meta["paused"]:
                return {
                    "status": "active",
                    "paused": False,
                    "restore_state": state,
                }
            now = _iso(self._now())
            with self._write_transaction(conn):
                conn.execute(
                    "UPDATE meta SET value = '0' WHERE key = 'paused'"
                )
                if state == "complete":
                    conn.execute(
                        "UPDATE meta SET value = 'resumed' "
                        "WHERE key = 'restore_state'"
                    )
                    state = "resumed"
                conn.execute(
                    "UPDATE meta SET value = ? WHERE key = 'resumed_at'",
                    (now,),
                )
        return {
            "status": "active",
            "paused": False,
            "restore_state": state,
        }

    # -- snapshot export ---------------------------------------------------

    def _require_consistent(
        self, conn: sqlite3.Connection, meta: dict[str, Any]
    ) -> None:
        if meta["restore_state"] in ("in_progress", "partial"):
            raise GatewayError("restore_pending")
        intent = conn.execute(
            "SELECT 1 FROM intents WHERE state IN ('claimed', 'partial') "
            "LIMIT 1"
        ).fetchone()
        if intent is not None:
            raise GatewayError("write_pending")
        applying = conn.execute(
            "SELECT 1 FROM plans WHERE status = 'applying' LIMIT 1"
        ).fetchone()
        if applying is not None:
            raise GatewayError("write_pending")

    def _collect_candidates(
        self, conn: sqlite3.Connection
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM candidates ORDER BY candidate_id"
        ).fetchall()
        result = []
        for row in rows:
            try:
                payload = row["payload"].encode("utf-8")
            except UnicodeEncodeError:
                raise GatewayError("candidate_drift") from None
            if _digest(payload) != row["digest"]:
                raise GatewayError("candidate_drift")
            try:
                value = json.loads(row["payload"])
            except (json.JSONDecodeError, ValueError, RecursionError):
                raise GatewayError("candidate_drift") from None
            normalized = _normalize_candidate(value)
            if (
                _compact(normalized) != payload
                or normalized["candidate_id"] != row["candidate_id"]
                or _candidate_identity(normalized) != row["identity_sha256"]
            ):
                raise GatewayError("candidate_drift")
            result.append(normalized)
        return result

    def _collect_records(
        self, conn: sqlite3.Connection, meta: dict[str, Any]
    ) -> tuple[
        list[dict[str, Any]], dict[str, int], dict[str, dict[str, Any]]
    ]:
        rows = conn.execute(
            "SELECT record_id, revision, digest, record_json, category "
            "FROM records ORDER BY record_id, revision"
        ).fetchall()
        by_key = {(row["record_id"], row["revision"]): row for row in rows}
        records_dir = _join(self._root, LIBRARY_DIR, RECORDS_DIR)
        try:
            dirs = set(os.listdir(records_dir))
        except OSError:
            raise GatewayError("state_mismatch") from None
        pointers = {
            row["record_id"]: row
            for row in conn.execute("SELECT * FROM pointers").fetchall()
        }
        if dirs != set(pointers):
            raise GatewayError("state_mismatch")
        all_records: list[dict[str, Any]] = []
        versions: dict[str, list[dict[str, Any]]] = {}
        for record_id in sorted(dirs):
            _hex32(record_id, "record_drift")
            directory = _join(records_dir, record_id)
            try:
                _attachment_import._verify_directory(
                    directory, "record_drift"
                )
                names = os.listdir(directory)
            except (OSError, ValueError):
                raise GatewayError("record_drift") from None
            except _attachment_import.ImportFailure:
                raise GatewayError("record_drift") from None
            expected_names = set()
            revisions = []
            for revision in sorted(
                row["revision"]
                for row in rows
                if row["record_id"] == record_id
            ):
                expected_names.add(f"r{revision}.json")
                path = _record_path(self._root, record_id, revision)
                _, record, digest = _read_record_file(
                    self._root,
                    record_id,
                    revision,
                    "record_drift",
                    categories=meta["categories"],
                )
                db_row = by_key.get((record_id, revision))
                if db_row is None:
                    raise GatewayError("state_mismatch")
                if (
                    digest != db_row["digest"]
                    or _pretty(record).decode("utf-8")
                    != db_row["record_json"]
                    or record["category"] != db_row["category"]
                ):
                    raise GatewayError("state_mismatch")
                records = versions.setdefault(record_id, [])
                if records:
                    previous = {
                        member["attachment_id"]: member
                        for member in records[-1]["attachments"]
                    }
                    current = {
                        member["attachment_id"]: member
                        for member in record["attachments"]
                    }
                    for attachment_id, member in previous.items():
                        if current.get(attachment_id) != member:
                            raise GatewayError("record_drift")
                    if record["revision"] != records[-1]["revision"] + 1:
                        raise GatewayError("record_drift")
                elif record["revision"] != 1:
                    raise GatewayError("record_drift")
                records.append(record)
                revisions.append(revision)
                all_records.append(record)
            if set(names) != expected_names:
                raise GatewayError("record_drift")
            pointer = pointers.get(record_id)
            if pointer is None or not revisions:
                raise GatewayError("state_mismatch")
            last = versions[record_id][-1]
            if (
                pointer["revision"] != last["revision"]
                or pointer["digest"] != _digest(_pretty(last))
            ):
                raise GatewayError("state_mismatch")
        for row in rows:
            if row["record_id"] not in versions:
                raise GatewayError("state_mismatch")
        active = {
            record_id: versions[record_id][-1]["revision"]
            for record_id in versions
        }
        return all_records, active, versions

    def _verify_all_packages(
        self,
        versions: dict[str, list[dict[str, Any]]],
    ) -> None:
        expected: dict[str, dict[str, Any]] = {}
        for record_id in sorted(versions):
            seen: set[str] = set()
            for record in versions[record_id]:
                for member in record["attachments"]:
                    if member["attachment_id"] in seen:
                        continue
                    seen.add(member["attachment_id"])
                    key = member["package"]
                    if key in expected and expected[key] != {
                        "record_id": record_id,
                        "revision": record["revision"],
                        "member": member,
                    }:
                        raise GatewayError("record_drift")
                    expected[key] = {
                        "record_id": record_id,
                        "revision": record["revision"],
                        "member": member,
                    }
        packages_root = _packages_root(self._root)
        try:
            entries = set(os.listdir(packages_root))
        except OSError:
            raise GatewayError("state_mismatch") from None
        if entries != set(expected):
            raise GatewayError(
                "package_unreferenced"
                if entries - set(expected)
                else "package_missing"
            )
        for name in sorted(expected):
            item = expected[name]
            _verify_package(
                packages_root,
                member=item["member"],
                record_id=item["record_id"],
                item_version=item["revision"],
                code="package_unverified",
            )

    def export_snapshot(self) -> dict[str, Any]:
        with self._open() as (conn, meta):
            self._require_consistent(conn, meta)
            candidates = self._collect_candidates(conn)
            records, active, versions = self._collect_records(conn, meta)
            self._verify_all_packages(versions)
            return {
                "workspace_id": meta["workspace_id"],
                "categories": list(meta["categories"]),
                "catalog_source": copy.deepcopy(meta["catalog_source"]),
                "candidates": candidates,
                "records": records,
                "active_revisions": active,
            }

    # -- attachment source / restore freeze --------------------------------

    def _record_version(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        record_id: str,
        revision: int,
    ) -> dict[str, Any]:
        row = conn.execute(
            "SELECT digest FROM records WHERE record_id = ? AND revision = ?",
            (record_id, revision),
        ).fetchone()
        if row is None:
            raise GatewayError("record_missing")
        _, record, digest = _read_record_file(
            self._root,
            record_id,
            revision,
            "record_unverified",
            categories=meta["categories"],
        )
        if digest != row["digest"]:
            raise GatewayError("record_drift")
        return record

    def _first_attachment_revision(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        record_id: str,
        attachment_id: str,
        revision: int,
    ) -> int:
        for candidate_revision in range(1, revision + 1):
            record = self._record_version(
                conn, meta, record_id, candidate_revision
            )
            if any(
                member["attachment_id"] == attachment_id
                for member in record["attachments"]
            ):
                return candidate_revision
        raise GatewayError("attachment_missing")

    def _member_for_relation(
        self, record: dict[str, Any], relation: Any
    ) -> dict[str, Any]:
        value = _text(relation, "usage_error", limit=128)
        matches: list[dict[str, Any]]
        if value in _attachment_import.ROLES:
            matches = [
                member
                for member in record["attachments"]
                if member["role"] == value
            ]
        else:
            try:
                attachment_id = _hex32(value, "usage_error")
            except GatewayError:
                raise GatewayError("usage_error") from None
            matches = [
                member
                for member in record["attachments"]
                if member["attachment_id"] == attachment_id
            ]
        if not matches:
            raise GatewayError("attachment_missing")
        if len(matches) > 1:
            raise GatewayError("attachment_ambiguous")
        return matches[0]

    def attachment_source(
        self, record_id: Any, relation: Any
    ) -> Path:
        rid = _hex32(record_id, "usage_error")
        with self._open() as (conn, meta):
            record = self._load_active_record(conn, meta, rid)
            if record is None:
                raise GatewayError("record_missing")
            member = self._member_for_relation(record, relation)
            first = self._first_attachment_revision(
                conn,
                meta,
                rid,
                member["attachment_id"],
                record["revision"],
            )
            projection = _verify_package(
                _packages_root(self._root),
                member=member,
                record_id=rid,
                item_version=first,
                code="package_unverified",
            )
            payload_path = projection.get("payload_path")
            if not isinstance(payload_path, str):
                raise GatewayError("package_unverified")
            try:
                measured = _attachment_import._walk(
                    payload_path, code="package_unverified"
                )
            except _attachment_import.ImportFailure:
                raise GatewayError("package_unverified") from None
            if (
                measured["bytes"] != member["bytes"]
                or measured["sha256"] != member["sha256"]
            ):
                raise GatewayError("package_unverified")
            return Path(payload_path)

    def _freeze_restore_target(
        self,
        meta: dict[str, Any],
        record_id: str,
        revision: int,
        member: dict[str, Any],
        source_path: str,
    ) -> dict[str, Any]:
        packages_root = _packages_root(self._root)
        client = _SyntheticClient(
            meta["workspace_id"],
            record_id,
            revision,
            member["attachment_id"],
            source_path,
        )
        try:
            envelope = _attachment_import.freeze(
                client,
                meta["workspace_id"],
                record_id,
                member["attachment_id"],
                source_path,
                packages_root,
                member["package"],
                member["role"],
            )
        except _attachment_import.ImportFailure:
            raise GatewayError("restore_invalid") from None
        _validate_p0_envelope(
            envelope,
            member=member,
            record_id=record_id,
            item_version=revision,
            packages_root=packages_root,
            source_path=source_path,
            server_id=meta["workspace_id"],
            package_name=member["package"],
            code="restore_invalid",
        )
        return envelope

    def freeze_restore_attachment(
        self,
        record_id: Any,
        revision: Any,
        member: Any,
        source: Any,
    ) -> dict[str, Any]:
        rid = _hex32(record_id, "usage_error")
        rev = _uint(revision, "usage_error")
        if rev < 1:
            raise GatewayError("usage_error")
        checked = _validate_attachment(member, "usage_error")
        if (
            checked["attachment_id"]
            != _attachment_id(rid, checked["role"], checked["sha256"])
            or checked["package"]
            != _package_name(rid, checked["role"], checked["sha256"])
        ):
            raise GatewayError("restore_mismatch")
        source_path = _path_argument(source, "usage_error")
        if not os.path.lexists(source_path):
            raise GatewayError("file_missing")
        try:
            source_name = _safe_child(
                _basename(source_path), "file_invalid"
            )
            measured = _attachment_import._measure_source(source_path)
        except _attachment_import.ImportFailure:
            raise GatewayError("file_invalid") from None
        if (
            source_name != checked["source_name"]
            or measured["bytes"] != checked["bytes"]
            or measured["sha256"] != checked["sha256"]
        ):
            raise GatewayError("restore_mismatch")
        with self._open() as (conn, meta):
            if not meta["paused"]:
                raise GatewayError("restore_not_paused")
            if meta["restore_state"] not in (
                "staged",
                "in_progress",
                "partial",
            ):
                raise GatewayError("restore_not_staged")
            if meta["restore_state"] == "staged":
                self._require_empty_history(conn, meta)
            if os.path.lexists(
                _join(_packages_root(self._root), checked["package"])
            ):
                raise GatewayError("restore_conflict")
            envelope = self._freeze_restore_target(
                meta, rid, rev, checked, source_path
            )
        return {
            "kind": envelope["kind"],
            "plan_sha256": envelope["plan_sha256"],
            "plan": copy.deepcopy(envelope["plan"]),
        }

    # -- restore -----------------------------------------------------------

    def _validate_snapshot(
        self, snapshot: Any, meta: dict[str, Any]
    ) -> dict[str, Any]:
        code = "restore_invalid"
        copied = _json_copy(snapshot, code, limit=MAX_SNAPSHOT_BYTES)
        if not isinstance(copied, dict) or set(copied) != set(SNAPSHOT_KEYS):
            raise GatewayError(code)
        source_workspace = _hex32(copied.get("workspace_id"), code)
        categories = _validate_categories(copied.get("categories"), code)
        if categories != meta["categories"]:
            raise GatewayError("restore_mismatch")
        catalog_source = copied.get("catalog_source")
        if not isinstance(catalog_source, dict):
            raise GatewayError(code)
        if _digest(_compact(catalog_source)) != meta["catalog_source_sha256"]:
            raise GatewayError("restore_mismatch")
        candidates_in = copied.get("candidates")
        if not isinstance(candidates_in, list):
            raise GatewayError(code)
        candidates: list[dict[str, Any]] = []
        candidate_ids: set[str] = set()
        for entry in candidates_in:
            try:
                normalized = _normalize_candidate(entry)
            except GatewayError:
                raise GatewayError(code) from None
            if normalized["candidate_id"] in candidate_ids:
                raise GatewayError(code)
            candidate_ids.add(normalized["candidate_id"])
            candidates.append(normalized)
        records_in = copied.get("records")
        if not isinstance(records_in, list):
            raise GatewayError(code)
        records: list[dict[str, Any]] = []
        versions: dict[str, list[dict[str, Any]]] = {}
        seen_keys: set[tuple[str, int]] = set()
        for entry in records_in:
            try:
                record = _validate_record(
                    entry, code=code, categories=meta["categories"]
                )
            except GatewayError:
                raise GatewayError(code) from None
            key = (record["record_id"], record["revision"])
            if key in seen_keys:
                raise GatewayError(code)
            seen_keys.add(key)
            if (
                record["source_candidate_id"] is not None
                and record["source_candidate_id"] not in candidate_ids
            ):
                raise GatewayError(code)
            records.append(record)
            versions.setdefault(record["record_id"], []).append(record)
        for record_id, entries in versions.items():
            entries.sort(key=lambda record: record["revision"])
            if [record["revision"] for record in entries] != list(
                range(1, len(entries) + 1)
            ):
                raise GatewayError(code)
            previous: list[dict[str, Any]] = []
            previous_updated: dt.datetime | None = None
            for record in entries:
                current = {
                    member["attachment_id"]: member
                    for member in record["attachments"]
                }
                for member in previous:
                    if current.get(member["attachment_id"]) != member:
                        raise GatewayError(code)
                previous = record["attachments"]
                updated = _parse_iso(record["updated_at"], code)
                if previous_updated is not None and updated < previous_updated:
                    raise GatewayError(code)
                previous_updated = updated
        active_in = copied.get("active_revisions")
        if not isinstance(active_in, dict) or set(active_in) != set(versions):
            raise GatewayError(code)
        active: dict[str, int] = {}
        for record_id, revision in active_in.items():
            if type(revision) is not int:
                raise GatewayError(code)
            entries = versions[record_id]
            if revision != entries[-1]["revision"]:
                raise GatewayError(code)
            active[record_id] = revision
        expected: dict[str, dict[str, Any]] = {}
        for record_id in sorted(versions):
            seen: set[str] = set()
            for record in versions[record_id]:
                for member in record["attachments"]:
                    if member["attachment_id"] in seen:
                        continue
                    seen.add(member["attachment_id"])
                    item = {
                        "record_id": record_id,
                        "revision": record["revision"],
                        "member": member,
                    }
                    if member["package"] in expected:
                        raise GatewayError(code)
                    expected[member["package"]] = item
        return {
            "workspace_id": source_workspace,
            "candidates": candidates,
            "records": records,
            "versions": versions,
            "active_revisions": active,
            "expected_packages": expected,
        }

    def _validate_restore_packages(
        self,
        packages: Any,
        normalized: dict[str, Any],
        meta: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        code = "restore_invalid"
        if not isinstance(packages, list):
            raise GatewayError(code)
        versions = normalized["versions"]
        expected = normalized["expected_packages"]
        items: dict[str, dict[str, Any]] = {}
        for entry in packages:
            copied = _json_copy(entry, code, limit=MAX_JSON_BYTES)
            if not isinstance(copied, dict):
                raise GatewayError(code)
            record_id = _hex32(copied.get("record_id"), code)
            revision = _uint(copied.get("revision"), code)
            relation = _text(copied.get("relation"), code, limit=128)
            plan_sha = _hex64(copied.get("plan_sha256"), code)
            source_path = _path_argument(copied.get("source"), code)
            entries = versions.get(record_id)
            if entries is None:
                raise GatewayError(code)
            target = None
            for record in entries:
                if record["revision"] == revision:
                    target = record
                    break
            if target is None:
                raise GatewayError(code)
            member = self._member_for_relation(target, relation)
            first = next(
                (
                    record["revision"]
                    for record in entries
                    if any(
                        candidate["attachment_id"]
                        == member["attachment_id"]
                        for candidate in record["attachments"]
                    )
                ),
                None,
            )
            if first != revision:
                raise GatewayError(code)
            expected_item = expected.get(member["package"])
            if expected_item is None or expected_item != {
                "record_id": record_id,
                "revision": revision,
                "member": member,
            }:
                raise GatewayError(code)
            if not os.path.lexists(source_path):
                raise GatewayError("restore_source_changed")
            try:
                measured = _attachment_import._measure_source(source_path)
            except _attachment_import.ImportFailure:
                raise GatewayError("restore_source_changed") from None
            if (
                _basename(source_path) != member["source_name"]
                or measured["bytes"] != member["bytes"]
                or measured["sha256"] != member["sha256"]
            ):
                raise GatewayError("restore_mismatch")
            packages_root = _packages_root(self._root)
            package_path = _join(packages_root, member["package"])
            envelope = None
            if os.path.lexists(package_path):
                projection = _verify_package(
                    packages_root,
                    member=member,
                    record_id=record_id,
                    item_version=revision,
                    code="restore_drift",
                )
                if projection.get("plan_sha256") != plan_sha:
                    raise GatewayError("restore_mismatch")
            else:
                envelope = self._freeze_restore_target(
                    meta, record_id, revision, member, source_path
                )
                if envelope["plan_sha256"] != plan_sha:
                    raise GatewayError("restore_mismatch")
            if member["package"] in items:
                raise GatewayError("restore_conflict")
            items[member["package"]] = {
                "record_id": record_id,
                "revision": revision,
                "member": member,
                "source_path": source_path,
                "plan_sha256": plan_sha,
                "envelope": envelope,
            }
        if set(items) != set(expected):
            raise GatewayError("restore_mismatch")
        return items

    def _check_restore_plan_file(
        self,
        plan_sha: str,
        snapshot: dict[str, Any],
        packages: list[dict[str, Any]],
    ) -> None:
        path = _join(self._root, STATE_DIR, RESTORE_PLAN_NAME)
        if not os.path.lexists(path):
            raise GatewayError("restore_invalid")
        try:
            payload = _attachment_import._read_bytes(
                path, MAX_PLAN_BYTES, "restore_invalid"
            )
        except _attachment_import.ImportFailure:
            raise GatewayError("restore_invalid") from None
        try:
            value = json.loads(payload.decode("utf-8"))
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            ValueError,
            RecursionError,
        ):
            raise GatewayError("restore_invalid") from None
        if not isinstance(value, dict):
            raise GatewayError("restore_invalid")
        if set(value) != {"kind", "plan_sha256", "plan"}:
            raise GatewayError("restore_invalid")
        if value.get("kind") != RESTORE_PLAN_KIND:
            raise GatewayError("restore_invalid")
        plan_sha_value = _hex64(value.get("plan_sha256"), "restore_invalid")
        plan = value.get("plan")
        if not isinstance(plan, dict):
            raise GatewayError("restore_invalid")
        try:
            canonical = _pretty(value)
        except GatewayError:
            raise GatewayError("restore_invalid") from None
        if canonical != payload:
            raise GatewayError("restore_invalid")
        if _digest(_pretty(plan)) != plan_sha_value:
            raise GatewayError("restore_invalid")
        if plan_sha_value != plan_sha:
            raise GatewayError("restore_mismatch")
        snapshot_bytes = _pretty(snapshot)
        descriptor = plan.get("snapshot")
        if not isinstance(descriptor, dict):
            raise GatewayError("restore_invalid")
        if (
            descriptor.get("path") != "snapshot.json"
            or descriptor.get("bytes") != len(snapshot_bytes)
            or descriptor.get("sha256") != _digest(snapshot_bytes)
        ):
            raise GatewayError("restore_mismatch")
        if _compact(plan.get("packages")) != _compact(packages):
            raise GatewayError("restore_mismatch")
        root = plan.get("root")
        if not isinstance(root, dict) or root.get("path") != self._root:
            raise GatewayError("restore_mismatch")
        identity = root.get("identity")
        if identity is not None:
            try:
                info = _attachment_import._verify_directory(
                    self._root, "restore_invalid"
                )
            except _attachment_import.ImportFailure:
                raise GatewayError("restore_invalid") from None
            if identity != _attachment_import._directory_identity(info):
                raise GatewayError("restore_mismatch")
        if plan.get("workspace_id") != snapshot.get("workspace_id"):
            raise GatewayError("restore_mismatch")
        if plan.get("status") != "paused":
            raise GatewayError("restore_mismatch")
        checkpoint = plan.get("checkpoint")
        if (
            not isinstance(checkpoint, dict)
            or not isinstance(checkpoint.get("path"), str)
            or not isinstance(checkpoint.get("sha256"), str)
        ):
            raise GatewayError("restore_invalid")

    def _require_empty_history(
        self, conn: sqlite3.Connection, meta: dict[str, Any]
    ) -> None:
        if not meta["paused"] or meta["restore_state"] != "staged":
            raise GatewayError("restore_not_staged")
        for table in (
            "candidates",
            "records",
            "pointers",
            "plans",
            "approvals",
            "intents",
            "leases",
        ):
            count = int(
                conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )
            if count:
                raise GatewayError("restore_invalid")
        for path in (_packages_root(self._root),):
            try:
                entries = os.listdir(path)
            except OSError:
                raise GatewayError("restore_invalid") from None
            if entries:
                raise GatewayError("restore_invalid")
        records_dir = _join(self._root, LIBRARY_DIR, RECORDS_DIR)
        try:
            entries = os.listdir(records_dir)
        except OSError:
            raise GatewayError("restore_invalid") from None
        if entries:
            raise GatewayError("restore_invalid")

    def _restore_effects_present(
        self, normalized: dict[str, Any], items: dict[str, dict[str, Any]]
    ) -> bool:
        for member_name in items:
            if os.path.lexists(_join(_packages_root(self._root), member_name)):
                return True
        for record in normalized["records"]:
            if os.path.lexists(
                _record_path(
                    self._root, record["record_id"], record["revision"]
                )
            ):
                return True
        return False

    def _verify_restore_effects(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        normalized: dict[str, Any],
        items: dict[str, dict[str, Any]],
        *,
        require_db: bool,
    ) -> None:
        code = "restore_drift"
        packages_root = _packages_root(self._root)
        try:
            package_entries = set(os.listdir(packages_root))
        except OSError:
            raise GatewayError(code) from None
        if package_entries - set(items):
            raise GatewayError(code)
        for name in sorted(items):
            item = items[name]
            if name not in package_entries:
                if require_db:
                    raise GatewayError(code)
                continue
            _verify_package(
                packages_root,
                member=item["member"],
                record_id=item["record_id"],
                item_version=item["revision"],
                code=code,
            )
        records_dir = _join(self._root, LIBRARY_DIR, RECORDS_DIR)
        try:
            record_entries = set(os.listdir(records_dir))
        except OSError:
            raise GatewayError(code) from None
        if record_entries - set(normalized["versions"]):
            raise GatewayError(code)
        for record in normalized["records"]:
            record_id = record["record_id"]
            expected = _pretty(record)
            path = _record_path(
                self._root, record_id, record["revision"]
            )
            if not os.path.lexists(path):
                if require_db:
                    raise GatewayError(code)
                continue
            try:
                payload = _read_file_bytes(
                    path, MAX_RECORD_BYTES, code
                )
            except GatewayError:
                raise GatewayError(code) from None
            if payload != expected:
                raise GatewayError(code)
        if not require_db:
            return
        if meta["restore_state"] != "complete":
            raise GatewayError(code)
        for record in normalized["records"]:
            row = conn.execute(
                "SELECT digest, record_json FROM records "
                "WHERE record_id = ? AND revision = ?",
                (record["record_id"], record["revision"]),
            ).fetchone()
            expected = _pretty(record)
            if (
                row is None
                or row["digest"] != _digest(expected)
                or row["record_json"] != expected.decode("utf-8")
            ):
                raise GatewayError(code)
        count = int(
            conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        )
        if count != len(normalized["records"]):
            raise GatewayError(code)
        for record_id, revision in normalized["active_revisions"].items():
            row = conn.execute(
                "SELECT revision, digest FROM pointers WHERE record_id = ?",
                (record_id,),
            ).fetchone()
            record = next(
                entry
                for entry in normalized["records"]
                if entry["record_id"] == record_id
                and entry["revision"] == revision
            )
            if (
                row is None
                or row["revision"] != revision
                or row["digest"] != _digest(_pretty(record))
            ):
                raise GatewayError(code)
        candidate_rows = conn.execute(
            "SELECT candidate_id, payload, digest FROM candidates"
        ).fetchall()
        if len(candidate_rows) != len(normalized["candidates"]):
            raise GatewayError(code)
        known = {row["candidate_id"] for row in candidate_rows}
        for candidate in normalized["candidates"]:
            if candidate["candidate_id"] not in known:
                raise GatewayError(code)
            row = conn.execute(
                "SELECT payload, digest, identity_sha256 FROM candidates "
                "WHERE candidate_id = ?",
                (candidate["candidate_id"],),
            ).fetchone()
            payload = _compact(candidate).decode("utf-8")
            if (
                row is None
                or row["payload"] != payload
                or row["digest"] != _digest(payload.encode("utf-8"))
                or row["identity_sha256"] != _candidate_identity(candidate)
            ):
                raise GatewayError(code)

    def _apply_restore_package(
        self,
        meta: dict[str, Any],
        item: dict[str, Any],
    ) -> dict[str, Any]:
        member = item["member"]
        record_id = item["record_id"]
        revision = item["revision"]
        source_path = item["source_path"]
        approved_sha = item["plan_sha256"]
        envelope = item.get("envelope")
        if envelope is None:
            raise GatewayError("restore_invalid")
        packages_root = _packages_root(self._root)
        client = _SyntheticClient(
            meta["workspace_id"],
            record_id,
            revision,
            member["attachment_id"],
            source_path,
        )
        _validate_p0_envelope(
            envelope,
            member=member,
            record_id=record_id,
            item_version=revision,
            packages_root=packages_root,
            source_path=source_path,
            server_id=meta["workspace_id"],
            package_name=member["package"],
            code="restore_invalid",
        )
        if envelope["plan_sha256"] != approved_sha:
            raise GatewayError("restore_mismatch")
        try:
            with _attachment_import._intake_authority(
                packages_root, member["package"]
            ):
                result = _attachment_import.apply(
                    client,
                    meta["workspace_id"],
                    record_id,
                    member["attachment_id"],
                    source_path,
                    packages_root,
                    member["package"],
                    member["role"],
                    approved_sha,
                )
        except _attachment_import.ImportFailure as exc:
            if exc.code == "output_error":
                raise GatewayError(
                    "restore_failed", partial=exc.partial
                ) from None
            raise _map_import_failure(
                exc, default="restore_failed"
            ) from None
        projection = _verify_package(
            packages_root,
            member=member,
            record_id=record_id,
            item_version=revision,
            code="restore_failed",
        )
        if (
            result.get("plan_sha256") != approved_sha
            or projection.get("plan_sha256") != approved_sha
        ):
            raise GatewayError("restore_failed", partial=True)
        return result

    def _write_restore_evidence(
        self,
        plan_sha: str,
        generation: int,
        normalized: dict[str, Any],
        items: dict[str, dict[str, Any]],
        written_packages: list[str],
        reused_packages: list[str],
        written_records: list[str],
        reused_records: list[str],
    ) -> dict[str, Any]:
        base = _join(self._root, BACKUPS_DIR, "restore-" + plan_sha[:16])
        _ensure_dir(base, "write_failed")
        attempt = _join(base, f"{PLAN_ATTEMPT_PREFIX}{generation}")
        _ensure_dir(attempt, "write_failed")
        evidence = {
            "kind": RESTORE_EVIDENCE_KIND,
            "schema_version": SCHEMA_VERSION,
            "plan_sha256": plan_sha,
            "source_workspace_id": normalized["workspace_id"],
            "generation": generation,
            "records": [
                {
                    "record_id": record["record_id"],
                    "revision": record["revision"],
                    "sha256": _digest(_pretty(record)),
                }
                for record in normalized["records"]
            ],
            "packages": [
                {
                    "name": name,
                    "record_id": items[name]["record_id"],
                    "revision": items[name]["revision"],
                    "sha256": items[name]["member"]["sha256"],
                }
                for name in sorted(items)
            ],
            "written_packages": written_packages,
            "reused_packages": reused_packages,
            "written_records": written_records,
            "reused_records": reused_records,
            "created_at": _iso(self._now()),
        }
        path = _join(attempt, "evidence.json")
        payload = _pretty(evidence)
        _write_new_bytes(path, payload, "write_failed")
        return {
            "path": path,
            "sha256": _digest(payload),
            "value": evidence,
        }

    def restore_snapshot(
        self,
        snapshot: Any,
        packages: Any,
        plan_sha256: Any,
    ) -> dict[str, Any]:
        plan_sha = _hex64(plan_sha256, "usage_error")
        with self._open() as (conn, meta):
            if not meta["paused"]:
                raise GatewayError("restore_not_paused")
            state = meta["restore_state"]
            if state in ("none", "resumed"):
                raise GatewayError("restore_not_staged")
            normalized = self._validate_snapshot(snapshot, meta)
            items = self._validate_restore_packages(
                packages, normalized, meta
            )
            self._check_restore_plan_file(plan_sha, snapshot, packages)
            if state == "complete":
                if meta["restore_digest"] != plan_sha:
                    raise GatewayError("already_restored")
                self._verify_restore_effects(
                    conn, meta, normalized, items, require_db=True
                )
                stored = meta["restore_result"] or {}
                stored = copy.deepcopy(stored)
                stored["replayed"] = True
                return stored
            if state in ("in_progress", "partial"):
                if meta["restore_digest"] != plan_sha:
                    raise GatewayError("restore_conflict")
                self._verify_restore_effects(
                    conn, meta, normalized, items, require_db=False
                )
            else:
                self._require_empty_history(conn, meta)
            generation, holder = self._claim_restore(
                conn, plan_sha, state, normalized, items
            )
            try:
                with self._write_transaction(conn):
                    self._require_restore_fence(
                        conn, plan_sha, generation, holder
                    )
                    (
                        written_packages,
                        reused_packages,
                        written_records,
                        reused_records,
                    ) = self._run_restore_files(
                        conn,
                        meta,
                        normalized,
                        items,
                        plan_sha,
                        generation,
                        holder,
                    )
                    evidence = self._write_restore_evidence(
                        plan_sha,
                        generation,
                        normalized,
                        items,
                        written_packages,
                        reused_packages,
                        written_records,
                        reused_records,
                    )
                    self._hook("before_restore_commit")
                    self._require_restore_fence(
                        conn, plan_sha, generation, holder
                    )
                    result = {
                        "status": "complete",
                        "plan_sha256": plan_sha,
                        "workspace_id": meta["workspace_id"],
                        "source_workspace_id": normalized["workspace_id"],
                        "paused": True,
                        "restore_state": "complete",
                        "records": len(normalized["versions"]),
                        "record_versions": len(normalized["records"]),
                        "candidates": len(normalized["candidates"]),
                        "packages": len(items),
                        "written_packages": written_packages,
                        "reused_packages": reused_packages,
                        "written_records": written_records,
                        "reused_records": reused_records,
                        "generation": generation,
                        "evidence": {
                            "path": evidence["path"],
                            "sha256": evidence["sha256"],
                        },
                        "replayed": False,
                    }
                    self._commit_restore(
                        conn,
                        meta,
                        normalized,
                        plan_sha,
                        generation,
                        holder,
                        result,
                    )
            except BaseException as exc:
                effects = self._restore_effects_present(
                    normalized, items
                )
                self._record_restore_failure(
                    conn, plan_sha, generation, holder, effects
                )
                if isinstance(exc, GatewayError):
                    if not exc.partial:
                        raise GatewayError(
                            exc.code,
                            partial=True,
                            evidence=exc.evidence,
                        ) from None
                    raise
                raise
            try:
                self._hook("after_restore_commit")
                with self._open() as (verify_conn, verify_meta):
                    if not verify_meta["paused"]:
                        raise GatewayError("readback_failed")
                    self._verify_restore_effects(
                        verify_conn,
                        verify_meta,
                        normalized,
                        items,
                        require_db=True,
                    )
            except GatewayError as exc:
                if not exc.partial:
                    raise GatewayError(
                        exc.code,
                        partial=True,
                        evidence=exc.evidence,
                    ) from None
                raise
            return result

    def _claim_restore(
        self,
        conn: sqlite3.Connection,
        plan_sha: str,
        state: str,
        normalized: dict[str, Any],
        items: dict[str, dict[str, Any]],
    ) -> tuple[int, str]:
        now = self._now()
        now_text = _iso(now)
        with self._write_transaction(conn):
            current_meta = _read_meta(conn)
            if not current_meta["paused"]:
                raise GatewayError("restore_not_paused")
            if current_meta["restore_state"] != state:
                raise GatewayError("state_mismatch")
            if state == "staged":
                self._require_empty_history(conn, current_meta)
            request_key = "restore-" + plan_sha[:16]
            self._bind_request_key(
                conn, RESTORE_INTENT_PLAN_ID, request_key
            )
            generation, holder = self._acquire_lease(
                conn, now, RESTORE_INTENT_PLAN_ID
            )
            intent = self._fetch_intent(
                conn, RESTORE_INTENT_PLAN_ID
            )
            if intent is None:
                conn.execute(
                    "INSERT INTO intents(plan_id, request_key, plan_sha256, "
                    "state, lease_generation, created_at, updated_at, "
                    "result_json) VALUES(?, ?, ?, 'claimed', ?, ?, ?, NULL)",
                    (
                        RESTORE_INTENT_PLAN_ID,
                        "restore-" + plan_sha[:16],
                        plan_sha,
                        generation,
                        now_text,
                        now_text,
                    ),
                )
            else:
                if intent["plan_sha256"] != plan_sha:
                    raise GatewayError("restore_conflict")
                conn.execute(
                    "UPDATE intents SET state = 'claimed', "
                    "lease_generation = ?, updated_at = ? WHERE plan_id = ?",
                    (generation, now_text, RESTORE_INTENT_PLAN_ID),
                )
            conn.execute(
                "UPDATE meta SET value = 'in_progress' "
                "WHERE key = 'restore_state'"
            )
            conn.execute(
                "UPDATE meta SET value = ? WHERE key = 'restore_digest'",
                (plan_sha,),
            )
            conn.execute(
                "UPDATE meta SET value = '' WHERE key = 'restore_result'"
            )
        return generation, holder

    def _require_restore_fence(
        self,
        conn: sqlite3.Connection,
        plan_sha: str,
        generation: int,
        holder: str,
    ) -> None:
        self._require_lease(conn, generation, holder, self._now())
        current_meta = _read_meta(conn)
        if (
            not current_meta["paused"]
            or current_meta["restore_state"] != "in_progress"
            or current_meta["restore_digest"] != plan_sha
        ):
            raise GatewayError("state_mismatch")
        intent = self._fetch_intent(conn, RESTORE_INTENT_PLAN_ID)
        if (
            intent is None
            or intent["state"] != "claimed"
            or intent["lease_generation"] != generation
            or intent["plan_sha256"] != plan_sha
        ):
            raise GatewayError("state_mismatch")

    def _run_restore_files(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        normalized: dict[str, Any],
        items: dict[str, dict[str, Any]],
        plan_sha: str,
        generation: int,
        holder: str,
    ) -> tuple[list[str], list[str], list[str], list[str]]:
        packages_root = _packages_root(self._root)
        written_packages: list[str] = []
        reused_packages: list[str] = []
        for name in sorted(items):
            self._require_restore_fence(conn, plan_sha, generation, holder)
            item = items[name]
            path = _join(packages_root, name)
            if os.path.lexists(path):
                projection = _verify_package(
                    packages_root,
                    member=item["member"],
                    record_id=item["record_id"],
                    item_version=item["revision"],
                    code="restore_drift",
                )
                if projection.get("plan_sha256") != item["plan_sha256"]:
                    raise GatewayError("restore_mismatch")
                reused_packages.append(name)
            else:
                self._apply_restore_package(meta, item)
                written_packages.append(name)
        self._hook("after_restore_packages")

        written_records: list[str] = []
        reused_records: list[str] = []
        allowed: dict[str, set[str]] = {}
        for record in normalized["records"]:
            allowed.setdefault(record["record_id"], set()).add(
                f"r{record['revision']}.json"
            )
        for record in normalized["records"]:
            self._require_restore_fence(conn, plan_sha, generation, holder)
            record_id = record["record_id"]
            _ensure_restore_record_dir(
                self._root, record_id, allowed[record_id]
            )
            path = _record_path(
                self._root, record_id, record["revision"]
            )
            payload = _pretty(record)
            if os.path.lexists(path):
                if (
                    _read_file_bytes(path, MAX_RECORD_BYTES, "restore_drift")
                    != payload
                ):
                    raise GatewayError("restore_drift")
                reused_records.append(f"{record_id}/r{record['revision']}")
            else:
                _write_new_bytes(path, payload, "restore_failed")
                written_records.append(f"{record_id}/r{record['revision']}")
        self._hook("after_restore_records")
        return (
            written_packages,
            reused_packages,
            written_records,
            reused_records,
        )

    def _commit_restore(
        self,
        conn: sqlite3.Connection,
        meta: dict[str, Any],
        normalized: dict[str, Any],
        plan_sha: str,
        generation: int,
        holder: str,
        result: dict[str, Any],
    ) -> None:
        now = self._now()
        now_text = _iso(now)
        result_text = _compact(result).decode("utf-8")
        with self._write_transaction(conn):
            self._require_lease(conn, generation, holder, now)
            intent = self._fetch_intent(
                conn, RESTORE_INTENT_PLAN_ID
            )
            if (
                intent is None
                or intent["state"] != "claimed"
                or intent["lease_generation"] != generation
                or intent["plan_sha256"] != plan_sha
            ):
                raise GatewayError("state_mismatch")
            for record in normalized["records"]:
                expected = _pretty(record)
                digest = _digest(expected)
                row = conn.execute(
                    "SELECT digest FROM records WHERE record_id = ? "
                    "AND revision = ?",
                    (record["record_id"], record["revision"]),
                ).fetchone()
                if row is not None:
                    if row["digest"] != digest:
                        raise GatewayError("restore_drift")
                    continue
                conn.execute(
                    "INSERT INTO records(record_id, revision, digest, "
                    "record_json, category, candidate_id, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        record["record_id"],
                        record["revision"],
                        digest,
                        expected.decode("utf-8"),
                        record["category"],
                        record["source_candidate_id"],
                        record["created_at"],
                    ),
                )
            for record_id, revision in normalized[
                "active_revisions"
            ].items():
                record = next(
                    entry
                    for entry in normalized["records"]
                    if entry["record_id"] == record_id
                    and entry["revision"] == revision
                )
                digest = _digest(_pretty(record))
                row = conn.execute(
                    "SELECT revision, digest FROM pointers "
                    "WHERE record_id = ?",
                    (record_id,),
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO pointers(record_id, revision, digest, "
                        "updated_at) VALUES(?, ?, ?, ?)",
                        (record_id, revision, digest, now_text),
                    )
                elif (
                    row["revision"] != revision
                    or row["digest"] != digest
                ):
                    raise GatewayError("restore_drift")
            for candidate in normalized["candidates"]:
                payload = _compact(candidate).decode("utf-8")
                digest = _digest(payload.encode("utf-8"))
                row = conn.execute(
                    "SELECT payload, digest FROM candidates "
                    "WHERE candidate_id = ?",
                    (candidate["candidate_id"],),
                ).fetchone()
                if row is not None:
                    if row["payload"] != payload or row["digest"] != digest:
                        raise GatewayError("restore_drift")
                    continue
                conn.execute(
                    "INSERT INTO candidates(candidate_id, status, "
                    "identity_sha256, payload, digest, created_at, stored_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate["candidate_id"],
                        candidate["status"],
                        _candidate_identity(candidate),
                        payload,
                        digest,
                        now_text,
                        now_text,
                    ),
                )
            conn.execute(
                "UPDATE meta SET value = 'complete' "
                "WHERE key = 'restore_state'"
            )
            conn.execute(
                "UPDATE meta SET value = ? WHERE key = 'restore_digest'",
                (plan_sha,),
            )
            conn.execute(
                "UPDATE meta SET value = ? WHERE key = 'restore_result'",
                (result_text,),
            )
            conn.execute(
                "UPDATE intents SET state = 'complete', result_json = ?, "
                "updated_at = ? WHERE plan_id = ? AND state = 'claimed'",
                (result_text, now_text, RESTORE_INTENT_PLAN_ID),
            )
            self._release_lease(conn, generation, holder, now)

    def _record_restore_failure(
        self,
        conn: sqlite3.Connection,
        plan_sha: str,
        generation: int,
        holder: str,
        effects: bool,
    ) -> None:
        now = self._now()
        now_text = _iso(now)
        try:
            with self._write_transaction(conn):
                intent = self._fetch_intent(conn, RESTORE_INTENT_PLAN_ID)
                if (
                    intent is not None
                    and intent["state"] == "claimed"
                    and intent["lease_generation"] == generation
                    and intent["plan_sha256"] == plan_sha
                ):
                    conn.execute(
                        "UPDATE meta SET value = ? "
                        "WHERE key = 'restore_state'",
                        ("partial" if effects else "in_progress",),
                    )
                    conn.execute(
                        "UPDATE intents SET state = ?, updated_at = ? "
                        "WHERE plan_id = ? AND state = 'claimed' "
                        "AND lease_generation = ?",
                        (
                            "partial" if effects else "aborted",
                            now_text,
                            RESTORE_INTENT_PLAN_ID,
                            generation,
                        ),
                    )
                self._release_lease(conn, generation, holder, now)
        except GatewayError:
            pass
        except sqlite3.Error:
            pass
