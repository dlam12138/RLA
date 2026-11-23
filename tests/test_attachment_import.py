"""Synthetic-only tests for the single-attachment import gateway.

Every test uses temporary directories, synthetic bytes, and a fake local
client. No test reads a real Zotero library, user profile, attachment, note,
or the read-only reference tree, and no test touches the Git index.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import _support

from rla import _attachment_import as ai

SERVER_ID = "synthetic-server-001"
ITEM_KEY = "ITEMKEY001"
ATTACHMENT_KEY = "ATTACHKEY01"
SOURCE_BYTES = "合成附件样本 attachment bytes\n".encode("utf-8")

_UNSET = object()


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonical(value) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


class _ShortWriteStream:
    """Delegate one exclusive file stream but accept only half of one write."""

    def __init__(self, stream) -> None:
        self._stream = stream
        self._truncated = False

    def write(self, payload: bytes) -> int:
        if self._truncated or len(payload) < 2:
            return self._stream.write(payload)
        self._truncated = True
        piece = payload[: len(payload) // 2]
        self._stream.write(piece)
        return len(piece)

    def flush(self) -> None:
        self._stream.flush()

    def fileno(self) -> int:
        return self._stream.fileno()

    def close(self) -> None:
        self._stream.close()


class FakeClient:
    """A local, deterministic stand-in for the read-only Zotero client."""

    def __init__(self, source, *, link_mode: str = "imported_file") -> None:
        self.location = Path(source).as_uri()
        self.relation = {
            "api_version": 3,
            "host": "127.0.0.1",
            "port": 23119,
            "server_id": SERVER_ID,
            "library": {"type": "user", "id": 7},
            "item": {
                "key": ITEM_KEY,
                "version": 11,
                "item_type": "journalArticle",
            },
            "attachment": {
                "key": ATTACHMENT_KEY,
                "version": 12,
                "parent_key": ITEM_KEY,
                "link_mode": link_mode,
                "content_type": "application/pdf",
            },
        }
        self.inspect_calls = []
        self.location_calls = []
        self.inspect_hook = None
        self.location_hook = None
        self.inspect_error = None
        self.location_error = None

    def inspect(self, server_id, item_key, attachment_key):
        index = len(self.inspect_calls)
        self.inspect_calls.append((server_id, item_key, attachment_key))
        if self.inspect_error is not None:
            raise self.inspect_error
        value = copy.deepcopy(self.relation)
        if self.inspect_hook is not None:
            replacement = self.inspect_hook(index, value)
            if replacement is not None:
                value = replacement
        return value

    def file_location(self, server_id, attachment_key):
        index = len(self.location_calls)
        self.location_calls.append((server_id, attachment_key))
        if self.location_error is not None:
            raise self.location_error
        value = self.location
        if self.location_hook is not None:
            replacement = self.location_hook(index, value)
            if replacement is not None:
                value = replacement
        return value


def tree_snapshot(root: Path) -> dict:
    """Capture names, types, sizes, modes, mtimes, and bytes under a root."""

    result: dict[str, tuple] = {}
    if not os.path.lexists(root):
        return result
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        if current_path != root:
            relative = current_path.relative_to(root).as_posix()
            info = os.lstat(current_path)
            result[relative + "/"] = (
                "dir",
                int(info.st_mode),
                int(info.st_mtime_ns),
            )
        for name in sorted(filenames):
            path = current_path / name
            relative = path.relative_to(root).as_posix()
            info = os.lstat(path)
            if stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                result[relative] = (
                    "file",
                    int(info.st_mode),
                    int(info.st_size),
                    int(info.st_mtime_ns),
                    sha256(path.read_bytes()),
                )
            else:
                result[relative] = ("other", int(info.st_mode))
        for name in sorted(directories):
            path = current_path / name
            relative = path.relative_to(root).as_posix()
            if os.path.islink(path):
                info = os.lstat(path)
                result[relative + "/"] = ("link", int(info.st_mode))
    return result


class AttachmentImportCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="rla-attachment-import-")
        self.root = Path(self._temp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()
        self.source = self.inbox / "paper one.pdf"
        self.source.write_bytes(SOURCE_BYTES)

    def tearDown(self):
        self._temp.cleanup()

    # -- helpers ---------------------------------------------------------

    def client(self, *, link_mode: str = "imported_file") -> FakeClient:
        return FakeClient(self.source, link_mode=link_mode)

    @staticmethod
    def _path_argument(value):
        return str(value) if isinstance(value, Path) else value

    def freeze(
        self,
        client,
        source=_UNSET,
        output_root=_UNSET,
        *,
        name: str = "pkg-001",
        role: str = "pdf",
        server_id=SERVER_ID,
        item_key=ITEM_KEY,
        attachment_key=ATTACHMENT_KEY,
    ):
        source_value = self.source if source is _UNSET else source
        root_value = self.out if output_root is _UNSET else output_root
        return ai.freeze(
            client,
            server_id,
            item_key,
            attachment_key,
            self._path_argument(source_value),
            self._path_argument(root_value),
            name,
            role,
        )

    def apply(
        self,
        client,
        approval,
        source=_UNSET,
        output_root=_UNSET,
        *,
        name: str = "pkg-001",
        role: str = "pdf",
        server_id=SERVER_ID,
        item_key=ITEM_KEY,
        attachment_key=ATTACHMENT_KEY,
    ):
        source_value = self.source if source is _UNSET else source
        root_value = self.out if output_root is _UNSET else output_root
        return ai.apply(
            client,
            server_id,
            item_key,
            attachment_key,
            self._path_argument(source_value),
            self._path_argument(root_value),
            name,
            role,
            approval,
        )

    def package(self, output_root=None, name: str = "pkg-001") -> Path:
        root = output_root if output_root is not None else self.out
        return Path(root) / name

    def make_complete(
        self,
        *,
        name: str = "pkg-001",
        role: str = "pdf",
        output_name: str = "out",
        client=None,
        source=None,
        payload: bytes = SOURCE_BYTES,
    ):
        source = source if source is not None else self.source
        out = self.root / output_name
        out.mkdir(exist_ok=True)
        source.write_bytes(payload)
        if client is None:
            client = FakeClient(source)
        plan = self.freeze(client, source, out, name=name, role=role)
        result = self.apply(
            client,
            plan["plan_sha256"],
            source,
            out,
            name=name,
            role=role,
        )
        return client, out, source, name, plan, result

    def assert_failure(
        self, code: str, function, *args, **kwargs
    ) -> ai.ImportFailure:
        with self.assertRaises(ai.ImportFailure) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    @staticmethod
    def canonical_root(output_root) -> str:
        return ai._normalize_absolute(
            str(output_root), allow_root=True, code="usage_error"
        )

    @classmethod
    def canonical_package_path(cls, output_root, name: str = "pkg-001") -> str:
        return ai._path_module().join(cls.canonical_root(output_root), name)

    def rewrite_plan(self, output_root, name: str, mutate) -> str:
        """Rewrite intent and receipt around one deterministic plan mutation."""

        package = Path(output_root) / name
        intent_path = package / ai.INTENT_NAME
        plan = json.loads(intent_path.read_bytes())["plan"]
        mutate(plan)
        digest = sha256(canonical(plan))
        info = os.lstat(package)
        identity = {"dev": int(info.st_dev), "ino": int(info.st_ino)}
        package_path = self.canonical_package_path(output_root, name)
        intent_bytes = canonical(
            ai._intent_record(plan, digest, digest, package_path, identity)
        )
        intent_path.write_bytes(intent_bytes)
        (package / ai.RECEIPT_NAME).write_bytes(
            canonical(
                ai._receipt_record(
                    plan, digest, digest, package_path, identity, intent_bytes
                )
            )
        )
        return digest

    # -- freeze ----------------------------------------------------------

    def test_freeze_returns_deterministic_plan_without_writing(self):
        client = self.client()
        before = tree_snapshot(self.root)
        first = self.freeze(client)
        second = self.freeze(client)

        self.assertEqual(first, second)
        self.assertEqual(set(first), {"kind", "plan_sha256", "plan"})
        self.assertEqual(first["kind"], ai.PLAN_KIND)
        self.assertEqual(first["plan_sha256"], sha256(canonical(first["plan"])))

        plan = first["plan"]
        self.assertEqual(plan["schema_version"], 1)
        self.assertEqual(plan["role"], "pdf")
        self.assertEqual(plan["locator"]["matches_source"], True)
        self.assertEqual(plan["package"]["name"], "pkg-001")
        self.assertEqual(plan["package"]["must_not_exist"], True)
        self.assertTrue(plan["package"]["path"].endswith("pkg-001"))
        self.assertEqual(
            os.path.normcase(plan["package"]["path"]),
            os.path.normcase(str(self.out / "pkg-001")),
        )
        self.assertEqual(plan["library"], {"type": "user", "id": 7})
        self.assertEqual(plan["item"]["version"], 11)
        self.assertEqual(plan["attachment"]["version"], 12)
        self.assertEqual(plan["attachment"]["link_mode"], "imported_file")
        self.assertEqual(plan["source"]["bytes"], len(SOURCE_BYTES))
        self.assertEqual(plan["source"]["sha256"], sha256(SOURCE_BYTES))
        self.assertEqual(plan["layout"]["attachment"], "attachment/paper one.pdf")
        self.assertEqual(plan["layout"]["backup"], "backup/paper one.pdf")
        self.assertEqual(plan["layout"]["restore"], "restore/paper one.pdf")
        self.assertEqual(plan["layout"]["intent"], "intent.json")
        self.assertEqual(plan["layout"]["receipt"], "receipt.json")

        source_info = os.lstat(self.source)
        self.assertEqual(plan["source"]["identity"]["dev"], source_info.st_dev)
        self.assertEqual(plan["source"]["identity"]["ino"], source_info.st_ino)
        self.assertEqual(plan["source"]["identity"]["size"], len(SOURCE_BYTES))
        root_info = os.lstat(self.out)
        self.assertEqual(plan["output_root"]["identity"]["dev"], root_info.st_dev)
        self.assertEqual(plan["output_root"]["identity"]["ino"], root_info.st_ino)
        self.assertEqual(len(client.inspect_calls), 2)
        self.assertEqual(len(client.location_calls), 2)

        self.assertEqual(tree_snapshot(self.root), before)
        self.assertFalse(os.path.lexists(self.package()))

    def test_freeze_admission_uses_no_client_or_file_io(self):
        cases = [
            ("role", {"role": "manuscript"}),
            ("role-type", {"role": None}),
            ("role-unhashable", {"role": []}),
            ("name-empty", {"name": ""}),
            ("name-dot", {"name": "."}),
            ("name-dotdot", {"name": ".."}),
            ("name-separator", {"name": "bad/name"}),
            ("name-backslash", {"name": "bad\\name"}),
            ("name-reserved", {"name": "CON"}),
            ("name-trailing-dot", {"name": "package."}),
            ("server-id-empty", {"server_id": ""}),
            ("server-id-space", {"server_id": "bad id"}),
            ("server-id-type", {"server_id": 12}),
            ("item-key-empty", {"item_key": ""}),
            ("attachment-key-control", {"attachment_key": "bad\x01key"}),
            ("source-relative", {"source": "inbox/paper.pdf"}),
            ("source-trailing-slash", {"source": str(self.source) + "/"}),
            ("source-unc", {"source": "\\\\server\\share\\paper.pdf"}),
            ("source-type", {"source": None}),
            ("root-relative", {"output_root": "out"}),
            ("root-unc", {"output_root": "\\\\server\\share\\out"}),
            ("root-empty", {"output_root": ""}),
            ("root-nul", {"output_root": str(self.out) + "\x00x"}),
        ]
        for label, overrides in cases:
            with self.subTest(label=label):
                client = self.client()
                before = tree_snapshot(self.root)
                with self.assertRaises(ai.ImportFailure) as caught:
                    self.freeze(client, **overrides)
                self.assertEqual(caught.exception.code, "usage_error")
                self.assertFalse(caught.exception.partial)
                self.assertEqual(client.inspect_calls, [])
                self.assertEqual(client.location_calls, [])
                self.assertEqual(tree_snapshot(self.root), before)

        class BareClient:
            pass

        self.assert_failure("usage_error", self.freeze, BareClient())

    def test_freeze_client_protocol_diagnostics(self):
        cases = [
            (
                "inspect-failed",
                lambda c: setattr(c, "inspect_error", RuntimeError("boom")),
                "inspect_failed",
                False,
            ),
            (
                "inspect-not-mapping",
                lambda c: setattr(c, "inspect_hook", lambda index, value: []),
                "inspect_invalid",
                False,
            ),
            (
                "inspect-missing-attachment",
                lambda c: c.relation.pop("attachment"),
                "inspect_invalid",
                False,
            ),
            (
                "api-version",
                lambda c: c.relation.update({"api_version": 2}),
                "unsupported_api",
                False,
            ),
            (
                "api-version-type",
                lambda c: c.relation.update({"api_version": True}),
                "inspect_invalid",
                False,
            ),
            (
                "host",
                lambda c: c.relation.update({"host": "localhost"}),
                "instance_mismatch",
                False,
            ),
            (
                "server-id",
                lambda c: c.relation.update({"server_id": "other-server"}),
                "instance_mismatch",
                False,
            ),
            (
                "port",
                lambda c: c.relation.update({"port": 0}),
                "inspect_invalid",
                False,
            ),
            (
                "library-type",
                lambda c: c.relation["library"].update({"type": "group"}),
                "unsupported_library",
                False,
            ),
            (
                "library-id",
                lambda c: c.relation["library"].update({"id": "seven"}),
                "inspect_invalid",
                False,
            ),
            (
                "item-key",
                lambda c: c.relation["item"].update({"key": "OTHERITEM"}),
                "relationship_mismatch",
                False,
            ),
            (
                "item-version-negative",
                lambda c: c.relation["item"].update({"version": -1}),
                "inspect_invalid",
                False,
            ),
            (
                "item-version-bool",
                lambda c: c.relation["item"].update({"version": True}),
                "inspect_invalid",
                False,
            ),
            (
                "library-id-bool",
                lambda c: c.relation["library"].update({"id": True}),
                "inspect_invalid",
                False,
            ),
            (
                "attachment-key",
                lambda c: c.relation["attachment"].update({"key": "OTHERATT"}),
                "relationship_mismatch",
                False,
            ),
            (
                "parent-key",
                lambda c: c.relation["attachment"].update({"parent_key": "OTHER"}),
                "relationship_mismatch",
                False,
            ),
            (
                "attachment-version",
                lambda c: c.relation["attachment"].update({"version": False}),
                "inspect_invalid",
                False,
            ),
            (
                "linked-url",
                lambda c: c.relation["attachment"].update({"link_mode": "linked_url"}),
                "linked_url_rejected",
                False,
            ),
            (
                "unknown-link-mode",
                lambda c: c.relation["attachment"].update({"link_mode": "weblink"}),
                "unsupported_attachment",
                False,
            ),
            (
                "locator-failed",
                lambda c: setattr(c, "location_error", RuntimeError("boom")),
                "locator_failed",
                True,
            ),
            (
                "locator-not-text",
                lambda c: setattr(c, "location_hook", lambda index, value: 42),
                "locator_invalid",
                True,
            ),
            (
                "locator-remote",
                lambda c: setattr(
                    c, "location_hook", lambda index, value: "https://example.test/a"
                ),
                "locator_invalid",
                True,
            ),
        ]
        for label, mutate, code, location_called in cases:
            with self.subTest(label=label):
                client = self.client()
                mutate(client)
                failure = self.assert_failure(code, self.freeze, client)
                self.assertFalse(failure.partial)
                self.assertEqual(len(client.inspect_calls), 1)
                self.assertEqual(
                    bool(client.location_calls), location_called
                )
                self.assertFalse(os.path.lexists(self.package()))

    def test_freeze_rejects_locator_before_reading_the_source(self):
        absent = self.inbox / "absent.pdf"
        client = FakeClient(absent)
        client.location = (self.inbox / "other.pdf").as_uri()
        (self.inbox / "other.pdf").write_bytes(b"other")
        failure = self.assert_failure(
            "locator_mismatch", self.freeze, client, source=absent
        )
        self.assertFalse(failure.partial)
        self.assertEqual(len(client.inspect_calls), 1)
        self.assertEqual(len(client.location_calls), 1)

        client = FakeClient(absent)
        client.location = "file:////server/share/absent.pdf"
        self.assert_failure(
            "locator_invalid", self.freeze, client, source=absent
        )

        client = FakeClient(absent)
        client.location = "file:///C:/dir/../absent.pdf"
        self.assert_failure(
            "locator_invalid", self.freeze, client, source=absent
        )

    def test_locator_requires_exact_path_spelling(self):
        source = self.inbox / "case.pdf"
        source.write_bytes(b"case")
        client = FakeClient(source)
        client.location = (self.inbox / "CASE.pdf").as_uri()
        failure = self.assert_failure(
            "locator_mismatch", self.freeze, client, source=source
        )
        self.assertFalse(failure.partial)
        self.assertEqual(len(client.location_calls), 1)

        hashed = self.inbox / "paper #1.pdf"
        hashed.write_bytes(b"hash")
        matching = FakeClient(hashed)
        self.assertIn("%23", matching.location)
        plan = self.freeze(matching, source=hashed)
        self.assertEqual(plan["plan"]["source"]["name"], "paper #1.pdf")
        self.assertTrue(plan["plan"]["locator"]["matches_source"])
        self.assertEqual(
            plan["plan"]["layout"]["attachment"], "attachment/paper #1.pdf"
        )

    def test_live_zotero_linux_locator_percent_encoding(self):
        # Captured from isolated Zotero 10.0.8: space and Chinese characters
        # are percent-encoded in the 302 Location.
        with mock.patch.object(ai, "_IS_WINDOWS", False):
            self.assertEqual(
                ai._parse_file_url(
                    "file:///tmp/rla-wire-3/data/storage/"
                    "6U34APC5/RLA%20%E6%A0%B7%E6%9C%AC.pdf"
                ),
                "/tmp/rla-wire-3/data/storage/"
                "6U34APC5/RLA 样本.pdf",
            )

    def test_freeze_rejects_reparse_point_source_parent(self):
        link = self.root / "inbox-link"
        try:
            os.symlink(self.inbox, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("directory symbolic links are not available")
        source = link / self.source.name
        client = FakeClient(source)
        self.assert_failure("source_error", self.freeze, client, source=source)

    def test_freeze_accepts_supported_link_modes(self):
        for mode in ("imported_file", "imported_url", "linked_file"):
            with self.subTest(mode=mode):
                client = self.client(link_mode=mode)
                result = self.freeze(client)
                self.assertEqual(
                    result["plan"]["attachment"]["link_mode"], mode
                )

    def test_freeze_rejects_missing_or_invalid_output_root(self):
        missing = self.root / "absent-out"
        self.assert_failure(
            "output_error", self.freeze, self.client(), output_root=missing
        )

        not_a_directory = self.root / "plain.txt"
        not_a_directory.write_bytes(b"x")
        self.assert_failure(
            "output_error",
            self.freeze,
            self.client(),
            output_root=not_a_directory,
        )
        self.assert_failure(
            "output_error",
            self.freeze,
            self.client(),
            output_root=not_a_directory / "child",
        )

        link = self.root / "out-link"
        try:
            os.symlink(self.out, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            return
        self.assert_failure(
            "output_error", self.freeze, self.client(), output_root=link
        )

    def test_freeze_rejects_non_plain_sources(self):
        absent = self.inbox / "absent.pdf"
        client = FakeClient(absent)
        self.assert_failure("source_error", self.freeze, client, source=absent)

        directory = self.inbox / "folder.pdf"
        directory.mkdir()
        client = FakeClient(directory)
        self.assert_failure(
            "source_error", self.freeze, client, source=directory
        )

        hardlink = self.inbox / "hardlink.pdf"
        os.link(self.source, hardlink)
        client = FakeClient(self.source)
        self.assert_failure(
            "source_error", self.freeze, client, source=self.source
        )

    def test_freeze_rejects_symlinked_source(self):
        link = self.inbox / "linked.pdf"
        try:
            os.symlink(self.source, link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available")
        client = FakeClient(link)
        self.assert_failure(
            "source_error", self.freeze, client, source=link
        )

    def test_freeze_rejects_existing_package(self):
        self.package().mkdir()
        self.assert_failure("output_error", self.freeze, self.client())
        self.assertEqual(list(self.package().iterdir()), [])

    # -- locator and path parsing ----------------------------------------

    def test_file_url_parser_accepts_strict_local_forms(self):
        # Parse these Windows locators through the explicit Windows lexical
        # branch on either platform. The root-form validator in ``_files``
        # also requires the Windows platform marker, so present it here too;
        # nothing in this test touches the filesystem.
        with mock.patch.object(ai, "_IS_WINDOWS", True), mock.patch.object(
            os, "name", "nt"
        ):
            self.assertEqual(
                ai._parse_file_url("file:///C:/dir/paper.pdf"),
                "C:\\dir\\paper.pdf",
            )
            self.assertEqual(
                ai._parse_file_url("file:///c:/dir/paper.pdf"),
                "C:\\dir\\paper.pdf",
            )
            self.assertEqual(
                ai._parse_file_url("file:///C:/dir/paper%20one.pdf"),
                "C:\\dir\\paper one.pdf",
            )
            self.assertEqual(
                ai._parse_file_url("file:///C:/dir/%E8%AE%BA%E6%96%87.pdf"),
                "C:\\dir\\论文.pdf",
            )
            self.assertEqual(
                ai._parse_file_url("file:///C:/dir/%41.pdf"),
                "C:\\dir\\A.pdf",
            )
            self.assertEqual(
                ai._parse_file_url("file:///C:/dir/paper%20%231.pdf"),
                "C:\\dir\\paper #1.pdf",
            )

    def test_file_url_parser_rejects_unsafe_forms(self):
        rejected = [
            "",
            "paper.pdf",
            "C:\\dir\\paper.pdf",
            "file:/C:/dir/paper.pdf",
            "file://localhost/C:/dir/paper.pdf",
            "file://server/share/paper.pdf",
            "file:////server/share/paper.pdf",
            "file://///server/share/paper.pdf",
            "https://example.test/paper.pdf",
            "file:///",
            "file:///C:/",
            "file:///C:/dir/",
            "file:///C:/dir//paper.pdf",
            "file:///C:/dir/paper.pdf?download=1",
            "file:///C:/dir/paper.pdf#page=2",
            "file:///C:/dir/../paper.pdf",
            "file:///C:/dir/./paper.pdf",
            "file:///C:/dir/%2e%2e/paper.pdf",
            "file:///C:/dir/%2E%2E/paper.pdf",
            "file:///C:/dir/%2e/paper.pdf",
            "file:///C:/dir/a%2fb.pdf",
            "file:///C:/dir/a%5cb.pdf",
            "file:///C:/dir/a%3fb.pdf",
            "file:///C:/dir/a%00b.pdf",
            "file:///C:/dir/a%01b.pdf",
            "file:///C:/dir/a%7fb.pdf",
            "file:///C:/dir/a%zzb.pdf",
            "file:///C:/dir/a%2.pdf",
            "file:///C:/dir/a%%41.pdf",
            "file:///C:/dir/paper.pdf\\extra",
            "file:///C:/dir/%ff.pdf",
            "file:///C:/CON/paper.pdf",
        ]
        for value in rejected:
            with self.subTest(value=value):
                with self.assertRaises(ai.ImportFailure) as caught:
                    ai._parse_file_url(value)
                self.assertEqual(caught.exception.code, "locator_invalid")

    def test_posix_path_subset_and_locator(self):
        with mock.patch.object(ai, "_IS_WINDOWS", False):
            self.assertEqual(
                ai._normalize_absolute("/tmp/a.pdf", allow_root=False, code="usage_error"),
                "/tmp/a.pdf",
            )
            self.assertEqual(
                ai._normalize_absolute("/", allow_root=True, code="usage_error"),
                "/",
            )
            for value in (
                "/",
                "tmp/a.pdf",
                "//tmp/a.pdf",
                "/tmp//a.pdf",
                "/tmp/./a.pdf",
                "/tmp/../a.pdf",
                "/tmp\\a.pdf",
                "/tmp/NUL",
                "/tmp/a.pdf.",
                "/tmp/a.pdf ",
                "/tmp/a\x00.pdf",
            ):
                with self.subTest(value=value):
                    with self.assertRaises(ai.ImportFailure) as caught:
                        ai._normalize_absolute(
                            value, allow_root=False, code="usage_error"
                        )
                    self.assertEqual(caught.exception.code, "usage_error")

            self.assertEqual(
                ai._parse_file_url("file:///tmp/a%20b.pdf"), "/tmp/a b.pdf"
            )
            for value in (
                "file:////server/share/a.pdf",
                "file:///tmp/../a.pdf",
                "file:///tmp/a%2fb.pdf",
                "file:///tmp/",
            ):
                with self.subTest(value=value):
                    with self.assertRaises(ai.ImportFailure) as caught:
                        ai._parse_file_url(value)
                    self.assertEqual(caught.exception.code, "locator_invalid")

    # -- apply success ---------------------------------------------------

    def test_apply_creates_exact_layout_receipt_and_complete_verification(self):
        client = self.client()
        plan = self.freeze(client)
        result = self.apply(client, plan["plan_sha256"])

        package = self.package()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["plan_sha256"], plan["plan_sha256"])
        self.assertEqual(result["approval_sha256"], plan["plan_sha256"])
        self.assertEqual(result["binding"]["role"], "pdf")
        self.assertEqual(result["binding"]["item_version"], 11)
        self.assertEqual(result["binding"]["attachment_version"], 12)
        self.assertEqual(
            os.path.normcase(result["package"]["path"]),
            os.path.normcase(str(package)),
        )
        self.assertEqual(
            sorted(entry.name for entry in package.iterdir()),
            ["attachment", "backup", "intent.json", "receipt.json", "restore"],
        )
        for directory in ("attachment", "backup", "restore"):
            children = list((package / directory).iterdir())
            self.assertEqual(len(children), 1)
            self.assertEqual(children[0].name, "paper one.pdf")
            self.assertEqual(children[0].read_bytes(), SOURCE_BYTES)

        intent_bytes = (package / "intent.json").read_bytes()
        intent = json.loads(intent_bytes)
        self.assertEqual(canonical(intent), intent_bytes)
        self.assertEqual(intent["kind"], ai.INTENT_KIND)
        self.assertEqual(intent["state"], "claimed")
        self.assertEqual(intent["plan"], plan["plan"])
        self.assertEqual(intent["plan_sha256"], plan["plan_sha256"])
        self.assertEqual(intent["approval_sha256"], plan["plan_sha256"])

        receipt_bytes = (package / "receipt.json").read_bytes()
        receipt = json.loads(receipt_bytes)
        self.assertEqual(canonical(receipt), receipt_bytes)
        self.assertEqual(receipt["kind"], ai.RECEIPT_KIND)
        self.assertEqual(receipt["status"], "complete")
        self.assertEqual(receipt["plan_sha256"], plan["plan_sha256"])
        self.assertEqual(receipt["approval_sha256"], plan["plan_sha256"])
        self.assertEqual(receipt["files"], result["files"])
        self.assertEqual(len(receipt["files"]), 4)
        self.assertEqual(result["receipt_sha256"], sha256(receipt_bytes))

        self.assertEqual(self.source.read_bytes(), SOURCE_BYTES)

        before = tree_snapshot(self.out)
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(tree_snapshot(self.out), before)
        self.assertEqual(verification["status"], "complete")
        self.assertIsNone(verification["reason"])
        self.assertEqual(verification["plan_sha256"], plan["plan_sha256"])
        self.assertEqual(verification["approval_sha256"], plan["plan_sha256"])
        self.assertEqual(len(verification["files"]), 3)
        self.assertTrue(all(entry["ok"] for entry in verification["files"]))
        self.assertEqual(
            [entry["kind"] for entry in verification["files"]],
            ["attachment", "backup", "restore"],
        )

        trailing = ai.verify(str(self.out) + os.sep, "pkg-001")
        self.assertEqual(trailing["status"], "complete")

    def test_zero_library_id_and_zero_versions_bind(self):
        # Real Zotero 10.0.8 reports library id 0; object versions are
        # non-boolean non-negative integers, so 0 is a valid binding.
        client = self.client()
        client.relation["library"]["id"] = 0
        client.relation["item"]["version"] = 0
        client.relation["attachment"]["version"] = 0
        plan = self.freeze(client)
        self.assertEqual(plan["plan"]["library"], {"type": "user", "id": 0})
        self.assertEqual(plan["plan"]["item"]["version"], 0)
        self.assertEqual(plan["plan"]["attachment"]["version"], 0)
        result = self.apply(client, plan["plan_sha256"])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["binding"]["item_version"], 0)
        self.assertEqual(result["binding"]["attachment_version"], 0)
        self.assertEqual(
            ai.verify(str(self.out), "pkg-001")["status"], "complete"
        )

    def test_apply_supports_si_role_and_linked_file(self):
        client = self.client(link_mode="linked_file")
        plan = self.freeze(client, role="si")
        result = self.apply(client, plan["plan_sha256"], role="si")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(plan["plan"]["role"], "si")
        self.assertEqual(plan["plan"]["attachment"]["link_mode"], "linked_file")
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(verification["status"], "complete")

    def test_apply_honors_small_hash_chunks(self):
        payload = b"\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09"
        self.source.write_bytes(payload)
        client = self.client()
        with mock.patch.object(ai, "HASH_CHUNK_BYTES", 4):
            plan = self.freeze(client)
            self.assertEqual(plan["plan"]["source"]["sha256"], sha256(payload))
            result = self.apply(client, plan["plan_sha256"])
            self.assertEqual(result["status"], "complete")
            self.assertEqual(
                ai.verify(str(self.out), "pkg-001")["status"], "complete"
            )

    def test_size_limit_admits_exactly_the_limit(self):
        client = self.client()
        with mock.patch.object(ai, "MAX_ATTACHMENT_BYTES", len(SOURCE_BYTES)):
            plan = self.freeze(client)
            result = self.apply(client, plan["plan_sha256"])
            self.assertEqual(result["status"], "complete")
            self.assertEqual(
                ai.verify(str(self.out), "pkg-001")["status"], "complete"
            )

    def test_size_limit_rejects_oversized_sources_before_reading(self):
        client = self.client()
        before = tree_snapshot(self.root)
        cap = len(SOURCE_BYTES) - 1
        with mock.patch.object(ai, "MAX_ATTACHMENT_BYTES", cap), mock.patch(
            "builtins.open", side_effect=AssertionError("unexpected read")
        ):
            failure = self.assert_failure("source_error", self.freeze, client)
        self.assertFalse(failure.partial)
        self.assertFalse(self.package().exists())
        self.assertEqual(tree_snapshot(self.root), before)

    def test_shared_read_path_rejects_oversized_files_by_stat(self):
        with mock.patch.object(ai, "MAX_ATTACHMENT_BYTES", 3), mock.patch(
            "builtins.open", side_effect=AssertionError("unexpected read")
        ):
            self.assert_failure(
                "output_error",
                lambda value: ai._walk(value, code="output_error"),
                str(self.source),
            )
            self.assert_failure(
                "source_error", ai._measure_source, str(self.source)
            )

    def test_verify_rejects_a_plan_above_the_size_limit(self):
        _, out, _, name, _, _ = self.make_complete()
        with mock.patch.object(
            ai, "MAX_ATTACHMENT_BYTES", len(SOURCE_BYTES) - 1
        ):
            verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "intent_invalid")

    def test_verify_bounds_file_readback_by_stat(self):
        _, out, _, name, _, _ = self.make_complete()
        target = out / name / ai.ATTACHMENT_DIR / self.source.name
        with open(target, "ab") as stream:
            stream.write(b"x")
        with mock.patch.object(ai, "MAX_ATTACHMENT_BYTES", len(SOURCE_BYTES)):
            verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "file_invalid")

    def test_empty_source_is_a_plain_file(self):
        self.source.write_bytes(b"")
        client = self.client()
        plan = self.freeze(client)
        self.assertEqual(plan["plan"]["source"]["bytes"], 0)
        self.assertEqual(plan["plan"]["source"]["sha256"], sha256(b""))
        self.assertEqual(
            self.apply(client, plan["plan_sha256"])["status"], "complete"
        )
        self.assertEqual(ai.verify(str(self.out), "pkg-001")["status"], "complete")

    # -- apply refusals and drift ---------------------------------------

    def test_apply_approval_format_is_admitted_before_any_call(self):
        client = self.client()
        before = tree_snapshot(self.root)
        cases = [
            "0" * 63,
            "0" * 65,
            "A" * 64,
            "g" * 64,
            "",
            123,
            None,
        ]
        for approval in cases:
            with self.subTest(approval=repr(approval)):
                failure = self.assert_failure(
                    "usage_error",
                    ai.apply,
                    client,
                    SERVER_ID,
                    ITEM_KEY,
                    ATTACHMENT_KEY,
                    str(self.source),
                    str(self.out),
                    "pkg-001",
                    "pdf",
                    approval,
                )
                self.assertFalse(failure.partial)
                self.assertEqual(client.inspect_calls, [])
                self.assertEqual(client.location_calls, [])
        self.assertEqual(tree_snapshot(self.root), before)

    def test_apply_rejects_approval_mismatch_without_writing(self):
        client = self.client()
        before = tree_snapshot(self.root)
        failure = self.assert_failure(
            "plan_changed", self.apply, client, "0" * 64
        )
        self.assertFalse(failure.partial)
        self.assertEqual(len(client.inspect_calls), 1)
        self.assertEqual(tree_snapshot(self.root), before)
        self.assertFalse(os.path.lexists(self.package()))

    def test_apply_refuses_replay_and_preexisting_package(self):
        client = self.client()
        plan = self.freeze(client)
        self.apply(client, plan["plan_sha256"])
        package_before = tree_snapshot(self.package())

        failure = self.assert_failure(
            "output_error", self.apply, client, plan["plan_sha256"]
        )
        self.assertFalse(failure.partial)
        self.assertEqual(tree_snapshot(self.package()), package_before)
        self.assertEqual(ai.verify(str(self.out), "pkg-001")["status"], "complete")

        other_out = self.root / "out-two"
        other_out.mkdir()
        client = self.client()
        plan = self.freeze(client, output_root=other_out)
        (other_out / "pkg-001").mkdir()
        failure = self.assert_failure(
            "output_error",
            self.apply,
            client,
            plan["plan_sha256"],
            output_root=other_out,
        )
        self.assertFalse(failure.partial)
        self.assertEqual(list((other_out / "pkg-001").iterdir()), [])
        self.assertEqual(
            ai.verify(str(other_out), "pkg-001")["reason"], "intent_missing"
        )

    def test_concurrent_apply_reserves_one_package(self):
        baseline = self.client()
        plan = self.freeze(baseline)
        barrier = threading.Barrier(2)

        def contender(client):
            barrier.wait()
            try:
                return self.apply(client, plan["plan_sha256"])
            except ai.ImportFailure as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(contender, [self.client(), self.client()]))

        successes = [item for item in results if isinstance(item, dict)]
        failures = [item for item in results if isinstance(item, ai.ImportFailure)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].code, "output_error")
        self.assertFalse(failures[0].partial)
        self.assertEqual(
            ai.verify(str(self.out), "pkg-001")["status"], "complete"
        )

    def test_apply_rechecks_attachment_version_before_publish(self):
        baseline = self.client()
        plan = self.freeze(baseline)

        drifting = self.client()

        def bump(index, value):
            if index >= 1:
                value["attachment"]["version"] = 100
            return value

        drifting.inspect_hook = bump
        failure = self.assert_failure(
            "plan_changed", self.apply, drifting, plan["plan_sha256"]
        )
        self.assertTrue(failure.partial)

        package = self.package()
        self.assertTrue((package / "intent.json").is_file())
        self.assertTrue((package / "backup" / "paper one.pdf").is_file())
        self.assertTrue((package / "restore" / "paper one.pdf").is_file())
        self.assertEqual(list((package / "attachment").iterdir()), [])
        self.assertFalse((package / "receipt.json").exists())
        self.assertEqual(
            (package / "backup" / "paper one.pdf").read_bytes(), SOURCE_BYTES
        )
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(verification["status"], "incomplete")
        self.assertEqual(verification["reason"], "file_missing")
        self.assertEqual(verification["plan_sha256"], plan["plan_sha256"])

    def test_apply_rechecks_item_version_before_publish(self):
        baseline = self.client()
        plan = self.freeze(baseline)
        drifting = self.client()

        def bump(index, value):
            if index >= 1:
                value["item"]["version"] = 99
            return value

        drifting.inspect_hook = bump
        failure = self.assert_failure(
            "plan_changed", self.apply, drifting, plan["plan_sha256"]
        )
        self.assertTrue(failure.partial)
        self.assertEqual(
            ai.verify(str(self.out), "pkg-001")["status"], "incomplete"
        )

    def test_apply_rechecks_locator_before_publish(self):
        baseline = self.client()
        plan = self.freeze(baseline)
        other = self.inbox / "other.pdf"
        other.write_bytes(b"other")

        drifting = self.client()

        def swap(index, value):
            return value if index == 0 else other.as_uri()

        drifting.location_hook = swap
        failure = self.assert_failure(
            "plan_changed", self.apply, drifting, plan["plan_sha256"]
        )
        self.assertTrue(failure.partial)
        self.assertEqual(list((self.package() / "attachment").iterdir()), [])
        self.assertFalse((self.package() / "receipt.json").exists())

    def test_apply_rechecks_source_before_publish(self):
        baseline = self.client()
        plan = self.freeze(baseline)
        drifting = self.client()

        def mutate(index, value):
            if index >= 1:
                self.source.write_bytes(SOURCE_BYTES + b"drifted")
            return value

        drifting.inspect_hook = mutate
        failure = self.assert_failure(
            "plan_changed", self.apply, drifting, plan["plan_sha256"]
        )
        self.assertTrue(failure.partial)
        self.assertEqual(
            (self.package() / "backup" / "paper one.pdf").read_bytes(),
            SOURCE_BYTES,
        )
        self.assertEqual(list((self.package() / "attachment").iterdir()), [])
        self.assertEqual(
            ai.verify(str(self.out), "pkg-001")["status"], "incomplete"
        )

    def test_apply_rejects_intruding_child_before_publish(self):
        baseline = self.client()
        plan = self.freeze(baseline)
        package = self.package()

        def intrude(index, value):
            if index >= 1:
                (package / "attachment" / "intruder.txt").write_bytes(b"x")
            return value

        client = self.client()
        client.inspect_hook = intrude
        failure = self.assert_failure(
            "output_error", self.apply, client, plan["plan_sha256"]
        )
        self.assertTrue(failure.partial)
        self.assertFalse((package / "receipt.json").exists())
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "layout_invalid")

    def test_apply_checks_directories_before_reading_copies(self):
        baseline = self.client()
        plan = self.freeze(baseline)
        package = self.package()
        drifting = self.client()

        def drift(index, value):
            if index >= 1:
                backup = package / ai.BACKUP_DIR
                shutil.rmtree(backup)
                backup.write_bytes(b"drifted")
            return value

        drifting.inspect_hook = drift
        original = ai._recheck_file
        reads = []

        def record(path, expected):
            reads.append(path)
            return original(path, expected)

        with mock.patch.object(ai, "_recheck_file", side_effect=record):
            failure = self.assert_failure(
                "output_error", self.apply, drifting, plan["plan_sha256"]
            )
        self.assertTrue(failure.partial)
        self.assertEqual(reads, [])
        self.assertFalse((package / "receipt.json").exists())
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "layout_invalid")

    def test_copy_new_requires_a_real_destination_parent(self):
        missing = self.out / "missing"
        before = tree_snapshot(self.root)

        def copy():
            return ai._copy_new(
                str(self.source),
                str(missing / "copy.pdf"),
                expected={
                    "bytes": len(SOURCE_BYTES),
                    "sha256": sha256(SOURCE_BYTES),
                },
                code="output_error",
                partial=True,
            )

        with mock.patch(
            "builtins.open", side_effect=AssertionError("unexpected open")
        ):
            failure = self.assert_failure("output_error", copy)
        self.assertTrue(failure.partial)
        self.assertFalse(missing.exists())
        self.assertEqual(tree_snapshot(self.root), before)

    def test_apply_short_target_write_retains_partial_evidence(self):
        client = self.client()
        plan = self.freeze(client)
        real_open = ai._open_new_file
        package = self.package()

        def factory(path):
            stream = real_open(path)
            if os.path.basename(os.path.dirname(path)) == ai.ATTACHMENT_DIR:
                return _ShortWriteStream(stream)
            return stream

        with mock.patch.object(ai, "_open_new_file", factory):
            failure = self.assert_failure(
                "output_error", self.apply, client, plan["plan_sha256"]
            )
        self.assertTrue(failure.partial)
        target = package / "attachment" / "paper one.pdf"
        self.assertTrue(target.is_file())
        self.assertLess(target.stat().st_size, len(SOURCE_BYTES))
        self.assertFalse((package / "receipt.json").exists())
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "file_mismatch")
        self.assertFalse(verification["files"][0]["ok"])
        self.assertTrue((package / "backup" / "paper one.pdf").is_file())
        self.assertTrue((package / "restore" / "paper one.pdf").is_file())

    def test_apply_without_completion_receipt_is_never_complete(self):
        client = self.client()
        plan = self.freeze(client)
        real_open = ai._open_new_file

        def factory(path):
            if os.path.basename(path) == ai.RECEIPT_NAME:
                raise OSError("synthetic receipt open failure")
            return real_open(path)

        with mock.patch.object(ai, "_open_new_file", factory):
            failure = self.assert_failure(
                "output_error", self.apply, client, plan["plan_sha256"]
            )
        self.assertTrue(failure.partial)

        package = self.package()
        self.assertTrue((package / "attachment" / "paper one.pdf").is_file())
        self.assertTrue((package / "backup" / "paper one.pdf").is_file())
        self.assertTrue((package / "restore" / "paper one.pdf").is_file())
        self.assertFalse((package / "receipt.json").exists())
        verification = ai.verify(str(self.out), "pkg-001")
        self.assertEqual(verification["status"], "incomplete")
        self.assertEqual(verification["reason"], "receipt_missing")
        self.assertTrue(all(entry["ok"] for entry in verification["files"]))

    # -- verification of tampering --------------------------------------

    def test_verify_reports_changed_bytes_in_each_copy(self):
        for kind in ("attachment", "backup", "restore"):
            with self.subTest(kind=kind):
                name = f"pkg-{kind}"
                _, out, _, _, _, _ = self.make_complete(
                    name=name, output_name=f"out-{kind}"
                )
                path = out / name / kind / "paper one.pdf"
                data = bytearray(path.read_bytes())
                data[0] ^= 0xFF
                path.write_bytes(bytes(data))
                verification = ai.verify(str(out), name)
                self.assertEqual(verification["status"], "inconsistent")
                self.assertEqual(verification["reason"], "file_mismatch")
                entry = next(
                    item for item in verification["files"] if item["kind"] == kind
                )
                self.assertFalse(entry["ok"])
                self.assertEqual(entry["actual_bytes"], len(data))
                self.assertNotEqual(entry["actual_sha256"], entry["expected_sha256"])

    def test_verify_reports_missing_completion_marker_and_files(self):
        _, out, _, name, _, _ = self.make_complete()
        package = out / name

        (package / "receipt.json").unlink()
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "incomplete")
        self.assertEqual(verification["reason"], "receipt_missing")
        self.assertTrue(all(entry["ok"] for entry in verification["files"]))

        (package / "attachment" / "paper one.pdf").unlink()
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "incomplete")
        self.assertEqual(verification["reason"], "file_missing")

        (package / "intent.json").unlink()
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "incomplete")
        self.assertEqual(verification["reason"], "intent_missing")

    def test_verify_treats_receipt_with_missing_target_as_inconsistent(self):
        _, out, _, name, _, _ = self.make_complete()
        (out / name / "attachment" / "paper one.pdf").unlink()
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "receipt_incomplete")

        second_name = "pkg-intent"
        _, second_out, _, _, _, _ = self.make_complete(
            name=second_name, output_name="out-intent"
        )
        (second_out / second_name / "intent.json").unlink()
        verification = ai.verify(str(second_out), second_name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "intent_missing")

    def test_verify_rejects_noncanonical_or_changed_intent(self):
        _, out, _, name, _, _ = self.make_complete()
        intent_path = out / name / "intent.json"

        intent_path.write_bytes(intent_path.read_bytes() + b" ")
        self.assertEqual(
            ai.verify(str(out), name)["reason"], "intent_invalid"
        )
        self.assertEqual(
            ai.verify(str(out), name)["status"], "inconsistent"
        )

        _, out, _, name, _, _ = self.make_complete(
            name="pkg-intent-two", output_name="out-intent-two"
        )
        intent_path = out / name / "intent.json"
        intent = json.loads(intent_path.read_bytes())
        intent["plan"]["source"]["sha256"] = "0" * 64
        intent_path.write_bytes(canonical(intent))
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "intent_invalid")

        _, out, _, name, _, _ = self.make_complete(
            name="pkg-intent-three", output_name="out-intent-three"
        )
        intent_path = out / name / "intent.json"
        original = intent_path.read_bytes()
        for field in ("role", "link_mode"):
            for bad in ([], {"bad": "shape"}):
                intent = json.loads(original)
                if field == "role":
                    intent["plan"]["role"] = bad
                else:
                    intent["plan"]["attachment"]["link_mode"] = bad
                intent_path.write_bytes(canonical(intent))
                verification = ai.verify(str(out), name)
                self.assertEqual(verification["status"], "inconsistent")
                self.assertEqual(verification["reason"], "intent_invalid")

        intent = json.loads(original)
        intent["plan"]["schema_version"] = True
        intent_path.write_bytes(canonical(intent))
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "intent_invalid")

        intent = json.loads(original)
        intent["plan"]["ignored"] = "\ud800"
        intent_path.write_bytes(
            (
                json.dumps(intent, ensure_ascii=True, sort_keys=True, indent=2)
                + "\n"
            ).encode("ascii")
        )
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "intent_invalid")

    def test_verify_rejects_changed_receipt(self):
        _, out, _, name, _, _ = self.make_complete()
        receipt_path = out / name / "receipt.json"
        receipt = json.loads(receipt_path.read_bytes())
        receipt["status"] = "pending"
        receipt_path.write_bytes(canonical(receipt))
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "receipt_invalid")

        _, out, _, name, _, _ = self.make_complete(
            name="pkg-receipt-two", output_name="out-receipt-two"
        )
        receipt_path = out / name / "receipt.json"
        receipt = json.loads(receipt_path.read_bytes())
        receipt["files"][0]["sha256"] = "0" * 64
        receipt_path.write_bytes(canonical(receipt))
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "receipt_invalid")

        _, out, _, name, _, _ = self.make_complete(
            name="pkg-receipt-three", output_name="out-receipt-three"
        )
        receipt_path = out / name / "receipt.json"
        receipt = json.loads(receipt_path.read_bytes())
        receipt["schema_version"] = True
        receipt_path.write_bytes(canonical(receipt))
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "receipt_invalid")

    def test_verify_rejects_layout_extras(self):
        _, out, _, name, _, _ = self.make_complete()
        (out / name / "extra.txt").write_bytes(b"extra")
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "layout_invalid")

        _, out, _, name, _, _ = self.make_complete(
            name="pkg-extra-two", output_name="out-extra-two"
        )
        (out / name / "attachment" / "extra.txt").write_bytes(b"extra")
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "layout_invalid")

        _, out, _, name, _, _ = self.make_complete(
            name="pkg-extra-three", output_name="out-extra-three"
        )
        package = out / name
        (package / "attachment" / "paper one.pdf").unlink()
        (package / "attachment").rmdir()
        (package / "attachment").write_bytes(b"not a directory")
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "layout_invalid")

    def test_verify_rejects_linked_copies(self):
        _, out, _, name, _, _ = self.make_complete(name="pkg-link", output_name="out-link")
        target = out / name / "attachment" / "paper one.pdf"
        alias = out / "alias.pdf"
        try:
            os.link(target, alias)
        except (OSError, NotImplementedError):
            self.skipTest("hard links are not available")
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "file_invalid")

        second = "pkg-symlink"
        _, second_out, _, _, _, _ = self.make_complete(
            name=second, output_name="out-symlink"
        )
        target = second_out / second / "attachment" / "paper one.pdf"
        link = second_out / second / "attachment" / "linked.pdf"
        target.unlink()
        try:
            os.symlink(self.source, link)
        except (OSError, NotImplementedError):
            return
        verification = ai.verify(str(second_out), second)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "layout_invalid")

    def test_verify_reports_root_changes(self):
        _, out, _, name, _, _ = self.make_complete()
        package = out / name
        moved = self.root / "out-old"
        os.rename(out, moved)
        os.mkdir(out)
        os.rename(moved / name, out / name)
        self.assertTrue(package.is_dir())
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "root_changed")

    def test_verify_reports_package_identity_changes(self):
        _, out, _, name, _, _ = self.make_complete()
        package = out / name
        moved = self.root / "package-moved"
        os.rename(package, moved)
        shutil.copytree(moved, package)
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "package_changed")

    def test_verify_reports_missing_or_invalid_locations(self):
        missing_out = self.root / "missing-out"
        verification = ai.verify(str(missing_out), "pkg-001")
        self.assertEqual(verification["status"], "incomplete")
        self.assertEqual(verification["reason"], "root_missing")
        self.assertEqual(
            os.path.normcase(verification["package"]["path"]),
            os.path.normcase(str(missing_out / "pkg-001")),
        )

        not_a_directory = self.root / "root-file.txt"
        not_a_directory.write_bytes(b"x")
        verification = ai.verify(str(not_a_directory), "pkg-001")
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "root_invalid")

        _, out, _, name, _, _ = self.make_complete(name="pkg-file", output_name="out-file")
        package = out / name
        shutil.rmtree(package)
        package.write_bytes(b"not a package")
        verification = ai.verify(str(out), name)
        self.assertEqual(verification["status"], "inconsistent")
        self.assertEqual(verification["reason"], "package_invalid")

    def test_verify_admission_errors_write_nothing(self):
        before = tree_snapshot(self.root)
        for output_root, name in (
            ("relative-out", "pkg-001"),
            (str(self.out), ".."),
            (str(self.out), "bad/name"),
            (str(self.out), ""),
            ("\\\\server\\share\\out", "pkg-001"),
        ):
            with self.subTest(output_root=output_root, name=name):
                failure = self.assert_failure(
                    "usage_error", ai.verify, output_root, name
                )
                self.assertFalse(failure.partial)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_verify_is_read_only_for_complete_and_tampered_packages(self):
        _, out, _, name, _, _ = self.make_complete()
        before = tree_snapshot(out)
        ai.verify(str(out), name)
        self.assertEqual(tree_snapshot(out), before)

        (out / name / "backup" / "paper one.pdf").write_bytes(b"changed")
        before = tree_snapshot(out)
        ai.verify(str(out), name)
        self.assertEqual(tree_snapshot(out), before)

        missing = self.root / "no-package-out"
        missing.mkdir()
        before = tree_snapshot(missing)
        ai.verify(str(missing), "pkg-001")
        self.assertEqual(tree_snapshot(missing), before)
        self.assertEqual(list(missing.iterdir()), [])

    # -- review projection -----------------------------------------------

    def test_verify_for_review_projects_only_verified_plan_fields(self):
        client, out, source, name, plan, _ = self.make_complete()
        # The projection works from the package alone: the original source is
        # never opened, and the intent is read exactly once in the audit.
        source.unlink()
        reads = []
        original = ai._read_json

        def record(path, code):
            reads.append(path)
            return original(path, code)

        before = tree_snapshot(out)
        with mock.patch.object(ai, "_read_json", side_effect=record):
            review = ai.verify_for_review(str(out), name)
        self.assertEqual(tree_snapshot(out), before)
        self.assertEqual(
            [os.path.normcase(path) for path in reads],
            [
                os.path.normcase(str(out / name / ai.INTENT_NAME)),
                os.path.normcase(str(out / name / ai.RECEIPT_NAME)),
            ],
        )
        self.assertEqual(
            review,
            {
                "package": {
                    "name": name,
                    "path": self.canonical_package_path(out, name),
                },
                "plan_sha256": plan["plan_sha256"],
                "instance": {"server_id": SERVER_ID},
                "library": {"type": "user", "id": 7},
                "item": {"key": ITEM_KEY, "version": 11},
                "attachment": {
                    "key": ATTACHMENT_KEY,
                    "parent_key": ITEM_KEY,
                    "version": 12,
                },
                "role": "pdf",
                "source": {
                    "bytes": len(SOURCE_BYTES),
                    "sha256": sha256(SOURCE_BYTES),
                },
            },
        )
        rendered = json.dumps(review)
        self.assertNotIn(str(source), rendered)
        self.assertNotIn(client.location, rendered)
        self.assertNotIn("locator", rendered)
        self.assertNotIn("output_root", rendered)
        self.assertEqual(ai.verify(str(out), name)["status"], "complete")

    def test_verify_for_review_projects_si_and_zero_bindings(self):
        client = self.client(link_mode="linked_file")
        client.relation["library"]["id"] = 0
        client.relation["item"]["version"] = 0
        client.relation["attachment"]["version"] = 0
        plan = self.freeze(client, role="si")
        self.apply(client, plan["plan_sha256"], role="si")
        review = ai.verify_for_review(str(self.out), "pkg-001")
        self.assertEqual(review["role"], "si")
        self.assertEqual(review["library"], {"type": "user", "id": 0})
        self.assertEqual(review["item"]["version"], 0)
        self.assertEqual(review["attachment"]["version"], 0)

    def test_verify_for_review_admission_errors_write_nothing(self):
        before = tree_snapshot(self.root)
        for output_root, name in (
            ("relative-out", "pkg-001"),
            (str(self.out), ".."),
            (str(self.out), "bad/name"),
            (str(self.out), ""),
            ("\\\\server\\share\\out", "pkg-001"),
            (None, "pkg-001"),
            (12, "pkg-001"),
            (str(self.out), None),
        ):
            with self.subTest(output_root=output_root, name=name):
                failure = self.assert_failure(
                    "usage_error", ai.verify_for_review, output_root, name
                )
                self.assertFalse(failure.partial)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_verify_for_review_checks_root_before_any_package_probe(self):
        # A missing or non-directory root is rejected by the local-volume gate
        # before the package child path is probed and without calling lexists.
        absent = self.root / "absent-out"
        lexists_calls = []
        stat_paths = []
        real_lexists = os.path.lexists
        real_directory_stat = ai._files._directory_stat

        def lexists(path):
            lexists_calls.append(str(path))
            return real_lexists(path)

        def directory_stat(path):
            stat_paths.append(str(path))
            return real_directory_stat(path)

        def check(root):
            with mock.patch.object(
                ai.os.path, "lexists", side_effect=lexists
            ), mock.patch.object(
                ai._files, "_directory_stat", side_effect=directory_stat
            ):
                failure = self.assert_failure(
                    "package_unverified",
                    ai.verify_for_review,
                    str(root),
                    "pkg-001",
                )
            self.assertFalse(failure.partial)
            self.assertEqual(lexists_calls, [])
            self.assertNotIn(
                os.path.normcase(self.canonical_package_path(root)),
                [os.path.normcase(path) for path in stat_paths],
            )

        check(absent)
        self.assertEqual(
            ai.verify(str(absent), "pkg-001"),
            {
                "status": "incomplete",
                "reason": "root_missing",
                "plan_sha256": None,
                "approval_sha256": None,
                "package": {
                    "path": self.canonical_package_path(absent),
                    "identity": None,
                },
                "files": [],
            },
        )

        lexists_calls.clear()
        stat_paths.clear()
        not_a_directory = self.root / "root-file.txt"
        not_a_directory.write_bytes(b"x")
        check(not_a_directory)

    def test_verify_for_review_rejects_unsafe_root_before_audit(self):
        # Simulates the volume/reparse rejection: the safe-root gate must fail
        # before any audit or lexists probe of the root or package path.
        lexists_calls = []
        audit_calls = []
        real_lexists = os.path.lexists

        def lexists(path):
            lexists_calls.append(str(path))
            return real_lexists(path)

        def reject(path, code):
            raise ai.ImportFailure(code)

        def audit(*args, **kwargs):
            audit_calls.append((args, kwargs))
            raise AssertionError("audit must not run for an unsafe root")

        with mock.patch.object(
            ai, "_verify_directory", side_effect=reject
        ), mock.patch.object(
            ai, "_audit_package", side_effect=audit
        ), mock.patch.object(
            ai.os.path, "lexists", side_effect=lexists
        ):
            failure = self.assert_failure(
                "package_unverified",
                ai.verify_for_review,
                str(self.out),
                "pkg-001",
            )
        self.assertFalse(failure.partial)
        self.assertEqual(lexists_calls, [])
        self.assertEqual(audit_calls, [])

    def test_verify_for_review_checks_root_once_and_skips_root_lexists(self):
        _, out, _, name, plan, _ = self.make_complete()
        root_path = self.canonical_root(out)
        package_path = self.canonical_package_path(out, name)
        verified = []
        lexists_paths = []
        real_verify = ai._verify_directory
        real_lexists = os.path.lexists

        def verify_directory(path, code):
            verified.append(str(path))
            return real_verify(path, code)

        def lexists(path):
            lexists_paths.append(str(path))
            return real_lexists(path)

        with mock.patch.object(
            ai, "_verify_directory", side_effect=verify_directory
        ), mock.patch.object(
            ai.os.path, "lexists", side_effect=lexists
        ):
            review = ai.verify_for_review(str(out), name)

        self.assertEqual(review["plan_sha256"], plan["plan_sha256"])
        self.assertEqual(
            [os.path.normcase(path) for path in verified],
            [os.path.normcase(root_path)],
        )
        self.assertEqual(
            os.path.normcase(lexists_paths[0]), os.path.normcase(package_path)
        )
        self.assertNotIn(
            os.path.normcase(root_path),
            [os.path.normcase(path) for path in lexists_paths],
        )
        prefix = os.path.normcase(package_path) + os.sep
        for path in lexists_paths:
            normalized = os.path.normcase(path)
            self.assertTrue(
                normalized == os.path.normcase(package_path)
                or normalized.startswith(prefix)
            )

    def test_verify_for_review_rejects_missing_or_incomplete_packages(self):
        absent_root = self.root / "absent-out"
        failure = self.assert_failure(
            "package_unverified",
            ai.verify_for_review,
            str(absent_root),
            "pkg-001",
        )
        self.assertFalse(failure.partial)
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(self.out), "pkg-001"
        )

        _, out, _, name, _, _ = self.make_complete()
        package = out / name
        (package / ai.RECEIPT_NAME).unlink()
        self.assertEqual(ai.verify(str(out), name)["reason"], "receipt_missing")
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(out), name
        )
        self.assertEqual(ai.verify(str(out), name)["status"], "incomplete")

        (package / ai.ATTACHMENT_DIR / "paper one.pdf").unlink()
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(out), name
        )
        (package / ai.INTENT_NAME).unlink()
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(out), name
        )

    def test_verify_for_review_rejects_tampered_packages(self):
        _, out, _, name, _, _ = self.make_complete()
        copy_path = out / name / ai.BACKUP_DIR / "paper one.pdf"
        copy_path.write_bytes(b"changed")
        before = tree_snapshot(out)
        failure = self.assert_failure(
            "package_unverified", ai.verify_for_review, str(out), name
        )
        self.assertFalse(failure.partial)
        self.assertEqual(tree_snapshot(out), before)

        second = "pkg-noncanonical"
        _, second_out, _, _, _, _ = self.make_complete(
            name=second, output_name="out-noncanonical"
        )
        intent_path = second_out / second / ai.INTENT_NAME
        intent_path.write_bytes(intent_path.read_bytes() + b" ")
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(second_out), second
        )

        third = "pkg-receipt"
        _, third_out, _, _, _, _ = self.make_complete(
            name=third, output_name="out-receipt-review"
        )
        receipt_path = third_out / third / ai.RECEIPT_NAME
        receipt = json.loads(receipt_path.read_bytes())
        receipt["status"] = "pending"
        receipt_path.write_bytes(canonical(receipt))
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(third_out), third
        )

        fourth = "pkg-extra"
        _, fourth_out, _, _, _, _ = self.make_complete(
            name=fourth, output_name="out-extra-review"
        )
        (fourth_out / fourth / "extra.txt").write_bytes(b"extra")
        self.assert_failure(
            "package_unverified", ai.verify_for_review, str(fourth_out), fourth
        )

    def test_verify_for_review_rejects_unprojectable_plan_fields(self):
        # These fields pass the path/name/digest audit and the record rebuild,
        # so ``verify`` still reports ``complete``; the review projection is
        # stricter about what it consumes.
        mutations = [
            ("api-version", lambda p: p["instance"].update({"api_version": 2})),
            (
                "api-version-type",
                lambda p: p["instance"].update({"api_version": True}),
            ),
            ("host", lambda p: p["instance"].update({"host": "localhost"})),
            ("host-type", lambda p: p["instance"].update({"host": 127})),
            ("port-zero", lambda p: p["instance"].update({"port": 0})),
            ("port-high", lambda p: p["instance"].update({"port": 65536})),
            (
                "server-id",
                lambda p: p["instance"].update({"server_id": "bad id"}),
            ),
            ("instance-shape", lambda p: p.update({"instance": []})),
            ("library-type", lambda p: p["library"].update({"type": "group"})),
            ("library-id", lambda p: p["library"].update({"id": True})),
            (
                "library-id-negative",
                lambda p: p["library"].update({"id": -1}),
            ),
            ("library-shape", lambda p: p.update({"library": []})),
            ("item-key", lambda p: p["item"].update({"key": "bad key"})),
            (
                "attachment-key",
                lambda p: p["attachment"].update({"key": "bad key"}),
            ),
            (
                "attachment-key-equal",
                lambda p: p["attachment"].update({"key": ITEM_KEY}),
            ),
            (
                "parent-key",
                lambda p: p["attachment"].update({"parent_key": "OTHERKEY"}),
            ),
        ]
        for index, (label, mutate) in enumerate(mutations):
            with self.subTest(label=label):
                name = f"pkg-projection-{index}"
                _, out, _, _, plan, _ = self.make_complete(
                    name=name, output_name=f"out-projection-{index}"
                )
                digest = self.rewrite_plan(out, name, mutate)
                self.assertNotEqual(digest, plan["plan_sha256"])
                verification = ai.verify(str(out), name)
                self.assertEqual(verification["status"], "complete")
                self.assertEqual(verification["plan_sha256"], digest)

                failure = self.assert_failure(
                    "package_unverified", ai.verify_for_review, str(out), name
                )
                self.assertFalse(failure.partial)

    def test_verify_for_review_maps_audit_invalid_plans_to_one_code(self):
        # Fields the existing audit already validates keep their ``verify``
        # classification while the review command reports one fixed code.
        mutations = [
            ("role", lambda p: p.update({"role": "manuscript"})),
            ("role-type", lambda p: p.update({"role": []})),
            ("item-version", lambda p: p["item"].update({"version": -1})),
            (
                "item-version-type",
                lambda p: p["item"].update({"version": True}),
            ),
            (
                "attachment-version",
                lambda p: p["attachment"].update({"version": True}),
            ),
            (
                "source-bytes",
                lambda p: p["source"].update(
                    {"bytes": ai.MAX_ATTACHMENT_BYTES + 1}
                ),
            ),
            (
                "source-bytes-type",
                lambda p: p["source"].update({"bytes": True}),
            ),
            (
                "source-sha",
                lambda p: p["source"].update({"sha256": "0" * 63}),
            ),
            (
                "link-mode",
                lambda p: p["attachment"].update({"link_mode": "weblink"}),
            ),
            ("schema-version", lambda p: p.update({"schema_version": True})),
            ("kind", lambda p: p.update({"kind": "other"})),
        ]
        for index, (label, mutate) in enumerate(mutations):
            with self.subTest(label=label):
                name = f"pkg-audit-{index}"
                _, out, _, _, _, _ = self.make_complete(
                    name=name, output_name=f"out-audit-{index}"
                )
                self.rewrite_plan(out, name, mutate)
                verification = ai.verify(str(out), name)
                self.assertEqual(verification["status"], "inconsistent")
                self.assertEqual(verification["reason"], "intent_invalid")

                failure = self.assert_failure(
                    "package_unverified", ai.verify_for_review, str(out), name
                )
                self.assertFalse(failure.partial)


if __name__ == "__main__":
    unittest.main()
