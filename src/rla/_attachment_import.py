"""Single-attachment import gateway for one explicitly selected local file.

This module is internal: no CLI, no import-time I/O, no external command, and
no ``chdir``. The caller supplies a read-only client that has already applied
its own protocol checks (the product client is :class:`rla._zotero_local.ZoteroLocal`):

* ``client.inspect(server_id, item_key, attachment_key)`` returns the projected
  instance/library/item/attachment relationship.
* ``client.file_location(server_id, attachment_key)`` returns the bound
  ``Location`` string without following it.

The gateway binds only the fields it uses; full response-schema validation
stays in the client. It accepts one user-selected absolute ordinary file, one
declared role (``pdf`` or ``si``), one trusted RLA output root, and one new
package name that is a direct child of that root.

``freeze`` writes nothing. It reads the relationship and locator, requires the
decoded strict ``file:///`` locator to equal the selected source path exactly,
measures the source, and returns deterministic JSON with the exact plan and
its SHA-256. The plan binds the instance, library, item and attachment
versions and link mode, the locator match, the role, the normalized source
path with file identity, size and digest, the output-root identity, the new
package path (which must not exist), and the fixed package layout.

``apply`` rebuilds the same plan and requires its digest to equal the caller's
approval before any write. It exclusively creates the package directory as a
one-execution lease, writes a durable intent, copies the source to ``backup/``
and independently to ``restore/``, rechecks the relationship, locator, source,
copies, root and package identity, and only then creates
``attachment/<source_name>`` exclusively. It verifies every file from disk and
writes ``receipt.json`` as the completion marker. Any interruption or failure
after reservation retains the package and its evidence.

``verify`` is read-only. It validates only the persisted fields it uses as
paths, names, or approval digests, rejects noncanonical records, recomputes the
intent and receipt records from the plan, and classifies the package as
``complete``, ``incomplete``, or ``inconsistent`` with per-file evidence.
Correct bytes without a valid receipt are never reported as complete.

``verify_for_review`` shares that single read-only audit and, only when it
reports ``complete``, projects the persisted plan fields a reviewer consumes.
It validates the selected output root as a local directory before probing
anything below it, so a reparse-point ancestor or remote volume is rejected
without touching the package path. It neither reopens the intent record nor
reads the original source. Every other outcome raises
``ImportFailure("package_unverified")``.

Paths and files
---------------

Normalization fixes the drive letter case and separators on Windows and
rejects ``.``/``..`` components, device names, separator escapes, and remote
or UNC forms. Two normalized paths are compared by exact spelling, so a
locator cannot approve a differently spelled path in a case-sensitive
directory. The source and output ancestors are checked as real directories,
and the source file itself is rejected if it is linked, reparse-pointed,
hard-linked, not a regular file, or changes identity while read. Only the
user-selected path is ever opened; a locator never causes another path to be
read. Reads use one streaming path with about 1 MiB chunks, read-only source
handles, before/after handle and path signatures, and exclusive creation for
outputs. One independent 256 MiB per-attachment limit is checked from
``stat`` before any content is read or copied; source measurement, copies, and
package readback all use that same bounded path.

Trust boundary: the caller controls the local directories and every
participant. These checks reject ordinary aliases and observed identity drift;
they do not defend against a hostile process racing this process or rewriting
bytes while preserving observed metadata. Concurrent writers are excluded only
when they follow the same package-reservation protocol. File contents and the
two JSON records are flushed and fsynced; directory metadata is not separately
fsynced, so directory-entry durability across power loss is not claimed. After
any interruption the retained on-disk package is the arbiter.

Failure codes (``ImportFailure.code``)
--------------------------------------

``usage_error``      Invalid argument type, role, name, path form, key text, or
                     approval digest. Raised before any client call or file I/O.
``inspect_failed``   ``client.inspect`` raised.
``inspect_invalid``  The projected relationship has a malformed field.
``unsupported_api``  ``api_version`` is not exactly 3.
``instance_mismatch`` Host is not ``127.0.0.1`` or the server id differs.
``unsupported_library`` The library is not the user library.
``relationship_mismatch`` Item key, attachment key, or parent key differs.
``linked_url_rejected`` The attachment uses ``linked_url``.
``unsupported_attachment`` The link mode is not supported.
``locator_failed``   ``client.file_location`` raised.
``locator_invalid``  The locator is not a strict in-bounds local ``file:///`` URL.
``locator_mismatch`` The locator path is not exactly the selected source path.
``source_error``     The source is missing, linked, hard-linked, not a regular
                     file, under a non-directory ancestor, exceeds the size
                     limit, or is unstable.
``output_error``     The output root or package is invalid, already exists, an
                     exclusive create failed, or a write/readback/layout check
                     failed. ``partial`` is true when this call left the
                     reserved package.
``plan_changed``     The approval differs from the rebuilt plan, or a version,
                     locator, or source identity no longer matches the plan.
``package_unverified``  The package is incomplete or inconsistent, or a verified
                     plan field cannot be projected.
``reserved_root``    ``apply`` was asked to write below a P2 intake marker
                     outside the private authority context entered by
                     :mod:`rla._intake_gateway`, or that marker is unreadable
                     or invalid.

``ImportFailure.partial`` defaults to false and is true only for an ``apply``
failure after this call reserved the new package.

P2 intake boundary
------------------

A root carrying ``RLA-Intake.json`` above the package root reserves writes for
the intake gateway. ``apply`` checks every ancestor before rebuilding the
plan and rejects an ordinary P0 CLI or direct call with ``reserved_root`` even
when the caller knows the exact sub-plan digest. :func:`_intake_authority`
binds one exact root and package name inside the gateway process; the
read-only helpers (:func:`freeze`, :func:`verify`, :func:`verify_for_review`,
and :func:`_verify_intake_package`) do not require that authority.
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import hashlib
import json
import ntpath
import os
import posixpath
import re
from urllib.parse import unquote

from . import _files

PLAN_KIND = "zotero_attachment_plan"
INTENT_KIND = "zotero_attachment_intent"
RECEIPT_KIND = "zotero_attachment_receipt"
SCHEMA_VERSION = 1
API_VERSION = 3
LOOPBACK_HOST = "127.0.0.1"
ROLES = frozenset({"pdf", "si"})
LINK_MODES = frozenset({"imported_file", "imported_url", "linked_file"})
ATTACHMENT_DIR = "attachment"
BACKUP_DIR = "backup"
RESTORE_DIR = "restore"
DIRS = (ATTACHMENT_DIR, BACKUP_DIR, RESTORE_DIR)
INTENT_NAME = "intent.json"
RECEIPT_NAME = "receipt.json"
HASH_CHUNK_BYTES = 1024 * 1024
MAX_ATTACHMENT_BYTES = 256 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_TEXT_CHARS = 512
MAX_KEY_CHARS = 128
MAX_PATH_CHARS = 4096
_HEX_RE = re.compile(r"[0-9a-f]{64}")
_BAD_ESCAPE_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_IS_WINDOWS = os.name == "nt"

# A P2 intake workspace reserves its dedicated package root. ``apply`` refuses
# an output root below such a marker unless this exact process context was
# entered by the intake gateway. The marker is checked before any write.
INTAKE_MARKER_NAME = "RLA-Intake.json"
INTAKE_MARKER_KIND = "rla-intake-workspace-v1"
_INTAKE_AUTHORITY: contextvars.ContextVar[tuple[str, str] | None] = (
    contextvars.ContextVar("rla_intake_attachment_authority", default=None)
)


class ImportFailure(Exception):
    """A fixed diagnostic. It never carries paths, contents, or exception text."""

    def __init__(
        self, code: str, *, partial: bool = False, evidence: object = None
    ) -> None:
        super().__init__(code)
        self.code = code
        self.partial = partial
        self.evidence = evidence


# ---------------------------------------------------------------------------
# Argument admission
# ---------------------------------------------------------------------------


def _path_module():
    return ntpath if _IS_WINDOWS else posixpath


def _unpaired_surrogate(value: str) -> bool:
    return any(0xD800 <= ord(character) <= 0xDFFF for character in value)


def _text(value: object, code: str, *, limit: int = MAX_TEXT_CHARS) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > limit
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
        or _unpaired_surrogate(value)
    ):
        raise ImportFailure(code)
    return value


def _key(value: object, code: str, *, limit: int = MAX_KEY_CHARS) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= limit
        or any(not 0x21 <= ord(character) <= 0x7E for character in value)
    ):
        raise ImportFailure(code)
    return value


def _uint(value: object, code: str) -> int:
    """Accept a non-boolean, non-negative integer (Zotero library id 0 is real)."""

    if type(value) is not int or value < 0:
        raise ImportFailure(code)
    return value


def _hex(value: object, code: str) -> str:
    if not isinstance(value, str) or _HEX_RE.fullmatch(value) is None:
        raise ImportFailure(code)
    return value


def _child(value: object, code: str) -> str:
    try:
        _files.validate_child_name(value)  # type: ignore[arg-type]
    except _files.PathUsageError as exc:
        raise ImportFailure(code) from exc
    if _unpaired_surrogate(value):  # type: ignore[arg-type]
        raise ImportFailure(code)
    return value  # type: ignore[return-value]


def _validate_posix_component(component: str, code: str) -> None:
    if component in {"", ".", ".."} or "\\" in component:
        raise ImportFailure(code)
    try:
        _files._validate_root_component(component)
    except _files.PathUsageError as exc:
        raise ImportFailure(code) from exc


def _normalize_absolute(value: object, *, allow_root: bool, code: str) -> str:
    """Canonicalize one absolute local path without touching the filesystem."""

    if not isinstance(value, str) or not value or "\x00" in value:
        raise ImportFailure(code)
    if len(value) > MAX_PATH_CHARS or _unpaired_surrogate(value):
        raise ImportFailure(code)

    if _IS_WINDOWS:
        if value.startswith(("\\\\", "//")):
            raise ImportFailure(code)
        try:
            normalized = _files._validate_root_form(value)
        except _files.PathUsageError as exc:
            raise ImportFailure(code) from exc
        if not allow_root and (
            normalized == normalized[:3] or value.endswith(("\\", "/"))
        ):
            raise ImportFailure(code)
        return normalized

    if not value.startswith("/"):
        raise ImportFailure(code)
    if value == "/":
        if not allow_root:
            raise ImportFailure(code)
        return "/"
    normalized = value.rstrip("/")
    if not normalized or "//" in normalized:
        raise ImportFailure(code)
    for component in normalized[1:].split("/"):
        _validate_posix_component(component, code)
    return normalized


@dataclasses.dataclass(frozen=True)
class _Admitted:
    source: str
    source_name: str
    output_root: str
    name: str
    role: str


def _admit_arguments(
    client: object,
    server_id: object,
    item_key: object,
    attachment_key: object,
    source: object,
    output_root: object,
    name: object,
    role: object,
) -> _Admitted:
    if not callable(getattr(client, "inspect", None)) or not callable(
        getattr(client, "file_location", None)
    ):
        raise ImportFailure("usage_error")
    _key(server_id, "usage_error")
    _key(item_key, "usage_error")
    _key(attachment_key, "usage_error")
    if not isinstance(role, str) or role not in ROLES:
        raise ImportFailure("usage_error")

    if not isinstance(source, str) or source.endswith(("/", "\\")):
        raise ImportFailure("usage_error")
    source_path = _normalize_absolute(source, allow_root=False, code="usage_error")
    source_name = _child(_path_module().basename(source_path), "usage_error")
    root_path = _normalize_absolute(output_root, allow_root=True, code="usage_error")
    package_name = _child(name, "usage_error")
    return _Admitted(
        source=source_path,
        source_name=source_name,
        output_root=root_path,
        name=package_name,
        role=role,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# Directory and file checks
# ---------------------------------------------------------------------------


def _verify_directory(path: str, code: str) -> os.stat_result:
    """Check every ancestor as a real local directory and return the final stat."""

    try:
        if _IS_WINDOWS:
            info = _files._verify_root(path)
        else:
            info = _files._directory_stat("/")
            current = "/"
            for component in path.split("/")[1:]:
                current = current.rstrip("/") + "/" + component
                info = _files._directory_stat(current)
    except (_files.PathUsageError, OSError, ValueError) as exc:
        raise ImportFailure(code) from exc
    if info.st_ino == 0:
        raise ImportFailure(code)
    return info


def _directory_identity(info: os.stat_result) -> dict:
    return {"dev": int(info.st_dev), "ino": int(info.st_ino)}


def _matches_directory(info: os.stat_result, identity: dict) -> bool:
    return int(info.st_dev) == identity["dev"] and int(info.st_ino) == identity["ino"]


def _file_signature(info: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(info.st_mtime_ns),
    )


def _file_identity(info: os.stat_result) -> dict:
    return {
        "dev": int(info.st_dev),
        "ino": int(info.st_ino),
        "size": int(info.st_size),
        "mtime_ns": int(info.st_mtime_ns),
    }


def _plain(path: str, code: str) -> os.stat_result:
    try:
        info = os.lstat(path)
    except (OSError, ValueError) as exc:
        raise ImportFailure(code) from exc
    try:
        _files._plain_file_stat(info)
    except _files.InputUnreadable as exc:
        raise ImportFailure(code) from exc
    return info


def _write_chunk(stream, chunk: bytes, *, partial: bool) -> None:
    try:
        written = stream.write(chunk)
    except (OSError, ValueError) as exc:
        raise ImportFailure("output_error", partial=partial) from exc
    if written != len(chunk):
        raise ImportFailure("output_error", partial=partial)


def _walk(
    path: str,
    *,
    code: str,
    drift: str | None = None,
    identity: dict | None = None,
    sink=None,
    partial: bool = False,
    check_parent: bool = False,
) -> dict:
    """Stream one plain file read-only, optionally into an exclusive sink.

    Returns the measured ``bytes``, ``sha256`` and file ``identity``. The
    source is never opened for writing, and identity changes observed through
    the handle or the path after the read raise ``drift``. A ``stat`` size
    above ``MAX_ATTACHMENT_BYTES`` raises ``code`` before the stream opens.
    """

    drift_code = code if drift is None else drift
    if check_parent:
        _verify_directory(_path_module().dirname(path), code)
    path_info = _plain(path, code)
    if path_info.st_size > MAX_ATTACHMENT_BYTES:
        raise ImportFailure(code)
    try:
        stream = open(path, "rb", buffering=0)
    except (OSError, ValueError) as exc:
        raise ImportFailure(code) from exc
    try:
        try:
            handle = os.fstat(stream.fileno())
            _files._plain_file_stat(handle)
        except (OSError, _files.InputUnreadable) as exc:
            raise ImportFailure(code) from exc
        if not os.path.samestat(path_info, handle):
            raise ImportFailure(code)
        if handle.st_size > MAX_ATTACHMENT_BYTES:
            raise ImportFailure(code)
        if identity is not None and _file_identity(handle) != identity:
            raise ImportFailure(drift_code)

        digest = hashlib.sha256()
        total = 0
        while True:
            remaining = handle.st_size - total
            request = min(HASH_CHUNK_BYTES, remaining) if remaining > 0 else 1
            try:
                chunk = stream.read(request)
            except (OSError, ValueError) as exc:
                raise ImportFailure(code) from exc
            if not chunk:
                break
            if total + len(chunk) > handle.st_size:
                raise ImportFailure(drift_code)
            digest.update(chunk)
            total += len(chunk)
            if sink is not None:
                _write_chunk(sink, chunk, partial=partial)

        try:
            after = os.fstat(stream.fileno())
        except OSError as exc:
            raise ImportFailure(code) from exc
        if not os.path.samestat(handle, after) or _file_signature(
            handle
        ) != _file_signature(after):
            raise ImportFailure(drift_code)
        if total != handle.st_size:
            raise ImportFailure(code)
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass

    try:
        path_after = os.lstat(path)
        _files._plain_file_stat(path_after)
    except (OSError, ValueError, _files.InputUnreadable) as exc:
        raise ImportFailure(code) from exc
    if not os.path.samestat(path_after, handle) or _file_signature(
        path_after
    ) != _file_signature(handle):
        raise ImportFailure(drift_code)

    return {
        "bytes": total,
        "sha256": digest.hexdigest(),
        "identity": _file_identity(handle),
    }


def _measure_source(path: str) -> dict:
    return _walk(path, code="source_error", check_parent=True)


def _recheck_file(path: str, expected: dict) -> dict:
    measured = _walk(path, code="output_error")
    if (
        measured["bytes"] != expected["bytes"]
        or measured["sha256"] != expected["sha256"]
    ):
        raise ImportFailure("output_error")
    return measured


def _read_bytes(path: str, maximum: int, code: str) -> bytes:
    info = _plain(path, code)
    if info.st_size > maximum:
        raise ImportFailure(code)
    try:
        stream = open(path, "rb", buffering=0)
    except (OSError, ValueError) as exc:
        raise ImportFailure(code) from exc
    try:
        try:
            handle = os.fstat(stream.fileno())
            _files._plain_file_stat(handle)
            if not os.path.samestat(info, handle) or handle.st_size > maximum:
                raise ImportFailure(code)
            payload = stream.read(maximum + 1)
        except (OSError, ValueError, _files.InputUnreadable) as exc:
            raise ImportFailure(code) from exc
        if len(payload) > maximum or len(payload) != handle.st_size:
            raise ImportFailure(code)
        try:
            after = os.fstat(stream.fileno())
        except OSError as exc:
            raise ImportFailure(code) from exc
        if _file_signature(handle) != _file_signature(after):
            raise ImportFailure(code)
        try:
            path_after = os.lstat(path)
            _files._plain_file_stat(path_after)
        except (OSError, ValueError, _files.InputUnreadable) as exc:
            raise ImportFailure(code) from exc
        if not os.path.samestat(path_after, handle) or _file_signature(
            path_after
        ) != _file_signature(handle):
            raise ImportFailure(code)
        return payload
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _read_json(path: str, code: str) -> tuple[bytes, dict]:
    payload = _read_bytes(path, MAX_JSON_BYTES, code)
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ImportFailure(code) from exc
    if not isinstance(value, dict):
        raise ImportFailure(code)
    # JSON may carry lone surrogate escapes or nesting too deep to
    # re-serialize; reject the record here instead of failing later in
    # ``_canonical`` after it has been partly accepted.
    try:
        _canonical(value)
    except (UnicodeEncodeError, RecursionError) as exc:
        raise ImportFailure(code) from exc
    return payload, value


# ---------------------------------------------------------------------------
# P2 intake marker gate
# ---------------------------------------------------------------------------


def _intake_marker_ancestor(output_root: str) -> bool:
    """True when ``output_root`` is inside one marked P2 intake workspace.

    Every ancestor is probed without following links. A marker that exists
    but cannot be read or does not carry the expected kind fails closed: the
    dedicated root is reserved even when its marker was tampered with.
    """

    current = output_root
    while True:
        marker = _path_module().join(current, INTAKE_MARKER_NAME)
        if os.path.lexists(marker):
            try:
                _, value = _read_json(marker, "reserved_root")
            except ImportFailure:
                raise ImportFailure("reserved_root") from None
            if value.get("kind") != INTAKE_MARKER_KIND:
                raise ImportFailure("reserved_root")
            return True
        parent = _path_module().dirname(current)
        if parent == current:
            return False
        current = parent


def _require_intake_authority(admitted: _Admitted) -> None:
    """Refuse an ordinary ``apply`` below a P2 marker ancestor.

    The intake gateway enters :func:`_intake_authority` with the exact output
    root and package name it planned. Nothing else in this module or in the
    P0 CLI does, so a caller that knows a valid sub-plan digest still cannot
    write through the ordinary entry. Roots without the P2 marker keep the
    original P0 behavior.

    The complete output-root directory chain is verified before any ancestor
    marker is probed. A chain that fails that check is left to the existing
    P0 flow, which reports the same ``output_error`` before any write; this
    function never probes markers through an unverified alias.
    """

    try:
        _verify_directory(admitted.output_root, "output_error")
    except ImportFailure:
        return
    if not _intake_marker_ancestor(admitted.output_root):
        return
    authority = _INTAKE_AUTHORITY.get()
    if authority is None:
        raise ImportFailure("reserved_root")
    root, name = authority
    if root != admitted.output_root or name != admitted.name:
        raise ImportFailure("reserved_root")


@contextlib.contextmanager
def _intake_authority(output_root: str, name: str):
    """Private capability used only by :mod:`rla._intake_gateway`.

    The exact normalized root and package name are bound for the duration of
    one context. Nested contexts restore the previous binding, and threads
    and asynchronous tasks do not share the value.
    """

    root_path = _normalize_absolute(output_root, allow_root=True, code="usage_error")
    package_name = _child(name, "usage_error")
    previous = _INTAKE_AUTHORITY.set((root_path, package_name))
    try:
        yield
    finally:
        _INTAKE_AUTHORITY.reset(previous)


# ---------------------------------------------------------------------------
# Strict file:/// locator
# ---------------------------------------------------------------------------


def _parse_file_url(value: object) -> str:
    """Return the canonical local path of one strict ``file:///`` locator."""

    if not isinstance(value, str) or not value.startswith("file:///"):
        raise ImportFailure("locator_invalid")
    remainder = value[len("file:///") :]
    if (
        not remainder
        or "\\" in remainder
        or "?" in remainder
        or "#" in remainder
        or _BAD_ESCAPE_RE.search(remainder)
    ):
        raise ImportFailure("locator_invalid")
    segments = remainder.split("/")
    if any(segment == "" for segment in segments):
        raise ImportFailure("locator_invalid")
    try:
        decoded_segments = [
            unquote(segment, encoding="utf-8", errors="strict")
            for segment in segments
        ]
    except UnicodeError as exc:
        raise ImportFailure("locator_invalid") from exc
    # A raw "#" was rejected above, so a decoded "#" can only come from
    # "%23" and is an ordinary file-name character. Encoded separators and
    # controls stay rejected.
    if any(
        any(
            ord(character) < 32
            or ord(character) == 127
            or character in "\\/?"
            for character in decoded_segment
        )
        for decoded_segment in decoded_segments
    ):
        raise ImportFailure("locator_invalid")
    candidate = "/".join(decoded_segments)
    if not _IS_WINDOWS:
        candidate = "/" + candidate
    return _normalize_absolute(candidate, allow_root=False, code="locator_invalid")


