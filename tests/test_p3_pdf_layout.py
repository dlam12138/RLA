"""Pure-stdlib regressions for the optional P3 selected-page layout contract.

The implementation lives in the independent engineering script
``scripts/verify_p3_pdf_ocr.py``.  This test loads that script as a module and
exercises only its path-free manifest, region-order, truncation-evidence and
geometry helpers.  It deliberately does not import PDFium, Tesseract, pypdfium2
or any other PDF tool, so ``unittest discover`` can run it without the local
toolchain.  Full PDF-backed evidence remains under ``.tools``.
"""

from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_p3_pdf_ocr.py"
MODULE_NAME = "rla_p3_pdf_layout_regression_script"


def _load_script():
    spec = importlib.util.spec_from_file_location(MODULE_NAME, SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load engineering script")
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


LAYOUT = _load_script()


def _valid_manifest():
    return {
        "schema": "rla-p3-layout-v1",
        "pdf_sha256": "a" * 64,
        "page_count": 1,
        "pages": [
            {
                "page": 1,
                "bbox": [0, 0, 600, 800],
                "x": 300,
                "header_y": 740,
                "footer_y": 30,
            }
        ],
    }


def _encode(value):
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


class ManifestStrictnessTests(unittest.TestCase):
    def assert_failure(self, payload, code):
        with self.assertRaises(LAYOUT._Failure) as raised:
            LAYOUT._parse_layout_manifest(payload)
        self.assertEqual(raised.exception.code, code)

    def test_valid_manifest_is_normalized(self):
        manifest = LAYOUT._parse_layout_manifest(_encode(_valid_manifest()))
        self.assertEqual(manifest["schema"], "rla-p3-layout-v1")
        self.assertEqual(manifest["pdf_sha256"], "a" * 64)
        self.assertEqual(manifest["page_count"], 1)
        self.assertEqual(manifest["pages"][0]["page"], 1)
        self.assertEqual(
            manifest["pages"][0]["bbox"], (0.0, 0.0, 600.0, 800.0)
        )

    def test_duplicate_keys_are_json_invalid(self):
        payload = _encode(_valid_manifest())
        self.assert_failure(
            payload.replace(
                b'"page_count":1', b'"page_count":1,"page_count":1', 1
            ),
            "layout_json_invalid",
        )
        nested = payload.replace(b'"x":300', b'"x":300,"x":300', 1)
        self.assert_failure(nested, "layout_json_invalid")

    def test_bom_and_non_finite_are_json_invalid(self):
        payload = _encode(_valid_manifest())
        self.assert_failure(b"\xef\xbb\xbf" + payload, "layout_json_invalid")
        self.assert_failure(
            payload.replace(b'"page_count":1', b'"page_count":NaN', 1),
            "layout_json_invalid",
        )

    def test_boolean_coordinates_are_invalid(self):
        boolean_x = _valid_manifest()
        boolean_x["pages"][0]["x"] = True
        self.assert_failure(_encode(boolean_x), "layout_invalid")

        boolean_page = _valid_manifest()
        boolean_page["pages"][0]["page"] = True
        self.assert_failure(_encode(boolean_page), "layout_invalid")

    def test_out_of_range_and_cross_cut_coordinates_are_invalid(self):
        over_limit = _valid_manifest()
        over_limit["pages"][0]["bbox"] = [0, 0, 10_000_002, 800]
        over_limit["pages"][0]["x"] = 10_000_001
        self.assert_failure(_encode(over_limit), "layout_invalid")

        on_edge = _valid_manifest()
        on_edge["pages"][0]["x"] = 600
        self.assert_failure(_encode(on_edge), "layout_invalid")

        bad_lines = _valid_manifest()
        bad_lines["pages"][0]["footer_y"] = 740
        self.assert_failure(_encode(bad_lines), "layout_invalid")


class RegionEvidenceTests(unittest.TestCase):
    def setUp(self):
        manifest = LAYOUT._parse_layout_manifest(_encode(_valid_manifest()))
        self.page = manifest["pages"][0]

    def _regions(self):
        return LAYOUT._layout_region_rects(self.page)

    def _meta(self, text, spans):
        regions = []
        for (name, rect), (start, end) in zip(self._regions(), spans):
            regions.append(
                {
                    "name": name,
                    "order": len(regions),
                    "bbox": list(rect),
                    "start": start,
                    "end": end,
                    "partial": False,
                    "sha256": hashlib.sha256(
                        text[start:end].encode("utf-8")
                    ).hexdigest(),
                }
            )
        return {
            "rule_version": "rla-p3-native-layout-v1",
            "page_bbox": list(self.page["bbox"]),
            "source_chars": len(text),
            "delivered_chars": len(text),
            "regions": regions,
        }

    def test_fixed_region_order_and_assembly(self):
        regions = self._regions()
        self.assertEqual(
            [name for name, _rect in regions],
            ["header", "left", "right", "footer"],
        )
        self.assertEqual(
            [rect for _name, rect in regions],
            [
                (0.0, 740.0, 600.0, 800.0),
                (0.0, 30.0, 300.0, 740.0),
                (300.0, 30.0, 600.0, 740.0),
                (0.0, 0.0, 600.0, 30.0),
            ],
        )
        region_texts = [
            ("header", regions[0][1], "H"),
            ("left", regions[1][1], "L1\nL2"),
            ("right", regions[2][1], "R1\nR2"),
            ("footer", regions[3][1], "F"),
        ]
        text, spans = LAYOUT._layout_assemble_regions(region_texts)
        self.assertEqual(text, "H\nL1\nL2\nR1\nR2\nF")
        self.assertEqual(
            spans, [(0, 2), (2, 8), (8, 14), (14, 15)]
        )
        self.assertEqual(
            "".join(char for char in text if not char.isspace()),
            "HL1L2R1R2F",
        )

    def test_worker_evidence_and_truncation_prefix(self):
        regions = self._regions()
        text, spans = LAYOUT._layout_assemble_regions(
            [
                ("header", regions[0][1], "H"),
                ("left", regions[1][1], "L1\nL2"),
                ("right", regions[2][1], "R1\nR2"),
                ("footer", regions[3][1], "F"),
            ]
        )
        meta = self._meta(text, spans)
        self.assertIsNotNone(
            LAYOUT._valid_layout_meta(
                meta, self.page, text, truncated=False
            )
        )

        prefix = text[:4]
        clipped = LAYOUT._clip_layout_meta(meta, prefix)
        self.assertEqual(clipped["source_chars"], len(text))
        self.assertEqual(clipped["delivered_chars"], len(prefix))
        self.assertEqual(
            [region["partial"] for region in clipped["regions"]],
            [False, True, True, True],
        )
        for region in clipped["regions"]:
            self.assertLessEqual(region["end"], len(prefix))
            self.assertEqual(
                region["sha256"],
                hashlib.sha256(
                    prefix[region["start"] : region["end"]].encode("utf-8")
                ).hexdigest(),
            )
        self.assertIsNotNone(
            LAYOUT._valid_layout_meta(
                clipped, self.page, prefix, truncated=True
            )
        )
        self.assertIsNone(
            LAYOUT._valid_layout_meta(
                clipped, self.page, prefix, truncated=False
            )
        )

    def test_evidence_rejects_reorder_and_tamper(self):
        regions = self._regions()
        text, spans = LAYOUT._layout_assemble_regions(
            [
                ("header", regions[0][1], "H"),
                ("left", regions[1][1], "L1\nL2"),
                ("right", regions[2][1], "R1\nR2"),
                ("footer", regions[3][1], "F"),
            ]
        )
        meta = self._meta(text, spans)

        reordered = json.loads(json.dumps(meta))
        reordered["regions"] = list(reversed(reordered["regions"]))
        self.assertIsNone(
            LAYOUT._valid_layout_meta(
                reordered, self.page, text, truncated=False
            )
        )

        tampered = json.loads(json.dumps(meta))
        tampered["regions"][1]["sha256"] = "0" * 64
        self.assertIsNone(
            LAYOUT._valid_layout_meta(
                tampered, self.page, text, truncated=False
            )
        )

        non_boolean = json.loads(json.dumps(meta))
        non_boolean["regions"][1]["partial"] = 1
        self.assertIsNone(
            LAYOUT._valid_layout_meta(
                non_boolean, self.page, text, truncated=False
            )
        )


class ReadingOrderTests(unittest.TestCase):
    @staticmethod
    def _line_chars(text, y, start_x=0, step=10):
        return [
            ((start_x + index * step, y, start_x + index * step + 8, y + 8), char)
            for index, char in enumerate(text)
            if not char.isspace()
        ]

    def test_reversed_lines_share_characters_but_not_order(self):
        upper = "L1first"
        lower = "L2second"
        content_order = lower + upper
        chars = self._line_chars(lower, 620) + self._line_chars(upper, 650)
        geometric = LAYOUT._layout_line_sequence(chars)
        self.assertEqual(geometric, upper + lower)
        self.assertNotEqual(geometric, content_order)
        self.assertEqual(
            collections.Counter(geometric),
            collections.Counter(content_order),
        )

    def test_reversed_chars_share_characters_but_not_order(self):
        left = self._line_chars("A", 650, start_x=10)
        right = self._line_chars("B", 650, start_x=20)
        content_order = "B" + "A"
        geometric = LAYOUT._layout_line_sequence(right + left)
        self.assertEqual(geometric, "AB")
        self.assertNotEqual(geometric, content_order)
        self.assertEqual(
            collections.Counter(geometric),
            collections.Counter(content_order),
        )


if __name__ == "__main__":
    unittest.main()
