"""Portable P2 intake checkpoints and paused, approved restores.

Checkpoint layout
-----------------

A checkpoint is one self-contained local directory::

    manifest.json                     written last; the checkpoint identity
    snapshot.json                     portable logical workspace state
    attachments/<digest32>/<name>     full bytes of each linked attachment

All JSON files use canonical bytes (sorted keys, two-space indent, UTF-8, one
trailing LF). ``manifest.json`` lists the snapshot and every payload with its
exact byte count and SHA-256; its own SHA-256 is the checkpoint identity the
caller approves. The snapshot contains exactly the six fields returned by
``Gateway.export_snapshot``: ``workspace_id``, ``categories``,
``catalog_source``, ``candidates``, ``records`` and ``active_revisions``.

Portability rules
-----------------

* The snapshot is the gateway's already-projected state. It is not re-filtered
  for names such as ``approval``, ``lease`` or ``authority``: those may be
  ordinary bibliographic field names, and their exact bytes are preserved.
  Candidate authority removal belongs to the explicit gateway flow. Only the
  six-field top-level shape is enforced here; an export that still carries a
  gateway-private envelope is rejected as an unsupported version.
* Every record version is kept and sorted by ``(record_id, revision)``.
  ``active_revisions`` is explicit.
* An attachment member keeps at least ``attachment_id``, ``role``, ``sha256``,
  ``bytes``, ``package`` and ``source_name``. Package names and source
  basenames are safe single components and are preserved in the new root.
  Roles are the import gateway's declared roles (``pdf`` and ``si``); sizes
  are bounded by the same 256 MiB import limit, and names use the same child
  name validation as the import gateway. The payload directory is derived
  from package, source name, size and digest, so the same logical attachment
  always resolves to the same portable path.
* P0-private member fields (plan digests, intents, receipts, locators, file
  identity) never enter the portable record; ``sanitized.p0_fields`` records
  how many were removed. The P0 sub-plan SHA is therefore regenerated at
  restore time and stored only in the approved restore plan.
* A relation is the pair ``(record_id, relation)``, where ``relation``
  defaults to ``attachment_id``. One relation is planned once, at the first
  record revision where it appears, and always names one immutable payload.
  A changed attachment must use a new relation identifier; the checkpoint
  refuses ambiguous history instead of choosing a version.
* A candidate without ``record_id`` is an ordinary unlinked Inbox input. It is
  preserved verbatim and produces no evidence entry. When a present
  ``record_id`` or relation cannot be resolved, the candidate is still kept
  byte for byte and a bounded evidence entry is recorded (``missing_record``,
  ``missing_revision``, ``missing_relation``, ``missing_active_revision`` or
  ``invalid_reference``) for the later queue recheck.

Restore protocol
----------------

``plan_restore`` verifies the approved manifest digest, reads every checkpoint
file independently, reserves a brand-new paused workspace root through
``init_workspace(Path(root), categories, catalog_source, paused=True)``, asks
``IntakeGateway(Path(root)).freeze_restore_attachment`` for one P0 plan per
unique relation, and writes ``<root>/state/restore-plan.json``. The call passes
the gateway's exact six-field member (``attachment_id``, ``role``, ``sha256``,
``bytes``, ``package``, ``source_name``) and the verified checkpoint payload;
the gateway freezes the real target below the new root's package directory
without writing a record. The old library is never opened or borrowed. That
canonical envelope's ``plan`` digest is the value the caller must approve. The
plan body also carries one exact ``review`` entry per relation (role, source
name, size, digest, package, checkpoint source, output root and target), so
the CLI user can inspect every target before approval. Planning writes no
active record, no P0 package and no candidate execution.

``restore`` accepts only the approved plan digest. It re-reads the plan,
requires its exact canonical bytes, rechecks the checkpoint, the root identity
and every payload, and then treats each P0 target separately:

* an absent target is frozen again and must reproduce the approved atomic
  P0 plan digest (``freeze_restore_attachment`` refuses existing packages, so
  it is never called for a complete one);
* an existing target must pass the shared read-only package audit with exactly
  the approved atomic P0 plan digest and matching role, source and package
  fields; only then is it a replayable, verified effect;
* any other existing target is unclear and is refused instead of overwritten.

The write itself is delegated to
``IntakeGateway(Path(root)).restore_snapshot(snapshot, packages, plan_sha256)``,
which owns the library lease and write-permission path and must use the same
``_attachment_import.apply`` controlled entry. Afterwards this module
independently re-reads the restored snapshot and every P0 package, compares
counts, record versions, active pointers, relations, roles and full attachment
SHA-256, and never resumes the queue. Failures keep the paused root and
partial evidence in place.

Gateway seam
------------

The default opener imports :mod:`rla._intake_gateway` lazily and uses the
frozen signatures only: ``IntakeGateway(Path(root))`` and
``init_workspace(Path(root), categories, catalog_source, paused=True)``.
No signature inspection, factory alias or extra constructor argument is
attempted. The four gateway methods ``export_snapshot``,
``attachment_source``, ``freeze_restore_attachment(record_id, revision,
member, source)`` and ``restore_snapshot`` are required by the shared
contract. Freezing happens on the new root gateway and binds the real new-root
package; no record is pre-written to make it work. This module never calls
``_attachment_import.apply`` itself and never enters the intake authority
context; the gateway is the only writer.

Failure codes (``RecoveryError.code``)
--------------------------------------

``usage_error``          Invalid argument form or digest text.
``output_error``         A new checkpoint/root exists, its parent chain is not
                         an ordinary local directory, a P1/P2 workspace
                         marker reserves the location, forbidden containment
                         applies, or a local write/readback failed.
``snapshot_failed``      ``export_snapshot`` raised.
``snapshot_invalid``     The exported state violates the portable contract.
``attachment_failed``    ``attachment_source`` raised.
``attachment_invalid``   The returned payload path, name, size or digest is
                         not the linked member.
``checkpoint_invalid``   Checkpoint layout, manifest, snapshot or file bytes
                         are malformed, extra, missing or inconsistent.
``checkpoint_changed``   The manifest digest differs from the approved value.
``plan_missing``         The staged restore plan is absent.
``plan_invalid``         The staged plan file is malformed or not canonical.
``plan_changed``         The approved plan, checkpoint, root identity, target
                         review entry or a P0 sub-plan no longer matches.
``freeze_failed``        The gateway could not freeze a restore package plan.
``restore_failed``       The gateway refused or failed the restore write, or
                         existing package bytes are unclear.
``verify_failed``        Independent post-restore readback disagreed.
``gateway_unavailable``  No usable intake gateway implementation was found.

``RecoveryError.partial`` is true when this call reserved a checkpoint/root
and retained evidence, or when a restore write may have taken effect.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any

from . import _attachment_import as _import
from . import _files

CHECKPOINT_KIND = "rla_intake_checkpoint_manifest"
RESTORE_PLAN_KIND = "rla_intake_restore_plan"
SCHEMA_VERSION = 1

MANIFEST_NAME = "manifest.json"
SNAPSHOT_NAME = "snapshot.json"
ATTACHMENTS_DIR = "attachments"
STATE_DIR = "state"
RESTORE_PLAN_NAME = "restore-plan.json"

SNAPSHOT_KEYS = frozenset(
    {
        "workspace_id",
        "categories",
        "catalog_source",
        "candidates",
        "records",
        "active_revisions",
    }
)
COUNTS_KEYS = frozenset(
    {
        "records",
        "record_versions",
        "active_records",
        "candidates",
        "attachments",
        "attachment_files",
        "categories",
        "missing_references",
    }
)
MEMBER_FIELDS = frozenset(
    {"attachment_id", "role", "sha256", "bytes", "package", "source_name"}
)
# The gateway's frozen freeze_restore_attachment argument is the exact
# six-field member projection, in this order.
MEMBER_PROJECTION = (
    "attachment_id",
    "role",
    "sha256",
    "bytes",
    "package",
    "source_name",
)
# P0-private members never enter a portable record. Other member fields,
# including any bibliographic text, are preserved exactly.
P0_MEMBER_KEYS = frozenset(
    {
        "plan",
        "plan_sha256",
        "intent",
        "intent_sha256",
        "receipt",
        "receipt_sha256",
        "approval",
        "approval_sha256",
        "package_path",
        "output_root",
        "identity",
        "locator",
        "layout",
    }
)

MANIFEST_KEYS = frozenset(
    {
        "kind",
        "schema_version",
        "workspace_id",
        "snapshot",
        "files",
        "counts",
        "sanitized",
        "candidate_evidence",
    }
)
FILE_KEYS = frozenset({"path", "bytes", "sha256"})
PLAN_BODY_KEYS = frozenset(
    {
        "schema_version",
        "checkpoint",
        "snapshot",
        "workspace_id",
        "root",
        "packages",
        "review",
        "counts",
        "status",
    }
)
PLAN_ENVELOPE_KEYS = frozenset({"kind", "plan_sha256", "plan"})
PACKAGE_KEYS = frozenset(
    {"record_id", "revision", "relation", "source", "plan_sha256"}
)
REVIEW_KEYS = frozenset(
    {
        "record_id",
        "revision",
        "relation",
        "role",
        "source_name",
        "bytes",
        "sha256",
        "package",
        "output_root",
        "target",
        "source",
        "plan_sha256",
    }
)
P0_ENVELOPE_KEYS = frozenset({"kind", "plan_sha256", "plan"})

MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_PLAN_BYTES = 32 * 1024 * 1024
MAX_LOCATION_CHARS = 1024
MAX_WORKSPACE_ID_CHARS = 128
MAX_ID_CHARS = 256
MAX_RELATION_CHARS = 256
MAX_ROLE_CHARS = 64
# Windows limits one path component to 255 UTF-16 units and the import
# gateway imposes no smaller name bound, so these must not be tighter.
MAX_PACKAGE_NAME_CHARS = 255
MAX_SOURCE_NAME_CHARS = 255
MAX_RECORD_VERSIONS = 100000
MAX_CANDIDATES = 100000
MAX_CATEGORIES = 10000
MAX_FILES = 100000
MAX_EVIDENCE = 1000
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 2000000
MAX_JSON_TEXT_CHARS = 1024 * 1024
MAX_RELATIVE_PATH_CHARS = 512

_HEX_RE = re.compile(r"[0-9a-f]{64}")
_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_RELATIVE_PART_RE = re.compile(r"[0-9a-f]{32}")
_RESERVED_MARKERS = ("RLA-Workbench.json", "RLA-Intake.json")
_EVIDENCE_REASONS = frozenset(
    {
        "invalid_reference",
        "missing_record",
        "missing_active_revision",
        "missing_revision",
        "missing_relation",
    }
)


class RecoveryError(Exception):
    """One fixed recovery failure; ``code`` is safe for CLI diagnostics."""

    def __init__(
        self,
        code: str,
        *,
        partial: bool = False,
        evidence: dict | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.partial = bool(partial)
        self.evidence = {} if evidence is None else dict(evidence)


# ---------------------------------------------------------------------------
# Small validation helpers
# ---------------------------------------------------------------------------


def _path_module():
    return _import._path_module()


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: object) -> bytes:
    return _import._canonical(value)


def _uint(value: object, code: str) -> int:
    if type(value) is not int or value < 0:
        raise RecoveryError(code)
    return value


def _sha256(value: object, code: str) -> str:
    if not isinstance(value, str) or _HEX_RE.fullmatch(value) is None:
        raise RecoveryError(code)
    return value


def _text(value: object, code: str, *, limit: int) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= limit
        or _import._unpaired_surrogate(value)
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise RecoveryError(code)
    return value


def _child_name(value: object, code: str, *, limit: int) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or _import._unpaired_surrogate(value)
    ):
        raise RecoveryError(code)
    try:
        _files.validate_child_name(value)
    except _files.PathUsageError:
        raise RecoveryError(code) from None
    return value


def _path_text(value: object, code: str, *, allow_root: bool = False) -> str:
    if isinstance(value, Path):
        text = str(value)
    elif isinstance(value, str):
        text = value
    else:
        raise RecoveryError(code)
    try:
        return _import._normalize_absolute(
            text, allow_root=allow_root, code=code
        )
    except _import.ImportFailure:
        raise RecoveryError(code) from None


def _existing_directory(value: object, code: str) -> tuple[str, os.stat_result]:
    text = _path_text(value, code)
    try:
        info = _import._verify_directory(text, code)
    except _import.ImportFailure:
        raise RecoveryError(code) from None
    return text, info


def _mkdir(path: str, *, partial: bool) -> None:
    try:
        os.mkdir(path)
    except (FileExistsError, OSError, ValueError):
        raise RecoveryError("output_error", partial=partial) from None
    try:
        info = _files._directory_stat(path)
    except (_files.PathUsageError, OSError, ValueError):
        raise RecoveryError("output_error", partial=True) from None
    if info.st_ino == 0:
        raise RecoveryError("output_error", partial=True)


def _write_new_file(path: str, payload: bytes, *, partial: bool) -> None:
    try:
        _import._verify_directory(_path_module().dirname(path), "output_error")
    except _import.ImportFailure:
        raise RecoveryError("output_error", partial=partial) from None
    try:
        stream = open(path, "xb", buffering=0)
    except (OSError, ValueError):
        raise RecoveryError("output_error", partial=partial) from None
    try:
        try:
            written = stream.write(payload)
            if written != len(payload):
                raise OSError("short write")
            stream.flush()
            os.fsync(stream.fileno())
        except (OSError, ValueError):
            raise RecoveryError("output_error", partial=True) from None
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    try:
        readback = _import._read_bytes(path, len(payload), "output_error")
    except _import.ImportFailure:
        raise RecoveryError("output_error", partial=True) from None
    if readback != payload:
        raise RecoveryError("output_error", partial=True)


def _gateway_evidence(exc: BaseException) -> dict:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and _CODE_RE.fullmatch(code) is not None:
        return {"gateway_code": code}
    return {"gateway_error": True}


def _is_within(candidate: str, ancestor: str) -> bool:
    module = _path_module()
    left = module.normcase(candidate)
    right = module.normcase(ancestor)
    prefix = right if right.endswith(module.sep) else right + module.sep
    return left == right or left.startswith(prefix)


def _reserved_marker_ancestor(directory: str) -> bool:
    """Fail closed below a P1 vault or P2 intake workspace marker.

    The marker names are reserved by the P1/P2 workspace contracts. Any entry
    with one of those names is a boundary, even when its content is unreadable
    or unexpected, so a damaged marker never broadens the accepted location.
    """

    current = directory
    module = _path_module()
    while True:
        for name in _RESERVED_MARKERS:
            if os.path.lexists(module.join(current, name)):
                return True
        parent = module.dirname(current)
        if parent == current:
            return False
        current = parent


def _admit_new_location(
    value: object,
    *,
    forbidden: tuple[str, ...],
    code: str = "output_error",
) -> str:
    text = _path_text(value, code="usage_error")
    if len(text) > MAX_LOCATION_CHARS:
        raise RecoveryError(code)
    if os.path.lexists(text):
        raise RecoveryError(code)
    module = _path_module()
    parent = module.dirname(text)
    if parent == text:
        raise RecoveryError(code)
    try:
        _import._verify_directory(parent, code)
    except _import.ImportFailure:
        raise RecoveryError(code) from None
    if _reserved_marker_ancestor(parent):
        raise RecoveryError(code)
    _child_name(module.basename(text), code, limit=MAX_PACKAGE_NAME_CHARS)
    for root in forbidden:
        if _is_within(text, root) or _is_within(root, text):
            raise RecoveryError(code)
    return text


# ---------------------------------------------------------------------------
# Strict JSON decoding
# ---------------------------------------------------------------------------


def _pairs(pairs: list[tuple[str, Any]]) -> dict:
    value: dict = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _constant(text: str) -> None:
    raise ValueError("non-finite number")


def _bounded_json(value: object, code: str) -> None:
    stack: list[tuple[object, int]] = [(value, 0)]
    nodes = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > MAX_JSON_NODES or depth > MAX_JSON_DEPTH:
            raise RecoveryError(code)
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str) or len(key) > MAX_JSON_TEXT_CHARS:
                    raise RecoveryError(code)
                if _import._unpaired_surrogate(key):
                    raise RecoveryError(code)
                stack.append((child, depth + 1))
        elif isinstance(item, list):
            for child in item:
                stack.append((child, depth + 1))
        elif isinstance(item, str):
            if (
                len(item) > MAX_JSON_TEXT_CHARS
                or _import._unpaired_surrogate(item)
            ):
                raise RecoveryError(code)
        elif isinstance(item, bool) or item is None:
            continue
        elif type(item) is int:
            continue
        elif type(item) is float:
            if not math.isfinite(item):
                raise RecoveryError(code)
        else:
            raise RecoveryError(code)


def _decode_json(payload: bytes, code: str, maximum: int) -> dict:
    if len(payload) > maximum:
        raise RecoveryError(code)
    try:
        text = payload.decode("utf-8")
        value = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_constant=_constant,
        )
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        RecursionError,
    ):
        raise RecoveryError(code) from None
    if not isinstance(value, dict):
        raise RecoveryError(code)
    _bounded_json(value, code)
    try:
        _canonical(value)
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise RecoveryError(code) from None
    return value


def _json_copy(value: object, code: str) -> dict:
    try:
        payload = _canonical(value)
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise RecoveryError(code) from None
    return _decode_json(payload, code, MAX_SNAPSHOT_BYTES)


# ---------------------------------------------------------------------------
# Portable snapshot normalization
# ---------------------------------------------------------------------------


def _sanitize_member(member: dict, code: str) -> int:
    removed = 0
    for key in list(member):
        if key in P0_MEMBER_KEYS:
            del member[key]
            removed += 1
    if not MEMBER_FIELDS <= set(member):
        raise RecoveryError(code)
    _text(member.get("attachment_id"), code, limit=MAX_ID_CHARS)
    role = _text(member.get("role"), code, limit=MAX_ROLE_CHARS)
    if role not in _import.ROLES:
        raise RecoveryError(code)
    _sha256(member.get("sha256"), code)
    if _uint(member.get("bytes"), code) > _import.MAX_ATTACHMENT_BYTES:
        raise RecoveryError(code)
    _child_name(member.get("package"), code, limit=MAX_PACKAGE_NAME_CHARS)
    _child_name(member.get("source_name"), code, limit=MAX_SOURCE_NAME_CHARS)
    if "relation" in member:
        _text(member.get("relation"), code, limit=MAX_RELATION_CHARS)
    return removed


def _payload_relative(member: dict) -> str:
    identity = {
        "package": member["package"],
        "source_name": member["source_name"],
        "sha256": member["sha256"],
        "bytes": member["bytes"],
    }
    digest = _digest(_canonical(identity))[:32]
    return f"{ATTACHMENTS_DIR}/{digest}/{member['source_name']}"


def _relative_parts(path: object, code: str) -> tuple[str, ...]:
    if not isinstance(path, str) or not path:
        raise RecoveryError(code)
    if len(path) > MAX_RELATIVE_PATH_CHARS:
        raise RecoveryError(code)
    if "\\" in path or "\x00" in path or _import._unpaired_surrogate(path):
        raise RecoveryError(code)
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise RecoveryError(code)
    if path == SNAPSHOT_NAME:
        return tuple(parts)
    if len(parts) != 3 or parts[0] != ATTACHMENTS_DIR:
        raise RecoveryError(code)
    if _RELATIVE_PART_RE.fullmatch(parts[1]) is None:
        raise RecoveryError(code)
    _child_name(parts[2], code, limit=MAX_SOURCE_NAME_CHARS)
    return tuple(parts)


def _join_relative(root: str, relative: str, code: str) -> str:
    parts = _relative_parts(relative, code)
    return _path_module().join(root, *parts)


def _member_relation(member: dict) -> object:
    return member.get("relation", member["attachment_id"])


def _gateway_member(member: dict) -> dict:
    """Project the exact six fields the gateway freezes for a restore."""

    return {key: member[key] for key in MEMBER_PROJECTION}


@dataclasses.dataclass(frozen=True)
class _SnapshotData:
    value: dict
    relations: tuple[dict, ...]
    payloads: dict[str, dict]
    counts: dict
    evidence: list[dict]
    stripped_p0: int


def _normalize_snapshot(
    raw: object, code: str = "snapshot_invalid"
) -> _SnapshotData:
    value = _json_copy(raw, code)
    if set(value) != SNAPSHOT_KEYS:
        raise RecoveryError(code)

    _text(value["workspace_id"], code, limit=MAX_WORKSPACE_ID_CHARS)
    categories = value["categories"]
    catalog_source = value["catalog_source"]
    candidates = value["candidates"]
    raw_records = value["records"]
    raw_active = value["active_revisions"]
    if not isinstance(categories, list) or len(categories) > MAX_CATEGORIES:
        raise RecoveryError(code)
    if not isinstance(catalog_source, dict):
        raise RecoveryError(code)
    if not isinstance(candidates, list) or len(candidates) > MAX_CANDIDATES:
        raise RecoveryError(code)
    for candidate in candidates:
        if not isinstance(candidate, dict):
            raise RecoveryError(code)
    if not isinstance(raw_records, list):
        raise RecoveryError(code)
    if len(raw_records) > MAX_RECORD_VERSIONS:
        raise RecoveryError(code)
    if not isinstance(raw_active, dict):
        raise RecoveryError(code)

    records: list[tuple[dict, str, int, list[dict]]] = []
    revisions: dict[tuple[str, int], list[dict]] = {}
    record_ids: set[str] = set()
    stripped_p0 = 0
    for record in raw_records:
        if not isinstance(record, dict):
            raise RecoveryError(code)
        record_id = _text(record.get("record_id"), code, limit=MAX_ID_CHARS)
        revision = _uint(record.get("revision"), code)
        if revision < 1:
            raise RecoveryError(code)
        key = (record_id, revision)
        if key in revisions:
            raise RecoveryError(code)
        attachments = record.get("attachments", [])
        if not isinstance(attachments, list):
            raise RecoveryError(code)
        members: list[dict] = []
        for member in attachments:
            if not isinstance(member, dict):
                raise RecoveryError(code)
            stripped_p0 += _sanitize_member(member, code)
            members.append(member)
        if "attachments" in record:
            record["attachments"] = members
        revisions[key] = members
        record_ids.add(record_id)
        records.append((record, record_id, revision, members))
    records.sort(key=lambda item: (item[1], item[2]))
    value["records"] = [item[0] for item in records]

    active: dict[str, int] = {}
    for raw_id, raw_revision in raw_active.items():
        record_id = _text(raw_id, code, limit=MAX_ID_CHARS)
        revision = _uint(raw_revision, code)
        if revision < 1 or (record_id, revision) not in revisions:
            raise RecoveryError(code)
        active[record_id] = revision

    relations: dict[tuple[str, str], dict] = {}
    package_owner: dict[str, tuple[str, str]] = {}
    for _, record_id, revision, members in records:
        for member in members:
            relation = _member_relation(member)
            signature = (
                member["attachment_id"],
                member["role"],
                member["sha256"],
                member["bytes"],
                member["package"],
                member["source_name"],
            )
            key = (record_id, relation)
            existing = relations.get(key)
            if existing is not None:
                if existing["signature"] != signature:
                    raise RecoveryError(code)
                continue
            owner = package_owner.get(member["package"])
            if owner is not None and owner != key:
                raise RecoveryError(code)
            package_owner[member["package"]] = key
            relations[key] = {
                "record_id": record_id,
                "relation": relation,
                "revision": revision,
                "member": member,
                "signature": signature,
            }
    ordered_relations = tuple(relations[key] for key in sorted(relations))

    payloads: dict[str, dict] = {}
    for relation in ordered_relations:
        member = relation["member"]
        relative = _payload_relative(member)
        _relative_parts(relative, code)
        existing = payloads.get(relative)
        if existing is not None:
            if existing != {
                "bytes": member["bytes"],
                "sha256": member["sha256"],
                "package": member["package"],
                "source_name": member["source_name"],
            }:
                raise RecoveryError(code)
            continue
        payloads[relative] = {
            "bytes": member["bytes"],
            "sha256": member["sha256"],
            "package": member["package"],
            "source_name": member["source_name"],
        }

    evidence: list[dict] = []
    for index, candidate in enumerate(candidates):
        raw_id = candidate.get("record_id")
        if raw_id is None:
            # An ordinary unlinked Inbox input; it stays exactly as exported.
            continue
        reason = None
        target = None
        if (
            not isinstance(raw_id, str)
            or not 1 <= len(raw_id) <= MAX_ID_CHARS
            or _import._unpaired_surrogate(raw_id)
        ):
            reason = "invalid_reference"
        elif raw_id not in record_ids:
            reason = "missing_record"
        else:
            raw_revision = candidate.get("revision")
            if raw_revision is None:
                target = active.get(raw_id)
                if target is None:
                    reason = "missing_active_revision"
            elif type(raw_revision) is int and (raw_id, raw_revision) in revisions:
                target = raw_revision
            else:
                reason = "missing_revision"
            if reason is None:
                raw_relation = candidate.get(
                    "relation", candidate.get("attachment_id")
                )
                if raw_relation is not None:
                    available = {
                        _member_relation(member)
                        for member in revisions[(raw_id, target)]
                    }
                    if (
                        not isinstance(raw_relation, str)
                        or raw_relation not in available
                    ):
                        reason = "missing_relation"
        if reason is not None:
            evidence.append(
                {
                    "candidate_index": index,
                    "record_id": raw_id if isinstance(raw_id, str) else None,
                    "reason": reason,
                }
            )
            if len(evidence) > MAX_EVIDENCE:
                raise RecoveryError(code)

    counts = {
        "records": len(record_ids),
        "record_versions": len(records),
        "active_records": len(active),
        "candidates": len(candidates),
        "attachments": len(ordered_relations),
        "attachment_files": len(payloads),
        "categories": len(categories),
        "missing_references": len(evidence),
    }
    return _SnapshotData(
        value=value,
        relations=ordered_relations,
        payloads=payloads,
        counts=counts,
        evidence=evidence,
        stripped_p0=stripped_p0,
    )


# ---------------------------------------------------------------------------
# Manifest and checkpoint loading
# ---------------------------------------------------------------------------


def _normalize_manifest(
    manifest: dict, code: str
) -> tuple[dict, dict[str, dict]]:
    if set(manifest) != MANIFEST_KEYS:
        raise RecoveryError(code)
    if manifest.get("kind") != CHECKPOINT_KIND:
        raise RecoveryError(code)
    if _uint(manifest.get("schema_version"), code) != SCHEMA_VERSION:
        raise RecoveryError(code)
    workspace_id = _text(
        manifest.get("workspace_id"), code, limit=MAX_WORKSPACE_ID_CHARS
    )

    snapshot = manifest.get("snapshot")
    if not isinstance(snapshot, dict) or set(snapshot) != FILE_KEYS:
        raise RecoveryError(code)
    if snapshot.get("path") != SNAPSHOT_NAME:
        raise RecoveryError(code)
    snapshot_bytes = _uint(snapshot.get("bytes"), code)
    if snapshot_bytes > MAX_SNAPSHOT_BYTES:
        raise RecoveryError(code)
    snapshot_sha = _sha256(snapshot.get("sha256"), code)

    raw_files = manifest.get("files")
    if not isinstance(raw_files, list) or not 1 <= len(raw_files) <= MAX_FILES:
        raise RecoveryError(code)
    files: list[dict] = []
    seen: set[str] = set()
    for raw_file in raw_files:
        if not isinstance(raw_file, dict) or set(raw_file) != FILE_KEYS:
            raise RecoveryError(code)
        path = raw_file.get("path")
        _relative_parts(path, code)
        if path in seen:
            raise RecoveryError(code)
        seen.add(path)
        size = _uint(raw_file.get("bytes"), code)
        if size > _import.MAX_ATTACHMENT_BYTES:
            raise RecoveryError(code)
        digest = _sha256(raw_file.get("sha256"), code)
        files.append({"path": path, "bytes": size, "sha256": digest})
    if files != sorted(files, key=lambda item: item["path"]):
        raise RecoveryError(code)
    snapshot_entries = [item for item in files if item["path"] == SNAPSHOT_NAME]
    if len(snapshot_entries) != 1:
        raise RecoveryError(code)
    if snapshot_entries[0] != {
        "path": SNAPSHOT_NAME,
        "bytes": snapshot_bytes,
        "sha256": snapshot_sha,
    }:
        raise RecoveryError(code)

    counts = manifest.get("counts")
    if not isinstance(counts, dict) or set(counts) != COUNTS_KEYS:
        raise RecoveryError(code)
    for value in counts.values():
        _uint(value, code)

    sanitized = manifest.get("sanitized")
    if not isinstance(sanitized, dict) or set(sanitized) != {"p0_fields"}:
        raise RecoveryError(code)
    _uint(sanitized.get("p0_fields"), code)

    raw_evidence = manifest.get("candidate_evidence")
    if not isinstance(raw_evidence, list) or len(raw_evidence) > MAX_EVIDENCE:
        raise RecoveryError(code)
    evidence: list[dict] = []
    previous_index = -1
    for item in raw_evidence:
        if not isinstance(item, dict) or set(item) != {
            "candidate_index",
            "record_id",
            "reason",
        }:
            raise RecoveryError(code)
        index = _uint(item.get("candidate_index"), code)
        if index <= previous_index:
            raise RecoveryError(code)
        previous_index = index
        record_id = item.get("record_id")
        if record_id is not None:
            _text(record_id, code, limit=MAX_ID_CHARS)
        reason = item.get("reason")
        if not isinstance(reason, str) or reason not in _EVIDENCE_REASONS:
            raise RecoveryError(code)
        evidence.append(
            {
                "candidate_index": index,
                "record_id": record_id,
                "reason": reason,
            }
        )

    normalized = {
        "kind": CHECKPOINT_KIND,
        "schema_version": SCHEMA_VERSION,
        "workspace_id": workspace_id,
        "snapshot": {
            "path": SNAPSHOT_NAME,
            "bytes": snapshot_bytes,
            "sha256": snapshot_sha,
        },
        "files": files,
        "counts": {name: counts[name] for name in sorted(counts)},
        "sanitized": {"p0_fields": sanitized["p0_fields"]},
        "candidate_evidence": evidence,
    }
    return normalized, {item["path"]: item for item in files}


@dataclasses.dataclass(frozen=True)
class _LoadedCheckpoint:
    path: str
    sha256: str
    manifest: dict
    snapshot: dict
    relations: tuple[dict, ...]
    counts: dict
    evidence: list[dict]


@dataclasses.dataclass
class _CheckpointRetentionMeter:
    """Measure one checkpoint against a caller's remaining retention budget."""

    remaining_files: int
    remaining_bytes: int
    manifest_bytes: int = 0
    snapshot_bytes: int = 0
    attachment_files: int = 0
    attachment_bytes: int = 0

    def preflight(self, manifest_payload: bytes, files: dict[str, dict]) -> None:
        declared_files = 1 + len(files)
        declared_bytes = len(manifest_payload) + sum(
            entry["bytes"] for entry in files.values()
        )
        if (
            declared_files > self.remaining_files
            or declared_bytes > self.remaining_bytes
        ):
            raise RecoveryError("retention_limit")
        self.manifest_bytes = len(manifest_payload)
        self.attachment_files = len(files) - 1

    def remaining_payload_bytes(self) -> int:
        return (
            self.remaining_bytes
            - self.manifest_bytes
            - self.snapshot_bytes
            - self.attachment_bytes
        )


