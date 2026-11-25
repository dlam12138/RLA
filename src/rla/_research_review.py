"""Pure contract handling for the P4 offline research evidence review.

The functions here consume decoded JSON values and caller-supplied byte facts
only. They never open a path. A case declares one paper, its page count, the
expected PDF and page-text file digests, explicit authors, units, groups,
claims, and evidence. Optional source snapshots are explicitly selected JSON
documents whose digests the case fixes by local source ID. Optional human
adjudication is a separate document bound to the case digest.

Evidence locations use one-based physical page numbers and zero-based Unicode
code point half-open intervals. A declared quotation (or its digest) is
checked against the selected page text or snapshot fragment. Location and
fact confirmation stay separate: a located quotation does not by itself make
a relation or extraction true.

Every claim keeps its positive and negative evidence. ``review_pending``
records a locatable, direct, identity-, source-, content-, and time-suitable
support item with no usable contrary evidence. Only an explicit matching
human confirmation upgrades that state to ``reviewer_confirmed``; RLA never
emits an unconfirmed ``supported`` conclusion. Unresolved disagreement and
competing values in one defined single-value extraction context stay
``conflict``. Everything else stays ``unverified``. Repeated provenance or
identical quotation text is never counted as an independent second source,
and any unlocatable declared evidence keeps the whole report partial.
"""

from __future__ import annotations

import datetime
import hashlib
import re
import unicodedata
from typing import Any

from . import _paper_text
from ._strict_json import canonical_bytes, json_bytes

CASE_SCHEMA = "rla-research-review-case-v1"
SOURCE_SCHEMA = "rla-research-review-source-v1"
ADJUDICATION_SCHEMA = "rla-research-review-adjudication-v1"
REPORT_SCHEMA = "rla-research-review-report-v1"
RESULT_SCHEMA = "rla-research-review-result-v1"
BINDING_VERSION = "rla-research-review-binding-v2"

AUTHOR_KINDS = ("person", "organization")
SOURCE_KINDS = ("paper", "affiliation_page", "group_page", "registry")
CURRENT_SOURCE_KINDS = frozenset(
    {"affiliation_page", "group_page", "registry"}
)
PAPER_SOURCE_KINDS = frozenset({"pages", "paper"})

RELATION_TYPES = (
    "authorship_affiliation",
    "current_affiliation",
    "group_member",
    "group_unit",
    "corresponding_author",
    "group_pi",
)
_RELATION_TYPE_SET = frozenset(RELATION_TYPES)
CATALYST_FIELDS = ("catalyst", "temperature", "selectivity")
DFT_FIELDS = ("functional", "cutoff_energy")
EXTRACTION_TYPES = ("catalyst", "dft")
CLAIM_TYPES = (*RELATION_TYPES, *EXTRACTION_TYPES)

STANCES = ("support", "oppose", "clue")
BASES = ("explicit_id", "contextual", "name_only")
DECISIONS = ("confirm", "reject")
CONCLUSIONS = (
    "reviewer_confirmed",
    "review_pending",
    "unverified",
    "conflict",
)

_AS_OF_ROLES = frozenset(
    {
        "current_affiliation",
        "group_member",
        "group_unit",
        "group_pi",
    }
)
_NUMERIC_FIELDS = frozenset(
    {"temperature", "selectivity", "cutoff_energy"}
)
IDENTITY_KINDS = (
    "author",
    "group",
    "sample",
    "experiment",
    "calculation",
)

MAX_SOURCES = 32
MAX_AUTHORS = 256
MAX_UNITS = 128
MAX_GROUPS = 128
MAX_CLAIMS = 512
MAX_EVIDENCE = 1024
MAX_FRAGMENTS = 256
MAX_NAME_CHARS = 200
MAX_TITLE_CHARS = 300
MAX_PROVENANCE_CHARS = 200
MAX_QUOTE_CHARS = 4096
MAX_FRAGMENT_CHARS = 65_536

