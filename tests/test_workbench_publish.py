"""Synthetic-only tests for the P1 single-generator publisher.

Every test creates a new synthetic workspace. No test reads user data, writes
outside its temporary directory, touches the network, the read-only reference
tree, or the Git index.

The publisher is intentionally below the service layer: approval, execution
intent, leases and the active-batch record belong to ``_workbench_state``.
These tests therefore drive frozen plans directly and inspect the generated,
backup and restore trees byte by byte.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

import _support

from rla import _workbench_catalog as catalog
from rla import _workbench_publish as publisher


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonical(value: object) -> bytes:
    return publisher._canonical(value)


def compact_sha256(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return sha256(payload)


def tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        entry.relative_to(root).as_posix(): entry.read_bytes()
        for entry in sorted(root.rglob("*"))
        if entry.is_file()
    }


class WorkspaceCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="rla-publish-test-")
        self.base = Path(self._temp.name)
        self.root = self.base / "workspace"
        self.workspace_id = catalog.init_demo(self.root)
        self.vault = self.root / catalog.VAULT_NAME
        self.generated = self.vault / "Generated"
        self.snapshot = catalog.read_catalog(self.root, self.workspace_id)

    def tearDown(self):
        self._temp.cleanup()

    def new_batch(self) -> str:
        return uuid.uuid4().hex

    def build(
        self,
        active: dict | None = None,
        snapshot: dict | None = None,
        batch: str | None = None,
    ) -> dict:
        return publisher.build_plan(
            self.root,
            self.snapshot if snapshot is None else snapshot,
            active,
            self.new_batch() if batch is None else batch,
        )

    def target(self, batch: str) -> Path:
        return self.generated / batch

    def vault_path(self, relative: str) -> Path:
        return self.vault / Path(*relative.split("/"))

    def changes_by_name(self, plan: dict) -> dict[str, dict]:
        return {
            change["path"].rsplit("/", 1)[-1]: change
            for change in plan["changes"]
        }

    def conflicts(
        self,
        items: list[dict],
        *,
        kind: str | None = None,
        path: str | None = None,
    ) -> list[dict]:
        selected = [
            item
            for item in items
            if (kind is None or item.get("kind") == kind)
            and (path is None or item.get("path") == path)
        ]
        return selected

    def assert_incomplete(
        self,
        result: dict,
        reason: str,
        *,
        target_absent: bool = False,
    ) -> None:
        self.assertEqual(result["status"], "incomplete")
        self.assertIs(result["complete"], False)
        self.assertEqual(result["reason"], reason)
        if target_absent:
            self.assertFalse(os.path.lexists(self.target(result["batch_id"])))

    def publish(self, plan: dict) -> dict:
        return publisher.publish(self.root, plan)

    def reduced_snapshot(self) -> dict:
        """Return a valid snapshot without the last demo paper."""

        value = copy.deepcopy(self.snapshot)
        removed = value["papers"].pop()
        for category in value["categories"]:
            category["paper_ids"] = [
                paper_id
                for paper_id in category["paper_ids"]
                if paper_id != removed["id"]
            ]
        value["counts"] = {
            "papers": len(value["papers"]),
            "notes": sum(
                1
                for paper in value["papers"]
                if paper["note"] is not None
                and paper["note"]["status"] == "available"
            ),
            "attachments": sum(
                1
                for paper in value["papers"]
                for attachment in paper["attachments"]
                if attachment["status"] == "available"
            ),
        }
        body = {
            key: value[key]
            for key in ("source", "counts", "categories", "papers")
        }
        value["version"] = compact_sha256(body)
        return value

    def baseline_entries(self, batch: str, files: dict[str, bytes]) -> list[dict]:
        return [
            {
                "path": f"Generated/{batch}/{name}",
                "sha256": sha256(files[name]),
                "bytes": len(files[name]),
            }
            for name in sorted(files)
        ]


class FirstPublicationTests(WorkspaceCase):
    def test_build_is_read_only_and_freezes_every_document(self):
        plan = self.build()
        batch = plan["batch_id"]

        self.assertEqual(plan["kind"], publisher.PLAN_KIND)
        self.assertEqual(plan["schema_version"], publisher.SCHEMA_VERSION)
        self.assertEqual(plan["source_version"], self.snapshot["version"])
        self.assertIsNone(plan["previous_batch"])
        self.assertIsNone(plan["previous_plan_sha256"])
        self.assertEqual(plan["conflicts"], [])
        self.assertEqual(list(self.generated.iterdir()), [])
        self.assertFalse(os.path.lexists(self.root / "backups" / batch))

        hand_written = tree_bytes(self.vault / "Handwritten")
        assets = tree_bytes(self.vault / "Assets")
        self.assertEqual(len(hand_written), 12)
        self.assertEqual(len(assets), 30)
        self.assertEqual(tree_bytes(self.vault / "Handwritten"), hand_written)
        self.assertEqual(tree_bytes(self.vault / "Assets"), assets)

        self.assertEqual(len(plan["changes"]), 28)
        self.assertEqual(
            [change["path"].rsplit("/", 1)[-1] for change in plan["changes"]],
            ["Dashboard.md"]
            + [
                f"Category-{sha256(name.encode('utf-8'))}.md"
                for name in ("理论与方法", "实验与证据", "综述与数据")
            ]
            + [f"Paper-p{number:02d}.md" for number in range(1, 25)],
        )
        for change in plan["changes"]:
            self.assertTrue(
                change["path"].startswith(f"Generated/{batch}/")
            )
            self.assertIsNone(change["before_path"])
            self.assertIsNone(change["before_sha256"])
            self.assertIsNone(change["before"])
            after_bytes = change["after"].encode("utf-8")
            self.assertEqual(change["after_sha256"], sha256(after_bytes))
            self.assertIn("--- /dev/null\n", change["diff"])
            self.assertIn(f"+++ {change['path']}\n", change["diff"])
            self.assertTrue(change["after"].endswith("\n"))

        content = plan["manifest"]["content"]
        expected_files = sorted(
            (
                {
                    "path": change["path"],
                    "sha256": change["after_sha256"],
                    "bytes": len(change["after"].encode("utf-8")),
                }
                for change in plan["changes"]
            ),
            key=lambda item: item["path"],
        )
        self.assertEqual(content["files"], expected_files)
        self.assertEqual(content["kind"], publisher.MANIFEST_KIND)
        self.assertEqual(content["batch_id"], batch)
        self.assertEqual(content["source_version"], self.snapshot["version"])
        self.assertIsNone(content["previous_batch"])
        manifest_bytes = canonical(content)
        self.assertEqual(plan["manifest"]["bytes"], len(manifest_bytes))
        self.assertEqual(plan["manifest"]["sha256"], sha256(manifest_bytes))
        self.assertEqual(
            plan["manifest"]["path"], f"Generated/{batch}/manifest.json"
        )
        self.assertEqual(
            plan["recovery"],
            {
                "scheme": publisher.RECOVERY_SCHEME,
                "target_dir": f"Generated/{batch}",
                "backup_dir": f"backups/{batch}",
                "restore_dir": f"restores/{batch}",
                "baseline": [],
                "rollback": plan["recovery"]["rollback"],
            },
        )
        self.assertIsInstance(plan["recovery"]["rollback"], str)

        text = self.changes_by_name(plan)["Dashboard.md"]["after"]
        counts = self.snapshot["counts"]
        self.assertIn("- 来源：合成演示导出（24 篇）", text)
        self.assertIn(f"- 来源摘要：`{self.snapshot['source']['sha256']}`", text)
        self.assertIn(f"- 快照版本：`{self.snapshot['version']}`", text)
        self.assertIn(f"- 生成批次：`{batch}`", text)
        self.assertIn(f"- 论文：{counts['papers']}", text)
        self.assertIn(f"- 笔记：{counts['notes']}", text)
        self.assertIn(f"- 附件：{counts['attachments']}", text)
        category_file = f"Category-{sha256('理论与方法'.encode('utf-8'))}.md"
        self.assertIn(f"[理论与方法](<{category_file}>)", text)
        self.assertIn(
            "[合成文献样本 01：分类与附件浏览演示](<Paper-p01.md>)",
            text,
        )
        self.assertIn("[可用](<../../Handwritten/p01.md>)", text)
        self.assertIn("[可用](<../../Assets/p01-original.pdf>)", text)

        before_publication = publisher.inspect_publication(self.root, plan)
        self.assertIs(before_publication["complete"], False)
        self.assertEqual(before_publication["effects"], [])
        self.assertEqual(
            {item["kind"] for item in before_publication["conflicts"]},
            {"missing", "recovery_missing"},
        )
        self.assertEqual(
            len([item for item in before_publication["conflicts"] if item["kind"] == "missing"]),
            29,
        )
        self.assertEqual(list(self.generated.iterdir()), [])

        round_trip = json.loads(json.dumps(plan))
        self.assertEqual(canonical(round_trip), canonical(plan))
        self.assertEqual(
            publisher.inspect_publication(self.root, round_trip)["conflicts"],
            before_publication["conflicts"],
        )

    def test_publish_creates_recovery_proof_and_a_complete_batch(self):
        plan = self.build()
        batch = plan["batch_id"]
        hand_written = tree_bytes(self.vault / "Handwritten")
        assets = tree_bytes(self.vault / "Assets")

        result = self.publish(plan)

        self.assertEqual(result["status"], "published")
        self.assertIs(result["complete"], True)
        self.assertIsNone(result["reason"])
        self.assertEqual(result["batch_id"], batch)
        self.assertEqual(result["previous_batch"], None)
        expected_names = sorted(
            [change["path"].rsplit("/", 1)[-1] for change in plan["changes"]]
            + ["manifest.json"]
        )
        self.assertEqual(
            sorted(entry.name for entry in self.target(batch).iterdir()),
            expected_names,
        )
        self.assertEqual(
            result["effects"],
            [
                f"vault/Generated/{batch}/{name}" for name in expected_names
            ],
        )

        manifest = plan["manifest"]
        self.assertEqual(
            self.vault_path(manifest["path"]).read_bytes(),
            canonical(manifest["content"]),
        )
        self.assertEqual(
            sha256(self.vault_path(manifest["path"]).read_bytes()),
            manifest["sha256"],
        )

        expected_baseline = {
            "kind": publisher.BASELINE_KIND,
            "schema_version": publisher.SCHEMA_VERSION,
            "batch_id": batch,
            "source_version": self.snapshot["version"],
            "previous_batch": None,
            "target_dir": f"Generated/{batch}",
            "entries": [],
        }
        backup_dir = self.root / "backups" / batch
        restore_dir = self.root / "restores" / batch
        self.assertEqual(
            sorted(entry.name for entry in backup_dir.iterdir()),
            ["baseline.json", "plan.json"],
        )
        self.assertEqual(
            sorted(entry.name for entry in restore_dir.iterdir()),
            ["baseline.json", "plan.json"],
        )
        self.assertEqual(
            (backup_dir / "plan.json").read_bytes(), canonical(plan)
        )
        baseline_bytes = canonical(expected_baseline)
        self.assertEqual(
            (backup_dir / "baseline.json").read_bytes(), baseline_bytes
        )
        for name in ("plan.json", "baseline.json"):
            self.assertEqual(
                (restore_dir / name).read_bytes(),
                (backup_dir / name).read_bytes(),
            )

        self.assertEqual(tree_bytes(self.vault / "Handwritten"), hand_written)
        self.assertEqual(tree_bytes(self.vault / "Assets"), assets)

        inspection = publisher.inspect_publication(self.root, plan)
        self.assertIs(inspection["complete"], True)
        self.assertEqual(inspection["conflicts"], [])
        self.assertEqual(inspection["effects"], result["effects"])
        self.assertIn(
            f"vault/Generated/{batch}/manifest.json", inspection["effects"]
        )
        self.assertEqual(publisher.inspect_drift(self.root, plan), [])
        self.assertEqual(publisher.inspect_drift(self.root, None), [])

    def test_replay_reports_success_without_touching_any_file(self):
        plan = self.build()
        batch = plan["batch_id"]
        first = self.publish(plan)
        self.assertEqual(first["status"], "published")

        before = {
            path.relative_to(self.root).as_posix(): (
                path.read_bytes(),
                path.stat().st_mtime_ns,
            )
            for path in sorted(self.root.rglob("*"))
            if path.is_file()
        }
        second = self.publish(plan)
        self.assertEqual(second["status"], "already_published")
        self.assertIs(second["complete"], True)
        self.assertIsNone(second["reason"])
        self.assertEqual(second["effects"], first["effects"])
        after = {
            path.relative_to(self.root).as_posix(): (
                path.read_bytes(),
                path.stat().st_mtime_ns,
            )
            for path in sorted(self.root.rglob("*"))
            if path.is_file()
        }
        self.assertEqual(after, before)
        self.assertEqual(
            sorted(entry.name for entry in (self.root / "backups" / batch).iterdir()),
            ["baseline.json", "plan.json"],
        )

    def test_generated_pages_link_handwritten_and_asset_files(self):
        plan = self.build()
        self.publish(plan)
        batch = plan["batch_id"]

        paper = (self.target(batch) / "Paper-p01.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("# 合成文献样本 01：分类与附件浏览演示", paper)
        self.assertIn("| DOI | 10.5555/rla.demo.01 |", paper)
        self.assertIn(
            f"[理论与方法](<Category-{sha256('理论与方法'.encode('utf-8'))}.md>)",
            paper,
        )
        self.assertIn(
            "[打开手写笔记](<../../Handwritten/p01.md>)", paper
        )
        self.assertEqual(paper.count("[打开文件](<../../Assets/"), 3)
        self.assertIn("../../Assets/p01-original.pdf", paper)
        self.assertIn("../../Assets/p01-translation.pdf", paper)
        self.assertIn("../../Assets/p01-supplement.pdf", paper)
        self.assertIn("[返回 Dashboard](<Dashboard.md>)", paper)

        partial = (self.target(batch) / "Paper-p21.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("- 原文：缺失", partial)
        self.assertIn("- 译文：未预设", partial)
        self.assertIn("- 补充材料：未预设", partial)
        self.assertIn("- （未记录手写笔记）", partial)
        self.assertNotIn("[打开文件]", partial)
        self.assertIn("| 状态 | 部分结果 |", partial)

        category_file = f"Category-{sha256('理论与方法'.encode('utf-8'))}.md"
        category = (self.target(batch) / category_file).read_text(
            encoding="utf-8"
        )
        self.assertIn("# 分类：理论与方法", category)
        self.assertIn(
            "[合成文献样本 01：分类与附件浏览演示](<Paper-p01.md>)",
            category,
        )
        self.assertIn("[返回 Dashboard](<Dashboard.md>)", category)


class NewBatchTests(WorkspaceCase):
    def test_second_batch_freezes_actual_before_bytes(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        first_bytes = {
            entry.name: entry.read_bytes()
            for entry in self.target(first_batch).iterdir()
        }
        first_files = tree_bytes(self.target(first_batch))

        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]

        self.assertEqual(second_plan["previous_batch"], first_batch)
        self.assertEqual(
            second_plan["previous_plan_sha256"], compact_sha256(first_plan)
        )
        self.assertEqual(second_plan["source_version"], first_plan["source_version"])
        self.assertEqual(second_plan["conflicts"], [])
        self.assertEqual(
            second_plan["manifest"]["content"]["previous_batch"], first_batch
        )
        for change in second_plan["changes"]:
            name = change["path"].rsplit("/", 1)[-1]
            self.assertEqual(
                change["before_path"], f"Generated/{first_batch}/{name}"
            )
            self.assertEqual(change["before_sha256"], sha256(first_bytes[name]))
            self.assertEqual(
                change["before"], first_bytes[name].decode("utf-8")
            )
            if name == "Dashboard.md":
                self.assertNotEqual(change["before"], change["after"])
                self.assertIn(f"- 生成批次：`{second_batch}`", change["after"])
                self.assertIn(f"- 生成批次：`{first_batch}`", change["before"])
                self.assertIn("+++ ", change["diff"])
            else:
                self.assertEqual(change["before"], change["after"])
                self.assertEqual(change["diff"], "")

        expected_baseline = self.baseline_entries(first_batch, first_files)
        self.assertEqual(second_plan["recovery"]["baseline"], expected_baseline)
        self.assertIn(first_batch, second_plan["recovery"]["rollback"])
        self.assertNotIn("移除 Generated/", second_plan["recovery"]["rollback"])

        result = self.publish(second_plan)
        self.assertEqual(result["status"], "published")
        self.assertIs(result["complete"], True)
        self.assertEqual(tree_bytes(self.target(first_batch)), first_files)
        self.assertTrue(
            publisher.inspect_publication(self.root, first_plan)["complete"]
        )
        self.assertTrue(
            publisher.inspect_publication(self.root, second_plan)["complete"]
        )
        self.assertEqual(publisher.inspect_drift(self.root, first_plan), [])
        self.assertEqual(publisher.inspect_drift(self.root, second_plan), [])

        backup_baseline = (
            self.root / "backups" / second_batch / publisher.BASELINE_SUBDIR
        )
        restore_baseline = (
            self.root / "restores" / second_batch / publisher.BASELINE_SUBDIR
        )
        self.assertEqual(
            set(tree_bytes(backup_baseline)), set(first_bytes)
        )
        self.assertEqual(tree_bytes(backup_baseline), first_files)
        self.assertEqual(tree_bytes(restore_baseline), first_files)
        self.assertEqual(
            (self.root / "backups" / second_batch / "baseline.json").read_bytes(),
            canonical(
                {
                    "kind": publisher.BASELINE_KIND,
                    "schema_version": publisher.SCHEMA_VERSION,
                    "batch_id": second_batch,
                    "source_version": self.snapshot["version"],
                    "previous_batch": first_batch,
                    "target_dir": f"Generated/{second_batch}",
                    "entries": expected_baseline,
                }
            ),
        )
        self.assertEqual(
            (self.root / "restores" / second_batch / "baseline.json").read_bytes(),
            (self.root / "backups" / second_batch / "baseline.json").read_bytes(),
        )

    def test_second_batch_backs_up_files_that_it_does_not_regenerate(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        first_files = tree_bytes(self.target(first_batch))
        old_only_name = "Paper-p24.md"
        self.assertIn(old_only_name, first_files)

        reduced = self.reduced_snapshot()
        second_plan = self.build(active=first_plan, snapshot=reduced)
        second_batch = second_plan["batch_id"]
        second_names = {
            change["path"].rsplit("/", 1)[-1]
            for change in second_plan["changes"]
        }
        self.assertNotIn(old_only_name, second_names)
        self.assertEqual(second_plan["source_version"], reduced["version"])

        expected = self.baseline_entries(first_batch, first_files)
        self.assertEqual(second_plan["recovery"]["baseline"], expected)
        manifest_entry = next(
            entry
            for entry in expected
            if entry["path"].endswith("/manifest.json")
        )
        self.assertEqual(
            manifest_entry["sha256"], first_plan["manifest"]["sha256"]
        )
        self.assertEqual(manifest_entry["bytes"], first_plan["manifest"]["bytes"])

        result = self.publish(second_plan)
        self.assertEqual(result["status"], "published")
        self.assertIs(result["complete"], True)
        self.assertEqual(result["previous_batch"], first_batch)
        self.assertNotIn(
            f"vault/Generated/{second_batch}/{old_only_name}", result["effects"]
        )
        self.assertIn(
            f"vault/Generated/{second_batch}/manifest.json", result["effects"]
        )
        self.assertEqual(tree_bytes(self.target(first_batch)), first_files)

        backup_baseline = (
            self.root / "backups" / second_batch / publisher.BASELINE_SUBDIR
        )
        restore_baseline = (
            self.root / "restores" / second_batch / publisher.BASELINE_SUBDIR
        )
        self.assertEqual(tree_bytes(backup_baseline), first_files)
        self.assertEqual(tree_bytes(restore_baseline), first_files)
        self.assertEqual(
            (backup_baseline / old_only_name).read_bytes(),
            first_files[old_only_name],
        )
        self.assertEqual(
            (restore_baseline / old_only_name).read_bytes(),
            first_files[old_only_name],
        )
        self.assertEqual(
            (backup_baseline / "manifest.json").read_bytes(),
            first_files["manifest.json"],
        )
        self.assertEqual(
            publisher.inspect_publication(self.root, second_plan)["complete"], True
        )
        self.assertEqual(publisher.inspect_drift(self.root, second_plan), [])

    def test_corrupted_second_batch_recovery_is_rejected_without_repair(self):
        first_plan = self.build()
        self.assertEqual(self.publish(first_plan)["status"], "published")
        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]
        self.assertEqual(self.publish(second_plan)["status"], "published")

        first_batch = first_plan["batch_id"]
        original = (
            self.target(first_batch) / "Paper-p01.md"
        ).read_bytes()
        entry = next(
            item
            for item in second_plan["recovery"]["baseline"]
            if item["path"] == f"Generated/{first_batch}/Paper-p01.md"
        )
        restore_file = (
            self.root
            / "restores"
            / second_batch
            / publisher.BASELINE_SUBDIR
            / "Paper-p01.md"
        )
        restore_file.write_bytes(original + b"corrupt restore\n")
        backup_file = (
            self.root
            / "backups"
            / second_batch
            / publisher.BASELINE_SUBDIR
            / "Paper-p02.md"
        )
        backup_file.unlink()

        inspection = publisher.inspect_publication(self.root, second_plan)
        self.assertIs(inspection["complete"], False)
        modified = self.conflicts(
            inspection["conflicts"],
            kind="modified",
            path=f"restores/{second_batch}/baseline/Paper-p01.md",
        )
        self.assertEqual(len(modified), 1)
        self.assertEqual(modified[0]["expected_sha256"], entry["sha256"])
        self.assertEqual(
            modified[0]["observed_sha256"],
            sha256(original + b"corrupt restore\n"),
        )
        missing = self.conflicts(
            inspection["conflicts"],
            kind="missing",
            path=f"backups/{second_batch}/baseline/Paper-p02.md",
        )
        self.assertEqual(len(missing), 1)
        self.assertIsNone(missing[0]["observed_sha256"])

        recovery_before = {
            "backup": tree_bytes(
                self.root
                / "backups"
                / second_batch
                / publisher.BASELINE_SUBDIR
            ),
            "restore": tree_bytes(
                self.root
                / "restores"
                / second_batch
                / publisher.BASELINE_SUBDIR
            ),
        }
        replay = self.publish(second_plan)
        self.assert_incomplete(replay, "batch_incomplete")
        self.assertEqual(
            tree_bytes(
                self.root
                / "backups"
                / second_batch
                / publisher.BASELINE_SUBDIR
            ),
            recovery_before["backup"],
        )
        self.assertEqual(
            tree_bytes(
                self.root
                / "restores"
                / second_batch
                / publisher.BASELINE_SUBDIR
            ),
            recovery_before["restore"],
        )
        self.assertTrue(
            publisher.inspect_publication(self.root, first_plan)["complete"]
        )


class DriftTests(WorkspaceCase):
    def test_drift_uses_actual_bytes_and_new_batch_preserves_the_scene(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")

        dashboard = self.target(first_batch) / "Dashboard.md"
        original_dashboard = dashboard.read_bytes()
        edited_dashboard = original_dashboard + "外部追加：不得覆盖\n".encode("utf-8")
        dashboard.write_bytes(edited_dashboard)

        paper = self.target(first_batch) / "Paper-p03.md"
        original_paper = paper.read_bytes()
        paper.unlink()

        unknown = self.target(first_batch) / "unknown.txt"
        unknown.write_bytes(b"external unknown\n")

        dashboard_path = f"Generated/{first_batch}/Dashboard.md"
        paper_path = f"Generated/{first_batch}/Paper-p03.md"
        unknown_path = f"Generated/{first_batch}/unknown.txt"

        drift = publisher.inspect_drift(self.root, first_plan)
        self.assertEqual(
            [item["path"] for item in drift],
            [dashboard_path, paper_path, unknown_path],
        )
        dashboard_conflict = drift[0]
        self.assertEqual(dashboard_conflict["kind"], "modified")
        self.assertEqual(
            dashboard_conflict["expected_sha256"], sha256(original_dashboard)
        )
        self.assertEqual(
            dashboard_conflict["observed_sha256"], sha256(edited_dashboard)
        )
        self.assertIn("外部追加", dashboard_conflict["diff"])
        paper_conflict = drift[1]
        self.assertEqual(paper_conflict["kind"], "missing")
        self.assertEqual(
            paper_conflict["expected_sha256"], sha256(original_paper)
        )
        self.assertIsNone(paper_conflict["observed_sha256"])
        self.assertIn("合成文献样本 03", paper_conflict["diff"])
        unknown_conflict = drift[2]
        self.assertEqual(unknown_conflict["kind"], "unknown")
        self.assertIsNone(unknown_conflict["expected_sha256"])
        self.assertEqual(
            unknown_conflict["observed_sha256"], sha256(b"external unknown\n")
        )
        self.assertIn("external unknown", unknown_conflict["diff"])

        second_plan = self.build(active=first_plan)
        self.assertEqual(second_plan["conflicts"], drift)
        second_changes = self.changes_by_name(second_plan)
        self.assertEqual(
            second_changes["Dashboard.md"]["before"], edited_dashboard.decode("utf-8")
        )
        self.assertEqual(
            second_changes["Dashboard.md"]["before_sha256"],
            sha256(edited_dashboard),
        )
        self.assertIsNone(second_changes["Paper-p03.md"]["before"])
        self.assertIsNone(second_changes["Paper-p03.md"]["before_sha256"])

        result = self.publish(second_plan)
        self.assertEqual(result["status"], "published")
        self.assertIs(result["complete"], True)
        self.assertEqual(dashboard.read_bytes(), edited_dashboard)
        self.assertFalse(os.path.lexists(paper))
        self.assertEqual(unknown.read_bytes(), b"external unknown\n")
        self.assertTrue(
            (self.target(second_plan["batch_id"]) / "Paper-p03.md").is_file()
        )

    def test_edit_between_plan_and_publish_blocks_target_creation(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]

        dashboard = self.target(first_batch) / "Dashboard.md"
        edited = dashboard.read_bytes() + "并发外部编辑\n".encode("utf-8")
        dashboard.write_bytes(edited)

        result = self.publish(second_plan)
        self.assert_incomplete(result, "precondition_changed", target_absent=True)
        self.assertFalse(os.path.lexists(self.root / "backups" / second_batch))
        self.assertFalse(os.path.lexists(self.root / "restores" / second_batch))
        baseline = self.conflicts(
            result["conflicts"],
            kind="baseline_changed",
            path=f"Generated/{first_batch}/Dashboard.md",
        )
        self.assertEqual(len(baseline), 1)
        self.assertEqual(baseline[0]["observed_sha256"], sha256(edited))
        self.assertIn("并发外部编辑", baseline[0]["diff"])
        self.assertEqual(dashboard.read_bytes(), edited)

        replacement = self.build(active=first_plan)
        replacement_result = self.publish(replacement)
        self.assertEqual(replacement_result["status"], "published")
        self.assertEqual(dashboard.read_bytes(), edited)
        self.assertEqual(
            self.conflicts(
                replacement["conflicts"],
                kind="modified",
                path=f"Generated/{first_batch}/Dashboard.md",
            )[0]["observed_sha256"],
            sha256(edited),
        )

    def test_new_previous_file_after_plan_blocks_publication(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]

        late = self.target(first_batch) / "late-external.txt"
        late.write_bytes(b"late external\n")
        result = self.publish(second_plan)
        self.assert_incomplete(result, "precondition_changed", target_absent=True)
        self.assertFalse(os.path.lexists(self.root / "backups" / second_batch))
        self.assertFalse(os.path.lexists(self.root / "restores" / second_batch))
        appeared = self.conflicts(
            result["conflicts"],
            kind="baseline_appeared",
            path=f"Generated/{first_batch}/late-external.txt",
        )
        self.assertEqual(len(appeared), 1)
        self.assertEqual(appeared[0]["observed_sha256"], sha256(b"late external\n"))
        self.assertEqual(late.read_bytes(), b"late external\n")

    def test_missing_previous_manifest_never_claims_recovery(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        (self.target(first_batch) / "manifest.json").unlink()

        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]
        self.assertTrue(second_plan["recovery"]["baseline"])
        self.assertFalse(
            any(
                entry["path"].endswith("/manifest.json")
                for entry in second_plan["recovery"]["baseline"]
            )
        )
        self.assertIn("未包含 manifest", second_plan["recovery"]["rollback"])

        result = self.publish(second_plan)
        self.assert_incomplete(
            result, "recovery_baseline_incomplete", target_absent=True
        )
        self.assertFalse(os.path.lexists(self.root / "backups" / second_batch))
        self.assertFalse(os.path.lexists(self.root / "restores" / second_batch))

    def test_missing_active_batch_keeps_drift_and_never_claims_recovery(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        shutil.rmtree(self.target(first_batch))

        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]
        self.assertEqual(second_plan["recovery"]["baseline"], [])
        self.assertEqual(len(second_plan["conflicts"]), 29)
        self.assertIn("恢复证据不完整", second_plan["recovery"]["rollback"])

        result = self.publish(second_plan)
        self.assert_incomplete(
            result, "recovery_baseline_missing", target_absent=True
        )
        self.assertFalse(os.path.lexists(self.root / "backups" / second_batch))
        self.assertFalse(os.path.lexists(self.root / "restores" / second_batch))

    def test_inspection_reports_effects_from_actual_observation(self):
        plan = self.build()
        batch = plan["batch_id"]
        self.assertEqual(self.publish(plan)["status"], "published")
        dashboard_path = f"vault/Generated/{batch}/Dashboard.md"

        dashboard = self.target(batch) / "Dashboard.md"
        edited = dashboard.read_bytes() + "外部编辑\n".encode("utf-8")
        dashboard.write_bytes(edited)
        report = publisher.inspect_publication(self.root, plan)
        self.assertIs(report["complete"], False)
        self.assertIn(dashboard_path, report["effects"])
        modified = self.conflicts(
            report["conflicts"],
            kind="modified",
            path=f"Generated/{batch}/Dashboard.md",
        )
        self.assertEqual(len(modified), 1)
        self.assertEqual(modified[0]["observed_sha256"], sha256(edited))
        self.assertIn("外部编辑", modified[0]["diff"])
        self.assertEqual(
            report["conflicts"], publisher.inspect_drift(self.root, plan)
        )

        paper = self.target(batch) / "Paper-p04.md"
        paper.unlink()
        report = publisher.inspect_publication(self.root, plan)
        self.assertNotIn(
            f"vault/Generated/{batch}/Paper-p04.md", report["effects"]
        )
        self.assertEqual(
            len(
                self.conflicts(
                    report["conflicts"],
                    kind="missing",
                    path=f"Generated/{batch}/Paper-p04.md",
                )
            ),
            1,
        )

        unknown = self.target(batch) / "extra.bin"
        unknown.write_bytes(b"extra\n")
        report = publisher.inspect_publication(self.root, plan)
        self.assertEqual(
            len(
                self.conflicts(
                    report["conflicts"],
                    kind="unknown",
                    path=f"Generated/{batch}/extra.bin",
                )
            ),
            1,
        )
        self.assertEqual(dashboard.read_bytes(), edited)
        self.assertFalse(os.path.lexists(paper))
        self.assertEqual(unknown.read_bytes(), b"extra\n")

    def test_recovery_copies_are_independently_verified(self):
        plan = self.build()
        batch = plan["batch_id"]
        self.assertEqual(self.publish(plan)["status"], "published")

        backup_plan = self.root / "backups" / batch / "plan.json"
        backup_plan.write_bytes(b"{}\n")
        report = publisher.inspect_publication(self.root, plan)
        self.assertIs(report["complete"], False)
        modified = self.conflicts(
            report["conflicts"],
            kind="modified",
            path=f"backups/{batch}/plan.json",
        )
        self.assertEqual(len(modified), 1)
        self.assertEqual(modified[0]["area"], "backups")
        self.assertIn("--- backups/", modified[0]["diff"])
        self.assertEqual(publisher.inspect_drift(self.root, plan), [])

        restore_baseline = self.root / "restores" / batch / "baseline.json"
        restore_baseline.unlink()
        report = publisher.inspect_publication(self.root, plan)
        missing = self.conflicts(
            report["conflicts"],
            kind="missing",
            path=f"restores/{batch}/baseline.json",
        )
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["area"], "restores")

        (self.root / "restores" / batch / "surplus.txt").write_bytes(b"x")
        report = publisher.inspect_publication(self.root, plan)
        unknown = self.conflicts(
            report["conflicts"],
            kind="unknown",
            path=f"restores/{batch}/surplus.txt",
        )
        self.assertEqual(len(unknown), 1)
        self.assertEqual(len(report["effects"]), 29)
        # Recovery inspection never repairs the generated batch.
        self.assertEqual(publisher.inspect_drift(self.root, plan), [])


class FailureTests(WorkspaceCase):
    def test_short_generated_write_leaves_an_incomplete_batch(self):
        plan = self.build()
        batch = plan["batch_id"]
        expected = self.changes_by_name(plan)["Paper-p05.md"]["after"].encode(
            "utf-8"
        )
        real_write = publisher.write_new

        def truncating_write(path, data):
            path = Path(path)
            if (
                path.name == "Paper-p05.md"
                and path.parent.name == batch
                and path.parent.parent.name == "Generated"
            ):
                real_write(path, data[: max(1, len(data) // 2)])
                return
            real_write(path, data)

        with mock.patch.object(publisher, "write_new", truncating_write):
            result = self.publish(plan)
        self.assert_incomplete(result, "generated_write_failed")
        target = self.target(batch)
        self.assertTrue(target.is_dir())
        written = (target / "Paper-p05.md").read_bytes()
        self.assertNotEqual(written, expected)
        self.assertEqual(written, expected[: max(1, len(expected) // 2)])
        self.assertFalse((target / "manifest.json").exists())
        self.assertFalse((target / "Paper-p06.md").exists())

        inspection = publisher.inspect_publication(self.root, plan)
        self.assertIs(inspection["complete"], False)
        self.assertIn(f"vault/Generated/{batch}/Paper-p05.md", inspection["effects"])
        self.assertNotIn(f"vault/Generated/{batch}/manifest.json", inspection["effects"])
        self.assertEqual(
            len(
                self.conflicts(
                    inspection["conflicts"],
                    kind="modified",
                    path=f"Generated/{batch}/Paper-p05.md",
                )
            ),
            1,
        )
        self.assertEqual(
            len(
                self.conflicts(
                    inspection["conflicts"],
                    kind="missing",
                    path=f"Generated/{batch}/manifest.json",
                )
            ),
            1,
        )

        retry = self.publish(plan)
        self.assert_incomplete(retry, "batch_incomplete")
        self.assertEqual((target / "Paper-p05.md").read_bytes(), written)
        self.assertFalse((target / "Paper-p06.md").exists())

    def test_truncated_restore_stops_before_the_target_is_created(self):
        plan = self.build()
        batch = plan["batch_id"]
        baseline_name = publisher.RECOVERY_BASELINE_NAME
        real_write = publisher.write_new

        def truncating_write(path, data):
            path = Path(path)
            if (
                path.name == baseline_name
                and path.parent.name == batch
                and path.parent.parent.name == "restores"
            ):
                real_write(path, data[:10])
                return
            real_write(path, data)

        with mock.patch.object(publisher, "write_new", truncating_write):
            result = self.publish(plan)
        self.assert_incomplete(result, "restore_write_failed")
        self.assertFalse(os.path.lexists(self.target(batch)))
        backup_baseline = self.root / "backups" / batch / baseline_name
        restore_baseline = self.root / "restores" / batch / baseline_name
        self.assertTrue(backup_baseline.is_file())
        self.assertTrue(restore_baseline.is_file())
        self.assertEqual(len(restore_baseline.read_bytes()), 10)
        self.assertNotEqual(
            restore_baseline.read_bytes(), backup_baseline.read_bytes()
        )

        inspection = publisher.inspect_publication(self.root, plan)
        self.assertIs(inspection["complete"], False)
        self.assertEqual(
            len(
                self.conflicts(
                    inspection["conflicts"],
                    kind="modified",
                    path=f"restores/{batch}/{baseline_name}",
                )
            ),
            1,
        )
        modified_paths = {
            item["path"]
            for item in inspection["conflicts"]
            if item["kind"] == "modified"
        }
        self.assertNotIn(f"backups/{batch}/{baseline_name}", modified_paths)
        self.assertIn(f"restores/{batch}/{baseline_name}", modified_paths)

        retry = self.publish(plan)
        self.assert_incomplete(retry, "recovery_exists", target_absent=True)
        self.assertEqual(len(restore_baseline.read_bytes()), 10)

    def test_manifest_is_written_last_and_read_back(self):
        plan = self.build()
        batch = plan["batch_id"]
        real_write = publisher.write_new

        def truncating_write(path, data):
            path = Path(path)
            if (
                path.name == "manifest.json"
                and path.parent.name == batch
                and path.parent.parent.name == "Generated"
            ):
                real_write(path, data[:7])
                return
            real_write(path, data)

        with mock.patch.object(publisher, "write_new", truncating_write):
            result = self.publish(plan)
        self.assert_incomplete(result, "manifest_write_failed")
        target = self.target(batch)
        for change in plan["changes"]:
            self.assertTrue(
                (target / change["path"].rsplit("/", 1)[-1]).is_file()
            )
        self.assertEqual((target / "manifest.json").read_bytes(), canonical(plan["manifest"]["content"])[:7])
        inspection = publisher.inspect_publication(self.root, plan)
        self.assertIs(inspection["complete"], False)
        self.assertIn(
            f"vault/Generated/{batch}/manifest.json", inspection["effects"]
        )
        self.assertEqual(
            len(
                self.conflicts(
                    inspection["conflicts"],
                    kind="modified",
                    path=f"Generated/{batch}/manifest.json",
                )
            ),
            1,
        )

    def test_second_batch_baseline_backup_short_write_keeps_the_first_batch(self):
        first_plan = self.build()
        first_batch = first_plan["batch_id"]
        self.assertEqual(self.publish(first_plan)["status"], "published")
        first_files = tree_bytes(self.target(first_batch))

        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]
        real_write = publisher.write_new

        def truncating_write(path, data):
            path = Path(path)
            if (
                path.name == "manifest.json"
                and path.parent.name == publisher.BASELINE_SUBDIR
                and path.parent.parent.name == second_batch
                and path.parent.parent.parent.name == "backups"
            ):
                real_write(path, data[: max(1, len(data) // 2)])
                return
            real_write(path, data)

        with mock.patch.object(publisher, "write_new", truncating_write):
            result = self.publish(second_plan)
        self.assert_incomplete(
            result, "baseline_backup_failed", target_absent=True
        )
        self.assertEqual(tree_bytes(self.target(first_batch)), first_files)
        backup_copy = (
            self.root
            / "backups"
            / second_batch
            / publisher.BASELINE_SUBDIR
            / "manifest.json"
        )
        restore_copy = (
            self.root
            / "restores"
            / second_batch
            / publisher.BASELINE_SUBDIR
            / "manifest.json"
        )
        self.assertTrue(backup_copy.is_file())
        self.assertFalse(os.path.lexists(restore_copy))
        self.assertNotEqual(backup_copy.read_bytes(), first_files["manifest.json"])
        self.assertFalse(os.path.lexists(self.target(second_batch)))

        self.assertTrue(
            publisher.inspect_publication(self.root, first_plan)["complete"]
        )
        inspection = publisher.inspect_publication(self.root, second_plan)
        self.assertIs(inspection["complete"], False)
        self.assertEqual(
            len(
                self.conflicts(
                    inspection["conflicts"],
                    kind="modified",
                    path=(
                        f"backups/{second_batch}/"
                        f"{publisher.BASELINE_SUBDIR}/manifest.json"
                    ),
                )
            ),
            1,
        )

        retry = self.publish(second_plan)
        self.assert_incomplete(retry, "recovery_exists", target_absent=True)
        self.assertNotEqual(
            backup_copy.read_bytes(), first_files["manifest.json"]
        )
        self.assertFalse(os.path.lexists(self.target(second_batch)))


class ValidationTests(WorkspaceCase):
    def test_plan_tampering_is_rejected_before_any_write(self):
        plan = self.build()

        tampered_after = copy.deepcopy(plan)
        tampered_after["changes"][0]["after"] += "x"
        tampered_hash = copy.deepcopy(plan)
        tampered_hash["changes"][0]["after_sha256"] = "0" * 64
        tampered_batch = copy.deepcopy(plan)
        tampered_batch["batch_id"] = "A" * 32
        tampered_path = copy.deepcopy(plan)
        tampered_path["changes"][0]["path"] = "Handwritten/escape.md"
        tampered_conflict = copy.deepcopy(plan)
        tampered_conflict["conflicts"] = [
            {
                "path": "Handwritten/escape.md",
                "area": "generated",
                "kind": "modified",
                "expected_sha256": None,
                "observed_sha256": None,
                "diff": "",
            }
        ]
        tampered_manifest = copy.deepcopy(plan)
        tampered_manifest["manifest"]["sha256"] = "0" * 64
        tampered_recovery = copy.deepcopy(plan)
        tampered_recovery["recovery"]["backup_dir"] = "backups/other"
        tampered_version = copy.deepcopy(plan)
        tampered_version["source_version"] = "f" * 63

        for bad in (
            tampered_after,
            tampered_hash,
            tampered_batch,
            tampered_path,
            tampered_conflict,
            tampered_manifest,
            tampered_recovery,
            tampered_version,
        ):
            with self.subTest(plan=bad):
                with self.assertRaises(ValueError):
                    publisher.publish(self.root, bad)
                with self.assertRaises(ValueError):
                    publisher.inspect_publication(self.root, bad)
                with self.assertRaises(ValueError):
                    self.build(active=bad)
        self.assertEqual(list(self.generated.iterdir()), [])
        self.assertEqual(list((self.root / "backups").iterdir()), [])
        self.assertEqual(list((self.root / "restores").iterdir()), [])

    def test_recovery_baseline_tampering_is_rejected_before_any_write(self):
        first_plan = self.build()
        self.assertEqual(self.publish(first_plan)["status"], "published")
        second_plan = self.build(active=first_plan)
        second_batch = second_plan["batch_id"]

        tampered_path = copy.deepcopy(second_plan)
        tampered_path["recovery"]["baseline"][0]["path"] = (
            f"Generated/{'b' * 32}/Dashboard.md"
        )
        tampered_bytes = copy.deepcopy(second_plan)
        tampered_bytes["recovery"]["baseline"][0]["bytes"] = -1
        tampered_empty = copy.deepcopy(second_plan)
        tampered_empty["recovery"]["baseline"] = []
        tampered_previous = copy.deepcopy(second_plan)
        tampered_previous["previous_batch"] = "b" * 32

        for bad in (
            tampered_path,
            tampered_bytes,
            tampered_empty,
            tampered_previous,
        ):
            with self.subTest(plan=bad):
                with self.assertRaises(ValueError):
                    publisher.publish(self.root, bad)
                with self.assertRaises(ValueError):
                    publisher.inspect_publication(self.root, bad)
        self.assertFalse(os.path.lexists(self.target(second_batch)))
        self.assertFalse(os.path.lexists(self.root / "backups" / second_batch))
        self.assertFalse(os.path.lexists(self.root / "restores" / second_batch))

    def test_invalid_batch_and_existing_batch_are_rejected(self):
        for batch in ("A" * 32, "a" * 31, "g" * 32, "", None):
            with self.subTest(batch=batch):
                with self.assertRaises(ValueError):
                    publisher.build_plan(
                        self.root, self.snapshot, None, batch
                    )
        plan = self.build()
        batch = plan["batch_id"]
        self.assertEqual(self.publish(plan)["status"], "published")
        with self.assertRaises(ValueError):
            publisher.build_plan(self.root, self.snapshot, plan, batch)
        with self.assertRaises(ValueError):
            publisher.build_plan(self.root, self.snapshot, None, batch)

    def test_snapshot_tampering_is_rejected(self):
        def mutated(change):
            value = copy.deepcopy(self.snapshot)
            change(value)
            return value

        variants = [
            mutated(lambda value: value.__setitem__("version", "A" * 64)),
            mutated(lambda value: value["counts"].__setitem__("papers", -1)),
            mutated(
                lambda value: value["categories"][0]["paper_ids"].append("p99")
            ),
            mutated(
                lambda value: value["papers"][1].__setitem__(
                    "id", value["papers"][0]["id"]
                )
            ),
            mutated(
                lambda value: value["papers"][0]["note"].__setitem__(
                    "path", "Handwritten/../escape.md"
                )
            ),
            mutated(
                lambda value: value["papers"][0].__setitem__("partial", "yes")
            ),
            mutated(
                lambda value: value["papers"][0]["attachments"][0].__setitem__(
                    "status", 1
                )
            ),
            mutated(
                lambda value: value["categories"][0].__setitem__(
                    "name", value["categories"][1]["name"]
                )
            ),
        ]
        for value in variants:
            with self.subTest(snapshot=value):
                with self.assertRaises(ValueError):
                    self.build(snapshot=value)
        self.assertEqual(list(self.generated.iterdir()), [])

    def test_existing_recovery_directory_blocks_publication(self):
        plan = self.build()
        batch = plan["batch_id"]
        backup_dir = self.root / "backups" / batch
        backup_dir.mkdir()
        result = self.publish(plan)
        self.assert_incomplete(result, "recovery_exists", target_absent=True)
        self.assertEqual(list(backup_dir.iterdir()), [])
        self.assertFalse(os.path.lexists(self.root / "restores" / batch))

    def test_relative_root_and_uninitialized_root_are_rejected(self):
        with self.assertRaises((OSError, ValueError)):
            publisher.build_plan(
                Path("relative-workspace"), self.snapshot, None, self.new_batch()
            )
        uninitialized = self.base / "not-a-workspace"
        uninitialized.mkdir()
        with self.assertRaises((OSError, ValueError)):
            publisher.build_plan(
                uninitialized, self.snapshot, None, self.new_batch()
            )
        with self.assertRaises((OSError, ValueError)):
            publisher.inspect_drift(uninitialized, None)


class RenderingTests(WorkspaceCase):
    def custom_snapshot(self) -> dict:
        category = "分类|一"
        paper = {
            "id": "p 01",
            "title": "<script>alert(1)</script> *stars* | pipe _under_ [x](y)",
            "authors": "A & B",
            "year": "2026",
            "doi": "10.1000/example",
            "citation_key": "key-01",
            "type": "article-journal",
            "categories": [category],
            "note": {
                "path": "Handwritten/Note p1.md",
                "status": "available",
                "sha256": None,
            },
            "attachments": [
                {
                    "role": "original",
                    "path": "Assets/a b(1).pdf",
                    "status": "available",
                    "sha256": None,
                    "bytes": 3,
                },
                {
                    "role": "translation",
                    "path": "Assets/missing.pdf",
                    "status": "missing",
                    "sha256": None,
                    "bytes": None,
                },
            ],
            "provenance": {
                "export_sha256": "0" * 64,
                "index": 0,
                "source_match": True,
                "observed_index": 0,
                "record_sha256": None,
            },
            "partial": False,
        }
        body = {
            "source": {
                "sha256": "a" * 64,
                "manifest_sha256": "b" * 64,
                "label": "合成 <来源> & 样本",
            },
            "counts": {"papers": 1, "notes": 1, "attachments": 1},
            "categories": [{"name": category, "paper_ids": ["p 01"]}],
            "papers": [paper],
        }
        return {"version": compact_sha256(body), **body}

    def test_dynamic_text_is_literal_and_links_are_safe(self):
        snapshot = self.custom_snapshot()
        plan = self.build(snapshot=snapshot)
        batch = plan["batch_id"]
        paper_file = f"Paper-{sha256(b'p 01')}.md"
        category_file = f"Category-{sha256('分类|一'.encode('utf-8'))}.md"
        self.assertEqual(
            [change["path"].rsplit("/", 1)[-1] for change in plan["changes"]],
            ["Dashboard.md", category_file, paper_file],
        )
        result = self.publish(plan)
        self.assertEqual(result["status"], "published")

        dashboard = (self.target(batch) / "Dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("<script>", dashboard)
        self.assertNotIn("](<../../Handwritten/Note p1.md>)", dashboard)
        self.assertIn("&lt;script&gt;alert\\(1\\)&lt;/script&gt;", dashboard)
        self.assertIn("\\*stars\\*", dashboard)
        self.assertIn("\\_under\\_", dashboard)
        self.assertIn("\\[x\\]\\(y\\)", dashboard)
        self.assertIn("A &amp; B", dashboard)
        self.assertIn("分类\\|一", dashboard)
        self.assertIn(
            "[可用](<../../Handwritten/Note%20p1.md>)", dashboard
        )
        self.assertIn(
            "[可用](<../../Assets/a%20b%281%29.pdf>)", dashboard
        )
        self.assertNotIn("Assets/missing.pdf", dashboard)
        self.assertIn("合成 &lt;来源&gt; &amp; 样本", dashboard)

        paper = (self.target(batch) / paper_file).read_text(encoding="utf-8")
        self.assertNotIn("<script>", paper)
        self.assertTrue(
            paper.startswith(
                "# &lt;script&gt;alert\\(1\\)&lt;/script&gt; \\*stars\\* "
            )
        )
        self.assertIn(
            "[分类\\|一](<Category-"
            + sha256("分类|一".encode("utf-8"))
            + ".md>)",
            paper,
        )
        self.assertIn(
            "[打开手写笔记](<../../Handwritten/Note%20p1.md>)", paper
        )
        self.assertIn(
            "[打开文件](<../../Assets/a%20b%281%29.pdf>)", paper
        )
        self.assertIn("- 译文：缺失", paper)
        self.assertNotIn("Assets/missing.pdf", paper)

        category = (self.target(batch) / category_file).read_text(
            encoding="utf-8"
        )
        self.assertIn("# 分类：分类\\|一", category)
        self.assertNotIn("<script>", category)
        self.assertIn(
            f"[&lt;script&gt;alert\\(1\\)&lt;/script&gt; \\*stars\\* \\| pipe "
            f"\\_under\\_ \\[x\\]\\(y\\)](<{paper_file}>)",
            category,
        )

    def test_missing_values_and_unsafe_ids_get_fallbacks(self):
        unsafe_id = "..\\unsafe:id"
        snapshot = copy.deepcopy(self.custom_snapshot())
        snapshot["papers"][0]["id"] = unsafe_id
        snapshot["papers"][0]["categories"] = []
        snapshot["categories"] = []
        snapshot["papers"][0]["title"] = None
        snapshot["papers"][0]["authors"] = None
        snapshot["papers"][0]["year"] = None
        snapshot["papers"][0]["doi"] = None
        snapshot["papers"][0]["citation_key"] = None
        snapshot["papers"][0]["type"] = None
        snapshot["papers"][0]["note"] = None
        snapshot["papers"][0]["attachments"] = []
        plan = self.build(snapshot=snapshot)
        batch = plan["batch_id"]
        file_name = f"Paper-{sha256(unsafe_id.encode('utf-8'))}.md"
        self.assertIn(
            file_name,
            [change["path"].rsplit("/", 1)[-1] for change in plan["changes"]],
        )
        self.publish(plan)
        paper = (self.target(batch) / file_name).read_text(encoding="utf-8")
        self.assertIn("# （未提供标题）", paper)
        self.assertIn("| 作者 | （未提供） |", paper)
        self.assertIn("| 年份 | （未提供） |", paper)
        self.assertIn("| DOI | （未提供） |", paper)
        self.assertIn("| 引用键 | （未提供） |", paper)
        self.assertIn("| 类型 | （未提供） |", paper)
        self.assertIn("| 分类 | （无分类） |", paper)
        self.assertIn("- （未记录手写笔记）", paper)
        self.assertIn("- （未记录附件）", paper)

        dashboard = (self.target(batch) / "Dashboard.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("| （无分类） | 0 |", dashboard)


if __name__ == "__main__":
    unittest.main()