# ---------------------------------------------------------------------------
# Client relationship and locator projection
# ---------------------------------------------------------------------------


def _project_relationship(
    raw: object, server_id: str, item_key: str, attachment_key: str
) -> dict:
    """Project the client's already-validated relationship onto plan fields."""

    if not isinstance(raw, dict):
        raise ImportFailure("inspect_invalid")
    api_version = raw.get("api_version")
    if type(api_version) is not int:
        raise ImportFailure("inspect_invalid")
    if api_version != API_VERSION:
        raise ImportFailure("unsupported_api")

    host = raw.get("host")
    if not isinstance(host, str):
        raise ImportFailure("inspect_invalid")
    if host != LOOPBACK_HOST:
        raise ImportFailure("instance_mismatch")
    port = raw.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ImportFailure("inspect_invalid")
    if _key(raw.get("server_id"), "inspect_invalid", limit=MAX_KEY_CHARS) != server_id:
        raise ImportFailure("instance_mismatch")

    library = raw.get("library")
    if not isinstance(library, dict):
        raise ImportFailure("inspect_invalid")
    if library.get("type") != "user":
        raise ImportFailure("unsupported_library")
    library_id = _uint(library.get("id"), "inspect_invalid")

    item = raw.get("item")
    attachment = raw.get("attachment")
    if not isinstance(item, dict) or not isinstance(attachment, dict):
        raise ImportFailure("inspect_invalid")
    if _key(item.get("key"), "inspect_invalid") != item_key:
        raise ImportFailure("relationship_mismatch")
    if _key(attachment.get("key"), "inspect_invalid") != attachment_key:
        raise ImportFailure("relationship_mismatch")
    if _key(attachment.get("parent_key"), "inspect_invalid") != item_key:
        raise ImportFailure("relationship_mismatch")

    item_version = _uint(item.get("version"), "inspect_invalid")
    item_type = _text(item.get("item_type"), "inspect_invalid")
    attachment_version = _uint(attachment.get("version"), "inspect_invalid")
    link_mode = attachment.get("link_mode")
    if not isinstance(link_mode, str) or not link_mode:
        raise ImportFailure("inspect_invalid")
    if link_mode == "linked_url":
        raise ImportFailure("linked_url_rejected")
    if link_mode not in LINK_MODES:
        raise ImportFailure("unsupported_attachment")
    content_type = attachment.get("content_type")
    if content_type is not None:
        content_type = _text(content_type, "inspect_invalid")

    return {
        "instance": {
            "api_version": API_VERSION,
            "host": LOOPBACK_HOST,
            "port": port,
            "server_id": server_id,
        },
        "library": {"type": "user", "id": library_id},
        "item": {"key": item_key, "version": item_version, "item_type": item_type},
        "attachment": {
            "key": attachment_key,
            "version": attachment_version,
            "parent_key": item_key,
            "link_mode": link_mode,
            "content_type": content_type,
        },
    }


