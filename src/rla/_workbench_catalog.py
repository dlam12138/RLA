"""Synthetic workbench catalog, workspace layout, and local path helpers.

This module owns the first-round P1 demo workspace. :func:`init_demo`
exclusively creates a previously absent root directory below an existing
absolute local parent; it never reuses or overwrites an existing user
directory. The fixed layout is::

    RLA-Workbench.json    initialized marker {kind, workspace_id}
    source.csl.json       synthetic CSL JSON export (p01 through p24)
    catalog.json          workbench manifest owned by this module
    state/ backups/ restores/ results/
    vault/Generated/ vault/Handwritten/ vault/Assets/
    vault/RLA-Workbench.json   identical marker copy

Handwritten notes live below ``vault/Handwritten`` and attachment files below
``vault/Assets``. Paths in the manifest and in the returned snapshot are
Vault-relative POSIX paths. ``vault/Generated`` stays empty in this round and
is reserved for the single generating writer of the service.

``read_catalog`` returns a live snapshot built from the manifest declaration
and direct local observation. It never writes. ``catalog.json`` declares the
source export digest, record positions, note and attachment paths, and their
expected SHA-256 and byte length. The snapshot keeps declarations and
observations distinct:

* ``source.sha256`` and ``source.manifest_sha256`` are observed digests.
* ``paper.provenance.export_sha256`` and ``paper.provenance.index`` are the
  declarations from ``catalog.json``; ``observed_index`` and
  ``record_sha256`` describe the current export record.
* ``note`` and ``attachment`` entries carry observed ``sha256``/``bytes`` only
  when the file was read, and ``declared_sha256``/``declared_bytes`` for the
  manifest declaration.

A declared path whose file is absent is ``missing``; a null path is
``not_expected``; a readable file whose bytes do not match the declaration, or
which has no declaration, is ``unavailable``. ``partial`` is true when the
source digest no longer matches the manifest or any declared note/attachment
is missing or unavailable. Counts report papers, available notes, and
available attachments; a paper that appears in several categories counts once.

``open_workspace`` only checks the two mutually consistent markers and the
fixed layout. Both the CSL source and the manifest may be absent, so startup
can use a previously persisted snapshot. ``read_catalog`` reads the manifest
and source itself and raises ``ValueError`` or ``OSError`` when either cannot
be used; serving the persisted snapshot is the service's concern.

The public helpers are shared with the local service. All three accept only
absolute paths on a fixed local Windows drive, reject symbolic links, junctions
and other reparse points at every checked component, and raise ``ValueError``
or ``OSError`` only. ``read_file`` bounds the read and rechecks the opened
handle and path fingerprint; it preserves ``FileNotFoundError``. ``write_new``
validates the parent directory, exclusively creates the file, writes all
bytes, flushes and fsyncs, and never deletes a residual file after failure.
Directory-entry durability across power loss is not claimed.

Run this prototype only on caller-selected synthetic roots. It does not read a
real Zotero library, user Vault, profile, or network service.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path
from typing import Any

from . import _audit, _csl_intake, _files

CATALOG_KIND = "rla-workbench-catalog-v1"
CATALOG_SCHEMA_VERSION = 1
MARKER_KIND = "rla-workbench-demo-v1"
SOURCE_NAME = "source.csl.json"
CATALOG_NAME = "catalog.json"
MARKER_NAME = "RLA-Workbench.json"
VAULT_NAME = "vault"
FIXED_DIRS = ("state", "backups", "restores", "results", VAULT_NAME)
VAULT_DIRS = ("Generated", "Handwritten", "Assets")
ROLES = ("original", "translation", "supplement")

STATUS_AVAILABLE = "available"
STATUS_MISSING = "missing"
STATUS_NOT_EXPECTED = "not_expected"
STATUS_UNAVAILABLE = "unavailable"
_IMPAIRED_STATUSES = frozenset({STATUS_MISSING, STATUS_UNAVAILABLE})

MAX_MARKER_BYTES = 4 * 1024
MAX_CATALOG_BYTES = 1024 * 1024
MAX_NOTE_BYTES = 1024 * 1024
MAX_ATTACHMENT_BYTES = 64 * 1024 * 1024

_DEMO_SOURCE_LABEL = "合成演示导出（24 篇）"
_OBSERVED_STATE = "value"

_HEX32_RE = re.compile(r"[0-9a-f]{32}")
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_WINDOWS = os.name == "nt"
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_DRIVE_FIXED = 3


# ---------------------------------------------------------------------------
# Shared local path helpers
# ---------------------------------------------------------------------------


def _ensure_fixed_local_drive(drive: str) -> None:
    if not _WINDOWS:
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        function = kernel32.GetDriveTypeW
        function.argtypes = (ctypes.c_wchar_p,)
        function.restype = ctypes.c_uint
        drive_type = int(function(drive + "\\"))
    except (AttributeError, OSError, ValueError) as exc:
        raise ValueError("local drive check failed") from exc
    if drive_type != _DRIVE_FIXED:
        raise ValueError("path is not on a fixed local drive")


def _validate_component(component: str) -> None:
    if component in {"", ".", ".."}:
        raise ValueError("invalid path component")
    if _WINDOWS:
        try:
            _files._validate_root_component(component)
        except _files.PathUsageError as exc:
            raise ValueError("invalid path component") from exc
        return
    if "\x00" in component or "/" in component:
        raise ValueError("invalid path component")
    if any(ord(character) < 32 for character in component):
        raise ValueError("invalid path component")


def _absolute_local_path(path: Path) -> Path:
    """Return one absolute local path form without touching the filesystem."""

    if isinstance(path, Path):
        candidate = path
    elif isinstance(path, (str, os.PathLike)):
        candidate = Path(path)
    else:
        raise ValueError("path must be a pathlib.Path")
    try:
        raw = os.fspath(candidate)
    except TypeError as exc:
        raise ValueError("path must be a pathlib.Path") from exc
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ValueError("path must be a non-empty absolute local path")
    if not candidate.is_absolute():
        raise ValueError("path must be absolute")
    if raw.startswith(("\\\\", "//")):
        raise ValueError("UNC paths are not accepted")
    if any(part == ".." for part in candidate.parts):
        raise ValueError("parent aliases are not accepted")
    if _WINDOWS:
        drive = candidate.drive
        if not drive or candidate.anchor != drive + "\\":
            raise ValueError("path must be an absolute drive path")
        _ensure_fixed_local_drive(drive)
    return candidate


def _require_directory(path: Path) -> None:
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("symbolic links are not accepted")
    if getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        raise ValueError("reparse points are not accepted")
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("path is not a directory")


def validate_dir(path: Path) -> Path:
    """Validate one absolute local directory chain and return its path.

    Every component below the drive root is checked with ``lstat`` for an
    ordinary directory: symbolic links and reparse points are rejected. On
    Windows the drive must be a fixed local drive. A missing component keeps
    ``FileNotFoundError``; an ordinary file, alias, or unsafe component raises
    ``ValueError``.
    """

    candidate = _absolute_local_path(path)
    parts = candidate.parts
    current = Path(candidate.anchor)
    _require_directory(current)
    for part in parts[1:]:
        _validate_component(part)
        current = current / part
        _require_directory(current)
    return Path(os.path.abspath(candidate))


def _plain_file_stat(info: os.stat_result) -> None:
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("symbolic links are not accepted")
    if getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        raise ValueError("reparse points are not accepted")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("path is not an ordinary file")
    if info.st_nlink != 1:
        raise ValueError("linked files are not accepted")
    if info.st_ino == 0:
        raise ValueError("file identity is unavailable")


def _file_signature(info: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(info.st_mtime_ns),
    )


def read_file(path: Path, limit: int) -> bytes:
    """Read one bounded ordinary file, preserving ``FileNotFoundError``.

    The parent chain is validated, the file must be a single ordinary file,
    and the opened handle is compared with the path before and after the
    bounded read. A file above ``limit`` bytes, a changing identity, or a
    linked/reparse file raises ``ValueError``. Other unreadable-file failures
    surface as ``OSError``.
    """

    if type(limit) is not int or limit < 0:
        raise ValueError("read limit must be a non-negative integer")
    candidate = _absolute_local_path(path)
    _validate_component(candidate.name)
    parent = validate_dir(candidate.parent)
    full = parent / candidate.name

    info = os.lstat(full)
    _plain_file_stat(info)
    if info.st_size > limit:
        raise ValueError("file exceeds the read limit")

    stream = open(full, "rb", buffering=0)
    try:
        handle = os.fstat(stream.fileno())
        _plain_file_stat(handle)
        if not os.path.samestat(info, handle):
            raise ValueError("file identity changed")
        if handle.st_size > limit:
            raise ValueError("file exceeds the read limit")
        payload = stream.read(limit + 1)
        if len(payload) > limit or len(payload) != handle.st_size:
            raise ValueError("file changed during read")
        after = os.fstat(stream.fileno())
        if _file_signature(after) != _file_signature(handle):
            raise ValueError("file changed during read")
    finally:
        stream.close()

    path_after = os.lstat(full)
    _plain_file_stat(path_after)
    if not os.path.samestat(path_after, handle) or _file_signature(
        path_after
    ) != _file_signature(handle):
        raise ValueError("file changed during read")
    return payload


def write_new(path: Path, data: bytes) -> None:
    """Exclusively create one ordinary file and write all bytes with fsync.

    The parent directory is validated first. An existing target raises
    ``FileExistsError`` and is never truncated. A failure after creation
    leaves whatever bytes were written; this function never deletes them.
    """

    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("data must be bytes")
    candidate = _absolute_local_path(path)
    _validate_component(candidate.name)
    parent = validate_dir(candidate.parent)
    full = parent / candidate.name
    payload = bytes(data)

    stream = open(full, "xb")
    try:
        written = stream.write(payload)
        if written != len(payload):
            raise OSError("short write")
        stream.flush()
        os.fsync(stream.fileno())
    finally:
        stream.close()


# ---------------------------------------------------------------------------
# Workspace layout
# ---------------------------------------------------------------------------


def _read_marker(path: Path) -> str:
    payload = read_file(path, MAX_MARKER_BYTES)
    try:
        value = _audit.decode_json(payload)
    except ValueError as exc:
        raise ValueError("invalid workspace marker") from exc
    if not isinstance(value, dict) or set(value) != {"kind", "workspace_id"}:
        raise ValueError("invalid workspace marker")
    if value["kind"] != MARKER_KIND:
        raise ValueError("unexpected workspace marker kind")
    workspace_id = value["workspace_id"]
    if not isinstance(workspace_id, str) or _HEX32_RE.fullmatch(
        workspace_id
    ) is None:
        raise ValueError("invalid workspace id")
    return workspace_id


def _read_markers(base: Path) -> str:
    root_id = _read_marker(base / MARKER_NAME)
    vault_id = _read_marker(base / VAULT_NAME / MARKER_NAME)
    if root_id != vault_id:
        raise ValueError("workspace markers disagree")
    return root_id


def open_workspace(root: Path) -> str:
    """Return the workspace id after a read-only layout check.

    Both markers must exist with identical content, and the fixed directories
    must be ordinary local directories. ``source.csl.json`` and ``catalog.json``
    are not read, so either or both may be absent while the service starts
    from its last persisted snapshot.
    """

    base = validate_dir(root)
    for name in FIXED_DIRS:
        validate_dir(base / name)
    for name in VAULT_DIRS:
        validate_dir(base / VAULT_NAME / name)
    return _read_markers(base)


def _hex64(value: Any) -> bool:
    return isinstance(value, str) and _HEX64_RE.fullmatch(value) is not None


def _non_negative_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _validate_vault_path(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("invalid Vault-relative path")
    if value.startswith(("/", "\\")) or "\\" in value or ":" in value:
        raise ValueError("invalid Vault-relative path")
    for component in value.split("/"):
        _validate_component(component)
    return value


def _vault_target(vault_root: Path, relative: str) -> Path:
    return vault_root.joinpath(*relative.split("/"))


def _validate_note(note: Any) -> None:
    if note is None:
        return
    if not isinstance(note, dict) or set(note) != {"path", "sha256", "bytes"}:
        raise ValueError("invalid note declaration")
    _validate_vault_path(note["path"])
    if not _hex64(note["sha256"]):
        raise ValueError("invalid note digest")
    if not _non_negative_int(note["bytes"]):
        raise ValueError("invalid note length")


def _validate_attachments(attachments: Any) -> None:
    if not isinstance(attachments, list):
        raise ValueError("invalid attachment declarations")
    roles: set[str] = set()
    for attachment in attachments:
        if not isinstance(attachment, dict) or set(attachment) != {
            "role",
            "path",
            "sha256",
            "bytes",
        }:
            raise ValueError("invalid attachment declaration")
        role = attachment["role"]
        if role not in ROLES or role in roles:
            raise ValueError("invalid attachment role")
        roles.add(role)
        path = attachment["path"]
        digest = attachment["sha256"]
        length = attachment["bytes"]
        if path is None:
            if digest is not None or length is not None:
                raise ValueError("invalid absent attachment declaration")
            continue
        _validate_vault_path(path)
        if digest is None and length is None:
            continue
        if not _hex64(digest) or not _non_negative_int(length):
            raise ValueError("invalid attachment fingerprint")


def _validate_manifest(manifest: Any, workspace_id: str) -> None:
    if not isinstance(manifest, dict) or set(manifest) != {
        "kind",
        "schema_version",
        "workspace_id",
        "source",
        "categories",
        "papers",
    }:
        raise ValueError("invalid catalog fields")
    if manifest["kind"] != CATALOG_KIND:
        raise ValueError("unexpected catalog kind")
    if (
        type(manifest["schema_version"]) is not int
        or manifest["schema_version"] != CATALOG_SCHEMA_VERSION
    ):
        raise ValueError("unsupported catalog schema")
    if manifest["workspace_id"] != workspace_id:
        raise ValueError("catalog workspace mismatch")

    source = manifest["source"]
    if not isinstance(source, dict) or set(source) != {
        "path",
        "sha256",
        "label",
    }:
        raise ValueError("invalid source declaration")
    if source["path"] != SOURCE_NAME or not _hex64(source["sha256"]):
        raise ValueError("invalid source declaration")
    if not isinstance(source["label"], str) or not source["label"].strip():
        raise ValueError("invalid source label")

    papers = manifest["papers"]
    if not isinstance(papers, list):
        raise ValueError("invalid paper declarations")
    paper_ids: set[str] = set()
    indexes: set[int] = set()
    for paper in papers:
        if not isinstance(paper, dict) or set(paper) != {
            "id",
            "index",
            "note",
            "attachments",
        }:
            raise ValueError("invalid paper declaration")
        paper_id = paper["id"]
        if not isinstance(paper_id, str) or not paper_id or paper_id in paper_ids:
            raise ValueError("invalid paper id")
        paper_ids.add(paper_id)
        index = paper["index"]
        if not _non_negative_int(index) or index in indexes:
            raise ValueError("invalid paper index")
        indexes.add(index)
        _validate_note(paper["note"])
        _validate_attachments(paper["attachments"])

    categories = manifest["categories"]
    if not isinstance(categories, list):
        raise ValueError("invalid category declarations")
    names: set[str] = set()
    for category in categories:
        if not isinstance(category, dict) or set(category) != {
            "name",
            "paper_ids",
        }:
            raise ValueError("invalid category declaration")
        name = category["name"]
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("invalid category name")
        names.add(name)
        members = category["paper_ids"]
        if not isinstance(members, list):
            raise ValueError("invalid category members")
        seen: set[str] = set()
        for paper_id in members:
            if (
                not isinstance(paper_id, str)
                or paper_id not in paper_ids
                or paper_id in seen
            ):
                raise ValueError("invalid category member")
            seen.add(paper_id)


# ---------------------------------------------------------------------------
# Snapshot observation
# ---------------------------------------------------------------------------


def _record_paper_id(record: dict[str, Any]) -> str | None:
    state, value = _csl_intake._id_observation(record)
    if state != _OBSERVED_STATE or not isinstance(value, str):
        return None
    return value


def _index_records_by_id(
    records: list[dict[str, Any]],
) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for position, record in enumerate(records):
        paper_id = _record_paper_id(record)
        if paper_id is not None:
            index.setdefault(paper_id, []).append(position)
    return index


def _observed_text(pair: tuple[str, Any]) -> str | None:
    state, value = pair
    if state != _OBSERVED_STATE or not isinstance(value, str):
        return None
    return value


def _authors_display(pair: tuple[str, Any]) -> str | None:
    state, value = pair
    if state != _OBSERVED_STATE or not isinstance(value, list):
        return None
    names: list[str] = []
    for entry in value:
        literal = entry.get("literal")
        if literal is not None:
            names.append(literal)
            continue
        given = entry.get("given", "")
        family = entry.get("family", "")
        name = " ".join(part for part in (given, family) if part)
        if name:
            names.append(name)
    if not names:
        return None
    return ", ".join(names)


def _observed_year(pair: tuple[str, Any]) -> str | None:
    state, value = pair
    if state != _OBSERVED_STATE or not isinstance(value, list) or not value:
        return None
    return str(value[0])


def _project_fields(record: dict[str, Any] | None) -> dict[str, Any]:
    if record is None:
        return {
            "title": None,
            "authors": None,
            "year": None,
            "doi": None,
            "citation_key": None,
            "type": None,
        }
    observation = _csl_intake._observe(record)
    return {
        "title": _observed_text(observation["title"]),
        "authors": _authors_display(observation["author"]),
        "year": _observed_year(observation["issued.date-parts"]),
        "doi": _observed_text(observation["DOI"]),
        "citation_key": _observed_text(observation["citation-key"]),
        "type": _observed_text(observation["type"]),
    }


def _record_digest(record: dict[str, Any]) -> str:
    canonical = json.dumps(
        record,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _add_declared(
    result: dict[str, Any], declaration: dict[str, Any], *, with_bytes: bool
) -> None:
    digest = declaration.get("sha256")
    if digest is not None:
        result["declared_sha256"] = digest
    length = declaration.get("bytes")
    if with_bytes and length is not None:
        result["declared_bytes"] = length


def _observe_note(
    vault_root: Path, declaration: dict[str, Any]
) -> dict[str, Any]:
    relative = declaration["path"]
    result: dict[str, Any] = {"path": relative, "status": STATUS_MISSING}
    _add_declared(result, declaration, with_bytes=False)
    try:
        payload = read_file(_vault_target(vault_root, relative), MAX_NOTE_BYTES)
    except FileNotFoundError:
        return result
    except OSError:
        result["status"] = STATUS_UNAVAILABLE
        return result

    digest = hashlib.sha256(payload).hexdigest()
    result["sha256"] = digest
    if digest == declaration["sha256"] and len(payload) == declaration["bytes"]:
        result["status"] = STATUS_AVAILABLE
    else:
        result["status"] = STATUS_UNAVAILABLE
    return result


def _observe_attachment(
    vault_root: Path, declaration: dict[str, Any]
) -> dict[str, Any]:
    role = declaration["role"]
    relative = declaration["path"]
    result: dict[str, Any] = {"role": role, "path": relative}
    if relative is None:
        result["status"] = STATUS_NOT_EXPECTED
        return result

    result["status"] = STATUS_MISSING
    _add_declared(result, declaration, with_bytes=True)
    try:
        payload = read_file(
            _vault_target(vault_root, relative), MAX_ATTACHMENT_BYTES
        )
    except FileNotFoundError:
        return result
    except OSError:
        result["status"] = STATUS_UNAVAILABLE
        return result

    digest = hashlib.sha256(payload).hexdigest()
    result["sha256"] = digest
    result["bytes"] = len(payload)
    declared_digest = declaration.get("sha256")
    declared_length = declaration.get("bytes")
    if (
        declared_digest is not None
        and declared_length is not None
        and digest == declared_digest
        and len(payload) == declared_length
    ):
        result["status"] = STATUS_AVAILABLE
    else:
        result["status"] = STATUS_UNAVAILABLE
    return result


def _snapshot_version(body: dict[str, Any]) -> str:
    canonical = json.dumps(
        body,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def read_catalog(root: Path, workspace_id: str) -> dict[str, Any]:
    """Build one live snapshot from the manifest and local files.

    The marker, manifest, and CSL source must be usable. A changed but valid
    source is reported through ``source_match``, null record fields where a
    record cannot be located uniquely, and ``partial``; an invalid source
    raises ``ValueError``. A missing manifest or source keeps
    ``FileNotFoundError``. No file is written and no snapshot is persisted.
    """

    base = validate_dir(root)
    if not isinstance(workspace_id, str) or _HEX32_RE.fullmatch(
        workspace_id
    ) is None:
        raise ValueError("invalid workspace id")
    if _read_markers(base) != workspace_id:
        raise ValueError("workspace id mismatch")

    manifest_payload = read_file(base / CATALOG_NAME, MAX_CATALOG_BYTES)
    try:
        manifest = _audit.decode_json(manifest_payload)
    except ValueError as exc:
        raise ValueError("invalid catalog") from exc
    _validate_manifest(manifest, workspace_id)

    source_payload = read_file(base / SOURCE_NAME, _files.MAX_INPUT_BYTES)
    try:
        records = _csl_intake.parse_export(source_payload)
    except (
        _audit._InvalidJson,
        _csl_intake._InvalidExport,
        _csl_intake._TooManyRecords,
    ) as exc:
        raise ValueError("invalid CSL source") from exc

    source_digest = hashlib.sha256(source_payload).hexdigest()
    declared_export_digest = manifest["source"]["sha256"]
    source_match = source_digest == declared_export_digest
    records_by_id: dict[str, list[int]] = {}
    if source_match:
        for paper in manifest["papers"]:
            index = paper["index"]
            if index >= len(records) or _record_paper_id(
                records[index]
            ) != paper["id"]:
                raise ValueError("catalog does not match the CSL source")
    else:
        records_by_id = _index_records_by_id(records)

    categories_by_paper: dict[str, list[str]] = {
        paper["id"]: [] for paper in manifest["papers"]
    }
    for category in manifest["categories"]:
        for paper_id in category["paper_ids"]:
            categories_by_paper[paper_id].append(category["name"])

    vault_root = validate_dir(base / VAULT_NAME)
    papers: list[dict[str, Any]] = []
    for paper in manifest["papers"]:
        observed_index: int | None = None
        record: dict[str, Any] | None = None
        if source_match:
            observed_index = paper["index"]
            record = records[observed_index]
        else:
            positions = records_by_id.get(paper["id"], [])
            if len(positions) == 1:
                observed_index = positions[0]
                record = records[observed_index]

        note = (
            _observe_note(vault_root, paper["note"])
            if paper["note"] is not None
            else None
        )
        attachments = [
            _observe_attachment(vault_root, declaration)
            for declaration in paper["attachments"]
        ]
        impaired = record is None or (
            note is not None and note["status"] in _IMPAIRED_STATUSES
        )
        if not impaired:
            impaired = any(
                attachment["status"] in _IMPAIRED_STATUSES
                for attachment in attachments
            )

        fields = _project_fields(record)
        papers.append(
            {
                "id": paper["id"],
                "title": fields["title"],
                "authors": fields["authors"],
                "year": fields["year"],
                "doi": fields["doi"],
                "citation_key": fields["citation_key"],
                "type": fields["type"],
                "categories": list(categories_by_paper[paper["id"]]),
                "note": note,
                "attachments": attachments,
                "provenance": {
                    "export_sha256": declared_export_digest,
                    "index": paper["index"],
                    "source_match": source_match,
                    "observed_index": observed_index,
                    "record_sha256": (
                        _record_digest(record) if record is not None else None
                    ),
                },
                "partial": (not source_match) or impaired,
            }
        )

    body = {
        "source": {
            "sha256": source_digest,
            "manifest_sha256": hashlib.sha256(manifest_payload).hexdigest(),
            "label": manifest["source"]["label"],
        },
        "counts": {
            "papers": len(papers),
            "notes": sum(
                1
                for paper in papers
                if paper["note"] is not None
                and paper["note"]["status"] == STATUS_AVAILABLE
            ),
            "attachments": sum(
                1
                for paper in papers
                for attachment in paper["attachments"]
                if attachment["status"] == STATUS_AVAILABLE
            ),
        },
        "categories": [
            {"name": category["name"], "paper_ids": list(category["paper_ids"])}
            for category in manifest["categories"]
        ],
        "papers": papers,
    }
    snapshot = {"version": _snapshot_version(body)}
    snapshot.update(body)
    return snapshot


# ---------------------------------------------------------------------------
# Synthetic demo workspace
# ---------------------------------------------------------------------------


_DEMO_AUTHORS: tuple[tuple[dict[str, str], ...], ...] = (
    ({"family": "Zhang", "given": "San"}, {"literal": "RLA 合成研究组"}),
    ({"family": "Li", "given": "Si"},),
    ({"family": "Wang", "given": "Wu"}, {"family": "Chen", "given": "Liu"}),
    ({"literal": "合成方法协作组"},),
    ({"family": "Okafor", "given": "Ada"},),
    ({"family": "Garcia", "given": "Luis"}, {"family": "Ito", "given": "Mei"}),
)
_DEMO_TYPES = ("article-journal", "paper-conference", "report")


def _demo_records() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for number in range(1, 25):
        index = number - 1
        records.append(
            {
                "id": f"p{number:02d}",
                "type": _DEMO_TYPES[index % len(_DEMO_TYPES)],
                "title": f"合成文献样本 {number:02d}：分类与附件浏览演示",
                "author": [
                    dict(entry)
                    for entry in _DEMO_AUTHORS[index % len(_DEMO_AUTHORS)]
                ],
                "issued": {"date-parts": [[2019 + (index % 6)]]},
                "DOI": f"10.5555/rla.demo.{number:02d}",
                "citation-key": f"rla-demo-{number:02d}",
            }
        )
    return records


def _minimal_pdf(text: str) -> bytes:
    """Return one small valid PDF 1.4 file with a single text line."""

    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 12 Tf 72 770 Td ({escaped}) Tj ET\n".encode("ascii")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (
            b"<< /Length "
            + str(len(content)).encode("ascii")
            + b" >>\nstream\n"
            + content
            + b"endstream"
        ),
    )
    payload = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(payload))
        payload += f"{number} 0 obj\n".encode("ascii")
        payload += body
        payload += b"\nendobj\n"
    xref_offset = len(payload)
    payload += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    payload += b"0000000000 65535 f \n"
    for offset in offsets:
        payload += f"{offset:010d} 00000 n \n".encode("ascii")
    payload += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"
    payload += str(xref_offset).encode("ascii")
    payload += b"\n%%EOF\n"
    return bytes(payload)


def _demo_note_bytes(paper_id: str, number: int) -> bytes:
    text = (
        f"# 手写笔记 {paper_id}\n"
        "\n"
        f"- 关联样本：{paper_id}\n"
        f"- 题名：合成文献样本 {number:02d}：分类与附件浏览演示\n"
        "- 说明：这是隔离演示中的合成手写内容，与生成目录分开存放。\n"
        "- 阅读状态：由合成用户手写示例表示，Agent 不修改。\n"
    )
    return text.encode("utf-8")


def _demo_files() -> tuple[
    dict[str, bytes], dict[str, bytes]
]:
    attachments: dict[str, bytes] = {}
    for number in range(1, 25):
        paper_id = f"p{number:02d}"
        if number <= 20:
            relative = f"Assets/{paper_id}-original.pdf"
            attachments[relative] = _minimal_pdf(
                f"RLA synthetic original {paper_id}"
            )
        if number <= 4:
            relative = f"Assets/{paper_id}-translation.pdf"
            attachments[relative] = _minimal_pdf(
                f"RLA synthetic translation {paper_id}"
            )
        if number <= 6:
            relative = f"Assets/{paper_id}-supplement.pdf"
            attachments[relative] = _minimal_pdf(
                f"RLA synthetic supplement {paper_id}"
            )
    notes = {
        f"Handwritten/p{number:02d}.md": _demo_note_bytes(
            f"p{number:02d}", number
        )
        for number in range(1, 13)
    }
    return attachments, notes


def _demo_categories() -> list[dict[str, Any]]:
    return [
        {
            "name": "理论与方法",
            "paper_ids": [f"p{number:02d}" for number in range(1, 10)],
        },
        {
            "name": "实验与证据",
            "paper_ids": ["p08", "p09"]
            + [f"p{number:02d}" for number in range(10, 17)],
        },
        {
            "name": "综述与数据",
            "paper_ids": ["p07"]
            + [f"p{number:02d}" for number in range(17, 25)],
        },
    ]


def _demo_attachment_declarations(
    number: int,
) -> list[dict[str, Any]]:
    paper_id = f"p{number:02d}"
    original = f"Assets/{paper_id}-original.pdf"
    translation = (
        f"Assets/{paper_id}-translation.pdf" if number <= 6 else None
    )
    supplement = (
        f"Assets/{paper_id}-supplement.pdf" if number <= 8 else None
    )
    return [
        {"role": "original", "path": original},
        {"role": "translation", "path": translation},
        {"role": "supplement", "path": supplement},
    ]


def _build_demo_manifest(
    workspace_id: str,
    source_digest: str,
    attachments: dict[str, bytes],
    notes: dict[str, bytes],
) -> dict[str, Any]:
    papers: list[dict[str, Any]] = []
    for number in range(1, 25):
        paper_id = f"p{number:02d}"
        declarations: list[dict[str, Any]] = []
        for declaration in _demo_attachment_declarations(number):
            relative = declaration["path"]
            payload = None if relative is None else attachments.get(relative)
            if payload is None:
                digest = None
                length = None
            else:
                digest = hashlib.sha256(payload).hexdigest()
                length = len(payload)
            declarations.append(
                {
                    "role": declaration["role"],
                    "path": relative,
                    "sha256": digest,
                    "bytes": length,
                }
            )
        note_path = f"Handwritten/{paper_id}.md"
        note_payload = notes.get(note_path)
        note = (
            None
            if note_payload is None
            else {
                "path": note_path,
                "sha256": hashlib.sha256(note_payload).hexdigest(),
                "bytes": len(note_payload),
            }
        )
        papers.append(
            {
                "id": paper_id,
                "index": number - 1,
                "note": note,
                "attachments": declarations,
            }
        )
    return {
        "kind": CATALOG_KIND,
        "schema_version": CATALOG_SCHEMA_VERSION,
        "workspace_id": workspace_id,
        "source": {
            "path": SOURCE_NAME,
            "sha256": source_digest,
            "label": _DEMO_SOURCE_LABEL,
        },
        "categories": _demo_categories(),
        "papers": papers,
    }


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")


def _require_new_workspace(base: Path) -> None:
    targets = (MARKER_NAME, SOURCE_NAME, CATALOG_NAME, *FIXED_DIRS)
    if any(os.path.lexists(base / name) for name in targets):
        raise ValueError("workspace is already initialized")


def init_demo(root: Path) -> str:
    """Exclusively create one new synthetic workspace at ``root``.

    The parent must be an existing validated absolute local directory and
    ``root`` itself must not exist; ``root.mkdir()`` performs the exclusive
    create, so an existing user directory is never populated with a
    workspace. Fixed directories, 24 CSL records, 12 handwritten notes, and
    30 PDF attachment files are created. ``catalog.json`` declares the
    expected fingerprints, including paths whose files are intentionally
    absent and paths that are not applicable. Identical markers are written
    below the Vault and at the root; the root marker is written last, so a
    failed initialization does not open as a workspace.
    """

    candidate = _absolute_local_path(root)
    if not candidate.name:
        raise ValueError("workspace root must be a new child directory")
    _validate_component(candidate.name)
    parent = validate_dir(candidate.parent)
    base = parent / candidate.name
    base.mkdir()
    _require_new_workspace(base)
    workspace_id = uuid.uuid4().hex

    records = _demo_records()
    source_payload = _json_bytes(records)
    source_digest = hashlib.sha256(source_payload).hexdigest()
    attachments, notes = _demo_files()
    manifest = _build_demo_manifest(
        workspace_id, source_digest, attachments, notes
    )
    catalog_payload = _json_bytes(manifest)
    marker_payload = _json_bytes(
        {"kind": MARKER_KIND, "workspace_id": workspace_id}
    )

    for name in FIXED_DIRS:
        (base / name).mkdir()
    for name in VAULT_DIRS:
        (base / VAULT_NAME / name).mkdir()

    vault_root = base / VAULT_NAME
    for relative, payload in attachments.items():
        write_new(_vault_target(vault_root, relative), payload)
    for relative, payload in notes.items():
        write_new(_vault_target(vault_root, relative), payload)
    write_new(base / SOURCE_NAME, source_payload)
    write_new(base / CATALOG_NAME, catalog_payload)
    write_new(_vault_target(vault_root, MARKER_NAME), marker_payload)
    write_new(base / MARKER_NAME, marker_payload)
    return workspace_id
