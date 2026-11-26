"""Contract tests for portable P2 checkpoints and approved restores.

Every workspace, checkpoint, payload and restore root here is a new temporary
local directory. The intake gateway is replaced by a strict synthetic stand-in
that projects the shared six-field export, verifies P0 packages through the
real ``_attachment_import`` audit/freeze helpers, and performs restore writes
only through ``_attachment_import.apply`` inside the intake authority context.
No test reads a real Vault, Zotero library, network service or user file.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from urllib.parse import quote
from unittest import mock

import _support  # noqa: F401  (keeps the shared test path contract explicit)

from rla import _attachment_import as _import
from rla import _intake_recovery as _recovery

SERVER_ID = "synthetic-source"
MARKER_NAME = "RLA-Intake.json"
MARKER_KIND = "rla-intake-workspace-v1"
WORKBENCH_MARKER = "RLA-Workbench.json"
ATTACHMENT_KIND = "rla-intake-attachment-v1"

REC1 = "a" * 32
REC2 = "b" * 32
REC3 = "c" * 32

FAULTS: dict = {}
COUNTERS: dict = {}


class FakeGatewayError(Exception):
    def __init__(self, code, partial=False):
        super().__init__(code)
        self.code = code
        self.partial = partial


def _canonical(value):
    return _import._canonical(value)


def _compact(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest(payload):
    return hashlib.sha256(payload).hexdigest()


def _derived_attachment_id(record_id, role, sha256):
    return _digest(
        _compact(
            {
                "kind": ATTACHMENT_KIND,
                "record_id": record_id,
                "role": role,
                "sha256": sha256,
            }
        )
    )[:32]


def _derived_package(record_id, role, sha256):
    return f"pkg-{record_id[:12]}-{role}-{sha256[:16]}"


def _write_bytes(path, payload):
    with open(path, "xb") as stream:
        stream.write(payload)


def _replace_bytes(path, payload):
    with open(path, "wb") as stream:
        stream.write(payload)


def _write_json(path, value):
    _write_bytes(path, _canonical(value))


def _replace_json(path, value):
    _replace_bytes(path, _canonical(value))


def _read_json(path):
    with open(path, "rb") as stream:
        return json.loads(stream.read().decode("utf-8"))


def _file_url(path):
    text = str(path).replace("\\", "/")
    return "file:///" + quote(text, safe="/:")


def _tree_signature(root):
    entries = []
    for directory, _, filenames in os.walk(root):
        for name in sorted(filenames):
            path = os.path.join(directory, name)
            data = Path(path).read_bytes()
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            entries.append((relative, len(data), _digest(data)))
    return sorted(entries)


def _relation_of(member):
    return member.get("relation", member["attachment_id"])


def _member_for(record, relation):
    matches = [
        member
        for member in record.get("attachments", [])
        if _relation_of(member) == relation
        or (relation in _import.ROLES and member["role"] == relation)
    ]
    if len(matches) != 1:
        raise FakeGatewayError("attachment_missing")
    return matches[0]


def _checked_member(member):
    """Mirror the gateway's exact six-field attachment validation."""

    if not isinstance(member, dict) or set(member) != set(_recovery.MEMBER_FIELDS):
        raise FakeGatewayError("restore_invalid")
    if member["role"] not in _import.ROLES:
        raise FakeGatewayError("restore_invalid")
    if not isinstance(member["attachment_id"], str) or not (
        len(member["attachment_id"]) == 32
        and all(character in "0123456789abcdef" for character in member["attachment_id"])
    ):
        raise FakeGatewayError("restore_invalid")
    if (
        not isinstance(member["sha256"], str)
        or len(member["sha256"]) != 64
        or any(character not in "0123456789abcdef" for character in member["sha256"])
    ):
        raise FakeGatewayError("restore_invalid")
    if type(member["bytes"]) is not int or not (
        0 <= member["bytes"] <= _import.MAX_ATTACHMENT_BYTES
    ):
        raise FakeGatewayError("restore_invalid")
    for name in ("package", "source_name"):
        value = member[name]
        if not isinstance(value, str) or not 1 <= len(value) <= 255:
            raise FakeGatewayError("restore_invalid")
    return {key: member[key] for key in _recovery.MEMBER_PROJECTION}


def _derived_member(record_id, role, source_name, payload):
    sha256 = _digest(payload)
    return {
        "attachment_id": _derived_attachment_id(record_id, role, sha256),
        "role": role,
        "sha256": sha256,
        "bytes": len(payload),
        "package": _derived_package(record_id, role, sha256),
        "source_name": source_name,
    }


class _SyntheticClient:
    """Network-free Zotero relationship for one P0 package."""

    def __init__(
        self,
        *,
        server_id,
        item_key,
        item_version,
        attachment_key,
        source,
        library_id=1,
    ):
        self.server_id = server_id
        self.item_key = item_key
        self.item_version = item_version
        self.attachment_key = attachment_key
        self.source = Path(source)
        self.library_id = library_id

    def inspect(self, server_id, item_key, attachment_key):
        if (server_id, item_key, attachment_key) != (
            self.server_id,
            self.item_key,
            self.attachment_key,
        ):
            raise FakeGatewayError("relationship_mismatch")
        return {
            "api_version": _import.API_VERSION,
            "host": _import.LOOPBACK_HOST,
            "port": 1,
            "server_id": self.server_id,
            "library": {"type": "user", "id": self.library_id},
            "item": {
                "key": self.item_key,
                "version": self.item_version,
                "item_type": "document",
            },
            "attachment": {
                "key": self.attachment_key,
                "version": 1,
                "parent_key": self.item_key,
                "link_mode": "imported_file",
                "content_type": None,
            },
        }

    def file_location(self, server_id, attachment_key):
        if (server_id, attachment_key) != (
            self.server_id,
            self.attachment_key,
        ):
            raise FakeGatewayError("relationship_mismatch")
        return _file_url(self.source)


def fake_init_workspace(root, categories, catalog_source, paused=False):
    COUNTERS["init"] = COUNTERS.get("init", 0) + 1
    COUNTERS["init_paused"] = paused
    root = Path(root)
    if os.path.lexists(root):
        raise FakeGatewayError("output_error")
    if paused is not True:
        raise FakeGatewayError("usage_error")
    os.mkdir(root)
    for name in ("Inbox", "library", "backups", "state"):
        os.mkdir(root / name)
    os.mkdir(root / "library" / "records")
    os.mkdir(root / "library" / "packages")
    workspace_id = _digest(str(root).encode("utf-8"))[:32]
    _write_json(
        root / MARKER_NAME,
        {
            "kind": MARKER_KIND,
            "schema_version": 1,
            "workspace_id": workspace_id,
            "paused": True,
            "categories": copy.deepcopy(categories),
            "catalog_source": copy.deepcopy(catalog_source),
        },
    )
    _write_json(
        root / "state" / "workspace.json",
        {
            "workspace_id": workspace_id,
            "paused": True,
            "categories": copy.deepcopy(categories),
            "catalog_source": copy.deepcopy(catalog_source),
            "records": [],
            "active_revisions": {},
            "candidates": [],
            "restored": False,
        },
    )
    return {"workspace_id": workspace_id, "paused": True}


