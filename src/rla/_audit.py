"""Pure validation for the synthetic manifest v1 audit contract.

The functions in this module consume bytes and decoded JSON values only. They
never open or probe a path, and the generated summary never contains titles,
work identifiers, unknown field names or values, paths, or exception text.
"""

from __future__ import annotations

import json
import re
from typing import Any

MANIFEST_KIND = "synthetic_manifest"
SUMMARY_KIND = "audit_summary"
SCHEMA_VERSION = 1
MAX_RECORDS = 10_000

_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_TITLE_WHITESPACE = " \t\r\n"
_ATTACHMENT_KEYS = ("pdf", "si")
_ATTACHMENT_STATUSES = frozenset(
    {"present", "missing", "unknown", "not_expected"}
)
_MANIFEST_KEYS = frozenset(
    {"kind", "schema_version", "manifest_id", "records"}
)
_RECORD_KEYS = frozenset({"title", "work_id", "attachments"})


class _InvalidJson(ValueError):
    """Internal marker for a rejected JSON document."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _InvalidJson
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise _InvalidJson


def _check_text(value: Any) -> None:
    if isinstance(value, str):
        for character in value:
            if 0xD800 <= ord(character) <= 0xDFFF:
                raise _InvalidJson
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_text(key)
            _check_text(item)
    elif isinstance(value, list):
        for item in value:
            _check_text(item)


def _finding(
    code: str, record_indices: list[int], field: str
) -> dict[str, Any]:
    return {
        "code": code,
        "record_indices": sorted(set(record_indices)),
        "field": field,
    }


def error_summary(code: str, field: str) -> dict[str, Any]:
    """Return a manifest-level error summary with no usable counts."""

    return {
        "kind": SUMMARY_KIND,
        "schema_version": SCHEMA_VERSION,
        "manifest_id": None,
        "status": "error",
        "counts": None,
        "findings": [_finding(code, [], field)],
    }


def decode_json(data: bytes) -> Any:
    """Strictly decode one UTF-8 JSON document or raise ``_InvalidJson``.

    The decoder is shared by the synthetic v1 audit and the CSL intake
    prototype. It rejects a BOM, duplicate object keys at any depth, the
    ``NaN``/``Infinity``/``-Infinity`` literals, unpaired surrogates, and
    excessive nesting. Callers interpret the decoded root themselves.
    """

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _InvalidJson from exc

    if text.startswith("\ufeff"):
        raise _InvalidJson

    try:
        value = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        _check_text(value)
    except _InvalidJson:
        raise
    except (
        json.JSONDecodeError,
        UnicodeDecodeError,
        ValueError,
        RecursionError,
    ) as exc:
        raise _InvalidJson from exc

    return value


def audit_bytes(data: bytes) -> dict[str, Any]:
    """Validate one complete manifest byte string and return its summary."""

    try:
        value = decode_json(data)
    except _InvalidJson:
        return error_summary("invalid_json", "manifest")

    return audit_manifest(value)


def audit_manifest(value: Any) -> dict[str, Any]:
    """Validate a parsed manifest value and produce the audit summary."""

    if not isinstance(value, dict):
        return error_summary("invalid_manifest", "manifest")

    if "kind" not in value:
        return error_summary("invalid_manifest", "kind")
    kind = value["kind"]
    if not isinstance(kind, str) or kind != MANIFEST_KIND:
        return error_summary("invalid_manifest", "kind")

    if "schema_version" not in value:
        return error_summary("invalid_manifest", "schema_version")
    schema_version = value["schema_version"]
    if type(schema_version) is not int:
        return error_summary("invalid_manifest", "schema_version")
    if schema_version != SCHEMA_VERSION:
        return error_summary("unsupported_version", "schema_version")

    manifest_id = value.get("manifest_id")
    if not isinstance(manifest_id, str) or _ID_RE.fullmatch(manifest_id) is None:
        return error_summary("invalid_manifest", "manifest_id")

    records = value.get("records")
    if not isinstance(records, list):
        return error_summary("invalid_manifest", "records")
    if len(records) > MAX_RECORDS:
        return error_summary("invalid_manifest", "records")

    findings: list[dict[str, Any]] = []
    if set(value) - _MANIFEST_KEYS:
        findings.append(_finding("unknown_field", [], "manifest"))

    checked = 0
    checked_identities: list[tuple[int, str | None]] = []
    for index, record in enumerate(records):
        record_findings, was_checked, work_id = _check_record(index, record)
        findings.extend(record_findings)
        if was_checked:
            checked += 1
            checked_identities.append((index, work_id))

    groups: dict[str, list[int]] = {}
    for index, work_id in checked_identities:
        if work_id is not None:
            groups.setdefault(work_id, []).append(index)
    for members in groups.values():
        if len(members) >= 2:
            findings.append(
                _finding("duplicate_identity", members, "work_id")
            )

    findings.sort(
        key=lambda item: (
            item["record_indices"],
            item["code"],
            item["field"],
        )
    )

    total = len(records)
    skipped = total - checked
    if total > 0 and checked == 0:
        status = "error"
    elif skipped > 0:
        status = "partial"
    else:
        status = "complete"

    return {
        "kind": SUMMARY_KIND,
        "schema_version": SCHEMA_VERSION,
        "manifest_id": manifest_id,
        "status": status,
        "counts": {
            "total": total,
            "checked": checked,
            "skipped": skipped,
        },
        "findings": findings,
    }


def _check_record(
    index: int, record: Any
) -> tuple[list[dict[str, Any]], bool, str | None]:
    if not isinstance(record, dict):
        return [_finding("invalid_record", [index], "record")], False, None

    invalid_fields: list[str] = []

    if "title" in record:
        title = record["title"]
        if title is None:
            title_missing = True
        elif isinstance(title, str):
            title_missing = title.strip(_TITLE_WHITESPACE) == ""
        else:
            title_missing = False
            invalid_fields.append("title")
    else:
        title_missing = True

    work_id: str | None = None
    identity_unknown = False
    if "work_id" in record:
        candidate = record["work_id"]
        if candidate is None:
            identity_unknown = True
        elif (
            isinstance(candidate, str)
            and _ID_RE.fullmatch(candidate) is not None
        ):
            work_id = candidate
        else:
            invalid_fields.append("work_id")
    else:
        identity_unknown = True

    attachment_findings: list[dict[str, Any]] = []
    attachment_extra_keys = False
    if "attachments" not in record or record["attachments"] is None:
        attachment_statuses: dict[str, str | None] = {"pdf": None, "si": None}
    else:
        attachments = record["attachments"]
        if not isinstance(attachments, dict):
            invalid_fields.append("attachments")
            attachment_statuses = {}
        else:
            attachment_statuses = {}
            for category in _ATTACHMENT_KEYS:
                if category not in attachments or attachments[category] is None:
                    attachment_statuses[category] = None
                else:
                    declared = attachments[category]
                    if (
                        isinstance(declared, str)
                        and declared in _ATTACHMENT_STATUSES
                    ):
                        attachment_statuses[category] = declared
                    else:
                        invalid_fields.append(f"attachments.{category}")
            attachment_extra_keys = bool(
                set(attachments) - set(_ATTACHMENT_KEYS)
            )

    if invalid_fields:
        return (
            [
                _finding("invalid_record", [index], field)
                for field in invalid_fields
            ],
            False,
            None,
        )

    findings: list[dict[str, Any]] = []
    if title_missing:
        findings.append(_finding("missing_field", [index], "title"))
    if identity_unknown:
        findings.append(_finding("identity_unknown", [index], "work_id"))

    for category in _ATTACHMENT_KEYS:
        declared = attachment_statuses.get(category)
        if declared == "missing":
            findings.append(
                _finding(
                    "attachment_missing", [index], f"attachments.{category}"
                )
            )
        elif declared is None or declared == "unknown":
            findings.append(
                _finding(
                    "attachment_unknown", [index], f"attachments.{category}"
                )
            )

    if set(record) - _RECORD_KEYS:
        findings.append(_finding("unknown_field", [index], "record"))
    if attachment_extra_keys:
        findings.append(_finding("unknown_field", [index], "attachments"))

    return findings, True, work_id
