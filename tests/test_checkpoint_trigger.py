"""Contract tests for the one-shot checkpoint verification trigger.

Each test uses a temporary local directory, a minimal canonical synthetic P2
checkpoint and a new control directory created by ``init``. No test reads a
real Vault, Zotero library, source workspace or network service.

The tests exercise the fixed reader seam by building the checkpoint bytes
directly, so they also cover manifest-only changes (``checkpoint_changed``)
and payload changes (``checkpoint_invalid``) without a gateway.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401  (keeps the shared test path contract explicit)

from rla import _intake_cli as intake
from rla import _intake_recovery as recovery
from rla import _checkpoint_trigger as trigger

WORKSPACE = "w" * 32
NOW = dt.datetime(2026, 11, 25, 8, 0, 0, tzinfo=dt.timezone.utc)
NOW_LATE = dt.datetime(2026, 11, 26, 8, 0, 0, tzinfo=dt.timezone.utc)
NOW_LATER = dt.datetime(2026, 11, 28, 8, 0, 0, tzinfo=dt.timezone.utc)
S0 = "2026-11-25T06:00:00Z"
S1 = "2026-11-25T07:00:00Z"
S2 = "2026-11-26T07:00:00Z"
S3 = "2026-11-27T07:00:00Z"
PAST = "2020-01-01T00:00:00Z"
PAST_LATER = "2020-01-02T00:00:00Z"
FUTURE = "2027-01-01T00:00:00Z"
COUNTS = {name: 0 for name in recovery.COUNTS_KEYS}


def _canonical(value):
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _digest(payload):
    return hashlib.sha256(payload).hexdigest()


def _checkpoint_bytes(workspace_id=WORKSPACE):
    snapshot = {
        "workspace_id": workspace_id,
        "categories": [],
        "catalog_source": {},
        "candidates": [],
        "records": [],
        "active_revisions": {},
    }
    snapshot_bytes = _canonical(snapshot)
    entry = {
        "path": "snapshot.json",
        "bytes": len(snapshot_bytes),
        "sha256": _digest(snapshot_bytes),
    }
    manifest = {
        "kind": recovery.CHECKPOINT_KIND,
        "schema_version": recovery.SCHEMA_VERSION,
        "workspace_id": workspace_id,
        "snapshot": dict(entry),
        "files": [entry],
        "counts": dict(COUNTS),
        "sanitized": {"p0_fields": 0},
        "candidate_evidence": [],
    }
    return snapshot_bytes, _canonical(manifest)


def _write_checkpoint(root, workspace_id=WORKSPACE):
    snapshot_bytes, manifest_bytes = _checkpoint_bytes(workspace_id)
    root.mkdir()
    (root / "attachments").mkdir()
    (root / "snapshot.json").write_bytes(snapshot_bytes)
    (root / "manifest.json").write_bytes(manifest_bytes)
    return _digest(manifest_bytes), snapshot_bytes, manifest_bytes


def _receipt_digest(payload):
    value = json.loads(payload.decode("utf-8"))
    body = {key: item for key, item in value.items() if key != "receipt_sha256"}
    return _digest(_canonical(body))


def _document(payload):
    return json.loads(payload.decode("utf-8"))


def _tree_bytes(root):
    entries = {}
    for directory, _, names in os.walk(root):
        for name in names:
            path = Path(directory) / name
            entries[str(path.relative_to(root))] = path.read_bytes()
    return entries


def _sqlite_error(code, message="injected failure"):
    error = sqlite3.OperationalError(message)
    error.sqlite_errorcode = code
    return error


class _FailingConnection:
    """Delegate to a real connection but fail one fixed SQL statement."""

    def __init__(self, real, fail_on, error):
        self.real = real
        self.fail_on = fail_on
        self.error = error
        self.rolled_back = False
        self.attempted = False

    def execute(self, statement, parameters=()):
        normalized = statement.strip().upper()
        if self.fail_on == "begin":
            matches = normalized.startswith("BEGIN")
        elif self.fail_on == "insert":
            matches = normalized.startswith("INSERT")
        else:
            matches = normalized.startswith("COMMIT")
        if matches:
            self.attempted = True
            raise self.error
        if normalized == "ROLLBACK":
            self.rolled_back = True
        return self.real.execute(statement, parameters)

    def close(self):
        self.real.close()


class TriggerCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-checkpoint-trigger-test-"
        )
        self.base = Path(self._temp.name)
        self.checkpoint = self.base / "checkpoint"
        (
            self.checkpoint_sha256,
            self.snapshot_bytes,
            self.manifest_bytes,
        ) = _write_checkpoint(self.checkpoint)
        self.state = self.base / "trigger-state"
        result = trigger.init_trigger(
            self.state, self.checkpoint, self.checkpoint_sha256
        )
        self.assertEqual(result.exit_code, 0)

    def tearDown(self):
        self._temp.cleanup()

    # -- helpers --------------------------------------------------------

    def tick(self, slot, retry=None, clock=None):
        return trigger.tick(
            self.state,
            slot,
            retry,
            clock=clock or (lambda: NOW),
        )

    def expect(self, code, slot, retry=None, clock=None):
        with self.assertRaises(trigger.TriggerError) as caught:
            self.tick(slot, retry, clock)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def rows(self):
        return self.query("SELECT * FROM attempts ORDER BY id")

    def attempt_count(self):
        return len(self.query("SELECT id FROM attempts"))

    def query(self, statement, parameters=()):
        uri = Path(self.state / trigger.STATE_DB_NAME).as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return connection.execute(statement, parameters).fetchall()
        finally:
            connection.close()

    def execute_state(self, statement):
        connection = sqlite3.connect(
            str(self.state / trigger.STATE_DB_NAME), isolation_level=None
        )
        try:
            connection.execute(statement)
        finally:
            connection.close()

    def corrupt_snapshot(self):
        (self.checkpoint / "snapshot.json").write_bytes(b"{}\n")

    def restore_checkpoint(self):
        (self.checkpoint / "snapshot.json").write_bytes(self.snapshot_bytes)
        (self.checkpoint / "manifest.json").write_bytes(self.manifest_bytes)

    def corrupt_manifest(self):
        (self.checkpoint / "manifest.json").write_bytes(
            self.manifest_bytes + b"\n"
        )

    def verify_mock(self, **kwargs):
        return mock.patch.object(
            trigger._recovery, "verify_checkpoint", **kwargs
        )

    def binding(self):
        return _document((self.state / trigger.BINDING_NAME).read_bytes())

    def write_binding(self, binding):
        (self.state / trigger.BINDING_NAME).write_bytes(
            trigger._canonical_document(binding)
        )

    def insert_receipt(self, slot, attempt, status, **fields):
        binding = self.binding()
        body = {
            "kind": trigger.RECEIPT_KIND,
            "schema_version": trigger.RECEIPT_SCHEMA_VERSION,
            "trigger_id": binding["trigger_id"],
            "slot": slot,
            "attempt": attempt,
            "checkpoint_sha256": binding["checkpoint_sha256"],
            "status": status,
        }
        body.update(fields)
        digest = _digest(trigger._canonical_document(body))
        receipt = dict(body)
        receipt["receipt_sha256"] = digest
        payload = trigger._canonical_document(receipt)
        connection = sqlite3.connect(
            str(self.state / trigger.STATE_DB_NAME), isolation_level=None
        )
        try:
            connection.execute(
                "INSERT INTO attempts("
                "slot, retry_of, attempt, receipt_sha256, receipt_json, "
                "exit_code, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    slot,
                    "",
                    attempt,
                    digest,
                    payload,
                    0 if status == "verified" else 3,
                    status,
                ),
            )
        finally:
            connection.close()
        return digest, payload

    def run_tick_failure(self, fail_on, code, message):
        binding_payload, binding = trigger._read_binding(str(self.state))
        real = trigger._connect(str(self.state / trigger.STATE_DB_NAME))
        fake = _FailingConnection(real, fail_on, _sqlite_error(code, message))
        try:
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger._run_tick(
                    fake,
                    binding,
                    _digest(binding_payload),
                    S1,
                    trigger._slot_datetime(S1),
                    None,
                    NOW,
                )
        finally:
            fake.close()
        return caught.exception, fake


class InitTests(TriggerCase):
    def test_init_binds_and_validates_the_ledger(self):
        self.state = self.base / "fresh-state"
        document = _document(
            trigger.init_trigger(
                self.state, self.checkpoint, self.checkpoint_sha256
            ).payload
        )
        self.assertEqual(document["status"], "initialized")
        self.assertRegex(document["trigger_id"], r"^[0-9a-f]{32}$")
        self.assertEqual(document["ledger_version"], trigger.LEDGER_VERSION)
        self.assertEqual(
            document["checkpoint_sha256"], self.checkpoint_sha256
        )
        self.assertEqual(document["workspace_id"], WORKSPACE)
        self.assertEqual(
            set(os.listdir(self.state)),
            {trigger.BINDING_NAME, trigger.STATE_DB_NAME},
        )
        binding_path = self.state / trigger.BINDING_NAME
        binding_payload = binding_path.read_bytes()
        binding = _document(binding_payload)
        self.assertEqual(binding["kind"], trigger.BINDING_KIND)
        self.assertEqual(
            binding["schema_version"], trigger.BINDING_SCHEMA_VERSION
        )
        self.assertEqual(binding["trigger_id"], document["trigger_id"])
        self.assertEqual(binding["control_path"], str(self.state))
        self.assertEqual(binding["checkpoint_path"], str(self.checkpoint))
        self.assertEqual(
            binding["checkpoint_sha256"], self.checkpoint_sha256
        )
        self.assertEqual(binding["workspace_id"], WORKSPACE)
        self.assertEqual(
            binding_payload, trigger._canonical_document(binding)
        )
        meta = {
            row["key"]: row["value"]
            for row in self.query("SELECT key, value FROM meta")
        }
        self.assertEqual(
            set(meta), {"kind", "schema_version", "binding_sha256"}
        )
        self.assertEqual(meta["kind"], trigger.LEDGER_KIND)
        self.assertEqual(meta["schema_version"], "1")
        self.assertEqual(meta["binding_sha256"], _digest(binding_payload))
        self.assertEqual(self.attempt_count(), 0)

    def test_existing_control_directory_is_preserved(self):
        before = _tree_bytes(self.state)
        with self.verify_mock() as verifier:
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger.init_trigger(
                    self.state, self.checkpoint, self.checkpoint_sha256
                )
            verifier.assert_not_called()
        self.assertEqual(caught.exception.code, "state_exists")
        self.assertEqual(caught.exception.exit_code, 3)
        self.assertEqual(_tree_bytes(self.state), before)

    def test_changed_checkpoint_is_rejected_before_creation(self):
        other = self.base / "other-checkpoint"
        _write_checkpoint(other)
        state = self.base / "changed-state"
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.init_trigger(state, other, "0" * 64)
        self.assertEqual(caught.exception.code, "checkpoint_changed")
        self.assertFalse(os.path.lexists(state))

        self.corrupt_snapshot()
        state = self.base / "invalid-state"
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.init_trigger(
                state, self.checkpoint, self.checkpoint_sha256
            )
        self.assertEqual(caught.exception.code, "checkpoint_invalid")
        self.assertFalse(os.path.lexists(state))

    def test_malformed_digest_is_a_usage_error(self):
        state = self.base / "usage-state"
        for value in ("0" * 63, "A" * 64, "", None):
            with self.subTest(value=value):
                with self.assertRaises(trigger.TriggerError) as caught:
                    trigger.init_trigger(state, self.checkpoint, value)
                self.assertEqual(caught.exception.code, "usage_error")
                self.assertEqual(caught.exception.exit_code, 2)
                self.assertFalse(os.path.lexists(state))

    def test_control_directory_inside_checkpoint_is_rejected(self):
        state = self.checkpoint / "trigger-state"
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.init_trigger(
                state, self.checkpoint, self.checkpoint_sha256
            )
        self.assertEqual(caught.exception.code, "state_invalid")
        self.assertFalse(os.path.lexists(state))

    def test_reserved_synthetic_workspace_is_rejected(self):
        for marker in ("RLA-Workbench.json", "RLA-Intake.json"):
            with self.subTest(marker=marker):
                workspace = self.base / marker.replace(".json", "")
                workspace.mkdir()
                (workspace / marker).write_bytes(b"{}\n")
                state = workspace / "trigger-state"
                with self.assertRaises(trigger.TriggerError) as caught:
                    trigger.init_trigger(
                        state, self.checkpoint, self.checkpoint_sha256
                    )
                self.assertEqual(caught.exception.code, "state_invalid")
                self.assertFalse(os.path.lexists(state))

    def test_a_new_control_directory_switches_checkpoints(self):
        self.state = self.base / "first-state"
        other = self.base / "other-checkpoint"
        other_workspace = "x" * 32
        other_sha, _, _ = _write_checkpoint(other, other_workspace)
        other_state = self.base / "other-state"
        first = _document(
            trigger.init_trigger(
                self.state, self.checkpoint, self.checkpoint_sha256
            ).payload
        )
        second = _document(
            trigger.init_trigger(other_state, other, other_sha).payload
        )
        self.assertNotEqual(first["trigger_id"], second["trigger_id"])
        self.assertEqual(second["workspace_id"], other_workspace)
        verified = _document(
            trigger.tick(
                other_state, S1, clock=lambda: NOW
            ).payload
        )
        self.assertEqual(verified["verification"]["workspace_id"], other_workspace)
        self.assertEqual(self.attempt_count(), 0)


class StatusTests(TriggerCase):
    def test_success_receipt_and_byte_identical_replay(self):
        with self.verify_mock(
            wraps=trigger._recovery.verify_checkpoint
        ) as verifier:
            first = self.tick(S1)
            self.assertEqual(verifier.call_count, 1)
            document = _document(first.payload)
            self.assertEqual(first.exit_code, 0)
            self.assertEqual(document["status"], "verified")
            self.assertEqual(document["kind"], trigger.RECEIPT_KIND)
            self.assertEqual(document["schema_version"], 1)
            self.assertEqual(document["slot"], S1)
            self.assertEqual(document["attempt"], 1)
            self.assertEqual(
                document["checkpoint_sha256"], self.checkpoint_sha256
            )
            self.assertEqual(document["verification"]["workspace_id"], WORKSPACE)
            self.assertEqual(
                document["verification"]["checkpoint_schema_version"], 1
            )
            self.assertEqual(document["verification"]["counts"], COUNTS)
            self.assertEqual(
                document["receipt_sha256"],
                _receipt_digest(first.payload),
            )
            self.assertTrue(first.payload.endswith(b"\n"))
            self.assertEqual(first.payload, _canonical(document))
            second = self.tick(S1)
            self.assertEqual(verifier.call_count, 1)
        self.assertEqual(second.payload, first.payload)
        self.assertEqual(second.exit_code, 0)
        self.assertEqual(self.attempt_count(), 1)
        stored = self.query(
            "SELECT receipt_json, exit_code, status FROM attempts"
        )
        self.assertEqual(stored[0]["receipt_json"], first.payload)
        self.assertEqual(stored[0]["exit_code"], 0)
        self.assertEqual(stored[0]["status"], "verified")

    def test_replay_does_not_read_checkpoint_even_after_advancing(self):
        first = self.tick(S1)
        second = self.tick(S2, clock=lambda: NOW_LATE)
        self.assertEqual(_document(second.payload)["status"], "verified")
        self.corrupt_snapshot()
        replay = self.tick(S1, clock=lambda: NOW_LATER)
        self.assertEqual(replay.payload, first.payload)
        self.assertEqual(replay.exit_code, 0)
        self.assertEqual(self.attempt_count(), 2)

    def test_not_due_and_obsolete_do_not_read_or_record(self):
        self.corrupt_snapshot()
        with self.verify_mock() as verifier:
            future = self.tick(FUTURE)
            verifier.assert_not_called()
        self.assertEqual(_document(future.payload)["status"], "not_due")
        self.assertEqual(future.exit_code, 0)
        self.assertEqual(self.attempt_count(), 0)

        self.restore_checkpoint()
        self.tick(S2, clock=lambda: NOW_LATE)
        self.corrupt_snapshot()
        with self.verify_mock() as verifier:
            old = self.tick(S1, clock=lambda: NOW_LATE)
            verifier.assert_not_called()
        self.assertEqual(_document(old.payload)["status"], "obsolete")
        self.assertEqual(old.exit_code, 0)
        self.assertEqual(self.attempt_count(), 1)

    def test_slot_must_be_canonical_utc_whole_seconds(self):
        invalid = (
            "2026-11-25 08:00:00Z",
            "2026-11-25T08:00:00+00:00",
            "2026-11-25T08:00:00",
            "2026-02-30T08:00:00Z",
            "2026-11-25T24:00:00Z",
            "2026-11-25T08:00:60Z",
            "2026-11-25T8:00:00Z",
            "2026-11-25T08:00:00.000Z",
            "",
            None,
        )
        with self.verify_mock() as verifier:
            for slot in invalid:
                with self.subTest(slot=slot):
                    with self.assertRaises(trigger.TriggerError) as caught:
                        self.tick(slot)
                    self.assertEqual(caught.exception.code, "usage_error")
                    self.assertEqual(caught.exception.exit_code, 2)
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 0)

    def test_clock_boundary_makes_the_slot_due(self):
        due = self.tick("2026-11-25T08:00:00Z", clock=lambda: NOW)
        self.assertEqual(_document(due.payload)["status"], "verified")
        pending = self.tick(
            "2026-11-25T08:00:01Z", clock=lambda: NOW
        )
        self.assertEqual(_document(pending.payload)["status"], "not_due")
        self.assertEqual(self.attempt_count(), 1)

    def test_naive_clock_is_treated_as_utc(self):
        naive = dt.datetime(2026, 11, 25, 8, 0, 0)
        result = self.tick("2026-11-25T08:00:00Z", clock=lambda: naive)
        self.assertEqual(_document(result.payload)["status"], "verified")


class FailureAndRetryTests(TriggerCase):
    def fail_at(self, slot=S1, clock=None):
        self.corrupt_snapshot()
        result = self.tick(slot, clock=clock or (lambda: NOW))
        self.assertEqual(result.exit_code, 3)
        document = _document(result.payload)
        self.assertEqual(document["status"], "failed")
        self.assertEqual(document["attempt"], 1)
        self.assertIn(
            document["diagnostic"], {"checkpoint_changed", "checkpoint_invalid"}
        )
        self.assertEqual(
            document["receipt_sha256"], _receipt_digest(result.payload)
        )
        return result, document

    def test_failure_is_committed_and_pauses_new_due_slots(self):
        failed, document = self.fail_at()
        self.assertEqual(document["diagnostic"], "checkpoint_invalid")
        self.assertEqual(self.attempt_count(), 1)
        with self.verify_mock() as verifier:
            replay = self.tick(S1)
            verifier.assert_not_called()
        self.assertEqual(replay.payload, failed.payload)
        self.assertEqual(replay.exit_code, 3)
        with self.verify_mock() as verifier:
            paused = self.tick(S2, clock=lambda: NOW_LATE)
            verifier.assert_not_called()
        self.assertEqual(_document(paused.payload)["status"], "paused")
        self.assertEqual(paused.exit_code, 1)
        self.assertEqual(self.attempt_count(), 1)
        future = self.tick(FUTURE, clock=lambda: NOW_LATE)
        self.assertEqual(_document(future.payload)["status"], "not_due")
        self.assertEqual(self.attempt_count(), 1)

    def test_manifest_change_reports_checkpoint_changed(self):
        self.corrupt_manifest()
        result = self.tick(S1)
        self.assertEqual(result.exit_code, 3)
        document = _document(result.payload)
        self.assertEqual(document["status"], "failed")
        self.assertEqual(document["diagnostic"], "checkpoint_changed")

    def test_retry_preconditions_are_rejected_without_reading(self):
        _, document = self.fail_at()
        wrong = "f" * 64
        with self.verify_mock() as verifier:
            with self.assertRaises(trigger.TriggerError) as caught:
                self.tick(S1, wrong)
            self.assertEqual(caught.exception.code, "retry_invalid")
            self.assertEqual(caught.exception.exit_code, 3)
            with self.assertRaises(trigger.TriggerError) as caught:
                self.tick(S2, document["receipt_sha256"], clock=lambda: NOW_LATE)
            self.assertEqual(caught.exception.code, "retry_invalid")
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 1)
        malformed = self.expect("usage_error", S1, "A" * 64)
        self.assertEqual(malformed.exit_code, 2)

    def test_successful_retry_lifts_pause_and_replays(self):
        _, document = self.fail_at()
        failed_sha = document["receipt_sha256"]
        self.restore_checkpoint()
        with self.verify_mock(
            wraps=trigger._recovery.verify_checkpoint
        ) as verifier:
            retried = self.tick(S1, failed_sha)
            self.assertEqual(verifier.call_count, 1)
            replay = self.tick(S1, failed_sha)
            self.assertEqual(verifier.call_count, 1)
        retried_document = _document(retried.payload)
        self.assertEqual(retried.exit_code, 0)
        self.assertEqual(retried_document["status"], "verified")
        self.assertEqual(retried_document["attempt"], 2)
        self.assertEqual(replay.payload, retried.payload)
        self.assertEqual(self.attempt_count(), 2)
        self.corrupt_snapshot()
        later = self.tick(S2, clock=lambda: NOW_LATE)
        self.assertEqual(later.exit_code, 3)
        self.assertEqual(_document(later.payload)["attempt"], 1)

    def test_failed_retry_stores_a_new_attempt_and_digest(self):
        _, first = self.fail_at()
        first_sha = first["receipt_sha256"]
        second = self.tick(S1, first_sha)
        self.assertEqual(second.exit_code, 3)
        second_document = _document(second.payload)
        self.assertEqual(second_document["status"], "failed")
        self.assertEqual(second_document["attempt"], 2)
        self.assertNotEqual(second_document["receipt_sha256"], first_sha)
        self.assertEqual(self.attempt_count(), 2)

        replayed_first = self.tick(S1, first_sha)
        self.assertEqual(replayed_first.payload, second.payload)
        self.assertEqual(_document(replayed_first.payload)["attempt"], 2)

        self.restore_checkpoint()
        third = self.tick(S1, second_document["receipt_sha256"])
        third_document = _document(third.payload)
        self.assertEqual(third.exit_code, 0)
        self.assertEqual(third_document["status"], "verified")
        self.assertEqual(third_document["attempt"], 3)
        self.assertEqual(self.attempt_count(), 3)

        replay_third = self.tick(S1, second_document["receipt_sha256"])
        self.assertEqual(replay_third.payload, third.payload)
        replay_second = self.tick(S1, first_sha)
        self.assertEqual(replay_second.payload, second.payload)
        self.assertEqual(replay_second.exit_code, 3)
        self.assertEqual(self.attempt_count(), 3)

    def test_retry_after_success_is_not_a_new_credential(self):
        first = self.tick(S1)
        with self.assertRaises(trigger.TriggerError) as caught:
            self.tick(S1, _document(first.payload)["receipt_sha256"])
        self.assertEqual(caught.exception.code, "retry_invalid")
        self.assertEqual(self.attempt_count(), 1)

    def test_non_fixed_recovery_error_commits_no_receipt(self):
        def refuse(checkpoint, digest):
            raise recovery.RecoveryError("checkpoint_unreadable")

        with self.verify_mock(side_effect=refuse):
            with self.assertRaises(trigger.TriggerError) as caught:
                self.tick(S1)
        self.assertEqual(caught.exception.code, "checkpoint_unreadable")
        self.assertEqual(caught.exception.exit_code, 3)
        self.assertEqual(self.attempt_count(), 0)
        verified = self.tick(S1)
        self.assertEqual(_document(verified.payload)["status"], "verified")

    def test_unexpected_verifier_exception_rolls_back(self):
        with self.verify_mock(side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.tick(S1)
        self.assertEqual(self.attempt_count(), 0)
        verified = self.tick(S1)
        self.assertEqual(_document(verified.payload)["status"], "verified")
        self.assertEqual(self.attempt_count(), 1)


class LedgerBoundaryTests(TriggerCase):
    def test_check_compatibility_reports_the_frozen_ledger_layout(self):
        result = trigger.check_compatibility(self.state)
        self.assertEqual(result.exit_code, 0)
        document = _document(result.payload)
        self.assertEqual(
            set(document),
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
        self.assertEqual(document["kind"], "rla_intake_state_check")
        self.assertEqual(document["status"], "compatible")
        self.assertEqual(document["store"], "checkpoint_trigger")
        self.assertEqual(document["store_id"], self.binding()["trigger_id"])
        self.assertEqual(document["store_schema_version"], 1)
        self.assertEqual(
            document["layout_sha256"],
            "4d3658ad2446b081c6e7e9cb4eb85dfaac97ce9693d9fe72e27fe5202f3f355e",
        )

    def test_check_compatibility_does_not_require_the_checkpoint(self):
        moved = self.base / "checkpoint-offline"
        os.rename(self.checkpoint, moved)
        result = trigger.check_compatibility(self.state)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(_document(result.payload)["status"], "compatible")

    def test_legacy_check_compatibility_does_not_read_corrupt_receipt_history(self):
        self.tick(S1)
        connection = sqlite3.connect(
            str(self.state / trigger.STATE_DB_NAME), isolation_level=None
        )
        try:
            connection.execute(
                "UPDATE attempts SET receipt_json = ? "
                "WHERE id = (SELECT MAX(id) FROM attempts)",
                (b"not-json",),
            )
        finally:
            connection.close()

        result = trigger.check_compatibility(self.state)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(_document(result.payload)["status"], "compatible")
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.probe_recovery_readiness(self.state)
        self.assertEqual(caught.exception.code, "trigger_checkpoint_mismatch")

    def test_check_compatibility_error_code_precedes_busy_message(self):
        failures = (
            (sqlite3.SQLITE_IOERR, "database is locked"),
            (776, "database is busy"),
        )
        for code, message in failures:
            with self.subTest(sqlite_errorcode=code):
                error = _sqlite_error(code, message)
                with mock.patch.object(
                    trigger._state_compat,
                    "open_readonly_database",
                    side_effect=error,
                ):
                    with self.assertRaises(trigger.TriggerError) as caught:
                        trigger.check_compatibility(self.state)
                self.assertEqual(caught.exception.code, "state_unavailable")
                self.assertEqual(caught.exception.exit_code, 3)

    def test_check_compatibility_rejects_unknown_version_and_missing_db(self):
        self.execute_state(
            "UPDATE meta SET value = '2' WHERE key = 'schema_version'"
        )
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.check_compatibility(self.state)
        self.assertEqual(caught.exception.code, "state_invalid")

        database = self.state / trigger.STATE_DB_NAME
        database.unlink()
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.check_compatibility(self.state)
        self.assertEqual(caught.exception.code, "state_missing")
        self.assertFalse(database.exists())

    def test_check_compatibility_rejects_hardlinked_side_file(self):
        database = self.state / trigger.STATE_DB_NAME
        side_file = Path(str(database) + "-shm")
        target = self.base / "side-file-target"
        target.write_bytes(b"synthetic side file")
        try:
            os.link(target, side_file)
        except OSError:
            self.skipTest("hard links unavailable")
        try:
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger.check_compatibility(self.state)
            self.assertEqual(caught.exception.code, "state_invalid")
        finally:
            side_file.unlink()

    def test_check_compatibility_rejects_missing_or_hardlinked_binding(self):
        binding_path = self.state / trigger.BINDING_NAME
        binding_payload = binding_path.read_bytes()
        binding_path.unlink()
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.check_compatibility(self.state)
        self.assertEqual(caught.exception.code, "state_missing")

        binding_path.write_bytes(binding_payload)
        alias = self.base / "binding-alias.json"
        try:
            os.link(binding_path, alias)
        except OSError:
            self.skipTest("hard links unavailable")
        try:
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger.check_compatibility(self.state)
            self.assertEqual(caught.exception.code, "state_invalid")
        finally:
            alias.unlink()

    def test_check_compatibility_rejects_schema_projection_changes(self):
        attempts_sql = (
            "CREATE TABLE attempts (id INTEGER PRIMARY KEY, slot TEXT NOT NULL, "
            "retry_of TEXT NOT NULL, attempt INTEGER NOT NULL, "
            "receipt_sha256 TEXT NOT NULL, receipt_json BLOB NOT NULL, "
            "exit_code INTEGER NOT NULL, status TEXT NOT NULL)"
        )
        variants = {
            "missing-table": ["DROP TABLE attempts"],
            "missing-column": ["ALTER TABLE attempts DROP COLUMN status"],
            "view-for-table": [
                "DROP TABLE attempts",
                "CREATE VIEW attempts AS SELECT 1 AS id, '' AS slot, "
                "'' AS retry_of, 1 AS attempt, '' AS receipt_sha256, "
                "X'' AS receipt_json, 0 AS exit_code, '' AS status",
            ],
            "changed-unique-constraints": [
                "DROP TABLE attempts",
                attempts_sql,
            ],
            "changed-primary-key": [
                "DROP TABLE attempts",
                "CREATE TABLE attempts (id INTEGER NOT NULL, slot TEXT NOT NULL, "
                "retry_of TEXT NOT NULL, attempt INTEGER NOT NULL, "
                "receipt_sha256 TEXT NOT NULL UNIQUE, receipt_json BLOB NOT NULL, "
                "exit_code INTEGER NOT NULL, status TEXT NOT NULL, "
                "UNIQUE(slot, retry_of), UNIQUE(slot, attempt))",
            ],
        }
        for name, statements in variants.items():
            with self.subTest(layout=name):
                state = self.base / name
                trigger.init_trigger(
                    state, self.checkpoint, self.checkpoint_sha256
                )
                connection = sqlite3.connect(
                    str(state / trigger.STATE_DB_NAME), isolation_level=None
                )
                try:
                    for statement in statements:
                        connection.execute(statement)
                finally:
                    connection.close()
                with self.assertRaises(trigger.TriggerError) as caught:
                    trigger.check_compatibility(state)
                self.assertEqual(caught.exception.code, "state_invalid")

                operations = {
                    "tick": lambda: trigger.tick(
                        state, S1, clock=lambda: NOW
                    ),
                    "due": lambda: trigger.due(
                        state, S0, 3600, 3, S0, clock=lambda: NOW
                    ),
                }
                for operation, run in operations.items():
                    with self.subTest(layout=name, operation=operation):
                        statements = []
                        open_existing = trigger._open_existing

                        def traced_open(state_path):
                            connection = open_existing(state_path)
                            connection.set_trace_callback(statements.append)
                            return connection

                        with mock.patch.object(
                            trigger, "_open_existing", side_effect=traced_open
                        ), self.verify_mock() as verifier:
                            with self.assertRaises(
                                trigger.TriggerError
                            ) as caught:
                                run()
                            self.assertEqual(caught.exception.code, "state_invalid")
                            verifier.assert_not_called()

                        normalized = [
                            " ".join(statement.upper().split())
                            for statement in statements
                        ]
                        self.assertFalse(
                            any("FROM ATTEMPTS" in statement for statement in normalized)
                        )
                        self.assertFalse(
                            any("INTO ATTEMPTS" in statement for statement in normalized)
                        )

    def test_explicit_retry_rejects_layout_change_before_history_read(self):
        self.corrupt_snapshot()
        failed = self.tick(S0)
        self.assertEqual(failed.exit_code, 3)
        retry_of = _document(failed.payload)["receipt_sha256"]
        original_rows = [
            (row["receipt_sha256"], row["receipt_json"])
            for row in self.rows()
        ]
        self.restore_checkpoint()
        self.execute_state(
            "CREATE INDEX changed_attempt_layout ON attempts(status)"
        )

        statements = []
        open_existing = trigger._open_existing

        def traced_open(state_path):
            connection = open_existing(state_path)
            connection.set_trace_callback(statements.append)
            return connection

        with mock.patch.object(
            trigger, "_open_existing", side_effect=traced_open
        ), self.verify_mock() as verifier:
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger.tick(
                    self.state, S0, retry_of, clock=lambda: NOW_LATER
                )
            self.assertEqual(
                (caught.exception.code, caught.exception.exit_code),
                ("state_invalid", 3),
            )
            verifier.assert_not_called()

        normalized = [" ".join(statement.upper().split()) for statement in statements]
        self.assertFalse(any("FROM ATTEMPTS" in statement for statement in normalized))
        self.assertFalse(any("INTO ATTEMPTS" in statement for statement in normalized))
        self.assertEqual(
            [
                (row["receipt_sha256"], row["receipt_json"])
                for row in self.rows()
            ],
            original_rows,
        )

    def test_check_compatibility_reads_committed_wal_version(self):
        database = self.state / trigger.STATE_DB_NAME
        connection = sqlite3.connect(str(database), isolation_level=None)
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE meta SET value = '999' WHERE key = 'schema_version'"
            )
            connection.execute("COMMIT")
            self.assertTrue(Path(str(database) + "-wal").exists())
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger.check_compatibility(self.state)
            self.assertEqual(caught.exception.code, "state_invalid")
            with self.verify_mock() as verifier:
                with self.assertRaises(trigger.TriggerError) as caught:
                    self.tick(S1)
                self.assertEqual(caught.exception.code, "state_invalid")
                with self.assertRaises(trigger.TriggerError) as caught:
                    trigger.due(
                        self.state,
                        S0,
                        3600,
                        3,
                        S0,
                        clock=lambda: NOW,
                    )
                self.assertEqual(caught.exception.code, "state_invalid")
                verifier.assert_not_called()
            self.assertEqual(self.attempt_count(), 0)
        finally:
            connection.close()

    def test_missing_control_directory_or_database_is_rejected(self):
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.tick(
                self.base / "absent", S1, clock=lambda: NOW
            )
        self.assertEqual(caught.exception.code, "state_missing")
        self.assertEqual(caught.exception.exit_code, 3)

        os.unlink(self.state / trigger.STATE_DB_NAME)
        with self.assertRaises(trigger.TriggerError) as caught:
            self.tick(S1)
        self.assertEqual(caught.exception.code, "state_missing")

    def test_unknown_version_and_wrong_kind_are_rejected(self):
        self.execute_state("UPDATE meta SET value = '2' WHERE key = 'schema_version'")
        with self.verify_mock() as verifier:
            self.expect("state_invalid", S1)
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 0)

        self.execute_state("UPDATE meta SET value = 'other' WHERE key = 'kind'")
        self.expect("state_invalid", S1)

    def test_missing_or_extra_meta_keys_are_rejected(self):
        self.execute_state("DELETE FROM meta WHERE key = 'binding_sha256'")
        self.expect("state_invalid", S1)
        self.execute_state("DROP TABLE attempts")
        self.expect("state_invalid", S1)

    def test_non_database_file_is_rejected(self):
        db = self.state / trigger.STATE_DB_NAME
        db.write_bytes(b"not a database\n")
        self.expect("state_invalid", S1)

    def test_corrupted_requested_receipt_is_rejected(self):
        self.tick(S1)
        self.execute_state(
            "UPDATE attempts SET receipt_json = X'00' WHERE slot = '"
            + S1
            + "'"
        )
        with self.verify_mock() as verifier:
            self.expect("state_invalid", S1)
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 1)
        self.assertEqual(
            self.query("SELECT receipt_json FROM attempts")[0]["receipt_json"],
            b"\x00",
        )

    def test_regular_side_file_is_allowed_and_preserved(self):
        db = self.state / trigger.STATE_DB_NAME
        sidecar = Path(str(db) + "-journal")
        sidecar.write_bytes(b"")
        trigger._validate_database_files(str(db))
        self.assertTrue(sidecar.exists())
        sidecar.unlink()

    def test_missing_main_database_boundary_rejects(self):
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger._validate_database_files(
                str(self.state / "missing.sqlite3")
            )
        self.assertEqual(caught.exception.code, "state_missing")

    def test_hardlinked_main_database_is_rejected(self):
        db = self.state / trigger.STATE_DB_NAME
        alias = self.base / "alias.sqlite3"
        try:
            os.link(db, alias)
        except OSError:
            self.skipTest("hard links unavailable")
        self.expect("state_invalid", S1)
        self.assertEqual(self.attempt_count(), 0)

    def test_symlinked_side_file_is_rejected(self):
        db = self.state / trigger.STATE_DB_NAME
        target = self.base / "side-target"
        target.write_bytes(b"")
        try:
            os.symlink(target, str(db) + "-wal")
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links unavailable")
        try:
            self.expect("state_invalid", S1)
            self.assertEqual(self.attempt_count(), 0)
        finally:
            os.unlink(str(db) + "-wal")
        verified = self.tick(S1)
        self.assertEqual(_document(verified.payload)["status"], "verified")

    def test_symlinked_control_directory_is_rejected(self):
        link = self.base / "state-link"
        try:
            os.symlink(self.state, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links unavailable")
        with self.assertRaises(trigger.TriggerError) as caught:
            trigger.tick(link, S1, clock=lambda: NOW)
        self.assertEqual(caught.exception.code, "state_invalid")

    def test_moved_control_directory_is_rejected_before_sqlite(self):
        moved = self.checkpoint / "moved-state"
        os.rename(self.state, moved)
        with mock.patch.object(trigger, "_connect") as connect:
            with self.assertRaises(trigger.TriggerError) as caught:
                trigger.tick(moved, S1, clock=lambda: NOW)
            connect.assert_not_called()
        self.assertEqual(caught.exception.code, "state_invalid")
        self.assertEqual(caught.exception.exit_code, 3)

    def test_binding_isolation_is_rechecked_before_sqlite(self):
        binding = self.binding()
        binding["checkpoint_path"] = str(self.base)
        self.write_binding(binding)
        with mock.patch.object(trigger, "_connect") as connect:
            with self.assertRaises(trigger.TriggerError) as caught:
                self.tick(S1)
            connect.assert_not_called()
        self.assertEqual(caught.exception.code, "state_invalid")

    def test_reserved_marker_blocks_sqlite_before_opening(self):
        for marker in ("RLA-Workbench.json", "RLA-Intake.json"):
            with self.subTest(marker=marker):
                path = self.state / marker
                path.write_bytes(b"{}\n")
                try:
                    with mock.patch.object(trigger, "_connect") as connect:
                        self.expect("state_invalid", S1)
                        connect.assert_not_called()
                finally:
                    path.unlink()

    def test_long_checkpoint_path_round_trips_at_the_admission_limit(self):
        binding = self.binding()
        binding["checkpoint_path"] = os.path.join(
            str(self.base), "a" * 1500
        )
        self.write_binding(binding)
        payload, read = trigger._read_binding(str(self.state))
        self.assertGreater(len(read["checkpoint_path"]), 1024)
        self.assertEqual(
            trigger._canonical_document(read), payload
        )

    def test_binding_byte_limit_covers_maximum_escaped_paths(self):
        binding = self.binding()
        room = 4096 - len(str(self.base)) - 1
        binding["checkpoint_path"] = os.path.join(
            str(self.base), "\U0001f600" * room
        )
        self.write_binding(binding)
        payload, read = trigger._read_binding(str(self.state))
        self.assertEqual(len(read["checkpoint_path"]), 4096)
        self.assertGreater(len(payload), 16 * 1024)
        self.assertLessEqual(len(payload), trigger.MAX_BINDING_BYTES)

    def test_binding_must_be_canonical(self):
        path = self.state / trigger.BINDING_NAME
        binding = self.binding()
        path.write_text(
            json.dumps(binding, indent=4) + "\n", encoding="utf-8"
        )
        with mock.patch.object(trigger, "_connect") as connect:
            self.expect("state_invalid", S1)
            connect.assert_not_called()

    def test_binding_digest_mismatch_is_rejected_inside_the_transaction(self):
        binding = self.binding()
        binding["workspace_id"] = "x" * 32
        self.write_binding(binding)
        # The rewritten binding is canonical and passes the pre-open checks,
        # but the SQLite meta digest still names the original binding bytes.
        with mock.patch.object(
            trigger, "_connect", wraps=trigger._connect
        ) as connect:
            self.expect("state_invalid", S1)
            self.assertEqual(connect.call_count, 1)
        self.assertEqual(self.attempt_count(), 0)

    def test_unhashable_diagnostic_in_requested_row_is_state_invalid(self):
        self.insert_receipt(S1, 1, "failed", diagnostic=[])
        with self.verify_mock() as verifier:
            self.expect("state_invalid", S1)
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 1)

    def test_unhashable_diagnostic_in_latest_row_is_state_invalid(self):
        self.insert_receipt(S1, 1, "failed", diagnostic={"code": "changed"})
        with self.verify_mock() as verifier:
            self.expect("state_invalid", S2, clock=lambda: NOW_LATE)
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 1)

    def test_write_phase_failures_are_ledger_errors_and_roll_back(self):
        cases = (
            ("begin", 10, "disk I/O error"),
            ("begin", 13, "database or disk is full"),
            ("insert", 10, "disk I/O error"),
            ("insert", 13, "database or disk is full"),
            ("commit", 10, "disk I/O error"),
            ("commit", 13, "database or disk is full"),
        )
        for fail_on, code, message in cases:
            with self.subTest(fail_on=fail_on, code=code):
                exception, fake = self.run_tick_failure(
                    fail_on, code, message
                )
                self.assertEqual(exception.code, "ledger_error")
                self.assertEqual(exception.exit_code, 4)
                self.assertEqual(
                    fake.rolled_back, fail_on != "begin"
                )
                self.assertEqual(self.attempt_count(), 0)

    def test_begin_notadb_is_a_control_state_rejection(self):
        exception, fake = self.run_tick_failure(
            "begin", 26, "file is not a database"
        )
        self.assertEqual(exception.code, "state_invalid")
        self.assertEqual(exception.exit_code, 3)
        self.assertFalse(fake.rolled_back)

    def test_write_lock_is_busy_and_rolled_back(self):
        binding_payload, binding = trigger._read_binding(str(self.state))
        real = trigger._connect(str(self.state / trigger.STATE_DB_NAME))
        fake = _FailingConnection(
            real, "insert", _sqlite_error(5, "database is locked")
        )
        try:
            result = trigger._run_tick(
                fake,
                binding,
                _digest(binding_payload),
                S1,
                trigger._slot_datetime(S1),
                None,
                NOW,
            )
        finally:
            fake.close()
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(_document(result.payload)["status"], "busy")
        self.assertTrue(fake.rolled_back)
        self.assertEqual(self.attempt_count(), 0)

    def test_sqlite_busy_is_resendable(self):
        blocker = sqlite3.connect(
            str(self.state / trigger.STATE_DB_NAME), isolation_level=None
        )
        try:
            blocker.execute("BEGIN IMMEDIATE")
            with mock.patch.object(trigger, "BUSY_TIMEOUT_SECONDS", 0.05):
                busy = self.tick(S1)
            self.assertEqual(busy.exit_code, 1)
            self.assertEqual(_document(busy.payload)["status"], "busy")
            self.assertEqual(self.attempt_count(), 0)
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()
        verified = self.tick(S1)
        self.assertEqual(_document(verified.payload)["status"], "verified")
        self.assertEqual(self.attempt_count(), 1)


class ConcurrencyTests(TriggerCase):
    def test_concurrent_same_slot_verifies_once(self):
        real = trigger._recovery.verify_checkpoint
        calls = []
        guard = threading.Lock()

        def slow(checkpoint, digest):
            with guard:
                calls.append((checkpoint, digest))
            time.sleep(0.05)
            return real(checkpoint, digest)

        barrier = threading.Barrier(2)
        results = [None, None]
        errors = []

        def run(index):
            try:
                barrier.wait(timeout=5)
                results[index] = trigger.tick(
                    self.state, S1, clock=lambda: NOW
                )
            except BaseException as exc:  # noqa: BLE001 - test report
                errors.append(exc)

        with mock.patch.object(
            trigger._recovery, "verify_checkpoint", slow
        ):
            threads = [
                threading.Thread(target=run, args=(index,))
                for index in range(2)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertEqual(len(calls), 1)
        self.assertEqual(results[0].payload, results[1].payload)
        self.assertEqual(results[0].exit_code, 0)
        self.assertEqual(self.attempt_count(), 1)


class DueTests(TriggerCase):
    def due(self, wake=S0, now=NOW, start=S0, period=3600, slots=3):
        return trigger.due(
            self.state, start, period, slots, wake, clock=lambda: now
        )

    def test_boundaries_and_immediate_statuses(self):
        cases = [
            ("2026-11-25T05:59:59Z", NOW, "not_due", None),
            (S1, trigger._slot_datetime(S0), "not_due", S1),
            (S0, NOW, "missed", S0),
            (
                "2026-11-25T09:00:00Z",
                trigger._slot_datetime("2026-11-25T09:00:00Z"),
                "window_closed",
                None,
            ),
        ]
        with self.verify_mock(side_effect=AssertionError("unexpected read")):
            for wake, now, status, slot in cases:
                with self.subTest(status=status):
                    result = self.due(wake, now)
                    self.assertEqual(
                        (result.exit_code, _document(result.payload)),
                        (
                            0,
                            {
                                "status": status,
                                "slot": slot,
                                "trigger_id": self.binding()["trigger_id"],
                            },
                        ),
                    )
        self.assertEqual(self.attempt_count(), 0)
        result = self.due(S0, trigger._slot_datetime(S0))
        self.assertEqual(_document(result.payload)["slot"], S0)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.due(S0, NOW).payload, result.payload)

    def test_failure_priority_retry_and_tick_history(self):
        self.corrupt_snapshot()
        failed = self.due(S0, trigger._slot_datetime(S0))
        self.assertEqual(failed.exit_code, 3)
        self.assertEqual(self.due(S1, NOW).payload, failed.payload)
        self.restore_checkpoint()
        digest = _document(failed.payload)["receipt_sha256"]
        success = self.tick(S0, digest)
        self.assertEqual(self.due(S0, NOW).payload, success.payload)
        self.assertEqual(self.tick(S0).payload, failed.payload)
        self.assertEqual(self.attempt_count(), 2)

    def test_manual_slot_failure_and_clock_behind(self):
        manual = "2026-11-25T07:30:00Z"
        self.tick(manual)
        result = self.due(S0, trigger._slot_datetime(S0))
        self.assertEqual(
            (_document(result.payload)["status"], result.exit_code),
            ("clock_behind", 1),
        )
        result = self.due(
            S1, trigger._slot_datetime("2026-11-25T07:45:00Z")
        )
        self.assertEqual(_document(result.payload)["status"], "obsolete")
        self.corrupt_snapshot()
        failure = self.tick(S2, clock=lambda: NOW_LATE)
        self.assertEqual(self.due(S0, NOW).payload, failure.payload)

    def test_invalid_arguments_before_state_open(self):
        cases = [
            (S0, 0, 1, S0),
            (S0, 86401, 1, S0),
            (S0, 1, 0, S0),
            (S0, 1, 65, S0),
            ("bad", 1, 1, S0),
            (S0, 1, 1, "bad"),
            ("9999-12-31T23:59:59Z", 1, 1, S0),
        ]
        for start, period, slots, wake in cases:
            with self.subTest(start=start, period=period, slots=slots, wake=wake):
                with mock.patch.object(
                    trigger, "_open_state", side_effect=AssertionError("opened")
                ):
                    with self.assertRaises(trigger.TriggerError) as error:
                        trigger.due(self.state, start, period, slots, wake)
                self.assertEqual(
                    (error.exception.code, error.exception.exit_code),
                    ("usage_error", 2),
                )

    def test_concurrent_wakes_same_slot(self):
        barrier = threading.Barrier(2)
        results, errors = [], []

        def worker(wake):
            try:
                barrier.wait()
                results.append(
                    self.due(
                        wake, trigger._slot_datetime("2026-11-25T06:30:00Z")
                    )
                )
            except BaseException as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(wake,))
            for wake in (S0, "2026-11-25T06:15:00Z")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].payload, results[1].payload)
        self.assertEqual(self.attempt_count(), 1)

    def test_due_reads_clock_after_waiting_for_write_lock(self):
        blocker = sqlite3.connect(
            str(self.state / trigger.STATE_DB_NAME), isolation_level=None
        )
        begin_seen = threading.Event()
        clock_called = threading.Event()
        current = [trigger._slot_datetime(S0)]
        results = []
        errors = []
        original_connect = trigger._connect

        def traced_connect(path):
            connection = original_connect(path)

            def trace(statement):
                if statement.strip().upper() == "BEGIN IMMEDIATE":
                    begin_seen.set()

            connection.set_trace_callback(trace)
            return connection

        def clock():
            clock_called.set()
            return current[0]

        def worker():
            try:
                results.append(
                    trigger.due(self.state, S0, 3600, 3, S0, clock=clock)
                )
            except BaseException as exc:  # noqa: BLE001 - test report
                errors.append(exc)

        blocker.execute("BEGIN IMMEDIATE")
        try:
            with mock.patch.object(trigger, "BUSY_TIMEOUT_SECONDS", 5), (
                mock.patch.object(trigger, "_connect", traced_connect)
            ), self.verify_mock() as verifier:
                thread = threading.Thread(target=worker)
                thread.start()
                try:
                    self.assertTrue(begin_seen.wait(timeout=3))
                    self.assertFalse(clock_called.is_set())
                    current[0] = trigger._slot_datetime(S1)
                finally:
                    blocker.execute("ROLLBACK")
                    thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
                self.assertEqual(errors, [])
                self.assertTrue(clock_called.is_set())
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].exit_code, 0)
                self.assertEqual(_document(results[0].payload)["status"], "missed")
                verifier.assert_not_called()
                self.assertEqual(self.attempt_count(), 0)
        finally:
            blocker.close()

    def test_due_rejects_corrupt_older_slot_receipt(self):
        self.assertEqual(self.tick(S0).exit_code, 0)
        self.assertEqual(self.tick(S1).exit_code, 0)
        self.execute_state(
            "UPDATE attempts SET receipt_json = x'7b7d' "
            "WHERE slot = '2026-11-25T06:00:00Z'"
        )
        with self.verify_mock() as verifier:
            with self.assertRaises(trigger.TriggerError) as caught:
                self.due(S0, NOW)
            self.assertEqual(
                (caught.exception.code, caught.exception.exit_code),
                ("state_invalid", 3),
            )
            verifier.assert_not_called()
        self.assertEqual(self.attempt_count(), 2)


class CliTests(TriggerCase):
    def run_intake(self, *argv, stdout_error=False):
        stdout = bytearray()
        stderr = bytearray()

        def write_stdout(payload):
            if stdout_error:
                raise OSError("closed")
            stdout.extend(payload)

        def write_stderr(message):
            stderr.extend(message.encode("utf-8"))

        with mock.patch.object(intake, "_write_stdout", write_stdout), (
            mock.patch.object(intake, "_write_stderr", write_stderr)
        ):
            code = intake.main(list(argv))
        return code, bytes(stdout), bytes(stderr)

    def test_cli_due(self):
        with mock.patch.object(
            trigger, "_utc_now", return_value=trigger._slot_datetime(S0)
        ):
            code, payload, stderr = self.run_intake(
                "checkpoint-trigger",
                "due",
                "--state",
                str(self.state),
                "--start",
                S0,
                "--every-seconds",
                "3600",
                "--slots",
                "3",
                "--wake",
                S0,
            )
        self.assertEqual((code, stderr), (0, b""))
        self.assertEqual(_document(payload)["status"], "verified")
        self.assertEqual(payload, trigger._canonical_document(_document(payload)))

    def test_cli_check_compat_success_busy_and_output_failure(self):
        moved = self.base / "checkpoint-offline"
        os.rename(self.checkpoint, moved)
        code, stdout, stderr = self.run_intake(
            "check-compat", "--state", str(self.state)
        )
        self.assertEqual((code, stderr), (0, b""))
        document = _document(stdout)
        self.assertEqual(document["status"], "compatible")
        self.assertEqual(document["store"], "checkpoint_trigger")
        self.assertEqual(stdout, trigger._canonical_document(document))

        with mock.patch.object(
            trigger, "check_compatibility", return_value=trigger._busy_output()
        ):
            code, stdout, stderr = self.run_intake(
                "check-compat", "--state", str(self.state)
            )
        self.assertEqual((code, stderr), (1, b""))
        self.assertEqual(_document(stdout), {"status": "busy"})

        with mock.patch.object(
            trigger,
            "check_compatibility",
            side_effect=trigger.TriggerError("usage_error", 2),
        ):
            code, stdout, stderr = self.run_intake(
                "check-compat", "--state", str(self.state)
            )
        self.assertEqual((code, stdout, stderr), (2, b"", b"usage_error\n"))

        with mock.patch.object(
            trigger, "check_compatibility", return_value=trigger.check_compatibility(self.state)
        ):
            code, stdout, stderr = self.run_intake(
                "check-compat", "--state", str(self.state), stdout_error=True
            )
        self.assertEqual((code, stdout), (4, b""))
        self.assertEqual(stderr, b"output_error\n")

    def test_cli_init_and_tick_contract(self):
        state = self.base / "cli-state"
        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "init",
            "--state",
            str(state),
            "--checkpoint",
            str(self.checkpoint),
            "--checkpoint-sha256",
            self.checkpoint_sha256,
        )
        self.assertEqual((code, stderr), (0, b""))
        self.assertEqual(_document(stdout)["status"], "initialized")

        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger", "tick", "--state", str(state), "--slot", PAST
        )
        self.assertEqual((code, stderr), (0, b""))
        document = _document(stdout)
        self.assertEqual(document["status"], "verified")
        first = stdout

        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger", "tick", "--state", str(state), "--slot", PAST
        )
        self.assertEqual((code, stderr), (0, b""))
        self.assertEqual(stdout, first)

    def test_cli_failure_receipt_and_pause(self):
        self.corrupt_snapshot()
        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(self.state),
            "--slot",
            PAST,
        )
        self.assertEqual((code, stderr), (3, b""))
        failed = _document(stdout)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["diagnostic"], "checkpoint_invalid")

        code, replay, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(self.state),
            "--slot",
            PAST,
        )
        self.assertEqual((code, stderr), (3, b""))
        self.assertEqual(replay, stdout)

        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(self.state),
            "--slot",
            PAST_LATER,
        )
        self.assertEqual((code, stderr), (1, b""))
        self.assertEqual(_document(stdout)["status"], "paused")

    def test_cli_fixed_diagnostics_keep_stdout_empty(self):
        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(self.state),
            "--slot",
            S1,
            "--retry-of",
            "f" * 64,
        )
        self.assertEqual((code, stdout), (3, b""))
        self.assertEqual(stderr, b"retry_invalid\n")

        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(self.state),
            "--slot",
            "not-a-slot",
        )
        self.assertEqual((code, stdout), (2, b""))
        self.assertEqual(stderr, b"usage_error\n")

        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            "relative-state",
            "--slot",
            S1,
        )
        self.assertEqual((code, stdout), (2, b""))
        self.assertEqual(stderr, b"usage_error\n")

    def test_cli_init_rejection_keeps_stdout_empty(self):
        state = self.checkpoint / "nested-state"
        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "init",
            "--state",
            str(state),
            "--checkpoint",
            str(self.checkpoint),
            "--checkpoint-sha256",
            self.checkpoint_sha256,
        )
        self.assertEqual((code, stdout), (3, b""))
        self.assertEqual(stderr, b"state_invalid\n")
        self.assertFalse(os.path.lexists(state))

    def test_lost_stdout_after_commit_can_be_retrieved(self):
        state = self.base / "lost-state"
        trigger.init_trigger(state, self.checkpoint, self.checkpoint_sha256)
        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(state),
            "--slot",
            PAST,
            stdout_error=True,
        )
        self.assertEqual((code, stdout), (4, b""))
        self.assertEqual(stderr, b"output_error\n")

        uri = Path(state / trigger.STATE_DB_NAME).as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        try:
            row = connection.execute(
                "SELECT receipt_json FROM attempts"
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row)

        code, stdout, stderr = self.run_intake(
            "checkpoint-trigger",
            "tick",
            "--state",
            str(state),
            "--slot",
            PAST,
        )
        self.assertEqual((code, stderr), (0, b""))
        self.assertEqual(stdout, row[0])
        document = _document(stdout)
        self.assertEqual(document["attempt"], 1)
        self.assertEqual(
            document["receipt_sha256"], _receipt_digest(stdout)
        )


if __name__ == "__main__":
    unittest.main()
