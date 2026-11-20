"""Render validated audit summaries as JSON or Markdown.

Rendering consumes only the summary object. Titles, work identifiers, unknown
field names and values, paths, and exception text never enter this layer.
"""

from __future__ import annotations

import json
from typing import Any

_STATUS_LABELS = {
    "complete": "完成核对",
    "partial": "部分核对",
    "error": "核对错误",
}


def render_json(summary: dict[str, Any]) -> bytes:
    """Return the machine-readable summary as UTF-8 bytes without a BOM."""

    text = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    return text.encode("utf-8")


def _display_count(value: int | None) -> str:
    return "不可用" if value is None else str(value)


def render_markdown(summary: dict[str, Any]) -> bytes:
    """Return the readable report as UTF-8 bytes without a BOM."""

    status = summary["status"]
    label = _STATUS_LABELS.get(status, status)
    counts = summary["counts"]
    if counts is None:
        total = checked = skipped = None
    else:
        total = counts["total"]
        checked = counts["checked"]
        skipped = counts["skipped"]
    manifest_id = summary["manifest_id"]
    if manifest_id is None:
        manifest_display = "不可用"
    else:
        # Escape underscores so identifiers such as sample-_literal_ render
        # literally instead of forming Markdown emphasis.
        manifest_display = manifest_id.replace("_", r"\_")

    lines = [
        "# 合成文献核对报告",
        "",
        f"- 摘要版本 {summary['schema_version']}",
        f"- 清单 {manifest_display}",
        f"- 状态 {status}（{label}）",
        (
            f"- 记录 {_display_count(total)} 条，"
            f"已核对 {_display_count(checked)} 条，"
            f"跳过 {_display_count(skipped)} 条"
        ),
    ]

    findings = summary["findings"]
    if findings:
        lines.append("")
        lines.append("| 代码 | 记录索引（零基） | 字段 |")
        lines.append("| --- | --- | --- |")
        for finding in findings:
            indices = finding["record_indices"]
            if indices:
                index_display = ", ".join(str(index) for index in indices)
            else:
                index_display = "清单级"
            lines.append(
                f"| {finding['code']} | {index_display} | "
                f"{finding['field']} |"
            )
    else:
        lines.append("")
        lines.append("未发现核对项（0 项）。")

    return ("\n".join(lines) + "\n").encode("utf-8")
