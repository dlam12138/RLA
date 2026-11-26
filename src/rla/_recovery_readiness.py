"""Read-only readiness report across explicitly selected local stores."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from typing import Any

from . import _audit, _files

REPORT_KIND = "rla_recovery_readiness_report"
SCHEMA_VERSION = 1
COMPONENT_ORDER = (
    "workbench",
    "intake",
    "checkpoint",
    "checkpoint_trigger",
    "checkpoint_retention",
    "workflow_observation",
)
MAX_GENERATION = 2_147_483_647

_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_UUID32_RE = re.compile(r"[0-9a-f]{32}")
_GENERATION_RE = re.compile(r"[1-9][0-9]*")
_ATTENTION = frozenset(
    {
        "busy",
        "legacy_columns_missing",
        "unresolved_references",
        "trigger_unexercised",
        "retention_hold",
        "primary_cleanup_candidate",
        "observation_partial",
    }
)
_NOT_READY = frozenset(
    {
        "state_missing",
        "state_invalid",
        "state_unavailable",
        "restore_incomplete",
        "write_pending",
        "catalog_unbound",
        "catalog_workspace_mismatch",
        "checkpoint_changed",
        "checkpoint_invalid",
        "checkpoint_workspace_mismatch",
        "trigger_paused",
        "trigger_checkpoint_mismatch",
        "retention_checkpoint_mismatch",
        "selection_unreadable",
        "invalid_json",
        "selection_invalid",
        "retention_limit",
        "retention_plan_unreadable",
        "retention_plan_mismatch",
        "ledger_unreadable",
        "unsupported_version",
        "ledger_invalid",
        "observation_unreadable",
        "observation_mismatch",
    }
)


class UsageError(Exception):
    """The arguments, selected paths, names, or bindings conflict."""


class EvidenceFailure(Exception):
    """One fixed input-evidence diagnostic."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class OutputFailure(Exception):
    """A deterministic report could not be serialized."""


@dataclass(frozen=True)
class _Directory:
    identity: _files.DirectoryIdentity
    role: str

    @property
    def path(self) -> str:
        return self.identity.path


@dataclass(frozen=True)
class _RetentionSelection:
    name: str
    payload: bytes
    identity: os.stat_result | None
    value: dict[str, Any] | None
    failure: str | None
    primary_generation: int
    generations: dict[int, _Directory]


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def json_bytes(value: Any) -> bytes:
    try:
        text = json.dumps(
            value,
            ensure_ascii=True,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        ) + "\n"
        return text.encode("utf-8")
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        raise OutputFailure from None


def _status(blockers: list[str]) -> str:
    if any(code in _NOT_READY for code in blockers):
        return "not_ready"
    if any(code in _ATTENTION for code in blockers):
        return "attention_required"
    return "ready"


