"""Synthetic-only P3 automatic layout geometry and byte-contract tests."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rla import _paper_layout as layout  # noqa: E402

SCRIPT = ROOT / "scripts" / "verify_p3_pdf_ocr.py"
SCRIPT_MODULE_NAME = "rla_p3_auto_layout_bridge_regression_script"
_script_spec = importlib.util.spec_from_file_location(SCRIPT_MODULE_NAME, SCRIPT)
if _script_spec is None or _script_spec.loader is None:
    raise RuntimeError("cannot load P3 verification script")
P3 = importlib.util.module_from_spec(_script_spec)
sys.modules[SCRIPT_MODULE_NAME] = P3
_script_spec.loader.exec_module(P3)


PDF_BYTES = b"%PDF-1.7\nsynthetic paper bytes\n"
PARSER = {"name": "synthetic-offline", "version": "1.0"}


def _page(number: int, blocks: list[list[object]]) -> dict[str, object]:
    return {"page": number, "width": 1000, "height": 1000, "blocks": blocks}


def _single() -> dict[str, object]:
    return _page(
        1,
        [[100, y, 900, y + 20, text] for y, text in (
            (200, "S1"), (300, "S2β"), (400, "S3😀")
        )],
    )


def _span_double() -> dict[str, object]:
    return _page(
        1,
        [[100, 100, 900, 120, "T"], [100, 700, 900, 720, "B"]]
        + [[80, y, 450, y + 20, f"L{i}"] for i, y in enumerate((300, 360, 420, 480), 1)]
        + [[550, y, 920, y + 20, f"R{i}"] for i, y in enumerate((300, 360, 420, 480), 1)],
    )


def _headers_double(number: int, left_end: int) -> dict[str, object]:
    right_start = left_end + 80
    return _page(
        number,
        [[420, 20, 580, 40, f"H{number}"], [490, 960, 510, 980, str(number)]]
        + [
            [80, y, left_end, y + 20, f"L{number}{i}"]
            for i, y in enumerate((200, 300, 400, 500), 1)
        ]
        + [
            [right_start, y, 920, y + 20, f"R{number}{i}"]
            for i, y in enumerate((200, 300, 400, 500), 1)
        ],
    )


def _multiple_columns() -> dict[str, object]:
    return _page(
        1,
        [
            [x, y, x + 210, y + 20, f"{column}{row}"]
            for row, y in enumerate((200, 300, 400, 500), 1)
            for column, x in enumerate((80, 395, 710), 1)
        ],
    )


def _overlap() -> dict[str, object]:
    return _page(2, [[100, 200, 600, 230, "a"], [500, 205, 900, 235, "b"]])


def _table() -> dict[str, object]:
    return _page(
        3,
        [
            [x, y, x + 60, y + 20, f"c{row}{column}"]
            for row, y in enumerate((200, 300, 400, 500), 1)
            for column, x in enumerate((100, 440, 780), 1)
        ],
    )


def _result(value: dict[str, object]) -> dict[str, object]:
    return layout.analyze_page(value)


def _worker_page(value: dict[str, Any]) -> dict[str, Any]:
    """Build a worker record through production geometry and page adapters."""

    decision = layout.analyze_page(value)
    page_no = value["page"]
    width = float(value["width"])
    height = float(value["height"])
    page_bbox = (0.0, 0.0, width, height)
    public_decision = P3._auto_public_result(decision)

    if decision["layout_status"] == "ok":
        normalized = layout._normalize(value)[3]
        lines = layout._line_groups(normalized, layout._Budget())
        region_lines = {region["name"]: [] for region in decision["regions"]}
        for line in lines:
            row_text: dict[str, list[str]] = {}
            for block in line["blocks"]:
                owners = [
                    region["name"]
                    for region in decision["regions"]
                    if block["x0"] >= region["box_bp"][0]
                    and block["y0"] >= region["box_bp"][1]
                    and block["x1"] <= region["box_bp"][2]
                    and block["y1"] <= region["box_bp"][3]
                ]
                if len(owners) != 1:
                    raise AssertionError("synthetic block has no unique region")
                row_text.setdefault(owners[0], []).append(block["text"])
            for name, pieces in row_text.items():
                region_lines[name].append("".join(pieces))

        verified_region_texts = []
        for region in decision["regions"]:
            x0, y0, x1, y1 = region["box_bp"]
            rect = (
                width * x0 / 10_000,
                height * y0 / 10_000,
                width * x1 / 10_000,
                height * y1 / 10_000,
            )
            text = "\n".join(region_lines[region["name"]])
            verified_region_texts.append((region["name"], rect, text))

        outcome = P3._auto_layout_page_text_result(
            decision["regions"],
            verified_region_texts,
            page_bbox,
            P3.MAX_PAGE_TEXT_CHARS,
        )
        protocol = P3._page_protocol(
            page_no,
            **outcome,
            auto_layout=public_decision,
            layout_metrics=decision["metrics"],
            evidence_geometry=value,
            page_bbox=list(page_bbox),
        )
    else:
        reason = "no_text_layer" if decision["layout_status"] == "empty_text" else "unsupported"
        protocol = P3._page_protocol(
            page_no,
            status="failed",
            reason=reason,
            detail=decision["reason"],
            auto_layout=public_decision,
            layout_metrics=decision["metrics"],
            evidence_geometry=value,
            page_bbox=list(page_bbox),
        )

    return P3._page_entry(
        protocol,
        page_no,
        0,
        P3.MAX_PAGE_TEXT_CHARS,
        auto_layout=True,
        expected_bbox=page_bbox,
    )


def _production_outputs(pages: list[dict[str, Any]]) -> tuple[bytes, bytes]:
    """Return automatic report and P3 stdout through production serializers."""

    parsed = [_worker_page(page) for page in pages]
    page_range = (pages[0]["page"], pages[-1]["page"])
    auto_report = P3._auto_layout_report(parsed, page_range)
    auto_bytes = P3._json_bytes(auto_report, ascii_only=False) + b"\n"
    bridge_bytes, _meta = P3._render_output(
        hashlib.sha256(PDF_BYTES).hexdigest(),
        len(PDF_BYTES),
        PARSER,
        parsed,
        sum(len(item["text"]) for item in parsed if item["kind"] == "text"),
    )
    return auto_bytes, bridge_bytes


class FrozenTruthTests(unittest.TestCase):
    def test_eight_frozen_json_byte_truths(self):
        a = [_single()]
        b = [_span_double()]
        c = [_headers_double(1, 440), _headers_double(2, 510)]
        d = [_multiple_columns(), _overlap(), _table(), _page(4, [])]
        a_auto, a_bridge = _production_outputs(a)
        b_auto, b_bridge = _production_outputs(b)
        c_auto, c_bridge = _production_outputs(c)
        d_auto, d_bridge = _production_outputs(d)
        cases = (
            ("A auto", a_auto, 193, "96a05411717fbc59d3f6958613eaa9acc641975caf08d5d37cfcbb48f2da61f2"),
            ("A bridge", a_bridge, 248, "ac0f20973cc3647f7ecf4541d1cd1f77156ba8a9ed0c27b98734a1ef7bc7c476"),
            ("B auto", b_auto, 349, "95c21f2ababd932d647da4fc4d02eb04cbfa42b59dc494fca9c0cba975543adb"),
            ("B bridge", b_bridge, 268, "09895e8441b02a5d09a5f284a1bf2bf277788388320e78dc6c3289aebfe9834c"),
            ("C auto", c_auto, 625, "0e7b96241e704feab779dda1e5a20ea69d59e859534b9a324431d886599d3efa"),
            ("C bridge", c_bridge, 357, "6a396d38f04cb6fa14db9e2d94bc74e4ec39de8790237d3f59f03b607c47d290"),
            ("D auto", d_auto, 490, "7a09b61aa11eac1c258fe1c436e22d75447f6c17720846c31c6f0a80f48945a3"),
            ("D bridge", d_bridge, 407, "17a6b79d26dd967ef11dc8486dbec0983f97a168a63c9aa4c6bae82182a4c1db"),
        )
        for label, payload, size, digest in cases:
            with self.subTest(label=label):
                self.assertEqual(len(payload), size)
                self.assertEqual(hashlib.sha256(payload).hexdigest(), digest)


class GeometryRuleTests(unittest.TestCase):
    def test_input_order_does_not_change_result(self):
        page = _span_double()
        result = _result(page)
        page["blocks"] = list(reversed(page["blocks"]))
        self.assertEqual(_result(page), result)

    def test_line_groups_merge_only_with_a_shared_center(self):
        def block(y0, y1, text):
            return {"x0": 100, "x1": 200, "y0": y0, "y1": y1, "text": text}

        bridge = [block(0, 20, "a"), block(30, 50, "b"), block(10, 60, "bridge")]
        groups = layout._line_groups(bridge, layout._Budget())
        self.assertEqual(len(groups), 1)
        self.assertEqual({item["text"] for item in groups[0]["blocks"]}, {"a", "b", "bridge"})

        ambiguous = [
            block(0, 20, "a-short"),
            block(0, 100, "a-center"),
            block(80, 180, "b-center"),
            block(160, 180, "b-short"),
            block(40, 200, "bridge"),
        ]
        with self.assertRaisesRegex(layout._LayoutFailure, "reading_order"):
            layout._line_groups(ambiguous, layout._Budget())

    def test_edge_bar_width_counts_ink_and_not_the_gap(self):
        line = {
            "blocks": [
                {"x0": 670, "x1": 1191},
                {"x0": 6675, "x1": 9416},
            ]
        }
        self.assertTrue(layout._valid_edge_shape(line, layout._Budget()))
        line["blocks"][0]["x1"] = 2500
        self.assertFalse(layout._valid_edge_shape(line, layout._Budget()))

    def test_table_rows_must_be_consecutive_and_cells_bounded(self):
        def row(y, columns=3, wide=False, offset=0):
            cells = [
                {
                    "x0": 100 + offset + index * 1000,
                    "x1": 100 + offset + index * 1000 + (1100 if wide else 500),
                    "y0": y,
                    "y1": y + 20,
                    "text": f"{y}-{index}",
                }
                for index in range(columns)
            ]
            return {"blocks": cells}

        table = [row(100), row(200), row(300)]
        self.assertTrue(layout._table_like(table, layout._Budget()))
        interrupted = [row(100), row(200), row(300, columns=1, wide=True), row(400), row(500)]
        self.assertFalse(layout._table_like(interrupted, layout._Budget()))
        drifting = [row(100), row(200, offset=100), row(300, offset=200)]
        self.assertFalse(layout._table_like(drifting, layout._Budget()))

    def test_two_column_gutter_width_boundaries(self):
        for gap, expected in ((149, "single"), (150, "double"), (151, "double")):
            right = 450 + gap / 10
            blocks = (
                [[80, y, 450, y + 20, f"L{i}"] for i, y in enumerate((200, 300, 400, 500), 1)]
                + [[right, y, 920, y + 20, f"R{i}"] for i, y in enumerate((200, 300, 400, 500), 1)]
            )
            with self.subTest(gap=gap):
                self.assertEqual(_result(_page(1, blocks))["kind"], expected)

    def test_double_column_requires_four_supported_rows(self):
        for count, status, reason in ((3, "ambiguous", "weak_gutter"), (4, "ok", None)):
            ys = (200, 300, 400, 500)[:count]
            blocks = (
                [[80, y, 450, y + 20, f"L{i}"] for i, y in enumerate(ys, 1)]
                + [[550, y, 920, y + 20, f"R{i}"] for i, y in enumerate(ys, 1)]
            )
            result = _result(_page(1, blocks))
            with self.subTest(rows=count):
                self.assertEqual(result["layout_status"], status)
                self.assertEqual(result["reason"], reason)

    def test_quantization_rounds_outward(self):
        normalized = layout._normalize(
            _page(
                1,
                [
                    [100.01, 50.01, 899.99, 70.01, "A"],
                    [100, 200, 900, 220, "B"],
                    [100, 300, 900, 320, "C"],
                ],
            )
        )[3]
        self.assertEqual(
            (normalized[0]["x0"], normalized[0]["y0"], normalized[0]["x1"], normalized[0]["y1"]),
            (1000, 500, 9000, 701),
        )
        result = _result(
            _page(
                1,
                [
                    [100.01, 50.01, 899.99, 70.01, "A"],
                    [100, 200, 900, 220, "B"],
                    [100, 300, 900, 320, "C"],
                ],
            )
        )
        self.assertEqual(result["layout_status"], "ok")

    def test_invalid_coordinates_and_text_are_fixed_gaps(self):
        bad_geometry = (
            float("nan"), float("inf"), True, -1, 1001,
        )
        for x0 in bad_geometry:
            with self.subTest(x0=x0):
                result = _result(_page(1, [[x0, 10, 20, 30, "x"]]))
                self.assertEqual(result["reason"], "invalid_geometry")
        for block in (
            [10, 10, 10, 20, "x"],
            [10, 20, 20, 10, "x"],
            [-1, 10, 20, 20, "x"],
            [10, 10, 1001, 20, "x"],
            [10, 10, 20, 20, "\x00"],
            [10, 10, 20, 20, "\ud800"],
            [10, 10, 20, 20, True],
        ):
            with self.subTest(block=repr(block)):
                result = _result(_page(1, [block]))
                self.assertIn(result["reason"], {"invalid_geometry", "invalid_text"})

    def test_exact_keys_empty_text_and_budgets(self):
        self.assertEqual(_result(_page(4, []))["reason"], "no_text")
        extra = _single() | {"extra": 1}
        self.assertEqual(_result(extra)["reason"], "invalid_geometry")
        huge = _page(1, [[0, 0, 1, 1, "x"]] * 2001)
        self.assertEqual(_result(huge)["reason"], "geometry_budget")
        too_much_text = _page(1, [[0, 0, 1, 1, "x" * 1_000_001], [1, 1, 2, 2, "x" * 1_000_000]])
        self.assertEqual(_result(too_much_text)["reason"], "geometry_budget")


if __name__ == "__main__":
    unittest.main()