def _layout_names(root: str, files: dict[str, dict], code: str) -> None:
    module = _path_module()
    try:
        names = set(os.listdir(root))
    except OSError:
        raise RecoveryError(code) from None
    if names != {MANIFEST_NAME, SNAPSHOT_NAME, ATTACHMENTS_DIR}:
        raise RecoveryError(code)

    attachments_path = module.join(root, ATTACHMENTS_DIR)
    try:
        _files._directory_stat(attachments_path)
        raw_directories = set(os.listdir(attachments_path))
    except (_files.PathUsageError, OSError, ValueError):
        raise RecoveryError(code) from None

    expected_directories: dict[str, set[str]] = {}
    for relative in files:
        if relative == SNAPSHOT_NAME:
            continue
        parts = _relative_parts(relative, code)
        expected_directories.setdefault(parts[1], set()).add(parts[2])
    if raw_directories != set(expected_directories):
        raise RecoveryError(code)

    for directory, expected_names in expected_directories.items():
        directory_path = module.join(attachments_path, directory)
        try:
            _files._directory_stat(directory_path)
            names = set(os.listdir(directory_path))
        except (_files.PathUsageError, OSError, ValueError):
            raise RecoveryError(code) from None
        if names != expected_names:
            raise RecoveryError(code)
        for name in names:
            try:
                _import._plain(module.join(directory_path, name), code)
            except _import.ImportFailure:
                raise RecoveryError(code) from None