def _inspect(
    client: object, server_id: str, item_key: str, attachment_key: str
) -> dict:
    try:
        raw = client.inspect(server_id, item_key, attachment_key)  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - untrusted client boundary
        raise ImportFailure("inspect_failed") from exc
    return _project_relationship(raw, server_id, item_key, attachment_key)


def _locator(client: object, server_id: str, attachment_key: str) -> tuple[str, str]:
    try:
        raw = client.file_location(server_id, attachment_key)  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - untrusted client boundary
        raise ImportFailure("locator_failed") from exc
    if not isinstance(raw, str):
        raise ImportFailure("locator_invalid")
    return raw, _parse_file_url(raw)


def _recheck_relationship(
    client: object,
    admitted: _Admitted,
    plan: dict,
    server_id: str,
    item_key: str,
    attachment_key: str,
) -> None:
    relationship = _inspect(client, server_id, item_key, attachment_key)
    _, locator_path = _locator(client, server_id, attachment_key)
    if any(
        relationship[key] != plan[key]
        for key in ("instance", "library", "item", "attachment")
    ):
        raise ImportFailure("plan_changed")
    if locator_path != plan["locator"]["path"] or locator_path != admitted.source:
        raise ImportFailure("plan_changed")


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


def _layout(source_name: str) -> dict:
    return {
        "attachment": f"{ATTACHMENT_DIR}/{source_name}",
        "backup": f"{BACKUP_DIR}/{source_name}",
        "restore": f"{RESTORE_DIR}/{source_name}",
        "intent": INTENT_NAME,
        "receipt": RECEIPT_NAME,
        "directories": list(DIRS),
    }


