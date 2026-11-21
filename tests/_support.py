"""Shared deterministic fixtures and subprocess helpers for the root tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
USE_SOURCE_TREE = os.environ.get("RLA_TEST_USE_SRC") == "1"

if USE_SOURCE_TREE:
    sys.path.insert(0, str(SRC))

SAMPLE_MANIFEST = {
    "kind": "synthetic_manifest",
    "schema_version": 1,
    "manifest_id": "sample-a",
    "records": [
        {
            "title": "合成记录 A",
            "work_id": "work-a",
            "attachments": {"pdf": "missing", "si": "not_expected"},
        },
        {
            "title": None,
            "work_id": "work-a",
            "attachments": {"pdf": "present", "si": "not_expected"},
        },
        {
            "title": "合成记录 C",
            "attachments": {"pdf": "present"},
            "annotation": "合成扩展字段",
        },
        [],
    ],
}

SAMPLE_SUMMARY = {
    "kind": "audit_summary",
    "schema_version": 1,
    "manifest_id": "sample-a",
    "status": "partial",
    "counts": {"total": 4, "checked": 3, "skipped": 1},
    "findings": [
        {
            "code": "attachment_missing",
            "record_indices": [0],
            "field": "attachments.pdf",
        },
        {
            "code": "duplicate_identity",
            "record_indices": [0, 1],
            "field": "work_id",
        },
        {
            "code": "missing_field",
            "record_indices": [1],
            "field": "title",
        },
        {
            "code": "attachment_unknown",
            "record_indices": [2],
            "field": "attachments.si",
        },
        {
            "code": "identity_unknown",
            "record_indices": [2],
            "field": "work_id",
        },
        {
            "code": "unknown_field",
            "record_indices": [2],
            "field": "record",
        },
        {
            "code": "invalid_record",
            "record_indices": [3],
            "field": "record",
        },
    ],
}

SAMPLE_MARKDOWN = """# 合成文献核对报告

- 摘要版本 1
- 清单 sample-a
- 状态 partial（部分核对）
- 记录 4 条，已核对 3 条，跳过 1 条

| 代码 | 记录索引（零基） | 字段 |
| --- | --- | --- |
| attachment_missing | 0 | attachments.pdf |
| duplicate_identity | 0, 1 | work_id |
| missing_field | 1 | title |
| attachment_unknown | 2 | attachments.si |
| identity_unknown | 2 | work_id |
| unknown_field | 2 | record |
| invalid_record | 3 | record |
"""


def manifest_bytes(manifest: object | None = None) -> bytes:
    value = SAMPLE_MANIFEST if manifest is None else manifest
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def compact_manifest_bytes(manifest: object) -> bytes:
    return json.dumps(
        manifest, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


def cli_command(*args: str, module: str = "rla") -> list[str]:
    if USE_SOURCE_TREE:
        code = (
            "import runpy, sys; "
            f"sys.path.insert(0, {str(SRC)!r}); "
            f"sys.argv[0] = {module!r}; "
            f"runpy.run_module({module!r}, run_name='__main__')"
        )
        return [sys.executable, "-I", "-B", "-c", code, *args]
    return [sys.executable, "-I", "-B", "-m", module, *args]


def run_cli(
    *args: str, module: str = "rla"
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        cli_command(*args, module=module),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