def _read_retention_snapshot(
    path: str, meter: _CheckpointRetentionMeter
) -> bytes:
    """Read a snapshot without allowing it to exceed the remaining byte budget."""

    available = meter.remaining_payload_bytes()
    try:
        before = _import._plain(path, "checkpoint_invalid")
    except _import.ImportFailure:
        raise RecoveryError("checkpoint_invalid") from None
    if before.st_size > available:
        raise RecoveryError("retention_limit")

    try:
        payload = _import._read_bytes(
            path, min(MAX_SNAPSHOT_BYTES, available), "checkpoint_invalid"
        )
    except _import.ImportFailure:
        try:
            current = _import._plain(path, "checkpoint_invalid")
        except _import.ImportFailure:
            raise RecoveryError("checkpoint_invalid") from None
        if current.st_size > available:
            raise RecoveryError("retention_limit") from None
        raise RecoveryError("checkpoint_invalid") from None

    try:
        after = os.lstat(path)
        _files._plain_file_stat(after)
    except (OSError, ValueError, _files.InputUnreadable):
        raise RecoveryError("checkpoint_invalid") from None
    if not os.path.samestat(before, after) or _import._file_signature(
        before
    ) != _import._file_signature(after):
        raise RecoveryError("checkpoint_invalid")
    if len(payload) > available:
        raise RecoveryError("retention_limit")
    return payload


