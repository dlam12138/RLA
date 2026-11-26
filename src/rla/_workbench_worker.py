"""Restricted stdio worker for one synthetic paper audit.

The worker is intentionally self-contained and uses only the standard
library.  Its only input is one bounded JSON-RPC frame; it never receives a
workspace path, the expected artifact digest, a result path, or credentials.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from typing import Any

PAPER_AUDIT_KIND = "rla-paper-audit-v1"
MAX_REQUEST_BYTES = 64 * 1024

_HEX32_RE = re.compile(r"[0-9a-f]{32}")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_PAPER_ID_RE = re.compile(r"p[0-9]{2}")
_ROLES = frozenset({"original", "translation", "supplement"})
_STATUSES = frozenset({"available", "missing", "not_expected", "unavailable"})
_MISSING_STATUSES = frozenset({"missing", "unavailable"})
_PAPER_FIELDS = frozenset(
    {
        "id",
        "title",
        "authors",
        "year",
        "doi",
        "citation_key",
        "type",
        "categories",
        "attachments",
        "note",
        "provenance",
        "partial",
    }
)
_BINDING_FIELDS = frozenset(
    {"workspace_id", "task_id", "attempt_id", "input_sha256", "plan_sha256"}
)
_PROVENANCE_FIELDS = frozenset(
    {"export_sha256", "index", "source_match", "observed_index", "record_sha256"}
)


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _reject_constant(_value: str) -> None:
    raise ValueError("non-finite number")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _depth_ok(value: Any, limit: int = 32) -> bool:
    pending = [(value, 1)]
    while pending:
        current, depth = pending.pop()
        if depth > limit:
            return False
        if isinstance(current, dict):
            pending.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            pending.extend((item, depth + 1) for item in current)
    return True


def _is_integer(value: Any) -> bool:
    return type(value) is int and value >= 0


def _nullable_text(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _validate_paper(paper: Any) -> bool:
    if not isinstance(paper, dict) or set(paper) != _PAPER_FIELDS:
        return False
    paper_id = paper.get("id")
    if not isinstance(paper_id, str) or _PAPER_ID_RE.fullmatch(paper_id) is None:
        return False
    if any(
        not _nullable_text(paper.get(name))
        for name in ("title", "authors", "year", "doi", "citation_key", "type")
    ):
        return False
    categories = paper.get("categories")
    if not isinstance(categories, list) or any(
        not isinstance(item, str) for item in categories
    ):
        return False
    if type(paper.get("partial")) is not bool:
        return False

    attachments = paper.get("attachments")
    if not isinstance(attachments, list):
        return False
    for item in attachments:
        if not isinstance(item, dict) or set(item) != {
            "role", "path", "status", "sha256", "bytes"
        }:
            return False
        role = item.get("role")
        status = item.get("status")
        path = item.get("path")
        digest = item.get("sha256")
        size = item.get("bytes")
        if (
            not isinstance(role, str)
            or role not in _ROLES
            or not isinstance(status, str)
            or status not in _STATUSES
        ):
            return False
        expected_path = f"Assets/{paper_id}-{role}.pdf"
        if path is not None and path != expected_path:
            return False
        if path is None and status != "not_expected":
            return False
        if digest is not None and (
            not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None
        ):
            return False
        if size is not None and not _is_integer(size):
            return False

    note = paper.get("note")
    if note is not None:
        if not isinstance(note, dict) or set(note) != {"path", "status", "sha256"}:
            return False
        if note.get("path") != f"Handwritten/{paper_id}.md":
            return False
        status = note.get("status")
        if (
            not isinstance(status, str)
            or status not in _STATUSES - {"not_expected"}
        ):
            return False
        digest = note.get("sha256")
        if digest is not None and (
            not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None
        ):
            return False

    provenance = paper.get("provenance")
    if not isinstance(provenance, dict) or set(provenance) != _PROVENANCE_FIELDS:
        return False
    for name in ("export_sha256", "record_sha256"):
        value = provenance.get(name)
        if value is not None and (
            not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None
        ):
            return False
    for name in ("index", "observed_index"):
        value = provenance.get(name)
        if value is not None and not _is_integer(value):
            return False
    source_match = provenance.get("source_match")
    if source_match is not None and type(source_match) is not bool:
        return False
    return True


def build_paper_audit_artifact(
    snapshot: dict, paper_id: str, workspace_id: str
) -> dict:
    """Build the same deterministic paper audit as the original state API."""

    paper = next(
        (
            item
            for item in snapshot.get("papers", [])
            if isinstance(item, dict) and item.get("id") == paper_id
        ),
        None,
    )
    if paper is None:
        raise ValueError("unknown paper")

    attachments = []
    missing_roles = set()
    raw_attachments = paper.get("attachments")
    if not isinstance(raw_attachments, list):
        raise ValueError("invalid attachments")
    for attachment in raw_attachments:
        if not isinstance(attachment, dict):
            raise ValueError("invalid attachment")
        role = attachment.get("role")
        if not isinstance(role, str):
            raise ValueError("invalid attachment role")
        status = attachment.get("status")
        if status not in _STATUSES:
            raise ValueError("invalid attachment status")
        attachments.append(
            {
                "role": role,
                "path": attachment.get("path"),
                "status": status,
                "sha256": attachment.get("sha256"),
                "bytes": attachment.get("bytes"),
            }
        )
        if status in _MISSING_STATUSES:
            missing_roles.add(role)

    note = paper.get("note")
    if note is not None:
        if not isinstance(note, dict):
            raise ValueError("invalid note")
        note = {
            "path": note.get("path"),
            "status": note.get("status"),
            "sha256": note.get("sha256"),
        }

    categories = paper.get("categories")
    if not isinstance(categories, list):
        raise ValueError("invalid categories")
    provenance = paper.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("invalid provenance")

    return {
        "kind": PAPER_AUDIT_KIND,
        "workspace_id": workspace_id,
        "snapshot_version": snapshot["version"],
        "paper_id": paper["id"],
        "title": paper.get("title"),
        "authors": paper.get("authors"),
        "year": paper.get("year"),
        "doi": paper.get("doi"),
        "citation_key": paper.get("citation_key"),
        "type": paper.get("type"),
        "categories": list(categories),
        "attachments": attachments,
        "missing_attachments": sorted(missing_roles),
        "note": note,
        "provenance": provenance,
        "partial": bool(paper.get("partial")),
    }


def _valid_request(value: Any) -> tuple[dict, dict] | None:
    if not isinstance(value, dict) or set(value) != {
        "jsonrpc", "id", "method", "params"
    }:
        return None
    params = value.get("params")
    if not isinstance(params, dict) or set(params) != (
        _BINDING_FIELDS | {"snapshot_version", "paper"}
    ):
        return None
    if value.get("jsonrpc") != "2.0" or value.get("method") != "rla.paperAudit.v1":
        return None
    if not isinstance(value.get("id"), str) or value["id"] != params.get("attempt_id"):
        return None
    if any(
        not isinstance(params.get(name), str)
        or _HEX32_RE.fullmatch(params[name]) is None
        for name in ("workspace_id", "task_id", "attempt_id")
    ):
        return None
    if any(
        not isinstance(params.get(name), str)
        or _SHA256_RE.fullmatch(params[name]) is None
        for name in ("input_sha256", "plan_sha256", "snapshot_version")
    ):
        return None
    paper = params.get("paper")
    if not _validate_paper(paper):
        return None
    return params, paper


def _error_frame(request_id: Any) -> bytes:
    return canonical_json_bytes(
        {
            "jsonrpc": "2.0",
            "id": request_id if isinstance(request_id, str) else None,
            "error": {"code": -32602, "message": "invalid_params"},
        }
    ) + b"\n"


def main() -> int:
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES or not raw.endswith(b"\n"):
            return 1
        frame = raw[:-1]
        text = frame.decode("utf-8")
        value = json.loads(
            text,
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
        )
        if not _depth_ok(value) or canonical_json_bytes(value) != frame:
            return 1
        valid = _valid_request(value)
        if valid is None:
            response = _error_frame(value.get("id") if isinstance(value, dict) else None)
        else:
            params, paper = valid
            artifact = build_paper_audit_artifact(
                {"version": params["snapshot_version"], "papers": [paper]},
                paper["id"],
                params["workspace_id"],
            )
            result = {
                name: params[name]
                for name in (
                    "workspace_id", "task_id", "attempt_id", "input_sha256", "plan_sha256"
                )
            }
            result["artifact_sha256"] = hashlib.sha256(
                canonical_json_bytes(artifact)
            ).hexdigest()
            response = canonical_json_bytes(
                {"jsonrpc": "2.0", "id": params["attempt_id"], "result": result}
            ) + b"\n"
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
        return 0
    except (BrokenPipeError, OSError, UnicodeError, ValueError, TypeError, RecursionError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
