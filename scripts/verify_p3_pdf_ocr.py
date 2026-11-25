#!/usr/bin/env python3
"""Generate ``rla-paper-pages-v1`` JSON from one explicitly selected PDF.

This repository engineering entry point is the narrow Windows x64 realization
of the P3 real-parser boundary. It reads one ordinary PDF below the repository
``.tools`` directory together with an independently declared page count, asks
the fixed local PDFium/Tesseract toolchain for per-page text, and writes one
strict page-text document to stdout. A compact, path-free machine record is
written to stderr. The script writes no page-text artifact and never writes the
selected PDF or the supplied model; the caller saves stdout to a new file.

The selected PDF is never passed to a native parser as a path. The bytes are
read once through a bounded, identity-checked file read, hashed, and copied to
one short-lived worker process per page through bounded stdin. The worker sees
only those bytes, uses PDFium for the raw page, and optionally uses a fixed
English Tesseract model for a full-page scan image. When OCR is enabled, the
verified model bytes are written once to a new private directory below
``.tools`` and only that fixed snapshot is given to workers. The original model
is never written and no worker reopens the caller's model path. The snapshot
is removed best-effort at the end. ``.tools`` must remain a trusted, isolated
directory: the snapshot and its recheck reduce accidental drift, but are not a
sandbox against another process with write access racing those files.

A parent wall-clock limit covers the worker's remaining spawn budget and its
run. A worker that stops responding is killed and reaped through one cleanup
path; that page is recorded as ``timeout`` and later pages may continue. If the
whole-batch limit expires, no page text is delivered on stdout.

The script deliberately recognizes only a narrow synthetic acceptance shape:

* a single-column digital page with visible text and no active image;
* a page with no content objects, no annotations, and an all-white render;
* a scan page whose only active content is a full-page image, optionally OCRed
  at 300 DPI with the explicitly supplied fixed ``eng`` model.

An optional ``--layout`` manifest names physical pages and gives each one a
PDF canvas bbox, a vertical column cut, and header/footer cut lines. Only those
pages use the explicit four-region rules, in the fixed order header, left,
right, footer. A layout page passes only when every active text object and
every non-whitespace character lies completely and uniquely in one region,
full-page/object/region non-whitespace character multisets agree, and each
region can be reconstructed in reading order from char geometry. Inert LINK
annotations with no border, color or drawing are allowed; any other annotation
is a page gap. Pages that cannot be proved are ``failed``/``unsupported`` and
later pages continue. Without ``--layout`` the original behavior is unchanged.

Invisible text, mixed text and image, vector-only pages, rotated pages,
obvious side-by-side text blocks, unsupported object types, and annotated
or non-white empty pages fail conservatively. Side-by-side detection compares
only same-row boxes and requires a consistent split across at least two rows;
a full-width heading does not hide the columns. Empty OCR output is a failure,
never ``blank``. Page numbers are always physical numbers from the PDF.

Run only on Windows x64 CPython 3.14.10 with ``-I -B`` and the fixed tool
environment. All limits, including the stricter engineering caps, the
text-box layout budget, and the optional per-page character cap, are listed in
``--help``. Exit codes are ``0`` for complete page text, ``1`` for usable
partial page text, ``2`` for usage, ``3`` for a precondition failure, and
``4`` when stdout cannot be delivered.
"""

from __future__ import annotations

import argparse
import ctypes
import dataclasses
import datetime
import hashlib
import json
import math
import os
import re
import stat
import struct
import subprocess
import sys
import sysconfig
import tempfile
import time
from typing import Any

# ---------------------------------------------------------------------------
# Contract and engineering limits
# ---------------------------------------------------------------------------

_SCHEMA = "rla-paper-pages-v1"
_PARSER_NAME = "rla-p3-pdf-ocr"
_PAGE_STATUSES = frozenset({"ok", "blank", "truncated", "failed"})
_PAGE_REASONS = frozenset(
    {
        "corrupt",
        "encrypted",
        "no_text_layer",
        "parse_error",
        "timeout",
        "unsupported",
    }
)

MAX_PDF_BYTES = 32 * 1024 * 1024
MAX_PAGES = 100
MAX_PAGE_TEXT_CHARS = 100_000
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_RENDER_PIXELS = 20_000_000
MAX_PAGE_OBJECTS = 50_000
MAX_TEXT_BOXES = 2_000
MAX_TEXT_UNITS = 2_000_000
MAX_WORKER_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_META_CHARS = 128

MAX_LAYOUT_BYTES = 64 * 1024
MAX_LAYOUT_COORDINATE = 10_000_000.0
MAX_LAYOUT_ANNOTATIONS = 1_000
MAX_LAYOUT_AP_BYTES = 64 * 1024
MAX_LAYOUT_LINES = 2_000
MAX_LAYOUT_PATHS = 1_000
MAX_LAYOUT_GEOMETRY_STEPS = 20_000_000
LAYOUT_EPSILON = 1e-6

_READ_CHUNK = 1024 * 1024
_PDF_SIGNATURE = b"%PDF-"
_REPARSE_POINT = 0x400
_OFFLINE_ATTRIBUTE = 0x1000
_DRIVE_FIXED = 3

_OCR_LANGUAGE = "eng"
_OCR_DPI = 300
_OCR_MODEL_FILE = "eng.traineddata"
_OCR_MODEL_TAG = "tessdata_fast-4.0.0"
_OCR_MODEL_COMMIT = "b893ed3917f4eb4f3f08a79b1b58fe95097a7473"
_OCR_MODEL_SHA256 = (
    "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
)
_OCR_MODEL_BYTES = 4_113_088
_MODEL_READ_TIMEOUT_NS = 30_000_000_000

_DEFAULT_PAGE_TIMEOUT_SECONDS = 60.0
_DEFAULT_BATCH_TIMEOUT_SECONDS = 600.0
_DEFAULT_MAX_PAGE_CHARS = MAX_PAGE_TEXT_CHARS
_MIN_TIMEOUT_SECONDS = 0.001
_MAX_PAGE_TIMEOUT_SECONDS = 600.0
_MAX_BATCH_TIMEOUT_SECONDS = 3600.0
_PROBE_TIMEOUT_NS = 30_000_000_000
_WORKER_CLEANUP_SECONDS = 5.0

_WORKER_FLAG = "--rla-p3-page-worker"
_WORKER_METHODS = frozenset(
    {"pdfium-text", "pdfium-layout-v1", "ocr-eng-300dpi"}
)
_REPORT_SCHEMA = "rla-p3-pdf-ocr-report-v1"
_LAYOUT_SCHEMA = "rla-p3-layout-v1"
_LAYOUT_RULE_VERSION = "rla-p3-native-layout-v1"
_LAYOUT_METHOD = "pdfium-layout-v1"
_LAYOUT_REGION_NAMES = ("header", "left", "right", "footer")

_HEX_RE = re.compile(r"[0-9a-f]{64}")
_DETAIL_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_META_RE = re.compile(r"[^0-9A-Za-z ._+@()\-]")
_INT_RE = re.compile(r"[0-9]+")
_TIMEOUT_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_VERSION_NUMBER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)+")