def _row(
    store: str,
    *,
    store_id: str | None = None,
    evidence: dict[str, Any] | None = None,
    blockers: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    ordered = sorted(set(blockers))
    digest = None if evidence is None else _digest(json_bytes(evidence))
    return {
        "store": store,
        "store_id": store_id,
        "status": _status(ordered),
        "blockers": ordered,
        "evidence": evidence,
        "evidence_sha256": digest,
    }


def _raw_failure(store: str, code: str) -> dict[str, Any]:
    return _row(store, blockers=[code])


def _add_blocker(row: dict[str, Any], code: str) -> None:
    row["blockers"] = sorted(set(row["blockers"]) | {code})
    row["status"] = _status(row["blockers"])


def _generation(value: object) -> int:
    if not isinstance(value, str) or _GENERATION_RE.fullmatch(value) is None:
        raise UsageError
    if len(value) > 10:
        raise UsageError
    number = int(value)
    if number > MAX_GENERATION:
        raise UsageError
    return number


def _admit_directories(args: Any) -> tuple[dict[str, _Directory], dict[int, _Directory]]:
    raw: list[tuple[str, str]] = [
        ("workbench", args.workbench),
        ("intake", args.intake),
        ("checkpoint", args.checkpoint),
    ]
    if args.checkpoint_trigger is not None:
        raw.append(("checkpoint_trigger", args.checkpoint_trigger))
    if args.root is not None:
        raw.append(("root", args.root))

    primary_generation = None
    if args.retention is not None:
        primary_generation = _generation(args.retention[0])
    elif args.generation:
        raise UsageError

    generation_raw: list[tuple[int, str]] = []
    seen_generations: set[int] = set()
    for pair in args.generation or ():
        if len(pair) != 2:
            raise UsageError
        number = _generation(pair[0])
        if number in seen_generations or number == primary_generation:
            raise UsageError
        seen_generations.add(number)
        generation_raw.append((number, pair[1]))
    if len(generation_raw) > 31:
        raise UsageError

    # Validate every raw string before any filesystem lookup. In particular,
    # do not let Path normalization erase dot segments before admission.
    normalized_raw: list[tuple[str, str]] = []
    for role, value in raw:
        if not isinstance(value, str):
            raise UsageError
        try:
            normalized = _files._validate_root_form(value)
        except _files.PathUsageError:
            raise UsageError from None
        if normalized == normalized[:3]:
            raise UsageError
        normalized_raw.append((role, normalized))
    normalized_generations: list[tuple[int, str]] = []
    for number, value in generation_raw:
        try:
            normalized = _files._validate_root_form(value)
        except _files.PathUsageError:
            raise UsageError from None
        if normalized == normalized[:3]:
            raise UsageError
        normalized_generations.append((number, normalized))

    directories: dict[str, _Directory] = {}
    generations: dict[int, _Directory] = {}
    for role, value in normalized_raw:
        try:
            identity = _files.admit_absolute_directory(value)
        except _files.PathUsageError:
            raise UsageError from None
        directories[role] = _Directory(identity, role)
    for number, value in normalized_generations:
        try:
            identity = _files.admit_absolute_directory(value)
        except _files.PathUsageError:
            raise UsageError from None
        generations[number] = _Directory(identity, f"generation-{number}")

    if args.root is not None and args.root == "":
        raise UsageError
    if args.retention is not None:
        generations[primary_generation] = directories["checkpoint"]

    selected = list(directories.values()) + [
        directory
        for number, directory in generations.items()
        if number != primary_generation
    ]
    for index, left in enumerate(selected):
        for right in selected[index + 1 :]:
            if _files.directories_related(left.identity, right.identity):
                raise UsageError

    _check_reserved_boundaries(directories)
    for directory in generations.values():
        _check_reserved_boundaries({"other": directory})

    if args.root is None and (
        args.command == "verify"
        or args.retention is not None
        or args.observation is not None
    ):
        raise UsageError
    return directories, generations


def _check_reserved_boundaries(directories: dict[str, _Directory]) -> None:
    from . import _attachment_import, _workbench_catalog

    intake_marker = _attachment_import.INTAKE_MARKER_NAME
    workbench_marker = _workbench_catalog.MARKER_NAME
    for role, directory in directories.items():
        own = (
            workbench_marker
            if role == "workbench"
            else intake_marker if role == "intake" else None
        )
        path = directory.path
        current = path[:3]
        components = path[3:].split("\\")
        chain = [current]
        for component in components:
            current = current.rstrip("\\") + "\\" + component
            chain.append(current)
        for index, ancestor in enumerate(chain):
            is_root = index == len(chain) - 1
            for marker in (workbench_marker, intake_marker):
                if marker == own and is_root:
                    continue
                if os.path.lexists(os.path.join(ancestor, marker)):
                    raise UsageError


def _verify_directory(directory: _Directory) -> None:
    try:
        _files.verify_directory_identity(directory.identity)
    except _files.PathUsageError:
        raise UsageError from None


def _valid_json_name(value: object) -> str:
    if not isinstance(value, str):
        raise UsageError
    try:
        _files.validate_child_name(value)
    except _files.PathUsageError:
        raise UsageError from None
    if not value.lower().endswith(".json"):
        raise UsageError
    return value


def _input_names(args: Any) -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []
    if args.retention is not None:
        values.extend(
            (("retention_selection", args.retention[1]), ("retention_plan", args.retention[2]))
        )
    if args.observation is not None:
        values.extend(
            (("observation_ledger", args.observation[0]), ("observation_report", args.observation[1]))
        )
    if args.command == "verify":
        values.append(("candidate", args.candidate))
    names = [(role, _valid_json_name(name)) for role, name in values]
    seen: set[str] = set()
    for _, name in names:
        normalized = os.path.normcase(name)
        if normalized in seen:
            raise UsageError
        seen.add(normalized)
    return names


def _metadata_identity(name: str) -> os.stat_result | None:
    try:
        info = os.lstat(name)
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & _files._REPARSE_POINT
    ):
        return info
    return None


