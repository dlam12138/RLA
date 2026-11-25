"""Pure contracts for two explicitly selected plugin result documents.

The PDF2zh contract checks one caller-selected original PDF, one or two
caller-selected translated PDFs, and an optional reply document with the
public v4.1.8 success shape. Reply paths are data only: only the selected
direct child files are opened and hashed. The Jasminum contract compares two
caller-retained Zotero item snapshots, rejects identity or version conflicts,
and projects a conservative CSL record from the after snapshot.

This module performs no file I/O and no network access. The command line
layer supplies bytes, sizes, and digests.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
from typing import Any

from . import _zotero_local

PDF2ZH_SCHEMA = "rla-plugin-result-pdf2zh-v1"
JASMINUM_SCHEMA = "rla-plugin-result-jasminum-v1"
SNAPSHOT_SCHEMA = "rla-zotero-item-snapshot-v1"
AUDITED_FIELDS = (
    "itemType",
    "title",
    "DOI",
    "publicationTitle",
    "date",
    "creators",
    "language",
)
_ASCII_WHITESPACE = " \t\r\n"
_ISO_DATE_RE = re.compile(
    r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?"
)
_SNAPSHOT_KEYS = frozenset({"schema", "server_id", "item"})
_NON_REGULAR_TYPES = frozenset({"attachment", "note", "annotation"})
_CSL_TYPES = {
    "journalArticle": "article-journal",
    "conferencePaper": "paper-conference",
    "book": "book",
    "bookSection": "chapter",
    "thesis": "thesis",
    "report": "report",
    "webpage": "webpage",
    "manuscript": "manuscript",
    "preprint": "article",
}


class PluginResultError(Exception):
    """A fixed plugin-result diagnostic with no document content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _nonblank_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip(_ASCII_WHITESPACE) != ""


def _same_json(left: Any, right: Any) -> bool:
    try:
        return json.dumps(
            left,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ) == json.dumps(
            right,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError):
        return False


def _reject_nonfinite(value: Any, code: str) -> None:
    """Reject JSON numbers that overflowed to a non-finite Python float.

    The shared strict decoder accepts the JSON number grammar, but Python's
    binary float cannot represent every literal losslessly. A literal such as
    ``1e999`` arrives as ``inf``; if it were allowed through one view and
    rejected only during output in another, the two Jasminum views would
    disagree about the same input. Reject it before comparison or projection.
    """

    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            raise PluginResultError(code)
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def _plain_reply_name(value: Any) -> str:
    if not isinstance(value, str):
        raise PluginResultError("reply_invalid")
    if value in {"", ".", ".."}:
        raise PluginResultError("reply_invalid")
    if any(character in '<>:"/\\|?*' for character in value):
        raise PluginResultError("reply_invalid")
    if any(
        ord(character) < 0x20 or ord(character) == 0x7F
        for character in value
    ):
        raise PluginResultError("reply_invalid")
    if value.endswith((" ", ".")):
        raise PluginResultError("reply_invalid")
    return value


def parse_pdf2zh_reply(value: Any) -> dict[str, Any]:
    """Validate one v4.1.8 success reply and return path-free metadata."""

    if type(value) is not dict:
        raise PluginResultError("reply_invalid")
    status = value.get("status")
    if status == "error":
        raise PluginResultError("reply_status_error")
    if status == "accepted":
        raise PluginResultError("reply_status_accepted")
    if status != "success":
        raise PluginResultError("reply_invalid")

    file_list = value.get("fileList")
    file_paths = value.get("filePaths")
    output_dir = value.get("outputDir")
    if not isinstance(file_list, list) or not isinstance(file_paths, list):
        raise PluginResultError("reply_invalid")
    if not isinstance(output_dir, str) or output_dir == "":
        raise PluginResultError("reply_invalid")
    if len(file_list) != len(file_paths):
        raise PluginResultError("reply_invalid")

    names: list[str] = []
    for name, path in zip(file_list, file_paths):
        checked = _plain_reply_name(name)
        if not isinstance(path, str) or path == "":
            raise PluginResultError("reply_invalid")
        basename = os.path.basename(path)
        if os.path.normcase(basename) != os.path.normcase(checked):
            raise PluginResultError("reply_invalid")
        names.append(checked)

    normalized = [os.path.normcase(name) for name in names]
    if len(set(normalized)) != len(normalized):
        raise PluginResultError("reply_invalid")
    return {"status": "success", "file_count": len(names), "names": names}


