"""Deterministic, standard-library geometry rules for P3 PDF text pages.

This module has no file, PDF, process, or third-party-library access.  The
caller supplies page geometry and text blocks in a top-left-origin coordinate
system.  Coordinates are validated before being quantized to integer basis
points, and all layout thresholds are evaluated on that integer grid.
"""

from __future__ import annotations

import math
from typing import Any

RULE_VERSION = "rla-p3-auto-layout-v1"
SCHEMA = RULE_VERSION
_BP = 10_000
_MAX_EXTENT = 10_000_000
_MAX_BLOCKS = 2_000
_MAX_LINES = 2_000
_MAX_TEXT_UNITS = 2_000_000
_MAX_COMPARISONS = 20_000_000


class _LayoutFailure(Exception):
    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _Budget:
    def __init__(self) -> None:
        self.steps = 0

    def spend(self, amount: int = 1) -> None:
        self.steps += amount
        if self.steps > _MAX_COMPARISONS:
            raise _LayoutFailure("unsupported_layout", "geometry_budget")


def _number(value: Any) -> tuple[int, int]:
    if type(value) is int:
        return value, 1
    if type(value) is not float or not math.isfinite(value):
        raise _LayoutFailure("unsupported_layout", "invalid_geometry")
    return value.as_integer_ratio()


def _lower_bp(value: Any, extent: Any) -> int:
    value_num, value_den = _number(value)
    extent_num, extent_den = _number(extent)
    return (value_num * extent_den * _BP) // (value_den * extent_num)


def _upper_bp(value: Any, extent: Any) -> int:
    value_num, value_den = _number(value)
    extent_num, extent_den = _number(extent)
    numerator = value_num * extent_den * _BP
    denominator = value_den * extent_num
    return (numerator + denominator - 1) // denominator


def _overlap_y(first: dict[str, Any], second: dict[str, Any]) -> int:
    return min(first["y1"], second["y1"]) - max(first["y0"], second["y0"])


def _y_related(first: dict[str, Any], second: dict[str, Any]) -> bool:
    overlap = _overlap_y(first, second)
    return overlap > 0 and 2 * overlap >= min(
        first["y1"] - first["y0"], second["y1"] - second["y0"]
    )


def _area_overlap(first: dict[str, Any], second: dict[str, Any]) -> tuple[int, int]:
    width = min(first["x1"], second["x1"]) - max(first["x0"], second["x0"])
    height = _overlap_y(first, second)
    if width <= 0 or height <= 0:
        return 0, 0
    return width * height, min(
        (first["x1"] - first["x0"]) * (first["y1"] - first["y0"]),
        (second["x1"] - second["x0"]) * (second["y1"] - second["y0"]),
    )


def _empty_result(page: Any, *, status: str, reason: str, metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "page": page if type(page) is int else None,
        "layout_status": status,
        "kind": None,
        "reason": reason,
        "gutter_bp": None,
        "regions": [],
        "metrics": metrics
        or {
            "box_count": 0,
            "left_support": 0,
            "right_support": 0,
            "paired_rows": 0,
            "overlap_pairs": 0,
            "candidate_gutters": 0,
        },
    }