def _load_checkpoint(
    checkpoint: object,
    checkpoint_sha256: str,
    *,
    _retention: _CheckpointRetentionMeter | None = None,
) -> _LoadedCheckpoint:
    path, _ = _existing_directory(checkpoint, "checkpoint_invalid")
    approved = _sha256(checkpoint_sha256, "usage_error")

    manifest_path = _path_module().join(path, MANIFEST_NAME)
    if not os.path.lexists(manifest_path):
        raise RecoveryError("checkpoint_invalid")
    try:
        manifest_bytes = _import._read_bytes(
            manifest_path, MAX_MANIFEST_BYTES, "checkpoint_invalid"
        )
    except _import.ImportFailure:
        raise RecoveryError("checkpoint_invalid") from None
    if _digest(manifest_bytes) != approved:
        raise RecoveryError("checkpoint_changed")
    manifest_value = _decode_json(
        manifest_bytes, "checkpoint_invalid", MAX_MANIFEST_BYTES
    )
    if _canonical(manifest_value) != manifest_bytes:
        raise RecoveryError("checkpoint_invalid")
    manifest, files = _normalize_manifest(manifest_value, "checkpoint_invalid")
    if _retention is not None:
        _retention.preflight(manifest_bytes, files)

    _layout_names(path, files, "checkpoint_invalid")

    snapshot_bytes: bytes | None = None
    measured_payloads: dict[str, dict] = {}
    retention_payload_invalid = False
    for relative, entry in files.items():
        full_path = _join_relative(path, relative, "checkpoint_invalid")
        if relative == SNAPSHOT_NAME:
            if _retention is None:
                try:
                    payload = _import._read_bytes(
                        full_path, MAX_SNAPSHOT_BYTES, "checkpoint_invalid"
                    )
                except _import.ImportFailure:
                    raise RecoveryError("checkpoint_invalid") from None
            else:
                payload = _read_retention_snapshot(full_path, _retention)
            if (
                len(payload) != entry["bytes"]
                or _digest(payload) != entry["sha256"]
            ):
                if _retention is None:
                    raise RecoveryError("checkpoint_invalid")
                retention_payload_invalid = True
            snapshot_bytes = payload
            if _retention is not None:
                _retention.snapshot_bytes = len(payload)
            continue
        retention_identity = None
        if _retention is not None:
            try:
                before = _import._plain(full_path, "checkpoint_invalid")
            except _import.ImportFailure:
                raise RecoveryError("checkpoint_invalid") from None
            if before.st_size > _retention.remaining_payload_bytes():
                raise RecoveryError("retention_limit")
            retention_identity = _import._file_identity(before)
        try:
            measured = _import._walk(
                full_path,
                code="checkpoint_invalid",
                identity=retention_identity,
                check_parent=False,
            )
        except _import.ImportFailure:
            raise RecoveryError("checkpoint_invalid") from None
        if (
            _retention is not None
            and measured["bytes"] > _retention.remaining_payload_bytes()
        ):
            raise RecoveryError("retention_limit")
        if (
            measured["bytes"] != entry["bytes"]
            or measured["sha256"] != entry["sha256"]
        ):
            if _retention is None:
                raise RecoveryError("checkpoint_invalid")
            retention_payload_invalid = True
        measured_payloads[relative] = measured
        if _retention is not None:
            _retention.attachment_bytes += measured["bytes"]
    if retention_payload_invalid:
        raise RecoveryError("checkpoint_invalid")
    if snapshot_bytes is None:
        raise RecoveryError("checkpoint_invalid")

    snapshot_value = _decode_json(
        snapshot_bytes, "checkpoint_invalid", MAX_SNAPSHOT_BYTES
    )
    if _canonical(snapshot_value) != snapshot_bytes:
        raise RecoveryError("checkpoint_invalid")
    snapshot = _normalize_snapshot(snapshot_value, "checkpoint_invalid")
    if _canonical(snapshot.value) != snapshot_bytes:
        raise RecoveryError("checkpoint_invalid")
    if snapshot.value["workspace_id"] != manifest["workspace_id"]:
        raise RecoveryError("checkpoint_invalid")
    if snapshot.counts != manifest["counts"]:
        raise RecoveryError("checkpoint_invalid")
    if snapshot.evidence != manifest["candidate_evidence"]:
        raise RecoveryError("checkpoint_invalid")

    referenced: set[str] = set()
    for relation in snapshot.relations:
        relative = _payload_relative(relation["member"])
        if relative not in measured_payloads:
            raise RecoveryError("checkpoint_invalid")
        if files[relative]["bytes"] != relation["member"]["bytes"]:
            raise RecoveryError("checkpoint_invalid")
        if files[relative]["sha256"] != relation["member"]["sha256"]:
            raise RecoveryError("checkpoint_invalid")
        referenced.add(relative)
    if referenced != set(measured_payloads):
        raise RecoveryError("checkpoint_invalid")

    return _LoadedCheckpoint(
        path=path,
        sha256=approved,
        manifest=manifest,
        snapshot=snapshot.value,
        relations=snapshot.relations,
        counts=snapshot.counts,
        evidence=snapshot.evidence,
    )


