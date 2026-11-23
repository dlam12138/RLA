"""Synthetic-only tests for the offline review-record command.

Every test uses temporary directories, synthetic bytes, and the real
single-attachment import gateway with a fake local client. No test reads a real
Zotero library, user profile, attachment, note, or Vault, and no test touches
the read-only reference tree, the network, the Git index, or the remote.
"""

from __future__ import annotations

import copy
import ctypes
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _attachment_import as ai
from rla import _cli, _csl_intake, _files, _record_review as review

SERVER_ID = "synthetic-review-server"
OTHER_SERVER_ID = "synthetic-other-server"
LIBRARY_ID = 7
OTHER_LIBRARY_ID = 8
ITEM_KEY = "{{SECRET_qyc4q7yf}}"
OTHER_ITEM_KEY = "{{SECRET_esippago}}"
ATTACHMENT_PDF = "SYNTHPDF"
ATTACHMENT_SI = "SYNTHSI0"

RECORDS = [
    {
        "id": 42,
        "citation-key": "alpha-2026",
        "title": "合成文献：离线核对（一）",
        "type": "article-journal",
        "DOI": "10.1000/alpha.001",
        "URL": "https://example.invalid/one",
        "author": [{"family": "Zhang", "given": "San"}],
        "issued": {"date-parts": [[2026, 11, 21]]},
    },
    {
        "id": "second-id",
        "citation-key": "beta-2026",
        "title": "未选记录 B 标题 SENTINEL-B",
        "DOI": "10.1000/sentinel.shared",
        "issued": {"date-parts": [[2025]]},
    },
    {
        "id": 77,
        "citation-key": "gamma-2026",
        "title": "未选记录 C 标题 SENTINEL-C",
        "DOI": "10.1000/SENTINEL.SHARED",
        "issued": {"date-parts": [[2024]]},
    },
]
EXPORT_BYTES = (
    json.dumps(RECORDS, ensure_ascii=False, indent=2) + "\n"
).encode("utf-8")
CORRESPONDENCE = (
    "CSL 与附件包的对应依据为调用者指定。"
    "包内关系来自导入时的 Zotero 核对。"
)
END_LINE = "<!-- rla-record-review-v1:end -->"
NOTE_END_LINE = "<!-- rla-generated-note-v1:end -->"
NOTE_DERIVATION = "此文件由 RLA 生成。请将手写笔记保存在单独页面。"


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def short_path(path) -> str:
    """Return an 8.3 alias for an existing path, else the input path."""

    text = str(path)
    if os.name != "nt":
        return text
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        function = kernel32.GetShortPathNameW
        function.argtypes = (
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
        )
        function.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(32768)
        length = function(text, buffer, len(buffer))
    except (AttributeError, OSError, ValueError):
        return text
    if length == 0 or length >= len(buffer):
        return text
    return buffer.value


def tree_snapshot(root) -> dict[str, tuple]:
    """Capture names, types, sizes, mtimes, and bytes under a root."""

    result: dict[str, tuple] = {}
    base = Path(root)
    if not os.path.lexists(base):
        return result
    for current, directories, filenames in os.walk(base):
        current_path = Path(current)
        for name in sorted(directories):
            path = current_path / name
            info = os.lstat(path)
            relative = path.relative_to(base).as_posix()
            result[relative + "/"] = (
                "dir",
                int(info.st_mode),
                int(info.st_mtime_ns),
            )
        for name in sorted(filenames):
            path = current_path / name
            info = os.lstat(path)
            relative = path.relative_to(base).as_posix()
            result[relative] = (
                "file",
                int(info.st_mode),
                int(info.st_size),
                int(info.st_mtime_ns),
                sha256(path.read_bytes()),
            )
    return result


def legacy_csl_report(data: bytes, records: list[dict]) -> bytes:
    """Rebuild the pre-refactor CSL report layout byte for byte."""

    digest = hashlib.sha256(data).hexdigest()
    observations = [_csl_intake._observe(record) for record in records]
    lines = [
        "# RLA 离线 CSL JSON 核对报告",
        "",
        f"- 报告版本 {_csl_intake.REPORT_VERSION}",
        f"- 输入字节 sha256 {digest}",
        f"- 记录数 {len(records)}",
        "",
        "## 重复线索",
        "",
    ]
    lines.extend(_csl_intake._group_lines(observations))
    lines.extend(["", "## 记录", ""])
    for index, observation in enumerate(observations):
        lines.append(f"### 记录 {index}")
        lines.append("")
        lines.append(f"    sha256={digest} index={index}")
        for key, label in _csl_intake._RECORD_FIELDS:
            state, value = observation[key]
            lines.append(
                f"    {label} = {_csl_intake._display(state, value, key)}"
            )
        lines.append("    实时条目身份 = 未知（未核查）")
        lines.append("    对象版本 = 未知（未核查）")
        lines.append("    附件关联 = 未知（未核查）")
        lines.append("    附件字节可用性 = 未知（未核查）")
        lines.append("")
    lines.append(_csl_intake.END_LINE)
    return ("\n".join(lines) + "\n").encode("utf-8")


def legacy_review_bytes(digest: str, data_length: int) -> bytes:
    """Rebuild the dev4 zero-package review sheet for the fixed fixture."""

    return (
        "# RLA 离线文献核对单\n"
        "\n"
        "- 报告版本 rla-record-review-v1\n"
        "\n"
        "## 输入摘要\n"
        "\n"
        f"- 输入字节 sha256 {digest}\n"
        f"- 输入字节数 {data_length}\n"
        "- 记录数 3\n"
        "- 选定记录索引 0\n"
        "\n"
        "## 选定记录\n"
        "\n"
        "### 记录 0\n"
        "\n"
        f"    sha256={digest} index=0\n"
        "    导出 id = 42\n"
        '    citation-key = "alpha-2026"\n'
        '    title = "合成文献：离线核对（一）"\n'
        '    type = "article-journal"\n'
        '    DOI = "10.1000/alpha.001"\n'
        '    URL = "https://example.invalid/one"\n'
        '    author = [{"family": "Zhang", "given": "San"}]\n'
        "    issued.date-parts = [2026, 11, 21]\n"
        "    实时条目身份 = 未知（未核查）\n"
        "    对象版本 = 未知（未核查）\n"
        "    附件关联 = 未知（未核查）\n"
        "    附件字节可用性 = 未知（未核查）\n"
        "\n"
        "## 附件包\n"
        "\n"
        "未指定附件包。\n"
        "\n"
        f"{END_LINE}\n"
    ).encode("utf-8")