_WINDOWS_BAD_CHARS = frozenset('<>:"|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_MAIN_STARTED_NS = time.monotonic_ns()


# ---------------------------------------------------------------------------
# Failures, report, and fixed metadata
# ---------------------------------------------------------------------------


class _Failure(Exception):
    """A fixed precondition diagnostic that prevents stdout delivery."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _BatchTimeout(Exception):
    """The whole-batch wall-clock limit expired."""


class _OutputFailure(Exception):
    """Stdout delivery failed."""


class _WorkerFatal(Exception):
    """A fixed, path-free failure detected inside a worker."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _PageIssue(Exception):
    """One page cannot be represented under the narrow acceptance rules."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason if reason in _PAGE_REASONS else "parse_error"
        self.detail = detail if _safe_detail(detail) else None


@dataclasses.dataclass(frozen=True)
class _WorkerRun:
    """One probe/page worker attempt, already reaped by the parent."""

    outcome: str  # "value", "timeout", or "error"
    detail: str | None
    batch_limited: bool
    elapsed_ms: int
    value: dict[str, Any] | None = None


def _utc_now() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


_MAIN_STARTED_UTC = _utc_now()


def _json_bytes(value: Any, *, ascii_only: bool) -> bytes:
    text = json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=ascii_only,
        separators=(",", ":"),
        sort_keys=True,
    )
    return text.encode("utf-8")


def _write_report(report: dict[str, Any]) -> None:
    payload = _json_bytes(report, ascii_only=True) + b"\n"
    try:
        sys.stderr.buffer.write(payload)
        sys.stderr.buffer.flush()
    except (AttributeError, OSError, ValueError):
        try:
            sys.stderr.write(payload.decode("ascii"))
            sys.stderr.flush()
        except (OSError, ValueError):
            pass


def _model_report(model: dict[str, Any] | None) -> dict[str, Any] | None:
    if model is None:
        return None
    return {
        "language": _OCR_LANGUAGE,
        "dpi": _OCR_DPI,
        "file": _OCR_MODEL_FILE,
        "tag": _OCR_MODEL_TAG,
        "commit": _OCR_MODEL_COMMIT,
        "sha256": _OCR_MODEL_SHA256,
        "bytes": _OCR_MODEL_BYTES,
        "verified": True,
    }


def _config_report(
    *,
    page_timeout_seconds: float,
    batch_timeout_seconds: float,
    max_page_chars: int,
    model: dict[str, Any] | None,
) -> dict[str, Any]:
    enabled = model is not None
    return {
        "pdf_bytes_max": MAX_PDF_BYTES,
        "pages_max": MAX_PAGES,
        "page_text_chars_max": max_page_chars,
        "page_text_chars_allowed_max": MAX_PAGE_TEXT_CHARS,
        "output_bytes_max": MAX_OUTPUT_BYTES,
        "render_pixels_max": MAX_RENDER_PIXELS,
        "page_objects_max": MAX_PAGE_OBJECTS,
        "text_boxes_max": MAX_TEXT_BOXES,
        "text_units_max": MAX_TEXT_UNITS,
        "page_timeout_ms": round(page_timeout_seconds * 1000),
        "probe_timeout_ms": _PROBE_TIMEOUT_NS // 1_000_000,
        "batch_timeout_ms": round(batch_timeout_seconds * 1000),
        "ocr": {
            "enabled": enabled,
            "language": _OCR_LANGUAGE,
            "dpi": _OCR_DPI if enabled else None,
            "model": _model_report(model),
        },
    }


def _new_report(
    *,
    page_timeout_seconds: float,
    batch_timeout_seconds: float,
    max_page_chars: int = _DEFAULT_MAX_PAGE_CHARS,
) -> dict[str, Any]:
    return {
        "schema": _REPORT_SCHEMA,
        "status": "failure",
        "exit_code": 3,
        "diagnostic": None,
        "time": {
            "started_utc": _MAIN_STARTED_UTC,
            "finished_utc": None,
            "elapsed_ms": None,
        },
        "input": None,
        "output": None,
        "parser": None,
        "config": _config_report(
            page_timeout_seconds=page_timeout_seconds,
            batch_timeout_seconds=batch_timeout_seconds,
            max_page_chars=max_page_chars,
            model=None,
        ),
        "tools": None,
        "model": None,
        "pages": [],
        "counts": None,
    }


def _finish_report(
    report: dict[str, Any],
    *,
    status: str,
    exit_code: int,
    diagnostic: str | None,
) -> None:
    report["status"] = status
    report["exit_code"] = exit_code
    report["diagnostic"] = diagnostic
    report["time"]["finished_utc"] = _utc_now()
    report["time"]["elapsed_ms"] = max(
        0, (time.monotonic_ns() - _MAIN_STARTED_NS) // 1_000_000
    )


def _safe_detail(value: Any) -> str | None:
    if type(value) is not str or _DETAIL_RE.fullmatch(value) is None:
        return None
    return value


def _safe_meta(value: Any, *, limit: int = MAX_META_CHARS) -> str | None:
    if type(value) is not str or value == "":
        return None
    cleaned = _META_RE.sub("-", value).strip()
    if cleaned == "":
        return None
    return cleaned[:limit]


def _version_token(value: str, *, limit: int = 24) -> str:
    token = re.sub(r"[^0-9A-Za-z._+-]", "-", value).strip(".-_+")
    return token[:limit] or "unknown"


def _version_number(value: str, *, fallback: str) -> str:
    match = _VERSION_NUMBER_RE.search(value)
    if match is None:
        return _version_token(fallback, limit=16)
    return match.group(0)[:24]


def _parser_version(tools: dict[str, str], *, ocr_enabled: bool) -> str:
    pdfium = _version_token(tools["pdfium"].split("@", 1)[0])
    pypdfium2 = _version_token(tools["pypdfium2"])
    tesseract = _version_number(tools["tesseract"], fallback=tools["tesseract"])
    tesserocr = _version_token(tools["tesserocr"])
    ocr = (
        f"{_OCR_LANGUAGE}-{_OCR_MODEL_TAG}-{_OCR_DPI}dpi"
        if ocr_enabled
        else "off"
    )
    version = (
        f"pdfium-{pdfium};pypdfium2-{pypdfium2};"
        f"tesseract-{tesseract};tesserocr-{tesserocr};ocr={ocr}"
    )
    if len(version) > MAX_META_CHARS or any(
        ord(character) < 32 or ord(character) == 127 for character in version
    ):
        version = (
            f"pdfium-{pdfium[:16]};tesseract-{tesseract[:16]};ocr={ocr}"
        )
    if len(version) > MAX_META_CHARS or any(
        ord(character) < 32 or ord(character) == 127 for character in version
    ):
        raise _Failure("metadata_invalid")
    return version


def _host_supported() -> bool:
    if os.name != "nt" or sys.platform != "win32":
        return False
    if sys.implementation.name != "cpython":
        return False
    if tuple(sys.version_info[:3]) != (3, 14, 10):
        return False
    if struct.calcsize("P") != 8:
        return False
    try:
        platform = sysconfig.get_platform()
    except (OSError, ValueError):
        return False
    return platform == "win-amd64"


def _check_deadline(deadline_ns: int) -> None:
    if time.monotonic_ns() >= deadline_ns:
        raise _BatchTimeout


# ---------------------------------------------------------------------------
# One Windows path, identity, and bounded-read layer
# ---------------------------------------------------------------------------


def _same_identity(first: os.stat_result, second: os.stat_result) -> bool:
    return (
        first.st_dev == second.st_dev
        and first.st_ino == second.st_ino
        and first.st_size == second.st_size
        and first.st_mtime_ns == second.st_mtime_ns
        and stat.S_IFMT(first.st_mode) == stat.S_IFMT(second.st_mode)
    )


def _is_reparse_point(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


def _is_offline(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & _OFFLINE_ATTRIBUTE)


def _plain_file_ok(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode)
        and not _is_reparse_point(info)
        and not _is_offline(info)
        and info.st_nlink == 1
        and info.st_ino != 0
    )


def _plain_dir_ok(info: os.stat_result) -> bool:
    return stat.S_ISDIR(info.st_mode) and not _is_reparse_point(info)


def _validate_component(part: str) -> None:
    if part == "" or part in {".", ".."}:
        raise ValueError("component")
    if len(part) > 255:
        raise ValueError("component")
    if part[-1] in ". ":
        raise ValueError("component")
    for character in part:
        if (
            ord(character) < 32
            or ord(character) == 127
            or character in _WINDOWS_BAD_CHARS
            or character in "\\/"
        ):
            raise ValueError("component")
    if part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        raise ValueError("component")


def _normalize_path(raw: str) -> tuple[str, list[str]]:
    if type(raw) is not str or raw == "" or "\x00" in raw:
        raise ValueError("path")
    if len(raw) > 1000:
        raise ValueError("path")
    if raw.startswith(("\\\\", "//")):
        raise ValueError("path")
    if not os.path.isabs(raw):
        raise ValueError("path")
    drive, tail = os.path.splitdrive(raw)
    if (
        len(drive) != 2
        or drive[1] != ":"
        or not drive[0].isalpha()
        or not (tail.startswith("\\") or tail.startswith("/"))
    ):
        raise ValueError("path")
    tail = tail.replace("/", "\\")
    parts = tail.split("\\")[1:]
    if parts and parts[-1] == "":
        parts = parts[:-1]
    if not parts:
        raise ValueError("path")
    for part in parts:
        _validate_component(part)
    return drive + "\\" + "\\".join(parts), parts


def _drive_is_fixed(path: str) -> bool:
    drive, _ = os.path.splitdrive(path)
    if len(drive) != 2 or drive[1] != ":" or not drive[0].isalpha():
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_drive_type = kernel32.GetDriveTypeW
        get_drive_type.argtypes = [ctypes.c_wchar_p]
        get_drive_type.restype = ctypes.c_uint
        return int(get_drive_type(drive + "\\")) == _DRIVE_FIXED
    except (AttributeError, OSError, ValueError):
        return False


def _is_within(path: str, parent: str) -> bool:
    normalized_path = os.path.normcase(path)
    normalized_parent = os.path.normcase(parent)
    if normalized_path == normalized_parent:
        return True
    return normalized_path.startswith(normalized_parent + "\\")


def _walk_path(
    path: str, parts: list[str], *, kind: str, code: str
) -> None:
    drive, _ = os.path.splitdrive(path)
    current = drive + "\\"
    for index, part in enumerate(parts):
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except (OSError, ValueError):
            raise _Failure(code) from None
        final = index == len(parts) - 1
        if final and kind == "file":
            if not _plain_file_ok(info):
                raise _Failure(code)
        else:
            if not _plain_dir_ok(info):
                raise _Failure(code)


def _validated_path(
    raw: str, tools_root: str, *, kind: str, code: str
) -> str:
    """Normalize and check one path below the validated .tools root."""

    try:
        path, parts = _normalize_path(raw)
        root, _ = _normalize_path(tools_root)
    except ValueError:
        raise _Failure(code) from None
    if not _is_within(path, root) or os.path.normcase(path) == os.path.normcase(
        root
    ):
        raise _Failure(code)
    if not _drive_is_fixed(path):
        raise _Failure(code)
    _walk_path(path, parts, kind=kind, code=code)
    return path


def _validated_tools_root(root: str) -> str:
    try:
        path, parts = _normalize_path(root)
    except ValueError:
        raise _Failure("tools_unavailable") from None
    _walk_path(path, parts, kind="dir", code="tools_unavailable")
    if not _drive_is_fixed(path):
        raise _Failure("tools_unavailable")
    return path


def _bounded_read(
    path: str,
    *,
    max_bytes: int,
    deadline_ns: int,
    unreadable_code: str,
    size_code: str,
    signature_code: str | None = None,
) -> tuple[bytes, str, os.stat_result]:
    """Read one plain local file once with bounded size and stable identity."""

    try:
        before = os.lstat(path)
    except (OSError, ValueError):
        raise _Failure(unreadable_code) from None
    if not _plain_file_ok(before):
        raise _Failure(unreadable_code)
    if before.st_size > max_bytes:
        raise _Failure(size_code)
    if signature_code is not None and before.st_size == 0:
        raise _Failure(signature_code)

    try:
        stream = open(path, "rb")
    except (OSError, ValueError):
        raise _Failure(unreadable_code) from None
    try:
        try:
            handle = os.fstat(stream.fileno())
        except OSError:
            raise _Failure(unreadable_code) from None
        if not _plain_file_ok(handle) or not os.path.samestat(before, handle):
            raise _Failure(unreadable_code)
        if handle.st_size > max_bytes:
            raise _Failure(size_code)

        digest = hashlib.sha256()
        chunks: list[bytes] = []
        total = 0
        first = True
        while True:
            _check_deadline(deadline_ns)
            try:
                chunk = stream.read(_READ_CHUNK)
            except (OSError, ValueError):
                raise _Failure(unreadable_code) from None
            if not chunk:
                break
            if first:
                if (
                    signature_code is not None
                    and not chunk.startswith(_PDF_SIGNATURE)
                ):
                    raise _Failure(signature_code)
                first = False
            total += len(chunk)
            if total > max_bytes:
                raise _Failure(size_code)
            digest.update(chunk)
            chunks.append(chunk)
        if signature_code is not None and first:
            raise _Failure(signature_code)

        try:
            after = os.fstat(stream.fileno())
        except OSError:
            raise _Failure(unreadable_code) from None
        if not _same_identity(handle, after):
            raise _Failure(unreadable_code)
    finally:
        try:
            stream.close()
        except OSError:
            pass

    try:
        path_after = os.lstat(path)
    except (OSError, ValueError):
        raise _Failure(unreadable_code) from None
    if not _plain_file_ok(path_after) or not _same_identity(
        handle, path_after
    ):
        raise _Failure(unreadable_code)
    if total != handle.st_size:
        raise _Failure(unreadable_code)
    return b"".join(chunks), digest.hexdigest(), handle


def _confirm_unchanged(
    path: str, before: os.stat_result, *, code: str
) -> None:
    try:
        after = os.lstat(path)
    except (OSError, ValueError):
        raise _Failure(code) from None
    if not _plain_file_ok(after) or not _same_identity(before, after):
        raise _Failure(code)


def _read_pdf(
    raw: str, tools_root: str, deadline_ns: int
) -> tuple[str, bytes, str, os.stat_result]:
    path = _validated_path(
        raw, tools_root, kind="file", code="pdf_path_invalid"
    )
    payload, digest, info = _bounded_read(
        path,
        max_bytes=MAX_PDF_BYTES,
        deadline_ns=deadline_ns,
        unreadable_code="pdf_unreadable",
        size_code="pdf_too_large",
        signature_code="pdf_signature_missing",
    )
    return path, payload, digest, info


def _strict_json_loads(payload: bytes) -> Any:
    """Decode strict UTF-8 JSON, rejecting BOM, duplicate keys and constants."""

    if payload.startswith(b"\xef\xbb\xbf"):
        raise ValueError("bom")
    text = payload.decode("utf-8")

    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate_key")
            value[key] = item
        return value

    def constant(_value: str) -> Any:
        raise ValueError("constant")

    return json.loads(
        text,
        object_pairs_hook=object_pairs,
        parse_constant=constant,
    )


def _layout_number(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("number")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError("number") from None
    if not math.isfinite(number) or abs(number) > MAX_LAYOUT_COORDINATE:
        raise ValueError("number")
    return number


def _layout_int(value: Any, minimum: int, maximum: int) -> int:
    if type(value) is not int or value < minimum or value > maximum:
        raise ValueError("integer")
    return value


def _layout_bbox(value: Any) -> tuple[float, float, float, float]:
    if type(value) is not list or len(value) != 4:
        raise ValueError("bbox")
    left, bottom, right, top = (
        _layout_number(item) for item in value
    )
    if not (left < right and bottom < top):
        raise ValueError("bbox")
    return left, bottom, right, top


def _validate_layout_geometry(
    value: dict[str, Any], *, require_page: bool
) -> dict[str, Any]:
    expected = {"bbox", "x", "header_y", "footer_y"}
    if require_page:
        expected.add("page")
    if type(value) is not dict or set(value) != expected:
        raise ValueError("fields")
    bbox = _layout_bbox(value["bbox"])
    x = _layout_number(value["x"])
    header_y = _layout_number(value["header_y"])
    footer_y = _layout_number(value["footer_y"])
    left, bottom, right, top = bbox
    if not (left < x < right):
        raise ValueError("x")
    if not (bottom < footer_y < header_y < top):
        raise ValueError("lines")
    result: dict[str, Any] = {
        "bbox": bbox,
        "x": x,
        "header_y": header_y,
        "footer_y": footer_y,
    }
    if require_page:
        result["page"] = _layout_int(value["page"], 1, MAX_PAGES)
    return result


def _validate_layout_manifest(value: Any) -> dict[str, Any]:
    if type(value) is not dict or set(value) != {
        "schema",
        "pdf_sha256",
        "page_count",
        "pages",
    }:
        raise ValueError("fields")
    if value["schema"] != _LAYOUT_SCHEMA:
        raise ValueError("schema")
    digest = value["pdf_sha256"]
    if type(digest) is not str or _HEX_RE.fullmatch(digest) is None:
        raise ValueError("pdf_sha256")
    page_count = _layout_int(value["page_count"], 1, MAX_PAGES)
    raw_pages = value["pages"]
    if type(raw_pages) is not list or not 1 <= len(raw_pages) <= MAX_PAGES:
        raise ValueError("pages")
    pages: list[dict[str, Any]] = []
    previous = 0
    for item in raw_pages:
        page = _validate_layout_geometry(item, require_page=True)
        if page["page"] <= previous or page["page"] > page_count:
            raise ValueError("pages")
        previous = page["page"]
        pages.append(page)
    return {
        "schema": _LAYOUT_SCHEMA,
        "pdf_sha256": digest,
        "page_count": page_count,
        "pages": pages,
    }


def _parse_layout_manifest(payload: bytes) -> dict[str, Any]:
    try:
        value = _strict_json_loads(payload)
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        ValueError,
    ):
        raise _Failure("layout_json_invalid") from None
    try:
        return _validate_layout_manifest(value)
    except (KeyError, TypeError, ValueError):
        raise _Failure("layout_invalid") from None


def _read_layout_manifest(
    raw: str, tools_root: str, deadline_ns: int
) -> tuple[bytes, str, str, os.stat_result]:
    path = _validated_path(
        raw, tools_root, kind="file", code="layout_path_invalid"
    )
    payload, digest, info = _bounded_read(
        path,
        max_bytes=MAX_LAYOUT_BYTES,
        deadline_ns=deadline_ns,
        unreadable_code="layout_unreadable",
        size_code="layout_too_large",
    )
    return payload, digest, path, info


def _layout_region_rects(
    page: dict[str, Any],
) -> list[tuple[str, tuple[float, float, float, float]]]:
    left, bottom, right, top = page["bbox"]
    x = page["x"]
    header_y = page["header_y"]
    footer_y = page["footer_y"]
    return [
        ("header", (left, header_y, right, top)),
        ("left", (left, footer_y, x, header_y)),
        ("right", (x, footer_y, right, header_y)),
        ("footer", (left, bottom, right, footer_y)),
    ]


def _layout_page_payload(page: dict[str, Any]) -> str:
    value = {
        "bbox": list(page["bbox"]),
        "x": page["x"],
        "header_y": page["header_y"],
        "footer_y": page["footer_y"],
    }
    return _json_bytes(value, ascii_only=True).decode("ascii")


def _parse_layout_page_arg(value: str) -> dict[str, Any]:
    try:
        decoded = _strict_json_loads(value.encode("ascii"))
        return _validate_layout_geometry(decoded, require_page=False)
    except (
        KeyError,
        TypeError,
        UnicodeEncodeError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        ValueError,
    ):
        raise _PageIssue("parse_error", "layout_args") from None


def _box_in_rect(
    box: tuple[float, float, float, float],
    rect: tuple[float, float, float, float],
) -> bool:
    return (
        box[0] >= rect[0] - LAYOUT_EPSILON
        and box[1] >= rect[1] - LAYOUT_EPSILON
        and box[2] <= rect[2] + LAYOUT_EPSILON
        and box[3] <= rect[3] + LAYOUT_EPSILON
    )


def _same_box(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> bool:
    return all(
        abs(first[index] - second[index]) <= LAYOUT_EPSILON
        for index in range(4)
    )


def _validate_model(
    raw: str, tools_root: str, deadline_ns: int
) -> dict[str, Any]:
    model_dir = _validated_path(
        raw, tools_root, kind="dir", code="ocr_model_invalid"
    )
    model_file = _validated_path(
        os.path.join(model_dir, _OCR_MODEL_FILE),
        tools_root,
        kind="file",
        code="ocr_model_invalid",
    )
    payload, digest, _ = _bounded_read(
        model_file,
        max_bytes=_OCR_MODEL_BYTES,
        deadline_ns=deadline_ns,
        unreadable_code="ocr_model_unavailable",
        size_code="ocr_model_mismatch",
    )
    if len(payload) != _OCR_MODEL_BYTES or digest != _OCR_MODEL_SHA256:
        raise _Failure("ocr_model_mismatch")
    return {
        "path": model_dir,
        "sha256": _OCR_MODEL_SHA256,
        "bytes": _OCR_MODEL_BYTES,
        "data": payload,
    }


def _remove_model_snapshot(directory: str) -> None:
    """Remove only the model snapshot file this run created, then its dir."""

    try:
        os.unlink(os.path.join(directory, _OCR_MODEL_FILE))
    except (OSError, ValueError):
        pass
    try:
        os.rmdir(directory)
    except (OSError, ValueError):
        pass


def _snapshot_model(
    model: dict[str, Any], tools_root: str, deadline_ns: int
) -> str:
    """Write the already verified model bytes to one new private directory."""

    try:
        directory = tempfile.mkdtemp(
            prefix="p3-pdf-ocr-model-", dir=tools_root
        )
    except (OSError, ValueError):
        raise _Failure("ocr_model_unavailable") from None
    try:
        path = _validated_path(
            directory, tools_root, kind="dir", code="ocr_model_unavailable"
        )
        snapshot_file = os.path.join(path, _OCR_MODEL_FILE)
        try:
            with open(snapshot_file, "xb") as stream:
                stream.write(model["data"])
                stream.flush()
                os.fsync(stream.fileno())
        except (OSError, ValueError):
            raise _Failure("ocr_model_unavailable") from None
        payload, digest, _ = _bounded_read(
            snapshot_file,
            max_bytes=_OCR_MODEL_BYTES,
            deadline_ns=deadline_ns,
            unreadable_code="ocr_model_unavailable",
            size_code="ocr_model_mismatch",
        )
        if len(payload) != _OCR_MODEL_BYTES or digest != _OCR_MODEL_SHA256:
            raise _Failure("ocr_model_mismatch")
    except BaseException:
        _remove_model_snapshot(directory)
        raise
    return path


# ---------------------------------------------------------------------------
# One worker launch path for probe and page
# ---------------------------------------------------------------------------


def _worker_environment() -> dict[str, str]:
    environment: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper.startswith("PYTHON") or upper.startswith("PIP_"):
            continue
        if upper in {
            "VIRTUAL_ENV",
            "VIRTUAL_ENV_PROMPT",
            "TESSDATA_PREFIX",
            "TESSERACT_DATA",
        }:
            continue
        environment[key] = value
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["OMP_THREAD_LIMIT"] = "1"
    return environment


def _terminate_worker(process: subprocess.Popen[bytes]) -> None:
    """The single kill-and-reap path used after launch or on any failure."""

    try:
        process.kill()
    except (OSError, ValueError):
        pass
    try:
        process.communicate(timeout=_WORKER_CLEANUP_SECONDS)
        return
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    try:
        process.wait(timeout=_WORKER_CLEANUP_SECONDS)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass


def _decode_worker_value(payload: bytes | None) -> dict[str, Any] | None:
    if type(payload) is not bytes or not payload:
        return None
    if len(payload) > MAX_WORKER_OUTPUT_BYTES:
        return None
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    return value if type(value) is dict else None


def _run_worker(
    mode: str,
    worker_args: list[str],
    payload: bytes,
    *,
    limit_ns: int,
    batch_deadline_ns: int,
    cwd: str,
) -> _WorkerRun:
    """Run one worker; its spawn is charged to the remaining wall clock."""

    started = time.monotonic_ns()
    run_deadline = started + limit_ns
    effective_deadline = min(run_deadline, batch_deadline_ns)
    batch_limited = batch_deadline_ns <= run_deadline
    command = [
        sys.executable,
        "-I",
        "-B",
        os.path.abspath(__file__),
        _WORKER_FLAG,
        mode,
        *worker_args,
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=_worker_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except (OSError, ValueError):
        return _WorkerRun(
            "error",
            "launch",
            batch_limited,
            (time.monotonic_ns() - started) // 1_000_000,
        )

    try:
        remaining_ns = effective_deadline - time.monotonic_ns()
        if remaining_ns <= 0:
            _terminate_worker(process)
            return _WorkerRun(
                "timeout",
                None,
                batch_limited,
                (time.monotonic_ns() - started) // 1_000_000,
            )
        try:
            output, _ = process.communicate(
                input=payload, timeout=remaining_ns / 1_000_000_000
            )
        except subprocess.TimeoutExpired:
            _terminate_worker(process)
            return _WorkerRun(
                "timeout",
                None,
                batch_limited,
                (time.monotonic_ns() - started) // 1_000_000,
            )
        except (OSError, ValueError):
            _terminate_worker(process)
            return _WorkerRun(
                "error",
                "communicate",
                batch_limited,
                (time.monotonic_ns() - started) // 1_000_000,
            )
        except BaseException:
            _terminate_worker(process)
            raise

        elapsed_ms = (time.monotonic_ns() - started) // 1_000_000
        if time.monotonic_ns() >= effective_deadline:
            return _WorkerRun("timeout", None, batch_limited, elapsed_ms)
        if process.returncode != 0:
            return _WorkerRun("error", "exit", batch_limited, elapsed_ms)
        value = _decode_worker_value(output)
        if value is None:
            return _WorkerRun("error", "output", batch_limited, elapsed_ms)
        return _WorkerRun("value", None, batch_limited, elapsed_ms, value)
    finally:
        if process.poll() is None:
            _terminate_worker(process)


def _validate_tools(value: Any) -> dict[str, str]:
    if type(value) is not dict:
        raise _Failure("probe_failed")
    tools: dict[str, str] = {}
    for key in (
        "python",
        "pypdfium2",
        "pdfium",
        "tesserocr",
        "tesseract",
        "pillow",
    ):
        safe = _safe_meta(value.get(key))
        if safe is None:
            raise _Failure("probe_failed")
        tools[key] = safe
    return tools


def _probe_worker(
    payload: bytes,
    digest: str,
    model_arg: str,
    deadline_ns: int,
    cwd: str,
    want_bboxes: bool = False,
) -> tuple[
    int,
    dict[str, str],
    list[tuple[float, float, float, float]] | None,
]:
    worker_args = [str(len(payload)), digest, model_arg]
    if want_bboxes:
        worker_args.append("1")
    run = _run_worker(
        "probe",
        worker_args,
        payload,
        limit_ns=_PROBE_TIMEOUT_NS,
        batch_deadline_ns=deadline_ns,
        cwd=cwd,
    )
    if run.outcome == "timeout":
        if run.batch_limited:
            raise _BatchTimeout
        raise _Failure("probe_timeout")
    if run.outcome != "value" or run.value is None:
        raise _Failure("probe_failed")
    value = run.value
    if value.get("ok") is not True:
        error = value.get("error")
        if type(error) is not str:
            error = None
        mapping = {
            "pdf_corrupt": "pdf_corrupt",
            "pdf_encrypted": "pdf_encrypted",
            "pdf_empty": "pdf_empty",
            "pdf_too_many_pages": "pdf_too_many_pages",
            "model_unavailable": "ocr_model_unavailable",
            "model_mismatch": "ocr_model_mismatch",
        }
        raise _Failure(mapping.get(error, "probe_failed"))
    pages = value.get("pages")
    if type(pages) is not int:
        raise _Failure("probe_failed")
    if pages <= 0:
        raise _Failure("pdf_empty")
    if pages > MAX_PAGES:
        raise _Failure("pdf_too_many_pages")
    tools = _validate_tools(value.get("tools"))
    if model_arg != "-" and value.get("model_opened") is not True:
        raise _Failure("ocr_model_unavailable")
    bboxes: list[tuple[float, float, float, float]] | None = None
    if want_bboxes:
        raw_bboxes = value.get("bboxes")
        if type(raw_bboxes) is not list or len(raw_bboxes) != pages:
            raise _Failure("probe_failed")
        bboxes = []
        for raw_box in raw_bboxes:
            try:
                box = _layout_bbox(raw_box)
            except (TypeError, ValueError):
                raise _Failure("probe_failed") from None
            bboxes.append(box)
    return pages, tools, bboxes


# ---------------------------------------------------------------------------
# Parent page mapping and output materialization
# ---------------------------------------------------------------------------


def _failed_page(
    page: int,
    reason: str,
    detail: str | None,
    elapsed_ms: int,
) -> dict[str, Any]:
    return {
        "page": page,
        "kind": "failed",
        "reason": reason if reason in _PAGE_REASONS else "parse_error",
        "detail": _safe_detail(detail),
        "elapsed_ms": elapsed_ms,
    }


def _valid_page_text(text: Any, max_chars: int) -> bool:
    if type(text) is not str or text == "" or len(text) > max_chars:
        return False
    if "\x00" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _valid_layout_meta(
    value: Any,
    layout_page: dict[str, Any],
    text: str,
    *,
    truncated: bool,
) -> dict[str, Any] | None:
    """Validate the worker's self-produced per-region layout evidence."""

    if type(value) is not dict or set(value) != {
        "rule_version",
        "page_bbox",
        "source_chars",
        "delivered_chars",
        "regions",
    }:
        return None
    if value["rule_version"] != _LAYOUT_RULE_VERSION:
        return None
    try:
        page_bbox = _layout_bbox(value["page_bbox"])
    except (TypeError, ValueError):
        return None
    if not _same_box(page_bbox, layout_page["bbox"]):
        return None
    source_chars = value["source_chars"]
    delivered_chars = value["delivered_chars"]
    if type(source_chars) is not int or not 0 <= source_chars <= MAX_TEXT_UNITS:
        return None
    if delivered_chars != len(text):
        return None
    if source_chars < delivered_chars:
        return None
    if truncated != (source_chars > delivered_chars):
        return None

    raw_regions = value["regions"]
    expected_regions = _layout_region_rects(layout_page)
    if type(raw_regions) is not list or len(raw_regions) != len(expected_regions):
        return None
    regions: list[dict[str, Any]] = []
    previous_end = 0
    for index, (raw_region, (name, rect)) in enumerate(
        zip(raw_regions, expected_regions)
    ):
        if type(raw_region) is not dict or set(raw_region) != {
            "name",
            "order",
            "bbox",
            "start",
            "end",
            "partial",
            "sha256",
        }:
            return None
        if raw_region["name"] != name or raw_region["order"] != index:
            return None
        try:
            region_bbox = _layout_bbox(raw_region["bbox"])
        except (TypeError, ValueError):
            return None
        if not _same_box(region_bbox, rect):
            return None
        start = raw_region["start"]
        end = raw_region["end"]
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start <= end <= len(text)
            or start < previous_end
        ):
            return None
        if type(raw_region["partial"]) is not bool:
            return None
        digest = raw_region["sha256"]
        if type(digest) is not str or _HEX_RE.fullmatch(digest) is None:
            return None
        try:
            actual = hashlib.sha256(
                text[start:end].encode("utf-8")
            ).hexdigest()
        except UnicodeEncodeError:
            return None
        if actual != digest:
            return None
        previous_end = end
        regions.append(
            {
                "name": name,
                "order": index,
                "bbox": list(region_bbox),
                "start": start,
                "end": end,
                "partial": raw_region["partial"],
                "sha256": digest,
            }
        )
    return {
        "rule_version": _LAYOUT_RULE_VERSION,
        "page_bbox": list(page_bbox),
        "source_chars": source_chars,
        "delivered_chars": delivered_chars,
        "regions": regions,
    }


