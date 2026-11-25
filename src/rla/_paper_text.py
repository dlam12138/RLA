"""Pure contract handling for the P3 offline paper-text artifact.

The functions here consume decoded JSON values and caller-supplied bytes only.
They never open a path. Page text is an explicitly offline declaration: the
CLI type-checks and hashes the selected PDF, but this module never parses PDF
bytes and never claims that the declared page text covers the PDF's own text
layer.

Segments use one-based physical page numbers and zero-based Unicode code
point half-open intervals. A plan freezes the selected source, page evidence,
request, versions, target name, and local root identity. A caller-supplied
translation return binds the plan digest and every segment's source digest.
The artifact carries the selected source text and any supplied translation,
never unselected page text. Every rendered plan, artifact, and result is
deterministic UTF-8 JSON with sorted keys, LF, and no BOM.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

PAGES_SCHEMA = "rla-paper-pages-v1"
REQUEST_SCHEMA = "rla-paper-text-request-v1"
TRANSLATION_SCHEMA = "rla-paper-translation-v1"
PLAN_SCHEMA = "rla-paper-text-plan-v1"
ARTIFACT_SCHEMA = "rla-paper-text-artifact-v1"
RESULT_SCHEMA = "rla-paper-text-result-v1"

SCOPE_ABSTRACT = "abstract"
SCOPE_EXCERPT = "excerpt"
SCOPE_FULLTEXT = "fulltext"
SCOPES = (SCOPE_ABSTRACT, SCOPE_EXCERPT, SCOPE_FULLTEXT)

PAGE_STATUSES = ("ok", "blank", "truncated", "failed")
EXTRACTION_STATUSES = (*PAGE_STATUSES, "missing")

PAGE_FAILURE_REASONS = frozenset(
    {
        "corrupt",
        "encrypted",
        "no_text_layer",
        "parse_error",
        "timeout",
        "unsupported",
    }
)

MAX_PAGE_COUNT = 2000
MAX_SPANS = 512
MAX_SEGMENTS = 2000
MAX_SOURCE_CHARS = 1_000_000
MAX_TRANSLATION_CHARS = 1_000_000
MAX_TIMEOUT_MS = 600_000
MAX_META_CHARS = 128
MAX_PAGE_TEXT_CHARS = 1_000_000

_HEX_RE = re.compile(r"[0-9a-f]{64}")
_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")

_EVIDENCE = {
    "external_limits": "declared_only",
    "page_text_basis": "offline_declaration",
    "pdf_text_coverage": "unverified",
    "timeout_scope": "local_processing_deadline",
}


class ContractError(Exception):
    """One decoded document or caller-supplied return violates the contract."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _fail(code: str) -> None:
    raise ContractError(code)


def _is_int(value: Any) -> bool:
    return type(value) is int


def _safe_text(
    value: Any, code: str, *, max_chars: int = MAX_META_CHARS
) -> str:
    if (
        type(value) is not str
        or value == ""
        or len(value) > max_chars
    ):
        _fail(code)
    for character in value:
        if ord(character) < 32 or ord(character) == 127:
            _fail(code)
    return value


def _sha256_text(value: Any, code: str) -> str:
    if type(value) is not str or _HEX_RE.fullmatch(value) is None:
        _fail(code)
    return value