def _binding(plan: dict) -> dict:
    return {
        "role": plan["role"],
        "link_mode": plan["attachment"]["link_mode"],
        "item_version": plan["item"]["version"],
        "attachment_version": plan["attachment"]["version"],
        "source_name": plan["source"]["name"],
    }


@dataclasses.dataclass(frozen=True)
class _Plan:
    value: dict
    sha256: str
    root_info: os.stat_result


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _build_plan(
    client: object,
    server_id: str,
    item_key: str,
    attachment_key: str,
    admitted: _Admitted,
) -> _Plan:
    relationship = _inspect(client, server_id, item_key, attachment_key)
    raw_locator, locator_path = _locator(client, server_id, attachment_key)
    if locator_path != admitted.source:
        raise ImportFailure("locator_mismatch")
    measurement = _measure_source(admitted.source)
    root_info = _verify_directory(admitted.output_root, "output_error")

    plan = {
        "kind": PLAN_KIND,
        "schema_version": SCHEMA_VERSION,
        **relationship,
        "locator": {
            "url": raw_locator,
            "path": locator_path,
            "matches_source": True,
        },
        "role": admitted.role,
        "source": {
            "path": admitted.source,
            "name": admitted.source_name,
            "bytes": measurement["bytes"],
            "sha256": measurement["sha256"],
            "identity": measurement["identity"],
        },
        "output_root": {
            "path": admitted.output_root,
            "identity": _directory_identity(root_info),
        },
        "package": {
            "name": admitted.name,
            "path": _path_module().join(admitted.output_root, admitted.name),
            "must_not_exist": True,
        },
        "layout": _layout(admitted.source_name),
    }
    return _Plan(plan, _digest(_canonical(plan)), root_info)


