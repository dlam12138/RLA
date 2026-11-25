"""Deterministic JSON rendering shared by the P3 and P4 offline contracts.

Both paper-text and research-review documents use one canonical byte form for
their frozen bindings, and one indented UTF-8 document form for rendered
plans, artifacts, reports, and receipts. Keeping the two renderers here keeps
the digests and the on-disk bytes identical across both commands.
"""

from __future__ import annotations

import json
from typing import Any


def canonical_bytes(value: Any) -> bytes:
    """Return the canonical bytes used for plan, report, and case digests."""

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