def _load_checkpoint_for_retention(
    checkpoint: object,
    checkpoint_sha256: str,
    *,
    remaining_files: int,
    remaining_bytes: int,
) -> tuple[_LoadedCheckpoint, dict[str, int]]:
    """Load through the shared read-only chain and return same-pass byte counts."""

    if (
        type(remaining_files) is not int
        or remaining_files < 0
        or type(remaining_bytes) is not int
        or remaining_bytes < 0
    ):
        raise RecoveryError("usage_error")
    meter = _CheckpointRetentionMeter(remaining_files, remaining_bytes)
    loaded = _load_checkpoint(
        checkpoint, checkpoint_sha256, _retention=meter
    )
    return loaded, {
        "manifest_bytes": meter.manifest_bytes,
        "snapshot_bytes": meter.snapshot_bytes,
        "attachment_files": meter.attachment_files,
        "attachment_bytes": meter.attachment_bytes,
        "logical_bytes": (
            meter.manifest_bytes
            + meter.snapshot_bytes
            + meter.attachment_bytes
        ),
        "file_count": 1 + len(loaded.manifest["files"]),
    }


# ---------------------------------------------------------------------------
# Checkpoint verification
# ---------------------------------------------------------------------------


def verify_checkpoint(
    checkpoint: object, checkpoint_sha256: str
) -> dict:
    """Verify one existing checkpoint without opening a gateway.

    Verification is the same read-only ``_load_checkpoint`` path used by
    ``plan_restore`` and ``restore``: the expected manifest digest, the v1
    manifest and snapshot shapes, the exact directory layout, every payload
    byte count and SHA-256, the workspace identity, the derived counts and
    evidence, and the logical record/relation/payload mapping are all
    rechecked. Nothing is reserved, created, written or restored, and the
    source library is never opened.

    The receipt deliberately contains no checkpoint path, so verifying a
    copied checkpoint with the same bytes returns the same document.
    """

    loaded = _load_checkpoint(checkpoint, checkpoint_sha256)
    return {
        "status": "verified",
        "workspace_id": loaded.manifest["workspace_id"],
        "checkpoint_schema_version": loaded.manifest["schema_version"],
        "checkpoint_sha256": loaded.sha256,
        "counts": dict(loaded.counts),
    }


# ---------------------------------------------------------------------------
# Gateway seam
# ---------------------------------------------------------------------------


def _gateway_module():
    try:
        return importlib.import_module("rla._intake_gateway")
    except ModuleNotFoundError as exc:
        if exc.name != "rla._intake_gateway":
            raise
        raise RecoveryError("gateway_unavailable") from None


def _open_gateway(root: str):
    """Open the frozen ``IntakeGateway(Path(root))`` entry point."""

    module = _gateway_module()
    factory = getattr(module, "IntakeGateway", None)
    if not callable(factory):
        raise RecoveryError("gateway_unavailable")
    try:
        return factory(Path(root))
    except Exception as exc:  # noqa: BLE001 - untrusted gateway boundary
        raise RecoveryError(
            "gateway_unavailable", evidence=_gateway_evidence(exc)
        ) from None


def _check_gateway_compatibility(worker: object) -> None:
    """Reject an incompatible target before snapshot or package work begins."""

    checker = getattr(worker, "check_compatibility", None)
    if not callable(checker):
        raise RecoveryError("gateway_unavailable")
    try:
        result = checker()
    except Exception as exc:  # noqa: BLE001 - fixed gateway boundary
        code = getattr(exc, "code", None)
        if (
            isinstance(code, str)
            and code.isascii()
            and code
            and code[0].islower()
            and all(
                character.islower() or character.isdigit() or character == "_"
                for character in code
            )
        ):
            if code == "state_invalid":
                code = "state_mismatch"
            raise RecoveryError(code, partial=False) from None
        raise RecoveryError("gateway_unavailable", partial=False) from None
    if not isinstance(result, dict) or result.get("status") != "compatible":
        raise RecoveryError("state_mismatch", partial=False)


def _initialize_paused_workspace(root: str, snapshot: dict) -> None:
    """Reserve the new root through the frozen paused initialization."""

    module = _gateway_module()
    initializer = getattr(module, "init_workspace", None)
    if not callable(initializer):
        raise RecoveryError("gateway_unavailable")
    try:
        initializer(
            Path(root),
            snapshot["categories"],
            snapshot["catalog_source"],
            paused=True,
        )
    except TypeError as exc:
        raise RecoveryError(
            "gateway_unavailable", evidence=_gateway_evidence(exc)
        ) from None
    except Exception as exc:  # noqa: BLE001 - untrusted module boundary
        raise RecoveryError(
            "output_error", evidence=_gateway_evidence(exc)
        ) from None


# ---------------------------------------------------------------------------
# Checkpoint
# ---------------------------------------------------------------------------


def _gateway_attachment(
    gateway: object,
    relation: dict,
    *,
    source_root: str,
) -> str:
    member = relation["member"]
    try:
        raw = gateway.attachment_source(  # type: ignore[attr-defined]
            relation["record_id"], relation["relation"]
        )
    except Exception as exc:  # noqa: BLE001 - untrusted gateway boundary
        raise RecoveryError(
            "attachment_failed", evidence=_gateway_evidence(exc)
        ) from None
    if not isinstance(raw, (str, Path)):
        raise RecoveryError("attachment_invalid")
    source = _path_text(raw, "attachment_invalid")
    if _path_module().basename(source) != member["source_name"]:
        raise RecoveryError("attachment_invalid")
    if not _is_within(source, source_root):
        raise RecoveryError("attachment_invalid")
    try:
        measured = _import._walk(
            source, code="attachment_invalid", check_parent=True
        )
    except _import.ImportFailure:
        raise RecoveryError("attachment_invalid") from None
    if (
        measured["bytes"] != member["bytes"]
        or measured["sha256"] != member["sha256"]
    ):
        raise RecoveryError("attachment_invalid")
    return source