def match_pdf2zh_selection(
    reply: dict[str, Any], selected_names: list[str]
) -> None:
    """Require every selected translation basename in the reply manifest."""

    listed = {os.path.normcase(name) for name in reply["names"]}
    for name in selected_names:
        if os.path.normcase(name) not in listed:
            raise PluginResultError("reply_selection_missing")


def build_pdf2zh_result(
    original: dict[str, Any],
    translations: list[dict[str, Any]],
    reply: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compose the deterministic PDF2zh evidence document."""

    return {
        "schema": PDF2ZH_SCHEMA,
        "tool": "pdf2zh",
        "status": "complete",
        "original": original,
        "translations": translations,
        "reply": reply,
        "manifest_match": (
            "all_selected_names_present"
            if reply is not None
            else "not_applicable"
        ),
        "claims": {
            "relation": "caller_declared",
            "page_segment_alignment": "unverified",
            "translation_quality": "unverified",
            "p3_review": "not_performed",
        },
        "verification": {
            "pdf_body_parsed": False,
            "reply_paths_opened": False,
            "selected_files_only": True,
        },
    }


def parse_snapshot(value: Any, expected_key: str) -> dict[str, Any]:
    """Validate one caller-retained Zotero item snapshot wrapper."""

    if type(value) is not dict or set(value) != _SNAPSHOT_KEYS:
        raise PluginResultError("snapshot_invalid")
    _reject_nonfinite(value, "snapshot_invalid")
    if value["schema"] != SNAPSHOT_SCHEMA:
        raise PluginResultError("snapshot_schema")
    try:
        server_id = _zotero_local._checked_server_id(value["server_id"])
    except _zotero_local.ZoteroError:
        raise PluginResultError("snapshot_invalid") from None

    item = value["item"]
    if type(item) is not dict:
        raise PluginResultError("snapshot_invalid")
    library = item.get("library")
    if (
        not isinstance(library, dict)
        or library.get("type") != "user"
    ):
        raise PluginResultError("snapshot_not_personal_library")
    data = item.get("data")
    if type(data) is not dict:
        raise PluginResultError("snapshot_invalid")
    if (
        item.get("key") != expected_key
        or data.get("key") != expected_key
    ):
        raise PluginResultError("snapshot_item_mismatch")

    item_type = data.get("itemType")
    if not isinstance(item_type, str) or item_type == "":
        raise PluginResultError("snapshot_invalid")
    if item_type in _NON_REGULAR_TYPES:
        raise PluginResultError("snapshot_not_regular_item")
    parent = data.get("parentItem")
    if parent is not None and parent is not False:
        raise PluginResultError("snapshot_not_regular_item")

    try:
        version, library_id, data, item_type = (
            _zotero_local._parse_envelope(item, expected_key)
        )
    except _zotero_local.ZoteroError as exc:
        if exc.code == "deleted_item":
            raise PluginResultError("snapshot_deleted") from None
        if exc.code == "not_regular_item":
            raise PluginResultError("snapshot_not_regular_item") from None
        raise PluginResultError("snapshot_invalid") from None

    return {
        "server_id": server_id,
        "item_key": expected_key,
        "version": version,
        "library_id": library_id,
        "data": data,
        "item_type": item_type,
    }


def compare_snapshots(
    before: dict[str, Any], after: dict[str, Any]
) -> dict[str, Any]:
    """Compare audited fields and enforce identity and version rules."""

    if before["server_id"] != after["server_id"]:
        raise PluginResultError("snapshot_instance_mismatch")
    if before["library_id"] != after["library_id"]:
        raise PluginResultError("snapshot_library_mismatch")
    if before["item_key"] != after["item_key"]:
        raise PluginResultError("snapshot_item_mismatch")
    if after["version"] < before["version"]:
        raise PluginResultError("snapshot_version_regressed")

    fields: list[dict[str, Any]] = []
    changed_fields: list[str] = []
    for field in AUDITED_FIELDS:
        before_value = before["data"].get(field)
        after_value = after["data"].get(field)
        changed = not _same_json(before_value, after_value)
        fields.append(
            {
                "field": field,
                "before": before_value,
                "after": after_value,
                "changed": changed,
            }
        )
        if changed:
            changed_fields.append(field)

    if after["version"] == before["version"] and changed_fields:
        raise PluginResultError("snapshot_version_conflict")

    return {
        "fields": fields,
        "changed_fields": changed_fields,
        "same_version": after["version"] == before["version"],
    }


def _author_entry(creator: dict[str, Any]) -> dict[str, str] | None:
    name = creator.get("name")
    if _nonblank_text(name):
        return {"literal": name}

    entry: dict[str, str] = {}
    family = creator.get("lastName")
    given = creator.get("firstName")
    if _nonblank_text(family):
        entry["family"] = family
    if _nonblank_text(given):
        entry["given"] = given
    return entry or None


def project_date(value: Any) -> dict[str, Any]:
    """Return a bounded ISO-date projection without filling missing parts."""

    result: dict[str, Any] = {
        "raw": value,
        "precision": "missing",
        "projected": False,
        "date_parts": None,
    }
    if value is None:
        return result
    if not isinstance(value, str):
        result["precision"] = "unsupported"
        return result
    if value.strip(_ASCII_WHITESPACE) == "":
        return result

    match = _ISO_DATE_RE.fullmatch(value)
    if match is None:
        result["precision"] = "unsupported"
        return result

    year = int(match.group(1))
    if not 1 <= year <= 9999:
        result["precision"] = "unsupported"
        return result
    if match.group(2) is None:
        result["precision"] = "year"
        result["date_parts"] = [year]
        result["projected"] = True
        return result

    month = int(match.group(2))
    if not 1 <= month <= 12:
        result["precision"] = "unsupported"
        return result
    if match.group(3) is None:
        result["precision"] = "month"
        result["date_parts"] = [year, month]
        result["projected"] = True
        return result

    day = int(match.group(3))
    try:
        datetime.date(year, month, day)
    except ValueError:
        result["precision"] = "unsupported"
        return result
    result["precision"] = "day"
    result["date_parts"] = [year, month, day]
    result["projected"] = True
    return result


def project_csl(
    data: dict[str, Any], item_key: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Project supported fields from one after snapshot into CSL JSON."""

    record: dict[str, Any] = {"id": item_key}
    item_type = data.get("itemType")
    csl_type = (
        _CSL_TYPES.get(item_type)
        if isinstance(item_type, str)
        else None
    )
    if csl_type is not None:
        record["type"] = csl_type

    for zotero_field, csl_field in (
        ("title", "title"),
        ("DOI", "DOI"),
        ("publicationTitle", "container-title"),
        ("language", "language"),
    ):
        value = data.get(zotero_field)
        if _nonblank_text(value):
            record[csl_field] = value

    authors: list[dict[str, str]] = []
    other_roles: list[dict[str, Any]] = []
    creators = data.get("creators")
    if isinstance(creators, list):
        for creator in creators:
            if not isinstance(creator, dict):
                continue
            role = creator.get("creatorType")
            if role != "author":
                if isinstance(role, str):
                    other_roles.append(creator)
                continue
            entry = _author_entry(creator)
            if entry is not None:
                authors.append(entry)
    if authors:
        record["author"] = authors

    date = project_date(data.get("date"))
    if date["projected"]:
        record["issued"] = {"date-parts": [date["date_parts"]]}

    projection = {
        "csl_type": csl_type,
        "supported_fields": sorted(record),
        "authors": authors,
        "other_creator_roles": other_roles,
        "date": date,
    }
    return record, projection


def build_jasminum_report(
    before_input: dict[str, Any],
    after_input: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    comparison: dict[str, Any],
    csl_record: dict[str, Any],
    projection: dict[str, Any],
) -> dict[str, Any]:
    """Compose the deterministic Jasminum difference report."""

    return {
        "schema": JASMINUM_SCHEMA,
        "tool": "jasminum",
        "status": "complete",
        "item": {
            "key": before["item_key"],
            "server_id": before["server_id"],
            "library": {"type": "user", "id": before["library_id"]},
            "before_version": before["version"],
            "after_version": after["version"],
            "same_version": comparison["same_version"],
        },
        "inputs": {
            "before": before_input,
            "after": after_input,
        },
        "fields": comparison["fields"],
        "changed_fields": comparison["changed_fields"],
        "projection": {
            "csl_type": projection["csl_type"],
            "supported_fields": sorted(csl_record),
            "authors": projection["authors"],
            "other_creator_roles": projection["other_creator_roles"],
            "date": projection["date"],
        },
        "attribution": "unverified",
        "live_instance": "not_contacted",
    }