def legacy_note_bytes(digest: str, data_length: int) -> bytes:
    """Rebuild the exact zero-package generated note for the fixed fixture."""

    return (
        "# RLA 生成文献笔记\n"
        "\n"
        "- 笔记版本 rla-generated-note-v1\n"
        "\n"
        f"{NOTE_DERIVATION}\n"
        "\n"
        "## 书目信息\n"
        "\n"
        '    题名 = "合成文献：离线核对（一）"\n'
        '    作者 = [{"family": "Zhang", "given": "San"}]\n'
        "    日期 = [2026, 11, 21]\n"
        "    导出 id = 42\n"
        '    citation-key = "alpha-2026"\n'
        '    type = "article-journal"\n'
        '    DOI = "10.1000/alpha.001"\n'
        '    URL = "https://example.invalid/one"\n'
        "\n"
        "## 附件包\n"
        "\n"
        "未指定附件包。\n"
        "\n"
        "## 出处\n"
        "\n"
        f"    导出字节 sha256 = {digest}\n"
        f"    导出字节数 = {data_length}\n"
        "    记录数 = 3\n"
        "    选定记录索引（零基） = 0\n"
        "    实时条目身份 = 未知（未核查）\n"
        "\n"
        f"{NOTE_END_LINE}\n"
    ).encode("utf-8")


class FakeClient:
    """A local, deterministic stand-in for the read-only Zotero client."""

    def __init__(
        self,
        source,
        *,
        server_id: str = SERVER_ID,
        library_id: int = LIBRARY_ID,
        item_key: str = ITEM_KEY,
        item_version: int = 11,
        attachment_key: str = ATTACHMENT_PDF,
        attachment_version: int = 12,
    ) -> None:
        self.location = Path(source).as_uri()
        self.relation = {
            "api_version": 3,
            "host": "127.0.0.1",
            "port": 23119,
            "server_id": server_id,
            "library": {"type": "user", "id": library_id},
            "item": {
                "key": item_key,
                "version": item_version,
                "item_type": "journalArticle",
            },
            "attachment": {
                "key": attachment_key,
                "version": attachment_version,
                "parent_key": item_key,
                "link_mode": "imported_file",
                "content_type": "application/pdf",
            },
        }

    def inspect(self, server_id, item_key, attachment_key):
        return copy.deepcopy(self.relation)

    def file_location(self, server_id, attachment_key):
        return self.location


class RecordReviewCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-record-review-"
        )
        self.base = Path(self._temp.name)
        self.root = self.base / "exports"
        self.root.mkdir()
        self.inbox = self.base / "inbox"
        self.inbox.mkdir()
        self.library = self.base / "library"
        self.library.mkdir()
        self.export = self.root / "export.json"
        self.export.write_bytes(EXPORT_BYTES)
        self.digest = sha256(EXPORT_BYTES)

    def tearDown(self):
        self._temp.cleanup()

    # -- helpers ---------------------------------------------------------

    def make_package(
        self,
        name: str,
        *,
        role: str = "pdf",
        attachment_key: str = ATTACHMENT_PDF,
        attachment_version: int = 12,
        item_key: str = ITEM_KEY,
        item_version: int = 11,
        library_id: int = LIBRARY_ID,
        server_id: str = SERVER_ID,
        payload: bytes | None = None,
        source_name: str | None = None,
    ) -> dict:
        source_name = source_name or f"{name}.bin"
        source = self.inbox / source_name
        payload = (
            (name + " synthetic attachment bytes\n").encode("utf-8")
            if payload is None
            else payload
        )
        source.write_bytes(payload)
        client = FakeClient(
            source,
            server_id=server_id,
            library_id=library_id,
            item_key=item_key,
            item_version=item_version,
            attachment_key=attachment_key,
            attachment_version=attachment_version,
        )
        plan = ai.freeze(
            client,
            server_id,
            item_key,
            attachment_key,
            str(source),
            str(self.library),
            name,
            role,
        )
        result = ai.apply(
            client,
            server_id,
            item_key,
            attachment_key,
            str(source),
            str(self.library),
            name,
            role,
            plan["plan_sha256"],
        )
        self.assertEqual(result.get("status"), "complete")
        return {
            "name": name,
            "path": self.library / name,
            "source": source,
            "payload": payload,
            "plan": plan,
            "result": result,
        }

    def review_args(
        self,
        *,
        view: str | None = None,
        output: str | None = "review.md",
        check: str | None = None,
        input_name: str = "export.json",
        digest: str | None = None,
        record: int | str = 0,
        package_root=None,
        packages=(),
        root=None,
    ) -> list[str]:
        args = [
            "review-record",
            "--root",
            str(self.root if root is None else root),
            "--input",
            input_name,
            "--input-sha256",
            self.digest if digest is None else digest,
            "--record",
            str(record),
        ]
        if view is not None:
            args.extend(["--view", view])
        if output is not None:
            args.extend(["--output", output])
        if check is not None:
            args.extend(["--check", check])
        if package_root is not None:
            args.extend(["--package-root", str(package_root)])
        for name in packages:
            args.extend(["--package", name])
        return args

    def run_review(self, **kwargs):
        return _support.run_cli(*self.review_args(**kwargs))

    def run_in_process(
        self,
        *,
        view: str = "review",
        output: str | None = "review.md",
        check: str | None = None,
        input_name: str = "export.json",
        digest: str | None = None,
        record: int = 0,
        package_root=None,
        packages=(),
        stdout_failure: bool = False,
    ) -> tuple[int, str, bytes]:
        stderr_chunks: list[str] = []
        stdout_chunks: list[bytes] = []
        previous = os.getcwd()
        stdout_patch = mock.patch.object(
            review,
            "_write_stdout",
            side_effect=(
                OSError("simulated stdout failure")
                if stdout_failure
                else stdout_chunks.append
            ),
        )
        try:
            with mock.patch.object(
                review, "_write_stderr", side_effect=stderr_chunks.append
            ), mock.patch.object(
                _cli, "_write_stderr", side_effect=stderr_chunks.append
            ):
                with stdout_patch:
                    code = review.run(
                        str(self.root),
                        input_name,
                        self.digest if digest is None else digest,
                        record,
                        output,
                        None if package_root is None else str(package_root),
                        list(packages),
                        view=view,
                        check_name=check,
                    )
        finally:
            os.chdir(previous)
        return code, "".join(stderr_chunks), b"".join(stdout_chunks)

    def assert_failure(
        self, result, code: int, diagnostic: str, *, created: bool = False
    ) -> None:
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(
            result.stderr, (diagnostic + "\n").encode("utf-8")
        )
        self.assertEqual((self.root / "review.md").exists(), created)

    def report_text(self, name: str = "review.md") -> str:
        return (self.root / name).read_bytes().decode("utf-8")


