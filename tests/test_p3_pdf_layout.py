"""Pure-stdlib regressions for the optional P3 selected-page layout contract.

The implementation lives in the independent engineering script
``scripts/verify_p3_pdf_ocr.py``.  This test loads that script as a module and
exercises only its path-free manifest, region-order, truncation-evidence and
geometry helpers.  It deliberately does not import PDFium, Tesseract, pypdfium2
or any other PDF tool, so ``unittest discover`` can run it without the local
toolchain for its unit tests. A subprocess regression uses the isolated local
toolchain when available to verify real stdout-pipe failures.
"""

from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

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
TOOLCHAIN_PYTHON = (
    ROOT
    / ".tools"
    / "p3-pdf-toolchain-20261125T014621Z-f6cd05e0"
    / "venv"
    / "Scripts"
    / "python.exe"
)
TOOLS_ROOT = ROOT / ".tools"


def _synthetic_pdf() -> bytes:
    content = b"BT /F1 12 Tf 72 720 Td (Synthetic pipe regression) Tj ET\n"
    bodies = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        5: (
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content
            + b"endstream"
        ),
    }
    payload = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in bodies.items():
        offsets.append(len(payload))
        payload.extend(f"{number} 0 obj\n".encode("ascii"))
        payload.extend(body)
        payload.extend(b"\nendobj\n")
    xref_offset = len(payload)
    payload.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    payload.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        payload.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    payload.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(payload)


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


