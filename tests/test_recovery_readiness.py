"""Synthetic tests for the offline cross-store recovery-readiness command."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

import _support  # noqa: F401 - selects the source tree for isolated tests

from rla import (
    _checkpoint_retention,
    _checkpoint_trigger,
    _files,
    _intake_gateway,
    _intake_recovery,
    _recovery_readiness,
    _recovery_readiness_cli,
    _strict_json,
    _workbench_catalog,
    _workbench_state,
    _workflow_observation,
)


P1_ID = "11111111111111111111111111111111"
P2_ID = "0123456789abcdef0123456789abcdef"
CHECKPOINT_SHA = "cb74bf46f40298259e4c69ca8d02fa401312566f1997f9af8d267b7dc2d8312f"
P1_CATALOG_SHA = "3c59ddcefae5f74d9167ff90ce01f2393f164f6d010f0ca8f355dbfbd74b72ed"


class RecoveryFixtureMixin:
    """Build the fixed, isolated P1/P2/checkpoint truth fixture."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="rla-recovery-readiness-")
        self.addCleanup(self._temp.cleanup)
        self.area = Path(self._temp.name) / "文献 #100%"
        self.area.mkdir()
        self.workbench = self.area / "workbench"
        self.intake = self.area / "intake"
        self.checkpoint = self.area / "checkpoint"
        self.evidence_root = self.area / "evidence"
        self.evidence_root.mkdir()

        with mock.patch.object(
            _workbench_state.uuid,
            "uuid4",
            return_value=uuid.UUID(hex=P1_ID),
        ):
            self.assertEqual(_workbench_state.init_demo(self.workbench), P1_ID)
        manifest = _workbench_catalog.read_file(
            self.workbench / _workbench_catalog.CATALOG_NAME,
            _workbench_catalog.MAX_CATALOG_BYTES,
        )
        self.assertEqual(hashlib.sha256(manifest).hexdigest(), P1_CATALOG_SHA)
        source = {
            "workspace_id": P1_ID,
            "catalog_sha256": hashlib.sha256(manifest).hexdigest(),
        }
        categories = [item["name"] for item in json.loads(manifest)["categories"]]
        with mock.patch.object(
            _intake_gateway.uuid,
            "uuid4",
            return_value=uuid.UUID(hex=P2_ID),
        ):
            result = _intake_gateway.init_workspace(
                self.intake, categories, source
            )
        self.assertEqual(result["workspace_id"], P2_ID)
        checkpoint = _intake_recovery.checkpoint(
            self.intake, self.checkpoint
        )
        self.assertEqual(checkpoint["checkpoint_sha256"], CHECKPOINT_SHA)
        self.checkpoint_sha256 = checkpoint["checkpoint_sha256"]

    def args(
        self,
        command: str = "report",
        *,
        root: bool = False,
        candidate: str | None = None,
        trigger: Path | None = None,
        retention: tuple[str, str, str] | None = None,
        generations: tuple[tuple[str, Path], ...] = (),
        observation: tuple[str, str] | None = None,
        workbench: Path | None = None,
        intake: Path | None = None,
        checkpoint: Path | None = None,
        checkpoint_sha256: str | None = None,
    ):
        values = [
            command,
            "--workbench",
            str(workbench or self.workbench),
            "--intake",
            str(intake or self.intake),
            "--checkpoint",
            str(checkpoint or self.checkpoint),
            "--checkpoint-sha256",
            checkpoint_sha256 or self.checkpoint_sha256,
        ]
        if trigger is not None:
            values.extend(("--checkpoint-trigger", str(trigger)))
        if root:
            values.extend(("--root", str(self.evidence_root)))
        if retention is not None:
            values.extend(("--retention", *retention))
        for generation, directory in generations:
            values.extend(("--generation", generation, str(directory)))
        if observation is not None:
            values.extend(("--observation", *observation))
        if command == "verify":
            values.extend(("--candidate", candidate or "candidate.json"))
        return _recovery_readiness_cli._parser().parse_args(values)

    def report(self, **kwargs):
        return _recovery_readiness.build_report(self.args(**kwargs))

    def install_candidate(self, payload: bytes, name: str = "candidate.json"):
        target = self.evidence_root / name
        target.write_bytes(payload)
        return name

    def retention_evidence(
        self,
        *,
        generations: list[tuple[int, Path, str, bool]] | None = None,
        min_keep: int = 1,
    ) -> tuple[str, str, list[tuple[str, Path]]]:
        rows = generations or [(1, self.checkpoint, self.checkpoint_sha256, False)]
        selection = {
            "kind": _checkpoint_retention.SELECTION_KIND,
            "schema_version": 1,
            "workspace_id": P2_ID,
            "min_keep": min_keep,
            "generations": [
                {
                    "generation": generation,
                    "checkpoint_sha256": digest,
                    "hold": hold,
                }
                for generation, _, digest, hold in rows
            ],
        }
        selection_name = "selection.json"
        selection_payload = _checkpoint_retention._json_bytes(selection)
        (self.evidence_root / selection_name).write_bytes(selection_payload)
        checkpoint_values = [
            (str(generation), str(directory))
            for generation, directory, _, _ in rows
        ]
        plan = _checkpoint_retention.plan(
            self.evidence_root, selection_name, checkpoint_values
        )
        plan_name = "plan.json"
        (self.evidence_root / plan_name).write_bytes(plan.payload)
        generation_dirs = [
            (str(generation), directory)
            for generation, directory, _, _ in rows
            if generation != 1
        ]
        return selection_name, plan_name, generation_dirs