def _normalize(value: Any) -> tuple[int, int, int, list[dict[str, Any]], int]:
    if type(value) is not dict or set(value) != {"page", "width", "height", "blocks"}:
        raise _LayoutFailure("unsupported_layout", "invalid_geometry")
    page = value["page"]
    if type(page) is not int or page < 1:
        raise _LayoutFailure("unsupported_layout", "invalid_geometry")
    width, height = value["width"], value["height"]
    wn, wd = _number(width)
    hn, hd = _number(height)
    if wn <= 0 or hn <= 0 or wn > _MAX_EXTENT * wd or hn > _MAX_EXTENT * hd:
        raise _LayoutFailure("unsupported_layout", "invalid_geometry")
    raw_blocks = value["blocks"]
    if type(raw_blocks) is not list or len(raw_blocks) > _MAX_BLOCKS:
        raise _LayoutFailure("unsupported_layout", "geometry_budget")

    blocks: list[dict[str, Any]] = []
    units = 0
    for raw in raw_blocks:
        if type(raw) is not list or len(raw) != 5:
            raise _LayoutFailure("unsupported_layout", "invalid_geometry")
        x0, y0, x1, y1, text = raw
        try:
            x0n, x0d = _number(x0)
            y0n, y0d = _number(y0)
            x1n, x1d = _number(x1)
            y1n, y1d = _number(y1)
        except _LayoutFailure:
            raise
        if (
            x0n < 0
            or y0n < 0
            or x0n * x1d >= x1n * x0d
            or y0n * y1d >= y1n * y0d
            or x1n * wd > wn * x1d
            or y1n * hd > hn * y1d
        ):
            raise _LayoutFailure("unsupported_layout", "invalid_geometry")
        if type(text) is not str:
            raise _LayoutFailure("unsupported_layout", "invalid_text")
        try:
            text.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            raise _LayoutFailure("unsupported_layout", "invalid_text") from None
        if "\x00" in text:
            raise _LayoutFailure("unsupported_layout", "invalid_text")
        units += len(text)
        if units > _MAX_TEXT_UNITS:
            raise _LayoutFailure("unsupported_layout", "geometry_budget")
        q = {
            "x0": _lower_bp(x0, width),
            "y0": _lower_bp(y0, height),
            "x1": _upper_bp(x1, width),
            "y1": _upper_bp(y1, height),
            "text": text,
        }
        if q["x0"] >= q["x1"] or q["y0"] >= q["y1"]:
            raise _LayoutFailure("unsupported_layout", "invalid_geometry")
        if text.strip():
            blocks.append(q)
    return page, wn // wd if wn % wd == 0 else width, hn // hd if hn % hd == 0 else height, blocks, units


def _line_groups(blocks: list[dict[str, Any]], budget: _Budget) -> list[dict[str, Any]]:
    ordered = sorted(
        blocks,
        key=lambda b: (b["y1"], b["y0"], b["x0"], b["x1"], b["text"]),
    )
    lines: list[dict[str, Any]] = []
    for block in ordered:
        matching: list[dict[str, Any]] = []
        for line in lines:
            candidate = [*line["blocks"], block]
            has_center = False
            for center in candidate:
                center_ok = True
                for member in candidate:
                    budget.spend()
                    if not _y_related(center, member):
                        center_ok = False
                        break
                if center_ok:
                    has_center = True
                    break
            if has_center:
                matching.append(line)
        if len(matching) > 1:
            merged: list[dict[str, Any]] = []
            seen: set[int] = set()
            for line in matching:
                for member in line["blocks"]:
                    if id(member) not in seen:
                        merged.append(member)
                        seen.add(id(member))
            merged.append(block)
            has_center = False
            for center in merged:
                center_ok = True
                for member in merged:
                    budget.spend()
                    if not _y_related(center, member):
                        center_ok = False
                        break
                if center_ok:
                    has_center = True
                    break
            if not has_center:
                raise _LayoutFailure("ambiguous", "reading_order")
            target = matching[0]
            target["blocks"] = merged
            merged_ids = {id(line) for line in matching[1:]}
            lines[:] = [line for line in lines if id(line) not in merged_ids]
        elif matching:
            matching[0]["blocks"].append(block)
        else:
            lines.append({"blocks": [block]})
            if len(lines) > _MAX_LINES:
                raise _LayoutFailure("unsupported_layout", "geometry_budget")
    for line in lines:
        row = line["blocks"]
        line["x0"] = min(item["x0"] for item in row)
        line["x1"] = max(item["x1"] for item in row)
        line["y0"] = min(item["y0"] for item in row)
        line["y1"] = max(item["y1"] for item in row)
        row.sort(key=lambda b: (b["x0"], b["x1"], b["y0"], b["y1"], b["text"]))
        for left, right in zip(row, row[1:]):
            budget.spend()
            if (left["x0"], left["x1"], left["y0"], left["y1"]) == (
                right["x0"], right["x1"], right["y0"], right["y1"]
            ):
                raise _LayoutFailure("ambiguous", "reading_order")
    lines.sort(key=lambda line: (line["y0"], line["y1"], line["x0"], line["x1"]))
    for first, second in zip(lines, lines[1:]):
        budget.spend()
        if second["y0"] < first["y1"]:
            raise _LayoutFailure("ambiguous", "reading_order")
    return lines


