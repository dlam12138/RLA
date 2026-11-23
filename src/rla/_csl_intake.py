"""Offline CSL JSON intake.

The intake reads one explicitly selected CSL JSON array from a trusted local
directory and writes a Markdown provenance report as a new direct child file.
It never resolves links, follows attachment paths, reads a profile or Vault,
or contacts an external service. Only the observed export fields are
projected; every other input value stays in the input bytes.

The same runner backs the public ``python -m rla csl-report`` command and the
private synthetic ``python -m rla._csl_intake`` prototype. Run it in a
one-shot process because the shared file layer pins the root as the process
working directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from typing import Any

from . import _audit, _files
from ._cli import _FixedArgumentParser, _output_error, _write_stderr

REPORT_VERSION = "rla-csl-intake-v2"
MAX_RECORDS = 1_000
END_LINE = f"<!-- {REPORT_VERSION}:end -->"

_ASCII_WHITESPACE = " \t\r\n"
_ASCII_LOWER = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)
_ESCAPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_AUTHOR_KEYS = ("literal", "family", "given")
_RECORD_FIELDS = (
    ("id", "导出 id"),
    ("citation-key", "citation-key"),
    ("title", "title"),
    ("type", "type"),
    ("DOI", "DOI"),
    ("URL", "URL"),
    ("author", "author"),
    ("issued.date-parts", "issued.date-parts"),
)
_GROUP_FIELDS = (
    ("DOI", "同 DOI 文本"),
    ("citation-key", "同显式引用键"),
    ("id", "同导出 id"),
    ("title", "同标题（弱线索）"),
)

_VALUE = "value"
_MISSING = "missing"
_REVIEW = "review"

_NOT_PROVIDED_TEXT = "未提供"
_NEEDS_REVIEW_TEXT = "需复核"
_UNKNOWN_TEXT = "未知（未核查）"
_UNCHECKED_LABELS = (
    "实时条目身份",
    "对象版本",
    "附件关联",
    "附件字节可用性",
)


class _InvalidExport(Exception):
    """The decoded root or an array element is outside the prototype contract."""


class _TooManyRecords(Exception):
    """The decoded array exceeds the prototype record limit."""


def _add_arguments(parser: argparse.ArgumentParser, root_help: str) -> None:
    parser.add_argument(
        "--root",
        required=True,
        help=root_help,
    )
    parser.add_argument(
        "--input",
        required=True,
        help="direct child CSL JSON file name",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="new direct child Markdown report file name",
    )


def _build_parser(*, public: bool = False) -> _FixedArgumentParser:
    if public:
        prog = "python -m rla csl-report"
        description = (
            "Read one explicitly selected CSL JSON array from a trusted "
            "local directory and write a Markdown intake report as a new "
            "direct child file."
        )
        root_help = (
            "trusted local directory outside the Vault (absolute drive path)"
        )
    else:
        prog = "python -m rla._csl_intake"
        description = (
            "Read one synthetic CSL JSON array from a trusted local directory "
            "and write a Markdown intake report as a new direct child file."
        )
        root_help = "trusted local synthetic directory (absolute drive path)"
    parser = _FixedArgumentParser(
        prog=prog,
        description=description,
        allow_abbrev=False,
        color=False,
    )
    _add_arguments(parser, root_help)
    return parser


def parse_export(data: bytes) -> list[dict[str, Any]]:
    """Strictly decode and validate one CSL JSON array."""

    value = _audit.decode_json(data)
    if not isinstance(value, list):
        raise _InvalidExport
    if len(value) > MAX_RECORDS:
        raise _TooManyRecords
    if any(not isinstance(record, dict) for record in value):
        raise _InvalidExport
    return value


def _quote(text: str) -> str:
    """Return a single-line JSON string literal with visible control escapes."""

    literal = json.dumps(text, ensure_ascii=False)
    parts = []
    for character in literal:
        if unicodedata.category(character) in _ESCAPED_CATEGORIES:
            parts.append(json.dumps(character, ensure_ascii=True)[1:-1])
        else:
            parts.append(character)
    return "".join(parts)


def _scalar_literal(value: str | int) -> str:
    if isinstance(value, str):
        return _quote(value)
    return str(value)


def _date_parts_literal(parts: list[int | str]) -> str:
    return "[" + ", ".join(_scalar_literal(part) for part in parts) + "]"


def _author_literal(entries: list[dict[str, str]]) -> str:
    rendered = []
    for entry in entries:
        fields = ", ".join(
            f"{_quote(key)}: {_quote(entry[key])}"
            for key in _AUTHOR_KEYS
            if key in entry
        )
        rendered.append("{" + fields + "}")
    return "[" + ", ".join(rendered) + "]"


def _text_observation(
    record: dict[str, Any], key: str
) -> tuple[str, str | None]:
    if key not in record or record[key] is None:
        return _MISSING, None
    value = record[key]
    if isinstance(value, str):
        if value.strip(_ASCII_WHITESPACE) == "":
            return _MISSING, None
        return _VALUE, value
    return _REVIEW, None


def _id_observation(record: dict[str, Any]) -> tuple[str, str | int | None]:
    if "id" not in record or record["id"] is None:
        return _MISSING, None
    value = record["id"]
    if isinstance(value, str):
        if value.strip(_ASCII_WHITESPACE) == "":
            return _MISSING, None
        return _VALUE, value
    if type(value) is int:
        return _VALUE, value
    return _REVIEW, None


def _author_observation(
    record: dict[str, Any],
) -> tuple[str, list[dict[str, str]] | None]:
    if "author" not in record or record["author"] is None:
        return _MISSING, None
    authors = record["author"]
    if not isinstance(authors, list):
        return _REVIEW, None
    if not authors:
        return _MISSING, None

    projected: list[dict[str, str]] = []
    for item in authors:
        if not isinstance(item, dict):
            return _REVIEW, None
        entry: dict[str, str] = {}
        for key in _AUTHOR_KEYS:
            if key not in item:
                continue
            part = item[key]
            if not isinstance(part, str):
                return _REVIEW, None
            if part.strip(_ASCII_WHITESPACE) == "":
                continue
            entry[key] = part
        if not entry:
            return _REVIEW, None
        projected.append(entry)
    return _VALUE, projected


def _year_supported(value: Any) -> bool:
    """Accept an integer year or the converter's non-empty ASCII digit string."""

    if type(value) is int:
        return True
    return (
        isinstance(value, str)
        and value != ""
        and all("0" <= character <= "9" for character in value)
    )