def _check_file_entities(names: list[tuple[str, str]]) -> dict[str, os.stat_result | None]:
    identities: dict[str, os.stat_result | None] = {}
    seen: dict[tuple[int, int], str] = {}
    for role, name in names:
        info = _metadata_identity(name)
        identities[role] = info
        if info is None:
            continue
        entity = (int(info.st_dev), int(info.st_ino))
        if entity in seen:
            raise UsageError
        seen[entity] = role
    return identities


def _read_input(
    name: str,
    code: str,
    *,
    input_identities: tuple[os.stat_result, ...] = (),
) -> tuple[bytes, os.stat_result]:
    try:
        return _files.read_input_with_identity(
            name,
            verify_stability=True,
            input_stats=input_identities,
        )
    except _files.PathUsageError:
        raise UsageError from None
    except _files.InputUnreadable:
        raise EvidenceFailure(code) from None


def _read_candidate(
    name: str,
    expected: bytes,
    *,
    input_identity: os.stat_result | None = None,
    input_identities: tuple[os.stat_result, ...] = (),
    unreadable_code: str,
    mismatch_code: str,
) -> tuple[bytes, os.stat_result]:
    try:
        payload, identity = _files._read_child(
            name,
            len(expected) + 1,
            verify_stability=True,
            input_stat=input_identity,
            input_stats=input_identities,
        )
    except _files.PathUsageError:
        raise UsageError from None
    except _files.InputUnreadable:
        raise EvidenceFailure(unreadable_code) from None
    if payload != expected:
        raise EvidenceFailure(mismatch_code)
    return payload, identity


def _decode_json(payload: bytes, invalid_code: str) -> Any:
    try:
        return _audit.decode_json(payload)
    except _audit._InvalidJson:
        raise EvidenceFailure(invalid_code) from None


def _probe_workbench(directory: _Directory) -> tuple[dict[str, Any], str | None]:
    from . import _workbench_state

    _verify_directory(directory)
    try:
        projection = _workbench_state.probe_recovery_readiness(directory.path)
    except _workbench_state.RecoveryReadinessError as exc:
        return _raw_failure("workbench", exc.code), None
    evidence = {
        "store_schema_version": projection["store_schema_version"],
        "required_schema_sha256": projection["required_schema_sha256"],
        "missing_compat_columns": projection["missing_compat_columns"],
    }
    blockers = (
        ["legacy_columns_missing"]
        if projection["missing_compat_columns"]
        else []
    )
    return _row(
        "workbench",
        store_id=projection["store_id"],
        evidence=evidence,
        blockers=blockers,
    ), projection["store_id"]


def _probe_intake(directory: _Directory) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from . import _intake_gateway

    _verify_directory(directory)
    try:
        projection = _intake_gateway.IntakeGateway(
            directory.path
        ).probe_recovery_readiness()
    except _intake_gateway.GatewayError as exc:
        code = exc.code
        if code not in _ATTENTION and code not in _NOT_READY:
            code = "state_invalid"
        return _raw_failure("intake", code), None

    blockers: list[str] = []
    if projection["catalog_workspace_id"] is None:
        blockers.append("catalog_unbound")
    restore_state = projection["restore_state"]
    if restore_state in {"staged", "in_progress", "partial"}:
        blockers.append("restore_incomplete")
    if projection["pending_writes"]:
        blockers.append("write_pending")
    evidence = {
        "store_schema_version": projection["store_schema_version"],
        "layout_sha256": projection["layout_sha256"],
        "catalog_workspace_id": projection["catalog_workspace_id"],
        "catalog_source_sha256": projection["catalog_source_sha256"],
        "paused": projection["paused"],
        "restore_state": restore_state,
        "pending_writes": projection["pending_writes"],
    }
    return (
        _row(
            "intake",
            store_id=projection["store_id"],
            evidence=evidence,
            blockers=blockers,
        ),
        projection,
    )