def freeze(
    client: object,
    server_id: str,
    item_key: str,
    attachment_key: str,
    source: str,
    output_root: str,
    name: str,
    role: str,
) -> dict:
    """Build and return the exact deterministic plan without any local write."""

    admitted = _admit_arguments(
        client,
        server_id,
        item_key,
        attachment_key,
        source,
        output_root,
        name,
        role,
    )
    built = _build_plan(client, server_id, item_key, attachment_key, admitted)
    if os.path.lexists(built.value["package"]["path"]):
        raise ImportFailure("output_error")
    return {
        "kind": PLAN_KIND,
        "plan_sha256": built.sha256,
        "plan": built.value,
    }


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


def _open_new_file(path: str):
    return open(path, "xb", buffering=0)


def _write_record(
    package_path: str, name: str, value: dict, *, partial: bool
) -> bytes:
    payload = _canonical(value)
    if len(payload) > MAX_JSON_BYTES:
        raise ImportFailure("output_error", partial=partial)
    path = _path_module().join(package_path, name)
    try:
        _verify_directory(package_path, "output_error")
    except ImportFailure as exc:
        raise (_as_partial(exc) if partial else exc) from None
    try:
        stream = _open_new_file(path)
    except (OSError, ValueError) as exc:
        raise ImportFailure("output_error", partial=partial) from exc
    try:
        _write_chunk(stream, payload, partial=partial)
        try:
            stream.flush()
            os.fsync(stream.fileno())
        except (OSError, ValueError) as exc:
            raise ImportFailure("output_error", partial=partial) from exc
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    if _read_bytes(path, MAX_JSON_BYTES, "output_error") != payload:
        raise ImportFailure("output_error", partial=partial)
    return payload


def _copy_new(
    source_path: str,
    destination_path: str,
    *,
    expected: dict,
    code: str,
    drift: str | None = None,
    identity: dict | None = None,
    partial: bool,
    check_parent: bool = False,
) -> dict:
    """Stream one plain file into a new exclusive destination and fsync it.

    The read stream must match ``expected``; the caller verifies the new
    destination from disk at its stage boundary. The destination parent must
    still be a real directory chain before the exclusive file is created.
    """

    try:
        _verify_directory(
            _path_module().dirname(destination_path), "output_error"
        )
    except ImportFailure as exc:
        raise (_as_partial(exc) if partial else exc) from None
    try:
        sink = _open_new_file(destination_path)
    except (OSError, ValueError) as exc:
        raise ImportFailure("output_error", partial=partial) from exc
    try:
        measured = _walk(
            source_path,
            code=code,
            drift=drift,
            identity=identity,
            sink=sink,
            partial=partial,
            check_parent=check_parent,
        )
        try:
            sink.flush()
            os.fsync(sink.fileno())
        except (OSError, ValueError) as exc:
            raise ImportFailure("output_error", partial=partial) from exc
    finally:
        try:
            sink.close()
        except (OSError, ValueError):
            pass
    if (
        measured["bytes"] != expected["bytes"]
        or measured["sha256"] != expected["sha256"]
    ):
        raise ImportFailure(
            drift if identity is not None else "output_error", partial=partial
        )


def _check_layout(
    package_path: str,
    name: str,
    *,
    include: frozenset[str] | set[str],
    receipt: bool = False,
    partial: bool,
) -> None:
    """Require the fixed layout, exactly the given files, and nothing else."""

    expected_root = {*DIRS, INTENT_NAME}
    if receipt:
        expected_root.add(RECEIPT_NAME)
    try:
        root_names = set(os.listdir(package_path))
    except OSError as exc:
        raise ImportFailure("output_error", partial=partial) from exc
    if root_names != expected_root:
        raise ImportFailure("output_error", partial=partial)
    for entry in sorted(expected_root - set(DIRS)):
        _plain(_path_module().join(package_path, entry), "output_error")
    for directory in DIRS:
        directory_path = _path_module().join(package_path, directory)
        try:
            _files._directory_stat(directory_path)
            names = set(os.listdir(directory_path))
        except (_files.PathUsageError, OSError, ValueError) as exc:
            raise ImportFailure("output_error", partial=partial) from exc
        expected_names = {name} if directory in include else set()
        if names != expected_names:
            raise ImportFailure("output_error", partial=partial)
        for entry in names:
            _plain(_path_module().join(directory_path, entry), "output_error")


def _intent_record(
    plan: dict,
    plan_sha256: str,
    approval_sha256: str,
    package_path: str,
    package_identity: dict,
) -> dict:
    return {
        "kind": INTENT_KIND,
        "schema_version": SCHEMA_VERSION,
        "state": "claimed",
        "plan_sha256": plan_sha256,
        "approval_sha256": approval_sha256,
        "output_root": plan["output_root"],
        "package": {"path": package_path, "identity": package_identity},
        "plan": plan,
    }


def _receipt_record(
    plan: dict,
    plan_sha256: str,
    approval_sha256: str,
    package_path: str,
    package_identity: dict,
    intent_bytes: bytes,
) -> dict:
    source = plan["source"]
    common = {"bytes": source["bytes"], "sha256": source["sha256"]}
    return {
        "kind": RECEIPT_KIND,
        "schema_version": SCHEMA_VERSION,
        "status": "complete",
        "plan_sha256": plan_sha256,
        "approval_sha256": approval_sha256,
        "package": {"path": package_path, "identity": package_identity},
        "binding": _binding(plan),
        "files": [
            {"kind": kind, "path": plan["layout"][kind], **common}
            for kind in DIRS
        ]
        + [
            {
                "kind": INTENT_NAME,
                "path": INTENT_NAME,
                "bytes": len(intent_bytes),
                "sha256": _digest(intent_bytes),
            },
        ],
    }