def _edge_row(
    lines: list[dict[str, Any]], *, top: bool, budget: _Budget
) -> dict[str, Any] | None:
    budget.spend(2 * len(lines))
    candidates = [
        line
        for line in lines
        if (line["y1"] <= 500 if top else line["y0"] >= 9500)
    ]
    crossing = [
        line
        for line in lines
        if (line["y0"] < 500 < line["y1"] if top else line["y0"] < 9500 < line["y1"])
    ]
    if crossing or len(candidates) > 1:
        raise _LayoutFailure("ambiguous", "edge_band")
    if not candidates:
        return None
    return candidates[0]


def _valid_edge_shape(line: dict[str, Any], budget: _Budget) -> bool:
    blocks = line["blocks"]
    groups: list[list[dict[str, Any]]] = []
    for block in blocks:
        budget.spend()
        if not groups or block["x0"] - groups[-1][-1]["x1"] > 100:
            groups.append([block])
        else:
            groups[-1].append(block)
    if len(groups) == 1:
        start = groups[0][0]["x0"]
        end = max(block["x1"] for block in groups[0])
        return end - start <= 3500 and abs(start + end - 10_000) <= 2000
    if len(groups) == 2:
        starts = [group[0]["x0"] for group in groups]
        ends = [max(block["x1"] for block in group) for group in groups]
        ink_width = (ends[0] - starts[0]) + (ends[1] - starts[1])
        return starts[1] - ends[0] >= 2500 and ink_width <= 4000
    return False


def _edge_gap_ok(
    line: dict[str, Any],
    lines: list[dict[str, Any]],
    *,
    top: bool,
    budget: _Budget,
) -> bool:
    others = [item for item in lines if item is not line]
    budget.spend(len(lines))
    if not others:
        return False
    if top:
        nearest = min(item["y0"] for item in others)
        return nearest - line["y1"] >= 120
    nearest = max(item["y1"] for item in others)
    return line["y0"] - nearest >= 120