class ZeroPackageTests(RecordReviewCase):
    def test_zero_packages_report_selected_record_and_summary(self):
        result = self.run_review()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")

        payload = (self.root / "review.md").read_bytes()
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        text = payload.decode("utf-8")
        self.assertTrue(text.endswith(END_LINE + "\n"))

        self.assertIn("# RLA 离线文献核对单", text)
        self.assertIn("- 报告版本 rla-record-review-v1", text)
        self.assertIn("## 输入摘要", text)
        self.assertIn(f"- 输入字节 sha256 {self.digest}", text)
        self.assertIn(f"- 输入字节数 {len(EXPORT_BYTES)}", text)
        self.assertIn("- 记录数 3", text)
        self.assertIn("- 选定记录索引 0", text)
        self.assertIn("## 选定记录", text)
        self.assertIn("### 记录 0", text)
        self.assertIn(f"    sha256={self.digest} index=0", text)
        self.assertIn('    title = "合成文献：离线核对（一）"', text)
        self.assertIn('    citation-key = "alpha-2026"', text)
        self.assertIn("    导出 id = 42", text)
        self.assertIn("    实时条目身份 = 未知（未核查）", text)
        self.assertIn("    对象版本 = 未知（未核查）", text)
        self.assertIn("    附件关联 = 未知（未核查）", text)
        self.assertIn("    附件字节可用性 = 未知（未核查）", text)
        self.assertIn("## 附件包", text)
        self.assertIn("未指定附件包。", text)
        self.assertNotIn(CORRESPONDENCE, text)

        self.assertNotIn("### 记录 1", text)
        self.assertNotIn("SENTINEL-B", text)
        self.assertNotIn("SENTINEL-C", text)
        self.assertNotIn("sentinel.shared", text.lower())
        self.assertNotIn("同 DOI 文本", text)
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("export.json", text)
        self.assertNotIn("review.md", text)
        self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_report_is_byte_identical_across_runs(self):
        first = self.run_review(output="first.md")
        second = self.run_review(output="second.md")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(
            (self.root / "first.md").read_bytes(),
            (self.root / "second.md").read_bytes(),
        )

    def test_selects_each_record_by_index(self):
        result = self.run_review(record=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text()
        self.assertIn("### 记录 2", text)
        self.assertIn('    title = "未选记录 C 标题 SENTINEL-C"', text)
        self.assertIn("- 选定记录索引 2", text)
        self.assertNotIn("### 记录 0", text)
        self.assertNotIn("SENTINEL-B", text)

    def test_empty_export_reports_record_out_of_range(self):
        empty = b"[]\n"
        (self.root / "empty.json").write_bytes(empty)
        result = self.run_review(
            input_name="empty.json", digest=sha256(empty)
        )
        self.assert_failure(result, 3, "record_out_of_range")


class SinglePackageTests(RecordReviewCase):
    def test_single_package_evidence_without_paths(self):
        package = self.make_package("pkg-pdf")
        before = tree_snapshot(self.library)
        result = self.run_review(
            package_root=self.library, packages=("pkg-pdf",)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(tree_snapshot(self.library), before)

        text = self.report_text()
        self.assertIn("### 包 1", text)
        self.assertIn('    包名 = "pkg-pdf"', text)
        self.assertIn(f'    来源实例 server_id = "{SERVER_ID}"', text)
        self.assertIn('    个人库 = "user"/7', text)
        self.assertIn(f'    父条目键 = "{ITEM_KEY}"', text)
        self.assertIn("    父条目版本 = 11", text)
        self.assertIn(f'    附件键 = "{ATTACHMENT_PDF}"', text)
        self.assertIn("    附件版本 = 12", text)
        self.assertIn('    声明角色 = "pdf"', text)
        self.assertIn(
            f"    导入计划 sha256 = \"{package['plan']['plan_sha256']}\"",
            text,
        )
        self.assertIn(
            "    副本 = attachment、backup、restore 均核验通过", text
        )
        self.assertIn(
            f"    共同字节数 = {len(package['payload'])}", text
        )
        self.assertIn(
            f"    共同 sha256 = \"{sha256(package['payload'])}\"", text
        )
        self.assertIn(CORRESPONDENCE, text)
        self.assertNotIn("未指定附件包。", text)

        self.assertNotIn(str(self.library), text)
        self.assertNotIn(str(package["path"]), text)
        self.assertNotIn(package["source"].name, text)
        self.assertNotIn("export.json", text)
        self.assertNotIn("review.md", text)
        self.assertNotIn(str(self.base), text)
        self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_package_review_survives_missing_original_source(self):
        package = self.make_package("pkg-offline")
        package["source"].unlink()
        shutil.rmtree(self.inbox)
        result = self.run_review(
            package_root=self.library, packages=("pkg-offline",)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text()
        self.assertIn('    包名 = "pkg-offline"', text)
        self.assertIn(
            f"    共同 sha256 = \"{sha256(package['payload'])}\"", text
        )

    def test_si_role_is_rendered_from_package_evidence(self):
        self.make_package(
            "pkg-si", role="si", attachment_key=ATTACHMENT_SI
        )
        result = self.run_review(
            package_root=self.library, packages=("pkg-si",)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text()
        self.assertIn('    声明角色 = "si"', text)
        self.assertIn(f'    附件键 = "{ATTACHMENT_SI}"', text)

    def test_single_package_report_is_deterministic(self):
        self.make_package("pkg-repeat")
        first = self.run_review(
            output="a.md",
            package_root=self.library,
            packages=("pkg-repeat",),
        )
        second = self.run_review(
            output="b.md",
            package_root=self.library,
            packages=("pkg-repeat",),
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(
            (self.root / "a.md").read_bytes(),
            (self.root / "b.md").read_bytes(),
        )

    def test_package_name_is_rendered_as_a_quoted_literal(self):
        self.make_package("pkg #1")
        result = self.run_review(
            package_root=self.library, packages=("pkg #1",)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('    包名 = "pkg #1"', self.report_text())

    def test_forward_slash_package_root_is_accepted(self):
        self.make_package("pkg-slash")
        result = self.run_review(
            package_root=str(self.library).replace("\\", "/"),
            packages=("pkg-slash",),
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class TwoPackageTests(RecordReviewCase):
    def test_two_compatible_packages_follow_caller_order(self):
        pdf = self.make_package(
            "pkg-pdf", role="pdf", attachment_key=ATTACHMENT_PDF
        )
        si = self.make_package(
            "pkg-si", role="si", attachment_key=ATTACHMENT_SI
        )
        first = self.run_review(
            output="first.md",
            package_root=self.library,
            packages=("pkg-pdf", "pkg-si"),
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        text = self.report_text("first.md")
        self.assertIn("### 包 1", text)
        self.assertIn("### 包 2", text)
        self.assertLess(
            text.index('    包名 = "pkg-pdf"'),
            text.index('    包名 = "pkg-si"'),
        )
        self.assertIn(
            f"    导入计划 sha256 = \"{pdf['plan']['plan_sha256']}\"",
            text,
        )
        self.assertIn(
            f"    导入计划 sha256 = \"{si['plan']['plan_sha256']}\"",
            text,
        )
        self.assertEqual(text.count(CORRESPONDENCE), 1)

        second = self.run_review(
            output="second.md",
            package_root=self.library,
            packages=("pkg-si", "pkg-pdf"),
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        reversed_text = self.report_text("second.md")
        self.assertLess(
            reversed_text.index('    包名 = "pkg-si"'),
            reversed_text.index('    包名 = "pkg-pdf"'),
        )
        self.assertNotEqual(
            (self.root / "first.md").read_bytes(),
            (self.root / "second.md").read_bytes(),
        )

    def test_distinct_attachment_versions_are_allowed(self):
        self.make_package(
            "pkg-v1", attachment_key=ATTACHMENT_PDF, attachment_version=12
        )
        self.make_package(
            "pkg-v2", attachment_key=ATTACHMENT_SI, attachment_version=13
        )
        result = self.run_review(
            package_root=self.library, packages=("pkg-v1", "pkg-v2")
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text()
        self.assertIn("    附件版本 = 12", text)
        self.assertIn("    附件版本 = 13", text)

    def test_parent_evidence_mismatch_is_package_mismatch(self):
        variants = (
            ("key", {"item_key": OTHER_ITEM_KEY}, None),
            ("version", {"item_version": 12}, None),
            ("library", {"library_id": OTHER_LIBRARY_ID}, None),
            ("server", {"server_id": OTHER_SERVER_ID}, None),
        )
        for label, changes, attachment in variants:
            with self.subTest(label=label):
                first = f"pkg-base-{label}"
                second = f"pkg-other-{label}"
                self.make_package(first)
                self.make_package(second, **changes)
                result = self.run_review(
                    package_root=self.library,
                    packages=(first, second),
                )
                self.assert_failure(result, 3, "package_mismatch")

    def test_same_attachment_key_is_package_mismatch(self):
        self.make_package("pkg-a", attachment_key=ATTACHMENT_PDF)
        self.make_package("pkg-b", attachment_key=ATTACHMENT_PDF)
        result = self.run_review(
            package_root=self.library, packages=("pkg-a", "pkg-b")
        )
        self.assert_failure(result, 3, "package_mismatch")

    def test_duplicate_attachment_key_with_different_versions(self):
        self.make_package(
            "pkg-c", attachment_key=ATTACHMENT_PDF, attachment_version=12
        )
        self.make_package(
            "pkg-d", attachment_key=ATTACHMENT_PDF, attachment_version=13
        )
        result = self.run_review(
            package_root=self.library, packages=("pkg-c", "pkg-d")
        )
        self.assert_failure(result, 3, "package_mismatch")


class ArgumentValidationTests(RecordReviewCase):
    def test_duplicate_package_names_are_usage_errors(self):
        self.make_package("pkg-dup")
        for names in (("pkg-dup", "pkg-dup"), ("pkg-dup", "PKG-DUP")):
            with self.subTest(names=names):
                result = self.run_review(
                    package_root=self.library, packages=names
                )
                self.assert_failure(result, 2, "usage_error")

    def test_duplicate_names_precede_input_digest(self):
        self.make_package("pkg-dup")
        result = self.run_review(
            digest="0" * 64,
            package_root=self.library,
            packages=("pkg-dup", "PKG-DUP"),
        )
        self.assert_failure(result, 2, "usage_error")

    def test_three_packages_are_usage_errors(self):
        result = self.run_review(
            package_root=self.library, packages=("a", "b", "c")
        )
        self.assert_failure(result, 2, "usage_error")

    def test_package_root_without_package_is_usage_error(self):
        result = self.run_review(package_root=self.library)
        self.assert_failure(result, 2, "usage_error")

    def test_package_without_package_root_is_usage_error(self):
        result = self.run_review(packages=("pkg-any",))
        self.assert_failure(result, 2, "usage_error")

    def test_invalid_digest_forms_are_usage_errors(self):
        self.make_package("pkg-digest")
        forms = (
            "A" * 64,
            "0" * 63,
            "0" * 65,
            "g" * 64,
            "",
            "0" * 64 + "\n",
        )
        for digest in forms:
            with self.subTest(digest=digest):
                result = self.run_review(
                    digest=digest,
                    package_root=self.library,
                    packages=("pkg-digest",),
                )
                self.assert_failure(result, 2, "usage_error")

    def test_record_argument_must_be_an_integer(self):
        result = self.run_review(record="first")
        self.assert_failure(result, 2, "usage_error")

    def test_unknown_option_is_usage_error(self):
        args = self.review_args()
        args.append("--bogus")
        result = _support.run_cli(*args)
        self.assert_failure(result, 2, "usage_error")

    def test_relative_package_root_is_usage_error(self):
        result = self.run_review(
            package_root="relative-library", packages=("pkg",)
        )
        self.assert_failure(result, 2, "usage_error")

    def test_package_name_traversal_is_usage_error(self):
        for name in ("..", "sub/pkg", "pkg\\sub", "", "pkg "):
            with self.subTest(name=name):
                result = self.run_review(
                    package_root=self.library, packages=(name,)
                )
                self.assert_failure(result, 2, "usage_error")

    def test_help_is_available(self):
        result = _support.run_cli("review-record", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        text = result.stdout.decode("utf-8")
        self.assertIn("usage: python -m rla review-record", text)
        self.assertIn("--input-sha256", text)
        self.assertIn("--record", text)
        self.assertIn("--view {review,note}", text)
        self.assertIn("--check", text)
        self.assertIn("--package-root", text)


class InputValidationTests(RecordReviewCase):
    def test_digest_mismatch_is_reported_before_parsing(self):
        self.make_package("pkg-digest")
        result = self.run_review(
            digest="0" * 64,
            package_root=self.library,
            packages=("pkg-digest",),
        )
        self.assert_failure(result, 3, "input_digest_mismatch")

    def test_reordered_export_reports_digest_mismatch(self):
        reordered = (
            json.dumps(
                list(reversed(RECORDS)), ensure_ascii=False, indent=2
            )
            + "\n"
        ).encode("utf-8")
        self.export.write_bytes(reordered)
        result = self.run_review()
        self.assert_failure(result, 3, "input_digest_mismatch")

    def test_record_out_of_range_is_reported(self):
        for index in (-1, 3, 1000000):
            with self.subTest(index=index):
                result = self.run_review(record=index)
                self.assert_failure(result, 3, "record_out_of_range")

    def test_missing_input_is_unreadable(self):
        result = self.run_review(input_name="missing.json")
        self.assert_failure(result, 3, "input_unreadable")

    def test_invalid_json_is_reported(self):
        broken = b"{not json"
        (self.root / "broken.json").write_bytes(broken)
        result = self.run_review(
            input_name="broken.json", digest=sha256(broken)
        )
        self.assert_failure(result, 3, "invalid_json")

    def test_non_array_root_is_invalid_export(self):
        value = b'{"records": []}\n'
        (self.root / "object.json").write_bytes(value)
        result = self.run_review(
            input_name="object.json", digest=sha256(value)
        )
        self.assert_failure(result, 3, "invalid_export")

    def test_too_many_records_is_reported(self):
        value = json.dumps([{}] * 1001).encode("utf-8")
        (self.root / "many.json").write_bytes(value)
        result = self.run_review(
            input_name="many.json", digest=sha256(value)
        )
        self.assert_failure(result, 3, "too_many_records")

    def test_input_checks_precede_any_package_access(self):
        self.make_package("pkg-order")
        with mock.patch.object(
            ai,
            "verify_for_review",
            side_effect=AssertionError("package read before input checks"),
        ):
            code, stderr, stdout = self.run_in_process(
                digest="0" * 64,
                package_root=self.library,
                packages=("pkg-order",),
            )
            self.assertEqual(code, 3)
            self.assertEqual(stderr, "input_digest_mismatch\n")
            self.assertEqual(stdout, b"")
            code, stderr, stdout = self.run_in_process(
                record=3,
                package_root=self.library,
                packages=("pkg-order",),
            )
            self.assertEqual(code, 3)
            self.assertEqual(stderr, "record_out_of_range\n")
            self.assertEqual(stdout, b"")


class PackageEvidenceTests(RecordReviewCase):
    def test_missing_package_is_unverified(self):
        result = self.run_review(
            package_root=self.library, packages=("pkg-missing",)
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_missing_package_root_is_unverified(self):
        result = self.run_review(
            package_root=self.base / "missing-root",
            packages=("pkg-any",),
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_package_root_that_is_a_file_is_unverified(self):
        path = self.base / "not-a-directory"
        path.write_bytes(b"x")
        result = self.run_review(
            package_root=path, packages=("pkg-any",)
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_missing_receipt_is_unverified(self):
        package = self.make_package("pkg-no-receipt")
        (package["path"] / "receipt.json").unlink()
        result = self.run_review(
            package_root=self.library, packages=("pkg-no-receipt",)
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_missing_intent_is_unverified(self):
        package = self.make_package("pkg-no-intent")
        (package["path"] / "intent.json").unlink()
        result = self.run_review(
            package_root=self.library, packages=("pkg-no-intent",)
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_tampered_receipt_is_unverified(self):
        package = self.make_package("pkg-bad-receipt")
        (package["path"] / "receipt.json").write_bytes(b"{}\n")
        result = self.run_review(
            package_root=self.library, packages=("pkg-bad-receipt",)
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_changed_copy_is_unverified(self):
        for directory in ("attachment", "backup", "restore"):
            with self.subTest(directory=directory):
                name = f"pkg-changed-{directory}"
                package = self.make_package(name)
                target = (
                    package["path"] / directory / package["source"].name
                )
                before = target.read_bytes()
                target.write_bytes(before[:-1] + bytes([before[-1] ^ 0x01]))
                result = self.run_review(
                    package_root=self.library, packages=(name,)
                )
                self.assert_failure(result, 3, "package_unverified")

    def test_extra_file_is_unverified(self):
        package = self.make_package("pkg-extra")
        (package["path"] / "extra.txt").write_bytes(b"extra")
        result = self.run_review(
            package_root=self.library, packages=("pkg-extra",)
        )
        self.assert_failure(result, 3, "package_unverified")

    def test_failed_verification_never_creates_output(self):
        package = self.make_package("pkg-guard")
        (package["path"] / "receipt.json").unlink()
        before = tree_snapshot(self.library)
        result = self.run_review(
            package_root=self.library, packages=("pkg-guard",)
        )
        self.assert_failure(result, 3, "package_unverified")
        self.assertEqual(tree_snapshot(self.library), before)


class OutputSafetyTests(RecordReviewCase):
    def test_output_same_as_input_is_output_error(self):
        result = self.run_review(output="EXPORT.JSON")
        self.assert_failure(result, 4, "output_error")
        self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_existing_output_is_preserved(self):
        target = self.root / "review.md"
        target.write_bytes(b"existing review\n")
        result = self.run_review()
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(target.read_bytes(), b"existing review\n")

    def test_output_directory_is_output_error(self):
        (self.root / "review.md").mkdir()
        result = self.run_review()
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertTrue((self.root / "review.md").is_dir())

    def test_invalid_output_name_is_usage_error(self):
        result = self.run_review(output="sub\\review.md")
        self.assert_failure(result, 2, "usage_error")

    def test_report_root_equal_to_package_is_usage_error(self):
        package = self.make_package("pkg-root", source_name="export.json")
        before = tree_snapshot(self.library)
        result = self.run_review(
            root=package["path"],
            package_root=self.library,
            packages=("pkg-root",),
        )
        self.assert_failure(result, 2, "usage_error")
        self.assertFalse((package["path"] / "review.md").exists())
        self.assertEqual(tree_snapshot(self.library), before)

    def test_report_root_inside_package_is_usage_error(self):
        package = self.make_package(
            "pkg-inside",
            payload=EXPORT_BYTES,
            source_name="export.json",
        )
        attachment = package["path"] / "attachment"
        result = self.run_review(
            root=attachment,
            package_root=self.library,
            packages=("pkg-inside",),
        )
        self.assert_failure(result, 2, "usage_error")
        self.assertFalse((attachment / "review.md").exists())

    def test_aliased_report_root_inside_package_is_usage_error(self):
        package = self.make_package(
            "pkg-alias",
            payload=EXPORT_BYTES,
            source_name="export.json",
        )
        attachment = package["path"] / "attachment"
        alias = short_path(attachment)
        if os.path.normcase(alias) == os.path.normcase(str(attachment)):
            self.skipTest("8.3 directory aliases are unavailable")
        before = tree_snapshot(self.library)
        result = self.run_review(
            root=alias,
            package_root=self.library,
            packages=("pkg-alias",),
        )
        self.assert_failure(result, 2, "usage_error")
        self.assertFalse((attachment / "review.md").exists())
        self.assertEqual(tree_snapshot(self.library), before)

    def test_containment_uses_component_boundaries(self):
        self.assertTrue(review._inside("E:\\lib\\pkg\\sub", "E:\\lib\\pkg"))
        self.assertTrue(review._inside("E:\\LIB\\PKG\\sub", "e:\\lib\\pkg"))
        self.assertTrue(review._inside("E:\\lib\\pkg", "E:\\lib\\pkg"))
        self.assertFalse(
            review._inside("E:\\lib\\pkg-other\\sub", "E:\\lib\\pkg")
        )
        self.assertFalse(
            review._inside("E:\\lib\\pkg2", "E:\\lib\\pkg")
        )

    def test_different_volume_is_never_nested(self):
        self.assertFalse(review._inside("Z:\\pkg\\sub", "E:\\lib\\pkg"))
        self.assertFalse(review._inside("E:\\lib\\pkg", "Z:\\pkg"))

    def test_unresolvable_directory_maps_to_usage_error(self):
        with self.assertRaises(_files.PathUsageError):
            review._real_identity(str(self.base / "missing-alias"))


class SafetyTests(RecordReviewCase):
    def test_unselected_records_and_group_analysis_do_not_leak(self):
        result = self.run_review(record=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text()
        for marker in (
            "SENTINEL-B",
            "SENTINEL-C",
            "sentinel.shared",
            "beta-2026",
            "gamma-2026",
            "同 DOI 文本",
            "同显式引用键",
            "## 重复线索",
        ):
            self.assertNotIn(marker, text)

    def test_dynamic_values_stay_inside_single_line_literals(self):
        special = [
            {
                "id": 1,
                "title": (
                    "line\nbreak \u202e ](https://evil.invalid) "
                    "<b>x</b>"
                ),
                "DOI": "10.1000/special",
            },
            {},
        ]
        payload = (
            json.dumps(special, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        (self.root / "special.json").write_bytes(payload)
        result = self.run_review(
            input_name="special.json", digest=sha256(payload)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text()
        self.assertNotIn("\u202e", text)
        self.assertIn("\\u202e", text)
        title_lines = [
            line
            for line in text.splitlines()
            if line.startswith("    title = ")
        ]
        self.assertEqual(len(title_lines), 1)
        self.assertIn("\\n", title_lines[0])
        self.assertIn("<b>x</b>", title_lines[0])
        self.assertTrue(title_lines[0].startswith('    title = "'))
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("special.json", text)
        self.assertNotIn("review.md", text)
        self.assertNotIn("https://evil.invalid)", text.splitlines()[-1])

    def test_package_tree_is_unchanged_after_two_package_success(self):
        self.make_package("pkg-safe-a", attachment_key=ATTACHMENT_PDF)
        self.make_package("pkg-safe-b", attachment_key=ATTACHMENT_SI)
        before = tree_snapshot(self.library)
        result = self.run_review(
            package_root=self.library,
            packages=("pkg-safe-a", "pkg-safe-b"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(tree_snapshot(self.library), before)


class ReviewViewCompatibilityTests(RecordReviewCase):
    def test_default_view_matches_dev4_bytes(self):
        result = self.run_review()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(
            (self.root / "review.md").read_bytes(),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )

    def test_explicit_review_view_matches_dev4_bytes(self):
        result = self.run_review(view="review", output="explicit.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(
            (self.root / "explicit.md").read_bytes(),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )

    def test_review_renderer_matches_dev4_bytes(self):
        records = _csl_intake.parse_export(EXPORT_BYTES)
        self.assertEqual(
            review.render_report(EXPORT_BYTES, records, 0, []),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )
        self.assertEqual(review.REPORT_VERSION, "rla-record-review-v1")


class NoteViewTests(RecordReviewCase):
    def test_note_zero_packages_exact_bytes(self):
        result = self.run_review(view="note", output="note.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        payload = (self.root / "note.md").read_bytes()
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertEqual(
            payload, legacy_note_bytes(self.digest, len(EXPORT_BYTES))
        )

    def test_note_section_order_and_priority(self):
        result = self.run_review(view="note", output="note.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text("note.md")
        self.assertTrue(text.startswith("# RLA 生成文献笔记\n"))
        self.assertIn("- 笔记版本 rla-generated-note-v1", text)
        self.assertIn(NOTE_DERIVATION, text)
        self.assertTrue(text.endswith(NOTE_END_LINE + "\n"))
        self.assertLess(text.index("## 书目信息"), text.index("## 附件包"))
        self.assertLess(text.index("## 附件包"), text.index("## 出处"))
        self.assertLess(text.index("    题名 = "), text.index("    作者 = "))
        self.assertLess(text.index("    作者 = "), text.index("    日期 = "))
        self.assertLess(text.index("    日期 = "), text.index("    导出 id = "))
        self.assertIn("    实时条目身份 = 未知（未核查）", text)
        self.assertEqual(
            text.count("实时条目身份 = 未知（未核查）"), 1
        )
        for label in (
            "题名",
            "作者",
            "日期",
            "导出 id",
            "citation-key",
            "type",
            "DOI",
            "URL",
        ):
            matches = [
                line
                for line in text.splitlines()
                if line.startswith(f"    {label} = ")
            ]
            self.assertEqual(len(matches), 1, label)

    def test_note_is_deterministic(self):
        first = self.run_review(view="note", output="first.md")
        second = self.run_review(view="note", output="second.md")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(
            (self.root / "first.md").read_bytes(),
            (self.root / "second.md").read_bytes(),
        )

    def test_note_single_package_reuses_review_evidence(self):
        package = self.make_package("pkg-note")
        result = self.run_review(
            view="note",
            output="note.md",
            package_root=self.library,
            packages=("pkg-note",),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        text = self.report_text("note.md")
        projection = ai.verify_for_review(str(self.library), "pkg-note")
        evidence = "\n".join(review._package_lines(1, projection))
        self.assertIn(evidence, text)
        self.assertIn(CORRESPONDENCE, text)
        self.assertNotIn("未指定附件包。", text)
        for line in evidence.splitlines():
            if line and not line.startswith("### "):
                self.assertTrue(line.startswith("    "), line)
        self.assertNotIn(str(self.library), text)
        self.assertNotIn(str(package["path"]), text)
        self.assertNotIn(package["source"].name, text)
        self.assertNotIn(str(self.base), text)
        self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_note_two_packages_follow_caller_order(self):
        self.make_package(
            "pkg-pdf", role="pdf", attachment_key=ATTACHMENT_PDF
        )
        self.make_package(
            "pkg-si", role="si", attachment_key=ATTACHMENT_SI
        )
        first = self.run_review(
            view="note",
            output="first.md",
            package_root=self.library,
            packages=("pkg-pdf", "pkg-si"),
        )
        second = self.run_review(
            view="note",
            output="second.md",
            package_root=self.library,
            packages=("pkg-pdf", "pkg-si"),
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        text = self.report_text("first.md")
        self.assertEqual(
            (self.root / "first.md").read_bytes(),
            (self.root / "second.md").read_bytes(),
        )
        self.assertIn("### 包 1", text)
        self.assertIn("### 包 2", text)
        self.assertLess(
            text.index('    包名 = "pkg-pdf"'),
            text.index('    包名 = "pkg-si"'),
        )
        self.assertEqual(text.count(CORRESPONDENCE), 1)

        reversed_result = self.run_review(
            view="note",
            output="reversed.md",
            package_root=self.library,
            packages=("pkg-si", "pkg-pdf"),
        )
        self.assertEqual(reversed_result.returncode, 0, reversed_result.stderr)
        reversed_text = self.report_text("reversed.md")
        self.assertLess(
            reversed_text.index('    包名 = "pkg-si"'),
            reversed_text.index('    包名 = "pkg-pdf"'),
        )
        self.assertNotEqual(
            (self.root / "first.md").read_bytes(),
            (self.root / "reversed.md").read_bytes(),
        )

    def test_note_injected_fields_and_unselected_records_do_not_leak(self):
        special = [
            {
                "id": 5,
                "title": (
                    "SENTINEL-NOTE\n\u202e ](https://evil.invalid) <b>x</b>"
                ),
                "author": [
                    {"family": "First", "given": "A"},
                    {"literal": "Second"},
                ],
                "issued": {"date-parts": [[2025, 3]]},
                "note": "SECRET-NOTE-VALUE",
                "attachments": ["C:\\private\\paper.pdf"],
                "extra": "SECRET-EXTRA-VALUE",
            },
            {
                "id": "unselected-id",
                "title": "UNSELECTED-SENTINEL-TITLE",
            },
        ]
        payload = (
            json.dumps(special, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        (self.root / "special.json").write_bytes(payload)
        result = self.run_review(
            view="note",
            input_name="special.json",
            digest=sha256(payload),
            output="note.md",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.report_text("note.md")
        for hidden in (
            "SECRET-NOTE-VALUE",
            "SECRET-EXTRA-VALUE",
            "C:\\private",
            "paper.pdf",
            "UNSELECTED-SENTINEL-TITLE",
            "unselected-id",
            "note\"",
            "attachments",
            "extra",
        ):
            self.assertNotIn(hidden, text)
        self.assertIn("SENTINEL-NOTE", text)
        self.assertNotIn("\u202e", text)
        self.assertIn("\\u202e", text)
        self.assertEqual(
            '    作者 = [{"family": "First", "given": "A"}, '
            '{"literal": "Second"}]',
            next(
                line
                for line in text.splitlines()
                if line.startswith("    作者 = ")
            ),
        )
        self.assertIn("    日期 = [2025, 3]", text)
        title_lines = [
            line
            for line in text.splitlines()
            if line.startswith("    题名 = ")
        ]
        self.assertEqual(len(title_lines), 1)
        self.assertIn("\\n", title_lines[0])
        self.assertTrue(title_lines[0].startswith('    题名 = "'))
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("special.json", text)
        self.assertNotIn("note.md", text)
        self.assertNotIn("同 DOI 文本", text)
        self.assertNotIn("## 重复线索", text)

    def test_note_reports_missing_and_review_observations(self):
        records = [{}, {"author": "not-a-list"}]
        payload = json.dumps(records, ensure_ascii=False).encode("utf-8")
        (self.root / "observations.json").write_bytes(payload)
        digest = sha256(payload)

        first = self.run_review(
            view="note",
            input_name="observations.json",
            digest=digest,
            record=0,
            output="first.md",
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        first_text = self.report_text("first.md")
        for label in (
            "题名",
            "作者",
            "日期",
            "导出 id",
            "citation-key",
            "type",
            "DOI",
            "URL",
        ):
            self.assertIn(f"    {label} = 未提供", first_text)

        second = self.run_review(
            view="note",
            input_name="observations.json",
            digest=digest,
            record=1,
            output="second.md",
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        second_text = self.report_text("second.md")
        self.assertIn("    作者 = 需复核", second_text)
        self.assertIn("    题名 = 未提供", second_text)


class CheckModeTests(RecordReviewCase):
    def generate_review(self, **kwargs):
        result = self.run_review(**kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        return result

    def test_check_matches_generated_review_read_only(self):
        self.generate_review()
        before_root = tree_snapshot(self.root)
        before_library = tree_snapshot(self.library)
        result = self.run_review(output=None, check="review.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"match\n")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(tree_snapshot(self.root), before_root)
        self.assertEqual(tree_snapshot(self.library), before_library)
        self.assertEqual(
            (self.root / "review.md").read_bytes(),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )

    def test_check_matches_generated_note(self):
        self.generate_review(view="note", output="note.md")
        before = tree_snapshot(self.root)
        result = self.run_review(
            view="note", output=None, check="note.md"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"match\n")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(tree_snapshot(self.root), before)

    def test_check_with_packages_verifies_the_same_evidence(self):
        self.make_package("pkg-check")
        self.generate_review(
            package_root=self.library, packages=("pkg-check",)
        )
        before_library = tree_snapshot(self.library)
        result = self.run_review(
            output=None,
            check="review.md",
            package_root=self.library,
            packages=("pkg-check",),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"match\n")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(tree_snapshot(self.library), before_library)

    def test_check_reverifies_packages_before_the_candidate(self):
        package = self.make_package("pkg-check-tamper")
        self.generate_review(
            package_root=self.library, packages=("pkg-check-tamper",)
        )
        (package["path"] / "receipt.json").unlink()
        with mock.patch.object(
            _files,
            "read_candidate",
            side_effect=AssertionError("candidate read before packages"),
        ):
            code, stderr, stdout = self.run_in_process(
                output=None,
                check="review.md",
                package_root=self.library,
                packages=("pkg-check-tamper",),
            )
        self.assertEqual(code, 3)
        self.assertEqual(stderr, "package_unverified\n")
        self.assertEqual(stdout, b"")

    def test_check_mismatch_variants(self):
        self.generate_review()
        expected = (self.root / "review.md").read_bytes()
        midpoint = len(expected) // 2
        variants = {
            "same_length": (
                expected[:midpoint]
                + bytes([expected[midpoint] ^ 0x01])
                + expected[midpoint + 1 :]
            ),
            "longer": expected + b"extra",
            "shorter": expected[:-1],
            "empty": b"",
        }
        for label, value in variants.items():
            with self.subTest(label=label):
                (self.root / "review.md").write_bytes(value)
                before = tree_snapshot(self.root)
                result = self.run_review(output=None, check="review.md")
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"candidate_mismatch\n")
                self.assertEqual(tree_snapshot(self.root), before)

    def test_check_large_legitimate_output_over_one_mib(self):
        title = "A" * 1_048_500
        payload = json.dumps(
            [{"title": title}], ensure_ascii=False
        ).encode("utf-8")
        self.assertLessEqual(len(payload), _files.MAX_INPUT_BYTES)
        (self.root / "large.json").write_bytes(payload)
        digest = sha256(payload)

        generated = self.run_review(
            view="note",
            input_name="large.json",
            digest=digest,
            output="large.md",
        )
        self.assertEqual(generated.returncode, 0, generated.stderr)
        expected = (self.root / "large.md").read_bytes()
        self.assertGreater(len(expected), _files.MAX_INPUT_BYTES)
        self.assertTrue(
            expected.endswith((NOTE_END_LINE + "\n").encode("utf-8"))
        )

        result = self.run_review(
            view="note",
            input_name="large.json",
            digest=digest,
            output=None,
            check="large.md",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"match\n")
        self.assertEqual(result.stderr, b"")

        (self.root / "large.md").write_bytes(expected + b"x")
        result = self.run_review(
            view="note",
            input_name="large.json",
            digest=digest,
            output=None,
            check="large.md",
        )
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(result.stderr, b"candidate_mismatch\n")

    def test_candidate_read_is_bounded_by_expected_length_plus_one(self):
        data = b"abcdefghij" * 300_000
        (self.root / "candidate.bin").write_bytes(data)
        previous = os.getcwd()
        os.chdir(self.root)
        try:
            self.assertEqual(
                _files.read_candidate("candidate.bin", 0), data[:1]
            )
            self.assertEqual(
                _files.read_candidate("candidate.bin", 9), data[:10]
            )
            self.assertEqual(
                _files.read_candidate("candidate.bin", len(data)), data
            )
        finally:
            os.chdir(previous)

    def test_candidate_handle_change_after_read_is_unreadable(self):
        (self.root / "candidate.bin").write_bytes(b"expected bytes")
        previous = os.getcwd()
        os.chdir(self.root)
        try:
            with mock.patch.object(
                _files.os.path, "samestat", side_effect=[True, False]
            ):
                with self.assertRaises(_files.InputUnreadable):
                    _files.read_candidate("candidate.bin", 14)
        finally:
            os.chdir(previous)


class CheckSafetyTests(RecordReviewCase):
    def assert_check_failure(self, result, code: int, diagnostic: str) -> None:
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(
            result.stderr, (diagnostic + "\n").encode("utf-8")
        )

    def test_missing_candidate_is_unreadable(self):
        before = tree_snapshot(self.root)
        result = self.run_review(output=None, check="review.md")
        self.assert_check_failure(result, 3, "candidate_unreadable")
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertFalse((self.root / "review.md").exists())
        self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_directory_candidate_is_unreadable(self):
        (self.root / "review.md").mkdir()
        result = self.run_review(output=None, check="review.md")
        self.assert_check_failure(result, 3, "candidate_unreadable")
        self.assertTrue((self.root / "review.md").is_dir())

    def test_symlink_candidate_is_unreadable_if_supported(self):
        target = self.root / "target.md"
        target.write_bytes(
            legacy_review_bytes(self.digest, len(EXPORT_BYTES))
        )
        link = self.root / "link.md"
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")
        result = self.run_review(output=None, check="link.md")
        self.assert_check_failure(result, 3, "candidate_unreadable")
        self.assertTrue(link.is_symlink())
        self.assertEqual(
            target.read_bytes(),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )

    def test_hardlinked_candidate_is_unreadable(self):
        generated = self.run_review()
        self.assertEqual(generated.returncode, 0, generated.stderr)
        hardlink = self.root / "hard.md"
        try:
            os.link(self.root / "review.md", hardlink)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        before = tree_snapshot(self.root)
        result = self.run_review(output=None, check="hard.md")
        self.assert_check_failure(result, 3, "candidate_unreadable")
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(
            (self.root / "review.md").read_bytes(),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )

    def test_check_name_equal_to_input_is_usage_error(self):
        for name in ("export.json", "EXPORT.JSON"):
            with self.subTest(name=name):
                result = self.run_review(output=None, check=name)
                self.assert_check_failure(result, 2, "usage_error")
                self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_short_name_alias_of_input_is_usage_error(self):
        alias = Path(short_path(self.export)).name
        if os.path.normcase(alias) == os.path.normcase(self.export.name):
            self.skipTest("8.3 file aliases are unavailable")
        before = tree_snapshot(self.root)
        result = self.run_review(output=None, check=alias)
        self.assert_check_failure(result, 2, "usage_error")
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_check_name_must_be_a_safe_child_name(self):
        for name in (
            "..",
            "sub/review.md",
            "sub\\review.md",
            "review.md ",
            "CON",
            "",
        ):
            with self.subTest(name=name):
                result = self.run_review(output=None, check=name)
                self.assert_check_failure(result, 2, "usage_error")
                self.assertEqual(self.export.read_bytes(), EXPORT_BYTES)

    def test_check_requires_exactly_one_delivery_mode(self):
        both = _support.run_cli(
            *self.review_args(output="a.md", check="b.md")
        )
        self.assert_check_failure(both, 2, "usage_error")
        neither = _support.run_cli(
            *self.review_args(output=None, check=None)
        )
        self.assert_check_failure(neither, 2, "usage_error")
        self.assertFalse((self.root / "a.md").exists())
        self.assertFalse((self.root / "b.md").exists())

    def test_unknown_view_is_usage_error(self):
        result = self.run_review(view="draft")
        self.assert_check_failure(result, 2, "usage_error")
        self.assertFalse((self.root / "review.md").exists())

    def test_prior_provenance_is_verified_before_candidate_read(self):
        with mock.patch.object(
            _files,
            "read_candidate",
            side_effect=AssertionError("candidate read too early"),
        ):
            code, stderr, stdout = self.run_in_process(
                digest="0" * 64, output=None, check="review.md"
            )
            self.assertEqual((code, stderr, stdout), (
                3,
                "input_digest_mismatch\n",
                b"",
            ))
            code, stderr, stdout = self.run_in_process(
                record=3, output=None, check="review.md"
            )
            self.assertEqual((code, stderr, stdout), (
                3,
                "record_out_of_range\n",
                b"",
            ))

    def test_stdout_failure_is_output_error_without_partial_file(self):
        generated = self.run_review()
        self.assertEqual(generated.returncode, 0, generated.stderr)
        before = tree_snapshot(self.root)
        code, stderr, stdout = self.run_in_process(
            output=None, check="review.md", stdout_failure=True
        )
        self.assertEqual(code, 4)
        self.assertEqual(stderr, "output_error\n")
        self.assertEqual(stdout, b"")
        self.assertEqual(tree_snapshot(self.root), before)

    def test_failed_check_recovers_with_the_correct_candidate(self):
        result = self.run_review(output=None, check="review.md")
        self.assert_check_failure(result, 3, "candidate_unreadable")
        generated = self.run_review()
        self.assertEqual(generated.returncode, 0, generated.stderr)
        result = self.run_review(output=None, check="review.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"match\n")


class OutputRecoveryTests(RecordReviewCase):
    def test_existing_output_is_preserved_and_a_new_name_recovers(self):
        target = self.root / "review.md"
        target.write_bytes(b"existing review\n")
        result = self.run_review()
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(target.read_bytes(), b"existing review\n")

        retry = self.run_review(output="review-2.md")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(
            (self.root / "review-2.md").read_bytes(),
            legacy_review_bytes(self.digest, len(EXPORT_BYTES)),
        )
        self.assertEqual(target.read_bytes(), b"existing review\n")

    def test_short_write_leaves_partial_bytes_then_check_and_new_name(self):
        real_open = _files._open_xb

        class ShortWrite:
            def __init__(self, stream):
                self.stream = stream

            def write(self, payload):
                return self.stream.write(payload[:17])

            def close(self):
                self.stream.close()

        with mock.patch.object(
            _files, "_open_xb", lambda name: ShortWrite(real_open(name))
        ):
            code, stderr, stdout = self.run_in_process()
        self.assertEqual(code, 4)
        self.assertEqual(
            stderr, "output_error\npartial_output_possible\n"
        )
        self.assertEqual(stdout, b"")

        expected = legacy_review_bytes(self.digest, len(EXPORT_BYTES))
        partial = self.root / "review.md"
        self.assertEqual(partial.read_bytes(), expected[:17])
        self.assertNotEqual(partial.read_bytes(), expected)

        checked = self.run_review(output=None, check="review.md")
        self.assertEqual(checked.returncode, 3, checked.stderr)
        self.assertEqual(checked.stdout, b"")
        self.assertEqual(checked.stderr, b"candidate_mismatch\n")
        self.assertEqual(partial.read_bytes(), expected[:17])

        retry = self.run_review(output="review-2.md")
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(
            (self.root / "review-2.md").read_bytes(), expected
        )
        self.assertEqual(partial.read_bytes(), expected[:17])

    def test_write_failure_before_create_has_no_partial_hint(self):
        with mock.patch.object(
            _files,
            "write_output",
            side_effect=_files.OutputFailure(created=False),
        ):
            code, stderr, stdout = self.run_in_process()
        self.assertEqual(code, 4)
        self.assertEqual(stderr, "output_error\n")
        self.assertEqual(stdout, b"")
        self.assertFalse((self.root / "review.md").exists())


class CompatibilityTests(RecordReviewCase):
    def test_csl_report_bytes_are_unchanged(self):
        records = _csl_intake.parse_export(EXPORT_BYTES)
        expected = legacy_csl_report(EXPORT_BYTES, records)
        self.assertEqual(
            _csl_intake.render_report(EXPORT_BYTES, records), expected
        )

        result = _support.run_cli(
            "csl-report",
            "--root",
            str(self.root),
            "--input",
            "export.json",
            "--output",
            "csl.md",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(
            (self.root / "csl.md").read_bytes(), expected
        )

    def test_root_audit_entry_still_works(self):
        manifest = {
            "kind": "synthetic_manifest",
            "schema_version": 1,
            "manifest_id": "record-review-compat",
            "records": [],
        }
        (self.root / "manifest.json").write_bytes(
            json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        )
        result = _support.run_cli(
            "--root",
            str(self.root),
            "--input",
            "manifest.json",
            "--format",
            "json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(value["kind"], "audit_summary")
        self.assertEqual(value["status"], "complete")


if __name__ == "__main__":
    unittest.main()
