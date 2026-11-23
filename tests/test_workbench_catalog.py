"""Synthetic-only tests for the P1 workbench catalog and path helpers.

Every test uses a new temporary directory and synthetic bytes. No test reads a
real Zotero library, user Vault, profile, note, or attachment, and no test
touches the network, the read-only reference tree, the Git index, or a remote.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _csl_intake
from rla import _workbench_catalog as catalog


def _json_payload(value: object) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")


class TempCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-workbench-test-"
        )
        self.base = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def skip_unless_symlinks(self, target: Path, link: Path, **kwargs) -> None:
        try:
            os.symlink(target, link, **kwargs)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symbolic links unavailable: {exc}")

    def make_junction(self, link: Path, target: Path) -> None:
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if completed.returncode != 0:
            self.skipTest("junctions unavailable")


class WorkspaceCase(TempCase):
    def setUp(self):
        super().setUp()
        self.root = self.base / "workspace"
        self.workspace_id = catalog.init_demo(self.root)
        self.vault = self.root / catalog.VAULT_NAME
        self._original_manifest = (self.root / catalog.CATALOG_NAME).read_bytes()

    def snapshot(self):
        return catalog.read_catalog(self.root, self.workspace_id)

    def manifest(self):
        return json.loads((self.root / catalog.CATALOG_NAME).read_bytes())

    def save_manifest(self, manifest) -> None:
        (self.root / catalog.CATALOG_NAME).write_bytes(
            _json_payload(manifest)
        )

    def source_records(self):
        return json.loads((self.root / catalog.SOURCE_NAME).read_bytes())

    def save_source(self, records) -> None:
        (self.root / catalog.SOURCE_NAME).write_bytes(_json_payload(records))

    def paper(self, snapshot, paper_id):
        return next(
            paper for paper in snapshot["papers"] if paper["id"] == paper_id
        )

    def attachment(self, paper, role):
        return next(
            attachment
            for attachment in paper["attachments"]
            if attachment["role"] == role
        )

    def vault_path(self, relative: str) -> Path:
        return self.vault.joinpath(*relative.split("/"))


# ---------------------------------------------------------------------------
# Shared helper behavior
# ---------------------------------------------------------------------------


class HelperTests(TempCase):
    def setUp(self):
        super().setUp()
        self.directory = self.base / "data"
        self.directory.mkdir()

    def test_validate_dir_returns_the_absolute_directory(self):
        result = catalog.validate_dir(self.directory)
        self.assertIsInstance(result, Path)
        self.assertTrue(result.is_absolute())
        self.assertTrue(os.path.samefile(result, self.directory))

    def test_validate_dir_rejects_relative_missing_and_file_paths(self):
        with self.assertRaises(ValueError):
            catalog.validate_dir(Path("relative"))
        with self.assertRaises(FileNotFoundError):
            catalog.validate_dir(self.base / "absent")
        marker = self.base / "file.txt"
        marker.write_bytes(b"x")
        with self.assertRaises(ValueError):
            catalog.validate_dir(marker)

    def test_validate_dir_rejects_parent_aliases_and_unc(self):
        alias = Path(str(self.directory) + os.sep + "..")
        with self.assertRaises(ValueError):
            catalog.validate_dir(alias)
        with self.assertRaises(ValueError):
            catalog.validate_dir(Path(r"\\server\share\folder"))
        with self.assertRaises(ValueError):
            catalog.validate_dir("relative")

    def test_validate_dir_rejects_symlinked_directory_if_supported(self):
        link = self.base / "link"
        self.skip_unless_symlinks(
            self.directory, link, target_is_directory=True
        )
        with self.assertRaises(ValueError):
            catalog.validate_dir(link)

    def test_read_file_is_bounded_and_preserves_missing(self):
        target = self.directory / "value.bin"
        target.write_bytes(b"abc")
        self.assertEqual(catalog.read_file(target, 3), b"abc")
        with self.assertRaises(ValueError):
            catalog.read_file(target, 2)
        with self.assertRaises(FileNotFoundError):
            catalog.read_file(self.directory / "absent.bin", 3)
        empty = self.directory / "empty.bin"
        empty.write_bytes(b"")
        self.assertEqual(catalog.read_file(empty, 0), b"")

    def test_read_file_rejects_invalid_arguments(self):
        target = self.directory / "value.bin"
        target.write_bytes(b"x")
        for limit in (-1, True, "1"):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    catalog.read_file(target, limit)
        with self.assertRaises(ValueError):
            catalog.read_file(Path("relative.bin"), 1)
        with self.assertRaises(ValueError):
            catalog.read_file(self.directory, 10)

    def test_read_file_rejects_hardlinks(self):
        target = self.directory / "value.bin"
        target.write_bytes(b"abc")
        link = self.directory / "link.bin"
        os.link(target, link)
        with self.assertRaises(ValueError):
            catalog.read_file(link, 3)

    def test_read_file_rejects_symlinks_if_supported(self):
        target = self.directory / "value.bin"
        target.write_bytes(b"abc")
        link = self.directory / "link.bin"
        self.skip_unless_symlinks(target, link)
        with self.assertRaises(ValueError):
            catalog.read_file(link, 3)

    def test_write_new_creates_exclusively_and_never_overwrites(self):
        target = self.directory / "new.bin"
        catalog.write_new(target, b"first")
        self.assertEqual(target.read_bytes(), b"first")
        with self.assertRaises(FileExistsError):
            catalog.write_new(target, b"second")
        self.assertEqual(target.read_bytes(), b"first")

    def test_write_new_rejects_invalid_targets(self):
        with self.assertRaises(ValueError):
            catalog.write_new(self.directory / "x.bin", "text")
        with self.assertRaises(ValueError):
            catalog.write_new(Path("relative.bin"), b"x")
        with self.assertRaises(FileNotFoundError):
            catalog.write_new(self.base / "absent" / "x.bin", b"x")

    def test_write_new_keeps_residual_bytes_when_fsync_fails(self):
        target = self.directory / "partial.bin"
        with mock.patch.object(
            catalog.os, "fsync", side_effect=OSError("synthetic failure")
        ):
            with self.assertRaises(OSError):
                catalog.write_new(target, b"payload")
        self.assertTrue(target.exists())
        self.assertEqual(target.read_bytes(), b"payload")


# ---------------------------------------------------------------------------
# Initialization and layout
# ---------------------------------------------------------------------------


class InitTests(TempCase):
    def test_init_creates_the_root_and_fixed_layout(self):
        root = self.base / "workspace"
        self.assertFalse(root.exists())
        workspace_id = catalog.init_demo(root)
        self.assertRegex(workspace_id, r"^[0-9a-f]{32}$")
        self.assertTrue(root.is_dir())

        self.assertEqual(
            {path.name for path in root.iterdir()},
            {
                "state",
                "backups",
                "restores",
                "results",
                "vault",
                "source.csl.json",
                "catalog.json",
                "RLA-Workbench.json",
            },
        )
        for name in ("state", "backups", "restores", "results"):
            self.assertTrue((root / name).is_dir())

        vault = root / "vault"
        self.assertEqual(
            sorted(path.name for path in vault.iterdir()),
            ["Assets", "Generated", "Handwritten", "RLA-Workbench.json"],
        )
        self.assertEqual(list((vault / "Generated").iterdir()), [])
        self.assertEqual(
            len(list((vault / "Handwritten").glob("*.md"))), 12
        )
        self.assertEqual(len(list((vault / "Assets").glob("*.pdf"))), 30)

        expected_marker = {
            "kind": catalog.MARKER_KIND,
            "workspace_id": workspace_id,
        }
        marker = json.loads((root / "RLA-Workbench.json").read_bytes())
        self.assertEqual(marker, expected_marker)
        vault_marker = json.loads(
            (vault / "RLA-Workbench.json").read_bytes()
        )
        self.assertEqual(vault_marker, expected_marker)
        self.assertEqual(
            (root / "RLA-Workbench.json").read_bytes(),
            (vault / "RLA-Workbench.json").read_bytes(),
        )

    def test_init_records_24_unique_csl_records(self):
        root = self.base / "workspace"
        catalog.init_demo(root)
        payload = (root / "source.csl.json").read_bytes()
        records = _csl_intake.parse_export(payload)
        self.assertEqual(len(records), 24)
        self.assertEqual(
            [record["id"] for record in records],
            [f"p{number:02d}" for number in range(1, 25)],
        )
        self.assertEqual(len({record["id"] for record in records}), 24)

    def test_init_is_deterministic_except_for_the_workspace_id(self):
        first = self.base / "first"
        second = self.base / "second"
        catalog.init_demo(first)
        catalog.init_demo(second)
        self.assertEqual(
            (first / "source.csl.json").read_bytes(),
            (second / "source.csl.json").read_bytes(),
        )
        first_manifest = json.loads((first / "catalog.json").read_bytes())
        second_manifest = json.loads((second / "catalog.json").read_bytes())
        first_manifest.pop("workspace_id")
        second_manifest.pop("workspace_id")
        self.assertEqual(first_manifest, second_manifest)

    def test_init_refuses_an_existing_root_without_changing_it(self):
        root = self.base / "workspace"
        workspace_id = catalog.init_demo(root)
        marker_before = (root / "RLA-Workbench.json").read_bytes()
        source_before = (root / "source.csl.json").read_bytes()
        with self.assertRaises(FileExistsError):
            catalog.init_demo(root)
        self.assertEqual(
            (root / "RLA-Workbench.json").read_bytes(), marker_before
        )
        self.assertEqual((root / "source.csl.json").read_bytes(), source_before)
        self.assertEqual(catalog.open_workspace(root), workspace_id)

    def test_init_refuses_an_existing_user_directory(self):
        root = self.base / "occupied"
        root.mkdir()
        vault = root / "vault"
        vault.mkdir()
        kept = vault / "keep.txt"
        kept.write_bytes(b"user bytes")
        with self.assertRaises(FileExistsError):
            catalog.init_demo(root)
        self.assertEqual(kept.read_bytes(), b"user bytes")
        self.assertFalse((root / "RLA-Workbench.json").exists())

    def test_init_requires_a_new_child_of_an_existing_parent(self):
        with self.assertRaises(FileNotFoundError):
            catalog.init_demo(self.base / "absent" / "workspace")
        self.assertFalse((self.base / "absent").exists())
        with self.assertRaises(ValueError):
            catalog.init_demo(Path("relative"))
        existing = self.base / "existing"
        existing.mkdir()
        with self.assertRaises(FileExistsError):
            catalog.init_demo(existing)
        existing_file = self.base / "existing-file"
        existing_file.write_bytes(b"x")
        with self.assertRaises(FileExistsError):
            catalog.init_demo(existing_file)

    def test_failed_root_marker_write_does_not_open_as_a_workspace(self):
        root = self.base / "workspace"
        real_write_new = catalog.write_new

        def failing_write(path, data):
            target = Path(path)
            if (
                target.name == catalog.MARKER_NAME
                and target.parent == root
            ):
                raise OSError("synthetic root marker failure")
            return real_write_new(path, data)

        with mock.patch.object(
            catalog, "write_new", side_effect=failing_write
        ):
            with self.assertRaises(OSError):
                catalog.init_demo(root)
        self.assertTrue((root / catalog.VAULT_NAME / catalog.MARKER_NAME).exists())
        self.assertFalse((root / catalog.MARKER_NAME).exists())
        with self.assertRaises(FileNotFoundError):
            catalog.open_workspace(root)
        with self.assertRaises(FileExistsError):
            catalog.init_demo(root)

    def test_failed_vault_marker_write_leaves_no_root_marker(self):
        root = self.base / "workspace"
        real_write_new = catalog.write_new

        def failing_write(path, data):
            target = Path(path)
            if (
                target.name == catalog.MARKER_NAME
                and target.parent.name == catalog.VAULT_NAME
            ):
                raise OSError("synthetic Vault marker failure")
            return real_write_new(path, data)

        with mock.patch.object(
            catalog, "write_new", side_effect=failing_write
        ):
            with self.assertRaises(OSError):
                catalog.init_demo(root)
        self.assertFalse((root / catalog.MARKER_NAME).exists())
        self.assertFalse(
            (root / catalog.VAULT_NAME / catalog.MARKER_NAME).exists()
        )
        with self.assertRaises(FileNotFoundError):
            catalog.open_workspace(root)


# ---------------------------------------------------------------------------
# Workspace startup
# ---------------------------------------------------------------------------


class OpenWorkspaceTests(WorkspaceCase):
    def test_open_returns_the_marker_workspace_id(self):
        self.assertEqual(
            catalog.open_workspace(self.root), self.workspace_id
        )

    def test_open_does_not_require_the_csl_source_or_catalog(self):
        os.unlink(self.root / catalog.SOURCE_NAME)
        self.assertEqual(
            catalog.open_workspace(self.root), self.workspace_id
        )
        (self.root / catalog.SOURCE_NAME).mkdir()
        self.assertEqual(
            catalog.open_workspace(self.root), self.workspace_id
        )

    def test_open_survives_both_snapshot_inputs_missing(self):
        os.unlink(self.root / catalog.SOURCE_NAME)
        os.unlink(self.root / catalog.CATALOG_NAME)
        self.assertEqual(
            catalog.open_workspace(self.root), self.workspace_id
        )
        with self.assertRaises(FileNotFoundError):
            self.snapshot()

    def test_open_requires_both_markers(self):
        os.unlink(self.root / catalog.MARKER_NAME)
        with self.assertRaises(FileNotFoundError):
            catalog.open_workspace(self.root)

        root = self.base / "no-vault-marker"
        catalog.init_demo(root)
        os.unlink(root / catalog.VAULT_NAME / catalog.MARKER_NAME)
        with self.assertRaises(FileNotFoundError):
            catalog.open_workspace(root)

    def test_open_rejects_invalid_markers(self):
        marker = self.root / catalog.MARKER_NAME
        original = marker.read_bytes()
        cases = (
            b"not json",
            _json_payload({"kind": catalog.MARKER_KIND}),
            _json_payload(
                {
                    "kind": "other",
                    "workspace_id": self.workspace_id,
                }
            ),
            _json_payload(
                {
                    "kind": catalog.MARKER_KIND,
                    "workspace_id": self.workspace_id.upper(),
                }
            ),
            _json_payload(
                {
                    "kind": catalog.MARKER_KIND,
                    "workspace_id": self.workspace_id,
                    "extra": True,
                }
            ),
        )
        for payload in cases:
            with self.subTest(payload=payload):
                marker.write_bytes(payload)
                with self.assertRaises(ValueError):
                    catalog.open_workspace(self.root)
                marker.write_bytes(original)

    def test_open_rejects_an_invalid_vault_marker(self):
        marker = self.vault / catalog.MARKER_NAME
        marker.write_bytes(b"not json")
        with self.assertRaises(ValueError):
            catalog.open_workspace(self.root)

    def test_open_rejects_marker_disagreement(self):
        marker = self.root / catalog.MARKER_NAME
        value = json.loads(marker.read_bytes())
        value["workspace_id"] = "a" * 32
        marker.write_bytes(_json_payload(value))
        with self.assertRaises(ValueError):
            catalog.open_workspace(self.root)

        vault_marker = self.vault / catalog.MARKER_NAME
        value = json.loads(vault_marker.read_bytes())
        value["workspace_id"] = "b" * 32
        vault_marker.write_bytes(_json_payload(value))
        with self.assertRaises(ValueError):
            catalog.open_workspace(self.root)

    def test_open_requires_the_fixed_layout(self):
        root = self.base / "layout"
        workspace_id = catalog.init_demo(root)
        os.unlink(root / catalog.CATALOG_NAME)
        self.assertEqual(catalog.open_workspace(root), workspace_id)
        shutil.rmtree(root / "state")
        with self.assertRaises(FileNotFoundError):
            catalog.open_workspace(root)

        root = self.base / "layout-two"
        catalog.init_demo(root)
        shutil.rmtree(root / "vault" / "Generated")
        with self.assertRaises(FileNotFoundError):
            catalog.open_workspace(root)

    def test_open_rejects_a_vault_replaced_by_a_file(self):
        shutil.rmtree(self.vault)
        self.vault.write_bytes(b"not a directory")
        with self.assertRaises(ValueError):
            catalog.open_workspace(self.root)

    def test_open_rejects_a_junctioned_vault_if_supported(self):
        target = self.base / "outside"
        target.mkdir()
        shutil.rmtree(self.vault)
        self.make_junction(self.vault, target)
        with self.assertRaises(ValueError):
            catalog.open_workspace(self.root)
        with self.assertRaises(ValueError):
            self.snapshot()


# ---------------------------------------------------------------------------
# Snapshot shape and demo evidence
# ---------------------------------------------------------------------------


class SnapshotTests(WorkspaceCase):
    def test_counts_categories_and_unique_papers(self):
        snapshot = self.snapshot()
        self.assertEqual(
            snapshot["counts"],
            {"papers": 24, "notes": 12, "attachments": 30},
        )
        self.assertEqual(
            [category["name"] for category in snapshot["categories"]],
            ["理论与方法", "实验与证据", "综述与数据"],
        )
        self.assertTrue(
            all(
                len(category["paper_ids"]) == 9
                for category in snapshot["categories"]
            )
        )
        members = [
            paper_id
            for category in snapshot["categories"]
            for paper_id in category["paper_ids"]
        ]
        self.assertEqual(len(members), 27)
        self.assertEqual(len(set(members)), 24)
        self.assertEqual(len(snapshot["papers"]), 24)
        self.assertEqual(
            {
                paper_id
                for paper_id in set(members)
                if members.count(paper_id) > 1
            },
            {"p07", "p08", "p09"},
        )

    def test_paper_fields_notes_and_categories(self):
        snapshot = self.snapshot()
        paper = self.paper(snapshot, "p01")
        self.assertEqual(
            paper["title"], "合成文献样本 01：分类与附件浏览演示"
        )
        self.assertEqual(paper["authors"], "San Zhang, RLA 合成研究组")
        self.assertEqual(paper["year"], "2019")
        self.assertEqual(paper["doi"], "10.5555/rla.demo.01")
        self.assertEqual(paper["citation_key"], "rla-demo-01")
        self.assertEqual(paper["type"], "article-journal")
        self.assertEqual(paper["categories"], ["理论与方法"])
        self.assertEqual(
            [entry["role"] for entry in paper["attachments"]],
            ["original", "translation", "supplement"],
        )
        self.assertEqual(
            paper["note"]["path"], "Handwritten/p01.md"
        )
        self.assertEqual(paper["note"]["status"], catalog.STATUS_AVAILABLE)

        cross = self.paper(snapshot, "p07")
        self.assertEqual(
            cross["categories"], ["理论与方法", "综述与数据"]
        )
        self.assertIsNone(self.paper(snapshot, "p13")["note"])

    def test_attachment_status_matrix(self):
        snapshot = self.snapshot()

        def status(paper_id, role):
            return self.attachment(
                self.paper(snapshot, paper_id), role
            )["status"]

        expected = {
            ("p01", "original"): catalog.STATUS_AVAILABLE,
            ("p01", "translation"): catalog.STATUS_AVAILABLE,
            ("p01", "supplement"): catalog.STATUS_AVAILABLE,
            ("p04", "translation"): catalog.STATUS_AVAILABLE,
            ("p05", "translation"): catalog.STATUS_MISSING,
            ("p06", "translation"): catalog.STATUS_MISSING,
            ("p06", "supplement"): catalog.STATUS_AVAILABLE,
            ("p07", "translation"): catalog.STATUS_NOT_EXPECTED,
            ("p07", "supplement"): catalog.STATUS_MISSING,
            ("p08", "supplement"): catalog.STATUS_MISSING,
            ("p09", "supplement"): catalog.STATUS_NOT_EXPECTED,
            ("p20", "original"): catalog.STATUS_AVAILABLE,
            ("p21", "original"): catalog.STATUS_MISSING,
            ("p24", "original"): catalog.STATUS_MISSING,
            ("p24", "translation"): catalog.STATUS_NOT_EXPECTED,
        }
        for (paper_id, role), expected_status in expected.items():
            with self.subTest(paper_id=paper_id, role=role):
                self.assertEqual(status(paper_id, role), expected_status)

        totals = {
            status: sum(
                1
                for paper in snapshot["papers"]
                for attachment in paper["attachments"]
                if attachment["status"] == status
            )
            for status in (
                catalog.STATUS_AVAILABLE,
                catalog.STATUS_MISSING,
                catalog.STATUS_NOT_EXPECTED,
                catalog.STATUS_UNAVAILABLE,
            )
        }
        self.assertEqual(
            totals,
            {
                catalog.STATUS_AVAILABLE: 30,
                catalog.STATUS_MISSING: 8,
                catalog.STATUS_NOT_EXPECTED: 34,
                catalog.STATUS_UNAVAILABLE: 0,
            },
        )

    def test_partial_flags_follow_declared_missing_files(self):
        snapshot = self.snapshot()
        partial = {
            paper["id"] for paper in snapshot["papers"] if paper["partial"]
        }
        self.assertEqual(
            partial, {"p05", "p06", "p07", "p08", "p21", "p22", "p23", "p24"}
        )

    def test_paths_are_vault_relative_and_observations_match_declarations(self):
        snapshot = self.snapshot()
        manifest = self.manifest()
        declared = {
            paper["id"]: paper for paper in manifest["papers"]
        }
        for paper in snapshot["papers"]:
            note = paper["note"]
            if note is not None:
                self.assertTrue(note["path"].startswith("Handwritten/"))
                self.assertNotIn("\\", note["path"])
                self.assertFalse(note["path"].startswith("/"))
                declaration = declared[paper["id"]]["note"]
                self.assertEqual(
                    note["declared_sha256"], declaration["sha256"]
                )
                if note["status"] == catalog.STATUS_AVAILABLE:
                    self.assertEqual(
                        note["sha256"],
                        hashlib.sha256(
                            self.vault_path(note["path"]).read_bytes()
                        ).hexdigest(),
                    )
                    self.assertEqual(note["sha256"], declaration["sha256"])
            for attachment in paper["attachments"]:
                path = attachment["path"]
                if path is None:
                    self.assertEqual(
                        attachment["status"], catalog.STATUS_NOT_EXPECTED
                    )
                    continue
                self.assertTrue(path.startswith("Assets/"))
                self.assertNotIn("\\", path)
                self.assertFalse(path.startswith("/"))
                declaration = next(
                    entry
                    for entry in declared[paper["id"]]["attachments"]
                    if entry["role"] == attachment["role"]
                )
                self.assertEqual(
                    attachment.get("declared_sha256"), declaration["sha256"]
                )
                self.assertEqual(
                    attachment.get("declared_bytes"), declaration["bytes"]
                )
                if declaration["sha256"] is not None:
                    payload = self.vault_path(path).read_bytes()
                    self.assertEqual(
                        attachment["sha256"],
                        hashlib.sha256(payload).hexdigest(),
                    )
                    self.assertEqual(attachment["bytes"], len(payload))

    def test_every_available_attachment_is_a_valid_minimal_pdf(self):
        snapshot = self.snapshot()
        available = [
            attachment
            for paper in snapshot["papers"]
            for attachment in paper["attachments"]
            if attachment["status"] == catalog.STATUS_AVAILABLE
        ]
        self.assertEqual(len(available), 30)
        for attachment in available:
            with self.subTest(path=attachment["path"]):
                payload = self.vault_path(attachment["path"]).read_bytes()
                self.assertTrue(payload.startswith(b"%PDF-1.4\n"))
                self.assertTrue(payload.endswith(b"%%EOF\n"))
                self.assertIn(b"\nxref\n0 6\n", payload)
                tail = payload.rsplit(b"startxref\n", 1)
                self.assertEqual(len(tail), 2)
                offset = int(tail[1].split(b"\n", 1)[0])
                self.assertEqual(payload[offset:offset + 4], b"xref")
                self.assertEqual(
                    attachment["sha256"],
                    hashlib.sha256(payload).hexdigest(),
                )

    def test_source_provenance_splits_declaration_and_observation(self):
        snapshot = self.snapshot()
        source_payload = (self.root / catalog.SOURCE_NAME).read_bytes()
        catalog_payload = (self.root / catalog.CATALOG_NAME).read_bytes()
        self.assertEqual(
            snapshot["source"]["sha256"],
            hashlib.sha256(source_payload).hexdigest(),
        )
        self.assertEqual(
            snapshot["source"]["manifest_sha256"],
            hashlib.sha256(catalog_payload).hexdigest(),
        )
        self.assertEqual(snapshot["source"]["label"], "合成演示导出（24 篇）")

        paper = self.paper(snapshot, "p01")
        self.assertEqual(
            paper["provenance"]["export_sha256"],
            snapshot["source"]["sha256"],
        )
        self.assertEqual(paper["provenance"]["index"], 0)
        self.assertEqual(paper["provenance"]["observed_index"], 0)
        self.assertTrue(paper["provenance"]["source_match"])
        self.assertRegex(
            paper["provenance"]["record_sha256"], r"^[0-9a-f]{64}$"
        )

    def test_snapshot_is_json_serializable_and_fresh_each_read(self):
        snapshot = self.snapshot()
        json.dumps(snapshot, ensure_ascii=False)
        snapshot["papers"][0]["title"] = "mutated"
        second = self.snapshot()
        self.assertEqual(
            second["papers"][0]["title"],
            "合成文献样本 01：分类与附件浏览演示",
        )


class VersionTests(WorkspaceCase):
    def test_version_is_stable_and_changes_with_content(self):
        first = self.snapshot()
        second = self.snapshot()
        self.assertRegex(first["version"], r"^[0-9a-f]{64}$")
        self.assertEqual(first, second)

        note = self.vault / "Handwritten" / "p01.md"
        original = note.read_bytes()
        note.write_bytes(original + b"\nappend\n")
        changed = self.snapshot()
        self.assertNotEqual(changed["version"], first["version"])
        self.assertEqual(
            self.paper(changed, "p01")["note"]["status"],
            catalog.STATUS_UNAVAILABLE,
        )
        self.assertTrue(self.paper(changed, "p01")["partial"])

        note.write_bytes(original)
        restored = self.snapshot()
        self.assertEqual(restored["version"], first["version"])
        self.assertEqual(restored, first)

    def test_version_does_not_bind_file_timestamps(self):
        first = self.snapshot()
        os.utime(self.root / catalog.SOURCE_NAME, None)
        os.utime(self.vault / "Handwritten" / "p01.md", None)
        self.assertEqual(self.snapshot()["version"], first["version"])


# ---------------------------------------------------------------------------
# Local observation failures and source drift
# ---------------------------------------------------------------------------


class ObservationTests(WorkspaceCase):
    def test_removed_attachment_is_missing_and_not_counted(self):
        before = self.snapshot()
        target = self.vault / "Assets" / "p01-original.pdf"
        os.unlink(target)
        snapshot = self.snapshot()
        attachment = self.attachment(
            self.paper(snapshot, "p01"), "original"
        )
        self.assertEqual(attachment["status"], catalog.STATUS_MISSING)
        self.assertNotIn("sha256", attachment)
        self.assertNotIn("bytes", attachment)
        self.assertTrue(self.paper(snapshot, "p01")["partial"])
        self.assertEqual(snapshot["counts"]["attachments"], 29)
        self.assertNotEqual(snapshot["version"], before["version"])

    def test_changed_attachment_is_unavailable_with_observed_bytes(self):
        target = self.vault / "Assets" / "p01-original.pdf"
        target.write_bytes(b"replacement")
        snapshot = self.snapshot()
        attachment = self.attachment(
            self.paper(snapshot, "p01"), "original"
        )
        self.assertEqual(attachment["status"], catalog.STATUS_UNAVAILABLE)
        self.assertEqual(
            attachment["sha256"],
            hashlib.sha256(b"replacement").hexdigest(),
        )
        self.assertEqual(attachment["bytes"], len(b"replacement"))
        self.assertNotEqual(
            attachment["sha256"], attachment["declared_sha256"]
        )
        self.assertEqual(snapshot["counts"]["attachments"], 29)
        self.assertTrue(self.paper(snapshot, "p01")["partial"])

    def test_unexpected_file_at_a_missing_declaration_is_unavailable(self):
        target = self.vault / "Assets" / "p21-original.pdf"
        self.assertFalse(target.exists())
        target.write_bytes(b"unexpected")
        snapshot = self.snapshot()
        attachment = self.attachment(
            self.paper(snapshot, "p21"), "original"
        )
        self.assertEqual(attachment["status"], catalog.STATUS_UNAVAILABLE)
        self.assertEqual(attachment["bytes"], len(b"unexpected"))
        self.assertNotIn("declared_sha256", attachment)
        self.assertTrue(self.paper(snapshot, "p21")["partial"])

    def test_removed_note_is_missing_and_not_counted(self):
        os.unlink(self.vault / "Handwritten" / "p03.md")
        snapshot = self.snapshot()
        note = self.paper(snapshot, "p03")["note"]
        self.assertEqual(note["status"], catalog.STATUS_MISSING)
        self.assertTrue(self.paper(snapshot, "p03")["partial"])
        self.assertEqual(snapshot["counts"]["notes"], 11)

    def test_changed_note_is_unavailable(self):
        note = self.vault / "Handwritten" / "p02.md"
        note.write_bytes(b"changed")
        snapshot = self.snapshot()
        entry = self.paper(snapshot, "p02")["note"]
        self.assertEqual(entry["status"], catalog.STATUS_UNAVAILABLE)
        self.assertEqual(
            entry["sha256"], hashlib.sha256(b"changed").hexdigest()
        )
        self.assertTrue(self.paper(snapshot, "p02")["partial"])

    def test_symlinked_note_is_rejected_if_supported(self):
        link = self.vault / "Handwritten" / "p01.md"
        target = self.vault / "Handwritten" / "p02.md"
        os.unlink(link)
        self.skip_unless_symlinks(target, link)
        with self.assertRaises(ValueError):
            self.snapshot()


class SourceDriftTests(WorkspaceCase):
    def test_changed_source_marks_every_paper_partial(self):
        before = self.snapshot()
        records = self.source_records()
        records[0]["title"] = "来源已更改的题名"
        self.save_source(records)

        snapshot = self.snapshot()
        self.assertNotEqual(
            snapshot["source"]["sha256"], before["source"]["sha256"]
        )
        self.assertTrue(all(paper["partial"] for paper in snapshot["papers"]))
        paper = self.paper(snapshot, "p01")
        self.assertEqual(paper["title"], "来源已更改的题名")
        self.assertFalse(paper["provenance"]["source_match"])
        self.assertEqual(
            paper["provenance"]["export_sha256"],
            before["source"]["sha256"],
        )
        self.assertEqual(paper["provenance"]["observed_index"], 0)
        self.assertEqual(snapshot["counts"]["papers"], 24)
        self.assertEqual(snapshot["counts"]["attachments"], 30)

    def test_removed_record_leaves_null_fields_for_that_paper(self):
        records = self.source_records()
        self.save_source(
            [record for record in records if record["id"] != "p05"]
        )
        snapshot = self.snapshot()
        paper = self.paper(snapshot, "p05")
        for field in (
            "title",
            "authors",
            "year",
            "doi",
            "citation_key",
            "type",
        ):
            self.assertIsNone(paper[field], field)
        provenance = paper["provenance"]
        self.assertFalse(provenance["source_match"])
        self.assertIsNone(provenance["observed_index"])
        self.assertIsNone(provenance["record_sha256"])
        self.assertTrue(paper["partial"])
        self.assertEqual(
            paper["note"]["status"], catalog.STATUS_AVAILABLE
        )
        self.assertEqual(
            self.paper(snapshot, "p06")["provenance"]["observed_index"], 4
        )

    def test_ambiguous_record_id_leaves_null_fields(self):
        records = self.source_records()
        records.append(dict(records[0]))
        self.save_source(records)
        snapshot = self.snapshot()
        paper = self.paper(snapshot, "p01")
        self.assertIsNone(paper["title"])
        self.assertIsNone(paper["provenance"]["observed_index"])
        self.assertTrue(paper["partial"])
        self.assertIsNotNone(self.paper(snapshot, "p02")["title"])

    def test_invalid_source_raises_value_error(self):
        source = self.root / catalog.SOURCE_NAME
        source.write_bytes(b"{not json")
        with self.assertRaises(ValueError):
            self.snapshot()
        source.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_missing_or_non_file_source_raises(self):
        source = self.root / catalog.SOURCE_NAME
        os.unlink(source)
        with self.assertRaises(FileNotFoundError):
            self.snapshot()
        source.mkdir()
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_source_larger_than_the_csl_limit_is_rejected(self):
        (self.root / catalog.SOURCE_NAME).write_bytes(
            b"[" + b" " * (1024 * 1024) + b"]"
        )
        with self.assertRaises(ValueError):
            self.snapshot()


# ---------------------------------------------------------------------------
# Workspace identity and manifest rejection
# ---------------------------------------------------------------------------


class IdentityTests(WorkspaceCase):
    def test_read_catalog_requires_the_marker_workspace_id(self):
        with self.assertRaises(ValueError):
            catalog.read_catalog(self.root, "0" * 32)
        with self.assertRaises(ValueError):
            catalog.read_catalog(self.root, self.workspace_id.upper())
        with self.assertRaises(ValueError):
            catalog.read_catalog(self.root, "not-a-workspace-id")
        with self.assertRaises(ValueError):
            catalog.read_catalog(self.root, None)

    def test_marker_change_blocks_the_old_identity(self):
        root_marker = self.root / catalog.MARKER_NAME
        vault_marker = self.vault / catalog.MARKER_NAME

        value = json.loads(root_marker.read_bytes())
        value["workspace_id"] = "a" * 32
        root_marker.write_bytes(_json_payload(value))
        with self.assertRaises(ValueError):
            catalog.open_workspace(self.root)
        with self.assertRaises(ValueError):
            catalog.read_catalog(self.root, self.workspace_id)

        vault_marker.write_bytes(_json_payload(value))
        self.assertEqual(catalog.open_workspace(self.root), "a" * 32)
        with self.assertRaises(ValueError):
            catalog.read_catalog(self.root, self.workspace_id)

    def test_missing_catalog_raises(self):
        os.unlink(self.root / catalog.CATALOG_NAME)
        with self.assertRaises(FileNotFoundError):
            self.snapshot()

    def test_manifest_rejects_wrong_identity_and_kind(self):
        mutate = (
            lambda manifest: manifest.__setitem__("kind", "other"),
            lambda manifest: manifest.__setitem__("schema_version", 2),
            lambda manifest: manifest.__setitem__("workspace_id", "b" * 32),
            lambda manifest: manifest.__setitem__(
                "source", {"path": "other.json", "sha256": "c" * 64, "label": "x"}
            ),
        )
        for change in mutate:
            with self.subTest(change=change):
                manifest = json.loads(self._original_manifest)
                change(manifest)
                self.save_manifest(manifest)
                with self.assertRaises(ValueError):
                    self.snapshot()

    def test_manifest_rejects_escaping_note_paths(self):
        cases = (
            "../evil.md",
            "/absolute.md",
            "C:/absolute.md",
            "C:relative.md",
            "Handwritten\\evil.md",
            "Handwritten/./evil.md",
            "Handwritten//evil.md",
            "Handwritten/../evil.md",
            "Handwritten/evil:stream.md",
            "",
        )
        for bad in cases:
            with self.subTest(path=bad):
                manifest = json.loads(self._original_manifest)
                manifest["papers"][0]["note"]["path"] = bad
                self.save_manifest(manifest)
                with self.assertRaises(ValueError):
                    self.snapshot()

    def test_manifest_rejects_escaping_attachment_paths(self):
        cases = (
            "../evil.pdf",
            "/absolute.pdf",
            "Assets\\evil.pdf",
            "Assets/./evil.pdf",
            "Assets/../evil.pdf",
            "C:/evil.pdf",
        )
        for bad in cases:
            with self.subTest(path=bad):
                manifest = json.loads(self._original_manifest)
                manifest["papers"][0]["attachments"][0]["path"] = bad
                self.save_manifest(manifest)
                with self.assertRaises(ValueError):
                    self.snapshot()

    def test_manifest_rejects_malformed_declarations(self):
        def set_category_member(manifest):
            manifest["categories"][0]["paper_ids"][0] = "p99"

        def duplicate_paper(manifest):
            manifest["papers"].append(dict(manifest["papers"][0]))

        def duplicate_index(manifest):
            manifest["papers"][1]["index"] = 0

        def duplicate_role(manifest):
            attachments = manifest["papers"][0]["attachments"]
            attachments[1]["role"] = attachments[0]["role"]

        def absent_with_digest(manifest):
            attachment = manifest["papers"][0]["attachments"][1]
            attachment["path"] = None

        def malformed_note_digest(manifest):
            manifest["papers"][0]["note"]["sha256"] = "XYZ"

        def one_sided_attachment(manifest):
            manifest["papers"][0]["attachments"][0]["bytes"] = None

        def negative_bytes(manifest):
            manifest["papers"][0]["note"]["bytes"] = -1

        def boolean_bytes(manifest):
            manifest["papers"][0]["note"]["bytes"] = True

        for change in (
            set_category_member,
            duplicate_paper,
            duplicate_index,
            duplicate_role,
            absent_with_digest,
            malformed_note_digest,
            one_sided_attachment,
            negative_bytes,
            boolean_bytes,
        ):
            with self.subTest(change=change.__name__):
                manifest = json.loads(self._original_manifest)
                change(manifest)
                self.save_manifest(manifest)
                with self.assertRaises(ValueError):
                    self.snapshot()

    def test_manifest_fingerprint_mismatch_is_reported_not_rejected(self):
        manifest = json.loads(self._original_manifest)
        manifest["papers"][0]["note"]["sha256"] = "0" * 64
        self.save_manifest(manifest)
        snapshot = self.snapshot()
        note = self.paper(snapshot, "p01")["note"]
        self.assertEqual(note["status"], catalog.STATUS_UNAVAILABLE)
        self.assertEqual(note["declared_sha256"], "0" * 64)
        self.assertNotEqual(note["sha256"], "0" * 64)
        self.assertTrue(self.paper(snapshot, "p01")["partial"])
        self.assertEqual(snapshot["counts"]["notes"], 11)

    def test_manifest_catalog_with_invalid_json_is_rejected(self):
        (self.root / catalog.CATALOG_NAME).write_bytes(b"[]")
        with self.assertRaises(ValueError):
            self.snapshot()


if __name__ == "__main__":
    unittest.main()