class FakeIntakeGateway:
    """Synthetic new-root gateway implementing the frozen restore contract."""

    def __init__(self, root):
        self.root = Path(root)
        if not os.path.lexists(self.root / MARKER_NAME):
            raise FakeGatewayError("usage_error")
        COUNTERS["gateway_open"] = COUNTERS.get("gateway_open", 0) + 1
        COUNTERS.setdefault("gateway_roots", []).append(str(self.root))

    def _state(self):
        return _read_json(self.root / "state" / "workspace.json")

    def check_compatibility(self):
        COUNTERS["compatibility"] = COUNTERS.get("compatibility", 0) + 1
        failure = FAULTS.get("compatibility_raises")
        if failure:
            raise FakeGatewayError(failure)
        return {"status": "compatible"}

    def _packages_root(self):
        return self.root / "library" / "packages"

    def export_snapshot(self):
        COUNTERS["export"] = COUNTERS.get("export", 0) + 1
        state = self._state()
        if FAULTS.get("export_raises"):
            raise FakeGatewayError("snapshot_unavailable")
        result = {
            key: copy.deepcopy(state[key])
            for key in (
                "workspace_id",
                "categories",
                "catalog_source",
                "candidates",
                "records",
                "active_revisions",
            )
        }
        if state.get("restored"):
            if FAULTS.get("post_export_extra"):
                result["gateway_extra"] = True
            field = FAULTS.get("post_export_field")
            if field:
                result[field] = {}
        return result

    # -- package reads --------------------------------------------------

    def _active_record(self, record_id):
        state = self._state()
        revision = state["active_revisions"].get(record_id)
        if revision is None:
            raise FakeGatewayError("record_missing")
        for record in state["records"]:
            if (
                record.get("record_id") == record_id
                and record.get("revision") == revision
            ):
                return record
        raise FakeGatewayError("record_missing")

    def attachment_source(self, record_id, relation):
        if FAULTS.get("attachment_raises"):
            raise FakeGatewayError("attachment_unavailable")
        record = self._active_record(record_id)
        member = _member_for(record, relation)
        try:
            projection = _import._verify_intake_package(
                str(self._packages_root()), member["package"]
            )
        except _import.ImportFailure:
            raise FakeGatewayError("package_unverified") from None
        checks = (
            projection["role"] == member["role"],
            projection["source_name"] == member["source_name"],
            projection["source"]["bytes"] == member["bytes"],
            projection["source"]["sha256"] == member["sha256"],
            projection["item"]["key"] == record_id,
            projection["attachment"]["key"] == member["attachment_id"],
            projection["attachment"]["parent_key"] == record_id,
        )
        if not all(checks):
            raise FakeGatewayError("package_unverified")
        payload = Path(projection["payload_path"])
        if FAULTS.get("attachment_wrong_name"):
            return payload.with_name("unrelated-name.pdf")
        if FAULTS.get("attachment_outside"):
            return self.root / "outside-payload.pdf"
        return payload

    # -- restore freeze / write ----------------------------------------

    def _check_envelope(self, record_id, revision, member, source):
        """Freeze the real target below this root; never write a record."""

        checked = _checked_member(member)
        if (
            checked["attachment_id"]
            != _derived_attachment_id(
                record_id, checked["role"], checked["sha256"]
            )
            or checked["package"]
            != _derived_package(record_id, checked["role"], checked["sha256"])
        ):
            raise FakeGatewayError("restore_mismatch")
        source = Path(source)
        if not os.path.lexists(source):
            raise FakeGatewayError("file_missing")
        try:
            measured = _import._measure_source(str(source))
        except _import.ImportFailure:
            raise FakeGatewayError("file_invalid") from None
        if (
            source.name != checked["source_name"]
            or measured["bytes"] != checked["bytes"]
            or measured["sha256"] != checked["sha256"]
        ):
            raise FakeGatewayError("restore_mismatch")
        target = self._packages_root() / checked["package"]
        if os.path.lexists(target):
            raise FakeGatewayError("restore_conflict")
        state = self._state()
        client = _SyntheticClient(
            server_id=state["workspace_id"],
            item_key=record_id,
            item_version=revision,
            attachment_key=checked["attachment_id"],
            source=source,
        )
        try:
            envelope = _import.freeze(
                client,
                state["workspace_id"],
                record_id,
                checked["attachment_id"],
                str(source),
                str(self._packages_root()),
                checked["package"],
                checked["role"],
            )
        except _import.ImportFailure as exc:
            raise FakeGatewayError(exc.code, exc.partial) from None
        return {
            "kind": envelope["kind"],
            "plan_sha256": envelope["plan_sha256"],
            "plan": copy.deepcopy(envelope["plan"]),
        }

    def freeze_restore_attachment(self, record_id, revision, member, source):
        COUNTERS["freeze"] = COUNTERS.get("freeze", 0) + 1
        if FAULTS.get("freeze_raises"):
            raise FakeGatewayError("freeze_unavailable")
        state = self._state()
        if not state.get("paused") or state.get("restored"):
            raise FakeGatewayError("restore_not_staged")
        return self._check_envelope(record_id, revision, member, source)

    # -- snapshot / package validation ----------------------------------

    def _expected_packages(self, snapshot):
        first = {}
        members = {}
        for record in snapshot["records"]:
            record_id = record.get("record_id")
            revision = record.get("revision")
            attachments = record.get("attachments", [])
            if not isinstance(attachments, list):
                raise FakeGatewayError("restore_invalid")
            for member in attachments:
                _checked_member(member)
                key = (record_id, member["attachment_id"])
                first.setdefault(key, revision)
                owner = members.get(member["package"])
                if owner is not None and owner != key:
                    raise FakeGatewayError("restore_invalid")
                members[member["package"]] = key
        expected = {}
        for record in snapshot["records"]:
            for member in record.get("attachments", []):
                package = member["package"]
                key = (record["record_id"], member["attachment_id"])
                if package in expected:
                    continue
                expected[package] = {
                    "record_id": record["record_id"],
                    "revision": first[key],
                    "member": member,
                }
        return expected

    def _audit_target(self, info, approved_sha):
        packages_root = str(self._packages_root())
        member = info["member"]
        target = self._packages_root() / member["package"]
        if not os.path.lexists(target):
            raise FakeGatewayError("restore_drift")
        try:
            projection = _import._verify_intake_package(
                packages_root, member["package"]
            )
        except _import.ImportFailure:
            raise FakeGatewayError("restore_drift") from None
        if (
            projection.get("plan_sha256") != approved_sha
            or projection.get("role") != member["role"]
            or projection.get("source_name") != member["source_name"]
            or projection.get("source", {}).get("bytes") != member["bytes"]
            or projection.get("source", {}).get("sha256") != member["sha256"]
            or projection.get("item", {}).get("key") != info["record_id"]
            or projection.get("item", {}).get("version") != info["revision"]
            or projection.get("attachment", {}).get("key")
            != member["attachment_id"]
            or projection.get("attachment", {}).get("parent_key")
            != info["record_id"]
            or projection.get("payload", {}).get("bytes") != member["bytes"]
            or projection.get("payload", {}).get("sha256") != member["sha256"]
        ):
            raise FakeGatewayError("restore_drift")
        return projection

    def _validate_packages(self, snapshot, packages):
        expected = self._expected_packages(snapshot)
        items = {}
        for entry in packages:
            if not isinstance(entry, dict) or set(entry) != set(_recovery.PACKAGE_KEYS):
                raise FakeGatewayError("restore_invalid")
            record_id = entry["record_id"]
            revision = entry["revision"]
            relation = entry["relation"]
            plan_sha = entry["plan_sha256"]
            record = next(
                (
                    item
                    for item in snapshot["records"]
                    if item.get("record_id") == record_id
                    and item.get("revision") == revision
                ),
                None,
            )
            if record is None:
                raise FakeGatewayError("restore_invalid")
            member = _member_for(record, relation)
            info = expected.get(member["package"])
            if info is None or info != {
                "record_id": record_id,
                "revision": revision,
                "member": member,
            }:
                raise FakeGatewayError("restore_invalid")
            source = Path(entry["source"])
            if not os.path.lexists(source):
                raise FakeGatewayError("restore_source_changed")
            try:
                measured = _import._measure_source(str(source))
            except _import.ImportFailure:
                raise FakeGatewayError("restore_source_changed") from None
            if (
                source.name != member["source_name"]
                or measured["bytes"] != member["bytes"]
                or measured["sha256"] != member["sha256"]
            ):
                raise FakeGatewayError("restore_mismatch")
            target = self._packages_root() / member["package"]
            if os.path.lexists(target):
                self._audit_target(info, plan_sha)
                envelope = None
            else:
                envelope = self._check_envelope(
                    record_id, revision, member, source
                )
                if envelope["plan_sha256"] != plan_sha:
                    raise FakeGatewayError("restore_mismatch")
            if member["package"] in items:
                raise FakeGatewayError("restore_conflict")
            items[member["package"]] = {
                "record_id": record_id,
                "revision": revision,
                "member": member,
                "source": source,
                "plan_sha256": plan_sha,
                "envelope": envelope,
            }
        if set(items) != set(expected):
            raise FakeGatewayError("restore_mismatch")
        return items

    def restore_snapshot(self, snapshot, packages, plan_sha256):
        COUNTERS["restore_snapshot"] = COUNTERS.get("restore_snapshot", 0) + 1
        state = self._state()
        if not state.get("paused"):
            raise FakeGatewayError("restore_not_paused")
        if FAULTS.get("restore_raises"):
            raise FakeGatewayError("restore_unavailable")
        plan_path = self.root / "state" / "restore-plan.json"
        if not os.path.lexists(plan_path):
            raise FakeGatewayError("plan_missing")
        envelope = _read_json(plan_path)
        if (
            envelope.get("plan_sha256") != plan_sha256
            or _digest(_canonical(envelope.get("plan"))) != plan_sha256
        ):
            raise FakeGatewayError("restore_mismatch")
        if _canonical(packages) != _canonical(envelope["plan"]["packages"]):
            raise FakeGatewayError("restore_mismatch")

        if state.get("restored"):
            if _canonical(state.get("restored_snapshot")) != _canonical(snapshot):
                raise FakeGatewayError("restore_drift")
            expected = self._expected_packages(snapshot)
            seen = set()
            for entry in packages:
                record = next(
                    (
                        item
                        for item in snapshot["records"]
                        if item.get("record_id") == entry["record_id"]
                        and item.get("revision") == entry["revision"]
                    ),
                    None,
                )
                if record is None:
                    raise FakeGatewayError("restore_drift")
                member = _member_for(record, entry["relation"])
                info = expected.get(member["package"])
                if info is None:
                    raise FakeGatewayError("restore_drift")
                self._audit_target(info, entry["plan_sha256"])
                seen.add(member["package"])
            if seen != set(expected):
                raise FakeGatewayError("restore_drift")
            return {
                "status": "complete",
                "paused": True,
                "packages": len(packages),
                "replayed": True,
            }

        items = self._validate_packages(snapshot, packages)
        for name in sorted(items):
            item = items[name]
            if os.path.lexists(self._packages_root() / name):
                continue
            if FAULTS.get("fail_package") == name:
                raise FakeGatewayError("simulated_failure")
            assert item["envelope"] is not None
            client = _SyntheticClient(
                server_id=state["workspace_id"],
                item_key=item["record_id"],
                item_version=item["revision"],
                attachment_key=item["member"]["attachment_id"],
                source=item["source"],
            )
            try:
                with _import._intake_authority(
                    str(self._packages_root()), name
                ):
                    _import.apply(
                        client,
                        state["workspace_id"],
                        item["record_id"],
                        item["member"]["attachment_id"],
                        str(item["source"]),
                        str(self._packages_root()),
                        name,
                        item["member"]["role"],
                        approval_sha256=item["plan_sha256"],
                    )
            except _import.ImportFailure as exc:
                raise FakeGatewayError(exc.code, exc.partial) from None
            COUNTERS.setdefault("applied", []).append(name)
            if FAULTS.get("sabotage_after_apply") == name:
                payload = (
                    self._packages_root() / name / _import.ATTACHMENT_DIR
                    / item["member"]["source_name"]
                )
                _replace_bytes(payload, b"corrupt")

        _replace_json(
            self.root / "state" / "workspace.json",
            {
                "workspace_id": state["workspace_id"],
                "paused": True,
                "categories": snapshot["categories"],
                "catalog_source": snapshot["catalog_source"],
                "records": snapshot["records"],
                "active_revisions": snapshot["active_revisions"],
                "candidates": snapshot["candidates"],
                "restored": True,
                "restored_snapshot": snapshot,
            },
        )
        result = {
            "status": "complete",
            "paused": True,
            "packages": len(packages),
        }
        if FAULTS.get("bad_replayed") == "missing":
            return result
        result["replayed"] = (
            "not-a-bool" if FAULTS.get("bad_replayed") else False
        )
        return result