def _page_entry(
    value: dict[str, Any] | None,
    page_no: int,
    elapsed_ms: int,
    max_chars: int,
    layout_page: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map one self-produced worker page record to an internal entry."""

    if value is None:
        return _failed_page(
            page_no, "parse_error", "worker_output", elapsed_ms
        )
    if value.get("ok") is not True:
        error = value.get("error")
        if error == "pdf_encrypted":
            reason = "encrypted"
        elif error == "pdf_corrupt":
            reason = "corrupt"
        else:
            reason = "parse_error"
        return _failed_page(
            page_no, reason, _safe_detail(error) or "worker_error", elapsed_ms
        )
    if value.get("kind") != "page" or value.get("page") != page_no:
        return _failed_page(
            page_no, "parse_error", "worker_page", elapsed_ms
        )

    status = value.get("status")
    if type(status) is not str:
        return _failed_page(
            page_no, "parse_error", "worker_status", elapsed_ms
        )
    if status in {"ok", "truncated"}:
        text = value.get("text")
        if not _valid_page_text(text, max_chars):
            return _failed_page(
                page_no, "parse_error", "worker_text", elapsed_ms
            )
        method = value.get("method")
        if type(method) is not str or method not in _WORKER_METHODS:
            return _failed_page(
                page_no, "parse_error", "worker_method", elapsed_ms
            )
        if layout_page is None and method == _LAYOUT_METHOD:
            return _failed_page(
                page_no, "unsupported", "worker_layout", elapsed_ms
            )
        truncated = status == "truncated" or value.get("truncated") is True
        if len(text) > max_chars:
            text = text[:max_chars]
            truncated = True
        entry: dict[str, Any] = {
            "page": page_no,
            "kind": "text",
            "text": text,
            "truncated": truncated,
            "method": method,
            "elapsed_ms": elapsed_ms,
        }
        if layout_page is not None:
            if method != _LAYOUT_METHOD:
                return _failed_page(
                    page_no, "unsupported", "worker_layout", elapsed_ms
                )
            layout = _valid_layout_meta(
                value.get("layout"),
                layout_page,
                text,
                truncated=truncated,
            )
            if layout is None:
                return _failed_page(
                    page_no, "unsupported", "layout_meta", elapsed_ms
                )
            entry["layout"] = layout
        return entry
    if status == "blank":
        if layout_page is not None:
            return _failed_page(
                page_no, "unsupported", "layout_blank", elapsed_ms
            )
        return {"page": page_no, "kind": "blank", "elapsed_ms": elapsed_ms}
    if status == "failed":
        reason = value.get("reason")
        if type(reason) is not str or reason not in _PAGE_REASONS:
            reason = "parse_error"
        return _failed_page(
            page_no, reason, _safe_detail(value.get("detail")), elapsed_ms
        )
    return _failed_page(
        page_no, "parse_error", "worker_status", elapsed_ms
    )


def _page_worker(
    page_no: int,
    payload: bytes,
    digest: str,
    model_arg: str,
    max_chars: int,
    page_timeout_ns: int,
    deadline_ns: int,
    cwd: str,
    layout_page: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    worker_args = [
        str(page_no),
        str(len(payload)),
        digest,
        model_arg,
        str(max_chars),
    ]
    if layout_page is not None:
        worker_args.append(_layout_page_payload(layout_page))
    run = _run_worker(
        "page",
        worker_args,
        payload,
        limit_ns=page_timeout_ns,
        batch_deadline_ns=deadline_ns,
        cwd=cwd,
    )
    if run.outcome == "timeout":
        entry = _failed_page(
            page_no,
            "timeout",
            "batch_timeout" if run.batch_limited else "page_timeout",
            run.elapsed_ms,
        )
        return entry, run.batch_limited
    if run.outcome == "error":
        return (
            _failed_page(
                page_no,
                "parse_error",
                f"worker_{run.detail}",
                run.elapsed_ms,
            ),
            False,
        )
    return (
        _page_entry(
            run.value,
            page_no,
            run.elapsed_ms,
            max_chars,
            layout_page,
        ),
        False,
    )


def _clip_layout_meta(
    layout: dict[str, Any], text: str
) -> dict[str, Any]:
    """Keep only the delivered ordered prefix of every verified region."""

    delivered = len(text)
    regions: list[dict[str, Any]] = []
    for region in layout["regions"]:
        start = min(region["start"], delivered)
        end = min(region["end"], delivered)
        if end < start:
            end = start
        partial = (
            region["partial"]
            or start < region["start"]
            or end < region["end"]
        )
        digest = hashlib.sha256(
            text[start:end].encode("utf-8")
        ).hexdigest()
        regions.append(
            {
                "name": region["name"],
                "order": region["order"],
                "bbox": list(region["bbox"]),
                "start": start,
                "end": end,
                "partial": partial,
                "sha256": digest,
            }
        )
    return {
        "rule_version": layout["rule_version"],
        "page_bbox": list(layout["page_bbox"]),
        "source_chars": layout["source_chars"],
        "delivered_chars": delivered,
        "regions": regions,
    }


def _materialize(
    parsed: list[dict[str, Any]], budget: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build the exact stdout page entries and the path-free page report."""

    remaining = budget
    entries: list[dict[str, Any]] = []
    meta: list[dict[str, Any]] = []
    for item in parsed:
        page = item["page"]
        if item["kind"] == "text":
            text = item["text"]
            if remaining <= 0:
                entries.append(
                    {"page": page, "status": "failed", "reason": "unsupported"}
                )
                meta.append(
                    {
                        "page": page,
                        "status": "failed",
                        "chars": None,
                        "method": None,
                        "reason": "unsupported",
                        "detail": "output_limit",
                        "elapsed_ms": item["elapsed_ms"],
                    }
                )
                continue
            if len(text) <= remaining:
                piece = text
                status = "truncated" if item["truncated"] else "ok"
                remaining -= len(text)
            else:
                piece = text[:remaining]
                status = "truncated"
                remaining = 0
            entries.append({"page": page, "status": status, "text": piece})
            page_meta: dict[str, Any] = {
                "page": page,
                "status": status,
                "chars": len(piece),
                "method": item["method"],
                "reason": None,
                "detail": None,
                "elapsed_ms": item["elapsed_ms"],
            }
            if item.get("layout") is not None:
                page_meta["layout"] = _clip_layout_meta(
                    item["layout"], piece
                )
            meta.append(page_meta)
        elif item["kind"] == "blank":
            entries.append({"page": page, "status": "blank"})
            meta.append(
                {
                    "page": page,
                    "status": "blank",
                    "chars": 0,
                    "method": None,
                    "reason": None,
                    "detail": None,
                    "elapsed_ms": item["elapsed_ms"],
                }
            )
        else:
            entries.append(
                {
                    "page": page,
                    "status": "failed",
                    "reason": item["reason"],
                }
            )
            meta.append(
                {
                    "page": page,
                    "status": "failed",
                    "chars": None,
                    "method": None,
                    "reason": item["reason"],
                    "detail": item["detail"],
                    "elapsed_ms": item["elapsed_ms"],
                }
            )
    return entries, meta


def _render_output(
    digest: str,
    source_bytes: int,
    parser: dict[str, str],
    parsed: list[dict[str, Any]],
    budget: int,
) -> tuple[bytes, list[dict[str, Any]]]:
    entries, meta = _materialize(parsed, budget)
    document = {
        "schema": _SCHEMA,
        "source_sha256": digest,
        "source_bytes": source_bytes,
        "parser": parser,
        "pages": entries,
    }
    return _json_bytes(document, ascii_only=False) + b"\n", meta


def _fit_output(
    digest: str,
    source_bytes: int,
    parser: dict[str, str],
    parsed: list[dict[str, Any]],
) -> tuple[bytes, list[dict[str, Any]], int, int]:
    total_chars = sum(
        len(item["text"]) for item in parsed if item["kind"] == "text"
    )
    payload, meta = _render_output(
        digest, source_bytes, parser, parsed, total_chars
    )
    if len(payload) <= MAX_OUTPUT_BYTES:
        return payload, meta, total_chars, total_chars

    low = 0
    high = total_chars
    best_payload: bytes | None = None
    best_meta: list[dict[str, Any]] | None = None
    best_budget = 0
    while low <= high:
        middle = (low + high) // 2
        candidate, candidate_meta = _render_output(
            digest, source_bytes, parser, parsed, middle
        )
        if len(candidate) <= MAX_OUTPUT_BYTES:
            best_payload = candidate
            best_meta = candidate_meta
            best_budget = middle
            low = middle + 1
        else:
            high = middle - 1
    if best_payload is None or best_meta is None:
        best_payload, best_meta = _render_output(
            digest, source_bytes, parser, parsed, 0
        )
        best_budget = 0
    if len(best_payload) > MAX_OUTPUT_BYTES:
        raise _Failure("output_budget")
    return best_payload, best_meta, best_budget, total_chars


def _raw_page_meta(parsed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    total = sum(
        len(item["text"]) for item in parsed if item["kind"] == "text"
    )
    return _materialize(parsed, total)[1]


def _counts(meta: list[dict[str, Any]]) -> dict[str, Any]:
    statuses = {status: 0 for status in _PAGE_STATUSES}
    reasons: dict[str, int] = {}
    for entry in meta:
        status = entry["status"]
        if status not in statuses:
            status = "failed"
        statuses[status] += 1
        if status == "failed":
            reason = entry.get("reason")
            if type(reason) is str and reason in _PAGE_REASONS:
                reasons[reason] = reasons.get(reason, 0) + 1
    return {"statuses": statuses, "failed_reasons": reasons}


def _write_stdout(payload: bytes) -> None:
    try:
        written = sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
    except (AttributeError, OSError, ValueError):
        raise _OutputFailure from None
    if written is not None and written != len(payload):
        raise _OutputFailure


# ---------------------------------------------------------------------------
# Parent orchestration and exit codes
# ---------------------------------------------------------------------------


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _page_count_value(value: str) -> int:
    if _INT_RE.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("invalid page count")
    number = int(value, 10)
    if number < 1 or number > MAX_PAGES:
        raise argparse.ArgumentTypeError("page count out of range")
    return number


def _max_page_chars_value(value: str) -> int:
    if _INT_RE.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("invalid page character limit")
    number = int(value, 10)
    if number < 1 or number > MAX_PAGE_TEXT_CHARS:
        raise argparse.ArgumentTypeError("page character limit out of range")
    return number


def _timeout_value(value: str, *, maximum: float) -> float:
    if _TIMEOUT_RE.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("invalid timeout")
    number = float(value)
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError("invalid timeout")
    if number < _MIN_TIMEOUT_SECONDS or number > maximum:
        raise argparse.ArgumentTypeError("timeout out of range")
    return number


def _page_timeout_value(value: str) -> float:
    return _timeout_value(value, maximum=_MAX_PAGE_TIMEOUT_SECONDS)


def _batch_timeout_value(value: str) -> float:
    return _timeout_value(value, maximum=_MAX_BATCH_TIMEOUT_SECONDS)


def _usage_report() -> dict[str, Any]:
    report = _new_report(
        page_timeout_seconds=_DEFAULT_PAGE_TIMEOUT_SECONDS,
        batch_timeout_seconds=_DEFAULT_BATCH_TIMEOUT_SECONDS,
        max_page_chars=_DEFAULT_MAX_PAGE_CHARS,
    )
    _finish_report(
        report,
        status="failure",
        exit_code=2,
        diagnostic="usage_error",
    )
    return report


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        _write_report(_usage_report())
        raise SystemExit(2)


def _build_parser() -> argparse.ArgumentParser:
    parser = _JsonArgumentParser(
        prog="verify_p3_pdf_ocr.py",
        description=(
            "Extract strict rla-paper-pages-v1 JSON from one explicitly "
            "selected PDF with the fixed local PDFium/Tesseract toolchain."
        ),
        epilog=(
            "Windows x64 CPython 3.14.10 only; run with -I -B. The script "
            "writes no page-text artifact and never writes the selected PDF. "
            "When OCR is enabled it writes the verified model bytes once to a new "
            "private directory below .tools, passes only that snapshot to "
            "workers, and removes the snapshot best-effort; the original "
            "model is never written. .tools must remain trusted and isolated; "
            "this is not a sandbox against a hostile process racing files.\n"
            "The PDF must be an absolute path below this repository's "
            ".tools directory, on a fixed local drive, with no link, "
            "reparse point, or extra hard link.\n"
            "Engineering limits: PDF <= 32 MiB and 1..100 pages; page text "
            "<= --max-page-chars Unicode code points (default 100,000; "
            "allowed 1..100,000); stdout JSON <= 1 MiB; render "
            "<= 20,000,000 pixels; page objects <= 50,000; visible text boxes "
            "for layout checks <= 2,000; text units <= 2,000,000; probe <= "
            "30 s; default page timeout 60 s and batch timeout 600 s.\n"
            "Optional --layout FILE must be a <= 64 KiB strict JSON manifest "
            "below .tools; it binds the raw PDF SHA-256, actual physical page "
            "count, and listed pages' canvas bbox/x/header_y/footer_y. Only "
            "listed pages use the fixed header,left,right,footer regions. "
            "Global manifest/binding failures exit 3 before stdout; an "
            "unprovable listed page is failed/unsupported and later pages "
            "continue. Region evidence is written to stderr.\n"
            "OCR is off by default. --ocr-model-dir must be below .tools "
            "and contain eng.traineddata with SHA-256 "
            f"{_OCR_MODEL_SHA256} and {_OCR_MODEL_BYTES} bytes; OCR uses "
            "eng at 300 DPI.\n"
            "stdout: page JSON only. stderr: one fixed, path-free JSON "
            "record with methods, page statuses, digests, actual tool and "
            "model versions, and timing.\n"
            "Exit codes: 0 complete page text, 1 partial page text, "
            "2 usage, 3 precondition failure (no stdout), 4 stdout "
            "delivery failure."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
        color=False,
    )
    parser.add_argument(
        "--pdf",
        required=True,
        help="absolute local PDF path below the repository .tools directory",
    )
    parser.add_argument(
        "--page-count",
        required=True,
        type=_page_count_value,
        help=f"independently declared page count (1..{MAX_PAGES})",
    )
    parser.add_argument(
        "--layout",
        help=(
            "optional strict layout manifest below .tools: binds the raw PDF "
            "SHA-256, physical page count, and selected pages with bbox, "
            "x column cut and header/footer y cuts; fixed region order is "
            f"header,left,right,footer (schema {_LAYOUT_SCHEMA}, rule "
            f"{_LAYOUT_RULE_VERSION})"
        ),
    )
    parser.add_argument(
        "--ocr-model-dir",
        help=(
            "explicit fixed eng model directory below .tools "
            f"(contains {_OCR_MODEL_FILE})"
        ),
    )
    parser.add_argument(
        "--max-page-chars",
        type=_max_page_chars_value,
        default=_DEFAULT_MAX_PAGE_CHARS,
        help=(
            "per-page Unicode code point cap, useful for short fixed truth "
            f"(default {_DEFAULT_MAX_PAGE_CHARS}, allowed 1.."
            f"{MAX_PAGE_TEXT_CHARS})"
        ),
    )
    parser.add_argument(
        "--page-timeout-seconds",
        type=_page_timeout_value,
        default=_DEFAULT_PAGE_TIMEOUT_SECONDS,
        help=(
            "wall-clock limit for each page worker, including its spawn "
            f"(default {_DEFAULT_PAGE_TIMEOUT_SECONDS:g})"
        ),
    )
    parser.add_argument(
        "--batch-timeout-seconds",
        type=_batch_timeout_value,
        default=_DEFAULT_BATCH_TIMEOUT_SECONDS,
        help=(
            "wall-clock limit for probe plus all pages; expiry delivers no "
            f"stdout (default {_DEFAULT_BATCH_TIMEOUT_SECONDS:g})"
        ),
    )
    return parser


def _run(args: argparse.Namespace) -> int:
    report = _new_report(
        page_timeout_seconds=args.page_timeout_seconds,
        batch_timeout_seconds=args.batch_timeout_seconds,
        max_page_chars=args.max_page_chars,
    )
    parsed_pages: list[dict[str, Any]] = []
    snapshot_dir: str | None = None
    layout_path: str | None = None
    layout_info: os.stat_result | None = None
    layout_digest: str | None = None
    try:
        if not _host_supported():
            raise _Failure("host_unsupported")
        if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
            raise _Failure("launch_mode_required")

        root = _project_root()
        tools_root = _validated_tools_root(os.path.join(root, ".tools"))
        deadline_ns = _MAIN_STARTED_NS + int(
            args.batch_timeout_seconds * 1_000_000_000
        )
        page_timeout_ns = int(
            args.page_timeout_seconds * 1_000_000_000
        )

        layout_manifest: dict[str, Any] | None = None
        if args.layout is not None:
            (
                layout_payload,
                layout_digest,
                layout_path,
                layout_info,
            ) = _read_layout_manifest(
                args.layout, tools_root, deadline_ns
            )
            report["layout"] = {
                "schema": None,
                "rule_version": _LAYOUT_RULE_VERSION,
                "manifest_sha256": layout_digest,
                "manifest_bytes": len(layout_payload),
                "pdf_sha256": None,
                "page_count": None,
                "selected_pages": [],
            }
            layout_manifest = _parse_layout_manifest(layout_payload)
            report["layout"].update(
                {
                    "schema": layout_manifest["schema"],
                    "pdf_sha256": layout_manifest["pdf_sha256"],
                    "page_count": layout_manifest["page_count"],
                    "selected_pages": [
                        page["page"] for page in layout_manifest["pages"]
                    ],
                }
            )

        model_info: dict[str, Any] | None = None
        model_arg = "-"
        if args.ocr_model_dir is not None:
            model_info = _validate_model(
                args.ocr_model_dir, tools_root, deadline_ns
            )
            snapshot_dir = _snapshot_model(
                model_info, tools_root, deadline_ns
            )
            model_arg = snapshot_dir
        report["model"] = _model_report(model_info)
        report["config"] = _config_report(
            page_timeout_seconds=args.page_timeout_seconds,
            batch_timeout_seconds=args.batch_timeout_seconds,
            max_page_chars=args.max_page_chars,
            model=model_info,
        )

        _check_deadline(deadline_ns)
        pdf_path, payload, digest, pdf_info = _read_pdf(
            args.pdf, tools_root, deadline_ns
        )
        if (
            layout_manifest is not None
            and digest != layout_manifest["pdf_sha256"]
        ):
            raise _Failure("layout_pdf_mismatch")
        input_report: dict[str, Any] = {
            "sha256": digest,
            "bytes": len(payload),
            "declared_pages": args.page_count,
            "actual_pages": None,
            "security": None,
            "xref": None,
        }
        report["input"] = input_report

        actual_pages, tools, page_bboxes = _probe_worker(
            payload,
            digest,
            model_arg,
            deadline_ns,
            root,
            want_bboxes=layout_manifest is not None,
        )
        input_report["actual_pages"] = actual_pages
        input_report["security"] = "none"
        input_report["xref"] = "valid"
        report["tools"] = tools
        if actual_pages != args.page_count:
            raise _Failure("pdf_page_count_mismatch")
        layout_by_page: dict[int, dict[str, Any]] = {}
        if layout_manifest is not None:
            if actual_pages != layout_manifest["page_count"]:
                raise _Failure("layout_page_count_mismatch")
            if page_bboxes is None:
                raise _Failure("layout_page_bbox_mismatch")
            for layout_page in layout_manifest["pages"]:
                page_no = layout_page["page"]
                if page_no < 1 or page_no > actual_pages:
                    raise _Failure("layout_page_bbox_mismatch")
                if not _same_box(
                    layout_page["bbox"], page_bboxes[page_no - 1]
                ):
                    raise _Failure("layout_page_bbox_mismatch")
                layout_by_page[page_no] = layout_page
        parser_name = _PARSER_NAME
        if layout_manifest is not None:
            parser_name = (
                f"{_PARSER_NAME}-{_LAYOUT_RULE_VERSION}-{layout_digest}"
            )
            if len(parser_name) > MAX_META_CHARS:
                raise _Failure("metadata_invalid")
        parser_meta = {
            "name": parser_name,
            "version": _parser_version(
                tools, ocr_enabled=model_info is not None
            ),
        }
        report["parser"] = parser_meta
        _check_deadline(deadline_ns)

        for page_no in range(1, actual_pages + 1):
            entry, batch_limited = _page_worker(
                page_no,
                payload,
                digest,
                model_arg,
                args.max_page_chars,
                page_timeout_ns,
                deadline_ns,
                root,
                layout_by_page.get(page_no),
            )
            parsed_pages.append(entry)
            if batch_limited:
                raise _BatchTimeout
            _check_deadline(deadline_ns)

        _confirm_unchanged(pdf_path, pdf_info, code="pdf_changed")
        if layout_path is not None and layout_info is not None:
            _confirm_unchanged(
                layout_path, layout_info, code="layout_changed"
            )
        _check_deadline(deadline_ns)

        output, output_meta, budget, total_chars = _fit_output(
            digest, len(payload), parser_meta, parsed_pages
        )
        _check_deadline(deadline_ns)
        output_digest = hashlib.sha256(output).hexdigest()
        report["pages"] = output_meta
        report["counts"] = _counts(output_meta)
        report["output"] = {
            "bytes": len(output),
            "sha256": output_digest,
            "delivered": True,
            "text_chars_budget": budget,
            "trimmed": budget < total_chars,
        }
        complete = all(
            item["status"] in {"ok", "blank"} for item in output_meta
        )
        status = "complete" if complete else "partial"
        exit_code = 0 if complete else 1
        _finish_report(
            report,
            status=status,
            exit_code=exit_code,
            diagnostic=None,
        )
        try:
            _write_stdout(output)
        except _OutputFailure:
            report["output"]["delivered"] = False
            _finish_report(
                report,
                status="failure",
                exit_code=4,
                diagnostic="output_error",
            )
            _write_report(report)
            return 4
        _write_report(report)
        return exit_code
    except _BatchTimeout:
        report["pages"] = _raw_page_meta(parsed_pages)
        report["counts"] = _counts(report["pages"])
        _finish_report(
            report,
            status="failure",
            exit_code=3,
            diagnostic="batch_timeout",
        )
        _write_report(report)
        return 3
    except _Failure as failure:
        report["pages"] = _raw_page_meta(parsed_pages)
        report["counts"] = _counts(report["pages"])
        _finish_report(
            report,
            status="failure",
            exit_code=3,
            diagnostic=failure.code,
        )
        _write_report(report)
        return 3
    except Exception:
        report["pages"] = _raw_page_meta(parsed_pages)
        report["counts"] = _counts(report["pages"])
        _finish_report(
            report,
            status="failure",
            exit_code=3,
            diagnostic="internal_error",
        )
        _write_report(report)
        return 3
    finally:
        if snapshot_dir is not None:
            _remove_model_snapshot(snapshot_dir)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if type(exc.code) is int else 2
    return _run(args)


# ---------------------------------------------------------------------------
# Worker implementation
# ---------------------------------------------------------------------------


def _worker_emit(value: dict[str, Any]) -> bool:
    try:
        payload = _json_bytes(value, ascii_only=False)
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
    except (AttributeError, OSError, UnicodeEncodeError, ValueError):
        return False
    return True


def _worker_failure(
    mode: str, error: str, *, page: int | None = None
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "ok": False,
        "kind": mode,
        "error": _safe_detail(error) or "worker_error",
    }
    if page is not None:
        value["page"] = page
    return value


def _worker_int(value: str, minimum: int, maximum: int) -> int:
    if _INT_RE.fullmatch(value) is None:
        raise _WorkerFatal("worker_args")
    number = int(value, 10)
    if number < minimum or number > maximum:
        raise _WorkerFatal("worker_args")
    return number


def _worker_read_stdin(
    expected_bytes: int, expected_sha256: str
) -> tuple[bytes | None, str | None]:
    try:
        payload = sys.stdin.buffer.read(expected_bytes + 1)
    except (OSError, ValueError):
        return None, "stdin_read"
    if len(payload) != expected_bytes:
        return None, "stdin_size"
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        return None, "stdin_sha"
    return payload, None


def _tool_versions() -> dict[str, str]:
    import PIL
    import pypdfium2
    import tesserocr

    try:
        tesseract = tesserocr.tesseract_version()
    except Exception:
        tesseract = "unknown"
    if type(tesseract) is not str:
        tesseract = "unknown"
    first_line = tesseract.splitlines()[0].strip() if tesseract else "unknown"
    tools = {
        "python": sys.version.split()[0],
        "pypdfium2": str(getattr(pypdfium2, "PYPDFIUM_INFO", "unknown")),
        "pdfium": str(getattr(pypdfium2, "PDFIUM_INFO", "unknown")),
        "tesserocr": str(getattr(tesserocr, "__version__", "unknown")),
        "tesseract": first_line or "unknown",
        "pillow": str(getattr(PIL, "__version__", "unknown")),
    }
    cleaned: dict[str, str] = {}
    for key, value in tools.items():
        safe = _safe_meta(value)
        if safe is None:
            raise _WorkerFatal("dependency_missing")
        cleaned[key] = safe
    return cleaned


def _map_pdf_error(error: Exception) -> str:
    code = getattr(error, "err_code", None)
    if code in (4, 5):
        return "pdf_encrypted"
    message = str(error).lower()
    if "password" in message or "security" in message:
        return "pdf_encrypted"
    return "pdf_corrupt"


def _open_pdf_document(payload: bytes) -> tuple[Any, int]:
    """Open bytes once, reject encrypted/repaired documents, return a page count."""

    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    try:
        document = pdfium.PdfDocument(payload, password=None)
    except pdfium.PdfiumError as error:
        raise _WorkerFatal(_map_pdf_error(error)) from None
    except Exception:
        raise _WorkerFatal("pdf_corrupt") from None
    try:
        try:
            security = int(
                raw.FPDF_GetSecurityHandlerRevision(document.raw)
            )
            if security > 0:
                raise _WorkerFatal("pdf_encrypted")
            xref_valid = int(
                raw.FPDF_DocumentHasValidCrossReferenceTable(document.raw)
            )
            if xref_valid == 0:
                raise _WorkerFatal("pdf_corrupt")
            page_count = int(len(document))
        except _WorkerFatal:
            raise
        except Exception:
            raise _WorkerFatal("pdf_corrupt") from None
        if page_count <= 0:
            raise _WorkerFatal("pdf_empty")
        if page_count > MAX_PAGES:
            raise _WorkerFatal("pdf_too_many_pages")
    except BaseException:
        try:
            document.close()
        except Exception:
            pass
        raise
    return document, page_count


def _verify_model_file(model_dir: str) -> dict[str, Any]:
    model_path = os.path.join(model_dir, _OCR_MODEL_FILE)
    deadline_ns = time.monotonic_ns() + _MODEL_READ_TIMEOUT_NS
    try:
        payload, digest, _ = _bounded_read(
            model_path,
            max_bytes=_OCR_MODEL_BYTES,
            deadline_ns=deadline_ns,
            unreadable_code="model_unavailable",
            size_code="model_mismatch",
        )
    except _Failure as failure:
        raise _WorkerFatal(failure.code) from None
    except _BatchTimeout:
        raise _WorkerFatal("model_unavailable") from None
    if len(payload) != _OCR_MODEL_BYTES or digest != _OCR_MODEL_SHA256:
        raise _WorkerFatal("model_mismatch")
    return {"sha256": digest, "bytes": len(payload)}


def _open_ocr_model(model_dir: str) -> None:
    import tesserocr

    api = None
    try:
        api = tesserocr.PyTessBaseAPI(
            path=model_dir.rstrip("\\/") + os.sep,
            lang=_OCR_LANGUAGE,
            psm=tesserocr.PSM.AUTO,
        )
    except Exception:
        raise _WorkerFatal("model_unavailable") from None
    finally:
        if api is not None:
            try:
                api.End()
            except Exception:
                pass


def _probe_document(
    payload: bytes, model_arg: str, want_bboxes: bool
) -> dict[str, Any]:
    document, page_count = _open_pdf_document(payload)
    try:
        if model_arg != "-":
            _verify_model_file(model_arg)
            _open_ocr_model(model_arg)
        result: dict[str, Any] = {
            "ok": True,
            "kind": "probe",
            "pages": page_count,
            "model_opened": model_arg != "-",
        }
        if want_bboxes:
            bboxes: list[list[float]] = []
            for page_no in range(1, page_count + 1):
                try:
                    page = document[page_no - 1]
                except Exception:
                    raise _WorkerFatal("pdf_corrupt") from None
                try:
                    try:
                        box = _valid_box(page.get_bbox())
                    except Exception:
                        box = None
                    if box is None:
                        raise _WorkerFatal("pdf_corrupt")
                    bboxes.append(list(box))
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass
            result["bboxes"] = bboxes
        return result
    finally:
        try:
            document.close()
        except Exception:
            pass


def _normalize_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _text_outcome(
    text: str, method: str, max_chars: int
) -> dict[str, Any]:
    normalized = _normalize_text(text)
    if "\x00" in normalized:
        raise _PageIssue("parse_error", "text_nul")
    if normalized.strip() == "":
        raise _PageIssue("unsupported", "empty_text_layer")
    try:
        normalized.encode("utf-8")
    except UnicodeEncodeError:
        raise _PageIssue("parse_error", "text_encode") from None
    truncated = len(normalized) > max_chars
    if truncated:
        normalized = normalized[:max_chars]
    return {
        "status": "truncated" if truncated else "ok",
        "text": normalized,
        "method": method,
        "truncated": truncated,
    }


def _object_active(obj: Any, raw: Any) -> bool:
    flag = ctypes.c_int(0)
    if not raw.FPDFPageObj_GetIsActive(obj.raw, ctypes.byref(flag)):
        raise RuntimeError("object_state")
    return flag.value != 0


def _valid_box(bounds: Any) -> tuple[float, float, float, float] | None:
    if bounds is None:
        return None
    try:
        left, bottom, right, top = (float(value) for value in bounds)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (left, bottom, right, top)):
        return None
    if right <= left or top <= bottom:
        return None
    return left, bottom, right, top


def _range_overlap(
    first: tuple[float, float], second: tuple[float, float]
) -> bool:
    overlap = min(first[1], second[1]) - max(first[0], second[0])
    return overlap >= 0.5 * min(
        first[1] - first[0], second[1] - second[0]
    )


def _parallel_text_blocks(
    boxes: list[tuple[float, float, float, float]],
    left: float,
    right: float,
) -> bool:
    """Detect an obvious same-row split that repeats across at least two rows.

    Only horizontally disjoint boxes on the same row are compared. A
    full-width heading overlaps both sides and is therefore never paired with
    them, so it cannot merge the columns. The split must be consistent in at
    least two rows; no page-height fraction is used.
    """

    width = right - left
    if len(boxes) < 4 or width <= 0:
        return False
    min_gap = max(12.0, width * 0.03)
    min_width = max(24.0, width * 0.10)
    usable = [
        box
        for box in boxes
        if box[2] - box[0] >= min_width and box[3] - box[1] > 0
    ]
    if len(usable) < 4:
        return False

    seen: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for index, first in enumerate(usable):
        for second in usable[index + 1 :]:
            if first[2] <= second[0]:
                left_box, right_box = first, second
            elif second[2] <= first[0]:
                left_box, right_box = second, first
            else:
                continue
            gap = right_box[0] - left_box[2]
            if gap < min_gap:
                continue
            overlap = min(first[3], second[3]) - max(first[1], second[1])
            if overlap < 0.5 * min(
                first[3] - first[1], second[3] - second[1]
            ):
                continue
            left_range = (left_box[0], left_box[2])
            right_range = (right_box[0], right_box[2])
            for previous_left, previous_right in seen:
                if _range_overlap(
                    left_range, previous_left
                ) and _range_overlap(right_range, previous_right):
                    return True
            seen.append((left_range, right_range))
            if len(seen) > MAX_TEXT_BOXES:
                return True
    return False


def _max_coverage(
    boxes: list[tuple[float, float, float, float]],
    left: float,
    bottom: float,
    right: float,
    top: float,
) -> float:
    page_area = (right - left) * (top - bottom)
    if page_area <= 0:
        return 0.0
    best = 0.0
    for box_left, box_bottom, box_right, box_top in boxes:
        overlap_left = max(box_left, left)
        overlap_bottom = max(box_bottom, bottom)
        overlap_right = min(box_right, right)
        overlap_top = min(box_top, top)
        if overlap_right <= overlap_left or overlap_top <= overlap_bottom:
            continue
        area = (overlap_right - overlap_left) * (
            overlap_top - overlap_bottom
        )
        best = max(best, area / page_area)
    return best


def _extract_text(page: Any) -> str:
    try:
        text_page = page.get_textpage()
    except Exception:
        raise _PageIssue("parse_error", "text_page") from None
    try:
        try:
            unit_count = int(text_page.count_chars())
        except Exception:
            raise _PageIssue("parse_error", "text_count") from None
        if unit_count < 0:
            raise _PageIssue("parse_error", "text_count")
        if unit_count > MAX_TEXT_UNITS:
            raise _PageIssue("unsupported", "text_too_large")
        if unit_count == 0:
            raise _PageIssue("unsupported", "empty_text_layer")
        try:
            text = text_page.get_text_bounded(errors="strict")
        except UnicodeDecodeError:
            raise _PageIssue("parse_error", "text_decode") from None
        except Exception:
            raise _PageIssue("parse_error", "text_extract") from None
    finally:
        try:
            text_page.close()
        except Exception:
            pass
    if type(text) is not str:
        raise _PageIssue("parse_error", "text_type")
    return _normalize_text(text)


def _render_blank(page: Any, width: float, height: float) -> bool:
    scale = 96.0 / 72.0
    pixel_width = math.ceil(width * scale)
    pixel_height = math.ceil(height * scale)
    if (
        pixel_width <= 0
        or pixel_height <= 0
        or pixel_width * pixel_height > MAX_RENDER_PIXELS
    ):
        raise _PageIssue("unsupported", "render_budget")
    try:
        bitmap = page.render(
            scale=scale,
            grayscale=True,
            draw_annots=False,
            may_draw_forms=False,
            fill_color=(255, 255, 255, 255),
        )
    except Exception:
        raise _PageIssue("parse_error", "render") from None
    try:
        try:
            image = bitmap.to_pil()
        except Exception:
            raise _PageIssue("parse_error", "render_decode") from None
        try:
            extrema = image.getextrema()
        finally:
            try:
                image.close()
            except Exception:
                pass
    finally:
        try:
            bitmap.close()
        except Exception:
            pass
    if extrema == (255, 255):
        return True
    if type(extrema) is tuple and all(
        item == (255, 255) for item in extrema
    ):
        return True
    return False


def _ocr_page(
    page: Any, width: float, height: float, model_dir: str
) -> str:
    import tesserocr

    try:
        _verify_model_file(model_dir)
    except _WorkerFatal as failure:
        if failure.code == "model_mismatch":
            raise _PageIssue("parse_error", "model_mismatch") from None
        raise _PageIssue("parse_error", "model_unavailable") from None

    scale = _OCR_DPI / 72.0
    pixel_width = math.ceil(width * scale)
    pixel_height = math.ceil(height * scale)
    if (
        pixel_width <= 0
        or pixel_height <= 0
        or pixel_width * pixel_height > MAX_RENDER_PIXELS
    ):
        raise _PageIssue("unsupported", "render_budget")
    try:
        bitmap = page.render(
            scale=scale,
            grayscale=True,
            draw_annots=False,
            may_draw_forms=False,
            fill_color=(255, 255, 255, 255),
        )
    except Exception:
        raise _PageIssue("parse_error", "render") from None
    try:
        try:
            source_image = bitmap.to_pil()
        except Exception:
            raise _PageIssue("parse_error", "render_decode") from None
        try:
            if source_image.mode != "L":
                image = source_image.convert("L")
            else:
                image = source_image.copy()
        finally:
            try:
                source_image.close()
            except Exception:
                pass
    finally:
        try:
            bitmap.close()
        except Exception:
            pass

    tessdata = model_dir.rstrip("\\/") + os.sep
    api = None
    try:
        try:
            api = tesserocr.PyTessBaseAPI(
                path=tessdata,
                lang=_OCR_LANGUAGE,
                psm=tesserocr.PSM.AUTO,
            )
        except Exception:
            raise _PageIssue("parse_error", "ocr_engine") from None
        try:
            api.SetImage(image)
            text = api.GetUTF8Text()
        except Exception:
            raise _PageIssue("parse_error", "ocr_engine") from None
    finally:
        try:
            image.close()
        except Exception:
            pass
        if api is not None:
            try:
                api.End()
            except Exception:
                pass
    if text is None:
        text = ""
    if type(text) is not str:
        raise _PageIssue("parse_error", "ocr_text")
    return _normalize_text(text)


def _text_object_text(obj: Any, text_page: Any) -> str:
    """Read one visible text object's own UTF-16 text without replacement."""

    import pypdfium2.raw as raw

    try:
        need = int(raw.FPDFTextObj_GetText(obj.raw, text_page.raw, None, 0))
    except Exception:
        raise _PageIssue("parse_error", "layout_object_text") from None
    if need < 0 or need % 2:
        raise _PageIssue("parse_error", "layout_object_text")
    if need > MAX_TEXT_UNITS * 2:
        raise _PageIssue("unsupported", "text_too_large")
    if need == 0:
        return ""
    try:
        buffer = (raw.FPDF_WCHAR * (need // 2 + 1))()
        got = int(
            raw.FPDFTextObj_GetText(
                obj.raw, text_page.raw, buffer, need
            )
        )
    except Exception:
        raise _PageIssue("parse_error", "layout_object_text") from None
    if got < 0 or got > need or got % 2:
        raise _PageIssue("parse_error", "layout_object_text")
    data = ctypes.string_at(buffer, got)
    try:
        text = data.decode("utf-16-le")
    except UnicodeDecodeError:
        raise _PageIssue("parse_error", "layout_object_text") from None
    if text.endswith("\x00"):
        text = text[:-1]
    if "\x00" in text:
        raise _PageIssue("parse_error", "text_nul")
    return _normalize_text(text)


def _layout_annotation_ok(page: Any) -> None:
    """Allow only visually inert LINK annotations on a layout page."""

    import pypdfium2.raw as raw

    try:
        count = int(raw.FPDFPage_GetAnnotCount(page.raw))
    except Exception:
        raise _PageIssue("parse_error", "annotations") from None
    if count < 0:
        raise _PageIssue("parse_error", "annotations")
    if count > MAX_LAYOUT_ANNOTATIONS:
        raise _PageIssue("unsupported", "layout_annotations")
    for index in range(count):
        try:
            annot = raw.FPDFPage_GetAnnot(page.raw, index)
        except Exception:
            raise _PageIssue("parse_error", "annotations") from None
        if not annot:
            raise _PageIssue("parse_error", "annotations")
        try:
            try:
                subtype = int(raw.FPDFAnnot_GetSubtype(annot))
            except Exception:
                raise _PageIssue("parse_error", "annotations") from None
            if subtype != 2:
                raise _PageIssue("unsupported", "layout_annotation")
            rect = raw.FS_RECTF()
            try:
                has_rect = bool(raw.FPDFAnnot_GetRect(annot, rect))
            except Exception:
                raise _PageIssue("parse_error", "annotations") from None
            if not has_rect or _valid_box(
                (rect.left, rect.bottom, rect.right, rect.top)
            ) is None:
                raise _PageIssue("unsupported", "layout_annotation")
            horizontal = ctypes.c_float()
            vertical = ctypes.c_float()
            width = ctypes.c_float()
            try:
                has_border = bool(
                    raw.FPDFAnnot_GetBorder(
                        annot,
                        ctypes.byref(horizontal),
                        ctypes.byref(vertical),
                        ctypes.byref(width),
                    )
                )
            except Exception:
                raise _PageIssue("parse_error", "annotations") from None
            if not has_border or not all(
                math.isfinite(value)
                and abs(value) <= LAYOUT_EPSILON
                for value in (
                    horizontal.value,
                    vertical.value,
                    width.value,
                )
            ):
                raise _PageIssue("unsupported", "layout_annotation")
            for fill in (0, 1):
                red = ctypes.c_uint()
                green = ctypes.c_uint()
                blue = ctypes.c_uint()
                alpha = ctypes.c_uint()
                try:
                    has_color = bool(
                        raw.FPDFAnnot_GetColor(
                            annot,
                            fill,
                            ctypes.byref(red),
                            ctypes.byref(green),
                            ctypes.byref(blue),
                            ctypes.byref(alpha),
                        )
                    )
                except Exception:
                    raise _PageIssue("parse_error", "annotations") from None
                if has_color:
                    raise _PageIssue(
                        "unsupported", "layout_annotation_color"
                    )
            try:
                object_count = int(raw.FPDFAnnot_GetObjectCount(annot))
            except Exception:
                raise _PageIssue("parse_error", "annotations") from None
            if object_count != 0:
                raise _PageIssue(
                    "unsupported", "layout_annotation_appearance"
                )
            for mode in (0, 1, 2):
                try:
                    need = int(raw.FPDFAnnot_GetAP(annot, mode, None, 0))
                except Exception:
                    raise _PageIssue("parse_error", "annotations") from None
                if need < 0 or need % 2:
                    raise _PageIssue(
                        "unsupported", "layout_annotation_appearance"
                    )
                if need > MAX_LAYOUT_AP_BYTES:
                    raise _PageIssue(
                        "unsupported", "layout_annotation_appearance"
                    )
                if need == 0:
                    continue
                try:
                    buffer = (raw.FPDF_WCHAR * (need // 2 + 1))()
                    got = int(
                        raw.FPDFAnnot_GetAP(annot, mode, buffer, need)
                    )
                except Exception:
                    raise _PageIssue("parse_error", "annotations") from None
                if got < 0 or got > need or got % 2:
                    raise _PageIssue(
                        "unsupported", "layout_annotation_appearance"
                    )
                data = ctypes.string_at(buffer, got)
                try:
                    text = data.decode("utf-16-le")
                except UnicodeDecodeError:
                    raise _PageIssue(
                        "unsupported", "layout_annotation_appearance"
                    ) from None
                tokens = text.replace("\x00", "").split()
                if any(token not in {"q", "Q"} for token in tokens):
                    raise _PageIssue(
                        "unsupported", "layout_annotation_appearance"
                    )
        finally:
            try:
                raw.FPDFPage_CloseAnnot(annot)
            except Exception:
                pass


def _boxes_overlap(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> bool:
    return (
        min(first[2], second[2]) > max(first[0], second[0]) + LAYOUT_EPSILON
        and min(first[3], second[3]) > max(first[1], second[1]) + LAYOUT_EPSILON
    )


def _layout_paths_ok(
    paths: list[tuple[float, float, float, float]],
    text_boxes: list[tuple[float, float, float, float]],
) -> None:
    if len(paths) > MAX_LAYOUT_PATHS:
        raise _PageIssue("unsupported", "layout_paths")
    if len(paths) * len(text_boxes) > MAX_LAYOUT_GEOMETRY_STEPS:
        raise _PageIssue("unsupported", "layout_geometry_budget")
    for path in paths:
        for text_box in text_boxes:
            if _boxes_overlap(path, text_box):
                raise _PageIssue("unsupported", "layout_path_overlap")


def _layout_line_sequence(
    chars: list[tuple[tuple[float, float, float, float], str]],
) -> str:
    """Rebuild reading order from char geometry with a bounded work budget."""

    lines: list[dict[str, Any]] = []
    steps = 0
    for box, character in chars:
        height = box[3] - box[1]
        best: dict[str, Any] | None = None
        best_overlap = 0.0
        for line in lines:
            steps += 1
            if steps > MAX_LAYOUT_GEOMETRY_STEPS:
                raise _PageIssue("unsupported", "layout_geometry_budget")
            line_box = line["box"]
            overlap = min(box[3], line_box[3]) - max(box[1], line_box[1])
            min_height = min(height, line_box[3] - line_box[1])
            if (
                min_height > 0
                and overlap >= 0.5 * min_height
                and overlap > best_overlap
            ):
                best = line
                best_overlap = overlap
        if best is None:
            lines.append({"box": list(box), "chars": [(box, character)]})
            if len(lines) > MAX_LAYOUT_LINES:
                raise _PageIssue("unsupported", "layout_geometry_budget")
            continue
        best["chars"].append((box, character))
        line_box = best["box"]
        best["box"] = [
            min(line_box[0], box[0]),
            min(line_box[1], box[1]),
            max(line_box[2], box[2]),
            max(line_box[3], box[3]),
        ]
    lines.sort(key=lambda line: (-line["box"][3], line["box"][0]))
    pieces: list[str] = []
    for line in lines:
        line["chars"].sort(key=lambda item: (item[0][0], -item[0][3]))
        pieces.extend(character for _box, character in line["chars"])
    return "".join(pieces)


def _layout_text_checks(text: str) -> None:
    if "\x00" in text:
        raise _PageIssue("parse_error", "text_nul")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise _PageIssue("parse_error", "text_encode") from None


def _layout_assemble_regions(
    region_texts: list[
        tuple[str, tuple[float, float, float, float], str]
    ],
) -> tuple[str, list[tuple[int, int]]]:
    """Join fixed regions, adding one newline only where text would glue."""

    pieces: list[str] = []
    spans: list[list[int]] = []
    length = 0
    previous_text = ""
    for _name, _rect, text in region_texts:
        if (
            pieces
            and previous_text != ""
            and text != ""
            and not previous_text.endswith("\n")
            and not text.startswith("\n")
        ):
            pieces.append("\n")
            length += 1
            spans[-1][1] = length
        start = length
        pieces.append(text)
        length += len(text)
        spans.append([start, length])
        previous_text = text
    return "".join(pieces), [(start, end) for start, end in spans]


def _layout_text_outcome(
    page: Any,
    layout_page: dict[str, Any],
    text_objects: list[
        tuple[tuple[float, float, float, float], Any]
    ],
    max_chars: int,
) -> dict[str, Any]:
    from collections import Counter

    import pypdfium2.raw as raw

    try:
        actual_bbox = _valid_box(page.get_bbox())
    except Exception:
        raise _PageIssue("parse_error", "page_bbox") from None
    if actual_bbox is None or not _same_box(
        actual_bbox, layout_page["bbox"]
    ):
        raise _PageIssue("unsupported", "layout_page_bbox")

    try:
        text_page = page.get_textpage()
    except Exception:
        raise _PageIssue("parse_error", "text_page") from None
    try:
        try:
            unit_count = int(text_page.count_chars())
        except Exception:
            raise _PageIssue("parse_error", "text_count") from None
        if unit_count < 0:
            raise _PageIssue("parse_error", "text_count")
        if unit_count > MAX_TEXT_UNITS:
            raise _PageIssue("unsupported", "text_too_large")
        if unit_count == 0:
            raise _PageIssue("unsupported", "empty_text_layer")
        try:
            raw_full = text_page.get_text_bounded(errors="strict")
        except UnicodeDecodeError:
            raise _PageIssue("parse_error", "text_decode") from None
        except Exception:
            raise _PageIssue("parse_error", "text_extract") from None
        if type(raw_full) is not str:
            raise _PageIssue("parse_error", "text_type")
        if len(raw_full) != unit_count:
            raise _PageIssue("unsupported", "layout_text_count")

        regions = _layout_region_rects(layout_page)
        region_texts: list[tuple[str, tuple[float, float, float, float], str]] = []
        for name, rect in regions:
            try:
                region_text = text_page.get_text_bounded(
                    *rect, errors="strict"
                )
            except UnicodeDecodeError:
                raise _PageIssue(
                    "parse_error", "layout_text_decode"
                ) from None
            except Exception:
                raise _PageIssue(
                    "parse_error", "layout_text_extract"
                ) from None
            if type(region_text) is not str:
                raise _PageIssue("parse_error", "layout_text_extract")
            region_text = _normalize_text(region_text)
            _layout_text_checks(region_text)
            region_texts.append((name, rect, region_text))

        object_texts: list[
            tuple[tuple[float, float, float, float], str]
        ] = []
        for box, obj in text_objects:
            object_text = _text_object_text(obj, text_page)
            _layout_text_checks(object_text)
            object_texts.append((box, object_text))

        full_text = _normalize_text(raw_full)
        _layout_text_checks(full_text)
        if len(full_text) > MAX_TEXT_UNITS:
            raise _PageIssue("unsupported", "text_too_large")
        full_ns = "".join(
            character for character in full_text if not character.isspace()
        )
        if full_ns == "":
            raise _PageIssue("unsupported", "empty_text_layer")
        full_counter = Counter(full_ns)

        object_ns = "".join(
            character
            for _box, text in object_texts
            for character in text
            if not character.isspace()
        )
        if len(object_ns) > MAX_TEXT_UNITS:
            raise _PageIssue("unsupported", "text_too_large")
        if Counter(object_ns) != full_counter:
            raise _PageIssue("unsupported", "layout_object_mismatch")

        seen_text_boxes: dict[str, list[tuple[float, float, float, float]]] = {}
        for box, text in object_texts:
            non_ws = "".join(
                character for character in text if not character.isspace()
            )
            if non_ws == "":
                continue
            for previous in seen_text_boxes.setdefault(non_ws, []):
                if _boxes_overlap(box, previous):
                    raise _PageIssue(
                        "unsupported", "layout_duplicate_object"
                    )
            seen_text_boxes[non_ws].append(box)

        region_object_counts = [Counter() for _ in regions]
        for box, text in object_texts:
            found = [
                index
                for index, (_name, rect) in enumerate(regions)
                if _box_in_rect(box, rect)
            ]
            if not found:
                raise _PageIssue("unsupported", "layout_object_crosses")
            if len(found) > 1:
                raise _PageIssue("unsupported", "layout_object_overlap")
            region_object_counts[found[0]].update(
                character
                for character in text
                if not character.isspace()
            )

        region_chars: list[
            list[tuple[tuple[float, float, float, float], str]]
        ] = [[] for _ in regions]
        region_char_counts = [Counter() for _ in regions]
        seen_chars: set[tuple[float, float, float, float, str]] = set()
        for index in range(unit_count):
            character = raw_full[index]
            try:
                code_point = int(
                    raw.FPDFText_GetUnicode(text_page.raw, index)
                )
            except Exception:
                raise _PageIssue(
                    "unsupported", "layout_char_unicode"
                ) from None
            if (
                code_point < 0
                or code_point > 0x10FFFF
                or chr(code_point) != character
            ):
                raise _PageIssue("unsupported", "layout_char_unicode")
            if character.isspace():
                continue
            try:
                char_box = _valid_box(text_page.get_charbox(index))
            except Exception:
                raise _PageIssue(
                    "unsupported", "layout_char_bounds"
                ) from None
            if char_box is None:
                raise _PageIssue("unsupported", "layout_char_bounds")
            try:
                angle = float(
                    raw.FPDFText_GetCharAngle(text_page.raw, index)
                )
            except Exception:
                raise _PageIssue(
                    "unsupported", "layout_char_bounds"
                ) from None
            if not math.isfinite(angle) or abs(angle) > LAYOUT_EPSILON:
                raise _PageIssue("unsupported", "layout_char_angle")
            found = [
                region_index
                for region_index, (_name, rect) in enumerate(regions)
                if _box_in_rect(char_box, rect)
            ]
            if not found:
                raise _PageIssue("unsupported", "layout_char_crosses")
            if len(found) > 1:
                raise _PageIssue("unsupported", "layout_char_overlap")
            key = (
                round(char_box[0], 4),
                round(char_box[1], 4),
                round(char_box[2], 4),
                round(char_box[3], 4),
                character,
            )
            if key in seen_chars:
                raise _PageIssue("unsupported", "layout_duplicate_char")
            seen_chars.add(key)
            region_index = found[0]
            region_chars[region_index].append((char_box, character))
            region_char_counts[region_index][character] += 1

        if sum(region_char_counts, Counter()) != full_counter:
            raise _PageIssue("unsupported", "layout_region_chars")

        for index, (_name, _rect, region_text) in enumerate(region_texts):
            region_ns = "".join(
                character
                for character in region_text
                if not character.isspace()
            )
            if Counter(region_ns) != region_char_counts[index]:
                raise _PageIssue("unsupported", "layout_region_chars")
            if Counter(region_ns) != region_object_counts[index]:
                raise _PageIssue("unsupported", "layout_object_mismatch")
            if _layout_line_sequence(region_chars[index]) != region_ns:
                raise _PageIssue("unsupported", "layout_reading_order")

        page_text, region_spans = _layout_assemble_regions(region_texts)
        if len(page_text) > MAX_TEXT_UNITS:
            raise _PageIssue("unsupported", "text_too_large")
        _layout_text_checks(page_text)
        if page_text.strip() == "":
            raise _PageIssue("unsupported", "empty_text_layer")
        truncated = len(page_text) > max_chars
        delivered = page_text[:max_chars]
        delivered_chars = len(delivered)
        region_meta: list[dict[str, Any]] = []
        for index, (name, rect, _region_text) in enumerate(region_texts):
            full_start, full_end = region_spans[index]
            start = min(full_start, delivered_chars)
            end = min(full_end, delivered_chars)
            region_meta.append(
                {
                    "name": name,
                    "order": index,
                    "bbox": list(rect),
                    "start": start,
                    "end": end,
                    "partial": end < full_end,
                    "sha256": hashlib.sha256(
                        delivered[start:end].encode("utf-8")
                    ).hexdigest(),
                }
            )
        return {
            "status": "truncated" if truncated else "ok",
            "text": delivered,
            "method": _LAYOUT_METHOD,
            "truncated": truncated,
            "layout": {
                "rule_version": _LAYOUT_RULE_VERSION,
                "page_bbox": list(actual_bbox),
                "source_chars": len(page_text),
                "delivered_chars": delivered_chars,
                "regions": region_meta,
            },
        }
    finally:
        try:
            text_page.close()
        except Exception:
            pass


def _analyze_page(
    page: Any,
    model_arg: str,
    max_chars: int,
    layout_page: dict[str, Any] | None = None,
) -> dict[str, Any]:
    import pypdfium2.raw as raw

    try:
        rotation = int(page.get_rotation())
    except Exception:
        raise _PageIssue("parse_error", "rotation") from None
    if rotation % 360 != 0:
        raise _PageIssue("unsupported", "rotated_page")
    try:
        width = float(page.get_width())
        height = float(page.get_height())
    except Exception:
        raise _PageIssue("parse_error", "page_size") from None
    if not (
        math.isfinite(width)
        and math.isfinite(height)
        and width > 0
        and height > 0
    ):
        raise _PageIssue("unsupported", "page_size")
    try:
        left, bottom, right, top = (
            float(value) for value in page.get_bbox()
        )
    except Exception:
        raise _PageIssue("parse_error", "page_bbox") from None
    if not all(math.isfinite(value) for value in (left, bottom, right, top)):
        raise _PageIssue("unsupported", "page_bbox")
    if right <= left or top <= bottom:
        raise _PageIssue("unsupported", "page_bbox")

    try:
        annotation_count = int(raw.FPDFPage_GetAnnotCount(page.raw))
    except Exception:
        raise _PageIssue("parse_error", "annotations") from None
    if annotation_count < 0:
        raise _PageIssue("parse_error", "annotations")
    try:
        direct_count = int(raw.FPDFPage_CountObjects(page.raw))
    except Exception:
        raise _PageIssue("parse_error", "objects") from None
    if direct_count < 0:
        raise _PageIssue("parse_error", "objects")
    if direct_count > MAX_PAGE_OBJECTS:
        raise _PageIssue("unsupported", "too_many_objects")

    text_total = 0
    active_text_boxes: list[tuple[float, float, float, float]] = []
    active_text_objects: list[
        tuple[tuple[float, float, float, float], Any]
    ] = []
    bad_text_bounds = 0
    invisible_text = 0
    inactive_text = 0
    clipped_text = 0
    clip_render_text = 0
    image_total = 0
    active_image_boxes: list[tuple[float, float, float, float]] = []
    bad_image_bounds = 0
    inactive_image = 0
    paths = 0
    active_path_boxes: list[tuple[float, float, float, float]] = []
    shading = 0
    forms = 0
    unknown = 0
    seen = 0

    try:
        for obj in page.get_objects():
            seen += 1
            if seen > MAX_PAGE_OBJECTS:
                raise _PageIssue("unsupported", "too_many_objects")
            try:
                object_type = int(obj.type)
            except Exception:
                unknown += 1
                continue
            if object_type == raw.FPDF_PAGEOBJ_TEXT:
                text_total += 1
                try:
                    active = _object_active(obj, raw)
                except Exception:
                    raise _PageIssue(
                        "unsupported", "object_state"
                    ) from None
                if not active:
                    inactive_text += 1
                    continue
                try:
                    render_mode = int(
                        raw.FPDFTextObj_GetTextRenderMode(obj.raw)
                    )
                except Exception:
                    raise _PageIssue(
                        "unsupported", "text_render_mode"
                    ) from None
                if render_mode < 0:
                    raise _PageIssue("unsupported", "text_render_mode")
                if render_mode in (3, 7):
                    invisible_text += 1
                    continue
                if layout_page is not None:
                    if render_mode in (4, 5, 6):
                        clip_render_text += 1
                    try:
                        clip_path = raw.FPDFPageObj_GetClipPath(obj.raw)
                        if not clip_path:
                            raise RuntimeError("clip_path")
                        clip_count = int(
                            raw.FPDFClipPath_CountPaths(clip_path)
                        )
                    except Exception:
                        raise _PageIssue(
                            "unsupported", "layout_text_clip"
                        ) from None
                    if clip_count != -1:
                        clipped_text += 1
                try:
                    box = _valid_box(obj.get_bounds())
                except Exception:
                    box = None
                if box is not None:
                    active_text_boxes.append(box)
                    active_text_objects.append((box, obj))
                else:
                    bad_text_bounds += 1
            elif object_type == raw.FPDF_PAGEOBJ_IMAGE:
                image_total += 1
                try:
                    active = _object_active(obj, raw)
                except Exception:
                    raise _PageIssue(
                        "unsupported", "object_state"
                    ) from None
                if not active:
                    inactive_image += 1
                    continue
                try:
                    box = _valid_box(obj.get_bounds())
                except Exception:
                    box = None
                if box is None:
                    bad_image_bounds += 1
                else:
                    active_image_boxes.append(box)
            elif object_type == raw.FPDF_PAGEOBJ_PATH:
                paths += 1
                if layout_page is not None:
                    try:
                        active = _object_active(obj, raw)
                    except Exception:
                        raise _PageIssue(
                            "unsupported", "object_state"
                        ) from None
                    if not active:
                        continue
                    try:
                        box = _valid_box(obj.get_bounds())
                    except Exception:
                        box = None
                    if box is None:
                        raise _PageIssue(
                            "unsupported", "layout_path_bounds"
                        )
                    active_path_boxes.append(box)
                    if len(active_path_boxes) > MAX_LAYOUT_PATHS:
                        raise _PageIssue("unsupported", "layout_paths")
            elif object_type == raw.FPDF_PAGEOBJ_SHADING:
                shading += 1
            elif object_type == raw.FPDF_PAGEOBJ_FORM:
                forms += 1
            else:
                unknown += 1
    except _PageIssue:
        raise
    except Exception:
        raise _PageIssue("parse_error", "object_iteration") from None

    active_images = image_total - inactive_image

    if text_total:
        if inactive_text:
            raise _PageIssue("unsupported", "inactive_text")
        if active_images > 0:
            raise _PageIssue("unsupported", "mixed_text_image")
        if invisible_text:
            raise _PageIssue("unsupported", "invisible_text")
        if shading or forms or unknown:
            raise _PageIssue("unsupported", "unsupported_objects")
        if not active_text_boxes:
            raise _PageIssue("unsupported", "text_bounds")
        if len(active_text_boxes) > MAX_TEXT_BOXES:
            raise _PageIssue("unsupported", "text_layout")
        if layout_page is not None:
            if bad_text_bounds:
                raise _PageIssue("unsupported", "text_bounds")
            if len(active_text_objects) > MAX_TEXT_BOXES:
                raise _PageIssue("unsupported", "text_layout")
            if clipped_text or clip_render_text:
                raise _PageIssue("unsupported", "layout_text_clip")
            _layout_paths_ok(active_path_boxes, active_text_boxes)
            _layout_annotation_ok(page)
            return _layout_text_outcome(
                page, layout_page, active_text_objects, max_chars
            )
        if _parallel_text_blocks(active_text_boxes, left, right):
            raise _PageIssue("unsupported", "parallel_text_blocks")
        return _text_outcome(
            _extract_text(page), "pdfium-text", max_chars
        )

    if active_images > 0:
        if paths or shading or unknown:
            raise _PageIssue("unsupported", "unsupported_objects")
        if bad_image_bounds or not active_image_boxes:
            raise _PageIssue("unsupported", "image_bounds")
        if _max_coverage(
            active_image_boxes, left, bottom, right, top
        ) < 0.90:
            raise _PageIssue("unsupported", "image_layout")
        if model_arg == "-":
            raise _PageIssue("no_text_layer", "scan_without_ocr")
        text = _ocr_page(page, width, height, model_arg)
        if text.strip() == "":
            raise _PageIssue("no_text_layer", "empty_ocr")
        return _text_outcome(text, "ocr-eng-300dpi", max_chars)

    if image_total:
        raise _PageIssue("unsupported", "inactive_image")
    if annotation_count:
        raise _PageIssue("unsupported", "annotations_only")
    if direct_count != 0 or paths or shading or forms or unknown:
        raise _PageIssue("unsupported", "no_text_content")
    if not _render_blank(page, width, height):
        raise _PageIssue("unsupported", "nonwhite_empty_page")
    return {
        "status": "blank",
        "text": None,
        "method": None,
        "truncated": False,
    }


def _page_protocol(
    page_no: int,
    *,
    status: str,
    text: str | None = None,
    method: str | None = None,
    truncated: bool = False,
    reason: str | None = None,
    detail: str | None = None,
    layout: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The single worker-side page result assembler."""

    value: dict[str, Any] = {
        "ok": True,
        "kind": "page",
        "page": page_no,
        "status": status,
    }
    if status in {"ok", "truncated"}:
        value["text"] = text
        value["method"] = method
        value["truncated"] = bool(truncated)
        if layout is not None:
            value["layout"] = layout
    elif status == "failed":
        value["reason"] = reason if reason in _PAGE_REASONS else "parse_error"
        safe = _safe_detail(detail)
        if safe is not None:
            value["detail"] = safe
    return value


def _parse_page_document(
    payload: bytes,
    page_no: int,
    model_arg: str,
    max_chars: int,
    layout_page: dict[str, Any] | None = None,
) -> dict[str, Any]:
    document, page_count = _open_pdf_document(payload)
    try:
        if page_no < 1 or page_no > page_count:
            raise _PageIssue("parse_error", "page_number")
        try:
            page = document[page_no - 1]
        except Exception:
            raise _PageIssue("corrupt", "page_load") from None
        try:
            return _analyze_page(page, model_arg, max_chars, layout_page)
        finally:
            try:
                page.close()
            except Exception:
                pass
    finally:
        try:
            document.close()
        except Exception:
            pass


def _worker_probe(args: list[str]) -> int:
    if len(args) not in (3, 4):
        _worker_emit(_worker_failure("probe", "worker_args"))
        return 0
    try:
        expected_bytes = _worker_int(args[0], 1, MAX_PDF_BYTES)
    except _WorkerFatal:
        _worker_emit(_worker_failure("probe", "worker_args"))
        return 0
    digest = args[1]
    model_arg = args[2]
    want_bboxes = len(args) == 4 and args[3] == "1"
    if _HEX_RE.fullmatch(digest) is None or model_arg == "" or (
        len(args) == 4 and args[3] not in {"0", "1"}
    ):
        _worker_emit(_worker_failure("probe", "worker_args"))
        return 0
    payload, error = _worker_read_stdin(expected_bytes, digest)
    if error is not None or payload is None:
        _worker_emit(_worker_failure("probe", error or "stdin_read"))
        return 0
    try:
        tools = _tool_versions()
    except Exception:
        _worker_emit(_worker_failure("probe", "dependency_missing"))
        return 0
    try:
        result = _probe_document(payload, model_arg, want_bboxes)
    except _WorkerFatal as failure:
        value = _worker_failure("probe", failure.code)
        value["tools"] = tools
        _worker_emit(value)
        return 0
    except Exception:
        value = _worker_failure("probe", "pdf_corrupt")
        value["tools"] = tools
        _worker_emit(value)
        return 0
    result["tools"] = tools
    return 0 if _worker_emit(result) else 1


def _worker_page(args: list[str]) -> int:
    if len(args) not in (5, 6):
        _worker_emit(_worker_failure("page", "worker_args"))
        return 0
    try:
        page_no = _worker_int(args[0], 1, MAX_PAGES)
        expected_bytes = _worker_int(args[1], 1, MAX_PDF_BYTES)
        max_chars = _worker_int(args[4], 1, MAX_PAGE_TEXT_CHARS)
    except _WorkerFatal:
        _worker_emit(_worker_failure("page", "worker_args"))
        return 0
    digest = args[2]
    model_arg = args[3]
    layout_arg = args[5] if len(args) == 6 else "-"
    if _HEX_RE.fullmatch(digest) is None or model_arg == "" or layout_arg == "":
        _worker_emit(
            _worker_failure("page", "worker_args", page=page_no)
        )
        return 0
    payload, error = _worker_read_stdin(expected_bytes, digest)
    if error is not None or payload is None:
        _worker_emit(
            _worker_failure("page", error or "stdin_read", page=page_no)
        )
        return 0
    try:
        layout_page = (
            None if layout_arg == "-" else _parse_layout_page_arg(layout_arg)
        )
        outcome = _parse_page_document(
            payload, page_no, model_arg, max_chars, layout_page
        )
    except _PageIssue as issue:
        result = _page_protocol(
            page_no,
            status="failed",
            reason=issue.reason,
            detail=issue.detail,
        )
    except _WorkerFatal as failure:
        if failure.code == "pdf_encrypted":
            reason = "encrypted"
        elif failure.code == "pdf_corrupt":
            reason = "corrupt"
        else:
            reason = "parse_error"
        result = _page_protocol(
            page_no,
            status="failed",
            reason=reason,
            detail=failure.code,
        )
    except Exception:
        result = _page_protocol(
            page_no,
            status="failed",
            reason="parse_error",
            detail="unexpected",
        )
    else:
        result = _page_protocol(page_no, **outcome)
    return 0 if _worker_emit(result) else 1


def _worker_main(argv: list[str]) -> int:
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode):
        _worker_emit(_worker_failure("worker", "launch_mode"))
        return 0
    if not argv:
        _worker_emit(_worker_failure("worker", "worker_args"))
        return 0
    mode = argv[0]
    if mode == "probe":
        return _worker_probe(argv[1:])
    if mode == "page":
        return _worker_page(argv[1:])
    _worker_emit(_worker_failure("worker", "worker_args"))
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == _WORKER_FLAG:
        raise SystemExit(_worker_main(sys.argv[2:]))
    raise SystemExit(main())