_ID_RE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_HEX_RE = re.compile(r"[0-9a-f]{64}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

_CLAIM_FIELDS = {
    "authorship_affiliation": ("author_id", "unit_id"),
    "current_affiliation": ("author_id", "unit_id", "as_of"),
    "group_member": ("author_id", "group_id"),
    "group_unit": ("group_id", "unit_id"),
    "corresponding_author": ("author_id",),
    "group_pi": ("author_id", "group_id"),
    "catalyst": (
        "sample_id",
        "experiment_id",
        "field",
        "value",
        "unit",
    ),
    "dft": ("calculation_id", "field", "value", "unit"),
}

_SCOPE = {
    "inference": "none",
    "network_access": "none",
    "provenance_trust": "caller_declared",
    "time_basis": "declared_iso_dates",
}


class ContractError(Exception):
    """One decoded document violates the P4 contract."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _fail(code: str) -> None:
    raise ContractError(code)


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _is_int(value: Any) -> bool:
    return type(value) is int


def _exact(value: Any, keys: set[str], code: str) -> None:
    if type(value) is not dict or set(value) != keys:
        _fail(code)


def _safe_text(
    value: Any, code: str, *, max_chars: int = MAX_NAME_CHARS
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


def _quote_text(value: Any, code: str) -> str:
    if (
        type(value) is not str
        or value == ""
        or len(value) > MAX_QUOTE_CHARS
    ):
        _fail(code)
    return value


def _identifier(value: Any, code: str) -> str:
    if type(value) is not str or _ID_RE.fullmatch(value) is None:
        _fail(code)
    return value


def _sha256_text(value: Any, code: str) -> str:
    if type(value) is not str or _HEX_RE.fullmatch(value) is None:
        _fail(code)
    return value


def _date_text(value: Any, code: str) -> str:
    if type(value) is not str or _DATE_RE.fullmatch(value) is None:
        _fail(code)
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        _fail(code)
    return value


def _list(value: Any, code: str, *, maximum: int, minimum: int = 0) -> list:
    if (
        type(value) is not list
        or len(value) < minimum
        or len(value) > maximum
    ):
        _fail(code)
    return value


def _unique_ids(
    items: list[dict[str, Any]], key: str, code: str
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in items:
        identifier = item[key]
        if identifier in result:
            _fail(code)
        result[identifier] = item
    return result


def parse_case(value: Any) -> dict[str, Any]:
    """Validate one case document and return its normalized form."""

    code = "invalid_case"
    _exact(
        value,
        {
            "schema",
            "case_id",
            "paper",
            "page_count",
            "pdf_sha256",
            "pages_sha256",
            "sources",
            "authors",
            "units",
            "groups",
            "claims",
            "evidence",
        },
        code,
    )
    if value["schema"] != CASE_SCHEMA:
        _fail(code)

    case_id = _identifier(value["case_id"], code)

    paper = value["paper"]
    _exact(
        paper,
        {
            "paper_id",
            "title",
            "publication_date",
            "observed_on",
            "as_of",
        },
        code,
    )
    normalized_paper = {
        "paper_id": _identifier(paper["paper_id"], code),
        "title": _safe_text(
            paper["title"], code, max_chars=MAX_TITLE_CHARS
        ),
        "publication_date": _date_text(
            paper["publication_date"], code
        ),
        "observed_on": _date_text(paper["observed_on"], code),
        "as_of": _date_text(paper["as_of"], code),
    }

    page_count = value["page_count"]
    if (
        not _is_int(page_count)
        or page_count < 1
        or page_count > _paper_text.MAX_PAGE_COUNT
    ):
        _fail(code)

    pdf_sha256 = _sha256_text(value["pdf_sha256"], code)
    pages_sha256 = _sha256_text(value["pages_sha256"], code)

    source_items = _list(
        value["sources"], code, maximum=MAX_SOURCES
    )
    sources: list[dict[str, str]] = []
    for item in source_items:
        _exact(item, {"source_id", "file_sha256"}, code)
        sources.append(
            {
                "source_id": _identifier(item["source_id"], code),
                "file_sha256": _sha256_text(
                    item["file_sha256"], code
                ),
            }
        )
    _unique_ids(sources, "source_id", code)

    author_items = _list(
        value["authors"], code, maximum=MAX_AUTHORS
    )
    authors: list[dict[str, str]] = []
    for item in author_items:
        _exact(item, {"author_id", "name", "kind"}, code)
        kind = item["kind"]
        if type(kind) is not str or kind not in AUTHOR_KINDS:
            _fail(code)
        authors.append(
            {
                "author_id": _identifier(item["author_id"], code),
                "name": _safe_text(item["name"], code),
                "kind": kind,
            }
        )
    authors_by_id = _unique_ids(authors, "author_id", code)

    unit_items = _list(value["units"], code, maximum=MAX_UNITS)
    units: list[dict[str, str]] = []
    for item in unit_items:
        _exact(item, {"unit_id", "name"}, code)
        units.append(
            {
                "unit_id": _identifier(item["unit_id"], code),
                "name": _safe_text(item["name"], code),
            }
        )
    units_by_id = _unique_ids(units, "unit_id", code)

    group_items = _list(value["groups"], code, maximum=MAX_GROUPS)
    groups: list[dict[str, str]] = []
    for item in group_items:
        _exact(item, {"group_id", "name"}, code)
        groups.append(
            {
                "group_id": _identifier(item["group_id"], code),
                "name": _safe_text(item["name"], code),
            }
        )
    groups_by_id = _unique_ids(groups, "group_id", code)

    claim_items = _list(
        value["claims"], code, maximum=MAX_CLAIMS
    )
    claims: list[dict[str, Any]] = []
    for item in claim_items:
        if type(item) is not dict:
            _fail(code)
        claim_type = item.get("type")
        if type(claim_type) is not str or claim_type not in CLAIM_TYPES:
            _fail(code)
        fields = _CLAIM_FIELDS[claim_type]
        _exact(item, {"claim_id", "type", *fields}, code)
        claim: dict[str, Any] = {
            "claim_id": _identifier(item["claim_id"], code),
            "type": claim_type,
        }
        for field in fields:
            if field in {"author_id", "unit_id", "group_id"}:
                claim[field] = _identifier(item[field], code)
            elif field in {"sample_id", "calculation_id"}:
                claim[field] = _identifier(item[field], code)
            elif field == "experiment_id":
                claim[field] = (
                    None
                    if item[field] is None
                    else _identifier(item[field], code)
                )
            elif field == "as_of":
                claim[field] = _date_text(item[field], code)
            elif field == "field":
                allowed = (
                    CATALYST_FIELDS
                    if claim_type == "catalyst"
                    else DFT_FIELDS
                )
                if (
                    type(item[field]) is not str
                    or item[field] not in allowed
                ):
                    _fail(code)
                claim[field] = item[field]
            else:
                claim[field] = _safe_text(
                    item[field], code, max_chars=MAX_QUOTE_CHARS
                )
        claims.append(claim)
    claims_by_id = _unique_ids(claims, "claim_id", code)
    relation_keys: set[tuple[Any, ...]] = set()
    for claim in claims:
        if claim["type"] not in _RELATION_TYPE_SET:
            continue
        key = (claim["type"],) + tuple(
            claim[field] for field in _CLAIM_FIELDS[claim["type"]]
        )
        if key in relation_keys:
            _fail(code)
        relation_keys.add(key)
    _validate_claim_references(
        claims,
        authors_by_id,
        units_by_id,
        groups_by_id,
        normalized_paper,
        code,
    )

    evidence_items = _list(
        value["evidence"], code, maximum=MAX_EVIDENCE
    )
    evidence: list[dict[str, Any]] = []
    for item in evidence_items:
        evidence.append(
            _parse_evidence(
                item,
                claims_by_id,
                {entry["source_id"] for entry in sources},
                page_count,
                code,
            )
        )
    _unique_ids(evidence, "evidence_id", code)

    return {
        "case_id": case_id,
        "paper": normalized_paper,
        "page_count": page_count,
        "pdf_sha256": pdf_sha256,
        "pages_sha256": pages_sha256,
        "sources": sources,
        "authors": authors,
        "units": units,
        "groups": groups,
        "claims": claims,
        "evidence": evidence,
    }


def _validate_claim_references(
    claims: list[dict[str, Any]],
    authors: dict[str, dict[str, Any]],
    units: dict[str, dict[str, Any]],
    groups: dict[str, dict[str, Any]],
    paper: dict[str, str],
    code: str,
) -> None:
    for claim in claims:
        claim_type = claim["type"]
        if "author_id" in claim and claim["author_id"] not in authors:
            _fail(code)
        if "unit_id" in claim and claim["unit_id"] not in units:
            _fail(code)
        if "group_id" in claim and claim["group_id"] not in groups:
            _fail(code)
        if (
            claim_type == "current_affiliation"
            and claim["as_of"] != paper["as_of"]
        ):
            _fail(code)


def _parse_evidence(
    item: Any,
    claims: dict[str, dict[str, Any]],
    source_ids: set[str],
    page_count: int,
    code: str,
) -> dict[str, Any]:
    if type(item) is not dict:
        _fail(code)
    required = {
        "evidence_id",
        "claim_id",
        "stance",
        "direct",
        "location",
        "identity",
        "applicable_on",
    }
    optional = {"quote", "quote_sha256"}
    keys = set(item)
    if not required <= keys or keys - required - optional:
        _fail(code)
    if "quote" not in item and "quote_sha256" not in item:
        _fail(code)

    evidence_id = _identifier(item["evidence_id"], code)
    claim_id = _identifier(item["claim_id"], code)
    if claim_id not in claims:
        _fail(code)
    stance = item["stance"]
    if type(stance) is not str or stance not in STANCES:
        _fail(code)
    direct = item["direct"]
    if type(direct) is not bool:
        _fail(code)
    applicable_on = _date_text(item["applicable_on"], code)

    identity = item["identity"]
    _exact(identity, {"kind", "id", "basis"}, code)
    identity_kind = identity["kind"]
    if (
        type(identity_kind) is not str
        or identity_kind not in IDENTITY_KINDS
    ):
        _fail(code)
    identity_id = _identifier(identity["id"], code)
    basis = identity["basis"]
    if type(basis) is not str or basis not in BASES:
        _fail(code)

    location = item["location"]
    if type(location) is not dict:
        _fail(code)
    location_kind = location.get("kind")
    if location_kind == "page":
        _exact(location, {"kind", "page", "start", "end"}, code)
        page = location["page"]
        if (
            not _is_int(page)
            or page < 1
            or page > page_count
        ):
            _fail(code)
        start = location["start"]
        end = location["end"]
        if (
            not _is_int(start)
            or not _is_int(end)
            or start < 0
            or end <= start
            or end - start > MAX_QUOTE_CHARS
        ):
            _fail(code)
        normalized_location = {
            "kind": "page",
            "page": page,
            "start": start,
            "end": end,
        }
    elif location_kind == "snapshot":
        _exact(
            location,
            {
                "kind",
                "source_id",
                "fragment_id",
                "start",
                "end",
            },
            code,
        )
        source_id = _identifier(location["source_id"], code)
        if source_id not in source_ids:
            _fail(code)
        fragment_id = _identifier(location["fragment_id"], code)
        start = location["start"]
        end = location["end"]
        if (
            not _is_int(start)
            or not _is_int(end)
            or start < 0
            or end <= start
            or end - start > MAX_QUOTE_CHARS
        ):
            _fail(code)
        normalized_location = {
            "kind": "snapshot",
            "source_id": source_id,
            "fragment_id": fragment_id,
            "start": start,
            "end": end,
        }
    else:
        _fail(code)

    quote = None
    if "quote" in item:
        quote = _quote_text(item["quote"], code)
    declared_sha256 = (
        _sha256_text(item["quote_sha256"], code)
        if "quote_sha256" in item
        else _sha256_bytes(quote.encode("utf-8"))
    )
    if quote is not None and (
        _sha256_bytes(quote.encode("utf-8")) != declared_sha256
    ):
        _fail(code)

    return {
        "evidence_id": evidence_id,
        "claim_id": claim_id,
        "stance": stance,
        "direct": direct,
        "location": normalized_location,
        "identity": {
            "kind": identity_kind,
            "id": identity_id,
            "basis": basis,
        },
        "applicable_on": applicable_on,
        "quote": quote,
        "quote_sha256": declared_sha256,
    }


def parse_source(
    value: Any, *, file_sha256: str, file_bytes: int
) -> dict[str, Any]:
    """Validate one selected snapshot and keep its file facts."""

    code = "invalid_source"
    _exact(
        value,
        {
            "schema",
            "source_id",
            "kind",
            "provenance",
            "observed_on",
            "fragments",
        },
        code,
    )
    if value["schema"] != SOURCE_SCHEMA:
        _fail(code)
    source_id = _identifier(value["source_id"], code)
    kind = value["kind"]
    if type(kind) is not str or kind not in SOURCE_KINDS:
        _fail(code)
    provenance = _safe_text(
        value["provenance"], code, max_chars=MAX_PROVENANCE_CHARS
    )
    observed_on = _date_text(value["observed_on"], code)

    fragment_items = _list(
        value["fragments"], code, maximum=MAX_FRAGMENTS, minimum=1
    )
    fragments: list[dict[str, str]] = []
    for item in fragment_items:
        _exact(item, {"fragment_id", "text"}, code)
        text = item["text"]
        if (
            type(text) is not str
            or text == ""
            or len(text) > MAX_FRAGMENT_CHARS
        ):
            _fail(code)
        fragments.append(
            {
                "fragment_id": _identifier(item["fragment_id"], code),
                "text": text,
            }
        )
    fragments_by_id = _unique_ids(fragments, "fragment_id", code)

    return {
        "source_id": source_id,
        "kind": kind,
        "provenance": provenance,
        "observed_on": observed_on,
        "fragments": fragments,
        "fragments_by_id": fragments_by_id,
        "file_sha256": file_sha256,
        "file_bytes": file_bytes,
    }


def parse_adjudication(value: Any) -> dict[str, Any]:
    """Validate one optional human adjudication document."""

    code = "invalid_adjudication"
    _exact(
        value,
        {
            "schema",
            "case_sha256",
            "reviewer",
            "reviewed_on",
            "decisions",
        },
        code,
    )
    if value["schema"] != ADJUDICATION_SCHEMA:
        _fail(code)
    case_sha256 = _sha256_text(value["case_sha256"], code)
    reviewer = _safe_text(value["reviewer"], code)
    reviewed_on = _date_text(value["reviewed_on"], code)

    items = _list(
        value["decisions"], code, maximum=MAX_CLAIMS
    )
    decisions: list[dict[str, str]] = []
    for item in items:
        _exact(item, {"claim_id", "decision"}, code)
        decision = item["decision"]
        if type(decision) is not str or decision not in DECISIONS:
            _fail(code)
        decisions.append(
            {
                "claim_id": _identifier(item["claim_id"], code),
                "decision": decision,
            }
        )
    _unique_ids(decisions, "claim_id", code)

    return {
        "case_sha256": case_sha256,
        "reviewer": reviewer,
        "reviewed_on": reviewed_on,
        "decisions": decisions,
    }


def _binding_sha256(
    *,
    pdf_sha256: str,
    pdf_bytes: int,
    pages_file_sha256: str,
    pages_file_bytes: int,
    case_file_sha256: str,
    case_file_bytes: int,
    sources: list[dict[str, Any]],
) -> str:
    material = {
        "version": BINDING_VERSION,
        "pdf": {"sha256": pdf_sha256, "bytes": pdf_bytes},
        "pages": {
            "sha256": pages_file_sha256,
            "bytes": pages_file_bytes,
        },
        "case": {
            "sha256": case_file_sha256,
            "bytes": case_file_bytes,
        },
        "sources": [
            {
                "source_id": source["source_id"],
                "sha256": source["file_sha256"],
                "bytes": source["file_bytes"],
            }
            for source in sorted(
                sources, key=lambda item: item["source_id"]
            )
        ],
    }
    return _sha256_bytes(canonical_bytes(material))


def _source_maps(
    case: dict[str, Any], sources: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    declared = {
        entry["source_id"]: entry["file_sha256"]
        for entry in case["sources"]
    }
    selected: dict[str, dict[str, Any]] = {}
    for source in sources:
        source_id = source["source_id"]
        if source_id not in declared or source_id in selected:
            _fail("source_unexpected")
        selected[source_id] = source
    for source_id, expected in declared.items():
        source = selected.get(source_id)
        if source is None:
            _fail("source_missing")
        if source["file_sha256"] != expected:
            _fail("source_mismatch")
    return selected


def _coverage(page_count: int, pages: dict[str, Any]) -> dict[str, Any]:
    counts = {
        "ok": 0,
        "blank": 0,
        "truncated": 0,
        "failed": 0,
        "missing": 0,
    }
    entries: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for page in range(1, page_count + 1):
        entry = pages["pages"].get(page)
        if entry is None:
            status = "missing"
            record = {"page": page, "status": status}
        else:
            status = entry["status"]
            record = {"page": page, "status": status}
            if status == "failed" and entry["reason"] is not None:
                record["reason"] = entry["reason"]
        counts[status] += 1
        entries.append(record)
        if status in {"missing", "failed", "truncated"}:
            gaps.append(dict(record))
    return {
        "page_count": page_count,
        "complete": counts["missing"] == 0
        and counts["failed"] == 0
        and counts["truncated"] == 0,
        "counts": counts,
        "pages": entries,
        "gaps": gaps,
    }


def _claim_identity(claim: dict[str, Any]) -> tuple[str, str | None]:
    claim_type = claim["type"]
    if claim_type in {
        "authorship_affiliation",
        "current_affiliation",
        "group_member",
        "corresponding_author",
        "group_pi",
    }:
        return "author", claim["author_id"]
    if claim_type == "group_unit":
        return "group", claim["group_id"]
    if claim_type == "dft":
        return "calculation", claim["calculation_id"]
    return "sample", claim["sample_id"]


def _identity_ok(
    claim: dict[str, Any], identity: dict[str, str]
) -> bool:
    if claim["type"] == "catalyst":
        if identity["kind"] == "sample":
            return identity["id"] == claim["sample_id"]
        if identity["kind"] == "experiment":
            return (
                claim["experiment_id"] is not None
                and identity["id"] == claim["experiment_id"]
            )
        return False
    expected_kind, expected_id = _claim_identity(claim)
    return identity["kind"] == expected_kind and identity["id"] == expected_id


def _source_suitable(
    claim_type: str, source_kind: str
) -> bool:
    if claim_type == "current_affiliation":
        return source_kind in CURRENT_SOURCE_KINDS
    if claim_type in {
        "authorship_affiliation",
        "corresponding_author",
        "catalyst",
        "dft",
    }:
        return source_kind in PAPER_SOURCE_KINDS
    return True


def _time_suitable(
    claim: dict[str, Any],
    applicable_on: str,
    observed_on: str,
    paper: dict[str, str],
) -> bool:
    """Require the exact applicable date for the claim's target moment.

    Role and group statements are anchored to the case ``as_of``; paper-time
    authorship, corresponding-author, and domain values are anchored to the
    publication date. A later start date is not treated as valid for an
    earlier target, and a source observed before the applicable date cannot
    confirm it.
    """

    if claim["type"] in _AS_OF_ROLES:
        target = paper["as_of"]
    else:
        target = paper["publication_date"]
    return applicable_on == target and observed_on >= applicable_on


def _context_id(claim: dict[str, Any]) -> str:
    if claim["type"] == "catalyst":
        experiment = claim["experiment_id"] or "-"
        return (
            f"catalyst:{claim['sample_id']}:{experiment}:"
            f"{claim['field']}"
        )
    return f"dft:{claim['calculation_id']}:{claim['field']}"


def _extraction_contexts(
    claims: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    contexts: dict[str, dict[str, Any]] = {}
    for claim in claims:
        if claim["type"] not in EXTRACTION_TYPES:
            continue
        context_id = _context_id(claim)
        context = contexts.get(context_id)
        if context is None:
            context = {
                "context_id": context_id,
                "kind": claim["type"],
                "field": claim["field"],
                "values": {},
                "claim_ids": [],
            }
            if claim["type"] == "catalyst":
                context["sample_id"] = claim["sample_id"]
                context["experiment_id"] = claim["experiment_id"]
            else:
                context["calculation_id"] = claim["calculation_id"]
            contexts[context_id] = context
        pair = (claim["value"], claim["unit"])
        value = context["values"].get(pair)
        if value is None:
            value = {
                "value": claim["value"],
                "unit": claim["unit"],
                "claim_ids": [],
            }
            context["values"][pair] = value
        value["claim_ids"].append(claim["claim_id"])
        context["claim_ids"].append(claim["claim_id"])

    report: list[dict[str, Any]] = []
    conflicts: dict[str, bool] = {}
    for context in contexts.values():
        values = list(context.pop("values").values())
        report.append(
            {
                **context,
                "values": values,
                "conflict": len(values) > 1,
            }
        )
        for claim_id in context["claim_ids"]:
            conflicts[claim_id] = len(values) > 1
    return report, conflicts


def _locate(
    evidence: dict[str, Any],
    paper: dict[str, str],
    pages: dict[str, Any],
    sources: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], str, str | None, str | None, str | None]:
    location = evidence["location"]
    if location["kind"] == "page":
        source = {
            "kind": "pages",
            "source_id": None,
            "provenance": f"paper:{paper['paper_id']}",
            "observed_on": paper["observed_on"],
        }
        entry = pages["pages"].get(location["page"])
        if entry is None:
            return source, "unlocatable", "missing_page", None, "missing"
        page_status = entry["status"]
        if page_status == "failed":
            return (
                source,
                "unlocatable",
                "failed_page",
                None,
                page_status,
            )
        if page_status == "blank":
            return (
                source,
                "unlocatable",
                "blank_page",
                None,
                page_status,
            )
        text = entry["text"]
    else:
        source_doc = sources[location["source_id"]]
        source = {
            "kind": source_doc["kind"],
            "source_id": source_doc["source_id"],
            "provenance": source_doc["provenance"],
            "observed_on": source_doc["observed_on"],
        }
        page_status = None
        fragment = source_doc["fragments_by_id"].get(
            location["fragment_id"]
        )
        if fragment is None:
            return (
                source,
                "unlocatable",
                "fragment_missing",
                None,
                page_status,
            )
        text = fragment["text"]

    start = location["start"]
    end = location["end"]
    if end > len(text):
        return (
            source,
            "unlocatable",
            "span_out_of_range",
            None,
            page_status,
        )
    selected = text[start:end]

    if evidence["quote"] is not None and evidence["quote"] != selected:
        return (
            source,
            "unlocatable",
            "quote_mismatch",
            None,
            page_status,
        )
    if _sha256_bytes(selected.encode("utf-8")) != evidence[
        "quote_sha256"
    ]:
        return (
            source,
            "unlocatable",
            "quote_mismatch",
            None,
            page_status,
        )
    return source, "located", None, selected, page_status


_NUMERIC_TOKEN_EXTRA = frozenset("._,-+−")
_TERM_TOKEN_EXTRA = frozenset("_/+-")


def _clear_token_side(character: str, extras: frozenset[str]) -> bool:
    return character == "" or (
        not character.isalnum() and character not in extras
    )


def _term_present(text: str, value: str) -> bool:
    """Match a term only when it is a complete token on both sides."""

    cursor = 0
    while True:
        index = text.find(value, cursor)
        if index < 0:
            return False
        before = text[index - 1] if index else ""
        after_index = index + len(value)
        after = text[after_index] if after_index < len(text) else ""
        if _clear_token_side(
            before, _TERM_TOKEN_EXTRA
        ) and _clear_token_side(after, _TERM_TOKEN_EXTRA):
            return True
        cursor = index + 1


def _unit_end(text: str, cursor: int) -> bool:
    after = text[cursor] if cursor < len(text) else ""
    return _clear_token_side(after, _TERM_TOKEN_EXTRA)


def _same_line_space(character: str) -> bool:
    """Accept a tab or a Unicode Space Separator (Zs) character.

    Line, paragraph, and other control separators are excluded, so a value
    and its unit can never be joined across a line boundary.
    """

    return (
        character == "\t"
        or unicodedata.category(character) == "Zs"
    )


def _numeric_presence(
    text: str, value: str, unit: str
) -> tuple[bool, bool]:
    """Check one numeric literal and its adjacent unit as a whole token.

    A negative sign, digit, decimal point, or underscore immediately before
    the literal means it is part of a longer number (for example ASCII ``-``,
    Unicode minus ``−``, or ``195``). After the literal, either a token
    boundary, or the verbatim unit separated by tabs or Unicode Space
    Separator (Zs) characters (such as U+00A0, U+2009, or U+202F) on the same
    line, is required. Line and paragraph separators do not join the two
    literals. Units and values are never normalised or inferred.
    """

    value_present = False
    unit_present = False
    cursor = 0
    while True:
        index = text.find(value, cursor)
        if index < 0:
            return value_present, unit_present
        before = text[index - 1] if index else ""
        if _clear_token_side(before, _NUMERIC_TOKEN_EXTRA):
            after_index = index + len(value)
            unit_cursor = after_index
            while (
                unit_cursor < len(text)
                and _same_line_space(text[unit_cursor])
            ):
                unit_cursor += 1
            if text.startswith(unit, unit_cursor) and _unit_end(
                text, unit_cursor + len(unit)
            ):
                value_present = True
                unit_present = True
            else:
                after = (
                    text[after_index]
                    if after_index < len(text)
                    else ""
                )
                if _clear_token_side(after, _NUMERIC_TOKEN_EXTRA):
                    value_present = True
        cursor = index + 1


def _evidence_records(
    case: dict[str, Any],
    pages: dict[str, Any],
    sources: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    claims = {claim["claim_id"]: claim for claim in case["claims"]}
    records: list[dict[str, Any]] = []
    for evidence in case["evidence"]:
        claim = claims[evidence["claim_id"]]
        (
            source,
            location_status,
            location_reason,
            located_text,
            page_status,
        ) = _locate(evidence, case["paper"], pages, sources)
        identity_ok = _identity_ok(claim, evidence["identity"])
        source_ok = _source_suitable(claim["type"], source["kind"])
        time_ok = _time_suitable(
            claim,
            evidence["applicable_on"],
            source["observed_on"],
            case["paper"],
        )
        basis_ok = evidence["identity"]["basis"] != "name_only"
        located = location_status == "located"
        value_present = None
        unit_present = None
        content_ok = True
        if claim["type"] in EXTRACTION_TYPES and located_text is not None:
            if claim["field"] in _NUMERIC_FIELDS:
                value_present, unit_present = _numeric_presence(
                    located_text,
                    claim["value"],
                    claim["unit"],
                )
            else:
                value_present = _term_present(
                    located_text, claim["value"]
                )
                unit_present = None
            content_ok = value_present and unit_present is not False
        usable_support = (
            located
            and evidence["stance"] == "support"
            and evidence["direct"]
            and basis_ok
            and identity_ok
            and source_ok
            and time_ok
            and content_ok
        )
        usable_oppose = (
            located
            and evidence["stance"] == "oppose"
            and basis_ok
            and identity_ok
            and source_ok
            and time_ok
        )
        located_text_sha256 = (
            _sha256_bytes(located_text.encode("utf-8"))
            if located_text is not None
            else None
        )
        records.append(
            {
                "evidence_id": evidence["evidence_id"],
                "claim_id": evidence["claim_id"],
                "stance": evidence["stance"],
                "direct": evidence["direct"],
                "identity": evidence["identity"],
                "applicable_on": evidence["applicable_on"],
                "location": evidence["location"],
                "source": source,
                "page_status": page_status,
                "location_status": location_status,
                "location_reason": location_reason,
                "declared_quote": evidence["quote"],
                "declared_sha256": evidence["quote_sha256"],
                "located_text": located_text,
                "located_text_sha256": located_text_sha256,
                "identity_suitable": identity_ok,
                "source_suitable": source_ok,
                "time_suitable": time_ok,
                "value_present": value_present,
                "unit_present": unit_present,
                "content_suitable": content_ok,
                "usable_support": usable_support,
                "usable_oppose": usable_oppose,
            }
        )
    return records


def _independent_support(records: list[dict[str, Any]]) -> int:
    usable = [record for record in records if record["usable_support"]]
    if not usable:
        return 0

    parent = list(range(len(usable)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    seen: dict[tuple[str, str], int] = {}
    for index, record in enumerate(usable):
        keys = (
            ("provenance", record["source"]["provenance"]),
            ("text", record["located_text_sha256"] or ""),
        )
        for kind, value in keys:
            key = (kind, value)
            other = seen.get(key)
            if other is None:
                seen[key] = index
            else:
                union(other, index)
    return len({find(index) for index in range(len(usable))})


def _claim_conclusion(
    claim: dict[str, Any],
    records: list[dict[str, Any]],
    context_conflict: bool,
    decision: str | None,
) -> tuple[str, list[str]]:
    supports = [record for record in records if record["usable_support"]]
    opposes = [record for record in records if record["usable_oppose"]]

    def subject_suitable(record: dict[str, Any]) -> bool:
        return (
            record["stance"] == "oppose"
            and record["identity_suitable"]
            and record["source_suitable"]
            and record["time_suitable"]
        )

    pending_unlocated = any(
        subject_suitable(record)
        and record["location_status"] == "unlocatable"
        for record in records
    )
    pending_ambiguous = any(
        subject_suitable(record)
        and record["location_status"] == "located"
        and record["identity"]["basis"] == "name_only"
        for record in records
    )
    reasons: list[str] = []

    if context_conflict:
        reasons.append("context_conflict")
    if supports and opposes:
        reasons.append("conflicting_evidence")
    if context_conflict or (supports and opposes):
        conclusion = "conflict"
    elif opposes:
        conclusion = "unverified"
        reasons.append("contrary_evidence_only")
    elif supports:
        if pending_unlocated:
            reasons.append("oppose_unlocated")
        if pending_ambiguous:
            reasons.append("oppose_ambiguous")
        conclusion = "review_pending"
        if (
            decision == "confirm"
            and not pending_unlocated
            and not pending_ambiguous
        ):
            conclusion = "reviewer_confirmed"
    else:
        conclusion = "unverified"
        located_support = [
            record
            for record in records
            if record["location_status"] == "located"
            and record["stance"] == "support"
        ]
        if located_support:
            reasons.append("support_unsuitable")
        elif any(
            record["location_status"] == "located"
            and record["stance"] == "clue"
            for record in records
        ):
            reasons.append("clue_only")
        elif records:
            reasons.append("no_usable_evidence")
        else:
            reasons.append("no_evidence")

    if decision == "reject":
        if conclusion in {"review_pending", "reviewer_confirmed"}:
            conclusion = "unverified"
        if conclusion == "unverified":
            reasons.append("reviewer_rejected")
    return conclusion, sorted(set(reasons))


def _claim_record(
    claim: dict[str, Any],
    records: list[dict[str, Any]],
    context_conflict: bool,
    decision: str | None,
) -> dict[str, Any]:
    conclusion, reasons = _claim_conclusion(
        claim, records, context_conflict, decision
    )
    independent = _independent_support(records)
    record = {
        "claim_id": claim["claim_id"],
        "type": claim["type"],
        "conclusion": conclusion,
        "conclusion_reasons": reasons,
        "adjudication": decision,
        "evidence": {
            "total": len(records),
            "located": sum(
                1
                for item in records
                if item["location_status"] == "located"
            ),
            "support_located": sum(
                1
                for item in records
                if item["location_status"] == "located"
                and item["stance"] == "support"
            ),
            "support_usable": sum(
                1 for item in records if item["usable_support"]
            ),
            "oppose_located": sum(
                1
                for item in records
                if item["location_status"] == "located"
                and item["stance"] == "oppose"
            ),
            "oppose_usable": sum(
                1 for item in records if item["usable_oppose"]
            ),
            "clue_located": sum(
                1
                for item in records
                if item["location_status"] == "located"
                and item["stance"] == "clue"
            ),
            "independent_support_sources": independent,
            "corroborated_independently": independent >= 2,
        },
    }
    for field in _CLAIM_FIELDS[claim["type"]]:
        record[field] = claim[field]
    return record


def _source_origins(
    sources: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    groups: dict[str, list[str]] = {}
    for source in sources:
        groups.setdefault(source["provenance"], []).append(
            source["source_id"]
        )
    return [
        {
            "provenance": provenance,
            "source_ids": sorted(source_ids),
        }
        for provenance, source_ids in sorted(groups.items())
    ]


def build_report(
    *,
    case: dict[str, Any],
    pages_value: Any,
    pdf_sha256: str,
    pdf_bytes: int,
    pages_file_sha256: str,
    pages_file_bytes: int,
    case_file_sha256: str,
    case_file_bytes: int,
    sources: list[dict[str, Any]],
    adjudication: dict[str, Any] | None,
    adjudication_file_sha256: str | None,
    adjudication_file_bytes: int | None,
) -> tuple[dict[str, Any], bytes]:
    """Cross-check every input and render one deterministic report."""

    if case["pdf_sha256"] != pdf_sha256:
        _fail("source_mismatch")
    if case["pages_sha256"] != pages_file_sha256:
        _fail("source_mismatch")

    try:
        pages = _paper_text.parse_pages(pages_value, case["page_count"])
    except _paper_text.ContractError:
        _fail("invalid_pages")
    if (
        pages["source_sha256"] != pdf_sha256
        or pages["source_bytes"] != pdf_bytes
    ):
        _fail("source_mismatch")

    selected = _source_maps(case, sources)
    case_sha256 = _binding_sha256(
        pdf_sha256=pdf_sha256,
        pdf_bytes=pdf_bytes,
        pages_file_sha256=pages_file_sha256,
        pages_file_bytes=pages_file_bytes,
        case_file_sha256=case_file_sha256,
        case_file_bytes=case_file_bytes,
        sources=sources,
    )

    decision_map: dict[str, str] = {}
    adjudication_report = None
    if adjudication is not None:
        if adjudication["case_sha256"] != case_sha256:
            _fail("adjudication_mismatch")
        claim_ids = {claim["claim_id"] for claim in case["claims"]}
        for item in adjudication["decisions"]:
            if item["claim_id"] not in claim_ids:
                _fail("invalid_adjudication")
            decision_map[item["claim_id"]] = item["decision"]
        adjudication_report = {
            "reviewer": adjudication["reviewer"],
            "reviewed_on": adjudication["reviewed_on"],
            "case_sha256": adjudication["case_sha256"],
            "file_sha256": adjudication_file_sha256,
            "file_bytes": adjudication_file_bytes,
            "decisions": adjudication["decisions"],
        }

    contexts, context_conflicts = _extraction_contexts(case["claims"])
    evidence_records = _evidence_records(case, pages, selected)
    by_claim: dict[str, list[dict[str, Any]]] = {
        claim["claim_id"]: [] for claim in case["claims"]
    }
    for record in evidence_records:
        by_claim[record["claim_id"]].append(record)

    claim_records = [
        _claim_record(
            claim,
            by_claim[claim["claim_id"]],
            context_conflicts.get(claim["claim_id"], False),
            decision_map.get(claim["claim_id"]),
        )
        for claim in case["claims"]
    ]

    counts = {conclusion: 0 for conclusion in CONCLUSIONS}
    for claim in claim_records:
        counts[claim["conclusion"]] += 1

    coverage = _coverage(case["page_count"], pages)
    status_reasons: list[str] = []
    if not coverage["complete"]:
        status_reasons.append("coverage_gap")
    if any(
        record["location_status"] == "unlocatable"
        for record in evidence_records
    ):
        status_reasons.append("evidence_gap")
    if counts["review_pending"]:
        status_reasons.append("review_pending")
    if counts["unverified"]:
        status_reasons.append("unverified_claim")
    if counts["conflict"]:
        status_reasons.append("conflict")
    status = "complete" if not status_reasons else "partial"

    report = {
        "schema": REPORT_SCHEMA,
        "case_id": case["case_id"],
        "status": status,
        "status_reasons": status_reasons,
        "case_sha256": case_sha256,
        "binding_version": BINDING_VERSION,
        "inputs": {
            "pdf": {"sha256": pdf_sha256, "bytes": pdf_bytes},
            "pages": {
                "sha256": pages_file_sha256,
                "bytes": pages_file_bytes,
            },
            "case": {
                "sha256": case_file_sha256,
                "bytes": case_file_bytes,
            },
            "sources": [
                {
                    "source_id": source["source_id"],
                    "sha256": source["file_sha256"],
                    "bytes": source["file_bytes"],
                }
                for source in sorted(
                    sources, key=lambda item: item["source_id"]
                )
            ],
            "adjudication": (
                {
                    "sha256": adjudication_file_sha256,
                    "bytes": adjudication_file_bytes,
                }
                if adjudication is not None
                else None
            ),
        },
        "paper": case["paper"],
        "page_text": {
            "parser": pages["parser"],
            "source_sha256": pages["source_sha256"],
            "source_bytes": pages["source_bytes"],
        },
        "authors": case["authors"],
        "units": case["units"],
        "groups": case["groups"],
        "sources": [
            {
                "source_id": source["source_id"],
                "kind": source["kind"],
                "provenance": source["provenance"],
                "observed_on": source["observed_on"],
                "fragment_count": len(source["fragments"]),
                "file_sha256": source["file_sha256"],
                "file_bytes": source["file_bytes"],
            }
            for source in sorted(
                selected.values(), key=lambda item: item["source_id"]
            )
        ],
        "source_origins": _source_origins(list(selected.values())),
        "claims": claim_records,
        "contexts": contexts,
        "evidence": evidence_records,
        "adjudication": adjudication_report,
        "coverage": coverage,
        "summary": {
            "claims": len(claim_records),
            **counts,
            "evidence": len(evidence_records),
            "evidence_unlocatable": sum(
                1
                for record in evidence_records
                if record["location_status"] == "unlocatable"
            ),
        },
        "scope": dict(_SCOPE),
    }
    return report, json_bytes(report)


def result_document(
    report: dict[str, Any], report_bytes: bytes
) -> dict[str, Any]:
    """Build the concise stdout receipt for a matched verification."""

    return {
        "schema": RESULT_SCHEMA,
        "command": "verify",
        "status": "matched",
        "case_id": report["case_id"],
        "case_sha256": report["case_sha256"],
        "report_status": report["status"],
        "report_sha256": _sha256_bytes(report_bytes),
    }