def _fake_module():
    module = types.ModuleType("rla._intake_gateway")
    module.GatewayError = FakeGatewayError
    module.init_workspace = fake_init_workspace
    module.IntakeGateway = FakeIntakeGateway
    return module


class _GatewayWithExtra:
    """Export one unsupported top-level field to test strict version checks."""

    def __init__(self, root):
        self.root = root

    def check_compatibility(self):
        return {"status": "compatible"}

    def export_snapshot(self):
        return {
            "workspace_id": "ws-extra",
            "categories": [],
            "catalog_source": {},
            "candidates": [],
            "records": [],
            "active_revisions": {},
            "gateway_envelope": {"authority": "unsupported"},
        }

    def attachment_source(self, record_id, relation):
        raise FakeGatewayError("unused")

    def freeze_restore_attachment(self, record_id, revision, member, source):
        raise FakeGatewayError("unused")

    def restore_snapshot(self, snapshot, packages, plan_sha256):
        raise FakeGatewayError("unused")


class RecoveryContractTests(unittest.TestCase):
    def setUp(self):
        FAULTS.clear()
        COUNTERS.clear()
        self._previous = sys.modules.get("rla._intake_gateway")
        sys.modules["rla._intake_gateway"] = _fake_module()
        self.base = Path(tempfile.mkdtemp(prefix="rla-p2-recovery-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self._build_source()

    def tearDown(self):
        if self._previous is None:
            sys.modules.pop("rla._intake_gateway", None)
        else:
            sys.modules["rla._intake_gateway"] = self._previous

    # -- synthetic source workspace -------------------------------------

    def _apply_source_package(self, member, input_path):
        packages_root = self.source / "library" / "packages"
        client = _SyntheticClient(
            server_id=SERVER_ID,
            item_key=REC1,
            item_version=1,
            attachment_key=member["attachment_id"],
            source=input_path,
        )
        frozen = _import.freeze(
            client,
            SERVER_ID,
            REC1,
            member["attachment_id"],
            str(input_path),
            str(packages_root),
            member["package"],
            member["role"],
        )
        with _import._intake_authority(str(packages_root), member["package"]):
            _import.apply(
                client,
                SERVER_ID,
                REC1,
                member["attachment_id"],
                str(input_path),
                str(packages_root),
                member["package"],
                member["role"],
                approval_sha256=frozen["plan_sha256"],
            )
        # P0-private member evidence; the portable checkpoint must remove it.
        member["plan_sha256"] = frozen["plan_sha256"]
        member["identity"] = {
            "dev": 1,
            "ino": 2,
            "size": member["bytes"],
            "mtime_ns": 3,
        }

    def _build_source(self, pdf_name="论文 (初稿).pdf"):
        self.inputs = self.base / "inputs"
        self.source = self.base / "source"
        for path in (self.inputs, self.source):
            if os.path.lexists(path):
                shutil.rmtree(path)
        os.mkdir(self.inputs)
        os.mkdir(self.source)
        os.mkdir(self.source / "state")
        os.mkdir(self.source / "library")
        os.mkdir(self.source / "library" / "packages")
        _write_json(
            self.source / MARKER_NAME,
            {"kind": MARKER_KIND, "workspace_id": "e" * 32},
        )
        pdf_bytes = b"%PDF-1.7 synthetic\n" + b"p" * 4096
        si_bytes = b"%PDF-1.7 synthetic supplement\n" + b"s" * 1024
        si_name = "附录+数据 (SI).pdf"
        _write_bytes(self.inputs / pdf_name, pdf_bytes)
        _write_bytes(self.inputs / si_name, si_bytes)
        self.pdf_member = _derived_member(REC1, "pdf", pdf_name, pdf_bytes)
        self.si_member = _derived_member(REC1, "si", si_name, si_bytes)
        self._apply_source_package(self.pdf_member, self.inputs / pdf_name)
        self._apply_source_package(self.si_member, self.inputs / si_name)
        pdf = copy.deepcopy(self.pdf_member)
        si = copy.deepcopy(self.si_member)

        def record(record_id, revision, title, category, attachments):
            return {
                "kind": "rla-intake-record",
                "schema_version": 1,
                "record_id": record_id,
                "revision": revision,
                "fields": {"title": title},
                "doi_key": None,
                "version": {"kind": "published", "edition": None},
                "original_pdf_sha256": None,
                "category": category,
                "attachments": attachments,
                "created_at": "2026-01-01T00:00:00+00:00",
                "updated_at": f"2026-01-0{revision}T00:00:00+00:00",
                "source_candidate_id": None,
            }

        self.record_v1 = record(
            REC1, 1, "论文一（草稿）", "理论与方法", []
        )
        self.record_v2 = record(
            REC1, 2, "论文一（预印本）", "理论与方法", [pdf]
        )
        self.record_v2["fields"]["authority"] = "题录字段应原样保留"
        self.record_v2["fields"]["approval"] = {
            "status": "old-workspace-approval"
        }
        self.record_v3 = record(
            REC1, 3, "论文一（正式版）", "理论与方法", [pdf, si]
        )
        self.record_v3["fields"]["authority"] = "题录字段应原样保留"
        self.record_v3["fields"]["approval"] = {
            "status": "old-workspace-approval"
        }
        self.record_two = record(
            REC2, 1, "论文二", "实验与证据", []
        )
        self.record_two["fields"]["approval"] = "ordinary-field"
        self.record_three = record(
            REC3, 1, "论文三（无活动版）", "实验与证据", []
        )
        # Deliberately unsorted; the checkpoint must sort by (id, revision).
        self.records = [
            self.record_two,
            self.record_v3,
            self.record_three,
            self.record_v2,
            self.record_v1,
        ]
        self.active = {REC1: 3, REC2: 1}
        self.candidates = [
            {
                "candidate_id": "cand-valid",
                "record_id": REC1,
                "revision": 3,
                "attachment_id": self.pdf_member["attachment_id"],
                "title": "候选一",
                "approval": {"state": "previously-approved"},
                "authority": "candidate-field-kept",
            },
            {
                "candidate_id": "cand-unlinked",
                "title": "收件箱里的未关联输入",
                "attachment_id": "inbox-file-1",
            },
            {"candidate_id": "cand-no-record", "record_id": "f" * 32},
            {
                "candidate_id": "cand-no-relation",
                "record_id": REC1,
                "revision": 3,
                "attachment_id": "9" * 32,
            },
            {
                "candidate_id": "cand-no-revision",
                "record_id": REC1,
                "revision": 99,
            },
            {"candidate_id": "cand-no-active", "record_id": REC3},
            {"candidate_id": "cand-bad-id", "record_id": 7},
        ]
        self.source_state = {
            "workspace_id": "e" * 32,
            "paused": False,
            "categories": ["理论与方法", "实验与证据"],
            "catalog_source": {
                "kind": "local-csl",
                "value": "synthetic/catalog.json",
            },
            "records": self.records,
            "active_revisions": self.active,
            "candidates": self.candidates,
            "restored": False,
        }
        _write_json(self.source / "state" / "workspace.json", self.source_state)
        self.source_signature = _tree_signature(self.source)
        self.expected_counts = {
            "records": 3,
            "record_versions": 5,
            "active_records": 2,
            "candidates": 7,
            "attachments": 2,
            "attachment_files": 2,
            "categories": 2,
            "missing_references": 5,
        }

    # -- helpers --------------------------------------------------------

    def _checkpoint(self):
        parent = self.base / "checkpoints"
        parent.mkdir(exist_ok=True)
        return _recovery.checkpoint(self.source, parent / "checkpoint-1")

    def _plan(self, checked, name="restore-root"):
        return _recovery.plan_restore(
            self.base / "checkpoints" / "checkpoint-1",
            checked["checkpoint_sha256"],
            self.base / name,
        )

    def _planned(self):
        checked = self._checkpoint()
        return checked, self._plan(checked)

    def _restored_state(self, name="restore-root"):
        return _read_json(
            self.base / name / "state" / "workspace.json"
        )

    @staticmethod
    def _review_by_role(planned):
        return {item["role"]: item for item in planned["review"]}

    # -- checkpoint -----------------------------------------------------

    def test_checkpoint_roundtrip_is_portable_and_exact(self):
        result = self._checkpoint()
        self.assertEqual(result["status"], "complete")
        self.assertRegex(result["checkpoint_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(result["counts"], self.expected_counts)
        self.assertEqual(result["sanitized"], {"p0_fields": 6})

        root = self.base / "checkpoints" / "checkpoint-1"
        manifest_bytes = (root / "manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        self.assertEqual(_canonical(manifest), manifest_bytes)
        self.assertEqual(_digest(manifest_bytes), result["checkpoint_sha256"])
        self.assertEqual(manifest["sanitized"], {"p0_fields": 6})
        paths = [entry["path"] for entry in manifest["files"]]
        self.assertEqual(paths, sorted(paths))
        self.assertIn("snapshot.json", paths)
        self.assertEqual(len(paths), 3)
        self.assertEqual(
            [item["reason"] for item in manifest["candidate_evidence"]],
            [
                "missing_record",
                "missing_relation",
                "missing_revision",
                "missing_active_revision",
                "invalid_reference",
            ],
        )

        snapshot_bytes = (root / "snapshot.json").read_bytes()
        snapshot = json.loads(snapshot_bytes)
        self.assertEqual(_canonical(snapshot), snapshot_bytes)
        self.assertEqual(
            [
                (record["record_id"], record["revision"])
                for record in snapshot["records"]
            ],
            [(REC1, 1), (REC1, 2), (REC1, 3), (REC2, 1), (REC3, 1)],
        )
        self.assertEqual(snapshot["active_revisions"], self.active)
        self.assertEqual(snapshot["candidates"], self.candidates)
        self.assertEqual(snapshot["categories"], ["理论与方法", "实验与证据"])
        self.assertEqual(
            snapshot["catalog_source"],
            {"kind": "local-csl", "value": "synthetic/catalog.json"},
        )
        source_v2 = next(
            record
            for record in snapshot["records"]
            if record["record_id"] == REC1 and record["revision"] == 2
        )
        self.assertEqual(
            source_v2["fields"]["authority"], "题录字段应原样保留"
        )
        self.assertEqual(
            source_v2["fields"]["approval"],
            {"status": "old-workspace-approval"},
        )
        for record in snapshot["records"]:
            for member in record["attachments"]:
                self.assertEqual(set(member), set(_recovery.MEMBER_FIELDS))
                self.assertNotIn("plan_sha256", member)
                self.assertNotIn("identity", member)

        attachment_entries = [
            entry for entry in manifest["files"] if entry["path"] != "snapshot.json"
        ]
        for entry in attachment_entries:
            data = (root / entry["path"]).read_bytes()
            self.assertEqual(len(data), entry["bytes"])
            self.assertEqual(_digest(data), entry["sha256"])
        self.assertEqual(
            sorted(
                entry["path"].split("/")[-1] for entry in attachment_entries
            ),
            sorted([self.pdf_member["source_name"], self.si_member["source_name"]]),
        )
        self.assertEqual(_tree_signature(self.source), self.source_signature)

    def test_checkpoint_rejects_incompatible_source_before_reservation(self):
        parent = self.base / "checkpoints"
        parent.mkdir(exist_ok=True)
        output = parent / "incompatible-source"
        FAULTS["compatibility_raises"] = "state_mismatch"
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, output)
        self.assertEqual(caught.exception.code, "state_mismatch")
        self.assertFalse(caught.exception.partial)
        self.assertFalse(os.path.lexists(output))
        self.assertNotIn("export", COUNTERS)

    def test_checkpoint_rejects_existing_and_reserved_locations(self):
        checked = self._checkpoint()
        existing = self.base / "checkpoints" / "checkpoint-1"
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, existing)
        self.assertEqual(caught.exception.code, "output_error")
        self.assertFalse(caught.exception.partial)

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, self.source / "inside")
        self.assertEqual(caught.exception.code, "output_error")

        workbench = self.base / "vault"
        os.mkdir(workbench)
        _write_json(
            workbench / WORKBENCH_MARKER, {"kind": "rla-workbench-demo-v1"}
        )
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, workbench / "checkpoint")
        self.assertEqual(caught.exception.code, "output_error")

        other = self.base / "other-workspace"
        os.mkdir(other)
        _write_json(other / MARKER_NAME, {"kind": MARKER_KIND})
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, other / "checkpoint")
        self.assertEqual(caught.exception.code, "output_error")

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(
                self.source, self.base / "missing" / "checkpoint"
            )
        self.assertEqual(caught.exception.code, "output_error")

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, Path("relative-checkpoint"))
        self.assertEqual(caught.exception.code, "usage_error")

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, r"\\server\share\checkpoint")
        self.assertEqual(caught.exception.code, "usage_error")
        self.assertEqual(checked["status"], "complete")

    def test_checkpoint_tamper_matrix_is_refused(self):
        checked = self._checkpoint()
        source = self.base / "checkpoints" / "checkpoint-1"
        good_sha = checked["checkpoint_sha256"]

        def copied(name):
            target = self.base / "tamper" / name
            os.makedirs(target.parent, exist_ok=True)
            shutil.copytree(source, target)
            return target

        def rejected(root, approved, code):
            root_target = self.base / ("root-" + root.name)
            with self.assertRaises(_recovery.RecoveryError) as caught:
                _recovery.plan_restore(root, approved, root_target)
            self.assertEqual(caught.exception.code, code)
            self.assertFalse(os.path.lexists(root_target))

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(source, "0" * 64, self.base / "root-wrong")
        self.assertEqual(caught.exception.code, "checkpoint_changed")
        self.assertFalse(os.path.lexists(self.base / "root-wrong"))

        manifest_changed = copied("manifest-bytes")
        _replace_bytes(
            manifest_changed / "manifest.json",
            (manifest_changed / "manifest.json").read_bytes() + b" ",
        )
        rejected(manifest_changed, good_sha, "checkpoint_changed")

        snapshot_changed = copied("snapshot")
        data = bytearray((snapshot_changed / "snapshot.json").read_bytes())
        data[-3] = ord("X") if data[-3] != ord("X") else ord("Y")
        _replace_bytes(snapshot_changed / "snapshot.json", bytes(data))
        rejected(snapshot_changed, good_sha, "checkpoint_invalid")

        payload_changed = copied("payload")
        manifest = json.loads((payload_changed / "manifest.json").read_bytes())
        payload_entry = next(
            entry
            for entry in manifest["files"]
            if entry["path"] != "snapshot.json"
        )
        payload_file = payload_changed / payload_entry["path"]
        data = bytearray(payload_file.read_bytes())
        data[0] = ord("Z") if data[0] != ord("Z") else ord("Q")
        _replace_bytes(payload_file, bytes(data))
        rejected(payload_changed, good_sha, "checkpoint_invalid")

        extra_root = copied("extra-root-file")
        (extra_root / "extra.txt").write_bytes(b"extra")
        rejected(extra_root, good_sha, "checkpoint_invalid")

        extra_dir = copied("extra-payload-file")
        digest_dir = next((extra_dir / "attachments").iterdir())
        (digest_dir / "extra.bin").write_bytes(b"extra")
        rejected(extra_dir, good_sha, "checkpoint_invalid")

        noncanonical = copied("noncanonical")
        manifest_value = json.loads(
            (noncanonical / "manifest.json").read_bytes()
        )
        payload = (
            json.dumps(
                manifest_value, ensure_ascii=False, sort_keys=True, indent=4
            )
            + "\n"
        ).encode("utf-8")
        _replace_bytes(noncanonical / "manifest.json", payload)
        rejected(noncanonical, _digest(payload), "checkpoint_invalid")

        duplicate = copied("duplicate")
        payload = b'{"kind": "a", "kind": "b"}\n'
        _replace_bytes(duplicate / "manifest.json", payload)
        rejected(duplicate, _digest(payload), "checkpoint_invalid")

        removed = copied("removed")
        (removed / "manifest.json").unlink()
        rejected(removed, good_sha, "checkpoint_invalid")

        traversal = copied("traversal")
        manifest_value = json.loads((traversal / "manifest.json").read_bytes())
        manifest_value["files"][-1]["path"] = "attachments/../../outside.bin"
        payload = _canonical(manifest_value)
        _replace_bytes(traversal / "manifest.json", payload)
        rejected(traversal, _digest(payload), "checkpoint_invalid")

    # -- checkpoint verification ----------------------------------------

    def test_verify_checkpoint_matches_generated_and_copied_bytes(self):
        checked = self._checkpoint()
        root = self.base / "checkpoints" / "checkpoint-1"
        before = _tree_signature(root)
        COUNTERS.clear()

        receipt = _recovery.verify_checkpoint(
            root, checked["checkpoint_sha256"]
        )
        self.assertEqual(
            set(receipt),
            {
                "status",
                "workspace_id",
                "checkpoint_schema_version",
                "checkpoint_sha256",
                "counts",
            },
        )
        self.assertEqual(receipt["status"], "verified")
        self.assertEqual(receipt["workspace_id"], "e" * 32)
        self.assertEqual(receipt["checkpoint_schema_version"], 1)
        self.assertEqual(
            receipt["checkpoint_sha256"], checked["checkpoint_sha256"]
        )
        self.assertEqual(receipt["counts"], self.expected_counts)
        self.assertNotIn(str(root), json.dumps(receipt))
        self.assertEqual(_tree_signature(root), before)
        self.assertFalse(COUNTERS.get("gateway_open"))
        self.assertNotIn("export", COUNTERS)
        self.assertNotIn("init", COUNTERS)

        copied = self.base / "verify-copies" / "checkpoint-1"
        os.makedirs(copied.parent)
        shutil.copytree(root, copied)
        self.assertEqual(
            _recovery.verify_checkpoint(
                copied, checked["checkpoint_sha256"]
            ),
            receipt,
        )
        self.assertEqual(_tree_signature(copied), before)
        self.assertEqual(_tree_signature(self.source), self.source_signature)

    def test_verify_checkpoint_refuses_changed_digest_and_corruption(self):
        checked = self._checkpoint()
        root = self.base / "checkpoints" / "checkpoint-1"
        good_sha = checked["checkpoint_sha256"]

        def copied(name):
            target = self.base / "verify-copies" / name
            os.makedirs(target.parent, exist_ok=True)
            shutil.copytree(root, target)
            return target

        def rejected(path, approved, code):
            before = _tree_signature(path)
            with self.assertRaises(_recovery.RecoveryError) as caught:
                _recovery.verify_checkpoint(path, approved)
            self.assertEqual(caught.exception.code, code)
            self.assertFalse(caught.exception.partial)
            self.assertEqual(_tree_signature(path), before)

        rejected(root, "0" * 64, "checkpoint_changed")

        tampered = copied("payload")
        manifest = json.loads((tampered / "manifest.json").read_bytes())
        entry = next(
            item
            for item in manifest["files"]
            if item["path"] != "snapshot.json"
        )
        payload_path = tampered / entry["path"]
        data = bytearray(payload_path.read_bytes())
        data[0] = ord("Z") if data[0] != ord("Z") else ord("Q")
        _replace_bytes(payload_path, bytes(data))
        rejected(tampered, good_sha, "checkpoint_invalid")

        future = copied("future-schema")
        manifest = json.loads((future / "manifest.json").read_bytes())
        manifest["schema_version"] = 2
        _replace_bytes(future / "manifest.json", _canonical(manifest))
        rejected(
            future,
            _digest(_canonical(manifest)),
            "checkpoint_invalid",
        )

        bad_reason = copied("bad-reason")
        manifest = json.loads((bad_reason / "manifest.json").read_bytes())
        manifest["candidate_evidence"][0]["reason"] = []
        _replace_bytes(bad_reason / "manifest.json", _canonical(manifest))
        rejected(
            bad_reason,
            _digest(_canonical(manifest)),
            "checkpoint_invalid",
        )

        self.assertEqual(_tree_signature(self.source), self.source_signature)

    def test_retention_measurement_preserves_checkpoint_receipt_bytes(self):
        checked = self._checkpoint()
        root = self.base / "checkpoints" / "checkpoint-1"
        before_tree = _tree_signature(root)
        before_receipt = _canonical(
            _recovery.verify_checkpoint(root, checked["checkpoint_sha256"])
        )

        loaded, measured = _recovery._load_checkpoint_for_retention(
            root,
            checked["checkpoint_sha256"],
            remaining_files=4096,
            remaining_bytes=1_073_741_824,
        )
        attachment_entries = [
            item
            for item in loaded.manifest["files"]
            if item["path"] != "snapshot.json"
        ]
        self.assertEqual(
            measured["manifest_bytes"],
            len((root / "manifest.json").read_bytes()),
        )
        self.assertEqual(
            measured["snapshot_bytes"], loaded.manifest["snapshot"]["bytes"]
        )
        self.assertEqual(measured["attachment_files"], len(attachment_entries))
        self.assertEqual(
            measured["attachment_bytes"],
            sum(item["bytes"] for item in attachment_entries),
        )
        self.assertEqual(
            _canonical(
                _recovery.verify_checkpoint(root, checked["checkpoint_sha256"])
            ),
            before_receipt,
        )
        self.assertEqual(_tree_signature(root), before_tree)

    # -- plan -----------------------------------------------------------

    def test_plan_writes_only_paused_staging_and_review_material(self):
        checked, planned = self._planned()
        self.assertEqual(planned["status"], "planned")
        self.assertTrue(planned["paused"])
        self.assertEqual(
            planned["checkpoint_sha256"], checked["checkpoint_sha256"]
        )
        self.assertRegex(planned["plan_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(planned["packages"], 2)
        self.assertEqual(COUNTERS["freeze"], 2)
        self.assertIs(COUNTERS["init_paused"], True)
        self.assertEqual(
            [item["reason"] for item in planned["candidate_evidence"]],
            [
                "missing_record",
                "missing_relation",
                "missing_revision",
                "missing_active_revision",
                "invalid_reference",
            ],
        )

        root = self.base / "restore-root"
        self.assertEqual(planned["root"], str(root))
        # Freezing happened against the new root, never the source library.
        self.assertEqual(COUNTERS["gateway_roots"][-1], str(root))
        self.assertNotIn(
            str(self.source), COUNTERS["gateway_roots"][1:]
        )
        self.assertEqual(
            planned["plan_path"], str(root / "state" / "restore-plan.json")
        )
        plan_file = Path(planned["plan_path"])
        envelope_bytes = plan_file.read_bytes()
        envelope = json.loads(envelope_bytes)
        self.assertEqual(_canonical(envelope), envelope_bytes)
        self.assertEqual(envelope["plan_sha256"], planned["plan_sha256"])
        self.assertEqual(
            _digest(_canonical(envelope["plan"])), planned["plan_sha256"]
        )
        self.assertEqual(envelope["plan"], planned["plan"])
        self.assertEqual(planned["plan"]["status"], "paused")
        self.assertEqual(len(planned["plan"]["review"]), 2)
        self.assertEqual(len(planned["plan"]["packages"]), 2)
        for entry in planned["plan"]["packages"]:
            self.assertEqual(set(entry), set(_recovery.PACKAGE_KEYS))

        review = self._review_by_role(planned)
        self.assertEqual(review["pdf"]["revision"], 2)
        self.assertEqual(review["si"]["revision"], 3)
        for role, member in (
            ("pdf", self.pdf_member),
            ("si", self.si_member),
        ):
            item = review[role]
            self.assertEqual(item["record_id"], REC1)
            self.assertEqual(item["relation"], member["attachment_id"])
            self.assertEqual(item["source_name"], member["source_name"])
            self.assertEqual(item["bytes"], member["bytes"])
            self.assertEqual(item["sha256"], member["sha256"])
            self.assertEqual(item["package"], member["package"])
            self.assertEqual(
                item["output_root"], str(root / "library" / "packages")
            )
            self.assertEqual(
                item["target"],
                str(root / "library" / "packages" / member["package"]),
            )
            self.assertTrue(
                item["source"].startswith(
                    str(self.base / "checkpoints" / "checkpoint-1")
                )
            )
            self.assertTrue(os.path.lexists(item["source"]))
            self.assertRegex(item["plan_sha256"], r"^[0-9a-f]{64}$")

        state = self._restored_state()
        self.assertTrue(state["paused"])
        self.assertFalse(state["restored"])
        self.assertEqual(state["records"], [])
        self.assertEqual(state["candidates"], [])
        self.assertEqual(list((root / "library" / "packages").iterdir()), [])
        self.assertEqual(_tree_signature(self.source), self.source_signature)

    def test_plan_rejects_existing_or_reserved_new_root(self):
        checked = self._checkpoint()
        sha = checked["checkpoint_sha256"]
        checkpoint_root = self.base / "checkpoints" / "checkpoint-1"
        taken = self.base / "taken"
        os.mkdir(taken)
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(checkpoint_root, sha, taken)
        self.assertEqual(caught.exception.code, "output_error")

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(
                checkpoint_root, sha, checkpoint_root / "new"
            )
        self.assertEqual(caught.exception.code, "output_error")

        workbench = self.base / "vault"
        os.mkdir(workbench)
        _write_json(
            workbench / WORKBENCH_MARKER, {"kind": "rla-workbench-demo-v1"}
        )
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(checkpoint_root, sha, workbench / "root")
        self.assertEqual(caught.exception.code, "output_error")

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(checkpoint_root, sha, Path("relative-root"))
        self.assertEqual(caught.exception.code, "usage_error")

    # -- restore --------------------------------------------------------

    def test_restore_roundtrip_matches_source_bytes_and_relations(self):
        checked, planned = self._planned()
        result = _recovery.restore(
            self.base / "restore-root", planned["plan_sha256"]
        )
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["paused"])
        self.assertIs(result["replayed"], False)
        self.assertEqual(result["plan_sha256"], planned["plan_sha256"])
        self.assertEqual(
            result["checkpoint_sha256"], checked["checkpoint_sha256"]
        )
        self.assertEqual(result["counts"], checked["counts"])
        self.assertEqual(result["packages"], 2)
        self.assertEqual(result["verification"]["snapshot"], "match")
        self.assertEqual(result["verification"]["packages"], 2)
        self.assertEqual(result["verification"]["attachments"], 2)
        self.assertEqual(
            [item["reason"] for item in result["candidate_evidence"]],
            [
                "missing_record",
                "missing_relation",
                "missing_revision",
                "missing_active_revision",
                "invalid_reference",
            ],
        )

        state = self._restored_state()
        snapshot = json.loads(
            (
                self.base / "checkpoints" / "checkpoint-1" / "snapshot.json"
            ).read_bytes()
        )
        self.assertTrue(state["paused"])
        self.assertTrue(state["restored"])
        self.assertNotEqual(state["workspace_id"], "e" * 32)
        for key in (
            "records",
            "active_revisions",
            "candidates",
            "categories",
            "catalog_source",
        ):
            self.assertEqual(state[key], snapshot[key])

        root = self.base / "restore-root"
        for review in planned["review"]:
            verification = _import.verify(
                review["output_root"], review["package"]
            )
            self.assertEqual(verification["status"], "complete")
            self.assertEqual(
                verification["plan_sha256"], review["plan_sha256"]
            )
            payload = (
                Path(review["output_root"])
                / review["package"]
                / _import.ATTACHMENT_DIR
                / review["source_name"]
            )
            self.assertEqual(_digest(payload.read_bytes()), review["sha256"])
        self.assertEqual(
            sorted(COUNTERS.get("applied", [])),
            sorted([self.pdf_member["package"], self.si_member["package"]]),
        )
        for review in planned["review"]:
            self.assertTrue(
                review["target"].startswith(str(root / "library" / "packages"))
            )
        self.assertEqual(_tree_signature(self.source), self.source_signature)

        # The P2 marker reserves the new root: an ordinary apply cannot write
        # there, even with a valid sub-plan digest, without the gateway path.
        review = planned["review"][0]
        client = _SyntheticClient(
            server_id="intruder",
            item_key=review["record_id"],
            item_version=review["revision"],
            attachment_key=review["relation"],
            source=review["source"],
        )
        with self.assertRaises(_import.ImportFailure) as caught:
            _import.apply(
                client,
                "intruder",
                review["record_id"],
                review["relation"],
                review["source"],
                review["output_root"],
                "unauthorized-package",
                review["role"],
                approval_sha256=review["plan_sha256"],
            )
        self.assertEqual(caught.exception.code, "reserved_root")

    def test_restore_succeeds_when_original_source_is_gone(self):
        _, planned = self._planned()
        shutil.rmtree(self.source)
        self.assertFalse(os.path.lexists(self.source))
        result = _recovery.restore(
            self.base / "restore-root", planned["plan_sha256"]
        )
        self.assertEqual(result["status"], "complete")
        self.assertIs(result["replayed"], False)
        for review in planned["review"]:
            self.assertTrue(os.path.lexists(review["target"]))
            self.assertEqual(
                _import.verify(review["output_root"], review["package"])[
                    "status"
                ],
                "complete",
            )

    def test_restore_rejects_incompatible_target_before_package_processing(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        freezes_before = COUNTERS.get("freeze", 0)
        FAULTS["compatibility_raises"] = "state_mismatch"
        with (
            mock.patch.object(
                _recovery,
                "_load_checkpoint",
                side_effect=AssertionError(
                    "checkpoint was read before compatibility"
                ),
            ) as load_checkpoint,
            mock.patch.object(
                _recovery,
                "_existing_target_state",
                side_effect=AssertionError(
                    "package was checked before compatibility"
                ),
            ),
        ):
            with self.assertRaises(_recovery.RecoveryError) as caught:
                _recovery.restore(root, planned["plan_sha256"])
        load_checkpoint.assert_not_called()
        self.assertEqual(caught.exception.code, "state_mismatch")
        self.assertFalse(caught.exception.partial)
        self.assertEqual(COUNTERS.get("freeze", 0), freezes_before)
        self.assertEqual(
            list((root / "library" / "packages").iterdir()), []
        )

    def test_restore_readonly_freeze_does_not_make_state_rejection_partial(
        self,
    ):
        _, planned = self._planned()
        root = self.base / "restore-root"
        with (
            mock.patch.object(
                _recovery, "_freeze_absent_package", return_value=None
            ) as freeze_package,
            mock.patch.object(
                FakeIntakeGateway,
                "restore_snapshot",
                side_effect=FakeGatewayError("state_mismatch", partial=False),
            ),
        ):
            with self.assertRaises(_recovery.RecoveryError) as caught:
                _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(
            freeze_package.call_count, len(planned["review"])
        )
        self.assertEqual(caught.exception.code, "state_mismatch")
        self.assertFalse(caught.exception.partial)

    def test_restore_partial_state_rejection_remains_partial(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        with mock.patch.object(
            FakeIntakeGateway,
            "restore_snapshot",
            side_effect=FakeGatewayError("state_mismatch", partial=True),
        ):
            with self.assertRaises(_recovery.RecoveryError) as caught:
                _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)

    def test_restore_replay_reports_replayed_and_still_reads_back(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        first = _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(first["status"], "complete")
        self.assertIs(first["replayed"], False)
        before = _tree_signature(root / "library" / "packages")
        exports_after_first = COUNTERS["export"]
        COUNTERS["freeze"] = 0
        COUNTERS.pop("applied", None)

        second = _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(second["status"], "complete")
        self.assertIs(second["replayed"], True)
        self.assertEqual(second["verification"], first["verification"])
        # Independent readback still ran after the replayed receipt.
        self.assertEqual(COUNTERS["export"], exports_after_first + 1)
        self.assertEqual(COUNTERS.get("freeze", 0), 0)
        self.assertFalse(COUNTERS.get("applied"))
        self.assertEqual(_tree_signature(root / "library" / "packages"), before)

    def test_restore_requires_boolean_replayed_receipt(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        FAULTS["bad_replayed"] = "missing"
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)
        self.assertTrue(self._restored_state()["restored"])

        FAULTS["bad_replayed"] = "string"
        root_two = self.base / "restore-root-2"
        planned_two = _recovery.plan_restore(
            self.base / "checkpoints" / "checkpoint-1",
            planned["checkpoint_sha256"],
            root_two,
        )
        FAULTS["bad_replayed"] = "string"
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root_two, planned_two["plan_sha256"])
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)
        self.assertTrue(self._restored_state("restore-root-2")["restored"])

    def test_partial_restore_stays_paused_and_retries(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        FAULTS["fail_package"] = self.si_member["package"]
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)
        self.assertTrue(
            (
                root
                / "library"
                / "packages"
                / self.pdf_member["package"]
            ).is_dir()
        )
        self.assertFalse(
            os.path.lexists(
                root / "library" / "packages" / self.si_member["package"]
            )
        )
        state = self._restored_state()
        self.assertTrue(state["paused"])
        self.assertFalse(state["restored"])
        self.assertTrue((root / "state" / "restore-plan.json").is_file())

        FAULTS.pop("fail_package")
        result = _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["paused"])
        self.assertIs(result["replayed"], False)
        state = self._restored_state()
        self.assertTrue(state["paused"])
        self.assertTrue(state["restored"])
        for review in planned["review"]:
            self.assertEqual(
                _import.verify(review["output_root"], review["package"])[
                    "status"
                ],
                "complete",
            )

    def test_unclear_partial_package_is_refused_without_overwrite(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        package = root / "library" / "packages" / self.pdf_member["package"]
        os.mkdir(package)
        marker = package / "leftover.txt"
        marker.write_bytes(b"unclear evidence")
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)
        self.assertEqual(
            caught.exception.evidence.get("reason"), "package_unclear"
        )
        self.assertEqual(marker.read_bytes(), b"unclear evidence")
        self.assertFalse((package / _import.ATTACHMENT_DIR).exists())
        state = self._restored_state()
        self.assertTrue(state["paused"])
        self.assertFalse(state["restored"])

    def test_corrupt_complete_package_is_refused_on_replay(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        _recovery.restore(root, planned["plan_sha256"])
        review = planned["review"][0]
        payload = (
            Path(review["output_root"])
            / review["package"]
            / _import.ATTACHMENT_DIR
            / review["source_name"]
        )
        _replace_bytes(payload, b"truncated")
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, planned["plan_sha256"])
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)
        self.assertEqual(payload.read_bytes(), b"truncated")

    def test_restore_plan_tamper_matrix(self):
        _, planned = self._planned()
        root = self.base / "restore-root"
        plan_file = root / "state" / "restore-plan.json"
        good_sha = planned["plan_sha256"]

        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, "0" * 64)
        self.assertEqual(caught.exception.code, "plan_changed")

        original = plan_file.read_bytes()
        _replace_bytes(plan_file, original + b" ")
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, good_sha)
        self.assertEqual(caught.exception.code, "plan_invalid")
        _replace_bytes(plan_file, original)

        envelope = json.loads(original)
        body = copy.deepcopy(envelope["plan"])
        body["review"][0]["bytes"] += 1
        new_sha = _digest(_canonical(body))
        _replace_bytes(
            plan_file,
            _canonical(
                {
                    "kind": _recovery.RESTORE_PLAN_KIND,
                    "plan_sha256": new_sha,
                    "plan": body,
                }
            ),
        )
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, new_sha)
        self.assertEqual(caught.exception.code, "plan_changed")
        _replace_bytes(plan_file, original)

        body = copy.deepcopy(envelope["plan"])
        body["unexpected"] = "value"
        new_sha = _digest(_canonical(body))
        _replace_bytes(
            plan_file,
            _canonical(
                {
                    "kind": _recovery.RESTORE_PLAN_KIND,
                    "plan_sha256": new_sha,
                    "plan": body,
                }
            ),
        )
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, new_sha)
        self.assertEqual(caught.exception.code, "plan_invalid")
        _replace_bytes(plan_file, original)

        plan_file.unlink()
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, good_sha)
        self.assertEqual(caught.exception.code, "plan_missing")
        _replace_bytes(plan_file, original)

        # A different directory at the same path has a different identity.
        moved = self.base / "restore-root-moved"
        shutil.move(str(root), str(moved))
        fake_init_workspace(
            root,
            ["理论与方法", "实验与证据"],
            {"kind": "local-csl"},
            paused=True,
        )
        shutil.copy2(
            moved / "state" / "restore-plan.json",
            root / "state" / "restore-plan.json",
        )
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(root, good_sha)
        self.assertEqual(caught.exception.code, "plan_changed")

    # -- failures -------------------------------------------------------

    def test_gateway_failures_use_fixed_codes_and_keep_evidence(self):
        output = self.base / "checkpoints" / "checkpoint-1"
        output.parent.mkdir(exist_ok=True)
        FAULTS["export_raises"] = True
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, output)
        self.assertEqual(caught.exception.code, "snapshot_failed")
        self.assertFalse(caught.exception.partial)
        self.assertEqual(
            caught.exception.evidence.get("gateway_code"),
            "snapshot_unavailable",
        )
        self.assertFalse(os.path.lexists(output))
        FAULTS.clear()

        FAULTS["attachment_raises"] = True
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, output)
        self.assertEqual(caught.exception.code, "attachment_failed")
        self.assertTrue(caught.exception.partial)
        self.assertTrue(os.path.lexists(output))
        FAULTS.clear()

        shutil.rmtree(output)
        FAULTS["attachment_wrong_name"] = True
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, output)
        self.assertEqual(caught.exception.code, "attachment_invalid")
        self.assertTrue(caught.exception.partial)
        FAULTS.clear()

        shutil.rmtree(output)
        checked = self._checkpoint()
        FAULTS["freeze_raises"] = True
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(
                output,
                checked["checkpoint_sha256"],
                self.base / "restore-root",
            )
        self.assertEqual(caught.exception.code, "freeze_failed")
        self.assertTrue(caught.exception.partial)
        FAULTS.clear()

        shutil.rmtree(self.base / "restore-root")
        planned = self._plan(checked)
        FAULTS["restore_raises"] = True
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(
                self.base / "restore-root", planned["plan_sha256"]
            )
        self.assertEqual(caught.exception.code, "restore_failed")
        self.assertTrue(caught.exception.partial)
        self.assertEqual(
            caught.exception.evidence.get("gateway_code"),
            "restore_unavailable",
        )
        FAULTS.clear()

    def test_invalid_exports_are_rejected_before_reservation(self):
        checkpoint_root = self.base / "checkpoints" / "checkpoint-1"
        checkpoint_root.parent.mkdir(exist_ok=True)
        sys.modules["rla._intake_gateway"].IntakeGateway = _GatewayWithExtra
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(self.source, checkpoint_root)
        self.assertEqual(caught.exception.code, "snapshot_invalid")
        self.assertFalse(os.path.lexists(checkpoint_root))

    def test_gateway_unavailable_and_wrong_signatures(self):
        (self.base / "checkpoints").mkdir()
        # The real gateway exists on disk; block its import explicitly.
        sys.modules["rla._intake_gateway"] = None
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(
                self.source, self.base / "checkpoints" / "c1"
            )
        self.assertEqual(caught.exception.code, "gateway_unavailable")
        self.assertFalse(os.path.lexists(self.base / "checkpoints" / "c1"))

        sys.modules["rla._intake_gateway"] = _fake_module()
        sys.modules["rla._intake_gateway"].IntakeGateway = lambda a, b: None
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.checkpoint(
                self.source, self.base / "checkpoints" / "c1"
            )
        self.assertEqual(caught.exception.code, "gateway_unavailable")

        sys.modules["rla._intake_gateway"] = _fake_module()
        checked = self._checkpoint()
        sys.modules["rla._intake_gateway"].init_workspace = lambda root: None
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.plan_restore(
                self.base / "checkpoints" / "checkpoint-1",
                checked["checkpoint_sha256"],
                self.base / "restore-root",
            )
        self.assertEqual(caught.exception.code, "gateway_unavailable")
        self.assertFalse(caught.exception.partial)
        self.assertFalse(os.path.lexists(self.base / "restore-root"))

    def test_post_restore_verification_detects_export_drift(self):
        checked, planned = self._planned()
        FAULTS["post_export_extra"] = True
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(
                self.base / "restore-root", planned["plan_sha256"]
            )
        self.assertEqual(caught.exception.code, "verify_failed")
        self.assertTrue(caught.exception.partial)
        self.assertTrue(self._restored_state()["restored"])

        other = self.base / "restore-root-2"
        planned2 = _recovery.plan_restore(
            self.base / "checkpoints" / "checkpoint-1",
            checked["checkpoint_sha256"],
            other,
        )
        FAULTS.clear()
        FAULTS["post_export_field"] = "active_revisions"
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(other, planned2["plan_sha256"])
        self.assertEqual(caught.exception.code, "verify_failed")
        self.assertEqual(
            caught.exception.evidence.get("field"), "active_revisions"
        )

    def test_post_restore_package_verification_detects_corruption(self):
        _, planned = self._planned()
        FAULTS["sabotage_after_apply"] = self.pdf_member["package"]
        with self.assertRaises(_recovery.RecoveryError) as caught:
            _recovery.restore(
                self.base / "restore-root", planned["plan_sha256"]
            )
        self.assertEqual(caught.exception.code, "verify_failed")
        self.assertTrue(caught.exception.partial)
        self.assertTrue(self._restored_state()["restored"])

    # -- supported inputs and bounds ------------------------------------

    def test_supported_names_roles_and_sizes(self):
        long_name = "超长附件名" + "a" * 80 + ".pdf"
        self._build_source_with_pdf_name(long_name)
        checked = self._checkpoint()
        self.assertEqual(checked["status"], "complete")
        root = self.base / "checkpoints" / "checkpoint-1"
        snapshot = json.loads((root / "snapshot.json").read_bytes())
        names = [
            member["source_name"]
            for record in snapshot["records"]
            for member in record["attachments"]
        ]
        self.assertIn(long_name, names)
        manifest = json.loads((root / "manifest.json").read_bytes())
        payload_names = [
            entry["path"].split("/")[-1]
            for entry in manifest["files"]
            if entry["path"] != "snapshot.json"
        ]
        self.assertIn(long_name, payload_names)

        base_member = {
            "attachment_id": "att-bound",
            "role": "pdf",
            "sha256": "a" * 64,
            "bytes": _import.MAX_ATTACHMENT_BYTES,
            "package": "p" * 255,
            "source_name": "n" * 251 + ".pdf",
        }
        snapshot_value = {
            "workspace_id": "ws-bounds",
            "categories": [],
            "catalog_source": {},
            "candidates": [],
            "records": [
                {
                    "record_id": "rec-bounds",
                    "revision": 1,
                    "attachments": [dict(base_member)],
                }
            ],
            "active_revisions": {"rec-bounds": 1},
        }
        normalized = _recovery._normalize_snapshot(snapshot_value)
        self.assertEqual(normalized.counts["attachments"], 1)

        too_large = copy.deepcopy(snapshot_value)
        too_large["records"][0]["attachments"][0]["bytes"] = (
            _import.MAX_ATTACHMENT_BYTES + 1
        )
        with self.assertRaises(_recovery.RecoveryError):
            _recovery._normalize_snapshot(too_large)

        too_long = copy.deepcopy(snapshot_value)
        too_long["records"][0]["attachments"][0]["source_name"] = (
            "n" * 252 + ".pdf"
        )
        self.assertEqual(
            len(too_long["records"][0]["attachments"][0]["source_name"]), 256
        )
        with self.assertRaises(_recovery.RecoveryError):
            _recovery._normalize_snapshot(too_long)

        for role in ("pdf", "si"):
            accepted = copy.deepcopy(snapshot_value)
            accepted["records"][0]["attachments"][0]["role"] = role
            _recovery._normalize_snapshot(accepted)
        rejected = copy.deepcopy(snapshot_value)
        rejected["records"][0]["attachments"][0]["role"] = "other"
        with self.assertRaises(_recovery.RecoveryError):
            _recovery._normalize_snapshot(rejected)

    def _build_source_with_pdf_name(self, pdf_name):
        # Rebuild the fixture with one long but legal child name.
        shutil.rmtree(self.source)
        shutil.rmtree(self.inputs)
        self._build_source(pdf_name=pdf_name)

    # -- queue evidence -------------------------------------------------

    def test_candidate_evidence_and_unlinked_inputs(self):
        checked = self._checkpoint()
        snapshot = json.loads(
            (
                self.base / "checkpoints" / "checkpoint-1" / "snapshot.json"
            ).read_bytes()
        )
        self.assertEqual(snapshot["candidates"], self.candidates)
        self.assertIn(
            "收件箱里的未关联输入",
            [item.get("title") for item in snapshot["candidates"]],
        )
        self.assertEqual(checked["counts"]["missing_references"], 5)
        manifest = json.loads(
            (
                self.base / "checkpoints" / "checkpoint-1" / "manifest.json"
            ).read_bytes()
        )
        self.assertEqual(
            [
                item["candidate_index"]
                for item in manifest["candidate_evidence"]
            ],
            [2, 3, 4, 5, 6],
        )
        self.assertEqual(
            [item["reason"] for item in manifest["candidate_evidence"]],
            [
                "missing_record",
                "missing_relation",
                "missing_revision",
                "missing_active_revision",
                "invalid_reference",
            ],
        )

        planned = self._plan(checked)
        self.assertEqual(
            planned["candidate_evidence"], manifest["candidate_evidence"]
        )
        result = _recovery.restore(
            self.base / "restore-root", planned["plan_sha256"]
        )
        self.assertEqual(result["status"], "complete")
        self.assertIs(result["replayed"], False)
        state = self._restored_state()
        self.assertEqual(state["candidates"], self.candidates)
        self.assertTrue(state["paused"])


if __name__ == "__main__":
    unittest.main()
