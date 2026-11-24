"""Read-only offline candidate analysis for one explicit PDF or DOI selection.

This module is the pure candidate core for P2. It has no CLI, no network
client, no Zotero or Vault access, no import-time I/O, and no write path. The
caller explicitly selects at least one of:

* ``pdf``: one absolute local ordinary PDF path. Its temporary identity is the
  SHA-256 of the selected bytes plus that explicit source path. The file name
  is never used as a title, the bytes are never parsed for text, and SI files
  must not be passed as ``pdf``.
* ``doi``: one raw DOI string, either a bare ``10.<registrant>/<suffix>`` value
  or an explicit ``http(s)://doi.org/<doi-path>`` URL.

``csl`` plus ``index`` optionally select one record from an explicit local CSL
JSON export. The same bounded CSL intake decoder and observation rules as
:mod:`rla._csl_intake` are reused. Manual metadata is not part of this frozen
entry point; only the selected CSL record supplies bibliography.

DOI rules
---------

The raw input is always preserved. A bare DOI is accepted only when the whole
string is ``10.<ASCII digits>/<non-whitespace suffix>`` with no surrounding or
embedded whitespace. A URL is accepted only for the exact ``doi.org`` host
with an ``http`` or ``https`` scheme, no userinfo, no port, no query string,
and no fragment. Its path is decoded exactly once as strict UTF-8 percent
escapes; raw non-ASCII or invalid escapes are review findings. The comparison
key folds ASCII upper-case letters only. It performs no Unicode normalization,
no trailing-punctuation removal, and no second percent decode. Thus
``10.1/s``, ``10.1/S`` -> ``10.1/s``, while ``10.1/S.`` keeps the final period
and ``10.1/Ä`` is not folded to ``10.1/ä``. This deliberately conservative
definition is documented here for review; it does not claim a global DOI form.

Cleaning and evidence
---------------------

``fields`` contains the eight supported CSL fields after conservative
cleaning. ``field_differences`` reports each field's original value, suggestion,
reason, and whether it changed. Only leading and trailing ASCII whitespace is
trimmed; Unicode is not normalized, titles are never inferred from file names,
and authors and date parts keep their supported structure. Missing or
unrepresentable fields remain visible as review findings.

Categories are matched only by exact normalized hint equality
(NFKC + casefold + whitespace collapse) against existing category names and
their declared labels. Multiple matches return every candidate and require a
human choice. Unmatched hints never create a category.

Existing records are supplied by the gateway with the minimum fields
``record_id``, ``revision``, ``fields``, ``doi_key``, ``version``,
``original_pdf_sha256``, ``category`` and ``attachments``. Same DOI, same
original-PDF SHA-256, and bibliographic agreement are evidence only. A known
version-stage difference or edition difference is shown first, typed CSL
relations from the explicit ``relations`` list field are preserved as
declared sources, and nothing is merged automatically. ``attachments`` is
never used as identity evidence, so an SI hash cannot identify the paper's
original. A CSL record that explicitly declares itself a supplement cannot
supply ``original_pdf_sha256`` and, when no explicit DOI was selected, cannot
supply ``doi_key`` either.

The only accepted typed-relation shape is ``relations`` as a list of objects
with a non-empty ``type`` and ``target`` string and an optional declared
``source`` string (default ``"csl"``). The recognized types are exactly
``is-version-of``, ``has-version``, ``is-preprint-of``, ``isPreprintOf``,
``has-preprint``, ``hasPreprint``, and ``is-supplement-to``. Version and
preprint relations point at an existing record by DOI comparison key or
``record_id`` and are related-version evidence; their declared direction is
preserved as ``candidate_is_version_of``, ``candidate_has_version``,
``candidate_is_preprint_of``, or ``candidate_has_preprint``. A preprint
relation never rewrites the caller-selected ``version`` and never merges
records. The original declared type and source remain on every relation and
evidence entry. Unknown types are preserved with ``known: false``; no
relation is inferred from similar text or from additional syntaxes. When a
``relations`` list mixes valid and malformed entries, the malformed entries
are skipped and counted, while the valid entries remain available as review
evidence; the warning names only the skipped entries. A valid
explicit DOI selected by the caller is written to ``fields["DOI"]`` when CSL
supplies no usable DOI, so the suggestion and its field difference carry it
instead of leaving it only in ``doi_key``. An invalid explicit DOI is a
blocking finding even when CSL is valid, because the caller must correct the
selected input; an invalid or missing CSL DOI alone remains review-only.

Stable status and source meanings
---------------------------------

``status`` is ``ready`` when every selected source is available and no review
or blocking reason exists, ``needs_review`` when a human must inspect
metadata, DOI, version, category, duplicate, or relation evidence, and
``missing`` when at least one explicitly selected local source is not
available. ``missing`` takes precedence over ``needs_review``; other evidence
is still returned. A valid candidate with no DOI, a DOI-only candidate with no
bibliography, and ``version.kind == "unknown"`` are review cases, not ready
cases. They never add a blocking reason.

``blocking_reasons`` is a separate, ordered, machine-readable list for
conditions that must not be treated as ordinary review prompts. The exact
codes are:

* ``doi_mismatch``: an accepted explicit DOI and an accepted CSL DOI have
  different comparison keys.
* ``explicit_doi_invalid``: the caller supplied an explicit DOI, but its
  boundary or syntax is not accepted. This blocks even when a valid CSL DOI
  is available, because the selected input must be corrected.
* ``csl_parse_error``: the selected CSL source was read but its bytes could
  not be decoded as the agreed CSL JSON export.
* ``pdf_signature_missing``: the selected PDF source was read but does not
  start with ``%PDF-``. Its byte evidence remains in ``sources``, but no
  ``original_pdf_sha256`` identity is supplied.
* ``candidate_declared_supplement``: CSL explicitly declares the candidate as
  supplementary material, so no original-PDF identity is supplied.

A source entry has status ``available`` only when its bytes were read as one
ordinary bounded local file; ``sha256`` and ``bytes`` then describe exactly
those bytes. It does not assert that the bytes form a valid PDF or valid CSL
JSON; those risks are separate review and blocking reasons. Status ``missing``
means the path was absent, unsafe (link/reparse/hard link/alias), not an
ordinary file, over the read limit, or otherwise unreadable, and its
``sha256``/``bytes`` are null. PDF reads are limited to 64 MiB; CSL reads
reuse the 1 MiB intake limit.

``candidate_id`` is a SHA-256 of the explicit selection and version only
(selected source paths, observed source bytes, CSL index and record digest,
and the raw DOI plus its comparison key). Category hints, categories, and
existing records do not participate.

``recheck_sources`` re-reads the returned sources with the same bounded file
layer and limits. It raises ``ValueError`` for a changed or newly appeared
source and lets ``OSError`` propagate when an expected available file cannot
be read. It never writes, parses CSL, or contacts a service.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from . import _audit, _csl_intake, _files, _workbench_catalog

CANDIDATE_KIND = "rla-intake-candidate-v1"
MAX_PDF_BYTES = _workbench_catalog.MAX_ATTACHMENT_BYTES
MAX_CSL_BYTES = _files.MAX_INPUT_BYTES
VERSION_KINDS = (
    "unknown",
    "preprint",
    "accepted_manuscript",
    "published",
)
SOURCE_KINDS = ("pdf", "csl")
STATUS_READY = "ready"
STATUS_NEEDS_REVIEW = "needs_review"
STATUS_MISSING = "missing"
SOURCE_AVAILABLE = "available"
SOURCE_MISSING = "missing"

BLOCKING_DOI_MISMATCH = "doi_mismatch"
BLOCKING_EXPLICIT_DOI_INVALID = "explicit_doi_invalid"
BLOCKING_CSL_PARSE_ERROR = "csl_parse_error"
BLOCKING_PDF_SIGNATURE_MISSING = "pdf_signature_missing"
BLOCKING_CANDIDATE_DECLARED_SUPPLEMENT = "candidate_declared_supplement"
_BLOCKING_ORDER = (
    BLOCKING_DOI_MISMATCH,
    BLOCKING_EXPLICIT_DOI_INVALID,
    BLOCKING_CSL_PARSE_ERROR,
    BLOCKING_PDF_SIGNATURE_MISSING,
    BLOCKING_CANDIDATE_DECLARED_SUPPLEMENT,
)

_FIELD_KEYS = tuple(key for key, _label in _csl_intake._RECORD_FIELDS)
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_SCHEME_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*)://")
_DOI_RE = re.compile(r"10\.[0-9]+/\S+")
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_VERSION_ORDER = {
    "preprint": 0,
    "accepted_manuscript": 1,
    "published": 2,
}
_RELATED_VERSION_ROLES = frozenset({"version", "preprint"})
_RELATION_SEMANTICS = {
    "is-version-of": ("version", "candidate_is_version_of"),
    "has-version": ("version", "candidate_has_version"),
    "is-preprint-of": ("preprint", "candidate_is_preprint_of"),
    "isPreprintOf": ("preprint", "candidate_is_preprint_of"),
    "has-preprint": ("preprint", "candidate_has_preprint"),
    "hasPreprint": ("preprint", "candidate_has_preprint"),
}
_SUPPLEMENT_RELATIONS = frozenset({"is-supplement-to"})
_MATCH_ORDER = (
    "relation",
    "doi",
    "original_pdf_sha256",
    "bibliographic",
    "version",
)
_RECORD_REQUIRED = frozenset(
    {
        "record_id",
        "revision",
        "fields",
        "doi_key",
        "version",
        "original_pdf_sha256",
        "category",
        "attachments",
    }
)


# ---------------------------------------------------------------------------
# DOI input
# ---------------------------------------------------------------------------


def _ascii_lower(text: str) -> str:
    return text.translate(_csl_intake._ASCII_LOWER)


def _has_invisible(text: str) -> bool:
    return any(
        unicodedata.category(character) in _csl_intake._ESCAPED_CATEGORIES
        for character in text
    )


def _doi_reject(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result["review_reasons"].append(reason)
    return result


def _parse_doi(raw: str) -> dict[str, Any]:
    """Parse one explicit DOI string conservatively.

    The result keeps the raw input, the accepted DOI suggestion (if any), and
    an ASCII-case-folded comparison key. It never strips surrounding text,
    trailing punctuation, or Unicode.
    """

    result: dict[str, Any] = {
        "original": raw,
        "form": "invalid",
        "accepted": False,
        "doi": None,
        "key": None,
        "decoded_once": False,
        "review_reasons": [],
    }
    if not isinstance(raw, str):
        return _doi_reject(result, "DOI 输入不是文本")
    if raw == "":
        return _doi_reject(result, "DOI 输入为空")
    if _has_invisible(raw):
        return _doi_reject(
            result, "DOI 输入包含控制字符或不可见格式字符"
        )

    scheme = _SCHEME_RE.match(raw)
    if scheme is not None:
        return _parse_doi_url(raw, scheme, result)

    if any(character.isspace() for character in raw):
        return _doi_reject(result, "DOI 输入包含空白字符，边界不明确")
    if _DOI_RE.fullmatch(raw) is None:
        return _doi_reject(
            result, "DOI 输入不是 10.<登记号>/<后缀> 的裸 DOI 形式"
        )

    result["form"] = "bare"
    result["accepted"] = True
    result["doi"] = raw
    result["key"] = _ascii_lower(raw)
    return result


def _parse_doi_url(
    raw: str, match: re.Match[str], result: dict[str, Any]
) -> dict[str, Any]:
    if _ascii_lower(match.group(1)) not in {"http", "https"}:
        return _doi_reject(result, "仅接受 doi.org 的 HTTP(S) URL")

    rest = raw[match.end() :]
    if rest.startswith("/"):
        return _doi_reject(result, "doi.org URL 缺少主机")
    authority, separator, path = rest.partition("/")
    if not separator:
        return _doi_reject(result, "doi.org URL 缺少 DOI 路径")
    if "@" in authority:
        return _doi_reject(result, "doi.org URL 不得包含 userinfo")
    if ":" in authority:
        return _doi_reject(result, "doi.org URL 不得包含端口")
    if _ascii_lower(authority) != "doi.org":
        return _doi_reject(result, "仅接受主机为 doi.org 的 URL")
    if path == "":
        return _doi_reject(result, "doi.org URL 的 DOI 路径为空")
    if "?" in path or "#" in path:
        return _doi_reject(
            result, "doi.org URL 含查询或片段，DOI 边界不明确"
        )
    if any(ord(character) < 0x21 or ord(character) > 0x7E for character in path):
        return _doi_reject(
            result, "URI 路径含未编码的非 ASCII 字符、空白或控制字符"
        )

    decoded_bytes = bytearray()
    decoded_any = False
    position = 0
    while position < len(path):
        character = path[position]
        if character == "%":
            decoded_any = True
            if (
                position + 2 >= len(path)
                or path[position + 1] not in _HEX_DIGITS
                or path[position + 2] not in _HEX_DIGITS
            ):
                return _doi_reject(result, "URI 路径含无效的百分号转义")
            decoded_bytes.append(int(path[position + 1 : position + 3], 16))
            position += 3
        else:
            decoded_bytes.append(ord(character))
            position += 1

    try:
        decoded = decoded_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return _doi_reject(
            result, "URI 路径百分号解码结果不是有效 UTF-8"
        )
    if _has_invisible(decoded):
        return _doi_reject(result, "URI 路径解码后包含控制字符")
    if any(character.isspace() for character in decoded):
        return _doi_reject(result, "URI 路径解码后包含空白字符")
    if _DOI_RE.fullmatch(decoded) is None:
        return _doi_reject(
            result, "URI 路径解码后不是 10.<登记号>/<后缀> 的 DOI 形式"
        )

    result["form"] = "doi_org_url"
    result["accepted"] = True
    result["doi"] = decoded
    result["key"] = _ascii_lower(decoded)
    result["decoded_once"] = decoded_any
    return result


# ---------------------------------------------------------------------------
# Local sources
# ---------------------------------------------------------------------------


def _source_path(path: Path, kind: str) -> str:
    if not isinstance(path, Path):
        raise ValueError(f"{kind} must be a pathlib.Path")
    try:
        candidate = _workbench_catalog._absolute_local_path(path)
    except ValueError as exc:
        raise ValueError(f"{kind} must be an absolute local path") from exc
    return os.path.abspath(os.fspath(candidate))


def _read_source(
    path: Path, kind: str
) -> tuple[dict[str, Any], bytes | None, str | None]:
    """Read one explicitly selected source with the shared local file layer."""

    absolute = _source_path(path, kind)
    entry: dict[str, Any] = {
        "kind": kind,
        "path": absolute,
        "sha256": None,
        "bytes": None,
        "status": SOURCE_MISSING,
    }
    limit = MAX_PDF_BYTES if kind == "pdf" else MAX_CSL_BYTES
    try:
        data = _workbench_catalog.read_file(Path(absolute), limit)
    except FileNotFoundError:
        return entry, None, "missing"
    except (OSError, ValueError):
        return entry, None, "unreadable"

    entry["sha256"] = hashlib.sha256(data).hexdigest()
    entry["bytes"] = len(data)
    entry["status"] = SOURCE_AVAILABLE
    return entry, data, None


def _recheck_path(path: Any, kind: str) -> str:
    if not isinstance(path, str) or path == "":
        raise ValueError("source path must be non-empty text")
    try:
        candidate = _workbench_catalog._absolute_local_path(Path(path))
    except ValueError as exc:
        raise ValueError("source path must be an absolute local path") from exc
    return os.path.abspath(os.fspath(candidate))


# ---------------------------------------------------------------------------
# CSL field cleaning
# ---------------------------------------------------------------------------


def _raw_field(record: dict[str, Any], key: str) -> Any:
    if key == "issued.date-parts":
        return record.get("issued")
    return record.get(key)


def _missing_reason(key: str, label: str) -> str:
    if key == "title":
        return "CSL 未提供题名；不从文件名、正文或网络推断"
    return f"CSL 未提供 {label}"


def _empty_fields(
    reason: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fields = {key: None for key in _FIELD_KEYS}
    differences = [
        {
            "field": key,
            "state": _csl_intake._MISSING,
            "original": None,
            "suggestion": None,
            "reason": reason,
            "changed": False,
        }
        for key in _FIELD_KEYS
    ]
    return fields, differences


def _clean_csl_fields(
    record: dict[str, Any],
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]],
    list[str],
    dict[str, Any] | None,
    bool,
]:
    observation = _csl_intake._observe(record)
    fields: dict[str, Any] = {}
    differences: list[dict[str, Any]] = []
    review_keys: list[str] = []
    doi_parsed: dict[str, Any] | None = None

    for key, label in _csl_intake._RECORD_FIELDS:
        state, value = observation[key]
        raw = _raw_field(record, key)

        if key == "DOI":
            if state == _csl_intake._VALUE:
                doi_parsed = _parse_doi(value)
                if doi_parsed["accepted"]:
                    suggestion = doi_parsed["doi"]
                    if doi_parsed["form"] == "doi_org_url":
                        reason = (
                            "从明确的 doi.org URL 路径百分号解码一次得到 "
                            "DOI；原始输入保留"
                        )
                    else:
                        reason = (
                            "裸 DOI 原样保留；比较键仅折叠 ASCII 大小写"
                        )
                else:
                    suggestion = None
                    reason = "CSL DOI 边界不明确：" + "；".join(
                        doi_parsed["review_reasons"]
                    )
                original = value
            elif state == _csl_intake._MISSING:
                suggestion = None
                reason = "CSL 未提供 DOI"
                original = raw
            else:
                suggestion = None
                reason = "CSL DOI 字段结构超出支持范围，需人工复核"
                original = raw
                review_keys.append(key)
        elif state == _csl_intake._MISSING:
            suggestion = None
            reason = _missing_reason(key, label)
            original = raw
        elif state == _csl_intake._REVIEW:
            suggestion = None
            reason = "CSL 字段结构超出支持范围，需人工复核"
            original = raw
            review_keys.append(key)
        else:
            original = value
            if key == "author":
                suggestion = copy.deepcopy(value)
                reason = "保留受支持的姓名分量与顺序；不改写姓名"
            elif key == "issued.date-parts":
                suggestion = list(value)
                reason = "保留日期分量与精度；不补全缺失日期"
            elif key == "id":
                suggestion = value
                reason = "导出 id 按原类型原样保留"
            else:
                suggestion = value.strip(_csl_intake._ASCII_WHITESPACE)
                if suggestion != value:
                    reason = (
                        "去除首尾 ASCII 空白；未作 Unicode 规范化、折叠"
                        "或截断"
                    )
                else:
                    reason = (
                        "原值保留；未作 Unicode 规范化、折叠或截断"
                    )

        fields[key] = suggestion
        differences.append(
            {
                "field": key,
                "state": state,
                "original": copy.deepcopy(original),
                "suggestion": copy.deepcopy(suggestion),
                "reason": reason,
                "changed": original != suggestion,
            }
        )

    title = fields.get("title")
    title_available = isinstance(title, str) and title != ""
    return fields, differences, review_keys, doi_parsed, title_available


def _apply_explicit_doi_fallback(
    fields: dict[str, Any],
    differences: list[dict[str, Any]],
    explicit_doi: dict[str, Any] | None,
    csl_record: dict[str, Any] | None,
    csl_doi: dict[str, Any] | None,
) -> None:
    """Put an accepted explicit DOI into the DOI field when CSL lacks one."""

    if explicit_doi is None or not explicit_doi["accepted"]:
        return
    if fields.get("DOI") is not None:
        return

    suggestion = explicit_doi["doi"]
    fields["DOI"] = suggestion
    for difference in differences:
        if difference["field"] != "DOI":
            continue
        difference["suggestion"] = suggestion
        difference["changed"] = difference["original"] != suggestion
        if csl_record is None:
            reason = (
                "未读取 CSL 书目；建议采用显式 DOI（原始输入保留）"
            )
        elif csl_doi is not None and not csl_doi["accepted"]:
            reason = (
                "CSL DOI 边界不明确；建议采用显式 DOI"
                "（CSL 原值保留）"
            )
        elif difference["state"] == _csl_intake._REVIEW:
            reason = (
                "CSL DOI 字段结构超出支持范围；建议采用显式 DOI"
                "（CSL 原值保留）"
            )
        else:
            reason = (
                "CSL 未提供可用 DOI；建议采用显式 DOI"
                "（原始输入保留）"
            )
        difference["reason"] = reason
        break


# ---------------------------------------------------------------------------
# Declared CSL relations
# ---------------------------------------------------------------------------


def _relation_entry(item: Any) -> tuple[str, str, str] | None:
    if not isinstance(item, dict):
        return None
    type_value = item.get("type")
    if not isinstance(type_value, str) or not type_value.strip():
        return None
    target = item.get("target")
    if not isinstance(target, str) or target == "":
        return None
    source = item.get("source", "csl")
    if not isinstance(source, str) or not source.strip():
        return None
    return type_value, target, source


def _extract_relations(
    record: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], bool, int, bool, list[str]]:
    if record is None:
        return [], True, 0, False, []

    entries: list[tuple[str, str, str]] = []
    array_valid = True
    skipped_entries = 0
    if "relations" in record and record["relations"] is not None:
        value = record["relations"]
        if isinstance(value, list):
            for item in value:
                parsed = _relation_entry(item)
                if parsed is None:
                    skipped_entries += 1
                    continue
                entries.append(parsed)
        else:
            array_valid = False

    unique: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for entry in entries:
        if entry in seen:
            continue
        seen.add(entry)
        unique.append(entry)

    relations: list[dict[str, Any]] = []
    candidate_is_supplement = False
    unknown_types: list[str] = []
    for type_value, target, source in unique:
        semantics = _RELATION_SEMANTICS.get(type_value)
        if semantics is not None:
            role, direction = semantics
        elif type_value in _SUPPLEMENT_RELATIONS:
            role = "supplement"
            direction = None
            candidate_is_supplement = True
        else:
            role = "unknown"
            direction = None
            if type_value not in unknown_types:
                unknown_types.append(type_value)
        relations.append(
            {
                "type": type_value,
                "target": target,
                "source": source,
                "role": role,
                "known": role != "unknown",
                "direction": direction,
                "related_version_evidence": (
                    role in _RELATED_VERSION_ROLES
                ),
            }
        )
    return (
        relations,
        array_valid,
        skipped_entries,
        candidate_is_supplement,
        unknown_types,
    )


def _relation_target_matches(
    relation: dict[str, Any],
    record: dict[str, Any],
    record_doi_key: str | None,
) -> bool:
    target = relation["target"]
    if target == record["record_id"]:
        return True
    parsed = _parse_doi(target)
    if not parsed["accepted"] or record_doi_key is None:
        return False
    return parsed["key"] == record_doi_key


# ---------------------------------------------------------------------------
# Existing records, versions, and duplicate evidence
# ---------------------------------------------------------------------------


def _normalize_record_category(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        if not value.strip():
            raise ValueError("invalid record category")
        return value
    if isinstance(value, (list, tuple)):
        result: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("invalid record category")
            result.append(item)
        return result
    raise ValueError("invalid record category")


def _normalize_record_version(value: Any) -> dict[str, Any]:
    if value is None:
        return {"kind": "unknown", "edition": None}
    if not isinstance(value, dict):
        raise ValueError("invalid record version")
    kind = value.get("kind", "unknown")
    if not isinstance(kind, str) or kind not in VERSION_KINDS:
        raise ValueError("invalid record version kind")
    edition = value.get("edition")
    if edition is not None:
        if not isinstance(edition, str) or not edition.strip():
            raise ValueError("invalid record edition")
    return {"kind": kind, "edition": edition}


def _record_doi_key_from_fields(fields: dict[str, Any]) -> str | None:
    for key in ("DOI", "doi"):
        value = fields.get(key)
        if isinstance(value, str):
            parsed = _parse_doi(value)
            if parsed["accepted"]:
                return parsed["key"]
    return None


def _validate_records(records: Any) -> list[dict[str, Any]]:
    if not isinstance(records, (list, tuple)):
        raise ValueError("records must be a list or tuple")
    result: list[dict[str, Any]] = []
    record_ids: set[str] = set()
    for item in records:
        if not isinstance(item, dict) or not _RECORD_REQUIRED.issubset(item):
            raise ValueError("invalid existing record")
        record_id = item["record_id"]
        if not isinstance(record_id, str) or record_id == "":
            raise ValueError("invalid record id")
        if record_id in record_ids:
            raise ValueError("duplicate record id")
        record_ids.add(record_id)

        revision = item["revision"]
        if not (
            type(revision) is int
            or (isinstance(revision, str) and revision != "")
        ):
            raise ValueError("invalid record revision")

        fields = item["fields"]
        if not isinstance(fields, dict) or any(
            not isinstance(key, str) for key in fields
        ):
            raise ValueError("invalid record fields")

        doi_key = item["doi_key"]
        if doi_key is not None:
            if not isinstance(doi_key, str) or doi_key == "":
                raise ValueError("invalid record doi_key")
            doi_key = _ascii_lower(doi_key)

        original_pdf_sha256 = item["original_pdf_sha256"]
        if original_pdf_sha256 is not None and (
            not isinstance(original_pdf_sha256, str)
            or _HEX64_RE.fullmatch(original_pdf_sha256) is None
        ):
            raise ValueError("invalid record original_pdf_sha256")

        category = _normalize_record_category(item["category"])
        version = _normalize_record_version(item["version"])

        attachments = item["attachments"]
        if attachments is None:
            normalized_attachments: list[dict[str, Any]] = []
        elif isinstance(attachments, (list, tuple)):
            normalized_attachments = []
            for attachment in attachments:
                if not isinstance(attachment, dict):
                    raise ValueError("invalid record attachment")
                normalized_attachments.append(copy.deepcopy(attachment))
        else:
            raise ValueError("invalid record attachments")

        if doi_key is None:
            doi_key = _record_doi_key_from_fields(fields)

        result.append(
            {
                "record_id": record_id,
                "revision": revision,
                "fields": fields,
                "doi_key": doi_key,
                "version": version,
                "original_pdf_sha256": original_pdf_sha256,
                "category": category,
                "attachments": normalized_attachments,
            }
        )
    return result


def _record_title(fields: dict[str, Any]) -> str | None:
    value = fields.get("title")
    if isinstance(value, str) and value.strip():
        return value
    return None


def _record_year(fields: dict[str, Any]) -> str | None:
    value = fields.get("year")
    if isinstance(value, str) and value.strip():
        return value.strip()
    if type(value) is int:
        return str(value)

    parts = fields.get("issued.date-parts")
    if isinstance(parts, list) and parts:
        first = parts[0]
        if type(first) is int:
            return str(first)
        if isinstance(first, str) and first != "":
            return first

    issued = fields.get("issued")
    if isinstance(issued, dict):
        date_parts = issued.get("date-parts")
        if (
            isinstance(date_parts, list)
            and date_parts
            and isinstance(date_parts[0], list)
            and date_parts[0]
        ):
            first = date_parts[0][0]
            if type(first) is int:
                return str(first)
            if isinstance(first, str) and first != "":
                return first
    return None


def _record_first_author(fields: dict[str, Any]) -> str | None:
    value = fields.get("author")
    if value is None:
        value = fields.get("authors")
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, (list, tuple)) and value:
        first = value[0]
        if isinstance(first, str):
            return first if first.strip() else None
        if isinstance(first, dict):
            literal = first.get("literal")
            if isinstance(literal, str) and literal.strip():
                return literal
            given = first.get("given")
            family = first.get("family")
            parts: list[str] = []
            if isinstance(given, str) and given.strip():
                parts.append(given)
            if isinstance(family, str) and family.strip():
                parts.append(family)
            if parts:
                return " ".join(parts)
    return None


def _comparison_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = " ".join(normalized.split())
    return normalized or None


def _version_relation(
    candidate_version: dict[str, Any], record_version: dict[str, Any]
) -> dict[str, Any]:
    candidate = {
        "kind": candidate_version["kind"],
        "edition": candidate_version["edition"],
    }
    record = {
        "kind": record_version["kind"],
        "edition": record_version["edition"],
    }
    if (
        candidate["kind"] in _VERSION_ORDER
        and record["kind"] in _VERSION_ORDER
    ):
        left = _VERSION_ORDER[candidate["kind"]]
        right = _VERSION_ORDER[record["kind"]]
        if left < right:
            stage = "candidate_earlier"
        elif left > right:
            stage = "candidate_later"
        else:
            stage = "same"
    else:
        stage = "unknown"

    if (
        candidate["edition"] is not None
        and record["edition"] is not None
    ):
        edition = (
            "same"
            if candidate["edition"] == record["edition"]
            else "different"
        )
    else:
        edition = "unknown"

    return {
        "candidate": candidate,
        "record": record,
        "stage": stage,
        "edition": edition,
    }


def _version_conflict(relation: dict[str, Any]) -> bool:
    return (
        relation["stage"] in {"candidate_earlier", "candidate_later"}
        or relation["edition"] == "different"
    )


def _match_records(
    fields: dict[str, Any],
    doi_key: str | None,
    version: dict[str, Any],
    original_pdf_sha256: str | None,
    records: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    candidate_title = _comparison_text(_record_title(fields))
    candidate_year = _record_year(fields)
    candidate_author = _comparison_text(_record_first_author(fields))

    entries: list[dict[str, Any]] = []
    for position, record in enumerate(records):
        record_key = record["doi_key"]
        record_hash = record["original_pdf_sha256"]
        match_kinds: set[str] = set()
        evidence_by_kind: dict[str, list[dict[str, Any]]] = {
            kind: [] for kind in _MATCH_ORDER
        }

        for relation in relations:
            if relation["role"] not in _RELATED_VERSION_ROLES:
                continue
            if not _relation_target_matches(relation, record, record_key):
                continue
            detail = (
                "CSL 显式声明的预印本关系指向该记录，仅作相关版本证据"
                if relation["role"] == "preprint"
                else "CSL 显式声明的版本关系指向该记录，保留声明方向"
            )
            evidence_by_kind["relation"].append(
                {
                    "kind": "relation",
                    "detail": detail,
                    "type": relation["type"],
                    "source": relation["source"],
                    "role": relation["role"],
                    "direction": relation["direction"],
                    "related_version_evidence": relation[
                        "related_version_evidence"
                    ],
                }
            )
            match_kinds.add("relation")

        if (
            doi_key is not None
            and record_key is not None
            and doi_key == record_key
        ):
            evidence_by_kind["doi"].append(
                {"kind": "doi", "detail": "DOI 比较键相同"}
            )
            match_kinds.add("doi")

        if (
            original_pdf_sha256 is not None
            and record_hash == original_pdf_sha256
        ):
            evidence_by_kind["original_pdf_sha256"].append(
                {
                    "kind": "original_pdf_sha256",
                    "detail": "原始 PDF SHA-256 相同",
                }
            )
            match_kinds.add("original_pdf_sha256")

        record_fields = record["fields"]
        record_title = _record_title(record_fields)
        record_year = _record_year(record_fields)
        components: list[str] = []
        if (
            candidate_title is not None
            and candidate_title == _comparison_text(record_title)
        ):
            components.append("title")
        if (
            candidate_year is not None
            and record_year is not None
            and str(candidate_year) == str(record_year)
        ):
            components.append("year")
        if (
            candidate_author is not None
            and candidate_author
            == _comparison_text(_record_first_author(record_fields))
        ):
            components.append("author")
        if "title" in components and (
            "year" in components or "author" in components
        ):
            evidence_by_kind["bibliographic"].append(
                {
                    "kind": "bibliographic",
                    "detail": "题名一致，且年份或第一作者一致",
                    "components": components,
                }
            )
            match_kinds.add("bibliographic")

        if not match_kinds:
            continue

        version_relation = _version_relation(
            version, record["version"]
        )
        if _version_conflict(version_relation):
            evidence_by_kind["version"].append(
                {
                    "kind": "version",
                    "detail": "候选版别或版次与既有记录不同",
                    "candidate": copy.deepcopy(version),
                    "record": copy.deepcopy(record["version"]),
                }
            )
            match_kinds.add("version")

        if "relation" in match_kinds:
            priority = 0
        elif "version" in match_kinds:
            priority = 1
        elif "doi" in match_kinds:
            priority = 2
        elif "original_pdf_sha256" in match_kinds:
            priority = 3
        else:
            priority = 4

        evidence: list[dict[str, Any]] = []
        for kind in _MATCH_ORDER:
            evidence.extend(evidence_by_kind[kind])
        ordered_kinds = [
            kind for kind in _MATCH_ORDER if kind in match_kinds
        ]

        entries.append(
            {
                "record_id": record["record_id"],
                "revision": record["revision"],
                "title": record_title,
                "year": record_year,
                "category": copy.deepcopy(record["category"]),
                "version": copy.deepcopy(record["version"]),
                "doi_key": record_key,
                "original_pdf_sha256": record_hash,
                "priority": priority,
                "match_kinds": ordered_kinds,
                "version_relation": version_relation,
                "evidence": evidence,
                "_position": position,
            }
        )

    entries.sort(key=lambda entry: (entry["priority"], entry["_position"]))
    for entry in entries:
        del entry["_position"]
    return entries


# ---------------------------------------------------------------------------
# Category hints
# ---------------------------------------------------------------------------


def _category_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(normalized.split())


def _validate_labels(labels: Any) -> list[str]:
    if not isinstance(labels, (list, tuple)):
        raise ValueError("labels must be a list or tuple")
    result: list[str] = []
    for label in labels:
        if not isinstance(label, str) or _category_key(label) == "":
            raise ValueError("category hint must be non-empty text")
        result.append(label)
    return result


def _validate_categories(categories: Any) -> list[dict[str, Any]]:
    if not isinstance(categories, (list, tuple)):
        raise ValueError("categories must be a list or tuple")
    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for item in categories:
        label_values: Any
        if isinstance(item, str):
            name = item
            label_values = []
        elif isinstance(item, dict):
            name = item.get("name")
            label_values = item.get("labels", [])
            if label_values is None:
                label_values = []
            if not isinstance(label_values, (list, tuple)):
                raise ValueError("invalid category labels")
        else:
            raise ValueError("invalid category declaration")
        if not isinstance(name, str) or _category_key(name) == "":
            raise ValueError("invalid category name")
        if name in names:
            raise ValueError("duplicate category name")
        names.add(name)

        keys = {_category_key(name)}
        for label in label_values:
            if not isinstance(label, str) or _category_key(label) == "":
                raise ValueError("invalid category label")
            keys.add(_category_key(label))
        result.append({"name": name, "keys": keys})
    return result


def _match_categories(
    labels: list[str], categories: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    hints: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label in labels:
        key = _category_key(label)
        if key in seen:
            continue
        seen.add(key)
        hints.append((label, key))

    candidates: list[dict[str, Any]] = []
    matched_keys: set[str] = set()
    for category in categories:
        matched_labels = [
            original for original, key in hints if key in category["keys"]
        ]
        if not matched_labels:
            continue
        candidates.append(
            {"name": category["name"], "matched_labels": matched_labels}
        )
        matched_keys.update(_category_key(label) for label in matched_labels)

    reasons: list[str] = []
    if len(candidates) > 1:
        reasons.append(
            "分类提示同时匹配多个已有分类："
            + "、".join(candidate["name"] for candidate in candidates)
            + "；需人工选择，未自动归类"
        )
    unmatched = [
        original for original, key in hints if key not in matched_keys
    ]
    if unmatched:
        reasons.append(
            "分类提示未匹配任何已有分类："
            + "、".join(unmatched)
            + "；不会自动新建分类"
        )
    return candidates, reasons


# ---------------------------------------------------------------------------
# Candidate identity
# ---------------------------------------------------------------------------


def _canonical_sha256(value: Any) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _identity_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _record_sha256(record: dict[str, Any] | None) -> str | None:
    if record is None:
        return None
    return _canonical_sha256(record)


def _add_reason(reasons: list[str], reason: str) -> None:
    if reason not in reasons:
        reasons.append(reason)


# ---------------------------------------------------------------------------
# Public candidate scan
# ---------------------------------------------------------------------------


def scan_candidate(
    *,
    pdf: Path | None = None,
    doi: str | None = None,
    csl: Path | None = None,
    index: int | None = None,
    version_kind: str = "unknown",
    edition: str | None = None,
    labels: Any = (),
    categories: Any = (),
    records: Any = (),
) -> dict[str, Any]:
    """Scan one explicit PDF/DOI selection into a read-only candidate.

    ``pdf`` and ``doi`` are independent explicit selections; at least one is
    required. ``csl`` and ``index`` must be supplied together. All local paths
    must be absolute. Invalid argument types or selections raise
    ``ValueError`` before any file read. Missing, unsafe, or over-limit local
    sources are reported through ``sources`` and ``status`` instead.
    """

    if pdf is not None and not isinstance(pdf, Path):
        raise ValueError("pdf must be a pathlib.Path")
    if doi is not None:
        if not isinstance(doi, str):
            raise ValueError("doi must be text")
        if doi.strip() == "":
            raise ValueError("doi must not be blank")
    if csl is not None and not isinstance(csl, Path):
        raise ValueError("csl must be a pathlib.Path")
    if (csl is None) != (index is None):
        raise ValueError("csl and index must be provided together")
    if index is not None and (type(index) is not int or index < 0):
        raise ValueError("index must be a non-negative integer")
    if pdf is None and doi is None:
        raise ValueError("pdf or doi is required")
    if not isinstance(version_kind, str) or version_kind not in VERSION_KINDS:
        raise ValueError("unsupported version kind")
    if edition is not None:
        if not isinstance(edition, str) or edition.strip() == "":
            raise ValueError("edition must be non-empty text")

    validated_labels = _validate_labels(labels)
    validated_categories = _validate_categories(categories)
    validated_records = _validate_records(records)
    version = {"kind": version_kind, "edition": edition}

    review_reasons: list[str] = []
    blocking_reasons: list[str] = []

    pdf_entry: dict[str, Any] | None = None
    pdf_data: bytes | None = None
    if pdf is not None:
        pdf_entry, pdf_data, _pdf_error = _read_source(pdf, "pdf")

    csl_entry: dict[str, Any] | None = None
    csl_data: bytes | None = None
    if csl is not None:
        csl_entry, csl_data, _csl_error = _read_source(csl, "csl")

    sources = [
        entry for entry in (pdf_entry, csl_entry) if entry is not None
    ]
    for entry in sources:
        if entry["status"] == SOURCE_MISSING:
            _add_reason(
                review_reasons,
                (
                    "选定 PDF 来源缺失或不可读"
                    if entry["kind"] == "pdf"
                    else "选定 CSL 来源缺失或不可读"
                ),
            )

    pdf_signature: str | None = None
    if pdf_data is not None:
        pdf_signature = (
            "pdf" if pdf_data.startswith(b"%PDF-") else "not_pdf"
        )
        if pdf_signature == "not_pdf":
            _add_reason(
                review_reasons,
                "选定 PDF 缺少 PDF 文件头；仅登记文件摘要，未提取正文",
            )
            blocking_reasons.append(BLOCKING_PDF_SIGNATURE_MISSING)

    csl_record: dict[str, Any] | None = None
    csl_parse_reason: str | None = None
    if csl_entry is not None and csl_entry["status"] == SOURCE_AVAILABLE:
        try:
            selected_records = _csl_intake.parse_export(csl_data or b"")
        except (
            _audit._InvalidJson,
            _csl_intake._InvalidExport,
            _csl_intake._TooManyRecords,
        ):
            csl_parse_reason = (
                "CSL 导出无法解析（编码、JSON、结构或记录数不符合约定）"
            )
            blocking_reasons.append(BLOCKING_CSL_PARSE_ERROR)
        else:
            if index is None or index >= len(selected_records):
                raise ValueError("selected CSL index is out of range")
            csl_record = selected_records[index]

    fields: dict[str, Any]
    field_differences: list[dict[str, Any]]
    field_review_keys: list[str]
    csl_doi: dict[str, Any] | None
    if csl_record is not None:
        (
            fields,
            field_differences,
            field_review_keys,
            csl_doi,
            title_available,
        ) = _clean_csl_fields(csl_record)
        if not title_available and "title" not in field_review_keys:
            _add_reason(
                review_reasons,
                "CSL 选定记录缺少可用题名；不从文件名、正文或网络推断",
            )
        for key in field_review_keys:
            _add_reason(
                review_reasons,
                f"CSL 字段 {key} 结构超出支持范围，需人工复核",
            )
        if all(value is None for value in fields.values()):
            _add_reason(
                review_reasons,
                "CSL 选定记录未提供可用书目字段",
            )
    else:
        if csl_entry is None:
            empty_reason = "未提供 CSL 书目元数据"
        elif csl_entry["status"] == SOURCE_MISSING:
            empty_reason = "CSL 来源不可用，未读取书目字段"
        else:
            empty_reason = csl_parse_reason or "CSL 导出不可用"
        fields, field_differences = _empty_fields(empty_reason)
        field_review_keys = []
        csl_doi = None
        if csl_entry is None:
            _add_reason(review_reasons, empty_reason)
    if csl_parse_reason is not None:
        _add_reason(review_reasons, csl_parse_reason)

    explicit_doi = _parse_doi(doi) if doi is not None else None
    if explicit_doi is not None and not explicit_doi["accepted"]:
        _add_reason(
            review_reasons,
            "显式 DOI 输入边界不明确或非法；请更正选定输入："
            + "；".join(explicit_doi["review_reasons"]),
        )
        blocking_reasons.append(BLOCKING_EXPLICIT_DOI_INVALID)
    if csl_doi is not None and not csl_doi["accepted"]:
        _add_reason(
            review_reasons,
            "CSL DOI 边界不明确：" + "；".join(
                csl_doi["review_reasons"]
            ),
        )

    explicit_key = (
        explicit_doi["key"]
        if explicit_doi is not None and explicit_doi["accepted"]
        else None
    )
    csl_key = (
        csl_doi["key"]
        if csl_doi is not None and csl_doi["accepted"]
        else None
    )
    doi_conflict = bool(
        explicit_key is not None
        and csl_key is not None
        and explicit_key != csl_key
    )
    if doi_conflict:
        _add_reason(
            review_reasons, "显式 DOI 与 CSL DOI 比较键不一致"
        )
        blocking_reasons.append(BLOCKING_DOI_MISMATCH)
    doi_key = explicit_key if explicit_key is not None else csl_key
    _apply_explicit_doi_fallback(
        fields,
        field_differences,
        explicit_doi,
        csl_record,
        csl_doi,
    )
    if doi_key is None:
        _add_reason(
            review_reasons, "缺少 DOI 比较键，需人工审阅"
        )
    if version["kind"] == "unknown":
        _add_reason(review_reasons, "版别未知，需人工审阅")

    (
        relations,
        relations_array_valid,
        skipped_relation_entries,
        candidate_is_supplement,
        unknown_relation_types,
    ) = _extract_relations(csl_record)
    if not relations_array_valid:
        _add_reason(
            review_reasons,
            "CSL 关系结构超出支持范围，未用于判断",
        )
    elif skipped_relation_entries:
        if relations:
            _add_reason(
                review_reasons,
                f"CSL 关系数组有 {skipped_relation_entries} 个畸形条目"
                "已跳过；有效关系保留并作为待审证据",
            )
        else:
            _add_reason(
                review_reasons,
                f"CSL 关系数组有 {skipped_relation_entries} 个畸形条目"
                "已跳过；没有可用的有效关系",
            )
    if unknown_relation_types:
        _add_reason(
            review_reasons,
            "CSL 含未识别的关系类型："
            + "、".join(unknown_relation_types)
            + "；仅保留原始声明，不推断关系",
        )
    if candidate_is_supplement:
        _add_reason(
            review_reasons,
            "CSL 声明候选为补充材料，不能用作论文原文身份",
        )
        blocking_reasons.append(BLOCKING_CANDIDATE_DECLARED_SUPPLEMENT)
        if explicit_key is None:
            doi_key = None

    original_pdf_sha256 = (
        pdf_entry["sha256"]
        if pdf_entry is not None
        and pdf_entry["status"] == SOURCE_AVAILABLE
        and pdf_signature == "pdf"
        else None
    )
    if candidate_is_supplement:
        original_pdf_sha256 = None

    identity_withheld_reasons: list[str] = []
    if pdf_signature == "not_pdf":
        identity_withheld_reasons.append(BLOCKING_PDF_SIGNATURE_MISSING)
    if candidate_is_supplement:
        identity_withheld_reasons.append(
            BLOCKING_CANDIDATE_DECLARED_SUPPLEMENT
        )

    category_candidates, category_reasons = _match_categories(
        validated_labels, validated_categories
    )
    for reason in category_reasons:
        _add_reason(review_reasons, reason)

    duplicate_candidates = _match_records(
        fields,
        doi_key,
        version,
        original_pdf_sha256,
        validated_records,
        relations,
    )
    if duplicate_candidates:
        _add_reason(
            review_reasons,
            "存在重复或版本候选，需人工确认；未自动合并",
        )
        if any(
            _version_conflict(item["version_relation"])
            for item in duplicate_candidates
        ):
            _add_reason(
                review_reasons,
                "既有记录存在不同版别或版次，需人工确认",
            )

    ordered_blocking = [
        code for code in _BLOCKING_ORDER if code in set(blocking_reasons)
    ]
    if any(
        entry["status"] == SOURCE_MISSING for entry in sources
    ):
        status = STATUS_MISSING
    elif review_reasons or ordered_blocking:
        status = STATUS_NEEDS_REVIEW
    else:
        status = STATUS_READY

    selection_payload = {
        "kind": CANDIDATE_KIND,
        "pdf": (
            {
                "path": _identity_path(pdf_entry["path"]),
                "sha256": pdf_entry["sha256"],
                "bytes": pdf_entry["bytes"],
                "status": pdf_entry["status"],
            }
            if pdf_entry is not None
            else None
        ),
        "doi": (
            {
                "original": doi,
                "key": explicit_key,
                "accepted": bool(
                    explicit_doi is not None
                    and explicit_doi["accepted"]
                ),
            }
            if doi is not None
            else None
        ),
        "csl": (
            {
                "path": _identity_path(csl_entry["path"]),
                "index": index,
                "sha256": csl_entry["sha256"],
                "bytes": csl_entry["bytes"],
                "status": csl_entry["status"],
                "record_sha256": _record_sha256(csl_record),
            }
            if csl_entry is not None
            else None
        ),
        "version": {
            "kind": version["kind"],
            "edition": version["edition"],
        },
    }
    candidate_id = _canonical_sha256(selection_payload)

    provenance = {
        "candidate_kind": CANDIDATE_KIND,
        "selection_kinds": [
            kind
            for kind, present in (
                ("pdf", pdf_entry is not None),
                ("doi", doi is not None),
            )
            if present
        ],
        "original_doi": doi,
        "csl_index": index if csl_entry is not None else None,
        "candidate_is_supplement": candidate_is_supplement,
        "doi": {
            "original": doi,
            "form": (
                explicit_doi["form"]
                if explicit_doi is not None
                else None
            ),
            "accepted": bool(
                explicit_doi is not None and explicit_doi["accepted"]
            ),
            "doi": (
                explicit_doi["doi"]
                if explicit_doi is not None
                else None
            ),
            "key": explicit_key,
            "review_reasons": (
                list(explicit_doi["review_reasons"])
                if explicit_doi is not None
                else []
            ),
            "csl_original": (
                csl_doi["original"] if csl_doi is not None else None
            ),
            "csl_form": (
                csl_doi["form"] if csl_doi is not None else None
            ),
            "csl_key": csl_key,
            "conflict": doi_conflict,
            "selected_key": doi_key,
        },
        "pdf": (
            {
                "path": pdf_entry["path"],
                "source_sha256": pdf_entry["sha256"],
                "source_bytes": pdf_entry["bytes"],
                "status": pdf_entry["status"],
                "signature": pdf_signature,
                "original_identity_sha256": original_pdf_sha256,
                "identity_withheld": bool(identity_withheld_reasons),
                "identity_withheld_reasons": identity_withheld_reasons,
            }
            if pdf_entry is not None
            else None
        ),
        "csl": {
            "path": csl_entry["path"] if csl_entry is not None else None,
            "index": index if csl_entry is not None else None,
            "sha256": (
                csl_entry["sha256"] if csl_entry is not None else None
            ),
            "bytes": (
                csl_entry["bytes"] if csl_entry is not None else None
            ),
            "status": (
                csl_entry["status"] if csl_entry is not None else None
            ),
            "record_sha256": _record_sha256(csl_record),
            "record": copy.deepcopy(csl_record),
            "relations": copy.deepcopy(relations),
            "relations_valid": (
                relations_array_valid and skipped_relation_entries == 0
            ),
            "relations_skipped": skipped_relation_entries,
        },
    }

    return {
        "candidate_id": candidate_id,
        "status": status,
        "fields": fields,
        "field_differences": field_differences,
        "doi_key": doi_key,
        "version": version,
        "original_pdf_sha256": original_pdf_sha256,
        "sources": sources,
        "category_candidates": category_candidates,
        "duplicate_candidates": duplicate_candidates,
        "review_reasons": review_reasons,
        "blocking_reasons": ordered_blocking,
        "provenance": provenance,
    }


def recheck_sources(sources: Any) -> None:
    """Recheck returned sources with the same bounded reads and limits.

    Every entry must use the candidate source shape. An ``available`` source
    must still be an ordinary readable file with the same byte length and
    SHA-256; a ``missing`` source must still be unavailable. A changed or newly
    appeared source raises ``ValueError``. Read failures for an expected
    available source propagate as ``OSError``/``ValueError``. Nothing is
    written or parsed.
    """

    if not isinstance(sources, (list, tuple)):
        raise ValueError("sources must be a list or tuple")

    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("invalid source entry")
        kind = source.get("kind")
        if kind not in SOURCE_KINDS:
            raise ValueError("invalid source kind")
        status = source.get("status")
        if status not in (SOURCE_AVAILABLE, SOURCE_MISSING):
            raise ValueError("invalid source status")
        sha256 = source.get("sha256")
        length = source.get("bytes")
        if status == SOURCE_AVAILABLE:
            if (
                not isinstance(sha256, str)
                or _HEX64_RE.fullmatch(sha256) is None
            ):
                raise ValueError("invalid source digest")
            if type(length) is not int or length < 0:
                raise ValueError("invalid source length")
        elif sha256 is not None or length is not None:
            raise ValueError("invalid missing source fingerprint")

        absolute = _recheck_path(source.get("path"), kind)
        limit = MAX_PDF_BYTES if kind == "pdf" else MAX_CSL_BYTES

        if status == SOURCE_MISSING:
            try:
                _workbench_catalog.read_file(Path(absolute), limit)
            except (OSError, ValueError):
                continue
            raise ValueError("source appeared after the scan")

        data = _workbench_catalog.read_file(Path(absolute), limit)
        if (
            len(data) != length
            or hashlib.sha256(data).hexdigest() != sha256
        ):
            raise ValueError("source changed after the scan")