def checkpoint(root: Path, output: Path) -> dict:
    """Write one complete portable checkpoint and return its manifest digest.

    The source workspace is read only through ``export_snapshot`` and
    ``attachment_source``. The output must not exist, must be outside the
    source library, and must not sit below a P1 vault or P2 workspace marker.
    A failure after reservation leaves the partial output in place.
    """

    source_path, _ = _existing_directory(root, "usage_error")
    output_path = _admit_new_location(
        output, forbidden=(source_path,), code="output_error"
    )
    worker = _open_gateway(source_path)
    _check_gateway_compatibility(worker)
    try:
        raw = worker.export_snapshot()  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - untrusted gateway boundary
        raise RecoveryError(
            "snapshot_failed", evidence=_gateway_evidence(exc)
        ) from None
    snapshot = _normalize_snapshot(raw, "snapshot_invalid")

    _mkdir(output_path, partial=False)
    try:
        module = _path_module()
        copied: dict[str, dict] = {}
        attachments_path = module.join(output_path, ATTACHMENTS_DIR)
        _mkdir(attachments_path, partial=True)
        for relation in snapshot.relations:
            member = relation["member"]
            relative = _payload_relative(member)
            if relative in copied:
                continue
            parts = _relative_parts(relative, "attachment_invalid")
            directory = module.join(attachments_path, parts[1])
            if not os.path.lexists(directory):
                _mkdir(directory, partial=True)
            destination = module.join(directory, parts[2])
            source = _gateway_attachment(
                worker, relation, source_root=source_path
            )
            expected = {
                "bytes": member["bytes"],
                "sha256": member["sha256"],
            }
            try:
                _import._copy_new(
                    source,
                    destination,
                    expected=expected,
                    code="attachment_invalid",
                    drift="attachment_invalid",
                    partial=True,
                    check_parent=True,
                )
            except _import.ImportFailure as exc:
                raise RecoveryError(exc.code, partial=True) from None
            copied[relative] = expected

        snapshot_bytes = _canonical(snapshot.value)
        if len(snapshot_bytes) > MAX_SNAPSHOT_BYTES:
            raise RecoveryError("output_error", partial=True)
        snapshot_path = module.join(output_path, SNAPSHOT_NAME)
        _write_new_file(snapshot_path, snapshot_bytes, partial=True)

        for relative, expected in copied.items():
            try:
                measured = _import._walk(
                    _join_relative(output_path, relative, "output_error"),
                    code="output_error",
                    check_parent=False,
                )
            except _import.ImportFailure:
                raise RecoveryError("output_error", partial=True) from None
            if (
                measured["bytes"] != expected["bytes"]
                or measured["sha256"] != expected["sha256"]
            ):
                raise RecoveryError("output_error", partial=True)

        files = [
            {
                "path": SNAPSHOT_NAME,
                "bytes": len(snapshot_bytes),
                "sha256": _digest(snapshot_bytes),
            }
        ]
        for relative in sorted(copied):
            files.append(
                {
                    "path": relative,
                    "bytes": copied[relative]["bytes"],
                    "sha256": copied[relative]["sha256"],
                }
            )
        files.sort(key=lambda item: item["path"])
        manifest = {
            "kind": CHECKPOINT_KIND,
            "schema_version": SCHEMA_VERSION,
            "workspace_id": snapshot.value["workspace_id"],
            "snapshot": {
                "path": SNAPSHOT_NAME,
                "bytes": len(snapshot_bytes),
                "sha256": _digest(snapshot_bytes),
            },
            "files": files,
            "counts": snapshot.counts,
            "sanitized": {"p0_fields": snapshot.stripped_p0},
            "candidate_evidence": snapshot.evidence,
        }
        manifest_bytes = _canonical(manifest)
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise RecoveryError("output_error", partial=True)
        _write_new_file(
            module.join(output_path, MANIFEST_NAME),
            manifest_bytes,
            partial=True,
        )
        loaded = _load_checkpoint(output_path, _digest(manifest_bytes))
        if loaded.counts != snapshot.counts:
            raise RecoveryError("output_error", partial=True)
    except RecoveryError as exc:
        raise RecoveryError(
            exc.code, partial=True, evidence=exc.evidence
        ) from None
    except _import.ImportFailure as exc:
        raise RecoveryError(exc.code, partial=True) from None

    return {
        "status": "complete",
        "checkpoint_sha256": _digest(manifest_bytes),
        "counts": snapshot.counts,
        "sanitized": {"p0_fields": snapshot.stripped_p0},
    }


# ---------------------------------------------------------------------------
# Restore plan
# ---------------------------------------------------------------------------


def _normalize_frozen_envelope(
    raw: object,
    *,
    record_id: str,
    revision: int,
    member: dict,
    source_path: str,
    root_path: str,
) -> dict:
    """Validate one gateway-frozen P0 envelope against the portable member."""

    code = "freeze_failed"
    if not isinstance(raw, dict) or set(raw) != P0_ENVELOPE_KEYS:
        raise RecoveryError(code)
    if raw.get("kind") != _import.PLAN_KIND:
        raise RecoveryError(code)
    plan_sha256 = _sha256(raw.get("plan_sha256"), code)
    plan = raw.get("plan")
    if not isinstance(plan, dict):
        raise RecoveryError(code)
    try:
        if _digest(_canonical(plan)) != plan_sha256:
            raise RecoveryError(code)
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise RecoveryError(code) from None

    if plan.get("kind") != _import.PLAN_KIND:
        raise RecoveryError(code)
    if _uint(plan.get("schema_version"), code) != _import.SCHEMA_VERSION:
        raise RecoveryError(code)
    item = plan.get("item")
    attachment = plan.get("attachment")
    if not isinstance(item, dict) or not isinstance(attachment, dict):
        raise RecoveryError(code)
    if item.get("key") != record_id or item.get("version") != revision:
        raise RecoveryError(code)
    if (
        attachment.get("key") != member["attachment_id"]
        or attachment.get("parent_key") != record_id
    ):
        raise RecoveryError(code)
    source = plan.get("source")
    if not isinstance(source, dict):
        raise RecoveryError(code)
    if _path_text(source.get("path"), code) != source_path:
        raise RecoveryError(code)
    if source.get("name") != member["source_name"]:
        raise RecoveryError(code)
    if _uint(source.get("bytes"), code) != member["bytes"]:
        raise RecoveryError(code)
    if _sha256(source.get("sha256"), code) != member["sha256"]:
        raise RecoveryError(code)
    if plan.get("role") != member["role"]:
        raise RecoveryError(code)
    output_root = plan.get("output_root")
    package = plan.get("package")
    if not isinstance(output_root, dict) or not isinstance(package, dict):
        raise RecoveryError(code)
    output_root_path = _path_text(output_root.get("path"), code)
    if not _is_within(output_root_path, root_path):
        raise RecoveryError(code)
    if package.get("name") != member["package"]:
        raise RecoveryError(code)
    if _path_text(package.get("path"), code) != _path_module().join(
        output_root_path, member["package"]
    ):
        raise RecoveryError(code)
    return raw


def _freeze_one(
    worker: object, relation: dict, checkpoint_path: str, root_path: str
) -> dict:
    member = relation["member"]
    source_path = _join_relative(
        checkpoint_path, _payload_relative(member), "checkpoint_invalid"
    )
    try:
        raw = worker.freeze_restore_attachment(  # type: ignore[attr-defined]
            relation["record_id"],
            relation["revision"],
            _gateway_member(member),
            Path(source_path),
        )
    except Exception as exc:  # noqa: BLE001 - untrusted gateway boundary
        raise RecoveryError(
            "freeze_failed", evidence=_gateway_evidence(exc)
        ) from None
    return _normalize_frozen_envelope(
        raw,
        record_id=relation["record_id"],
        revision=relation["revision"],
        member=member,
        source_path=source_path,
        root_path=root_path,
    )


def _freeze_packages(
    worker: object, loaded: _LoadedCheckpoint, root_path: str
) -> list[dict]:
    return [
        _freeze_one(worker, relation, loaded.path, root_path)
        for relation in loaded.relations
    ]


def _review_entry(
    relation: dict, envelope: dict, source_path: str
) -> dict:
    member = relation["member"]
    plan = envelope["plan"]
    return {
        "record_id": relation["record_id"],
        "revision": relation["revision"],
        "relation": relation["relation"],
        "role": member["role"],
        "source_name": member["source_name"],
        "bytes": member["bytes"],
        "sha256": member["sha256"],
        "package": member["package"],
        "output_root": plan["output_root"]["path"],
        "target": plan["package"]["path"],
        "source": source_path,
        "plan_sha256": envelope["plan_sha256"],
    }


def _package_entry(review: dict) -> dict:
    return {
        "record_id": review["record_id"],
        "revision": review["revision"],
        "relation": review["relation"],
        "source": review["source"],
        "plan_sha256": review["plan_sha256"],
    }