def _exact(value: Any, keys: set[str], code: str) -> None:
    if type(value) is not dict or set(value) != keys:
        _fail(code)


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonical_bytes(value: Any) -> bytes:
    """Return the canonical bytes used for plan and artifact digests."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def json_bytes(value: Any) -> bytes:
    """Render one deterministic UTF-8 JSON document with LF and no BOM."""

    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def _normalize_translation(value: Any, code: str) -> dict[str, str]:
    _exact(
        value,
        {
            "target_language",
            "producer",
            "version",
            "glossary_sha256",
        },
        code,
    )
    return {
        "target_language": _safe_text(value["target_language"], code),
        "producer": _safe_text(value["producer"], code),
        "version": _safe_text(value["version"], code),
        "glossary_sha256": _sha256_text(
            value["glossary_sha256"], code
        ),
    }


def parse_request(value: Any) -> dict[str, Any]:
    """Validate one request document and return its normalized form."""

    code = "invalid_request"
    _exact(
        value,
        {
            "schema",
            "scope",
            "page_count",
            "spans",
            "limits",
            "translation",
        },
        code,
    )
    if value["schema"] != REQUEST_SCHEMA:
        _fail(code)

    scope = value["scope"]
    if scope not in SCOPES:
        _fail(code)

    page_count = value["page_count"]
    if (
        not _is_int(page_count)
        or page_count < 1
        or page_count > MAX_PAGE_COUNT
    ):
        _fail(code)

    spans = value["spans"]
    if type(spans) is not list:
        _fail(code)
    normalized_spans: list[dict[str, int]] = []
    if scope == SCOPE_FULLTEXT:
        if spans:
            _fail(code)
    else:
        if len(spans) < 1 or len(spans) > MAX_SPANS:
            _fail(code)
        previous_page = 0
        previous_end = 0
        for span in spans:
            _exact(span, {"page", "start", "end"}, code)
            page = span["page"]
            start = span["start"]
            end = span["end"]
            if not _is_int(page) or not _is_int(start) or not _is_int(end):
                _fail(code)
            if page < 1 or page > page_count:
                _fail(code)
            if start < 0 or end <= start or end > MAX_SOURCE_CHARS:
                _fail(code)
            if page < previous_page:
                _fail(code)
            if page == previous_page and start < previous_end:
                _fail(code)
            normalized_spans.append(
                {"page": page, "start": start, "end": end}
            )
            previous_page = page
            previous_end = end

    limits = value["limits"]
    _exact(
        limits,
        {"max_source_chars", "max_translation_chars", "timeout_ms"},
        code,
    )
    max_source_chars = limits["max_source_chars"]
    max_translation_chars = limits["max_translation_chars"]
    timeout_ms = limits["timeout_ms"]
    if (
        not _is_int(max_source_chars)
        or max_source_chars < 1
        or max_source_chars > MAX_SOURCE_CHARS
    ):
        _fail(code)
    if (
        not _is_int(max_translation_chars)
        or max_translation_chars < 1
        or max_translation_chars > MAX_TRANSLATION_CHARS
    ):
        _fail(code)
    if (
        not _is_int(timeout_ms)
        or timeout_ms < 1
        or timeout_ms > MAX_TIMEOUT_MS
    ):
        _fail(code)

    translation = value["translation"]
    if translation is not None:
        translation = _normalize_translation(translation, code)

    return {
        "schema": REQUEST_SCHEMA,
        "scope": scope,
        "page_count": page_count,
        "spans": normalized_spans,
        "limits": {
            "max_source_chars": max_source_chars,
            "max_translation_chars": max_translation_chars,
            "timeout_ms": timeout_ms,
        },
        "translation": translation,
    }


def parse_pages(value: Any, page_count: int) -> dict[str, Any]:
    """Validate one page-text document against the requested page count."""

    code = "invalid_pages"
    _exact(
        value,
        {
            "schema",
            "source_sha256",
            "source_bytes",
            "parser",
            "pages",
        },
        code,
    )
    if value["schema"] != PAGES_SCHEMA:
        _fail(code)

    source_sha256 = _sha256_text(value["source_sha256"], code)
    source_bytes = value["source_bytes"]
    if not _is_int(source_bytes) or source_bytes < 0:
        _fail(code)

    parser = value["parser"]
    _exact(parser, {"name", "version"}, code)
    normalized_parser = {
        "name": _safe_text(parser["name"], code),
        "version": _safe_text(parser["version"], code),
    }

    entries = value["pages"]
    if type(entries) is not list or len(entries) > MAX_PAGE_COUNT:
        _fail(code)

    pages: dict[int, dict[str, Any]] = {}
    counts = {status: 0 for status in PAGE_STATUSES}
    previous_page = 0
    for entry in entries:
        if type(entry) is not dict:
            _fail(code)
        page = entry.get("page")
        status = entry.get("status")
        if type(status) is not str or status not in PAGE_STATUSES:
            _fail(code)
        if not _is_int(page) or page < 1 or page > page_count:
            _fail(code)
        if page <= previous_page:
            _fail(code)
        previous_page = page

        if status in {"ok", "truncated"}:
            _exact(entry, {"page", "status", "text"}, code)
            text = entry["text"]
            if (
                type(text) is not str
                or text == ""
                or len(text) > MAX_PAGE_TEXT_CHARS
            ):
                _fail(code)
            pages[page] = {"status": status, "text": text}
        elif status == "blank":
            _exact(entry, {"page", "status"}, code)
            pages[page] = {"status": "blank"}
        elif status == "failed":
            keys = set(entry)
            if keys == {"page", "status"}:
                reason = None
            elif keys == {"page", "status", "reason"}:
                reason = entry["reason"]
                if (
                    type(reason) is not str
                    or reason not in PAGE_FAILURE_REASONS
                ):
                    _fail(code)
            else:
                _fail(code)
            pages[page] = {"status": "failed", "reason": reason}
        else:
            _fail(code)
        counts[status] += 1

    return {
        "schema": PAGES_SCHEMA,
        "source_sha256": source_sha256,
        "source_bytes": source_bytes,
        "parser": normalized_parser,
        "pages": pages,
        "counts": counts,
    }


def _segment(
    segment_id: str,
    page: int,
    start: int | None,
    end: int | None,
    extraction: str,
    reason: str | None,
    page_reason: str | None,
    source_text: str | None,
) -> dict[str, Any]:
    if source_text is None:
        source_sha256 = None
        source_chars = 0
    else:
        source_sha256 = _sha256_bytes(source_text.encode("utf-8"))
        source_chars = len(source_text)
    return {
        "id": segment_id,
        "page": page,
        "start": start,
        "end": end,
        "source_sha256": source_sha256,
        "source_chars": source_chars,
        "extraction": extraction,
        "extraction_reason": reason,
        "page_reason": page_reason,
        "translatable": source_chars > 0,
        "source_text": source_text,
    }


def _fulltext_segment(page: int, entry: dict[str, Any] | None) -> dict:
    segment_id = f"p{page:04d}-full"
    if entry is None:
        return _segment(
            segment_id, page, None, None, "missing", "missing_page", None,
            None,
        )
    status = entry["status"]
    if status == "blank":
        return _segment(segment_id, page, 0, 0, "blank", None, None, None)
    if status == "failed":
        return _segment(
            segment_id,
            page,
            None,
            None,
            "failed",
            "page_failed",
            entry["reason"],
            None,
        )
    text = entry["text"]
    reason = "truncated_page" if status == "truncated" else None
    return _segment(
        segment_id, page, 0, len(text), status, reason, None, text
    )


def _span_segment(
    span: dict[str, int], page_map: dict[int, dict[str, Any]]
) -> dict:
    page = span["page"]
    start = span["start"]
    end = span["end"]
    segment_id = f"p{page:04d}-c{start:08d}-{end:08d}"
    entry = page_map.get(page)
    if entry is None:
        return _segment(
            segment_id, page, start, end, "missing", "missing_page", None,
            None,
        )
    status = entry["status"]
    if status == "blank":
        return _segment(
            segment_id, page, start, end, "blank", "blank_page", None, None
        )
    if status == "failed":
        return _segment(
            segment_id,
            page,
            start,
            end,
            "failed",
            "page_failed",
            entry["reason"],
            None,
        )
    text = entry["text"]
    if end > len(text):
        if status == "ok":
            raise ContractError("span_out_of_range")
        return _segment(
            segment_id,
            page,
            start,
            end,
            "truncated",
            "span_unprovable",
            None,
            None,
        )
    reason = "truncated_page" if status == "truncated" else None
    return _segment(
        segment_id, page, start, end, status, reason, None, text[start:end]
    )


def _segments(
    request: dict[str, Any], pages: dict[str, Any]
) -> list[dict[str, Any]]:
    page_map = pages["pages"]
    if request["scope"] == SCOPE_FULLTEXT:
        return [
            _fulltext_segment(page, page_map.get(page))
            for page in range(1, request["page_count"] + 1)
        ]
    return [
        _span_segment(span, page_map) for span in request["spans"]
    ]


def _scope_pages(request: dict[str, Any]) -> list[int]:
    if request["scope"] == SCOPE_FULLTEXT:
        return list(range(1, request["page_count"] + 1))
    result: list[int] = []
    for span in request["spans"]:
        if not result or result[-1] != span["page"]:
            result.append(span["page"])
    return result


def build_plan(
    *,
    pdf_name: str,
    pdf_sha256: str,
    pdf_bytes: int,
    pages_name: str,
    pages_file_bytes: int,
    pages_sha256: str,
    pages_value: Any,
    request_name: str,
    request_file_bytes: int,
    request_sha256: str,
    request_value: Any,
    output_name: str,
    root_sha256: str,
) -> tuple[dict[str, Any], str]:
    """Freeze one plan and return it with its canonical SHA-256."""

    request = parse_request(request_value)
    pages = parse_pages(pages_value, request["page_count"])
    if (
        pages["source_sha256"] != pdf_sha256
        or pages["source_bytes"] != pdf_bytes
    ):
        raise ContractError("source_mismatch")

    segments = _segments(request, pages)
    source_chars = sum(
        segment["source_chars"] for segment in segments
    )
    if source_chars > request["limits"]["max_source_chars"]:
        raise ContractError("source_quota_exceeded")

    scope_pages = _scope_pages(request)
    scope_counts = {"missing": 0, **{status: 0 for status in PAGE_STATUSES}}
    for page in scope_pages:
        entry = pages["pages"].get(page)
        status = "missing" if entry is None else entry["status"]
        scope_counts[status] += 1

    extraction_counts = {
        status: 0 for status in EXTRACTION_STATUSES
    }
    for segment in segments:
        extraction_counts[segment["extraction"]] += 1

    if request["scope"] == SCOPE_FULLTEXT:
        extraction_complete = all(
            segment["extraction"] in {"ok", "blank"}
            for segment in segments
        )
    else:
        extraction_complete = all(
            segment["extraction"] == "ok" for segment in segments
        )

    reasons = sorted(
        {
            segment["extraction_reason"]
            for segment in segments
            if segment["extraction_reason"] is not None
        }
    )

    plan = {
        "schema": PLAN_SCHEMA,
        "inputs": {
            "pdf": {
                "name": pdf_name,
                "bytes": pdf_bytes,
                "sha256": pdf_sha256,
            },
            "pages": {
                "name": pages_name,
                "bytes": pages_file_bytes,
                "sha256": pages_sha256,
            },
            "request": {
                "name": request_name,
                "bytes": request_file_bytes,
                "sha256": request_sha256,
            },
        },
        "target": {
            "artifact": output_name,
            "artifact_schema": ARTIFACT_SCHEMA,
            "root_sha256": root_sha256,
        },
        "request": request,
        "parser": pages["parser"],
        "pages": {
            "declared": dict(pages["counts"]),
            "scope": {"pages": len(scope_pages), **scope_counts},
        },
        "segments": segments,
        "coverage": {
            "extraction_status": (
                "complete" if extraction_complete else "partial"
            ),
            "translation_required": request["translation"] is not None,
            "segments_total": len(segments),
            "segments_with_source": sum(
                1
                for segment in segments
                if segment["source_text"] is not None
            ),
            "segments_translatable": sum(
                1 for segment in segments if segment["translatable"]
            ),
            "source_chars": source_chars,
            "source_limit": request["limits"]["max_source_chars"],
            "extraction": extraction_counts,
        },
        "reasons": reasons,
        "evidence": dict(_EVIDENCE),
        "output_schema": ARTIFACT_SCHEMA,
    }
    return plan, _sha256_bytes(canonical_bytes(plan))


def render_plan(plan: dict[str, Any], plan_sha256: str) -> bytes:
    """Render the frozen plan document, including its digest."""

    document = dict(plan)
    document["plan_sha256"] = plan_sha256
    return json_bytes(document)


def parse_translation(
    value: Any,
    *,
    plan_sha256: str,
    segments: list[dict[str, Any]],
    metadata: dict[str, str],
    max_translation_chars: int,
) -> dict[str, Any]:
    """Validate one caller-supplied translation return.

    The return must bind the frozen plan and every supplied segment's source
    digest. Missing segments are allowed and become partial coverage; extra,
    duplicate, non-translatable, or wrongly bound segments are rejected.
    """

    code = "invalid_translation"
    if type(value) is not dict:
        _fail(code)
    keys = set(value)
    if not {"schema", "plan_sha256", "segments"} <= keys:
        _fail(code)
    if keys - {"schema", "plan_sha256", "segments", "translation"}:
        _fail(code)
    if value["schema"] != TRANSLATION_SCHEMA:
        _fail(code)

    returned_plan = _sha256_text(value["plan_sha256"], code)
    if returned_plan != plan_sha256:
        raise ContractError("translation_mismatch")

    returned_metadata = None
    if "translation" in value:
        returned_metadata = _normalize_translation(
            value["translation"], code
        )
        if returned_metadata != metadata:
            raise ContractError("translation_mismatch")

    items = value["segments"]
    if type(items) is not list or len(items) > len(segments):
        raise ContractError("translation_mismatch")

    planned = {segment["id"]: segment for segment in segments}
    returns: dict[str, dict[str, str]] = {}
    total_chars = 0
    for item in items:
        if type(item) is not dict:
            _fail(code)
        item_keys = set(item)
        if item_keys == {"id", "source_sha256", "text"}:
            kind = "text"
        elif item_keys == {"id", "source_sha256", "error"}:
            kind = "error"
        else:
            _fail(code)

        segment_id = item["id"]
        if type(segment_id) is not str:
            _fail(code)
        segment = planned.get(segment_id)
        if segment is None:
            raise ContractError("translation_mismatch")
        if segment_id in returns:
            raise ContractError("translation_mismatch")

        source_sha256 = _sha256_text(item["source_sha256"], code)
        if source_sha256 != segment["source_sha256"]:
            raise ContractError("translation_mismatch")
        if not segment["translatable"]:
            raise ContractError("translation_mismatch")

        if kind == "text":
            text = item["text"]
            if type(text) is not str or text == "":
                _fail(code)
            if len(text) > max_translation_chars:
                raise ContractError("translation_quota_exceeded")
            total_chars += len(text)
            returns[segment_id] = {"text": text}
        else:
            error = item["error"]
            if type(error) is not str or _CODE_RE.fullmatch(error) is None:
                _fail(code)
            returns[segment_id] = {"error": error}

    if total_chars > max_translation_chars:
        raise ContractError("translation_quota_exceeded")
    return {"segments": returns, "metadata": returned_metadata}


def compose_artifact(
    plan: dict[str, Any],
    plan_sha256: str,
    *,
    translation_name: str | None,
    translation_bytes: bytes | None,
    translation_value: Any,
) -> tuple[dict[str, Any], bytes]:
    """Apply one optional translation return and render the artifact."""

    if translation_bytes is None:
        if translation_name is not None or translation_value is not None:
            raise ContractError("translation_unexpected")
    elif translation_name is None or translation_value is None:
        raise ContractError("invalid_translation")

    request = plan["request"]
    metadata = request["translation"]
    returns: dict[str, dict[str, str]] = {}
    returned_metadata = None
    if metadata is None:
        if translation_bytes is not None:
            raise ContractError("translation_unexpected")
    elif translation_bytes is not None:
        parsed = parse_translation(
            translation_value,
            plan_sha256=plan_sha256,
            segments=plan["segments"],
            metadata=metadata,
            max_translation_chars=request["limits"][
                "max_translation_chars"
            ],
        )
        returns = parsed["segments"]
        returned_metadata = parsed["metadata"]

    artifact_segments: list[dict[str, Any]] = []
    translated = 0
    missing = 0
    failed = 0
    translation_chars = 0
    for segment in plan["segments"]:
        text = None
        error = None
        if metadata is None:
            translation = "not_requested"
        elif not segment["translatable"]:
            translation = "not_applicable"
        else:
            item = returns.get(segment["id"])
            if item is None:
                translation = "missing"
                missing += 1
            elif "text" in item:
                translation = "ok"
                text = item["text"]
                translation_chars += len(text)
                translated += 1
            else:
                translation = "failed"
                error = item["error"]
                failed += 1

        artifact_segments.append(
            {
                "id": segment["id"],
                "page": segment["page"],
                "start": segment["start"],
                "end": segment["end"],
                "source_sha256": segment["source_sha256"],
                "source_chars": segment["source_chars"],
                "source_text": segment["source_text"],
                "extraction": segment["extraction"],
                "extraction_reason": segment["extraction_reason"],
                "page_reason": segment["page_reason"],
                "translatable": segment["translatable"],
                "translation": translation,
                "translation_chars": (
                    len(text) if text is not None else 0
                ),
                "translation_sha256": (
                    _sha256_bytes(text.encode("utf-8"))
                    if text is not None
                    else None
                ),
                "translation_error": error,
                "translation_text": text,
            }
        )

    if metadata is None:
        translation_status = "not_requested"
    elif missing == 0 and failed == 0:
        translation_status = "complete"
    else:
        translation_status = "partial"

    reasons = set(plan["reasons"])
    if missing:
        reasons.add("translation_missing")
    if failed:
        reasons.add("translation_failed")

    extraction_complete = (
        plan["coverage"]["extraction_status"] == "complete"
    )
    artifact_complete = extraction_complete and translation_status in {
        "not_requested",
        "complete",
    }

    translation_return = None
    if translation_bytes is not None:
        translation_return = {
            "name": translation_name,
            "bytes": len(translation_bytes),
            "sha256": _sha256_bytes(translation_bytes),
            "segments": len(translation_value["segments"]),
            "metadata": returned_metadata,
        }

    evidence = dict(plan["evidence"])
    if metadata is None:
        evidence["translation_basis"] = "not_requested"
    elif translation_bytes is None:
        evidence["translation_basis"] = "not_supplied"
    else:
        evidence["translation_basis"] = "caller_supplied"

    coverage = dict(plan["coverage"])
    coverage.update(
        {
            "translation_status": translation_status,
            "segments_translated": translated,
            "segments_translation_missing": missing,
            "segments_translation_failed": failed,
            "translation_chars": translation_chars,
            "translation_limit": request["limits"][
                "max_translation_chars"
            ],
        }
    )

    artifact = {
        "schema": ARTIFACT_SCHEMA,
        "plan_sha256": plan_sha256,
        "status": "complete" if artifact_complete else "partial",
        "target": plan["target"],
        "inputs": plan["inputs"],
        "translation_return": translation_return,
        "request": request,
        "parser": plan["parser"],
        "pages": plan["pages"],
        "coverage": coverage,
        "reasons": sorted(reasons),
        "segments": artifact_segments,
        "evidence": evidence,
        "output_schema": ARTIFACT_SCHEMA,
    }
    return artifact, json_bytes(artifact)


def result_document(
    command: str,
    status: str,
    artifact: dict[str, Any],
    artifact_bytes: bytes,
) -> dict[str, Any]:
    """Build the stdout result for a submit or verify delivery."""

    translation_return = artifact["translation_return"]
    return {
        "schema": RESULT_SCHEMA,
        "command": command,
        "status": status,
        "plan_sha256": artifact["plan_sha256"],
        "artifact": artifact["target"]["artifact"],
        "artifact_status": artifact["status"],
        "artifact_sha256": _sha256_bytes(artifact_bytes),
        "translation_return_sha256": (
            translation_return["sha256"]
            if translation_return is not None
            else None
        ),
        "coverage": artifact["coverage"],
        "reasons": artifact["reasons"],
    }
