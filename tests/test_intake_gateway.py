"""Contract tests for the P2 synthetic intake write gateway.

Every workspace, record, attachment and restore root in this module is a new
temporary local directory. The tests exercise the real gateway, the real P0
single-attachment entry and the real checkpoint/restore orchestration against
synthetic bytes only. No test reads a Zotero library, a Vault, a network
service or any user file.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import _support  # noqa: F401  (keeps the shared test path contract explicit)

from rla import _attachment_import as attachment_import
from rla import _intake_gateway as gateway_module
from rla import _intake_recovery as recovery

CATEGORIES = ["Physics"]
CATALOG_SOURCE = {"kind": "synthetic-catalog", "items": []}


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value) -> bytes:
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


def _write_new(path: Path, payload: bytes) -> None:
    with open(path, "xb") as stream:
        stream.write(payload)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


class IntakeGatewayTest(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.current = dt.datetime(
            2026, 11, 24, 12, 0, 0, tzinfo=dt.timezone.utc
        )
        self.hooks: dict[str, object] = {}
        self.root = self.base / "intake"
        initialized = gateway_module.init_workspace(
            self.root, CATEGORIES, CATALOG_SOURCE
        )
        self.workspace_id = initialized["workspace_id"]
        self.gateway = self.open_gateway(self.root)

    # -- synthetic fixtures ------------------------------------------------

    def open_gateway(self, root: Path) -> gateway_module.IntakeGateway:
        def clock() -> dt.datetime:
            return self.current

        def hook(moment: str) -> None:
            action = self.hooks.get(moment)
            if action is not None:
                action()

        return gateway_module.IntakeGateway(
            root, clock=clock, fault_hook=hook
        )

    def candidate(self, name: str, **overrides) -> dict:
        value = {
            "candidate_id": _digest(name.encode("utf-8")),
            "status": "ready",
            "fields": {"title": "Synthetic " + name},
            "doi_key": None,
            "version": {"kind": "unknown", "edition": None},
            "original_pdf_sha256": None,
            "sources": [],
            "category_candidates": [
                {"name": "Physics", "matched_labels": []}
            ],
            "duplicate_candidates": [],
            "review_reasons": [],
            "blocking_reasons": [],
            "field_differences": [],
        }
        value.update(overrides)
        return value

    def plan_create(self, name: str, **overrides):
        candidate = self.candidate(name, **overrides)
        self.gateway.store_candidate(candidate)
        planned = self.gateway.plan(
            "create", candidate_id=candidate["candidate_id"]
        )
        return candidate, planned

    def approve(self, planned) -> dict:
        return self.gateway.approve(
            planned["plan_id"], planned["plan_sha256"]
        )

    def create(self, name: str, *, request_key=None, **overrides):
        candidate, planned = self.plan_create(name, **overrides)
        self.approve(planned)
        result = self.gateway.apply(
            planned["plan_id"], request_key or "create-" + name
        )
        return candidate, planned, result

    def inbox_file(self, name: str, payload: bytes) -> Path:
        path = self.root / gateway_module.INBOX_DIR / name
        _write_new(path, payload)
        return path

    def plan_link(self, record_id: str, path: Path, role: str):
        return self.gateway.plan(
            "link-attachment",
            target=record_id,
            file=str(path),
            role=role,
        )

    def link(self, record_id: str, path: Path, role: str, request_key: str):
        planned = self.plan_link(record_id, path, role)
        self.approve(planned)
        return planned, self.gateway.apply(
            planned["plan_id"], request_key
        )

    # -- synthetic database inspection ------------------------------------

    def query(self, statement: str, params=()):
        conn = sqlite3.connect(
            str(self.root / gateway_module.STATE_DIR
                / gateway_module.DB_NAME),
            timeout=10.0,
            isolation_level=None,
        )
        try:
            conn.row_factory = sqlite3.Row
            return conn.execute(statement, params).fetchall()
        finally:
            conn.close()

    def execute(self, statements) -> None:
        conn = sqlite3.connect(
            str(self.root / gateway_module.STATE_DIR
                / gateway_module.DB_NAME),
            timeout=10.0,
            isolation_level=None,
        )
        try:
            for statement, params in statements:
                conn.execute(statement, params)
            conn.commit()
        finally:
            conn.close()

    def intent_state(self, plan_id: str):
        rows = self.query(
            "SELECT state, lease_generation FROM intents WHERE plan_id = ?",
            (plan_id,),
        )
        if not rows:
            return None
        return (rows[0]["state"], rows[0]["lease_generation"])

    def plan_status(self, plan_id: str) -> str:
        rows = self.query(
            "SELECT status FROM plans WHERE plan_id = ?", (plan_id,)
        )
        self.assertTrue(rows)
        return rows[0]["status"]

    def latest_lease(self):
        rows = self.query(
            "SELECT generation, released_at FROM leases "
            "ORDER BY generation DESC LIMIT 1"
        )
        return rows[0] if rows else None

    def seed_claimed(
        self, planned, *, request_key: str, live: bool
    ) -> None:
        """Create the crash window after claim, before any effect."""

        rows = self.query("SELECT COALESCE(MAX(generation), 0) AS g FROM leases")
        generation = int(rows[0]["g"]) + 1
        now = _iso(self.current)
        seconds = (
            gateway_module.LEASE_SECONDS if live else -1
        )
        expires = _iso(self.current + dt.timedelta(seconds=seconds))
        self.execute(
            [
                (
                    "UPDATE plans SET status = 'applying' "
                    "WHERE plan_id = ?",
                    (planned["plan_id"],),
                ),
                (
                    "INSERT INTO intents(plan_id, request_key, plan_sha256, "
                    "state, lease_generation, created_at, updated_at, "
                    "result_json) VALUES(?, ?, ?, 'claimed', ?, ?, ?, NULL)",
                    (
                        planned["plan_id"],
                        request_key,
                        planned["plan_sha256"],
                        generation,
                        now,
                        now,
                    ),
                ),
                (
                    "INSERT INTO leases(generation, holder, plan_id, "
                    "acquired_at, expires_at, released_at) "
                    "VALUES(?, 'seeded-holder', ?, ?, ?, NULL)",
                    (generation, planned["plan_id"], now, expires),
                ),
            ]
        )

    def rewind_intent(self, planned) -> None:
        self.execute(
            [
                (
                    "UPDATE plans SET status = 'applying' "
                    "WHERE plan_id = ?",
                    (planned["plan_id"],),
                ),
                (
                    "UPDATE intents SET state = 'claimed', result_json = NULL "
                    "WHERE plan_id = ?",
                    (planned["plan_id"],),
                ),
            ]
        )

    # -- workspace and marker gates ---------------------------------------

    def test_workspace_layout_is_exclusive_and_marked(self) -> None:
        for name in ("Inbox", "library", "backups", "state"):
            self.assertTrue((self.root / name).is_dir(), name)
        for name in ("records", "packages"):
            self.assertTrue((self.root / "library" / name).is_dir(), name)
        marker = json.loads(
            (self.root / gateway_module.MARKER_NAME).read_text("utf-8")
        )
        self.assertEqual(marker["kind"], gateway_module.MARKER_KIND)
        self.assertEqual(marker["workspace_id"], self.workspace_id)
        self.assertEqual(self.gateway.categories(), CATEGORIES)

        with self.assertRaises(gateway_module.GatewayError) as caught:
            gateway_module.init_workspace(
                self.root, CATEGORIES, CATALOG_SOURCE
            )
        self.assertEqual(caught.exception.code, "workspace_exists")

        occupied = self.base / "occupied"
        occupied.mkdir()
        _write_new(occupied / "note.txt", b"keep")
        with self.assertRaises(gateway_module.GatewayError) as caught:
            gateway_module.init_workspace(
                occupied, CATEGORIES, CATALOG_SOURCE
            )
        self.assertEqual(caught.exception.code, "workspace_exists")
        self.assertEqual((occupied / "note.txt").read_bytes(), b"keep")

        file_root = self.base / "not-a-directory"
        _write_new(file_root, b"plain")
        with self.assertRaises(gateway_module.GatewayError) as caught:
            gateway_module.init_workspace(
                file_root, CATEGORIES, CATALOG_SOURCE
            )
        self.assertEqual(caught.exception.code, "invalid_root")

    def test_marker_reserves_the_root_from_ordinary_p0_apply(self) -> None:
        _, _, created = self.create("reserved")
        record_id = created["record_id"]
        source = self.inbox_file("reserved.pdf", b"%PDF-1.7 reserved\n")
        planned = self.plan_link(record_id, source, "pdf")
        member = planned["plan"]["attachment"]
        envelope = planned["plan"]["attachment_plan"]
        packages_root = self.root / "library" / "packages"

        client = gateway_module._SyntheticClient(
            self.workspace_id,
            record_id,
            planned["revision_after"],
            member["attachment_id"],
            str(source),
        )
        with self.assertRaises(attachment_import.ImportFailure) as caught:
            attachment_import.apply(
                client,
                self.workspace_id,
                record_id,
                member["attachment_id"],
                str(source),
                str(packages_root),
                member["package"],
                "pdf",
                envelope["plan_sha256"],
            )
        self.assertEqual(caught.exception.code, "reserved_root")
        self.assertEqual(list(packages_root.iterdir()), [])
        self.assertEqual(self.plan_status(planned["plan_id"]), "planned")

        marked = self.base / "marked-parent"
        marked.mkdir()
        _write_new(
            marked / gateway_module.MARKER_NAME,
            _canonical({"kind": gateway_module.MARKER_KIND}),
        )
        marked_output = marked / "out"
        marked_output.mkdir()
        marked_source = self.base / "ancestor.pdf"
        _write_new(marked_source, b"%PDF-1.7 ancestor\n")
        marked_client = gateway_module._SyntheticClient(
            "synthetic-server",
            "a" * 32,
            1,
            "b" * 32,
            str(marked_source),
        )
        frozen = attachment_import.freeze(
            marked_client,
            "synthetic-server",
            "a" * 32,
            "b" * 32,
            str(marked_source),
            str(marked_output),
            "pkg-ancestor",
            "pdf",
        )
        with self.assertRaises(attachment_import.ImportFailure) as caught:
            attachment_import.apply(
                marked_client,
                "synthetic-server",
                "a" * 32,
                "b" * 32,
                str(marked_source),
                str(marked_output),
                "pkg-ancestor",
                "pdf",
                frozen["plan_sha256"],
            )
        self.assertEqual(caught.exception.code, "reserved_root")
        self.assertFalse((marked_output / "pkg-ancestor").exists())

        ordinary = self.base / "ordinary-out"
        ordinary.mkdir()
        ordinary_source = self.base / "ordinary.pdf"
        ordinary_payload = b"%PDF-1.7 ordinary\n"
        _write_new(ordinary_source, ordinary_payload)
        ordinary_client = gateway_module._SyntheticClient(
            "synthetic-server",
            "c" * 32,
            1,
            "d" * 32,
            str(ordinary_source),
        )
        ordinary_plan = attachment_import.freeze(
            ordinary_client,
            "synthetic-server",
            "c" * 32,
            "d" * 32,
            str(ordinary_source),
            str(ordinary),
            "pkg-normal",
            "pdf",
        )
        attachment_import.apply(
            ordinary_client,
            "synthetic-server",
            "c" * 32,
            "d" * 32,
            str(ordinary_source),
            str(ordinary),
            "pkg-normal",
            "pdf",
            ordinary_plan["plan_sha256"],
        )
        self.assertEqual(
            attachment_import.verify(str(ordinary), "pkg-normal")["status"],
            "complete",
        )
        self.assertEqual(ordinary_source.read_bytes(), ordinary_payload)

    # -- candidate gate and planning --------------------------------------

    def test_candidate_gate_blocks_known_reasons_but_not_review(self) -> None:
        blocked = self.candidate(
            "blocked", blocking_reasons=["doi_mismatch"]
        )
        self.gateway.store_candidate(blocked)
        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.plan(
                "create", candidate_id=blocked["candidate_id"]
            )
        self.assertEqual(caught.exception.code, "candidate_blocked")
        self.assertEqual(
            caught.exception.evidence["blocking_reasons"], ["doi_mismatch"]
        )

        review = self.candidate(
            "review",
            status="needs_review",
            review_reasons=["ambiguous metadata"],
        )
        self.gateway.store_candidate(review)
        planned = self.gateway.plan(
            "create", candidate_id=review["candidate_id"]
        )
        self.assertIs(planned["changed"], True)

        missing = self.candidate("missing", status="missing")
        self.gateway.store_candidate(missing)
        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.plan(
                "create", candidate_id=missing["candidate_id"]
            )
        self.assertEqual(caught.exception.code, "source_missing")

        stored = self.gateway.store_candidate(copy.deepcopy(review))
        self.assertIs(stored["created"], False)
        changed = copy.deepcopy(review)
        changed["fields"]["title"] = "Different title"
        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.store_candidate(changed)
        self.assertEqual(caught.exception.code, "candidate_conflict")

    def test_update_merges_known_values_and_rejects_conflicts(self) -> None:
        _, _, created = self.create(
            "merge",
            fields={
                "title": "Original",
                "URL": "https://example.test/one",
            },
            doi_key="10.1000/one",
            version={"kind": "published", "edition": "1"},
            original_pdf_sha256="c" * 64,
        )
        record_id = created["record_id"]

        update = self.candidate(
            "merge-update", fields={"title": "Revised"}
        )
        self.gateway.store_candidate(update)
        planned = self.gateway.plan(
            "update",
            candidate_id=update["candidate_id"],
            target=record_id,
        )
        after = planned["plan"]["after"]
        self.assertEqual(after["fields"]["title"], "Revised")
        self.assertEqual(
            after["fields"]["URL"], "https://example.test/one"
        )
        self.assertEqual(after["doi_key"], "10.1000/one")
        self.assertEqual(after["version"], {"kind": "published", "edition": "1"})
        self.assertEqual(after["original_pdf_sha256"], "c" * 64)
        self.approve(planned)
        result = self.gateway.apply(planned["plan_id"], "merge-update-key")
        self.assertEqual(result["revision_after"], 2)

        active = self.gateway.records()[0]
        self.assertEqual(active["revision"], 2)
        self.assertEqual(active["fields"]["title"], "Revised")
        self.assertEqual(
            active["fields"]["URL"], "https://example.test/one"
        )
        self.assertEqual(active["doi_key"], "10.1000/one")
        self.assertEqual(active["original_pdf_sha256"], "c" * 64)

        conflicts = (
            ("doi", {"doi_key": "10.1000/two"}, "doi_conflict"),
            (
                "version",
                {"version": {"kind": "preprint", "edition": None}},
                "version_conflict",
            ),
            (
                "edition",
                {"version": {"kind": "published", "edition": "2"}},
                "version_conflict",
            ),
            (
                "pdf",
                {"original_pdf_sha256": "d" * 64},
                "pdf_conflict",
            ),
        )
        for name, overrides, code in conflicts:
            candidate = self.candidate("merge-" + name, **overrides)
            self.gateway.store_candidate(candidate)
            with self.assertRaises(gateway_module.GatewayError) as caught:
                self.gateway.plan(
                    "update",
                    candidate_id=candidate["candidate_id"],
                    target=record_id,
                )
            self.assertEqual(caught.exception.code, code, name)

    def test_link_noop_and_multiple_supplements_by_content(self) -> None:
        _, _, created = self.create("links")
        record_id = created["record_id"]
        paper = self.inbox_file("paper.pdf", b"%PDF-1.7 paper\n")
        planned, first = self.link(record_id, paper, "pdf", "link-pdf")
        self.assertEqual(first["revision_after"], 2)

        noop = self.plan_link(record_id, paper, "pdf")
        self.assertEqual(noop["status"], "unchanged")
        self.assertIs(noop["changed"], False)
        self.assertEqual(noop["plan"]["no_op"], "already_linked")
        self.assertIsNone(noop["plan"]["attachment_plan"])
        self.approve(noop)
        replayed = self.gateway.apply(noop["plan_id"], "link-pdf-again")
        self.assertEqual(replayed["status"], "unchanged")
        self.assertIs(replayed["changed"], False)
        self.assertEqual(self.gateway.records()[0]["revision"], 2)

        supplement_a = self.inbox_file("supp-a.csv", b"a,1\n")
        supplement_b = self.inbox_file("supp-b.csv", b"b,2\n")
        _, result_a = self.link(
            record_id, supplement_a, "si", "link-si-a"
        )
        _, result_b = self.link(
            record_id, supplement_b, "si", "link-si-b"
        )
        self.assertEqual(result_a["revision_after"], 3)
        self.assertEqual(result_b["revision_after"], 4)

        record = self.gateway.records()[0]
        supplements = sorted(
            (
                member
                for member in record["attachments"]
                if member["role"] == "si"
            ),
            key=lambda member: member["source_name"],
        )
        self.assertEqual(
            [member["source_name"] for member in supplements],
            ["supp-a.csv", "supp-b.csv"],
        )
        self.assertEqual(
            len({member["attachment_id"] for member in supplements}), 2
        )
        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.attachment_source(record_id, "si")
        self.assertEqual(caught.exception.code, "attachment_ambiguous")
        for member, source in zip(
            supplements, (supplement_a, supplement_b)
        ):
            path = self.gateway.attachment_source(
                record_id, member["attachment_id"]
            )
            self.assertEqual(Path(path).read_bytes(), source.read_bytes())

    # -- idempotency -------------------------------------------------------

    def test_apply_is_idempotent_and_binds_request_keys(self) -> None:
        _, planned, result = self.create(
            "idempotent", request_key="request-a"
        )
        self.assertEqual(result["status"], "applied")
        self.assertIs(result["replayed"], False)

        replay = self.gateway.apply(planned["plan_id"], "request-a")
        self.assertEqual(replay["status"], "applied")
        self.assertIs(replay["replayed"], True)

        rebound = self.gateway.apply(planned["plan_id"], "request-b")
        self.assertIs(rebound["replayed"], True)

        _, other = self.plan_create("idempotent-other")
        self.approve(other)
        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.apply(other["plan_id"], "request-b")
        self.assertEqual(caught.exception.code, "idempotency_conflict")
        applied = self.gateway.apply(other["plan_id"], "request-c")
        self.assertEqual(applied["status"], "applied")
        self.assertIs(applied["replayed"], False)

        repeated = self.gateway.apply(other["plan_id"], "request-c")
        self.assertIs(repeated["replayed"], True)

    # -- lease fencing and reconcile --------------------------------------

    def test_apply_fences_on_lease_expiry_and_reuses_the_request_key(
        self,
    ) -> None:
        candidate, planned = self.plan_create("fenced")
        self.approve(planned)

        def expire() -> None:
            self.current += dt.timedelta(
                seconds=gateway_module.LEASE_SECONDS + 1
            )
            self.hooks.pop("after_backup", None)

        self.hooks["after_backup"] = expire
        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.apply(planned["plan_id"], "fenced-key")
        self.assertEqual(caught.exception.code, "lease_lost")

        record_id = candidate["candidate_id"][:32]
        record_path = (
            self.root / "library" / "records" / record_id / "r1.json"
        )
        self.assertFalse(record_path.exists())
        self.assertEqual(self.gateway.status()["counts"]["records"], 0)
        self.assertEqual(
            self.intent_state(planned["plan_id"])[0], "aborted"
        )
        self.assertEqual(self.plan_status(planned["plan_id"]), "planned")

        report = self.gateway.reconcile(planned["plan_id"])
        self.assertEqual(report["status"], "not_written")
        self.assertIs(report["retry"], True)
        self.assertIs(report["manual"], False)

        result = self.gateway.apply(planned["plan_id"], "fenced-key")
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["revision_after"], 1)
        self.assertEqual(result["record_id"], record_id)
        self.assertEqual(self.gateway.status()["counts"]["records"], 1)

    def test_apply_rejects_external_drift_of_the_planned_baseline(
        self,
    ) -> None:
        _, planned, created = self.create("drift")
        record_id = created["record_id"]
        update = self.candidate(
            "drift-update", fields={"title": "Drift revised"}
        )
        self.gateway.store_candidate(update)
        update_plan = self.gateway.plan(
            "update",
            candidate_id=update["candidate_id"],
            target=record_id,
        )
        self.approve(update_plan)

        path = self.root / "library" / "records" / record_id / "r1.json"
        record = json.loads(path.read_text("utf-8"))
        record["fields"]["title"] = "Externally changed"
        path.write_bytes(_canonical(record))

        with self.assertRaises(gateway_module.GatewayError) as caught:
            self.gateway.apply(update_plan["plan_id"], "drift-key")
        self.assertIn(
            caught.exception.code, ("record_drift", "target_changed")
        )
        self.assertFalse(path.with_name("r2.json").exists())
        self.assertIsNone(self.intent_state(update_plan["plan_id"]))
        self.assertEqual(self.plan_status(update_plan["plan_id"]), "planned")

    def test_reconcile_reports_in_progress_under_a_live_lease(self) -> None:
        candidate, planned = self.plan_create("live-lease")
        self.approve(planned)
        self.seed_claimed(planned, request_key="live-key", live=True)

        report = self.gateway.reconcile(planned["plan_id"])
        self.assertEqual(report["status"], "in_progress")
        self.assertEqual(report["detail"], "lease_live")
        self.assertIs(report["retry"], True)
        self.assertEqual(
            self.intent_state(planned["plan_id"])[0], "claimed"
        )
        self.assertEqual(self.plan_status(planned["plan_id"]), "applying")
        lease = self.latest_lease()
        self.assertIsNone(lease["released_at"])
        record_id = candidate["candidate_id"][:32]
        self.assertFalse(
            (self.root / "library" / "records" / record_id).exists()
        )

        self.current += dt.timedelta(
            seconds=gateway_module.LEASE_SECONDS + 1
        )
        report = self.gateway.reconcile(planned["plan_id"])
        self.assertEqual(report["status"], "not_written")
        self.assertIs(report["retry"], True)
        self.assertEqual(
            self.intent_state(planned["plan_id"])[0], "aborted"
        )
        self.assertEqual(self.plan_status(planned["plan_id"]), "planned")
        self.assertIsNotNone(self.latest_lease()["released_at"])

        result = self.gateway.apply(planned["plan_id"], "live-key")
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["record_id"], record_id)
        self.assertEqual(len(self.gateway.records()), 1)

    def test_reconcile_keeps_an_incomplete_package_for_manual_review(
        self,
    ) -> None:
        _, _, created = self.create("partial-package")
        record_id = created["record_id"]
        source = self.inbox_file("partial-si.csv", b"supplement,one\n")
        planned = self.plan_link(record_id, source, "si")
        self.approve(planned)
        member = planned["plan"]["attachment"]
        package_path = (
            self.root / "library" / "packages" / member["package"]
        )
        package_path.mkdir()
        partial_bytes = b"partial package"
        (package_path / "partial.bin").write_bytes(partial_bytes)
        self.seed_claimed(planned, request_key="partial-key", live=False)

        report = self.gateway.reconcile(planned["plan_id"])
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["detail"], "package_incomplete")
        self.assertIs(report["retry"], False)
        self.assertIs(report["manual"], True)
        self.assertEqual(
            self.intent_state(planned["plan_id"])[0], "claimed"
        )
        self.assertEqual(self.plan_status(planned["plan_id"]), "applying")
        self.assertEqual(
            (package_path / "partial.bin").read_bytes(), partial_bytes
        )
        self.assertFalse(
            (
                self.root / "library" / "records" / record_id / "r2.json"
            ).exists()
        )

    def test_reconcile_reports_not_started_for_an_unstarted_link(
        self,
    ) -> None:
        _, _, created = self.create("not-started")
        record_id = created["record_id"]
        source = self.inbox_file("not-started-si.csv", b"not,started\n")
        planned = self.plan_link(record_id, source, "si")
        self.approve(planned)
        member = planned["plan"]["attachment"]

        report = self.gateway.reconcile(planned["plan_id"])
        self.assertEqual(report["status"], "not_started")
        self.assertIs(report["retry"], True)
        self.assertIs(report["manual"], False)
        self.assertIsNone(self.intent_state(planned["plan_id"]))
        self.assertEqual(self.plan_status(planned["plan_id"]), "planned")
        self.assertFalse(
            (
                self.root / "library" / "packages" / member["package"]
            ).exists()
        )
        self.assertFalse(
            (
                self.root / "library" / "records" / record_id / "r2.json"
            ).exists()
        )

    def test_reconcile_retries_an_unwritten_link_with_the_same_request_key(
        self,
    ) -> None:
        _, _, created = self.create("link-retry")
        record_id = created["record_id"]
        source = self.inbox_file("link-retry.pdf", b"%PDF-1.7 link retry\n")
        planned = self.plan_link(record_id, source, "pdf")
        self.approve(planned)
        member = planned["plan"]["attachment"]
        packages = self.root / "library" / "packages"
        records = self.root / "library" / "records" / record_id
        self.assertEqual(list(packages.iterdir()), [])
        self.seed_claimed(planned, request_key="link-retry-key", live=False)

        report = self.gateway.reconcile(planned["plan_id"])
        self.assertEqual(report["status"], "not_written")
        self.assertIs(report["retry"], True)
        self.assertIs(report["manual"], False)
        self.assertEqual(
            self.intent_state(planned["plan_id"])[0], "aborted"
        )
        self.assertEqual(self.plan_status(planned["plan_id"]), "planned")
        self.assertFalse((packages / member["package"]).exists())
        self.assertFalse((records / "r2.json").exists())

        result = self.gateway.apply(planned["plan_id"], "link-retry-key")
        self.assertEqual(result["status"], "applied")
        self.assertIs(result["replayed"], False)
        self.assertEqual(result["revision_after"], 2)
        self.assertEqual(
            [path.name for path in packages.iterdir()],
            [member["package"]],
        )
        self.assertEqual(
            sorted(path.name for path in records.iterdir()),
            ["r1.json", "r2.json"],
        )
        self.assertEqual(
            self.gateway.status()["counts"]["record_versions"], 2
        )
        active = self.gateway.records()[0]
        self.assertEqual(active["revision"], 2)
        self.assertEqual(len(active["attachments"]), 1)

    def test_reconcile_verifies_superseded_history_before_reporting(
        self,
    ) -> None:
        _, _, created = self.create("history")
        record_id = created["record_id"]
        paper = self.inbox_file("history.pdf", b"%PDF-1.7 history\n")
        link_plan, linked = self.link(
            record_id, paper, "pdf", "history-link"
        )
        self.assertEqual(linked["revision_after"], 2)

        update = self.candidate(
            "history-update", fields={"title": "History revised"}
        )
        self.gateway.store_candidate(update)
        update_plan = self.gateway.plan(
            "update",
            candidate_id=update["candidate_id"],
            target=record_id,
        )
        self.approve(update_plan)
        self.assertEqual(
            self.gateway.apply(
                update_plan["plan_id"], "history-update"
            )["revision_after"],
            3,
        )

        self.rewind_intent(link_plan)
        report = self.gateway.reconcile(link_plan["plan_id"])
        self.assertEqual(report["status"], "complete")
        self.assertIs(report["superseded"], True)
        self.assertIs(report["adopted"], True)
        self.assertEqual(
            self.intent_state(link_plan["plan_id"])[0], "complete"
        )
        self.assertEqual(self.plan_status(link_plan["plan_id"]), "applied")

        replay = self.gateway.reconcile(link_plan["plan_id"])
        self.assertEqual(replay["status"], "complete")
        self.assertIs(replay["superseded"], True)
        self.assertIs(replay["replayed"], True)
        self.assertIs(replay["adopted"], False)

        records_dir = self.root / "library" / "records" / record_id
        revision_two = records_dir / "r2.json"
        revision_three = records_dir / "r3.json"
        self.rewind_intent(link_plan)
        drifted = json.loads(revision_two.read_text("utf-8"))
        drifted["fields"]["title"] = "Tampered history"
        revision_two.write_bytes(_canonical(drifted))
        report = self.gateway.reconcile(link_plan["plan_id"])
        self.assertEqual(report["status"], "conflict")
        self.assertEqual(report["detail"], "superseded_chain")
        self.assertEqual(
            self.intent_state(link_plan["plan_id"])[0], "claimed"
        )

        revision_two.write_bytes(_canonical(link_plan["plan"]["after"]))
        revision_three.unlink()
        report = self.gateway.reconcile(link_plan["plan_id"])
        self.assertEqual(report["status"], "conflict")
        self.assertEqual(report["detail"], "superseded_chain")
        self.assertIs(report["manual"], True)

    # -- checkpoint and restore -------------------------------------------

    def test_checkpoint_and_restore_preserve_every_revision(self) -> None:
        _, _, created = self.create(
            "restore",
            fields={"title": "Restore title"},
            doi_key="10.1000/restore",
            version={"kind": "published", "edition": "1"},
        )
        record_id = created["record_id"]
        paper = self.inbox_file("restore.pdf", b"%PDF-1.7 restore\n")
        supplement = self.inbox_file("restore-si.csv", b"restore,si\n")
        self.link(record_id, paper, "pdf", "restore-pdf")
        self.link(record_id, supplement, "si", "restore-si")
        exported = self.gateway.export_snapshot()

        checkpoint = self.base / "checkpoint"
        manifest = recovery.checkpoint(self.root, checkpoint)
        planned = recovery.plan_restore(
            checkpoint,
            manifest["checkpoint_sha256"],
            self.base / "restored",
        )
        self.assertEqual(planned["status"], "planned")
        self.assertIs(planned["paused"], True)

        result = recovery.restore(
            self.base / "restored", planned["plan_sha256"]
        )
        self.assertEqual(result["status"], "complete")
        self.assertIs(result["paused"], True)
        self.assertIs(result["replayed"], False)
        self.assertEqual(
            result["verification"],
            {"snapshot": "match", "packages": 2, "attachments": 2},
        )

        replay = recovery.restore(
            self.base / "restored", planned["plan_sha256"]
        )
        self.assertEqual(replay["status"], "complete")
        self.assertIs(replay["replayed"], True)

        restored_root = self.base / "restored"
        revisions = restored_root / "library" / "records" / record_id
        self.assertTrue((revisions / "r1.json").is_file())
        self.assertTrue((revisions / "r2.json").is_file())
        self.assertTrue((revisions / "r3.json").is_file())
        restored = self.open_gateway(restored_root)
        status = restored.status()
        self.assertIs(status["paused"], True)
        self.assertEqual(status["restore_state"], "complete")
        restored_export = restored.export_snapshot()
        self.assertEqual(
            restored_export["records"], exported["records"]
        )
        self.assertEqual(
            restored_export["active_revisions"], exported["active_revisions"]
        )
        self.assertEqual(
            restored_export["candidates"], exported["candidates"]
        )

        resumed = restored.resume()
        self.assertEqual(resumed["status"], "active")
        self.assertIs(resumed["paused"], False)
        self.assertEqual(resumed["restore_state"], "resumed")
        self.assertIs(restored.status()["paused"], False)

    def test_paused_and_staged_workspaces_refuse_writes(self) -> None:
        staged_root = self.base / "staged"
        gateway_module.init_workspace(
            staged_root, CATEGORIES, CATALOG_SOURCE, paused=True
        )
        staged = self.open_gateway(staged_root)
        with self.assertRaises(gateway_module.GatewayError) as caught:
            staged.apply("missing-plan", "request")
        self.assertEqual(caught.exception.code, "workspace_paused")
        with self.assertRaises(gateway_module.GatewayError) as caught:
            staged.resume()
        self.assertEqual(caught.exception.code, "restore_staged")


if __name__ == "__main__":
    unittest.main()