def plan_restore(
    checkpoint: Path, checkpoint_sha256: str, root: Path
) -> dict:
    """Reserve a new paused workspace and freeze one exact restore plan.

    The returned ``plan_sha256`` is the approval value for :func:`restore`.
    Nothing active is created: the new root only receives the paused
    workspace initialization and ``state/restore-plan.json``. The returned
    ``plan`` body, ``review`` entries and ``plan_path`` are the exact review
    material for the caller.
    """

    loaded = _load_checkpoint(checkpoint, checkpoint_sha256)
    root_path = _admit_new_location(
        root, forbidden=(loaded.path,), code="output_error"
    )

    try:
        _initialize_paused_workspace(root_path, loaded.snapshot)
    except RecoveryError as exc:
        raise RecoveryError(
            exc.code,
            partial=os.path.lexists(root_path),
            evidence=exc.evidence,
        ) from None
    try:
        root_info = _import._verify_directory(root_path, "output_error")
    except _import.ImportFailure:
        raise RecoveryError(
            "output_error", partial=os.path.lexists(root_path)
        ) from None

    try:
        worker = _open_gateway(root_path)
        state_path = _path_module().join(root_path, STATE_DIR)
        if os.path.lexists(state_path):
            try:
                _files._directory_stat(state_path)
            except (_files.PathUsageError, OSError, ValueError):
                raise RecoveryError("output_error", partial=True) from None
        else:
            _mkdir(state_path, partial=True)

        frozen = _freeze_packages(worker, loaded, root_path)
        review = [
            _review_entry(
                relation,
                envelope,
                _join_relative(
                    loaded.path,
                    _payload_relative(relation["member"]),
                    "checkpoint_invalid",
                ),
            )
            for relation, envelope in zip(loaded.relations, frozen)
        ]
        packages = [_package_entry(item) for item in review]
        body = {
            "schema_version": SCHEMA_VERSION,
            "checkpoint": {"path": loaded.path, "sha256": loaded.sha256},
            "snapshot": dict(loaded.manifest["snapshot"]),
            "workspace_id": loaded.manifest["workspace_id"],
            "root": {
                "path": root_path,
                "identity": _import._directory_identity(root_info),
            },
            "packages": packages,
            "review": review,
            "counts": dict(loaded.counts),
            "status": "paused",
        }
        plan_sha256 = _digest(_canonical(body))
        envelope = {
            "kind": RESTORE_PLAN_KIND,
            "plan_sha256": plan_sha256,
            "plan": body,
        }
        plan_bytes = _canonical(envelope)
        if len(plan_bytes) > MAX_PLAN_BYTES:
            raise RecoveryError("output_error", partial=True)
        plan_path = _path_module().join(state_path, RESTORE_PLAN_NAME)
        _write_new_file(plan_path, plan_bytes, partial=True)
        try:
            readback = _import._read_bytes(
                plan_path, MAX_PLAN_BYTES, "output_error"
            )
        except _import.ImportFailure:
            raise RecoveryError("output_error", partial=True) from None
        if readback != plan_bytes:
            raise RecoveryError("output_error", partial=True)
    except RecoveryError as exc:
        raise RecoveryError(
            exc.code, partial=True, evidence=exc.evidence
        ) from None
    except _import.ImportFailure as exc:
        raise RecoveryError(exc.code, partial=True) from None

    return {
        "status": "planned",
        "checkpoint_sha256": loaded.sha256,
        "plan_sha256": plan_sha256,
        "plan_path": plan_path,
        "root": root_path,
        "packages": len(packages),
        "counts": dict(loaded.counts),
        "candidate_evidence": list(loaded.evidence),
        "review": review,
        "plan": body,
        "paused": True,
    }


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------


def _normalize_review_item(raw: object, code: str) -> dict:
    if not isinstance(raw, dict) or set(raw) != REVIEW_KEYS:
        raise RecoveryError(code)
    record_id = _text(raw.get("record_id"), code, limit=MAX_ID_CHARS)
    revision = _uint(raw.get("revision"), code)
    if revision < 1:
        raise RecoveryError(code)
    relation = _text(raw.get("relation"), code, limit=MAX_RELATION_CHARS)
    role = _text(raw.get("role"), code, limit=MAX_ROLE_CHARS)
    if role not in _import.ROLES:
        raise RecoveryError(code)
    source_name = _child_name(
        raw.get("source_name"), code, limit=MAX_SOURCE_NAME_CHARS
    )
    size = _uint(raw.get("bytes"), code)
    if size > _import.MAX_ATTACHMENT_BYTES:
        raise RecoveryError(code)
    digest = _sha256(raw.get("sha256"), code)
    package = _child_name(
        raw.get("package"), code, limit=MAX_PACKAGE_NAME_CHARS
    )
    output_root = _path_text(raw.get("output_root"), code)
    target = _path_text(raw.get("target"), code)
    source = _path_text(raw.get("source"), code)
    plan_sha256 = _sha256(raw.get("plan_sha256"), code)
    if target != _path_module().join(output_root, package):
        raise RecoveryError(code)
    return {
        "record_id": record_id,
        "revision": revision,
        "relation": relation,
        "role": role,
        "source_name": source_name,
        "bytes": size,
        "sha256": digest,
        "package": package,
        "output_root": output_root,
        "target": target,
        "source": source,
        "plan_sha256": plan_sha256,
    }


def _normalize_plan_body(
    body: object, root_path: str, root_info: os.stat_result
) -> dict:
    code = "plan_invalid"
    if not isinstance(body, dict) or set(body) != PLAN_BODY_KEYS:
        raise RecoveryError(code)
    if _uint(body.get("schema_version"), code) != SCHEMA_VERSION:
        raise RecoveryError(code)
    checkpoint = body.get("checkpoint")
    if not isinstance(checkpoint, dict) or set(checkpoint) != {"path", "sha256"}:
        raise RecoveryError(code)
    checkpoint_path = _path_text(checkpoint.get("path"), code)
    checkpoint_sha = _sha256(checkpoint.get("sha256"), code)
    snapshot = body.get("snapshot")
    if not isinstance(snapshot, dict) or set(snapshot) != FILE_KEYS:
        raise RecoveryError(code)
    if snapshot.get("path") != SNAPSHOT_NAME:
        raise RecoveryError(code)
    snapshot_bytes = _uint(snapshot.get("bytes"), code)
    if snapshot_bytes > MAX_SNAPSHOT_BYTES:
        raise RecoveryError(code)
    snapshot_sha = _sha256(snapshot.get("sha256"), code)
    workspace_id = _text(
        body.get("workspace_id"), code, limit=MAX_WORKSPACE_ID_CHARS
    )
    root = body.get("root")
    if not isinstance(root, dict) or set(root) != {"path", "identity"}:
        raise RecoveryError(code)
    planned_root_path = _path_text(root.get("path"), code)
    identity = root.get("identity")
    if not isinstance(identity, dict) or set(identity) != {"dev", "ino"}:
        raise RecoveryError(code)
    planned_identity = {
        "dev": _uint(identity.get("dev"), code),
        "ino": _uint(identity.get("ino"), code),
    }
    raw_packages = body.get("packages")
    if not isinstance(raw_packages, list) or len(raw_packages) > MAX_FILES:
        raise RecoveryError(code)
    packages: list[dict] = []
    for raw_package in raw_packages:
        if not isinstance(raw_package, dict) or set(raw_package) != PACKAGE_KEYS:
            raise RecoveryError(code)
        record_id = _text(
            raw_package.get("record_id"), code, limit=MAX_ID_CHARS
        )
        revision = _uint(raw_package.get("revision"), code)
        if revision < 1:
            raise RecoveryError(code)
        relation = _text(
            raw_package.get("relation"), code, limit=MAX_RELATION_CHARS
        )
        source = _path_text(raw_package.get("source"), code)
        plan_sha256 = _sha256(raw_package.get("plan_sha256"), code)
        packages.append(
            {
                "record_id": record_id,
                "revision": revision,
                "relation": relation,
                "source": source,
                "plan_sha256": plan_sha256,
            }
        )
    raw_review = body.get("review")
    if not isinstance(raw_review, list) or len(raw_review) != len(packages):
        raise RecoveryError(code)
    review = [_normalize_review_item(item, code) for item in raw_review]
    for entry, item in zip(packages, review):
        if _package_entry(item) != entry:
            raise RecoveryError(code)
        if not _is_within(item["target"], root_path):
            raise RecoveryError(code)
        if not _is_within(item["output_root"], root_path):
            raise RecoveryError(code)
    counts = body.get("counts")
    if not isinstance(counts, dict) or set(counts) != COUNTS_KEYS:
        raise RecoveryError(code)
    normalized_counts = {}
    for name in sorted(counts):
        normalized_counts[name] = _uint(counts[name], code)
    if body.get("status") != "paused":
        raise RecoveryError(code)

    if planned_root_path != root_path:
        raise RecoveryError("plan_changed")
    if planned_identity != _import._directory_identity(root_info):
        raise RecoveryError("plan_changed")
    return {
        "schema_version": SCHEMA_VERSION,
        "checkpoint": {"path": checkpoint_path, "sha256": checkpoint_sha},
        "snapshot": {
            "path": SNAPSHOT_NAME,
            "bytes": snapshot_bytes,
            "sha256": snapshot_sha,
        },
        "workspace_id": workspace_id,
        "root": {"path": planned_root_path, "identity": planned_identity},
        "packages": packages,
        "review": review,
        "counts": normalized_counts,
        "status": "paused",
    }