class RecoveryReadinessTruthTests(RecoveryFixtureMixin, unittest.TestCase):
    maxDiff = None

    def test_fixed_ready_report_and_matching_receipt_bytes(self):
        schema_sha = _workbench_state._required_schema_sha256()
        self.assertEqual(
            len(_recovery_readiness.json_bytes(
                {
                    name: sorted(columns)
                    for name, columns in _workbench_state._V1_REQUIRED_SCHEMA.items()
                }
            )),
            822,
        )
        self.assertEqual(
            schema_sha,
            "bbb92617eda9e67c7fc229d27f511953307d708fa051e96d65546479440726a5",
        )

        report, status = self.report()
        self.assertEqual(status, 0)
        self.assertEqual(len(report), 2224)
        self.assertEqual(
            hashlib.sha256(report).hexdigest(),
            "cdcbfc1a84b67a21f24ca84a74b5fc79ba0cb1bf50163ba36ba9fa1aa7a08041",
        )
        self.install_candidate(report)
        receipt, verify_status = self.report(
            command="verify", root=True, candidate="candidate.json"
        )
        self.assertEqual(verify_status, 0)
        self.assertEqual(len(receipt), 240)
        self.assertEqual(
            hashlib.sha256(receipt).hexdigest(),
            "932936bbbca3ef2a1bd4dd324b2202a14916cf16c4a428605f8ac4ded8618768",
        )
        self.assertEqual(json.loads(receipt)["candidate_bytes"], 2224)

    def test_only_missing_owner_report_and_receipt_bytes(self):
        database = self.workbench / "state" / _workbench_state.DB_FILE_NAME
        connection = sqlite3.connect(database)
        try:
            connection.execute("ALTER TABLE idempotency DROP COLUMN owner")
            connection.commit()
        finally:
            connection.close()

        report, status = self.report()
        self.assertEqual(status, 1)
        self.assertEqual(len(report), 2317)
        self.assertEqual(
            hashlib.sha256(report).hexdigest(),
            "d5593252f50f9d6bdacbb0a664ef0975a766deb2d4dbcb8d5bf5fe555fc0345d",
        )
        row = json.loads(report)["components"][0]
        self.assertEqual(row["evidence"]["missing_compat_columns"], ["owner"])
        self.install_candidate(report)
        receipt, status = self.report(
            command="verify", root=True, candidate="candidate.json"
        )
        self.assertEqual(status, 1)
        self.assertEqual(len(receipt), 253)
        self.assertEqual(
            hashlib.sha256(receipt).hexdigest(),
            "cf5decb49bc2bc5bbebb6bedd34e2a589bd4389857c7fe258eeb1ebb0fd934ad",
        )

    def test_changed_checkpoint_report_and_receipt_bytes(self):
        manifest = self.checkpoint / _intake_recovery.MANIFEST_NAME
        manifest.write_bytes(manifest.read_bytes() + b" ")
        report, status = self.report()
        self.assertEqual(status, 3)
        self.assertEqual(len(report), 1781)
        self.assertEqual(
            hashlib.sha256(report).hexdigest(),
            "cd41ed10ccdf01632bae83460483539b572231d4aa048537cccfbd7c075d8c5b",
        )
        self.assertEqual(
            json.loads(report)["components"][2]["blockers"],
            ["checkpoint_changed"],
        )
        self.install_candidate(report)
        receipt, status = self.report(
            command="verify", root=True, candidate="candidate.json"
        )
        self.assertEqual(status, 3)
        self.assertEqual(len(receipt), 244)
        self.assertEqual(
            hashlib.sha256(receipt).hexdigest(),
            "5ef2624ecf83f4116f38651a9133bdac4eac17d850ebfc68da76aae9ffb83714",
        )