def _as_partial(exc: ImportFailure) -> ImportFailure:
    if exc.partial:
        return exc
    return ImportFailure(exc.code, partial=True, evidence=exc.evidence)


def _apply_reserved(
    client: object,
    server_id: str,
    item_key: str,
    attachment_key: str,
    admitted: _Admitted,
    built: _Plan,
    approval_sha256: str,
    package_path: str,
    package_info: os.stat_result,
) -> dict:
    plan = built.value
    partial = True
    package_identity = _directory_identity(package_info)
    expected = {
        "bytes": plan["source"]["bytes"],
        "sha256": plan["source"]["sha256"],
    }
    source_name = plan["source"]["name"]
    join = _path_module().join

    def require_authority() -> None:
        current_root = _verify_directory(admitted.output_root, "output_error")
        if not os.path.samestat(built.root_info, current_root):
            raise ImportFailure("output_error", partial=partial)
        try:
            current_package = _files._directory_stat(package_path)
        except (_files.PathUsageError, OSError, ValueError) as exc:
            raise ImportFailure("output_error", partial=partial) from exc
        if not os.path.samestat(package_info, current_package):
            raise ImportFailure("output_error", partial=partial)

    try:
        for directory in DIRS:
            try:
                os.mkdir(join(package_path, directory))
            except (OSError, ValueError) as exc:
                raise ImportFailure("output_error", partial=partial) from exc
        require_authority()

        intent = _intent_record(
            plan, built.sha256, approval_sha256, package_path, package_identity
        )
        intent_bytes = _write_record(
            package_path, INTENT_NAME, intent, partial=partial
        )
        _check_layout(package_path, source_name, include=frozenset(), partial=partial)

        require_authority()
        backup_path = join(package_path, plan["layout"][BACKUP_DIR])
        _copy_new(
            admitted.source,
            backup_path,
            expected=expected,
            code="source_error",
            drift="plan_changed",
            identity=plan["source"]["identity"],
            partial=partial,
            check_parent=True,
        )
        _check_layout(
            package_path, source_name, include={BACKUP_DIR}, partial=partial
        )

        require_authority()
        restore_path = join(package_path, plan["layout"][RESTORE_DIR])
        _copy_new(
            backup_path,
            restore_path,
            expected=expected,
            code="output_error",
            partial=partial,
        )
        _check_layout(
            package_path,
            source_name,
            include={BACKUP_DIR, RESTORE_DIR},
            partial=partial,
        )

        # Recheck every external and local precondition immediately before
        # the one target creation. Any drift withholds the target.
        _recheck_relationship(
            client, admitted, plan, server_id, item_key, attachment_key
        )
        source_now = _measure_source(admitted.source)
        if (
            source_now["bytes"] != plan["source"]["bytes"]
            or source_now["sha256"] != plan["source"]["sha256"]
            or source_now["identity"] != plan["source"]["identity"]
        ):
            raise ImportFailure("plan_changed", partial=partial)
        # Confirm the root, package, and subdirectories are still real
        # directories before any copy is read back, so a drifted alias is
        # rejected rather than opened through the recorded path.
        require_authority()
        _check_layout(
            package_path,
            source_name,
            include={BACKUP_DIR, RESTORE_DIR},
            partial=partial,
        )
        _recheck_file(backup_path, expected)
        _recheck_file(restore_path, expected)
        if (
            _read_bytes(
                join(package_path, INTENT_NAME), MAX_JSON_BYTES, "output_error"
            )
            != intent_bytes
        ):
            raise ImportFailure("output_error", partial=partial)

        target_path = join(package_path, plan["layout"][ATTACHMENT_DIR])
        _copy_new(
            admitted.source,
            target_path,
            expected=expected,
            code="source_error",
            drift="plan_changed",
            identity=plan["source"]["identity"],
            partial=partial,
            check_parent=True,
        )
        for published in (target_path, backup_path, restore_path):
            _recheck_file(published, expected)
        _check_layout(
            package_path, source_name, include=set(DIRS), partial=partial
        )

        receipt = _receipt_record(
            plan,
            built.sha256,
            approval_sha256,
            package_path,
            package_identity,
            intent_bytes,
        )
        receipt_bytes = _write_record(
            package_path, RECEIPT_NAME, receipt, partial=partial
        )
        _check_layout(
            package_path,
            source_name,
            include=set(DIRS),
            receipt=True,
            partial=partial,
        )
    except ImportFailure as exc:
        raise _as_partial(exc) from None
    except (OSError, ValueError) as exc:
        raise ImportFailure("output_error", partial=partial) from exc

    return {
        "status": "complete",
        "plan_sha256": built.sha256,
        "approval_sha256": approval_sha256,
        "package": {"path": package_path, "identity": package_identity},
        "binding": _binding(plan),
        "files": receipt["files"],
        "receipt_sha256": _digest(receipt_bytes),
        "source_name": source_name,
    }


def apply(
    client: object,
    server_id: str,
    item_key: str,
    attachment_key: str,
    source: str,
    output_root: str,
    name: str,
    role: str,
    approval_sha256: str,
) -> dict:
    """Reserve one new package and publish one approved attachment import."""

    admitted = _admit_arguments(
        client,
        server_id,
        item_key,
        attachment_key,
        source,
        output_root,
        name,
        role,
    )
    approval = _hex(approval_sha256, "usage_error")
    _require_intake_authority(admitted)

    built = _build_plan(client, server_id, item_key, attachment_key, admitted)
    if built.sha256 != approval:
        raise ImportFailure("plan_changed")

    package_path = built.value["package"]["path"]
    root_now = _verify_directory(admitted.output_root, "output_error")
    if not os.path.samestat(built.root_info, root_now):
        raise ImportFailure("output_error")

    try:
        os.mkdir(package_path)
    except FileExistsError as exc:
        raise ImportFailure("output_error") from exc
    except (OSError, ValueError) as exc:
        raise ImportFailure("output_error") from exc
    try:
        package_info = _files._directory_stat(package_path)
    except (_files.PathUsageError, OSError, ValueError) as exc:
        raise ImportFailure("output_error", partial=True) from exc
    if package_info.st_ino == 0:
        raise ImportFailure("output_error", partial=True)

    return _apply_reserved(
        client,
        server_id,
        item_key,
        attachment_key,
        admitted,
        built,
        approval,
        package_path,
        package_info,
    )


# ---------------------------------------------------------------------------
# Read-only verification
# ---------------------------------------------------------------------------