def _probe_checkpoint(
    directory: _Directory, expected_sha256: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from . import _intake_recovery

    _verify_directory(directory)
    try:
        verified = _intake_recovery.verify_checkpoint(
            directory.path, expected_sha256
        )
    except _intake_recovery.RecoveryError as exc:
        code = exc.code
        if code not in {"checkpoint_changed", "checkpoint_invalid"}:
            code = "checkpoint_invalid"
        return _raw_failure("checkpoint", code), None

    actual_workspace = verified["workspace_id"]
    projected_workspace = (
        actual_workspace
        if isinstance(actual_workspace, str)
        and _UUID32_RE.fullmatch(actual_workspace) is not None
        else None
    )
    counts = {
        key: verified["counts"][key]
        for key in (
            "records",
            "record_versions",
            "active_records",
            "candidates",
            "attachments",
            "attachment_files",
            "categories",
            "missing_references",
        )
    }
    evidence = {
        "store_schema_version": verified["checkpoint_schema_version"],
        "workspace_id": projected_workspace,
        "counts": counts,
    }
    blockers = (
        ["unresolved_references"] if counts["missing_references"] > 0 else []
    )
    return (
        _row(
            "checkpoint",
            store_id=verified["checkpoint_sha256"],
            evidence=evidence,
            blockers=blockers,
        ),
        {"workspace_id": actual_workspace, "sha256": verified["checkpoint_sha256"]},
    )


def _probe_trigger(
    directory: _Directory,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from . import _checkpoint_trigger

    _verify_directory(directory)
    try:
        projection = _checkpoint_trigger.probe_recovery_readiness(
            directory.path
        )
    except _checkpoint_trigger.TriggerError as exc:
        if exc.code == "busy":
            return _raw_failure("checkpoint_trigger", "busy"), None
        code = exc.code
        if code not in {
            "state_missing",
            "state_invalid",
            "state_unavailable",
            "trigger_checkpoint_mismatch",
        }:
            code = "state_invalid"
        return _raw_failure("checkpoint_trigger", code), None

    evidence = {
        "store_schema_version": projection["store_schema_version"],
        "layout_sha256": projection["layout_sha256"],
        "binding_sha256": projection["binding_sha256"],
        "workspace_id": projection["workspace_id"],
        "checkpoint_sha256": projection["checkpoint_sha256"],
        "latest_status": projection["latest_status"],
        "latest_receipt_sha256": projection["latest_receipt_sha256"],
    }
    blockers: list[str] = []
    if projection["latest_status"] == "none":
        blockers.append("trigger_unexercised")
    elif projection["latest_status"] == "failed":
        blockers.append("trigger_paused")
    return (
        _row(
            "checkpoint_trigger",
            store_id=projection["store_id"],
            evidence=evidence,
            blockers=blockers,
        ),
        projection,
    )


def _read_retention_selection(
    name: str,
    primary_generation: int,
    generations: dict[int, _Directory],
    expected_sha256: str,
) -> _RetentionSelection:
    from . import _checkpoint_retention

    payload = b""
    identity: os.stat_result | None = None
    try:
        payload, identity = _read_input(name, "selection_unreadable")
    except UsageError:
        raise
    except EvidenceFailure as exc:
        return _RetentionSelection(
            name,
            payload,
            identity,
            None,
            exc.code,
            primary_generation,
            generations,
        )
    try:
        value = _audit.decode_json(payload)
    except _audit._InvalidJson:
        code = "invalid_json"
        value = None
    else:
        try:
            value = _checkpoint_retention._validate_selection_value(value)
            code = None
        except _checkpoint_retention.RetentionError:
            code = "selection_invalid"
    if code is not None:
        return _RetentionSelection(
            name,
            payload,
            identity,
            None,
            code,
            primary_generation,
            generations,
        )

    selected = {
        item["generation"]: item
        for item in value["generations"]
    }
    if set(selected) != set(generations):
        raise UsageError
    primary = selected.get(primary_generation)
    if primary is None or primary["checkpoint_sha256"] != expected_sha256:
        raise UsageError
    return _RetentionSelection(
        name,
        payload,
        identity,
        value,
        None,
        primary_generation,
        generations,
    )


def _probe_retention(
    root: _Directory,
    selection: _RetentionSelection,
    plan_name: str,
    checkpoint_sha256: str,
    checkpoint: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from . import _checkpoint_retention

    if selection.failure is not None:
        return _raw_failure("checkpoint_retention", selection.failure), None
    if selection.value is None or selection.identity is None:
        return _raw_failure("checkpoint_retention", "selection_unreadable"), None
    _verify_directory(root)
    checkpoint_values = [
        (str(number), directory.path)
        for number, directory in sorted(selection.generations.items())
    ]
    for directory in selection.generations.values():
        _verify_directory(directory)
    try:
        document, expected = _checkpoint_retention._plan_from_selection_bytes(
            root.path,
            selection.name,
            selection.payload,
            selection.identity,
            checkpoint_values,
        )
    except _checkpoint_retention.RetentionError as exc:
        code = exc.code
        if code == "usage_error":
            raise UsageError from None
        if code not in {
            "checkpoint_changed",
            "checkpoint_invalid",
            "checkpoint_workspace_mismatch",
            "retention_limit",
            "selection_unreadable",
            "invalid_json",
            "selection_invalid",
        }:
            code = "retention_plan_mismatch"
        return _raw_failure("checkpoint_retention", code), None
    try:
        _verify_directory(root)
        _read_candidate(
            plan_name,
            expected,
            input_identity=selection.identity,
            unreadable_code="retention_plan_unreadable",
            mismatch_code="retention_plan_mismatch",
        )
    except EvidenceFailure as exc:
        return _raw_failure("checkpoint_retention", exc.code), None

    plan = document["plan"]
    primary_row = next(
        item
        for item in plan["generations"]
        if item["generation"] == selection.primary_generation
    )
    evidence = {
        "workspace_id": plan["workspace_id"],
        "selection_sha256": plan["selection_sha256"],
        "document_sha256": _digest(expected),
        "plan_status": plan["status"],
        "primary_generation": selection.primary_generation,
        "primary_decision": primary_row["decision"],
        "blockers": plan["blockers"],
    }
    blockers: list[str] = []
    if plan["status"] == "hold":
        blockers.append("retention_hold")
    if primary_row["decision"] == "cleanup_candidate":
        blockers.append("primary_cleanup_candidate")
    if checkpoint is not None and (
        plan["workspace_id"] != checkpoint["workspace_id"]
        or primary_row["checkpoint_sha256"] != checkpoint_sha256
    ):
        blockers.append("retention_checkpoint_mismatch")
    return (
        _row(
            "checkpoint_retention",
            store_id=document["plan_sha256"],
            evidence=evidence,
            blockers=blockers,
        ),
        {
            "workspace_id": plan["workspace_id"],
            "primary_sha256": primary_row["checkpoint_sha256"],
            "primary_generation": selection.primary_generation,
        },
    )


def _probe_observation(
    ledger_name: str,
    report_name: str,
    *,
    prior_input_identities: tuple[os.stat_result, ...] = (),
) -> tuple[dict[str, Any], os.stat_result | None]:
    from . import _workflow_observation
    from ._strict_json import json_bytes as _observation_json_bytes

    try:
        ledger_payload, ledger_identity = _read_input(
            ledger_name,
            "ledger_unreadable",
            input_identities=prior_input_identities,
        )
    except EvidenceFailure as exc:
        return _raw_failure("workflow_observation", exc.code), None
    try:
        value = _decode_json(ledger_payload, "invalid_json")
    except EvidenceFailure as exc:
        return _raw_failure("workflow_observation", exc.code), ledger_identity
    try:
        report = _workflow_observation.build_report(value, ledger_payload)
    except _workflow_observation.ContractError as exc:
        code = exc.code
        if code not in {"unsupported_version", "ledger_invalid"}:
            code = "ledger_invalid"
        return _raw_failure("workflow_observation", code), ledger_identity
    try:
        expected = _observation_json_bytes(report)
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        raise OutputFailure from None
    try:
        _read_candidate(
            report_name,
            expected,
            input_identity=ledger_identity,
            input_identities=prior_input_identities,
            unreadable_code="observation_unreadable",
            mismatch_code="observation_mismatch",
        )
    except EvidenceFailure as exc:
        return _raw_failure("workflow_observation", exc.code), ledger_identity
    assessments = sorted(
        {item["assessment"] for item in report["workflows"]}
    )
    evidence = {
        "report_sha256": _digest(expected),
        "report_status": report["status"],
        "evidence_kind": report["evidence_kind"],
        "workspace_binding": "none",
        "assessments": assessments,
    }
    blockers = ["observation_partial"] if report["status"] == "partial" else []
    return (
        _row(
            "workflow_observation",
            store_id=report["ledger_sha256"],
            evidence=evidence,
            blockers=blockers,
        ),
        ledger_identity,
    )


def build_report(args: Any) -> tuple[bytes, int]:
    """Validate selections, inspect each component, and render one report."""

    if _SHA256_RE.fullmatch(args.checkpoint_sha256) is None:
        raise UsageError
    directories, generations = _admit_directories(args)
    input_names = _input_names(args)
    root = directories.get("root")
    original_directory = os.getcwd()
    try:
        if root is not None:
            _verify_directory(root)
            try:
                _files.secure_chdir(root.path)
            except _files.PathUsageError:
                raise UsageError from None
            _verify_directory(root)
            identities = _check_file_entities(input_names)
        else:
            identities = {}

        selection: _RetentionSelection | None = None
        if args.retention is not None:
            selection = _read_retention_selection(
                args.retention[1],
                _generation(args.retention[0]),
                generations,
                args.checkpoint_sha256,
            )
        actual_input_identities: list[os.stat_result] = []
        if selection is not None and selection.identity is not None:
            actual_input_identities.append(selection.identity)

        components: dict[str, dict[str, Any]] = {}
        workbench_row, workbench_id = _probe_workbench(
            directories["workbench"]
        )
        components["workbench"] = workbench_row

        intake_row, intake_projection = _probe_intake(directories["intake"])
        components["intake"] = intake_row
        links: dict[str, str] = {}
        catalog_id = (
            None
            if intake_projection is None
            else intake_projection["catalog_workspace_id"]
        )
        if workbench_id is None or catalog_id is None:
            links["intake_catalog_workbench"] = "unverified"
        elif catalog_id == workbench_id:
            links["intake_catalog_workbench"] = "matched"
        else:
            links["intake_catalog_workbench"] = "mismatch"
            _add_blocker(components["intake"], "catalog_workspace_mismatch")

        checkpoint_row, checkpoint_projection = _probe_checkpoint(
            directories["checkpoint"], args.checkpoint_sha256
        )
        components["checkpoint"] = checkpoint_row
        intake_id = None if intake_projection is None else intake_projection["store_id"]
        actual_checkpoint_workspace = (
            None
            if checkpoint_projection is None
            else checkpoint_projection["workspace_id"]
        )
        if intake_id is None or checkpoint_projection is None:
            links["checkpoint_intake"] = "unverified"
        elif actual_checkpoint_workspace == intake_id:
            links["checkpoint_intake"] = "matched"
        else:
            links["checkpoint_intake"] = "mismatch"
            _add_blocker(
                components["checkpoint"], "checkpoint_workspace_mismatch"
            )

        trigger_projection = None
        if "checkpoint_trigger" in directories:
            trigger_row, trigger_projection = _probe_trigger(
                directories["checkpoint_trigger"]
            )
            components["checkpoint_trigger"] = trigger_row
            if trigger_projection is None or checkpoint_projection is None:
                links["trigger_checkpoint"] = "unverified"
            else:
                path_matches = os.path.normcase(
                    os.path.normpath(trigger_projection["checkpoint_path"])
                ) == os.path.normcase(
                    os.path.normpath(directories["checkpoint"].path)
                )
                matched = (
                    path_matches
                    and trigger_projection["workspace_id"]
                    == actual_checkpoint_workspace
                    and (
                        intake_id is None
                        or trigger_projection["workspace_id"] == intake_id
                    )
                    and trigger_projection["checkpoint_sha256"]
                    == args.checkpoint_sha256
                )
                links["trigger_checkpoint"] = (
                    "matched" if matched else "mismatch"
                )
                if not matched:
                    _add_blocker(
                        components["checkpoint_trigger"],
                        "trigger_checkpoint_mismatch",
                    )
        else:
            links["trigger_checkpoint"] = "not_selected"

        retention_projection = None
        if args.retention is not None and root is not None and selection is not None:
            _verify_directory(root)
            retention_row, retention_projection = _probe_retention(
                root,
                selection,
                args.retention[2],
                args.checkpoint_sha256,
                checkpoint_projection,
            )
            components["checkpoint_retention"] = retention_row
            if retention_projection is None or checkpoint_projection is None:
                links["retention_checkpoint"] = "unverified"
            else:
                matched = (
                    retention_projection["workspace_id"]
                    == checkpoint_projection["workspace_id"]
                    and retention_projection["primary_sha256"]
                    == checkpoint_projection["sha256"]
                    and retention_projection["primary_generation"]
                    == selection.primary_generation
                )
                links["retention_checkpoint"] = (
                    "matched" if matched else "mismatch"
                )
                if not matched:
                    _add_blocker(
                        components["checkpoint_retention"],
                        "retention_checkpoint_mismatch",
                    )
        else:
            links["retention_checkpoint"] = "not_selected"

        if args.observation is not None:
            _verify_directory(root)
            observation_row, observation_identity = _probe_observation(
                args.observation[0],
                args.observation[1],
                prior_input_identities=tuple(actual_input_identities),
            )
            components["workflow_observation"] = observation_row
            if observation_identity is not None:
                actual_input_identities.append(observation_identity)

        ordered_components = [
            components[name]
            for name in COMPONENT_ORDER
            if name in components
        ]
        statuses = {item["status"] for item in ordered_components}
        status = (
            "not_ready"
            if "not_ready" in statuses
            else "attention_required"
            if "attention_required" in statuses
            else "ready"
        )
        document = {
            "kind": REPORT_KIND,
            "schema_version": SCHEMA_VERSION,
            "consistency": "independent_component_observations",
            "shared_recovery_point": False,
            "expected_checkpoint_sha256": args.checkpoint_sha256,
            "status": status,
            "links": links,
            "components": ordered_components,
        }
        expected = json_bytes(document)

        if args.command == "report":
            return expected, {"ready": 0, "attention_required": 1, "not_ready": 3}[status]

        candidate_name = args.candidate
        _verify_directory(root)
        try:
            candidate, _ = _read_candidate(
                candidate_name,
                expected,
                input_identities=tuple(
                    identity
                    for identity in (
                        *(
                            identity
                            for role, identity in identities.items()
                            if role != "candidate" and identity is not None
                        ),
                        *actual_input_identities,
                    )
                ),
                unreadable_code="candidate_unreadable",
                mismatch_code="candidate_mismatch",
            )
        except EvidenceFailure:
            raise
        receipt = {
            "kind": "rla_recovery_readiness_verification",
            "schema_version": 1,
            "status": "matched",
            "report_status": status,
            "report_sha256": _digest(expected),
            "candidate_bytes": len(candidate),
        }
        return json_bytes(receipt), {
            "ready": 0,
            "attention_required": 1,
            "not_ready": 3,
        }[status]
    finally:
        try:
            os.chdir(original_directory)
        except OSError:
            pass
