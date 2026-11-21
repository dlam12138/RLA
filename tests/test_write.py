"""Synthetic-only tests for the ADR-0004 write rehearsal internals.

Every test creates its own temporary directory. No test reads user data,
runs a formal rehearsal, or touches the Git index.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import _support

from rla import _write

BASE = datetime.datetime(2026, 11, 21, 12, 0, 0, tzinfo=datetime.timezone.utc)

R1_TEXT = '{"kind":"synthetic_note","version":"r1","value":1}\n'
R2_TEXT = '{"kind":"synthetic_note","version":"r2","value":2}\n'
R1_BYTES = R1_TEXT.encode("utf-8")
R2_BYTES = R2_TEXT.encode("utf-8")
NOTE_BYTES = "合成手写笔记：不得改动。\n".encode("utf-8")
ATTACHMENT_BYTES = b"synthetic-attachment-v1\n"


def at(seconds: int) -> datetime.datetime:
    return BASE + datetime.timedelta(seconds=seconds)


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class ManualClock:
    def __init__(self, value):
        self.value = value
        self.calls = []

    def __call__(self):
        self.calls.append(self.value)
        return self.value


def child_code(body: str) -> str:
    prefix = "import sys\n"
    if _support.USE_SOURCE_TREE:
        prefix += f"sys.path.insert(0, {str(_support.SRC)!r})\n"
    return prefix + body


class WriteCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="rla-write-test-")
        self.root = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def target(self, name):
        return self.root / _write.TARGET_DIR / name

    def state(self, name):
        return self.root / _write.STATE_DIR / name

    def init(self, r1=R1_BYTES, note=NOTE_BYTES, attachment=ATTACHMENT_BYTES):
        return _write.initialize_root(
            str(self.root),
            r1_content=r1,
            note_content=note,
            attachment_content=attachment,
        )

    def freeze(self, output=R2_BYTES):
        self.frozen = _write.freeze_plan(str(self.root), output)
        return self.frozen

    def approve(self, expires_at=at(600), now=at(0)):
        return _write.approve(
            str(self.root),
            approver="synthetic-reviewer",
            expected_plan_sha256=self.frozen["plan_sha256"],
            expires_at=expires_at,
            now=now,
        )

    def lease(
        self,
        holder="runner-a",
        generation=1,
        ttl_seconds=600,
        now=at(0),
        takeover=False,
    ):
        return _write.acquire_lease(
            str(self.root),
            holder=holder,
            generation=generation,
            ttl_seconds=ttl_seconds,
            now=now,
            takeover=takeover,
        )

    def prepare(self, now=at(0)):
        return _write.prepare_backup(str(self.root), now=now)

    def commit(self, holder="runner-a", generation=1, now=at(0)):
        return _write.commit(
            str(self.root),
            holder=holder,
            generation=generation,
            now=now,
        )

    def ready(self):
        self.init()
        self.frozen = self.freeze()
        self.approve()
        self.lease()
        prepared = self.prepare()
        self.assertEqual(prepared["status"], "prepared", prepared)
        return prepared

    def assert_no_target(self):
        self.assertFalse(self.target(_write.R2_NAME).exists())

    def assert_evidence(self, result, area, name, expected, actual):
        evidence = result["evidence"]
        self.assertEqual(evidence["area"], area)
        self.assertEqual(evidence["file"], name)
        self.assertEqual(evidence["expected_sha256"], expected)
        self.assertEqual(evidence["actual_sha256"], actual)
        self.assertEqual(evidence["plan_sha256"], self.frozen["plan_sha256"])
        self.assertEqual(
            evidence["approval_sha256"],
            sha256(self.state(_write.APPROVAL_NAME).read_bytes()),
        )

    def assert_directory_empty(self, name):
        self.assertEqual(sorted(os.listdir(self.root / name)), [])

    def tamper_plan(self, frozen):
        value = json.loads(frozen["plan_bytes"].decode("utf-8"))
        changed = '{"kind":"synthetic_note","version":"r2","value":3}\n'
        payload = changed.encode("utf-8")
        value["after"]["text"] = changed
        value["after"]["bytes"] = len(payload)
        value["after"]["sha256"] = sha256(payload)
        value["visible_diff"] = "tampered\n"
        data = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(
            "utf-8"
        )
        self.state(_write.PLAN_NAME).write_bytes(data)
        return data


class PlanTests(WriteCase):
    def test_initialize_creates_only_the_fixed_fixture(self):
        normalized = self.init()
        self.assertEqual(_write._open_root(str(self.root)), normalized)
        self.assertEqual(
            (self.root / _write.MARKER_NAME).read_bytes(),
            _write.MARKER_BYTES,
        )
        self.assertEqual(
            sorted(os.listdir(self.root)),
            sorted([_write.MARKER_NAME, *_write.DIR_NAMES]),
        )
        self.assertEqual(
            sorted(os.listdir(self.root / _write.TARGET_DIR)),
            sorted(_write.TARGET_BEFORE),
        )
        self.assertEqual(self.target(_write.R1_NAME).read_bytes(), R1_BYTES)

    def test_freeze_plan_binds_digests_text_diff_and_plan_bytes(self):
        self.init()
        frozen = self.freeze()
        plan = frozen["plan"]
        self.assertEqual(plan["rehearsal_root"], _write._open_root(str(self.root)))
        self.assertEqual(plan["before"]["sha256"], sha256(R1_BYTES))
        self.assertEqual(plan["after"]["sha256"], sha256(R2_BYTES))
        self.assertEqual(plan["before"]["text"], R1_TEXT)
        self.assertEqual(plan["after"]["text"], R2_TEXT)
        self.assertIn("-", plan["visible_diff"])
        self.assertIn("+", plan["visible_diff"])
        protection = {item["name"]: item for item in plan["object"]["protection"]}
        self.assertEqual(protection[_write.NOTE_NAME]["sha256"], sha256(NOTE_BYTES))
        self.assertEqual(
            protection[_write.ATTACHMENT_NAME]["sha256"],
            sha256(ATTACHMENT_BYTES),
        )
        stored = self.state(_write.PLAN_NAME).read_bytes()
        self.assertEqual(stored, frozen["plan_bytes"])
        self.assertEqual(sha256(stored), frozen["plan_sha256"])

    def test_freeze_requires_fixed_target_and_no_existing_r2(self):
        self.init()
        (self.root / _write.TARGET_DIR / "extra.txt").write_bytes(b"x")
        with self.assertRaises(_write.RehearsalError) as raised:
            self.freeze()
        self.assertEqual(raised.exception.code, "target_boundary")

        self.tearDown()
        self.setUp()
        self.init()
        self.target(_write.R2_NAME).write_bytes(b"existing")
        with self.assertRaises(_write.RehearsalError) as raised:
            self.freeze()
        self.assertEqual(raised.exception.code, "target_boundary")

    def test_freeze_rejects_no_change_and_non_utf8_output(self):
        self.init()
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.freeze_plan(str(self.root), R1_BYTES)
        self.assertEqual(raised.exception.code, "no_change")

        with self.assertRaises(_write.RehearsalError) as raised:
            _write.freeze_plan(str(self.root), b"\xff\xfe")
        self.assertEqual(raised.exception.code, "output_not_text")
        self.assertFalse(self.state(_write.PLAN_NAME).exists())

    def test_freeze_rejects_content_and_plans_over_fixed_caps(self):
        self.init()
        oversized = b"x" * (_write.MAX_CONTENT_BYTES + 1)
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.freeze_plan(str(self.root), oversized)
        self.assertEqual(raised.exception.code, "invalid_content")
        self.assertFalse(self.state(_write.PLAN_NAME).exists())
        self.assert_no_target()

        escaped = b"\x01" * _write.MAX_CONTENT_BYTES
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.freeze_plan(str(self.root), escaped)
        self.assertEqual(raised.exception.code, "plan_too_large")
        self.assertFalse(self.state(_write.PLAN_NAME).exists())
        self.assert_no_target()

    def test_initialize_requires_empty_absolute_local_root(self):
        (self.root / "existing.txt").write_bytes(b"x")
        with self.assertRaises(_write.RehearsalError) as raised:
            self.init()
        self.assertEqual(raised.exception.code, "root_not_empty")

        for root in ("relative", r"\\server\share", r"C:relative"):
            with self.subTest(root=root):
                with self.assertRaises(_write.RehearsalError) as raised:
                    _write.initialize_root(
                        root,
                        r1_content=R1_BYTES,
                        note_content=NOTE_BYTES,
                        attachment_content=ATTACHMENT_BYTES,
                    )
                self.assertEqual(raised.exception.code, "invalid_root")

    def test_root_boundary_marker_and_state_entries_are_enforced(self):
        self.init()
        (self.root / "extra.txt").write_bytes(b"x")
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.inspect_authority(str(self.root))
        self.assertEqual(raised.exception.code, "root_boundary")

        self.tearDown()
        self.setUp()
        self.init()
        (self.root / _write.MARKER_NAME).write_bytes(b"wrong-marker\n")
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.inspect_authority(str(self.root))
        self.assertEqual(raised.exception.code, "invalid_marker")

        self.tearDown()
        self.setUp()
        self.init()
        (self.root / _write.STATE_DIR / "foreign.json").write_bytes(b"{}")
        with self.assertRaises(_write.RehearsalError) as raised:
            self.freeze()
        self.assertEqual(raised.exception.code, "state_boundary")


class ApprovalTests(WriteCase):
    def test_approval_binds_plan_digest_person_expiry_and_status(self):
        self.init()
        frozen = self.freeze()
        approval = self.approve()
        self.assertEqual(approval["plan_sha256"], frozen["plan_sha256"])
        self.assertEqual(approval["approver"], "synthetic-reviewer")
        self.assertEqual(approval["status"], "active")

        authority = _write.inspect_authority(str(self.root), now=at(1))
        self.assertEqual(authority["approval"]["status"], "active")
        self.assertEqual(authority["lease"]["status"], "none")

    def test_approval_rejects_a_different_valid_plan_than_the_confirmed_digest(self):
        self.init()
        frozen = self.freeze()
        self.tamper_plan(frozen)
        replacement = sha256(self.state(_write.PLAN_NAME).read_bytes())
        self.assertNotEqual(replacement, frozen["plan_sha256"])

        with self.assertRaises(_write.RehearsalError) as raised:
            self.approve()
        self.assertEqual(raised.exception.code, "plan_changed")
        self.assertFalse(self.state(_write.APPROVAL_NAME).exists())

        accepted = _write.approve(
            str(self.root),
            approver="synthetic-reviewer",
            expected_plan_sha256=replacement,
            expires_at=at(600),
            now=at(0),
        )
        self.assertEqual(accepted["plan_sha256"], replacement)

    def test_approval_expiry_uses_clock_sampled_after_plan_read(self):
        self.init()
        self.freeze()
        clock = ManualClock(at(0))
        original = _write._load_plan

        def read_then_advance(root):
            value = original(root)
            clock.value = at(20)
            return value

        with mock.patch.object(_write, "_load_plan", side_effect=read_then_advance):
            with self.assertRaises(_write.RehearsalError) as raised:
                self.approve(expires_at=at(10), now=clock)
        self.assertEqual(raised.exception.code, "approval_expired")
        self.assertFalse(self.state(_write.APPROVAL_NAME).exists())

    def test_approval_requires_plan_and_valid_expiry(self):
        self.init()
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.approve(
                str(self.root),
                approver="synthetic-reviewer",
                expected_plan_sha256="0" * 64,
                expires_at=at(600),
                now=at(0),
            )
        self.assertEqual(raised.exception.code, "plan_missing")

        frozen = self.freeze()
        naive = datetime.datetime(2026, 11, 21, 12, 30)
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.approve(
                str(self.root),
                approver="synthetic-reviewer",
                expected_plan_sha256=frozen["plan_sha256"],
                expires_at=naive,
                now=at(0),
            )
        self.assertEqual(raised.exception.code, "invalid_expiry")

        with self.assertRaises(_write.RehearsalError) as raised:
            self.approve(expires_at=at(0), now=at(0))
        self.assertEqual(raised.exception.code, "approval_expired")

        with self.assertRaises(_write.RehearsalError) as raised:
            _write.approve(
                str(self.root),
                approver="   ",
                expected_plan_sha256=frozen["plan_sha256"],
                expires_at=at(600),
                now=at(0),
            )
        self.assertEqual(raised.exception.code, "invalid_approver")
        self.assertFalse(self.state(_write.APPROVAL_NAME).exists())

    def test_denial_is_a_separate_terminal_record(self):
        self.init()
        self.freeze()
        denial = _write.deny_plan(
            str(self.root),
            actor="synthetic-reviewer",
            reason="synthetic rejection",
            expected_plan_sha256=self.frozen["plan_sha256"],
            now=at(1),
        )
        self.assertEqual(denial["kind"], _write.DENIAL_KIND)
        with self.assertRaises(_write.RehearsalError) as raised:
            self.approve()
        self.assertEqual(raised.exception.code, "approval_denied")
        authority = _write.inspect_authority(str(self.root), now=at(2))
        self.assertEqual(authority["approval"]["status"], "denied")
        self.assertFalse(self.state(_write.APPROVAL_NAME).exists())

    def test_denial_rejects_a_different_valid_plan_than_the_confirmed_digest(self):
        self.init()
        frozen = self.freeze()
        self.tamper_plan(frozen)
        with self.assertRaises(_write.RehearsalError) as raised:
            _write.deny_plan(
                str(self.root),
                actor="synthetic-reviewer",
                reason="synthetic rejection",
                expected_plan_sha256=frozen["plan_sha256"],
                now=at(1),
            )
        self.assertEqual(raised.exception.code, "plan_changed")
        self.assertFalse(self.state(_write.DENIAL_NAME).exists())

    def test_withdrawal_keeps_the_approval_record(self):
        self.init()
        frozen = self.freeze()
        self.approve()
        withdrawal = _write.withdraw_approval(str(self.root), actor="synthetic-reviewer", now=at(5))
        self.assertEqual(withdrawal["plan_sha256"], frozen["plan_sha256"])
        self.assertTrue(self.state(_write.APPROVAL_NAME).exists())
        authority = _write.inspect_authority(str(self.root), now=at(6))
        self.assertEqual(authority["approval"]["status"], "withdrawn")

    def test_tampered_plan_is_reported_against_the_approval(self):
        self.init()
        frozen = self.freeze()
        self.approve()
        self.tamper_plan(frozen)
        authority = _write.inspect_authority(str(self.root), now=at(1))
        self.assertEqual(authority["approval"]["status"], "plan_changed")

        result = self.prepare()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["reason"], "plan_changed")
        self.assert_no_target()

    def test_corrupt_approval_and_lease_records_are_refused(self):
        self.ready()
        self.state(_write.APPROVAL_NAME).write_bytes(b"{not json")
        result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "approval_invalid")
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        self.prepare()
        self.state(_write.LEASES_NAME).write_bytes(b"{not json\n")
        result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "lease_invalid")
        self.assert_no_target()


class BackupTests(WriteCase):
    def test_prepare_backs_up_and_restores_each_item(self):
        self.init()
        frozen = self.freeze()
        self.approve()
        self.lease()
        result = self.prepare()
        self.assertEqual(result["status"], "prepared")
        for name in _write.TARGET_BEFORE:
            expected = self.target(name).read_bytes()
            self.assertEqual(
                (self.root / _write.BACKUP_DIR / name).read_bytes(),
                expected,
            )
            self.assertEqual(
                (self.root / _write.RESTORE_DIR / name).read_bytes(),
                expected,
            )
        baseline = json.loads(self.state(_write.BASELINE_NAME).read_bytes())
        self.assertEqual(baseline["plan_sha256"], frozen["plan_sha256"])
        self.assertEqual(
            {item["name"] for item in baseline["files"]},
            set(_write.TARGET_BEFORE),
        )
        self.assert_no_target()

    def test_prepare_requires_an_active_approval(self):
        self.init()
        self.freeze()
        self.lease()
        result = self.prepare()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["reason"], "approval_missing")
        self.assert_directory_empty(_write.BACKUP_DIR)
        self.assert_directory_empty(_write.RESTORE_DIR)
        self.assert_no_target()

    def test_prepare_stops_for_denied_withdrawn_and_expired_approval(self):
        self.init()
        self.freeze()
        _write.deny_plan(
            str(self.root),
            actor="synthetic-reviewer",
            reason="synthetic rejection",
            expected_plan_sha256=self.frozen["plan_sha256"],
            now=at(1),
        )
        result = self.prepare(now=at(2))
        self.assertEqual(result["reason"], "approval_denied")
        self.assert_directory_empty(_write.BACKUP_DIR)

        self.tearDown()
        self.setUp()
        self.init()
        self.freeze()
        self.approve()
        _write.withdraw_approval(str(self.root), actor="synthetic-reviewer", now=at(5))
        result = self.prepare(now=at(6))
        self.assertEqual(result["reason"], "approval_withdrawn")
        self.assert_directory_empty(_write.BACKUP_DIR)

        self.tearDown()
        self.setUp()
        self.init()
        self.freeze()
        self.approve(expires_at=at(10))
        result = self.prepare(now=at(20))
        self.assertEqual(result["reason"], "approval_expired")
        self.assert_directory_empty(_write.BACKUP_DIR)

    def test_same_version_r1_drift_stops_before_any_backup(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        self.target(_write.R1_NAME).write_bytes(R1_BYTES + b"drift")
        result = self.prepare()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["reason"], "r1_drift")
        self.assert_evidence(
            result,
            "target",
            _write.R1_NAME,
            sha256(R1_BYTES),
            sha256(R1_BYTES + b"drift"),
        )
        self.assert_directory_empty(_write.BACKUP_DIR)
        self.assert_directory_empty(_write.RESTORE_DIR)
        self.assertFalse(self.state(_write.BASELINE_NAME).exists())
        self.assert_no_target()

    def test_same_version_protection_drift_stops_before_any_backup(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        self.target(_write.NOTE_NAME).write_bytes(b"changed note")
        result = self.prepare()
        self.assertEqual(result["reason"], "protection_drift")
        self.assert_evidence(
            result,
            "target",
            _write.NOTE_NAME,
            sha256(NOTE_BYTES),
            sha256(b"changed note"),
        )
        self.assert_directory_empty(_write.BACKUP_DIR)
        self.assert_no_target()

    def test_backup_corruption_stops_and_retains_partial_evidence(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        original = _write._write_new_file

        def corrupt(path, payload):
            if Path(path).parent.name == _write.BACKUP_DIR:
                original(path, payload + b"corrupt")
            else:
                original(path, payload)

        with mock.patch.object(_write, "_write_new_file", side_effect=corrupt):
            result = self.prepare()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["reason"], "backup_verify_failed")
        self.assert_evidence(
            result,
            "backup",
            _write.R1_NAME,
            sha256(R1_BYTES),
            sha256(R1_BYTES + b"corrupt"),
        )
        self.assertTrue((self.root / _write.BACKUP_DIR / _write.R1_NAME).exists())
        self.assert_directory_empty(_write.RESTORE_DIR)
        self.assert_no_target()

    def test_restore_corruption_stops_and_retains_partial_evidence(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        original = _write._write_new_file

        def corrupt(path, payload):
            if Path(path).parent.name == _write.RESTORE_DIR:
                original(path, payload + b"corrupt")
            else:
                original(path, payload)

        with mock.patch.object(_write, "_write_new_file", side_effect=corrupt):
            result = self.prepare()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["reason"], "restore_verify_failed")
        self.assert_evidence(
            result,
            "restore",
            _write.R1_NAME,
            sha256(R1_BYTES),
            sha256(R1_BYTES + b"corrupt"),
        )
        self.assertTrue((self.root / _write.RESTORE_DIR / _write.R1_NAME).exists())
        self.assert_no_target()

    def test_prepare_does_not_replace_existing_backup_or_baseline(self):
        self.ready()
        baseline = self.state(_write.BASELINE_NAME).read_bytes()
        result = self.prepare()
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["reason"], "backup_not_empty")
        self.assertEqual(self.state(_write.BASELINE_NAME).read_bytes(), baseline)
        self.assertEqual(
            sorted(os.listdir(self.root / _write.BACKUP_DIR)),
            sorted(_write.TARGET_BEFORE),
        )
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.init()
        self.freeze()
        self.approve()
        (self.root / _write.BACKUP_DIR / "foreign.bin").write_bytes(b"x")
        result = self.prepare()
        self.assertEqual(result["reason"], "backup_not_empty")
        self.assertTrue((self.root / _write.BACKUP_DIR / "foreign.bin").exists())


class CommitTests(WriteCase):
    def test_success_reconciles_every_control_and_refuses_replay(self):
        self.init()
        frozen = self.freeze()
        self.approve()
        self.lease()
        self.prepare()
        result = self.commit()
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["target_sha256"], frozen["plan"]["after"]["sha256"])
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)
        for name, expected in (
            (_write.R1_NAME, R1_BYTES),
            (_write.NOTE_NAME, NOTE_BYTES),
            (_write.ATTACHMENT_NAME, ATTACHMENT_BYTES),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.target(name).read_bytes(), expected)
                self.assertEqual(
                    (self.root / _write.BACKUP_DIR / name).read_bytes(),
                    expected,
                )
                self.assertEqual(
                    (self.root / _write.RESTORE_DIR / name).read_bytes(),
                    expected,
                )

        replay = self.commit()
        self.assertEqual(replay["status"], "refused")
        self.assertEqual(replay["reason"], "already_claimed")
        self.assertEqual(replay["reconcile_status"], "success")
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)

        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "success")
        self.assertEqual(
            reconciled["target"]["sha256"],
            frozen["plan"]["after"]["sha256"],
        )
        self.assertTrue(reconciled["checks"])

    def test_commit_requires_approval_before_any_target_write(self):
        self.init()
        self.freeze()
        self.lease()
        result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "approval_missing")
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.init()
        self.freeze()
        _write.deny_plan(
            str(self.root),
            actor="synthetic-reviewer",
            reason="synthetic rejection",
            expected_plan_sha256=self.frozen["plan_sha256"],
            now=at(1),
        )
        result = self.commit()
        self.assertEqual(result["reason"], "approval_denied")
        self.assert_no_target()

    def test_commit_refuses_withdrawn_expired_and_changed_plan(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        self.prepare()
        _write.withdraw_approval(str(self.root), actor="synthetic-reviewer", now=at(5))
        result = self.commit(now=at(6))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "approval_withdrawn")
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.init()
        self.freeze()
        self.approve(expires_at=at(10))
        self.lease()
        self.prepare()
        result = self.commit(now=at(20))
        self.assertEqual(result["reason"], "approval_expired")
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.init()
        frozen = self.freeze()
        self.approve()
        self.lease()
        self.prepare()
        self.tamper_plan(frozen)
        result = self.commit()
        self.assertEqual(result["reason"], "plan_changed")
        self.assert_no_target()

    def test_commit_refuses_same_version_drift_after_backup(self):
        self.ready()
        self.target(_write.R1_NAME).write_bytes(R1_BYTES + b"drift")
        result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "r1_drift")
        self.assert_evidence(
            result,
            "target",
            _write.R1_NAME,
            sha256(R1_BYTES),
            sha256(R1_BYTES + b"drift"),
        )
        self.assert_no_target()
        self.assertEqual(self.target(_write.R1_NAME).read_bytes(), R1_BYTES + b"drift")

        self.tearDown()
        self.setUp()
        self.ready()
        self.target(_write.NOTE_NAME).write_bytes(b"changed note")
        result = self.commit()
        self.assertEqual(result["reason"], "protection_drift")
        self.assert_evidence(
            result,
            "target",
            _write.NOTE_NAME,
            sha256(NOTE_BYTES),
            sha256(b"changed note"),
        )
        self.assert_no_target()

    def test_commit_rechecks_approval_clock_after_durable_intent(self):
        self.init()
        self.freeze()
        self.approve(expires_at=at(10))
        self.lease()
        self.prepare(now=at(0))
        clock = ManualClock(at(0))
        original = _write._write_new_file

        def advance(path, payload):
            original(path, payload)
            if os.path.basename(path) == _write.INTENT_NAME:
                clock.value = at(20)

        with mock.patch.object(_write, "_write_new_file", side_effect=advance):
            result = self.commit(now=clock)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "approval_expired")
        self.assert_no_target()
        self.assertTrue(self.state(_write.INTENT_NAME).exists())
        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "not_written")
        self.assertEqual(reconciled["reason"], "target_missing")

    def test_commit_rechecks_lease_clock_after_durable_intent(self):
        self.init()
        self.freeze()
        self.approve(expires_at=at(600))
        self.lease(ttl_seconds=10)
        self.prepare(now=at(0))
        clock = ManualClock(at(0))
        original = _write._write_new_file

        def advance(path, payload):
            original(path, payload)
            if os.path.basename(path) == _write.INTENT_NAME:
                clock.value = at(20)

        with mock.patch.object(_write, "_write_new_file", side_effect=advance):
            result = self.commit(now=clock)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "lease_expired")
        self.assert_no_target()
        self.assertTrue(self.state(_write.INTENT_NAME).exists())
        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "not_written")
        self.assertEqual(reconciled["reason"], "target_missing")

    def test_commit_rechecks_approval_clock_after_final_verification(self):
        self.init()
        self.freeze()
        self.approve(expires_at=at(10))
        self.lease()
        self.prepare(now=at(0))
        clock = ManualClock(at(0))
        calls = 0
        original = _write._verify_target_against_plan

        def advance(root, plan):
            nonlocal calls
            original(root, plan)
            calls += 1
            if calls == 2:
                clock.value = at(20)

        with mock.patch.object(_write, "_verify_target_against_plan", side_effect=advance):
            result = self.commit(now=clock)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "approval_expired")
        self.assert_no_target()
        self.assertTrue(self.state(_write.INTENT_NAME).exists())

    def test_commit_samples_clock_after_authority_recheck(self):
        self.init()
        self.freeze()
        self.approve(expires_at=at(10))
        self.lease()
        self.prepare(now=at(0))
        clock = ManualClock(at(0))
        calls = 0
        original = _write._load_approval

        def read_then_advance(root):
            nonlocal calls
            value = original(root)
            calls += 1
            if calls == 2:
                clock.value = at(20)
            return value

        with mock.patch.object(_write, "_load_approval", side_effect=read_then_advance):
            result = self.commit(now=clock)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "approval_expired")
        self.assert_no_target()
        self.assertTrue(self.state(_write.INTENT_NAME).exists())

    def test_commit_requires_lease_holder_generation_and_expiry(self):
        self.init()
        self.freeze()
        self.approve()
        result = self.commit()
        self.assertEqual(result["reason"], "lease_missing")

        self.lease(holder="runner-a", generation=1, ttl_seconds=10)
        self.prepare()
        result = self.commit(holder="runner-b")
        self.assertEqual(result["reason"], "lease_holder")

        result = self.commit(holder="runner-a", generation=2)
        self.assertEqual(result["reason"], "lease_generation")

        result = self.commit(holder="runner-a", now=at(20))
        self.assertEqual(result["reason"], "lease_expired")
        self.assert_no_target()

    def test_newer_lease_takes_over_and_blocks_the_old_holder(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease(holder="runner-a", generation=1)
        self.prepare()
        self.lease(
            holder="runner-b",
            generation=2,
            now=at(5),
            takeover=True,
        )
        old = self.commit(holder="runner-a", generation=1, now=at(6))
        self.assertEqual(old["status"], "refused")
        self.assertEqual(old["reason"], "lease_taken_over")
        self.assert_no_target()

        new = self.commit(holder="runner-b", generation=2, now=at(6))
        self.assertEqual(new["status"], "success", new)
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)
        authority = _write.inspect_authority(str(self.root), now=at(7))
        self.assertEqual(authority["lease"]["generation"], 2)
        self.assertEqual(authority["lease"]["holder"], "runner-b")

    def test_commit_requires_verified_backup_and_unmodified_target(self):
        self.init()
        self.freeze()
        self.approve()
        self.lease()
        result = self.commit()
        self.assertEqual(result["reason"], "baseline_missing")

        self.prepare()
        (self.root / _write.BACKUP_DIR / _write.R1_NAME).write_bytes(b"corrupt")
        result = self.commit()
        self.assertEqual(result["reason"], "backup_invalid")
        self.assert_evidence(
            result,
            "backup",
            _write.R1_NAME,
            sha256(R1_BYTES),
            sha256(b"corrupt"),
        )
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.ready()
        os.unlink(self.root / _write.BACKUP_DIR / _write.R1_NAME)
        result = self.commit()
        self.assertEqual(result["reason"], "backup_invalid")
        self.assert_evidence(result, "backup", _write.R1_NAME, sha256(R1_BYTES), None)
        self.assert_no_target()

        self.tearDown()
        self.setUp()
        self.ready()
        self.target(_write.R2_NAME).write_bytes(b"foreign")
        result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "target_boundary")
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), b"foreign")

    def test_short_write_keeps_partial_target_and_leaves_reconciliation(self):
        self.ready()
        original = _write._open_new_file

        class ShortStream:
            def __init__(self, path):
                self._stream = original(path)

            def write(self, payload):
                half = len(payload) // 2
                self._stream.write(payload[:half])
                return half

            def flush(self):
                self._stream.flush()

            def fileno(self):
                return self._stream.fileno()

            def close(self):
                self._stream.close()

        def factory(path):
            if Path(path).name == _write.R2_NAME and Path(path).parent.name == _write.TARGET_DIR:
                return ShortStream(path)
            return original(path)

        with mock.patch.object(_write, "_open_new_file", side_effect=factory):
            result = self.commit()
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "target_short_write")
        self.assertTrue(self.target(_write.R2_NAME).exists())
        self.assertLess(self.target(_write.R2_NAME).stat().st_size, len(R2_BYTES))
        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "to_verify")
        self.assertEqual(reconciled["reason"], "target_mismatch")

        replay = self.commit()
        self.assertEqual(replay["reason"], "already_claimed")

    def test_close_failure_is_uncertain_until_readback_reconciles(self):
        self.ready()
        original = _write._open_new_file

        class CloseFailureStream:
            def __init__(self, path):
                self._stream = original(path)
                self._failed = False

            def write(self, payload):
                return self._stream.write(payload)

            def flush(self):
                self._stream.flush()

            def fileno(self):
                return self._stream.fileno()

            def close(self):
                if not self._failed:
                    self._failed = True
                    self._stream.close()
                    raise OSError("simulated close failure")
                self._stream.close()

        def factory(path):
            if Path(path).name == _write.R2_NAME and Path(path).parent.name == _write.TARGET_DIR:
                return CloseFailureStream(path)
            return original(path)

        with mock.patch.object(_write, "_open_new_file", side_effect=factory):
            result = self.commit()
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "target_close_failure")
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)

        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "success")
        replay = self.commit()
        self.assertEqual(replay["reason"], "already_claimed")

    def test_readback_mismatch_is_not_reported_as_success(self):
        self.ready()
        original = _write._create_target_file

        def wrong(path, payload):
            original(path, payload[:-1] + b"X")

        with mock.patch.object(_write, "_create_target_file", side_effect=wrong):
            result = self.commit()
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "readback_mismatch")
        self.assertNotEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)
        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "to_verify")

    def test_two_instances_claim_at_most_one_target(self):
        self.ready()
        barrier = threading.Barrier(2)

        def run():
            barrier.wait()
            return self.commit()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(run) for _ in range(2)]
            outcomes = [future.result() for future in results]

        successes = [outcome for outcome in outcomes if outcome["status"] == "success"]
        refused = [outcome for outcome in outcomes if outcome["status"] == "refused"]
        self.assertEqual(len(successes), 1, outcomes)
        self.assertEqual(len(refused), 1, outcomes)
        self.assertIn(refused[0]["reason"], {"already_claimed", "state_busy"})
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)
        self.assertEqual(_write.reconcile(str(self.root))["status"], "success")

    def test_reconcile_does_not_claim_while_writer_holds_the_lock(self):
        self.ready()
        written = threading.Event()
        release = threading.Event()
        original = _write._open_new_file

        class PausedStream:
            def __init__(self, path):
                self._stream = original(path)

            def write(self, payload):
                count = self._stream.write(payload)
                written.set()
                if not release.wait(10):
                    raise OSError("test did not release the writer")
                return count

            def flush(self):
                self._stream.flush()

            def fileno(self):
                return self._stream.fileno()

            def close(self):
                self._stream.close()

        def factory(path):
            if Path(path).name == _write.R2_NAME and Path(path).parent.name == _write.TARGET_DIR:
                return PausedStream(path)
            return original(path)

        with mock.patch.object(_write, "_open_new_file", side_effect=factory):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.commit)
                self.assertTrue(written.wait(10))
                try:
                    during = _write.reconcile(str(self.root))
                finally:
                    release.set()
                outcome = future.result(timeout=10)

        self.assertEqual(during["status"], "to_verify")
        self.assertEqual(during["reason"], "state_busy")
        self.assertEqual(outcome["status"], "success", outcome)
        self.assertEqual(_write.reconcile(str(self.root))["status"], "success")

    def test_process_interruption_after_target_write_reconciles(self):
        self.ready()
        code = child_code(
            "import os\n"
            "from rla import _write\n"
            "_write._verify_target_after = "
            "lambda *args, **kwargs: os._exit(17)\n"
            "import datetime\n"
            "now = datetime.datetime.fromisoformat(sys.argv[2])\n"
            "_write.commit(sys.argv[1], holder='runner-a', "
            "generation=1, now=now)\n"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                code,
                str(self.root),
                at(0).isoformat(),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)
        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "success")
        self.assertTrue(reconciled["checks"])

        replay = self.commit()
        self.assertEqual(replay["reason"], "already_claimed")

    def test_process_interruption_during_target_write_is_to_verify(self):
        self.ready()
        code = child_code(
            "import os\n"
            "from rla import _write\n"
            "def broken(path, payload):\n"
            "    stream = open(path, 'xb', buffering=0)\n"
            "    stream.write(payload[:max(1, len(payload) // 2)])\n"
            "    stream.flush()\n"
            "    os.fsync(stream.fileno())\n"
            "    os._exit(18)\n"
            "_write._create_target_file = broken\n"
            "import datetime\n"
            "now = datetime.datetime.fromisoformat(sys.argv[2])\n"
            "_write.commit(sys.argv[1], holder='runner-a', "
            "generation=1, now=now)\n"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                code,
                str(self.root),
                at(0).isoformat(),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, 18, result.stderr)
        self.assertTrue(self.target(_write.R2_NAME).exists())
        self.assertLess(self.target(_write.R2_NAME).stat().st_size, len(R2_BYTES))
        reconciled = _write.reconcile(str(self.root))
        self.assertEqual(reconciled["status"], "to_verify")
        self.assertEqual(reconciled["reason"], "target_mismatch")

        replay = self.commit()
        self.assertEqual(replay["reason"], "already_claimed")
        self.assertLess(self.target(_write.R2_NAME).stat().st_size, len(R2_BYTES))


class ReconcileTests(WriteCase):
    def test_reconcile_without_plan_or_write(self):
        self.init()
        self.assertFalse(self.state(_write.LOCK_NAME).exists())
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "not_started")
        self.assertEqual(result["reason"], "plan_missing")
        self.assertFalse(self.state(_write.LOCK_NAME).exists())

        self.freeze()
        self.approve()
        self.lease()
        self.prepare()
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "not_written")
        self.assertEqual(result["reason"], "not_started")
        self.assert_no_target()

    def test_reconcile_without_lock_is_to_verify_and_does_not_create_it(self):
        self.init()
        self.freeze()
        self.state(_write.LOCK_NAME).unlink()
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "state_boundary")
        self.assertFalse(self.state(_write.LOCK_NAME).exists())

        self.state(_write.LOCK_NAME).write_bytes(b"")
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "state_boundary")
        self.assertEqual(self.state(_write.LOCK_NAME).read_bytes(), b"")

    def test_reconcile_refuses_to_claim_an_existing_r2_without_intent(self):
        self.init()
        self.freeze()
        self.target(_write.R2_NAME).write_bytes(R2_BYTES)
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "target_without_intent")
        self.assertEqual(self.target(_write.R2_NAME).read_bytes(), R2_BYTES)

    def test_reconcile_invalid_intent_is_to_verify(self):
        self.ready()
        self.state(_write.INTENT_NAME).write_bytes(b"{not json")
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "intent_invalid")
        self.assert_no_target()

    def test_reconcile_detects_target_and_control_tampering(self):
        self.ready()
        self.assertEqual(self.commit()["status"], "success")

        self.target(_write.R2_NAME).write_bytes(b"tampered")
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "target_mismatch")

        self.tearDown()
        self.setUp()
        self.ready()
        self.assertEqual(self.commit()["status"], "success")
        self.target(_write.NOTE_NAME).write_bytes(b"tampered note")
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "control_mismatch")

    def test_reconcile_detects_backup_and_restore_tampering(self):
        self.ready()
        self.assertEqual(self.commit()["status"], "success")
        (self.root / _write.RESTORE_DIR / _write.R1_NAME).write_bytes(b"tampered restore")
        result = _write.reconcile(str(self.root))
        self.assertEqual(result["status"], "to_verify")
        self.assertEqual(result["reason"], "backup_invalid")
        self.assert_evidence(
            result,
            "restore",
            _write.R1_NAME,
            sha256(R1_BYTES),
            sha256(b"tampered restore"),
        )


class BoundaryTests(WriteCase):
    def test_commit_rejects_hardlinked_prestate(self):
        self.ready()
        with tempfile.TemporaryDirectory(prefix="rla-link-") as other:
            source = Path(other) / "source.bin"
            source.write_bytes(R1_BYTES)
            os.unlink(self.target(_write.R1_NAME))
            os.link(source, self.target(_write.R1_NAME))
            result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "target_boundary")
        self.assert_no_target()

    def test_commit_rejects_symlinked_prestate_if_supported(self):
        self.ready()
        with tempfile.TemporaryDirectory(prefix="rla-link-") as other:
            source = Path(other) / "source.bin"
            source.write_bytes(R1_BYTES)
            os.unlink(self.target(_write.R1_NAME))
            try:
                os.symlink(source, self.target(_write.R1_NAME))
            except OSError as exc:
                self.skipTest(f"symbolic links unavailable: {exc}")
            result = self.commit()
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["reason"], "target_boundary")
        self.assert_no_target()

    def test_root_rejects_junctioned_fixed_directory_if_supported(self):
        self.init()
        shutil.rmtree(self.root / _write.TARGET_DIR)
        with tempfile.TemporaryDirectory(prefix="rla-junction-") as other:
            completed = subprocess.run(
                [
                    "cmd",
                    "/c",
                    "mklink",
                    "/J",
                    str(self.root / _write.TARGET_DIR),
                    other,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if completed.returncode != 0:
                self.skipTest("junctions unavailable")
            with self.assertRaises(_write.RehearsalError) as raised:
                _write.inspect_authority(str(self.root))
            self.assertEqual(raised.exception.code, "root_boundary")

    def test_public_entries_reject_relative_unc_and_drive_relative_roots(self):
        for root in ("relative", r"\\server\share", r"C:relative"):
            with self.subTest(root=root):
                with self.assertRaises(_write.RehearsalError) as raised:
                    _write.inspect_authority(root)
                self.assertEqual(raised.exception.code, "invalid_root")


if __name__ == "__main__":
    unittest.main()