def _state_plan(plan: object, expected_root: str, expected_name: str) -> None:
    """Validate only the persisted fields used as paths, names, or approvals."""

    code = "intent_invalid"
    if not isinstance(plan, dict) or plan.get("kind") != PLAN_KIND:
        raise ImportFailure(code)
    if _uint(plan.get("schema_version"), code) != SCHEMA_VERSION:
        raise ImportFailure(code)
    source = plan.get("source")
    root = plan.get("output_root")
    package = plan.get("package")
    item = plan.get("item")
    attachment = plan.get("attachment")
    if not all(
        isinstance(value, dict)
        for value in (source, root, package, item, attachment)
    ):
        raise ImportFailure(code)

    source_path = source.get("path")
    if not isinstance(source_path, str) or (
        _normalize_absolute(source_path, allow_root=False, code=code) != source_path
    ):
        raise ImportFailure(code)
    source_name = _child(source.get("name"), code)
    if _path_module().basename(source_path) != source_name:
        raise ImportFailure(code)
    if _uint(source.get("bytes"), code) > MAX_ATTACHMENT_BYTES:
        raise ImportFailure(code)
    _hex(source.get("sha256"), code)

    root_path = root.get("path")
    if not isinstance(root_path, str) or (
        _normalize_absolute(root_path, allow_root=True, code=code) != expected_root
    ):
        raise ImportFailure(code)
    root_identity = root.get("identity")
    if not isinstance(root_identity, dict):
        raise ImportFailure(code)
    _uint(root_identity.get("dev"), code)
    if _uint(root_identity.get("ino"), code) == 0:
        raise ImportFailure(code)

    if _child(package.get("name"), code) != expected_name:
        raise ImportFailure(code)
    package_path = package.get("path")
    expected_package = _path_module().join(root_path, expected_name)
    if not isinstance(package_path, str) or (
        _normalize_absolute(package_path, allow_root=False, code=code)
        != expected_package
    ):
        raise ImportFailure(code)
    if package.get("must_not_exist") is not True:
        raise ImportFailure(code)
    if plan.get("layout") != _layout(source_name):
        raise ImportFailure(code)

    role = plan.get("role")
    if not isinstance(role, str) or role not in ROLES:
        raise ImportFailure(code)
    _uint(item.get("version"), code)
    _uint(attachment.get("version"), code)
    link_mode = attachment.get("link_mode")
    if not isinstance(link_mode, str) or link_mode not in LINK_MODES:
        raise ImportFailure(code)


def _observe(path: str, expected: dict) -> dict:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {"present": False, "bytes": None, "sha256": None, "state": "missing"}
    except (OSError, ValueError):
        return {"present": False, "bytes": None, "sha256": None, "state": "invalid"}
    try:
        _files._plain_file_stat(info)
    except _files.InputUnreadable:
        return {"present": True, "bytes": None, "sha256": None, "state": "invalid"}
    try:
        measured = _walk(path, code="output_error")
    except ImportFailure:
        return {"present": True, "bytes": None, "sha256": None, "state": "invalid"}
    ok = (
        measured["bytes"] == expected["bytes"]
        and measured["sha256"] == expected["sha256"]
    )
    return {
        "present": True,
        "bytes": measured["bytes"],
        "sha256": measured["sha256"],
        "state": "ok" if ok else "mismatch",
    }


def _evidence(kind: str, path: str, expected: dict, observed: dict) -> dict:
    return {
        "kind": kind,
        "path": path,
        "expected_bytes": expected["bytes"],
        "expected_sha256": expected["sha256"],
        "actual_bytes": observed["bytes"],
        "actual_sha256": observed["sha256"],
        "ok": observed["state"] == "ok",
    }


@dataclasses.dataclass(frozen=True)
class _Audit:
    """The outcome of one read-only package audit."""

    status: str
    reason: str | None
    plan: dict | None
    plan_sha256: str | None
    identity: dict | None
    files: list[dict]


def _audit_package(
    root_path: str, package_name: str, root_info: os.stat_result | None = None
) -> _Audit:
    """Audit one package from disk without writing or contacting any service.

    ``root_info`` is a root identity the caller already verified with
    ``_verify_directory``. Supplying it skips the root existence probe and
    duplicate ancestor/volume checks, so an unsafe root is rejected before any
    path below it is touched.
    """

    package_path = _path_module().join(root_path, package_name)

    def result(
        status: str,
        reason: str | None,
        *,
        plan: dict | None = None,
        plan_sha256: str | None = None,
        identity: dict | None = None,
        files: list[dict] | None = None,
    ) -> _Audit:
        return _Audit(
            status=status,
            reason=reason,
            plan=plan,
            plan_sha256=plan_sha256,
            identity=identity,
            files=[] if files is None else files,
        )

    if root_info is None:
        if not os.path.lexists(root_path):
            return result("incomplete", "root_missing")
        try:
            root_info = _verify_directory(root_path, "output_error")
        except ImportFailure:
            return result("inconsistent", "root_invalid")

    if not os.path.lexists(package_path):
        return result("incomplete", "package_missing")
    try:
        package_info = _files._directory_stat(package_path)
    except (_files.PathUsageError, OSError, ValueError):
        return result("inconsistent", "package_invalid")
    if package_info.st_ino == 0:
        return result("inconsistent", "package_invalid")
    identity = _directory_identity(package_info)

    try:
        root_names = set(os.listdir(package_path))
    except OSError:
        return result("inconsistent", "package_invalid", identity=identity)
    if not root_names <= {*DIRS, INTENT_NAME, RECEIPT_NAME}:
        return result("inconsistent", "layout_invalid", identity=identity)
    receipt_present = RECEIPT_NAME in root_names
    if INTENT_NAME not in root_names:
        return result(
            "inconsistent" if receipt_present else "incomplete",
            "intent_missing",
            identity=identity,
        )

    try:
        intent_bytes, intent = _read_json(
            _path_module().join(package_path, INTENT_NAME), "intent_invalid"
        )
    except ImportFailure:
        return result("inconsistent", "intent_invalid", identity=identity)
    plan = intent.get("plan")
    try:
        _state_plan(plan, root_path, package_name)
    except ImportFailure:
        return result("inconsistent", "intent_invalid", identity=identity)
    plan_sha256 = _digest(_canonical(plan))

    def final(status: str, reason: str | None, found: list[dict]) -> _Audit:
        return result(
            status, reason, plan_sha256=plan_sha256, identity=identity, files=found
        )

    if intent.get("package") != {"path": package_path, "identity": identity}:
        return final("inconsistent", "package_changed", [])
    if (
        _canonical(intent) != intent_bytes
        or intent_bytes
        != _canonical(
            _intent_record(plan, plan_sha256, plan_sha256, package_path, identity)
        )
    ):
        return final("inconsistent", "intent_invalid", [])
    if not _matches_directory(root_info, plan["output_root"]["identity"]):
        return final("inconsistent", "root_changed", [])

    source = plan["source"]
    source_name = source["name"]
    expected = {"bytes": source["bytes"], "sha256": source["sha256"]}
    layout = plan["layout"]
    files: list[dict] = []
    missing = False
    absent = {"present": False, "bytes": None, "sha256": None, "state": "missing"}

    for kind in DIRS:
        directory_path = _path_module().join(package_path, kind)
        if not os.path.lexists(directory_path):
            files.append(_evidence(kind, layout[kind], expected, absent))
            missing = True
            continue
        try:
            _files._directory_stat(directory_path)
            names = set(os.listdir(directory_path))
        except (_files.PathUsageError, OSError, ValueError):
            return final("inconsistent", "layout_invalid", files)
        if names not in (set(), {source_name}):
            return final("inconsistent", "layout_invalid", files)
        if not names:
            files.append(_evidence(kind, layout[kind], expected, absent))
            missing = True
            continue
        observed = _observe(
            _path_module().join(directory_path, source_name), expected
        )
        files.append(_evidence(kind, layout[kind], expected, observed))
        if observed["state"] in ("invalid", "mismatch"):
            return final(
                "inconsistent",
                "file_invalid" if observed["state"] == "invalid" else "file_mismatch",
                files,
            )
        if observed["state"] == "missing":
            missing = True

    if receipt_present and missing:
        return final("inconsistent", "receipt_incomplete", files)
    if not receipt_present:
        return final(
            "incomplete", "file_missing" if missing else "receipt_missing", files
        )

    try:
        receipt_bytes, receipt = _read_json(
            _path_module().join(package_path, RECEIPT_NAME), "receipt_invalid"
        )
    except ImportFailure:
        return final("inconsistent", "receipt_invalid", files)
    if (
        _canonical(receipt) != receipt_bytes
        or receipt_bytes
        != _canonical(
            _receipt_record(
                plan, plan_sha256, plan_sha256, package_path, identity, intent_bytes
            )
        )
    ):
        return final("inconsistent", "receipt_invalid", files)
    return result(
        "complete",
        None,
        plan=plan,
        plan_sha256=plan_sha256,
        identity=identity,
        files=files,
    )