def _issued_observation(
    record: dict[str, Any],
) -> tuple[str, list[int | str] | None]:
    if "issued" not in record or record["issued"] is None:
        return _MISSING, None
    issued = record["issued"]
    if not isinstance(issued, dict):
        return _REVIEW, None
    if "date-parts" in issued:
        parts = issued["date-parts"]
        if parts is None:
            return _MISSING, None
        if not isinstance(parts, list) or len(parts) != 1:
            return _REVIEW, None
        row = parts[0]
        if not isinstance(row, list) or not 1 <= len(row) <= 3:
            return _REVIEW, None
        if not _year_supported(row[0]):
            return _REVIEW, None
        if any(type(part) is not int for part in row[1:]):
            return _REVIEW, None
        return _VALUE, list(row)
    if not issued:
        return _MISSING, None
    return _REVIEW, None


def _observe(record: dict[str, Any]) -> dict[str, tuple[str, Any]]:
    return {
        "id": _id_observation(record),
        "citation-key": _text_observation(record, "citation-key"),
        "title": _text_observation(record, "title"),
        "type": _text_observation(record, "type"),
        "DOI": _text_observation(record, "DOI"),
        "URL": _text_observation(record, "URL"),
        "author": _author_observation(record),
        "issued.date-parts": _issued_observation(record),
    }