def _span_candidates(
    lines: list[dict[str, Any]], excluded: set[int], budget: _Budget
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        is_span = False
        for block in line["blocks"]:
            budget.spend()
            if (
                block["x1"] - block["x0"] >= 5500
                and block["x0"] <= 3500
                and block["x1"] >= 6500
            ):
                is_span = True
                break
        if index not in excluded and is_span:
            result.append(line)
    return result


def _gaps(blocks: list[dict[str, Any]], budget: _Budget) -> list[tuple[int, int]]:
    intervals = sorted((block["x0"], block["x1"]) for block in blocks)
    if not intervals:
        return []
    merged: list[list[int]] = []
    for start, end in intervals:
        budget.spend()
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    gaps: list[tuple[int, int]] = []
    for left, right in zip(merged, merged[1:]):
        budget.spend()
        if right[0] - left[1] >= 150:
            gaps.append((left[1], right[0]))
    return gaps


def _support(
    lines: list[dict[str, Any]], start: int, end: int, budget: _Budget
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for line in lines:
        members = [
            block
            for block in line["blocks"]
            if (budget.spend(), block["x0"] >= start and block["x1"] <= end)[1]
        ]
        if not members:
            continue
        x0 = min(block["x0"] for block in members)
        x1 = max(block["x1"] for block in members)
        if x1 - x0 < 1200:
            continue
        result.append(
            {
                "blocks": members,
                "x0": x0,
                "x1": x1,
                "y0": min(block["y0"] for block in members),
                "y1": max(block["y1"] for block in members),
            }
        )
    return result


def _paired(left: list[dict[str, Any]], right: list[dict[str, Any]], budget: _Budget) -> int:
    first = sorted(left, key=lambda line: (line["y1"], line["y0"], line["x0"]))
    second = sorted(right, key=lambda line: (line["y1"], line["y0"], line["x0"]))
    i = j = pairs = 0
    while i < len(first) and j < len(second):
        budget.spend()
        a, b = first[i], second[j]
        overlap = _overlap_y(a, b)
        threshold = min(a["y1"] - a["y0"], b["y1"] - b["y0"])
        if overlap > 0 and 2 * overlap >= threshold:
            pairs += 1
            i += 1
            j += 1
        elif a["y1"] <= b["y1"]:
            i += 1
        else:
            j += 1
    return pairs


def _table_like(lines: list[dict[str, Any]], budget: _Budget) -> bool:
    for required_rows, minimum_cells in ((3, 3), (4, 2)):
        run: list[dict[str, Any]] = []
        for line in lines:
            budget.spend()
            cells = line["blocks"]
            eligible = len(cells) >= 2
            for block in cells:
                budget.spend()
                if block["x1"] - block["x0"] > 1000:
                    eligible = False
                    break
            if not eligible:
                run = []
            if run:
                anchors = run[0]["blocks"]
                aligned = len(cells) == len(anchors)
                if aligned:
                    for current, anchor in zip(cells, anchors):
                        budget.spend()
                        if abs(current["x0"] - anchor["x0"]) > 100:
                            aligned = False
                            break
                if not aligned:
                    run = []
            if not eligible:
                continue
            separated = True
            for left, right in zip(cells, cells[1:]):
                budget.spend()
                if left["x1"] + 150 > right["x0"]:
                    separated = False
                    break
            if not separated:
                run = []
                continue
            run.append(line)
            if len(run) >= required_rows and len(cells) >= minimum_cells:
                return True
    return False


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) // 2


def _region(name: str, x0: int, y0: int, x1: int, y1: int) -> dict[str, Any]:
    return {"name": name, "box_bp": [x0, y0, x1, y1]}


def _success(
    page: int,
    kind: str,
    gutter: int | None,
    regions: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    return {
        "page": page,
        "layout_status": "ok",
        "kind": kind,
        "reason": None,
        "gutter_bp": gutter,
        "regions": regions,
        "metrics": metrics,
    }


def _analyze(value: Any) -> dict[str, Any]:
    page = value.get("page") if type(value) is dict else None
    metrics = {
        "box_count": 0,
        "left_support": 0,
        "right_support": 0,
        "paired_rows": 0,
        "overlap_pairs": 0,
        "candidate_gutters": 0,
    }
    try:
        page, _width, _height, blocks, _units = _normalize(value)
        metrics["box_count"] = len(blocks)
        if not blocks:
            return _empty_result(page, status="empty_text", reason="no_text", metrics=metrics)
        budget = _Budget()
        blocks.sort(key=lambda b: (b["x0"], b["x1"], b["y0"], b["y1"], b["text"]))
        tolerated = 0
        for index, first in enumerate(blocks):
            for second in blocks[index + 1 :]:
                budget.spend()
                if second["x0"] >= first["x1"]:
                    break
                area, smaller = _area_overlap(first, second)
                if area == 0:
                    continue
                metrics["overlap_pairs"] += 1
                x_overlap = min(first["x1"], second["x1"]) - max(first["x0"], second["x0"])
                y_overlap = _overlap_y(first, second)
                shorter = min(first["y1"] - first["y0"], second["y1"] - second["y0"])
                if (
                    x_overlap <= 5
                    and 10 * area <= smaller
                    and 2 * y_overlap >= shorter
                ):
                    tolerated += 1
                    if tolerated > 4:
                        raise _LayoutFailure("ambiguous", "overlap")
                else:
                    raise _LayoutFailure("ambiguous", "overlap")

        lines = _line_groups(blocks, budget)
        header = _edge_row(lines, top=True, budget=budget)
        footer = _edge_row(lines, top=False, budget=budget)
        for edge, top in ((header, True), (footer, False)):
            if edge is not None and (
                not _valid_edge_shape(edge, budget)
                or not _edge_gap_ok(edge, lines, top=top, budget=budget)
            ):
                raise _LayoutFailure("ambiguous", "edge_band")
        body_lines = [line for line in lines if line is not header and line is not footer]
        if not body_lines:
            raise _LayoutFailure("ambiguous", "edge_band")
        top_cut = (header["y1"] + min(line["y0"] for line in body_lines)) // 2 if header else 0
        bottom_cut = (max(line["y1"] for line in body_lines) + footer["y0"]) // 2 if footer else _BP

        span_lines = _span_candidates(lines, set(), budget)
        # Header/footer classifications take precedence over span candidates.
        span_lines = [line for line in span_lines if line is not header and line is not footer]
        non_edge = [line for line in body_lines if line not in span_lines]
        if not non_edge:
            # Wide rows are common in ordinary single-column pages.  Treat a
            # candidate as a span only after a supported two-column body is
            # found; the single-column fallback uses every body row.
            non_edge = list(body_lines)

        if _table_like(non_edge, budget):
            raise _LayoutFailure("unsupported_layout", "table_like")

        body_blocks = [block for line in non_edge for block in line["blocks"]]
        gaps = _gaps(body_blocks, budget)
        metrics["candidate_gutters"] = 0
        for gap in gaps:
            budget.spend()
            if 2000 <= sum(gap) <= 18000:
                metrics["candidate_gutters"] += 1
        double_candidates: list[dict[str, Any]] = []
        supported_outside_double_band = False
        for left_edge, right_edge in gaps:
            budget.spend()
            center = (left_edge + right_edge) // 2
            if not 1000 <= center <= 9000:
                continue
            crossing: list[dict[str, Any]] = []
            for block in body_blocks:
                budget.spend()
                if block["x0"] < right_edge and block["x1"] > left_edge:
                    crossing.append(block)
            if crossing:
                continue
            left_lines = _support(non_edge, 0, left_edge, budget)
            right_lines = _support(non_edge, right_edge, _BP, budget)
            paired = _paired(left_lines, right_lines, budget)
            metrics["left_support"] = max(metrics["left_support"], len(left_lines))
            metrics["right_support"] = max(metrics["right_support"], len(right_lines))
            metrics["paired_rows"] = max(metrics["paired_rows"], paired)
            if len(left_lines) < 4 or len(right_lines) < 4:
                continue
            if 3 * min(len(left_lines), len(right_lines)) < max(len(left_lines), len(right_lines)):
                continue
            left_top, left_bottom = min(x["y0"] for x in left_lines), max(x["y1"] for x in left_lines)
            right_top, right_bottom = min(x["y0"] for x in right_lines), max(x["y1"] for x in right_lines)
            intersection = max(0, min(left_bottom, right_bottom) - max(left_top, right_top))
            shorter = min(left_bottom - left_top, right_bottom - right_top)
            if shorter <= 0 or 2 * intersection < shorter or paired < 3:
                continue
            if not 2500 <= center <= 7500:
                supported_outside_double_band = True
                continue
            double_candidates.append(
                {
                    "left": left_edge,
                    "right": right_edge,
                    "center": center,
                    "left_lines": left_lines,
                    "right_lines": right_lines,
                    "paired": paired,
                }
            )
        if len(double_candidates) > 1:
            raise _LayoutFailure("unsupported_layout", "multiple_columns")
        if supported_outside_double_band:
            raise _LayoutFailure("unsupported_layout", "multiple_columns")

        if double_candidates:
            selected = double_candidates[0]
            body_top = min(line["y0"] for line in non_edge)
            body_bottom = max(line["y1"] for line in non_edge)
            top_spans = [line for line in span_lines if line["y1"] <= body_top]
            bottom_spans = [line for line in span_lines if line["y0"] >= body_bottom]
            interior = [line for line in span_lines if line not in top_spans and line not in bottom_spans]
            if interior:
                raise _LayoutFailure("ambiguous", "interior_span")
            if len(top_spans) + len(bottom_spans) != len(span_lines):
                raise _LayoutFailure("ambiguous", "interior_span")
            span_top = min(top_spans, key=lambda line: (line["y0"], line["x0"])) if top_spans else None
            span_bottom = max(bottom_spans, key=lambda line: (line["y1"], line["x0"])) if bottom_spans else None
            if span_top is not None and body_top - span_top["y1"] < 60:
                raise _LayoutFailure("ambiguous", "interior_span")
            if span_bottom is not None and span_bottom["y0"] - body_bottom < 60:
                raise _LayoutFailure("ambiguous", "interior_span")
            # Wide spans are admitted only when their adjacent column row is paired.
            if span_top is not None and selected["paired"] < 3:
                raise _LayoutFailure("ambiguous", "interior_span")
            if span_bottom is not None and selected["paired"] < 3:
                raise _LayoutFailure("ambiguous", "interior_span")

            left_first = min(selected["left_lines"], key=lambda line: (line["y0"], line["x0"]))
            right_first = min(selected["right_lines"], key=lambda line: (line["y0"], line["x0"]))
            left_last = max(selected["left_lines"], key=lambda line: (line["y1"], line["x1"]))
            right_last = max(selected["right_lines"], key=lambda line: (line["y1"], line["x1"]))
            body_start = top_cut
            body_end = bottom_cut
            if span_top is not None:
                if not _y_related(left_first, right_first):
                    raise _LayoutFailure("ambiguous", "interior_span")
                split = (span_top["y1"] + min(left_first["y0"], right_first["y0"])) // 2
                body_start = split
            regions: list[dict[str, Any]] = []
            if header:
                regions.append(_region("header", 0, 0, _BP, top_cut))
            if span_top:
                regions.append(_region("span_top", 0, top_cut, _BP, split))
            if span_bottom is not None:
                if not _y_related(left_last, right_last):
                    raise _LayoutFailure("ambiguous", "interior_span")
                bottom_split = (
                    max(left_last["y1"], right_last["y1"])
                    + span_bottom["y0"]
                ) // 2
                body_end = bottom_split
            regions.append(_region("left", 0, body_start, selected["center"], body_end))
            regions.append(_region("right", selected["center"], body_start, _BP, body_end))
            if span_bottom:
                regions[-2]["box_bp"][3] = bottom_split
                regions[-1]["box_bp"][3] = bottom_split
                regions.append(_region("span_bottom", 0, bottom_split, _BP, bottom_cut))
            if footer:
                regions.append(_region("footer", 0, bottom_cut, _BP, _BP))
            return _success(
                page,
                "double",
                [selected["left"], selected["right"]],
                regions,
                metrics,
            )

        if len(non_edge) < 3:
            raise _LayoutFailure("unsupported_layout", "multiple_columns" if gaps else "weak_gutter")
        wide = []
        for line in non_edge:
            budget.spend()
            if line["x1"] - line["x0"] >= 5500:
                wide.append(line)
        if 5 * len(wide) < 3 * len(non_edge):
            raise _LayoutFailure("ambiguous", "weak_gutter")
        median_left = _median([line["x0"] for line in wide])
        for line in non_edge:
            budget.spend()
            if abs(line["x0"] - median_left) > 1000:
                raise _LayoutFailure("ambiguous", "weak_gutter")
            for left, right in zip(line["blocks"], line["blocks"][1:]):
                budget.spend()
                if right["x0"] - left["x1"] >= 150:
                    raise _LayoutFailure("ambiguous", "weak_gutter")
        regions = []
        if header:
            regions.append(_region("header", 0, 0, _BP, top_cut))
        regions.append(_region("body", 0, top_cut, _BP, bottom_cut))
        if footer:
            regions.append(_region("footer", 0, bottom_cut, _BP, _BP))
        return _success(page, "single", None, regions, metrics)
    except _LayoutFailure as failure:
        return _empty_result(page, status=failure.status, reason=failure.reason, metrics=metrics)


def analyze_page(value: Any) -> dict[str, Any]:
    """Validate and classify one page, returning a deterministic result."""

    return _analyze(value)