def _read_restore_plan(
    root_path: str, root_info: os.stat_result, approved: str
) -> dict:
    module = _path_module()
    state_path = module.join(root_path, STATE_DIR)
    if not os.path.lexists(state_path):
        raise RecoveryError("plan_missing")
    try:
        _files._directory_stat(state_path)
    except (_files.PathUsageError, OSError, ValueError):
        raise RecoveryError("plan_invalid") from None
    plan_path = module.join(state_path, RESTORE_PLAN_NAME)
    if not os.path.lexists(plan_path):
        raise RecoveryError("plan_missing")
    try:
        payload = _import._read_bytes(plan_path, MAX_PLAN_BYTES, "plan_invalid")
    except _import.ImportFailure:
        raise RecoveryError("plan_invalid") from None
    envelope = _decode_json(payload, "plan_invalid", MAX_PLAN_BYTES)
    if _canonical(envelope) != payload:
        raise RecoveryError("plan_invalid")
    if set(envelope) != PLAN_ENVELOPE_KEYS:
        raise RecoveryError("plan_invalid")
    if envelope.get("kind") != RESTORE_PLAN_KIND:
        raise RecoveryError("plan_invalid")
    body = envelope.get("plan")
    if not isinstance(body, dict):
        raise RecoveryError("plan_invalid")
    if _digest(_canonical(body)) != envelope.get("plan_sha256"):
        raise RecoveryError("plan_invalid")
    if envelope.get("plan_sha256") != approved:
        raise RecoveryError("plan_changed")
    return _normalize_plan_body(body, root_path, root_info)


def _check_plan_against_checkpoint(
    plan: dict, loaded: _LoadedCheckpoint
) -> None:
    if plan["checkpoint"]["sha256"] != loaded.sha256:
        raise RecoveryError("plan_changed")
    if _path_text(plan["checkpoint"]["path"], "plan_changed") != loaded.path:
        raise RecoveryError("plan_changed")
    if plan["workspace_id"] != loaded.manifest["workspace_id"]:
        raise RecoveryError("plan_changed")
    if plan["snapshot"] != loaded.manifest["snapshot"]:
        raise RecoveryError("plan_changed")
    if plan["counts"] != loaded.counts:
        raise RecoveryError("plan_changed")
    if len(plan["review"]) != len(loaded.relations):
        raise RecoveryError("plan_changed")
    for relation, item, entry in zip(
        loaded.relations, plan["review"], plan["packages"]
    ):
        member = relation["member"]
        if (
            item["record_id"] != relation["record_id"]
            or item["revision"] != relation["revision"]
            or item["relation"] != relation["relation"]
            or item["role"] != member["role"]
            or item["source_name"] != member["source_name"]
            or item["bytes"] != member["bytes"]
            or item["sha256"] != member["sha256"]
            or item["package"] != member["package"]
            or item["source"]
            != _join_relative(
                loaded.path,
                _payload_relative(member),
                "checkpoint_invalid",
            )
            or item["plan_sha256"] != entry["plan_sha256"]
        ):
            raise RecoveryError("plan_changed")


def _existing_target_state(review: dict, expected_sha: str) -> str:
    """Classify one planned P0 target as absent, verified, or unclear."""

    target = review["target"]
    if not os.path.lexists(target):
        return "absent"
    try:
        audit = _import._audit_package(
            review["output_root"], review["package"]
        )
    except (_import.ImportFailure, OSError, ValueError):
        return "unclear"
    if (
        audit.status != "complete"
        or audit.plan_sha256 != expected_sha
        or audit.plan is None
    ):
        return "unclear"
    plan = audit.plan
    if (
        plan.get("role") != review["role"]
        or plan.get("source", {}).get("path") != review["source"]
        or plan.get("source", {}).get("name") != review["source_name"]
        or plan.get("source", {}).get("bytes") != review["bytes"]
        or plan.get("source", {}).get("sha256") != review["sha256"]
        or plan.get("package", {}).get("name") != review["package"]
        or plan.get("package", {}).get("path") != target
        or plan.get("output_root", {}).get("path") != review["output_root"]
    ):
        return "unclear"
    return "verified"


def _freeze_absent_package(
    worker: object,
    loaded: _LoadedCheckpoint,
    index: int,
    review: dict,
    expected_sha: str,
    root_path: str,
) -> None:
    envelope = _freeze_one(
        worker, loaded.relations[index], loaded.path, root_path
    )
    plan = envelope["plan"]
    if (
        envelope["plan_sha256"] != expected_sha
        or plan["output_root"]["path"] != review["output_root"]
        or plan["package"]["name"] != review["package"]
        or plan["package"]["path"] != review["target"]
        or plan["role"] != review["role"]
    ):
        raise RecoveryError("plan_changed")


def _verify_restored_export(raw: object, expected_snapshot: dict) -> None:
    value = _json_copy(raw, "verify_failed")
    if set(value) != SNAPSHOT_KEYS:
        raise RecoveryError("verify_failed", partial=True)
    if not isinstance(value["workspace_id"], str):
        raise RecoveryError("verify_failed", partial=True)
    for field in (
        "categories",
        "catalog_source",
        "candidates",
        "records",
        "active_revisions",
    ):
        if value[field] != expected_snapshot[field]:
            raise RecoveryError(
                "verify_failed", partial=True, evidence={"field": field}
            )


def _verify_restored_packages(
    pairs: list[tuple[dict, dict]],
) -> None:
    for relation, review in pairs:
        try:
            result = _import.verify(
                review["output_root"], review["package"]
            )
        except (_import.ImportFailure, OSError, ValueError):
            raise RecoveryError("verify_failed", partial=True) from None
        if (
            result.get("status") != "complete"
            or result.get("plan_sha256") != review["plan_sha256"]
        ):
            raise RecoveryError(
                "verify_failed",
                partial=True,
                evidence={"package": review["package"]},
            )
        member = relation["member"]
        attachment = next(
            (
                item
                for item in result.get("files", [])
                if item.get("kind") == _import.ATTACHMENT_DIR
            ),
            None,
        )
        if (
            attachment is None
            or attachment.get("ok") is not True
            or attachment.get("actual_sha256") != member["sha256"]
            or attachment.get("actual_bytes") != member["bytes"]
        ):
            raise RecoveryError(
                "verify_failed",
                partial=True,
                evidence={"package": review["package"]},
            )


def restore(root: Path, plan_sha256: str) -> dict:
    """Execute only the exact approved restore plan, then verify readback.

    The new root stays paused. Absent P0 targets are frozen again and must
    reproduce the approved atomic digest; existing complete targets are
    verified read-only against that digest and are never re-frozen or
    overwritten; any unclear target is refused. Replaying a completed restore
    re-verifies the existing effects and reports the gateway's ``replayed``
    receipt; readback verification still runs. The original workspace is
    never touched.
    """

    approved = _sha256(plan_sha256, "usage_error")
    root_path, root_info = _existing_directory(root, "usage_error")
    plan = _read_restore_plan(root_path, root_info, approved)
    worker = _open_gateway(root_path)
    _check_gateway_compatibility(worker)
    loaded = _load_checkpoint(
        plan["checkpoint"]["path"], plan["checkpoint"]["sha256"]
    )
    _check_plan_against_checkpoint(plan, loaded)

    verified: set[int] = set()
    for index, (entry, review) in enumerate(
        zip(plan["packages"], plan["review"])
    ):
        state = _existing_target_state(review, entry["plan_sha256"])
        if state == "unclear":
            raise RecoveryError(
                "restore_failed",
                partial=True,
                evidence={
                    "reason": "package_unclear",
                    "package": review["package"],
                },
            )
        if state == "verified":
            verified.add(index)
    for index, (entry, review) in enumerate(
        zip(plan["packages"], plan["review"])
    ):
        if index in verified:
            continue
        _freeze_absent_package(
            worker, loaded, index, review, entry["plan_sha256"], root_path
        )

    try:
        result = worker.restore_snapshot(  # type: ignore[attr-defined]
            loaded.snapshot,
            [dict(entry) for entry in plan["packages"]],
            approved,
        )
    except Exception as exc:  # noqa: BLE001 - untrusted gateway boundary
        code = getattr(exc, "code", None)
        partial = bool(getattr(exc, "partial", False))
        early_rejections = {
            "busy",
            "invalid_marker",
            "state_error",
            "state_invalid",
            "state_mismatch",
            "state_missing",
            "state_unavailable",
            "workspace_uninitialized",
        }
        if (
            not partial
            and isinstance(code, str)
            and code in early_rejections
        ):
            mapped_code = (
                "state_mismatch" if code == "state_invalid" else code
            )
            raise RecoveryError(mapped_code, partial=False) from None
        raise RecoveryError(
            "restore_failed",
            partial=True,
            evidence=_gateway_evidence(exc),
        ) from None
    if not isinstance(result, dict) or result.get("status") != "complete":
        raise RecoveryError("restore_failed", partial=True)
    if result.get("partial"):
        raise RecoveryError("restore_failed", partial=True)
    replayed = result.get("replayed")
    if type(replayed) is not bool:
        raise RecoveryError("restore_failed", partial=True)

    try:
        restored = worker.export_snapshot()  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - untrusted gateway boundary
        raise RecoveryError(
            "verify_failed", partial=True, evidence=_gateway_evidence(exc)
        ) from None
    _verify_restored_export(restored, loaded.snapshot)
    _verify_restored_packages(list(zip(loaded.relations, plan["review"])))

    return {
        "status": "complete",
        "plan_sha256": approved,
        "plan_path": _path_module().join(
            root_path, STATE_DIR, RESTORE_PLAN_NAME
        ),
        "checkpoint_sha256": loaded.sha256,
        "counts": dict(loaded.counts),
        "packages": len(plan["packages"]),
        "candidate_evidence": list(loaded.evidence),
        "paused": True,
        "replayed": replayed,
        "verification": {
            "snapshot": "match",
            "packages": len(plan["packages"]),
            "attachments": len(loaded.relations),
        },
    }