class AutoLayoutContractTests(unittest.TestCase):
    @staticmethod
    def _worker_value():
        geometry = {
            "page": 1,
            "width": 1000,
            "height": 1000,
            "blocks": [
                [100, 200, 900, 220, "A"],
                [100, 300, 900, 320, "B"],
                [100, 400, 900, 420, "C"],
            ],
        }
        result = __import__("importlib").util.spec_from_file_location(
            "rla_p3_geometry_test", ROOT / "src" / "rla" / "_paper_layout.py"
        )
        module = __import__("importlib").util.module_from_spec(result)
        result.loader.exec_module(module)
        decision = module.analyze_page(geometry)
        text = "A\nB\nC"
        layout_meta = {
            "rule_version": "rla-p3-auto-layout-v1",
            "page_bbox": [0, 0, 1000, 1000],
            "source_chars": len(text),
            "delivered_chars": len(text),
            "regions": [
                {
                    "name": "body",
                    "box_bp": [0, 0, 10000, 10000],
                    "start": 0,
                    "end": len(text),
                    "partial": False,
                    "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                }
            ],
        }
        return {
            "evidence_geometry": geometry,
            "page_bbox": [0, 0, 1000, 1000],
            "auto_layout": {
                key: decision[key]
                for key in ("page", "layout_status", "kind", "reason", "gutter_bp", "regions")
            },
            "layout_metrics": decision["metrics"],
            "layout": layout_meta,
        }, text, decision

    def test_nonzero_cropbox_converts_to_local_top_left_coordinates(self):
        box = LAYOUT._auto_geometry_block(
            (30.0, 200.0, 50.0, 220.0),
            (10.0, 20.0, 210.0, 320.0),
            "crop",
        )
        self.assertEqual(box, [20.0, 100.0, 40.0, 120.0, "crop"])

    def test_parent_recomputes_decision_and_checks_region_digest(self):
        worker, text, _decision = self._worker_value()
        valid = LAYOUT._valid_auto_page(
            worker,
            1,
            (0.0, 0.0, 1000.0, 1000.0),
            text,
            truncated=False,
        )
        self.assertIsNotNone(valid)

        tampered = json.loads(json.dumps(worker))
        tampered["layout"]["regions"][0]["sha256"] = "0" * 64
        self.assertIsNone(
            LAYOUT._valid_auto_page(
                tampered,
                1,
                (0.0, 0.0, 1000.0, 1000.0),
                text,
                truncated=False,
            )
        )

        tampered = json.loads(json.dumps(worker))
        tampered["auto_layout"]["regions"] = []
        self.assertIsNone(
            LAYOUT._valid_auto_page(
                tampered,
                1,
                (0.0, 0.0, 1000.0, 1000.0),
                text,
                truncated=False,
            )
        )

    def test_truncated_prefix_has_contiguous_rehashed_region(self):
        worker, full_text, _decision = self._worker_value()
        prefix = full_text[:3]
        worker["layout"] = LAYOUT._clip_auto_layout_meta(
            worker["layout"], prefix
        )
        worker["layout"]["delivered_chars"] = len(prefix)
        worker["layout"]["regions"][0]["partial"] = True
        valid = LAYOUT._valid_auto_page(
            worker,
            1,
            (0.0, 0.0, 1000.0, 1000.0),
            prefix,
            truncated=True,
        )
        self.assertIsNotNone(valid)
        self.assertEqual(valid[2]["regions"][0]["end"], len(prefix))

    def test_page_range_options_are_strict_and_single_use(self):
        self.assertEqual(LAYOUT._page_range_value("8-10"), (8, 10))
        for raw in ("08-10", "0", "2-1", "1-101", "1-"):
            with self.subTest(value=raw):
                with self.assertRaises(Exception):
                    LAYOUT._page_range_value(raw)
        reports = []
        with mock.patch.object(LAYOUT, "_write_report", side_effect=reports.append):
            code = LAYOUT.main(
                ["--pdf", "x", "--page-count", "10", "--auto-layout", "--auto-layout"]
            )
        self.assertEqual(code, 2)
        self.assertEqual(len(reports), 1)

    def test_stdout_pipe_failure_uses_fixed_output_exception(self):
        class BrokenBuffer:
            def write(self, _payload):
                raise BrokenPipeError

            def flush(self):
                return None

        with mock.patch.object(LAYOUT.sys, "stdout", SimpleNamespace(buffer=BrokenBuffer())):
            with self.assertRaises(LAYOUT._OutputFailure):
                LAYOUT._write_stdout(b"synthetic")


@unittest.skipUnless(
    TOOLCHAIN_PYTHON.is_file() and TOOLS_ROOT.is_dir(),
    "isolated P3 PDF toolchain is unavailable",
)
class StdoutPipeSubprocessTests(unittest.TestCase):
    @staticmethod
    def _run_with_closed_stdout(arguments):
        command = [
            str(TOOLCHAIN_PYTHON),
            "-I",
            "-B",
            "-X",
            "utf8",
            str(SCRIPT),
            *arguments,
        ]
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            if process.stdout is None or process.stderr is None:
                raise AssertionError("subprocess pipes were not created")
            process.stdout.close()
            return_code = process.wait(timeout=90)
            stderr = process.stderr.read()
            return return_code, json.loads(stderr)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()

    def assert_output_failure(self, arguments):
        return_code, report = self._run_with_closed_stdout(arguments)
        self.assertEqual(return_code, 4)
        self.assertEqual(report["diagnostic"], "output_error")
        self.assertEqual(report["exit_code"], 4)
        self.assertIs(report["output"]["delivered"], False)

    def test_help_pipe_failure_returns_four_with_machine_report(self):
        self.assert_output_failure(["--help"])

    def test_synthetic_pdf_delivery_pipe_failure_returns_four(self):
        with tempfile.TemporaryDirectory(
            prefix="rla-p3-pipe-", dir=TOOLS_ROOT
        ) as directory:
            pdf_path = Path(directory) / "synthetic.pdf"
            pdf_path.write_bytes(_synthetic_pdf())
            self.assert_output_failure(
                [
                    "--pdf",
                    str(pdf_path),
                    "--page-count",
                    "1",
                    "--page-timeout-seconds",
                    "10",
                    "--batch-timeout-seconds",
                    "30",
                ]
            )


class FullTextAdmissionTests(unittest.TestCase):
    def assert_text_failure(self, mode, text, expected_status, expected_reason):
        class FakeTextPage:
            def count_chars(self):
                return len(text)

            def get_text_bounded(self, *rect, errors):
                return "" if rect else text

            def close(self):
                return None

        class FakePage:
            def __init__(self):
                self.text_page = FakeTextPage()

            def get_bbox(self):
                return (0.0, 0.0, 100.0, 100.0)

            def get_textpage(self):
                return self.text_page

        package = ModuleType("pypdfium2")
        package.__path__ = []
        raw = ModuleType("pypdfium2.raw")
        package.raw = raw
        with mock.patch.dict(
            sys.modules,
            {"pypdfium2": package, "pypdfium2.raw": raw},
        ):
            with self.assertRaises(LAYOUT._PageIssue) as caught:
                if mode == "layout":
                    LAYOUT._layout_text_outcome(
                        FakePage(),
                        {
                            "bbox": [0.0, 0.0, 100.0, 100.0],
                            "x": 50.0,
                            "header_y": 80.0,
                            "footer_y": 20.0,
                        },
                        [],
                        100,
                    )
                else:
                    LAYOUT._auto_layout_text_outcome(
                        FakePage(), 1, [], 100
                    )
        self.assertEqual(caught.exception.reason, expected_status)
        self.assertEqual(caught.exception.detail, expected_reason)

    def test_old_and_auto_paths_keep_distinct_nul_and_utf8_error_states(self):
        cases = (
            ("\x00", "text_nul"),
            ("\ud800", "text_encode"),
        )
        for text, detail in cases:
            with self.subTest(mode="layout", detail=detail):
                self.assert_text_failure(
                    "layout", text, "parse_error", detail
                )
            with self.subTest(mode="auto", detail=detail):
                self.assert_text_failure(
                    "auto", text, "unsupported", "invalid_text"
                )

if __name__ == "__main__":
    unittest.main()