class WorkbenchProbeTests(RecoveryFixtureMixin, unittest.TestCase):
    def test_read_only_probe_does_not_enter_service_or_write_files(self):
        state_dir = self.workbench / "state"
        sqlite_sidecars = {
            _workbench_state.DB_FILE_NAME + "-wal",
            _workbench_state.DB_FILE_NAME + "-shm",
        }
        before = {
            item.name: hashlib.sha256(item.read_bytes()).hexdigest()
            for item in state_dir.iterdir()
            if item.is_file() and item.name not in sqlite_sidecars
        }
        real_connect = sqlite3.connect
        observed_uris = []

        def connect(database, *args, **kwargs):
            observed_uris.append((database, kwargs.get("uri")))
            return real_connect(database, *args, **kwargs)

        with (
            mock.patch.object(
                _workbench_state.sqlite3, "connect", side_effect=connect
            ),
            mock.patch.object(
                _workbench_state.Workbench,
                "prepare",
                side_effect=AssertionError("prepare is forbidden"),
            ) as prepare,
            mock.patch.object(
                _workbench_state.Workbench,
                "refresh",
                side_effect=AssertionError("refresh is forbidden"),
            ) as refresh,
            mock.patch.object(
                _workbench_state.Workbench,
                "reconcile",
                side_effect=AssertionError("reconcile is forbidden"),
            ) as reconcile,
        ):
            projection = _workbench_state.probe_recovery_readiness(
                self.workbench
            )
        self.assertEqual(projection["store_id"], P1_ID)
        self.assertTrue(observed_uris)
        self.assertTrue(all(uri and "?mode=ro" in database for database, uri in observed_uris))
        self.assertTrue(
            all("immutable=1" not in database.casefold() for database, _ in observed_uris)
        )
        prepare.assert_not_called()
        refresh.assert_not_called()
        reconcile.assert_not_called()
        after = {
            item.name: hashlib.sha256(item.read_bytes()).hexdigest()
            for item in state_dir.iterdir()
            if item.is_file() and item.name not in sqlite_sidecars
        }
        self.assertEqual(after, before)

    def test_p1_p2_and_trigger_use_ordinary_read_only_connections(self):
        trigger_root = self.area / "trigger"
        _checkpoint_trigger.init_trigger(
            trigger_root, self.checkpoint, self.checkpoint_sha256
        )
        real_connect = sqlite3.connect
        observed_uris = []

        def connect(database, *args, **kwargs):
            if kwargs.get("uri"):
                observed_uris.append(database)
            return real_connect(database, *args, **kwargs)

        with mock.patch.object(sqlite3, "connect", side_effect=connect):
            _workbench_state.probe_recovery_readiness(self.workbench)
            _intake_gateway.IntakeGateway(
                self.intake
            ).probe_recovery_readiness()
            _checkpoint_trigger.probe_recovery_readiness(trigger_root)

        self.assertEqual(len(observed_uris), 3)
        for uri in observed_uris:
            self.assertIn("?mode=ro", uri)
            self.assertNotIn("immutable=1", uri.casefold())

    def test_p1_probe_reads_wal_commit_after_side_file_admission(self):
        database = self.workbench / "state" / _workbench_state.DB_FILE_NAME
        wal_path = database.with_name(database.name + "-wal")
        real_connect = sqlite3.connect

        checkpoint = real_connect(database)
        try:
            checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            checkpoint.close()
        if wal_path.exists():
            self.assertEqual(wal_path.stat().st_size, 0)

        writer = None
        injected = False

        def connect(path, *args, **kwargs):
            nonlocal injected, writer
            if kwargs.get("uri") and "?mode=ro" in path and not injected:
                injected = True
                writer = real_connect(
                    database, timeout=10.0, isolation_level=None
                )
                self.assertEqual(
                    writer.execute("PRAGMA journal_mode").fetchone()[0].lower(),
                    "wal",
                )
                writer.execute("BEGIN IMMEDIATE")
                writer.execute(
                    "UPDATE meta SET value='99' WHERE key='schema_version'"
                )
                writer.execute("COMMIT")
                self.assertGreater(wal_path.stat().st_size, 0)
            return real_connect(path, *args, **kwargs)

        try:
            with mock.patch.object(sqlite3, "connect", side_effect=connect):
                with self.assertRaises(
                    _workbench_state.RecoveryReadinessError
                ) as caught:
                    _workbench_state.probe_recovery_readiness(self.workbench)
            self.assertTrue(injected)
            self.assertEqual(caught.exception.code, "state_invalid")
        finally:
            if writer is not None:
                writer.close()

    def test_all_compatibility_column_combinations_are_reported_in_ascii_order(self):
        optional = {"attempt_id", "owner", "task_id"}
        for mask in range(8):
            missing = {
                name for bit, name in enumerate(sorted(optional)) if mask & (1 << bit)
            }
            connection = sqlite3.connect(":memory:")
            connection.row_factory = sqlite3.Row
            try:
                for table, columns in _workbench_state._V1_REQUIRED_SCHEMA.items():
                    selected = set(columns)
                    if table == "idempotency":
                        selected |= {"attempt_id", "owner", "task_id"} - missing
                    declaration = ", ".join(
                        f'"{column}" TEXT' for column in sorted(selected)
                    )
                    connection.execute(
                        f'CREATE TABLE "{table}" ({declaration})'
                    )
                connection.executemany(
                    "INSERT INTO meta(key, value) VALUES (?, ?)",
                    (("workspace_id", P1_ID), ("schema_version", "1")),
                )
                self.assertEqual(
                    _workbench_state._inspect_existing_state(connection, P1_ID),
                    sorted(missing),
                )
            finally:
                connection.close()

    def test_view_cannot_substitute_for_required_table(self):
        database = self.workbench / "state" / _workbench_state.DB_FILE_NAME
        connection = sqlite3.connect(database)
        try:
            connection.execute("ALTER TABLE idempotency RENAME TO idempotency_real")
            connection.execute(
                "CREATE VIEW idempotency AS SELECT * FROM idempotency_real"
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(_workbench_state.RecoveryReadinessError) as caught:
            _workbench_state.probe_recovery_readiness(self.workbench)
        self.assertEqual(caught.exception.code, "state_invalid")

    def test_future_schema_version_fails(self):
        connection = sqlite3.connect(
            self.workbench / "state" / _workbench_state.DB_FILE_NAME
        )
        try:
            connection.execute(
                "UPDATE meta SET value='99' WHERE key='schema_version'"
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(_workbench_state.RecoveryReadinessError) as caught:
            _workbench_state.probe_recovery_readiness(self.workbench)
        self.assertEqual(caught.exception.code, "state_invalid")


class IntakeAndOptionalComponentTests(RecoveryFixtureMixin, unittest.TestCase):
    def test_intake_legacy_check_shape_and_recovery_projection(self):
        gateway = _intake_gateway.IntakeGateway(self.intake)
        legacy = gateway.check_compatibility()
        self.assertEqual(
            set(legacy),
            {
                "kind",
                "layout_sha256",
                "schema_version",
                "status",
                "store",
                "store_id",
                "store_schema_version",
            },
        )
        projection = gateway.probe_recovery_readiness()
        self.assertEqual(projection["store_id"], P2_ID)
        self.assertEqual(projection["catalog_workspace_id"], P1_ID)
        self.assertIs(projection["paused"], False)
        self.assertEqual(projection["restore_state"], "none")
        self.assertIs(projection["pending_writes"], False)

    def test_optional_trigger_reports_unexercised_and_keeps_old_compat_check(self):
        trigger_root = self.area / "trigger"
        _checkpoint_trigger.init_trigger(
            trigger_root, self.checkpoint, self.checkpoint_sha256
        )
        old = _checkpoint_trigger.check_compatibility(trigger_root)
        old_doc = json.loads(old.payload)
        self.assertEqual(
            set(old_doc),
            {
                "kind",
                "layout_sha256",
                "schema_version",
                "status",
                "store",
                "store_id",
                "store_schema_version",
            },
        )
        report, status = self.report(trigger=trigger_root)
        document = json.loads(report)
        self.assertEqual(status, 1)
        trigger = document["components"][3]
        self.assertEqual(trigger["blockers"], ["trigger_unexercised"])
        self.assertEqual(trigger["evidence"]["latest_status"], "none")
        self.assertEqual(document["links"]["trigger_checkpoint"], "matched")

    def test_trigger_binding_path_is_compared_as_text_without_opening_target(self):
        trigger_root = self.area / "trigger"
        _checkpoint_trigger.init_trigger(
            trigger_root, self.checkpoint, self.checkpoint_sha256
        )
        binding_path = trigger_root / _checkpoint_trigger.BINDING_NAME
        binding = json.loads(binding_path.read_bytes())
        unselected = self.area / "secret-not-selected.json"
        unselected.write_bytes(b"must not be opened")
        binding["checkpoint_path"] = str(unselected)
        binding_payload = _checkpoint_trigger._binding_output(binding)
        binding_path.write_bytes(binding_payload)
        connection = sqlite3.connect(
            trigger_root / _checkpoint_trigger.STATE_DB_NAME
        )
        try:
            connection.execute(
                "UPDATE meta SET value=? WHERE key='binding_sha256'",
                (hashlib.sha256(binding_payload).hexdigest(),),
            )
            connection.commit()
        finally:
            connection.close()

        real_open = open
        opened = []

        def guarded_open(file, *args, **kwargs):
            try:
                path = os.fspath(file)
            except TypeError:
                path = ""
            if path == str(unselected):
                opened.append(path)
                raise AssertionError("unselected JSON path was opened")
            return real_open(file, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=guarded_open):
            report, status = self.report(trigger=trigger_root)
        document = json.loads(report)
        self.assertEqual(status, 3)
        self.assertEqual(document["links"]["trigger_checkpoint"], "mismatch")
        self.assertIn(
            "trigger_checkpoint_mismatch",
            document["components"][3]["blockers"],
        )
        self.assertEqual(opened, [])

    def test_retention_evidence_and_hold_status(self):
        selection, plan, generations = self.retention_evidence()
        report, status = self.report(
            root=True,
            retention=("1", selection, plan),
            generations=tuple(generations),
        )
        document = json.loads(report)
        self.assertEqual(status, 0)
        row = document["components"][3]
        self.assertEqual(row["store"], "checkpoint_retention")
        self.assertEqual(row["status"], "ready")
        self.assertEqual(document["links"]["retention_checkpoint"], "matched")

        selection, plan, generations = self.retention_evidence(min_keep=2)
        report, status = self.report(
            root=True,
            retention=("1", selection, plan),
            generations=tuple(generations),
        )
        document = json.loads(report)
        row = document["components"][3]
        self.assertEqual(status, 1)
        self.assertEqual(row["blockers"], ["retention_hold"])

    def test_observation_evidence_preserves_kind_and_partial_assessment(self):
        ledger = {
            "kind": _workflow_observation.LEDGER_KIND,
            "schema_version": 1,
            "evidence_kind": "operator_declared",
            "currency": "CNY",
            "start_date": "2026-11-01",
            "closed_before": "2026-11-01",
            "workflows": [{"workflow": "intake_review", "limits": None}],
            "observations": [],
        }
        ledger_payload = _strict_json.json_bytes(ledger)
        observation = _workflow_observation.build_report(ledger, ledger_payload)
        observation_payload = _strict_json.json_bytes(observation)
        (self.evidence_root / "ledger.json").write_bytes(ledger_payload)
        (self.evidence_root / "observation.json").write_bytes(observation_payload)
        report, status = self.report(
            root=True,
            observation=("ledger.json", "observation.json"),
        )
        document = json.loads(report)
        row = document["components"][-1]
        self.assertEqual(status, 1)
        self.assertEqual(row["evidence"]["evidence_kind"], "operator_declared")
        self.assertEqual(row["evidence"]["workspace_binding"], "none")
        self.assertEqual(row["blockers"], ["observation_partial"])


class AdmissionAndObservationTests(RecoveryFixtureMixin, unittest.TestCase):
    def test_directory_alias_nesting_and_raw_dot_segment_are_usage_errors(self):
        for selected_workbench, selected_intake in (
            (self.workbench, self.workbench),
            (self.workbench, self.workbench / "state"),
            (self.workbench, self.intake / "state"),
        ):
            with self.subTest(workbench=selected_workbench, intake=selected_intake):
                args = self.args(
                    workbench=selected_workbench, intake=selected_intake
                )
                with self.assertRaises(_recovery_readiness.UsageError):
                    _recovery_readiness.build_report(args)
        dotted = str(self.workbench.parent / ".." / self.workbench.name)
        args = self.args(workbench=Path(dotted))
        with self.assertRaises(_recovery_readiness.UsageError):
            _recovery_readiness.build_report(args)

    def test_hard_linked_evidence_files_are_rejected_before_read(self):
        first = self.evidence_root / "selection.json"
        second = self.evidence_root / "plan.json"
        first.write_bytes(b"{}\n")
        try:
            os.link(first, second)
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        args = self.args(
            root=True,
            retention=("1", first.name, second.name),
        )
        with self.assertRaises(_recovery_readiness.UsageError):
            _recovery_readiness.build_report(args)

    def test_symlink_directory_is_rejected_when_platform_allows_creation(self):
        alias = self.area / "alias"
        try:
            alias.symlink_to(self.workbench, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")
        args = self.args(workbench=alias)
        with self.assertRaises(_recovery_readiness.UsageError):
            _recovery_readiness.build_report(args)

    def test_utf8_hash_and_percent_paths_work_for_selected_json(self):
        ledger = {
            "kind": _workflow_observation.LEDGER_KIND,
            "schema_version": 1,
            "evidence_kind": "synthetic",
            "currency": "CNY",
            "start_date": "2026-11-01",
            "closed_before": "2026-11-01",
            "workflows": [{"workflow": "intake_review", "limits": None}],
            "observations": [],
        }
        ledger_bytes = _strict_json.json_bytes(ledger)
        observation_bytes = _strict_json.json_bytes(
            _workflow_observation.build_report(ledger, ledger_bytes)
        )
        ledger_name = "台账 #100%.json"
        observation_name = "核对 #100%.json"
        (self.evidence_root / ledger_name).write_bytes(ledger_bytes)
        (self.evidence_root / observation_name).write_bytes(observation_bytes)
        report, status = self.report(
            root=True,
            observation=(ledger_name, observation_name),
        )
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(report)["components"][-1]["store"], "workflow_observation")

    def test_report_records_non_atomic_independent_observations(self):
        entered = threading.Event()
        changed = threading.Event()
        errors = []
        original_probe = _recovery_readiness._probe_intake

        def writer():
            if not entered.wait(10):
                errors.append("intake probe was not reached")
                changed.set()
                return
            try:
                connection = sqlite3.connect(
                    self.workbench / "state" / _workbench_state.DB_FILE_NAME
                )
                try:
                    connection.execute(
                        "UPDATE meta SET value=? WHERE key='workspace_id'",
                        ("22222222222222222222222222222222",),
                    )
                    connection.commit()
                finally:
                    connection.close()
            except Exception as exc:  # noqa: BLE001 - captured across thread
                errors.append(str(exc))
            finally:
                changed.set()

        thread = threading.Thread(target=writer, daemon=True)
        thread.start()

        def pause_before_intake(directory):
            entered.set()
            if not changed.wait(10):
                raise AssertionError("concurrent P1 mutation did not finish")
            return original_probe(directory)

        with mock.patch.object(
            _recovery_readiness, "_probe_intake", side_effect=pause_before_intake
        ):
            report, status = self.report()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        document = json.loads(report)
        self.assertEqual(status, 0)
        self.assertFalse(document["shared_recovery_point"])
        self.assertEqual(document["consistency"], "independent_component_observations")
        self.assertEqual(document["components"][0]["store_id"], P1_ID)


class FileReadBoundaryTests(unittest.TestCase):
    def test_candidate_read_is_bounded_to_expected_plus_one(self):
        with tempfile.TemporaryDirectory(prefix="rla-read-bound-") as directory:
            path = Path(directory) / "candidate.json"
            path.write_bytes(b"a" * 100_000)
            original_open = _files._open_input
            reads = []

            class RecordingStream:
                def __init__(self, stream):
                    self.stream = stream

                def fileno(self):
                    return self.stream.fileno()

                def read(self, size=-1):
                    reads.append(size)
                    return self.stream.read(size)

                def close(self):
                    return self.stream.close()

            with mock.patch.object(
                _files, "_open_input", side_effect=lambda name: RecordingStream(original_open(name))
            ):
                old_cwd = os.getcwd()
                try:
                    os.chdir(directory)
                    payload, _ = _files._read_child(
                        path.name, 7, verify_stability=True
                    )
                finally:
                    os.chdir(old_cwd)
            self.assertEqual(payload, b"a" * 7)
            self.assertEqual(reads, [7])

    def test_candidate_replacement_during_read_is_unreadable(self):
        with tempfile.TemporaryDirectory(prefix="rla-read-replaced-") as directory:
            root = Path(directory)
            candidate = root / "candidate.json"
            other = root / "other.json"
            candidate.write_bytes(b"report\n")
            other.write_bytes(b"different\n")
            original_lstat = os.lstat
            seen = 0

            def replaced_stat(path, *args, **kwargs):
                nonlocal seen
                if os.fspath(path) == "candidate.json":
                    seen += 1
                    if seen == 2:
                        return original_lstat("other.json")
                return original_lstat(path, *args, **kwargs)

            old_cwd = os.getcwd()
            try:
                os.chdir(root)
                with mock.patch.object(_files.os, "lstat", side_effect=replaced_stat):
                    with self.assertRaises(_files.InputUnreadable):
                        _files._read_child(
                            "candidate.json", 8, verify_stability=True
                        )
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