def verify(output_root: str, name: str) -> dict:
    """Audit one package from disk without writing or contacting any service."""

    root_path = _normalize_absolute(output_root, allow_root=True, code="usage_error")
    package_name = _child(name, "usage_error")
    audit = _audit_package(root_path, package_name)
    return {
        "status": audit.status,
        "reason": audit.reason,
        "plan_sha256": audit.plan_sha256,
        "approval_sha256": audit.plan_sha256,
        "package": {
            "path": _path_module().join(root_path, package_name),
            "identity": audit.identity,
        },
        "files": audit.files,
    }


def _review_projection(
    plan: dict, package_path: str, package_name: str, plan_sha256: str
) -> dict:
    """Validate and project only the verified plan fields a reviewer needs."""

    code = "package_unverified"
    instance = plan.get("instance")
    library = plan.get("library")
    item = plan.get("item")
    attachment = plan.get("attachment")
    source = plan.get("source")
    if not all(
        isinstance(value, dict)
        for value in (instance, library, item, attachment, source)
    ):
        raise ImportFailure(code)

    if _uint(instance.get("api_version"), code) != API_VERSION:
        raise ImportFailure(code)
    host = instance.get("host")
    if not isinstance(host, str) or host != LOOPBACK_HOST:
        raise ImportFailure(code)
    port = _uint(instance.get("port"), code)
    if not 1 <= port <= 65535:
        raise ImportFailure(code)
    server_id = _key(instance.get("server_id"), code)

    if library.get("type") != "user":
        raise ImportFailure(code)
    library_id = _uint(library.get("id"), code)

    item_key = _key(item.get("key"), code)
    item_version = _uint(item.get("version"), code)
    attachment_key = _key(attachment.get("key"), code)
    parent_key = _key(attachment.get("parent_key"), code)
    attachment_version = _uint(attachment.get("version"), code)
    if parent_key != item_key or attachment_key == item_key:
        raise ImportFailure(code)

    role = plan.get("role")
    if not isinstance(role, str) or role not in ROLES:
        raise ImportFailure(code)
    source_bytes = _uint(source.get("bytes"), code)
    if source_bytes > MAX_ATTACHMENT_BYTES:
        raise ImportFailure(code)
    source_sha256 = _hex(source.get("sha256"), code)

    return {
        "package": {"name": package_name, "path": package_path},
        "plan_sha256": plan_sha256,
        "instance": {"server_id": server_id},
        "library": {"type": "user", "id": library_id},
        "item": {"key": item_key, "version": item_version},
        "attachment": {
            "key": attachment_key,
            "parent_key": parent_key,
            "version": attachment_version,
        },
        "role": role,
        "source": {"bytes": source_bytes, "sha256": source_sha256},
    }


def _audit_for_review(output_root: str, name: str) -> tuple[dict, dict]:
    """Verify one package once and return its projection and verified plan.

    The selected root is checked as a local directory before any path below it
    is probed, so a reparse-point ancestor or remote volume fails before the
    package path is touched. A single read-only audit then returns the plan
    whose intent bytes it verified; this helper never re-reads the intent
    record and never opens the original source file.
    """

    root_path = _normalize_absolute(output_root, allow_root=True, code="usage_error")
    package_name = _child(name, "usage_error")
    try:
        root_info = _verify_directory(root_path, "package_unverified")
    except ImportFailure:
        raise ImportFailure("package_unverified") from None
    try:
        audit = _audit_package(root_path, package_name, root_info=root_info)
    except ImportFailure:
        raise ImportFailure("package_unverified") from None
    if audit.status != "complete" or audit.plan is None or audit.plan_sha256 is None:
        raise ImportFailure("package_unverified")
    projection = _review_projection(
        audit.plan,
        _path_module().join(root_path, package_name),
        package_name,
        audit.plan_sha256,
    )
    return projection, audit.plan


def verify_for_review(output_root: str, name: str) -> dict:
    """Project one fully verified package without reopening or reading inputs.

    Argument faults raise ``usage_error``; every incomplete, inconsistent, or
    unprojectable package raises ``package_unverified``.
    """

    projection, _ = _audit_for_review(output_root, name)
    return projection


def _verify_intake_package(output_root: str, name: str) -> dict:
    """Project one complete package plus the verified payload location.

    This is the shared read-only helper used by the P2 intake gateway. It runs
    the same single audit and projection as :func:`verify_for_review` and then
    validates the fixed layout to return the source name and the already
    verified ``attachment/<source_name>`` payload path. The P0 review output
    contract is unchanged.
    """

    projection, plan = _audit_for_review(output_root, name)
    package_path = projection["package"]["path"]
    source_name = _child(plan["source"]["name"], "package_unverified")
    if plan.get("layout") != _layout(source_name):
        raise ImportFailure("package_unverified")
    payload_path = _path_module().join(package_path, ATTACHMENT_DIR, source_name)
    projection["source_name"] = source_name
    projection["payload_path"] = payload_path
    projection["payload"] = {
        "path": payload_path,
        "name": source_name,
        "bytes": projection["source"]["bytes"],
        "sha256": projection["source"]["sha256"],
    }
    return projection
