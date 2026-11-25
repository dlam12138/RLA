"""End-to-end regression for the public P2 intake command.

This test crosses the real module seams: the P1 demo catalog, the intake
gateway, the candidate scanner, and the recovery checkpoint/restore path. It
uses only a new temporary synthetic root and the public CLI; it never contacts
the network, Zotero, Obsidian, or a Vault.

The flow is the documented one from ``docs/INTAKE.md``: create a P1 demo
catalog, initialize an intake workspace from it, scan p01 with its CSL record,
create and approve a record, explicitly link the SI copy, then checkpoint,
restore into a paused new root, and compare the parent record, relation, and
attachment digest. Every apply is repeated with the same request key; the
checkpoint before and after each repeat must be identical, so a duplicate call
cannot add a record version or attachment copy.

Before the restore plan is requested, the old intake workspace and its P1
catalog (including Inbox and the CSL export) are renamed to fresh unused
paths. The restore path must therefore work from the checkpoint alone.

There is deliberately no backend-ready skip: this file is part of the normal
suite, so a missing gateway or recovery entry point fails the test.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import tempfile
import unittest
import uuid
from collections import namedtuple
from pathlib import Path
from unittest import mock

import _support
from rla import _intake_cli, _intake_gateway, _intake_recovery

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_ATTACHMENT_KEYS = {
    "attachment_id",
    "role",
    "sha256",
    "bytes",
    "package",
    "source_name",
}
_Checkpoint = namedtuple(
    "_Checkpoint", ("path", "sha256", "snapshot", "result")
)


class IntakeE2ETests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-intake-e2e-"
        )
        self.base = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    # -- CLI helpers -----------------------------------------------------

    def _command(self, args: tuple[str, ...]) -> list[str]:
        base = _support.cli_command(*args)
        return [base[0], "-X", "utf8", *base[1:]]

    def _detail(self, args: tuple[str, ...], result) -> str:
        stdout = result.stdout.decode("utf-8", "backslashreplace")
        stderr = result.stderr.decode("utf-8", "backslashreplace")
        if len(stdout) > 8000:
            stdout = stdout[:8000] + "\n...[truncated]"
        return (
            "command: " + shlex.join(self._command(args))
            + f"\nsource tree: {_support.USE_SOURCE_TREE}"
            + f"\nexit: {result.returncode}"
            + f"\nstdout:\n{stdout}"
            + f"\nstderr:\n{stderr}"
        )

    def _run(self, *args: str):
        result = subprocess.run(
            self._command(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode != 0 or result.stderr:
            self.fail(self._detail(args, result))
        return result

    def _json(self, *args: str):
        result = self._run(*args)
        try:
            payload = json.loads(result.stdout)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.fail(
                f"stdout is not one JSON document: {exc}\n"
                + self._detail(args, result)
            )
        if not isinstance(payload, dict):
            self.fail(f"expected a JSON object, got {type(payload).__name__}")
        return payload

    # -- Contract helpers ------------------------------------------------

    def _require_sha256(self, payload, key):
        value = payload.get(key)
        self.assertIsInstance(value, str, payload)
        self.assertRegex(value, _HEX64, f"{key} in {payload}")
        return value

    def _require_record_id(self, payload, key="record_id"):
        value = payload.get(key)
        self.assertIsInstance(value, str, payload)
        self.assertRegex(value, _HEX32, f"{key} in {payload}")
        return value

    def _require_text(self, payload, key):
        value = payload.get(key)
        self.assertIsInstance(value, str, payload)
        self.assertTrue(value.strip(), f"{key} is blank in {payload}")
        return value

    def _require_dict(self, payload, key):
        value = payload.get(key)
        self.assertIsInstance(value, dict, payload)
        return value

    def _plan(self, root: Path, *action: str):
        payload = self._json(
            "intake", "plan", "--root", str(root), *action
        )
        self._require_text(payload, "plan_id")
        self._require_sha256(payload, "plan_sha256")
        return payload

    def _approve(self, root: Path, plan) -> None:
        payload = self._json(
            "intake",
            "approve",
            "--root",
            str(root),
            "--plan",
            plan["plan_id"],
            "--approve",
            plan["plan_sha256"],
        )
        self.assertEqual(payload.get("status"), "approved", payload)
        self.assertEqual(payload.get("plan_id"), plan["plan_id"], payload)
        self.assertEqual(
            payload.get("plan_sha256"), plan["plan_sha256"], payload
        )
        self.assertIs(payload.get("replayed"), False, payload)

    def _apply(self, root: Path, plan, request_key: str, operation: str):
        payload = self._json(
            "intake",
            "apply",
            "--root",
            str(root),
            "--plan",
            plan["plan_id"],
            "--request-key",
            request_key,
        )
        self.assertEqual(payload.get("status"), "applied", payload)
        self.assertEqual(payload.get("plan_id"), plan["plan_id"], payload)
        self.assertEqual(
            payload.get("plan_sha256"), plan["plan_sha256"], payload
        )
        self.assertEqual(payload.get("operation"), operation, payload)
        self.assertEqual(payload.get("request_key"), request_key, payload)
        return payload

    def _reconcile(self, root: Path, plan):
        payload = self._json(
            "intake",
            "reconcile",
            "--root",
            str(root),
            "--plan",
            plan["plan_id"],
        )
        self.assertEqual(payload.get("plan_id"), plan["plan_id"], payload)
        self.assertEqual(
            payload.get("plan_sha256"), plan["plan_sha256"], payload
        )
        return payload

    def _checkpoint(self, root: Path, name: str) -> _Checkpoint:
        output = self.base / name
        payload = self._json(
            "intake",
            "checkpoint",
            "--root",
            str(root),
            "--output",
            str(output),
        )
        self.assertEqual(payload.get("status"), "complete", payload)
        snapshot_path = output / "snapshot.json"
        self.assertTrue(
            snapshot_path.is_file(), f"missing {snapshot_path}"
        )
        snapshot = json.loads(snapshot_path.read_bytes())
        self.assertIsInstance(snapshot, dict)
        self.assertEqual(
            set(snapshot),
            {
                "workspace_id",
                "categories",
                "catalog_source",
                "candidates",
                "records",
                "active_revisions",
            },
        )
        return _Checkpoint(
            output,
            self._require_sha256(payload, "checkpoint_sha256"),
            snapshot,
            payload,
        )

    def _prepare_linked_workspace(self, name: str) -> Path:
        catalog_root = self.base / f"{name}-catalog"
        intake_root = self.base / f"{name}-intake"
        self._json(
            "workbench", "init-demo", "--workspace", str(catalog_root)
        )
        initialized = self._json(
            "intake",
            "init",
            "--root",
            str(intake_root),
            "--catalog-workspace",
            str(catalog_root),
        )
        category = initialized["categories"][0]
        inbox = intake_root / "Inbox"
        pdf = inbox / "p01-original.pdf"
        si = inbox / "p01-supplement.pdf"
        for target, source in (
            (pdf, catalog_root / "vault" / "Assets" / pdf.name),
            (si, catalog_root / "vault" / "Assets" / si.name),
        ):
            target.write_bytes(source.read_bytes())
        scan = self._json(
            "intake",
            "scan",
            "--root",
            str(intake_root),
            "--pdf",
            str(pdf),
            "--csl",
            str(catalog_root / "source.csl.json"),
            "--index",
            "0",
            "--version",
            "published",
            "--category-hint",
            category,
        )
        candidate_id = self._require_sha256(scan, "candidate_id")
        create_plan = self._plan(
            intake_root,
            "create",
            "--candidate",
            candidate_id,
            "--category",
            category,
        )
        self._approve(intake_root, create_plan)
        created = self._apply(
            intake_root, create_plan, uuid.uuid4().hex, "create"
        )
        record_id = self._require_record_id(created)
        link_plan = self._plan(
            intake_root,
            "link-attachment",
            "--target",
            record_id,
            "--file",
            str(si),
            "--role",
            "si",
        )
        self._approve(intake_root, link_plan)
        self._apply(
            intake_root,
            link_plan,
            uuid.uuid4().hex,
            "link-attachment",
        )
        return intake_root

    def _prepare_empty_workspace(self, name: str) -> Path:
        catalog_root = self.base / f"{name}-catalog"
        intake_root = self.base / f"{name}-intake"
        self._json(
            "workbench", "init-demo", "--workspace", str(catalog_root)
        )
        self._json(
            "intake",
            "init",
            "--root",
            str(intake_root),
            "--catalog-workspace",
            str(catalog_root),
        )
        return intake_root

    def _restore_through_cli_with_fault(
        self, root: Path, plan_sha256: str, fault_hook
    ) -> tuple[int, bytes, bytes]:
        stdout = bytearray()
        stderr = bytearray()

        def open_gateway(path):
            return _intake_gateway.IntakeGateway(
                path, fault_hook=fault_hook
            )

        with (
            mock.patch.object(
                _intake_recovery, "_open_gateway", side_effect=open_gateway
            ),
            mock.patch.object(
                _intake_cli, "_write_stdout", side_effect=stdout.extend
            ),
            mock.patch.object(
                _intake_cli,
                "_write_stderr",
                side_effect=lambda message: stderr.extend(
                    message.encode("utf-8")
                ),
            ),
        ):
            exit_code = _intake_cli.main(
                ["restore", "--root", str(root), "--approve", plan_sha256]
            )
        return exit_code, bytes(stdout), bytes(stderr)

    @staticmethod
    def _change_intake_layout(root: Path) -> None:
        database = root / "state" / "intake.sqlite3"
        connection = sqlite3.connect(str(database), isolation_level=None)
        try:
            connection.execute(
                "CREATE INDEX e2e_incompatible_layout ON candidates(status)"
            )
        finally:
            connection.close()

    def _active_record(self, snapshot, record_id):
        revision = snapshot["active_revisions"].get(record_id)
        self.assertIsNotNone(revision, snapshot)
        matches = [
            record
            for record in snapshot["records"]
            if record.get("record_id") == record_id
            and record.get("revision") == revision
        ]
        self.assertEqual(len(matches), 1, snapshot)
        return matches[0]

    def _si_member(self, record):
        members = [
            member
            for member in record.get("attachments", [])
            if member.get("role") == "si"
        ]
        self.assertEqual(len(members), 1, record)
        member = members[0]
        self.assertEqual(set(member), _ATTACHMENT_KEYS, member)
        self.assertRegex(member["attachment_id"], _HEX32, member)
        self.assertRegex(member["sha256"], _HEX64, member)
        self.assertIsInstance(member.get("bytes"), int, member)
        return member, member["attachment_id"]

    @staticmethod
    def _payloads(checkpoint: _Checkpoint):
        root = checkpoint.path / "attachments"
        if not root.is_dir():
            return {}
        return {
            path.relative_to(checkpoint.path).as_posix(): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    @staticmethod
    def _state(snapshot):
        return {
            key: snapshot[key]
            for key in (
                "categories",
                "catalog_source",
                "candidates",
                "records",
                "active_revisions",
            )
        }

    def _assert_compatibility_document(
        self, result, *, store: str, store_id: str, layout_sha256: str
    ) -> None:
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        expected = {
            "kind": "rla_intake_state_check",
            "layout_sha256": layout_sha256,
            "schema_version": 1,
            "status": "compatible",
            "store": store,
            "store_id": store_id,
            "store_schema_version": 1,
        }
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertEqual(
            result.stdout,
            (
                json.dumps(
                    expected,
                    ensure_ascii=True,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                )
                + "\n"
            ).encode("utf-8"),
        )

    def _hide(self, source: Path) -> Path:
        target = self.base / (source.name + "-unavailable")
        self.assertTrue(source.is_dir(), source)
        self.assertFalse(os.path.lexists(target), target)
        os.rename(source, target)
        self.assertFalse(os.path.lexists(source), source)
        self.assertTrue(target.is_dir(), target)
        return target

    # -- Regression ------------------------------------------------------

    def test_create_link_checkpoint_restore_round_trip(self):
        catalog_root = self.base / "catalog"
        intake_root = self.base / "intake"
        restored_root = self.base / "restored"

        self._json(
            "workbench", "init-demo", "--workspace", str(catalog_root)
        )
        init = self._json(
            "intake",
            "init",
            "--root",
            str(intake_root),
            "--catalog-workspace",
            str(catalog_root),
        )
        self.assertIs(init.get("paused"), False, init)
        self._require_sha256(init, "catalog_source_sha256")
        inbox = intake_root / "Inbox"
        self.assertTrue(inbox.is_dir(), f"missing {inbox}")

        catalog_manifest = json.loads(
            (catalog_root / "catalog.json").read_bytes()
        )
        categories = [
            item["name"] for item in catalog_manifest["categories"]
        ]
        category = categories[0]
        self.assertEqual(init.get("categories"), categories, init)
        pdf = inbox / "p01-original.pdf"
        si = inbox / "p01-supplement.pdf"
        for target, source in (
            (pdf, catalog_root / "vault" / "Assets" / "p01-original.pdf"),
            (
                si,
                catalog_root / "vault" / "Assets" / "p01-supplement.pdf",
            ),
        ):
            self.assertTrue(source.is_file(), f"missing {source}")
            target.write_bytes(source.read_bytes())

        scan = self._json(
            "intake",
            "scan",
            "--root",
            str(intake_root),
            "--pdf",
            str(pdf),
            "--csl",
            str(catalog_root / "source.csl.json"),
            "--index",
            "0",
            "--version",
            "published",
            "--category-hint",
            category,
        )
        self.assertEqual(scan.get("status"), "ready", scan)
        candidate_id = self._require_sha256(scan, "candidate_id")
        self.assertEqual(
            scan.get("category_candidates"),
            [{"name": category, "matched_labels": [category]}],
            scan,
        )

        create_plan = self._plan(
            intake_root,
            "create",
            "--candidate",
            candidate_id,
            "--category",
            category,
        )
        self.assertEqual(create_plan.get("status"), "planned", create_plan)
        self.assertEqual(create_plan.get("operation"), "create", create_plan)
        self.assertEqual(
            create_plan.get("candidate_id"), candidate_id, create_plan
        )
        self.assertIsNone(create_plan.get("target"), create_plan)
        self.assertIs(create_plan.get("changed"), True, create_plan)
        self.assertEqual(create_plan.get("revision_before"), 0, create_plan)
        self.assertEqual(create_plan.get("revision_after"), 1, create_plan)
        create_changes = create_plan.get("changes")
        self.assertIsInstance(create_changes, list, create_plan)
        self.assertEqual(len(create_changes), 1, create_plan)
        self.assertEqual(
            create_changes[0].get("field"), "record", create_changes
        )
        self.assertEqual(
            create_changes[0].get("action"), "create", create_changes
        )
        self.assertEqual(
            create_changes[0].get("revision"), 1, create_changes
        )
        record_id = self._require_record_id(create_plan)
        self._approve(intake_root, create_plan)
        create_key = uuid.uuid4().hex
        create_receipt = self._apply(
            intake_root, create_plan, create_key, "create"
        )
        self.assertIs(create_receipt.get("replayed"), False, create_receipt)
        self.assertEqual(
            create_receipt.get("record_id"), record_id, create_receipt
        )
        self.assertEqual(create_receipt.get("revision_before"), 0)
        self.assertEqual(create_receipt.get("revision_after"), 1)
        created_record = self._require_dict(create_receipt, "record")
        self.assertEqual(created_record.get("record_id"), record_id)
        self.assertEqual(created_record.get("revision"), 1)
        self.assertEqual(created_record.get("category"), category)
        self.assertEqual(created_record.get("attachments"), [])
        create_reconcile = self._reconcile(intake_root, create_plan)
        self.assertEqual(
            create_reconcile.get("status"), "complete", create_reconcile
        )
        self.assertEqual(
            create_reconcile.get("record_id"), record_id, create_reconcile
        )
        self.assertEqual(create_reconcile.get("revision_after"), 1)
        self.assertIs(create_reconcile.get("replayed"), True)
        self.assertEqual(
            self._require_dict(create_reconcile, "result").get("status"),
            "applied",
        )

        create_before = self._checkpoint(
            intake_root, "checkpoint-create-before-repeat"
        )
        self.assertEqual(
            create_before.snapshot["active_revisions"],
            {record_id: 1},
            create_before.snapshot,
        )
        self.assertEqual(
            len(create_before.snapshot["records"]), 1, create_before.snapshot
        )
        self.assertEqual(
            create_before.result["counts"]["record_versions"], 1
        )
        self.assertEqual(
            self._payloads(create_before), {}, create_before.result
        )

        repeat_receipt = self._apply(
            intake_root, create_plan, create_key, "create"
        )
        self.assertIs(repeat_receipt.get("replayed"), True, repeat_receipt)
        self.assertEqual(repeat_receipt.get("record_id"), record_id)
        self.assertEqual(repeat_receipt.get("revision_after"), 1)
        create_after = self._checkpoint(
            intake_root, "checkpoint-create-after-repeat"
        )
        repeat_reconcile = self._reconcile(intake_root, create_plan)
        self.assertEqual(repeat_reconcile.get("status"), "complete")
        self.assertIs(repeat_reconcile.get("replayed"), True)
        self.assertEqual(
            create_before.snapshot,
            create_after.snapshot,
            "repeated create apply changed the workspace",
        )
        self.assertEqual(
            create_before.result["counts"], create_after.result["counts"]
        )
        self.assertEqual(
            self._payloads(create_before), self._payloads(create_after)
        )

        si_bytes = si.read_bytes()
        si_sha256 = hashlib.sha256(si_bytes).hexdigest()
        si_size = len(si_bytes)

        link_plan = self._plan(
            intake_root,
            "link-attachment",
            "--target",
            record_id,
            "--file",
            str(si),
            "--role",
            "si",
        )
        self.assertEqual(link_plan.get("status"), "planned", link_plan)
        self.assertEqual(
            link_plan.get("operation"), "link-attachment", link_plan
        )
        self.assertIsNone(link_plan.get("candidate_id"), link_plan)
        self.assertEqual(link_plan.get("target"), record_id, link_plan)
        self.assertEqual(link_plan.get("record_id"), record_id, link_plan)
        self.assertEqual(link_plan.get("revision_before"), 1, link_plan)
        self.assertEqual(link_plan.get("revision_after"), 2, link_plan)
        self.assertIs(link_plan.get("changed"), True, link_plan)
        link_changes = link_plan.get("changes")
        self.assertIsInstance(link_changes, list, link_plan)
        self.assertEqual(
            [item.get("field") for item in link_changes],
            ["attachments"],
            link_plan,
        )
        self.assertEqual(link_changes[0].get("before"), [], link_changes)
        link_after_members = link_changes[0].get("after")
        self.assertEqual(len(link_after_members), 1, link_changes)
        self.assertEqual(
            link_after_members[0].get("role"), "si", link_changes
        )
        self.assertEqual(
            link_after_members[0].get("sha256"), si_sha256, link_changes
        )
        self._approve(intake_root, link_plan)
        link_key = uuid.uuid4().hex
        link_receipt = self._apply(
            intake_root, link_plan, link_key, "link-attachment"
        )
        self.assertIs(link_receipt.get("replayed"), False, link_receipt)
        self.assertEqual(link_receipt.get("record_id"), record_id)
        self.assertEqual(link_receipt.get("revision_before"), 1)
        self.assertEqual(link_receipt.get("revision_after"), 2)
        attachment = self._require_dict(link_receipt, "attachment")
        self.assertEqual(set(attachment), _ATTACHMENT_KEYS, attachment)
        self.assertEqual(attachment.get("role"), "si", attachment)
        self.assertEqual(attachment.get("sha256"), si_sha256, attachment)
        self.assertEqual(attachment.get("bytes"), si_size, attachment)
        self.assertEqual(
            attachment.get("source_name"), "p01-supplement.pdf", attachment
        )
        package = self._require_dict(link_receipt, "package")
        self.assertEqual(
            set(package),
            {"name", "plan_sha256", "source_sha256", "bytes"},
            package,
        )
        self.assertEqual(package.get("name"), attachment.get("package"))
        self.assertEqual(package.get("source_sha256"), si_sha256)
        self.assertEqual(package.get("bytes"), si_size)
        self._require_sha256(package, "plan_sha256")
        self.assertEqual(
            self._require_dict(link_receipt, "record").get("attachments"),
            [attachment],
        )
        link_reconcile = self._reconcile(intake_root, link_plan)
        self.assertEqual(
            link_reconcile.get("status"), "complete", link_reconcile
        )
        self.assertEqual(link_reconcile.get("record_id"), record_id)
        self.assertEqual(link_reconcile.get("revision_after"), 2)
        self.assertIs(link_reconcile.get("replayed"), True)

        link_before = self._checkpoint(
            intake_root, "checkpoint-link-before-repeat"
        )
        self.assertEqual(
            link_before.snapshot["active_revisions"],
            {record_id: 2},
            link_before.snapshot,
        )
        self.assertEqual(
            link_before.result["counts"]["record_versions"], 2
        )
        self.assertEqual(link_before.result["counts"]["attachments"], 1)
        self.assertEqual(
            link_before.result["counts"]["attachment_files"], 1
        )
        link_record = self._active_record(
            link_before.snapshot, record_id
        )
        link_member, link_relation = self._si_member(link_record)
        self.assertEqual(link_member, attachment)
        self.assertEqual(link_member["sha256"], si_sha256)
        self.assertEqual(link_member["bytes"], si_size)
        link_payloads = self._payloads(link_before)
        self.assertEqual(len(link_payloads), 1, link_payloads)
        self.assertEqual(set(link_payloads.values()), {si_sha256})

        repeat_link = self._apply(
            intake_root, link_plan, link_key, "link-attachment"
        )
        self.assertIs(repeat_link.get("replayed"), True, repeat_link)
        self.assertEqual(repeat_link.get("record_id"), record_id)
        self.assertEqual(repeat_link.get("revision_before"), 1)
        self.assertEqual(repeat_link.get("revision_after"), 2)
        self.assertEqual(repeat_link.get("attachment"), attachment)
        link_after = self._checkpoint(
            intake_root, "checkpoint-link-after-repeat"
        )
        self._reconcile(intake_root, link_plan)
        self.assertEqual(
            link_before.snapshot,
            link_after.snapshot,
            "repeated link apply changed the workspace",
        )
        self.assertEqual(
            link_before.result["counts"], link_after.result["counts"]
        )
        self.assertEqual(
            self._payloads(link_before), self._payloads(link_after)
        )
        after_record = self._active_record(
            link_after.snapshot, record_id
        )
        after_member, after_relation = self._si_member(after_record)
        self.assertEqual(after_member, link_member)
        self.assertEqual(after_relation, link_relation)

        # The checkpoint must be self-contained. Withdraw both the source
        # intake workspace (Inbox included) and the P1 catalog (CSL included)
        # before the restore plan is requested.
        self._hide(intake_root)
        self._hide(catalog_root)
        self.assertFalse(
            (intake_root / "Inbox" / "p01-supplement.pdf").exists()
        )
        self.assertFalse((catalog_root / "source.csl.json").exists())

        restore_plan = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(link_after.path),
            "--checkpoint-sha256",
            link_after.sha256,
            "--root",
            str(restored_root),
        )
        self.assertEqual(
            restore_plan.get("status"), "planned", restore_plan
        )
        self.assertIs(restore_plan.get("paused"), True, restore_plan)
        self.assertEqual(
            restore_plan.get("checkpoint_sha256"),
            link_after.sha256,
            restore_plan,
        )
        self.assertEqual(
            restore_plan.get("counts"),
            link_after.result["counts"],
            restore_plan,
        )
        self.assertEqual(restore_plan.get("packages"), 1, restore_plan)
        restore_sha256 = self._require_sha256(
            restore_plan, "plan_sha256"
        )
        review = restore_plan.get("review")
        self.assertIsInstance(review, list, restore_plan)
        self.assertEqual(len(review), 1, restore_plan)
        self.assertEqual(review[0].get("record_id"), record_id)
        self.assertEqual(review[0].get("revision"), 2)
        self.assertEqual(review[0].get("relation"), link_relation)
        self.assertEqual(review[0].get("role"), "si")
        self.assertEqual(review[0].get("source_name"), "p01-supplement.pdf")
        self.assertEqual(review[0].get("bytes"), si_size)
        self.assertEqual(review[0].get("sha256"), si_sha256)

        restore_result = self._json(
            "intake",
            "restore",
            "--root",
            str(restored_root),
            "--approve",
            restore_sha256,
        )
        self.assertEqual(
            restore_result.get("status"), "complete", restore_result
        )
        self.assertIs(restore_result.get("paused"), True, restore_result)
        self.assertIs(restore_result.get("replayed"), False, restore_result)
        self.assertEqual(
            restore_result.get("plan_sha256"),
            restore_sha256,
            restore_result,
        )
        self.assertEqual(
            restore_result.get("checkpoint_sha256"),
            link_after.sha256,
            restore_result,
        )
        self.assertEqual(
            restore_result.get("counts"),
            link_after.result["counts"],
            restore_result,
        )
        self.assertEqual(
            restore_result.get("verification"),
            {"snapshot": "match", "packages": 1, "attachments": 1},
            restore_result,
        )
        status = self._json(
            "intake", "status", "--root", str(restored_root)
        )
        self.assertIs(status.get("paused"), True, status)
        self.assertEqual(
            status.get("active_revisions"), {record_id: 2}, status
        )

        restored = self._checkpoint(restored_root, "checkpoint-restored")
        self.assertEqual(
            status.get("workspace_id"),
            restored.snapshot["workspace_id"],
            status,
        )
        self.assertNotEqual(
            restored.snapshot["workspace_id"],
            link_after.snapshot["workspace_id"],
        )
        self.assertEqual(
            self._state(restored.snapshot),
            self._state(link_after.snapshot),
            "restored logical state differs from the checkpoint",
        )
        self.assertEqual(
            restored.result["counts"], link_after.result["counts"]
        )
        restored_record = self._active_record(
            restored.snapshot, record_id
        )
        restored_member, restored_relation = self._si_member(
            restored_record
        )
        self.assertEqual(
            restored_record.get("fields"),
            link_record.get("fields"),
        )
        self.assertEqual(
            restored_record.get("revision"),
            link_record.get("revision"),
        )
        self.assertEqual(
            restored_record.get("category"),
            link_record.get("category"),
        )
        self.assertEqual(restored_member, link_member)
        self.assertEqual(restored_relation, link_relation)
        self.assertEqual(
            restored_record.get("attachments"),
            link_record.get("attachments"),
        )
        self.assertEqual(
            self._payloads(restored), self._payloads(link_after)
        )
        self.assertEqual(
            set(self._payloads(restored).values()), {si_sha256}
        )

    def test_check_compat_cli_checks_both_stores_without_checkpoint(self):
        catalog_root = self.base / "compat-catalog"
        intake_root = self.base / "compat-intake"
        checkpoint = self.base / "compat-checkpoint"
        trigger_state = self.base / "compat-trigger"

        self._json(
            "workbench", "init-demo", "--workspace", str(catalog_root)
        )
        initialized = self._json(
            "intake",
            "init",
            "--root",
            str(intake_root),
            "--catalog-workspace",
            str(catalog_root),
        )
        result = subprocess.run(
            self._command(("intake", "check-compat", "--root", str(intake_root))),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self._assert_compatibility_document(
            result,
            store="intake",
            store_id=initialized["workspace_id"],
            layout_sha256=(
                "53c0c93f6f353676dba031e35b44342"
                "fd8e65bfeb290881702f9c88c048bf04c"
            ),
        )

        checkpoint_result = self._json(
            "intake",
            "checkpoint",
            "--root",
            str(intake_root),
            "--output",
            str(checkpoint),
        )
        trigger_init = self._json(
            "intake",
            "checkpoint-trigger",
            "init",
            "--state",
            str(trigger_state),
            "--checkpoint",
            str(checkpoint),
            "--checkpoint-sha256",
            checkpoint_result["checkpoint_sha256"],
        )
        self._hide(checkpoint)
        result = subprocess.run(
            self._command(
                ("intake", "check-compat", "--state", str(trigger_state))
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self._assert_compatibility_document(
            result,
            store="checkpoint_trigger",
            store_id=trigger_init["trigger_id"],
            layout_sha256=(
                "4d3658ad2446b081c6e7e9cb4eb85dfa"
                "ac97ce9693d9fe72e27fe5202f3f355e"
            ),
        )

    def test_checkpoint_and_restore_reject_real_gateway_layout_changes(self):
        intake_root = self._prepare_linked_workspace("compat-real-gateway")
        checkpoint = self.base / "compat-valid-checkpoint"
        checkpoint_result = self._json(
            "intake",
            "checkpoint",
            "--root",
            str(intake_root),
            "--output",
            str(checkpoint),
        )
        checkpoint_sha256 = self._require_sha256(
            checkpoint_result, "checkpoint_sha256"
        )

        self._change_intake_layout(intake_root)
        rejected_checkpoint = self.base / "compat-rejected-checkpoint"
        checkpoint_failure = subprocess.run(
            self._command(
                (
                    "intake",
                    "checkpoint",
                    "--root",
                    str(intake_root),
                    "--output",
                    str(rejected_checkpoint),
                )
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(checkpoint_failure.returncode, 3)
        self.assertEqual(checkpoint_failure.stdout, b"")
        self.assertEqual(checkpoint_failure.stderr, b"state_mismatch\n")
        self.assertFalse(os.path.lexists(rejected_checkpoint))

        restored_root = self.base / "compat-restore-target"
        restore_plan = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(checkpoint),
            "--checkpoint-sha256",
            checkpoint_sha256,
            "--root",
            str(restored_root),
        )
        self.assertEqual(restore_plan.get("packages"), 1, restore_plan)
        packages_root = restored_root / "library" / "packages"
        self.assertEqual(list(packages_root.iterdir()), [])

        self._change_intake_layout(restored_root)
        restore_failure = subprocess.run(
            self._command(
                (
                    "intake",
                    "restore",
                    "--root",
                    str(restored_root),
                    "--approve",
                    restore_plan["plan_sha256"],
                )
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(restore_failure.returncode, 3)
        self.assertEqual(restore_failure.stdout, b"")
        self.assertEqual(restore_failure.stderr, b"state_mismatch\n")
        self.assertNotIn(b"partial_output_possible", restore_failure.stderr)
        self.assertEqual(list(packages_root.iterdir()), [])

    def test_restore_lock_compatibility_rejection_after_readonly_freeze(self):
        source_root = self._prepare_linked_workspace("restore-lock-attached")
        checkpoint = self._checkpoint(
            source_root, "restore-lock-attached-checkpoint"
        )
        target = self.base / "restore-lock-target"
        planned = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(checkpoint.path),
            "--checkpoint-sha256",
            checkpoint.sha256,
            "--root",
            str(target),
        )
        self.assertEqual(planned.get("packages"), 1, planned)
        changed = False

        def change_layout_before_write_lock(moment):
            nonlocal changed
            if moment == "before_write_lock" and not changed:
                changed = True
                self._change_intake_layout(target)

        exit_code, stdout, stderr = self._restore_through_cli_with_fault(
            target, planned["plan_sha256"], change_layout_before_write_lock
        )
        self.assertTrue(changed)
        self.assertEqual(exit_code, 3)
        self.assertEqual(stdout, b"")
        self.assertEqual(stderr, b"state_mismatch\n")
        self.assertNotIn(b"partial_output_possible", stderr)
        self.assertEqual(
            list((target / "library" / "records").iterdir()), []
        )
        self.assertEqual(
            list((target / "library" / "packages").iterdir()), []
        )
        connection = sqlite3.connect(
            str(target / "state" / "intake.sqlite3")
        )
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM records"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT value FROM meta WHERE key = 'restore_state'"
                ).fetchone()[0],
                "staged",
            )
            for table in ("intents", "leases", "request_keys"):
                with self.subTest(table=table):
                    self.assertEqual(
                        connection.execute(
                            f"SELECT COUNT(*) FROM {table}"
                        ).fetchone()[0],
                        0,
                    )
        finally:
            connection.close()

        busy_target = self.base / "restore-lock-busy-target"
        busy_plan = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(checkpoint.path),
            "--checkpoint-sha256",
            checkpoint.sha256,
            "--root",
            str(busy_target),
        )

        def report_busy_before_write_lock(moment):
            if moment == "before_write_lock":
                raise _intake_gateway.GatewayError("busy")

        exit_code, stdout, stderr = self._restore_through_cli_with_fault(
            busy_target,
            busy_plan["plan_sha256"],
            report_busy_before_write_lock,
        )
        self.assertEqual(exit_code, 3)
        self.assertEqual(stdout, b"")
        self.assertEqual(stderr, b"busy\n")
        self.assertNotIn(b"partial_output_possible", stderr)
        self.assertEqual(
            list((busy_target / "library" / "records").iterdir()), []
        )

    def test_restore_second_lock_schema_change_preserves_claim_as_partial(
        self,
    ):
        source_root = self._prepare_linked_workspace(
            "restore-lock-between-writes"
        )
        checkpoint = self._checkpoint(
            source_root, "restore-lock-between-writes-checkpoint"
        )
        target = self.base / "restore-lock-between-writes-target"
        planned = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(checkpoint.path),
            "--checkpoint-sha256",
            checkpoint.sha256,
            "--root",
            str(target),
        )
        self.assertEqual(planned.get("packages"), 1, planned)
        lock_entries = 0

        def change_layout_before_second_write_lock(moment):
            nonlocal lock_entries
            if moment == "before_write_lock":
                lock_entries += 1
                if lock_entries == 2:
                    self._change_intake_layout(target)

        exit_code, stdout, stderr = self._restore_through_cli_with_fault(
            target,
            planned["plan_sha256"],
            change_layout_before_second_write_lock,
        )
        self.assertEqual(lock_entries, 3)
        self.assertEqual(exit_code, 4)
        self.assertEqual(stdout, b"")
        self.assertEqual(
            stderr, b"restore_failed\npartial_output_possible\n"
        )
        self.assertIn(b"restore_failed", stderr)
        self.assertIn(b"partial_output_possible", stderr)
        self.assertEqual(
            list((target / "library" / "packages").iterdir()), []
        )
        self.assertEqual(
            list((target / "library" / "records").iterdir()), []
        )

        connection = sqlite3.connect(
            str(target / "state" / "intake.sqlite3")
        )
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT value FROM meta WHERE key = 'restore_state'"
                ).fetchone()[0],
                "in_progress",
            )
            self.assertEqual(
                connection.execute("SELECT state FROM intents").fetchall(),
                [("claimed",)],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM leases WHERE released_at IS NULL"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM request_keys"
                ).fetchone()[0],
                1,
            )
        finally:
            connection.close()

    def test_restore_failure_after_package_write_is_partial(
        self,
    ):
        source_root = self._prepare_linked_workspace(
            "restore-lock-with-package"
        )
        checkpoint = self._checkpoint(
            source_root, "restore-lock-package-checkpoint"
        )
        target = self.base / "restore-lock-package-target"
        planned = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(checkpoint.path),
            "--checkpoint-sha256",
            checkpoint.sha256,
            "--root",
            str(target),
        )
        self.assertEqual(planned.get("packages"), 1, planned)
        failed = False

        def fail_after_package_write(moment):
            nonlocal failed
            if moment == "after_restore_packages" and not failed:
                failed = True
                raise _intake_gateway.GatewayError("state_mismatch")

        exit_code, stdout, stderr = self._restore_through_cli_with_fault(
            target, planned["plan_sha256"], fail_after_package_write
        )
        self.assertTrue(failed)
        self.assertEqual(exit_code, 4)
        self.assertEqual(stdout, b"")
        self.assertEqual(
            stderr, b"restore_failed\npartial_output_possible\n"
        )
        self.assertIn(b"partial_output_possible", stderr)
        package_names = [
            path.name
            for path in (target / "library" / "packages").iterdir()
        ]
        self.assertEqual(len(package_names), 1)
        self.assertEqual(
            list((target / "library" / "records").iterdir()), []
        )

    def test_restore_post_commit_layout_change_is_partial_on_readback(self):
        source_root = self._prepare_linked_workspace(
            "restore-post-commit-change"
        )
        checkpoint = self._checkpoint(
            source_root, "restore-post-commit-checkpoint"
        )
        target = self.base / "restore-post-commit-target"
        planned = self._json(
            "intake",
            "restore-plan",
            "--checkpoint",
            str(checkpoint.path),
            "--checkpoint-sha256",
            checkpoint.sha256,
            "--root",
            str(target),
        )
        changed = False

        def change_layout_after_commit(moment):
            nonlocal changed
            if moment == "after_restore_commit" and not changed:
                changed = True
                self._change_intake_layout(target)

        exit_code, stdout, stderr = self._restore_through_cli_with_fault(
            target,
            planned["plan_sha256"],
            change_layout_after_commit,
        )
        self.assertTrue(changed)
        self.assertEqual(exit_code, 4)
        self.assertEqual(stdout, b"")
        self.assertEqual(
            stderr, b"restore_failed\npartial_output_possible\n"
        )
        self.assertIn(b"restore_failed", stderr)
        self.assertIn(b"partial_output_possible", stderr)

        package_paths = list((target / "library" / "packages").iterdir())
        self.assertEqual(len(package_paths), 1)
        attachment_dir = (
            package_paths[0]
            / _intake_gateway._attachment_import.ATTACHMENT_DIR
        )
        self.assertTrue(attachment_dir.is_dir())
        record_files = list(
            (target / "library" / "records").rglob("r*.json")
        )
        self.assertEqual(
            len(record_files), planned["counts"]["record_versions"]
        )

        connection = sqlite3.connect(
            str(target / "state" / "intake.sqlite3")
        )
        try:
            self.assertEqual(
                connection.execute(
                    "SELECT value FROM meta WHERE key = 'restore_state'"
                ).fetchone()[0],
                "complete",
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM records").fetchone()[0],
                planned["counts"]["record_versions"],
            )
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