def _display(state: str, value: Any, key: str) -> str:
    if state == _MISSING:
        return _NOT_PROVIDED_TEXT
    if state == _REVIEW:
        return _NEEDS_REVIEW_TEXT
    if key == "id":
        return _scalar_literal(value)
    if key == "author":
        return _author_literal(value)
    if key == "issued.date-parts":
        return _date_parts_literal(value)
    return _quote(value)


def _normalize_doi(value: str) -> str:
    return value.strip(_ASCII_WHITESPACE).translate(_ASCII_LOWER)


def _group_lines(observations: list[dict[str, tuple[str, Any]]]) -> list[str]:
    groups: list[tuple[int, int, str, str, list[int]]] = []
    for rank, (key, label) in enumerate(_GROUP_FIELDS):
        buckets: dict[Any, list[int]] = {}
        for index, observation in enumerate(observations):
            state, value = observation[key]
            if state != _VALUE:
                continue
            group_value = _normalize_doi(value) if key == "DOI" else value
            buckets.setdefault(group_value, []).append(index)
        for group_value, indices in buckets.items():
            if len(indices) < 2:
                continue
            literal = (
                _scalar_literal(group_value)
                if key == "id"
                else _quote(group_value)
            )
            groups.append((rank, indices[0], label, literal, indices))

    groups.sort(key=lambda group: (group[0], group[1]))
    lines = [
        f"    {label} {literal}：索引 "
        + ", ".join(str(index) for index in indices)
        for _rank, _first, label, literal, indices in groups
    ]
    if not lines:
        lines.append("    未发现重复线索。")
    return lines


def record_lines(
    index: int, digest: str, observation: dict[str, tuple[str, Any]]
) -> list[str]:
    """Render one record block shared by the CSL report and review sheet."""

    lines = [
        f"### 记录 {index}",
        "",
        f"    sha256={digest} index={index}",
    ]
    for key, label in _RECORD_FIELDS:
        state, value = observation[key]
        lines.append(f"    {label} = {_display(state, value, key)}")
    lines.extend(
        f"    {label} = {_UNKNOWN_TEXT}" for label in _UNCHECKED_LABELS
    )
    return lines


def render_report(data: bytes, records: list[dict[str, Any]]) -> bytes:
    """Render one deterministic Markdown report from the original bytes."""

    digest = hashlib.sha256(data).hexdigest()
    observations = [_observe(record) for record in records]

    lines = [
        "# RLA 离线 CSL JSON 核对报告",
        "",
        f"- 报告版本 {REPORT_VERSION}",
        f"- 输入字节 sha256 {digest}",
        f"- 记录数 {len(records)}",
        "",
        "## 重复线索",
        "",
    ]
    lines.extend(_group_lines(observations))
    lines.extend(["", "## 记录", ""])

    for index, observation in enumerate(observations):
        lines.extend(record_lines(index, digest, observation))
        lines.append("")

    lines.append(END_LINE)
    return ("\n".join(lines) + "\n").encode("utf-8")


def run(root: str, input_name: str, output_name: str) -> int:
    """Validate the paths, render the report, and create the output file."""

    try:
        _files.secure_chdir(root)
        _files.validate_child_name(input_name)
        _files.validate_child_name(output_name)
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2

    if _files.same_child_name(input_name, output_name):
        return _output_error(created=False)

    try:
        data = _files.read_input(input_name)
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2
    except _files.InputUnreadable:
        _write_stderr("input_unreadable\n")
        return 3

    try:
        records = parse_export(data)
    except _audit._InvalidJson:
        _write_stderr("invalid_json\n")
        return 3
    except _InvalidExport:
        _write_stderr("invalid_export\n")
        return 3
    except _TooManyRecords:
        _write_stderr("too_many_records\n")
        return 3

    payload = render_report(data, records)

    try:
        _files.write_output(output_name, payload)
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2
    except _files.OutputFailure as failure:
        return _output_error(failure.created)
    return 0


def main(argv: list[str] | None = None, *, public: bool = False) -> int:
    parser = _build_parser(public=public)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    return run(args.root, args.input, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
