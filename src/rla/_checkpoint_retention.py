"""Read-only plans for retaining verified P2 checkpoint generations.

The command consumes one explicit selection file and explicitly named local
checkpoint directories. It never scans a root, opens a gateway or SQLite
database, writes files, or removes a checkpoint.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from typing import Any

from . import _audit, _attachment_import as _import, _files, _intake_recovery

SELECTION_KIND = "rla_checkpoint_retention_selection"
PLAN_KIND = "rla_checkpoint_retention_plan"
VERIFICATION_KIND = "rla_checkpoint_retention_verification"
SCHEMA_VERSION = 1
MAX_SELECTION_GENERATIONS = 32
MAX_RETENTION_GENERATIONS = 32
MAX_RETENTION_FILES = 4096
MAX_RETENTION_BYTES = 1_073_741_824
MAX_GENERATION = 2_147_483_647

_GENERATION_RE = re.compile(r"[1-9][0-9]*")
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_SELECTION_KEYS = frozenset(
    {"kind", "schema_version", "workspace_id", "min_keep", "generations"}
)
_GENERATION_KEYS = frozenset(
    {"generation", "checkpoint_sha256", "hold"}
)


class RetentionError(Exception):
    """One fixed retention diagnostic safe for the CLI."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RetentionOutput:
    payload: bytes
    exit_code: int


@dataclass(frozen=True)
class _Directory:
    path: str
    identities: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class _Selection:
    value: dict[str, Any]
    payload: bytes
    identity: os.stat_result


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _same_selected_file(left: str, right: str) -> bool:
    """Detect aliases between selected files, including symlink targets."""

    try:
        if _files.same_child_file(left, right):
            return True
        return os.path.samefile(left, right)
    except (OSError, ValueError):
        return False


def _json_bytes(value: Any) -> bytes:
    text = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"
    return text.encode("utf-8")


def _child_json_name(name: object) -> str:
    if not isinstance(name, str):
        raise RetentionError("usage_error")
    try:
        _files.validate_child_name(name)
    except _files.PathUsageError:
        raise RetentionError("usage_error") from None
    if not name.lower().endswith(".json"):
        raise RetentionError("usage_error")
    return name


def _directory(value: object) -> _Directory:
    try:
        path = _intake_recovery._path_text(value, "usage_error")
        _import._verify_directory(path, "usage_error")
    except (_intake_recovery.RecoveryError, _import.ImportFailure):
        raise RetentionError("usage_error") from None

    module = _intake_recovery._path_module()
    if os.name == "nt":
        current = path[:3]
        components = path[3:].split("\\")
    else:
        current = "/"
        components = path.split("/")[1:]
    paths = [current]
    for component in components:
        current = module.join(current, component)
        paths.append(current)

    identities: list[tuple[int, int]] = []
    try:
        for item in paths:
            info = _files._directory_stat(item)
            if info.st_ino == 0:
                raise _files.PathUsageError
            identities.append((int(info.st_dev), int(info.st_ino)))
    except (_files.PathUsageError, OSError, ValueError):
        raise RetentionError("usage_error") from None
    if not identities:
        raise RetentionError("usage_error")
    if _intake_recovery._reserved_marker_ancestor(path):
        raise RetentionError("usage_error")
    return _Directory(path, tuple(identities))


def _verify_root_identity(root: _Directory) -> None:
    """Require the pinned working directory and named root to remain identical."""

    try:
        current = os.stat(".")
        named = os.lstat(root.path)
    except (OSError, ValueError):
        raise RetentionError("usage_error") from None

    expected = root.identities[-1]
    for info in (current, named):
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & _files._REPARSE_POINT
            or info.st_ino == 0
            or (int(info.st_dev), int(info.st_ino)) != expected
        ):
            raise RetentionError("usage_error")


def _generation_argument(value: object) -> int:
    if not isinstance(value, str) or _GENERATION_RE.fullmatch(value) is None:
        raise RetentionError("usage_error")
    if len(value) > 10:
        raise RetentionError("usage_error")
    number = int(value)
    if number > MAX_GENERATION:
        raise RetentionError("usage_error")
    return number


def _checkpoint_arguments(
    checkpoints: object,
) -> dict[int, _Directory]:
    if not isinstance(checkpoints, (list, tuple)) or not checkpoints:
        raise RetentionError("usage_error")
    directories: dict[int, _Directory] = {}
    for item in checkpoints:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise RetentionError("usage_error")
        generation = _generation_argument(item[0])
        if generation in directories:
            raise RetentionError("usage_error")
        if not isinstance(item[1], str):
            raise RetentionError("usage_error")
        # Path syntax and every directory component are checked before a Path
        # object or any selected file is opened.
        directories[generation] = _directory(item[1])
    return directories


def _validate_directory_relationships(
    root: _Directory, checkpoints: dict[int, _Directory]
) -> None:
    module = _intake_recovery._path_module()
    ordered = sorted(checkpoints.items())
    for index, (_, left) in enumerate(ordered):
        for _, right in ordered[index + 1 :]:
            left_id = left.identities[-1]
            right_id = right.identities[-1]
            if (
                module.normcase(left.path) == module.normcase(right.path)
                or left_id in right.identities
                or right_id in left.identities
            ):
                raise RetentionError("usage_error")
        if left.identities[-1] in root.identities:
            raise RetentionError("usage_error")


def _validate_selection_value(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != _SELECTION_KEYS:
        raise RetentionError("selection_invalid")
    if value.get("kind") != SELECTION_KIND:
        raise RetentionError("selection_invalid")
    if type(value.get("schema_version")) is not int or value[
        "schema_version"
    ] != SCHEMA_VERSION:
        raise RetentionError("selection_invalid")
    workspace_id = value.get("workspace_id")
    if (
        not isinstance(workspace_id, str)
        or not 1 <= len(workspace_id) <= _intake_recovery.MAX_WORKSPACE_ID_CHARS
        or _import._unpaired_surrogate(workspace_id)
        or any(ord(character) < 32 or ord(character) == 127 for character in workspace_id)
    ):
        raise RetentionError("selection_invalid")
    min_keep = value.get("min_keep")
    if type(min_keep) is not int or not 1 <= min_keep <= MAX_SELECTION_GENERATIONS:
        raise RetentionError("selection_invalid")
    generations = value.get("generations")
    if (
        not isinstance(generations, list)
        or not 1 <= len(generations) <= MAX_SELECTION_GENERATIONS
    ):
        raise RetentionError("selection_invalid")
    seen: set[int] = set()
    for item in generations:
        if not isinstance(item, dict) or set(item) != _GENERATION_KEYS:
            raise RetentionError("selection_invalid")
        generation = item.get("generation")
        if (
            type(generation) is not int
            or not 1 <= generation <= MAX_GENERATION
            or generation in seen
        ):
            raise RetentionError("selection_invalid")
        seen.add(generation)
        if (
            not isinstance(item.get("checkpoint_sha256"), str)
            or _HEX64_RE.fullmatch(item["checkpoint_sha256"]) is None
            or type(item.get("hold")) is not bool
        ):
            raise RetentionError("selection_invalid")
    return value


def _load_selection(name: str) -> _Selection:
    try:
        payload, identity = _files.read_input_with_identity(
            name, verify_stability=True
        )
    except _files.PathUsageError:
        raise RetentionError("usage_error") from None
    except _files.InputUnreadable:
        raise RetentionError("selection_unreadable") from None
    try:
        value = _audit.decode_json(payload)
    except _audit._InvalidJson:
        raise RetentionError("invalid_json") from None
    value = _validate_selection_value(value)
    return _Selection(value, payload, identity)


def _checkpoint_generation(
    generation: int,
    selected: dict[str, Any],
    directory: _Directory,
    *,
    workspace_id: str,
    remaining_files: int,
    remaining_bytes: int,
) -> tuple[dict[str, Any], int]:
    try:
        loaded, measurement = _intake_recovery._load_checkpoint_for_retention(
            directory.path,
            selected["checkpoint_sha256"],
            remaining_files=remaining_files,
            remaining_bytes=remaining_bytes,
        )
    except _intake_recovery.RecoveryError as exc:
        raise RetentionError(exc.code) from None
    if loaded.manifest["workspace_id"] != workspace_id:
        raise RetentionError("checkpoint_workspace_mismatch")
    return (
        {
            "generation": generation,
            "checkpoint_sha256": loaded.sha256,
            "hold": selected["hold"],
            "manifest_bytes": measurement["manifest_bytes"],
            "snapshot_bytes": measurement["snapshot_bytes"],
            "attachment_files": measurement["attachment_files"],
            "attachment_bytes": measurement["attachment_bytes"],
            "logical_bytes": measurement["logical_bytes"],
            "delta_bytes": None,
            "missing_references": loaded.counts["missing_references"],
            "decision": "",
            "reason": "",
        },
        measurement["file_count"],
    )


def _retention_plan(
    root_value: object,
    selection_value: object,
    checkpoint_values: object,
    candidate_value: object | None,
    *,
    preloaded_selection: _Selection | None = None,
) -> tuple[dict[str, Any], bytes, _Selection, _Directory]:
    selection_name = _child_json_name(selection_value)
    candidate_name = (
        None if candidate_value is None else _child_json_name(candidate_value)
    )
    if candidate_name is not None and _files.same_child_name(
        selection_name, candidate_name
    ):
        raise RetentionError("usage_error")

    checkpoint_dirs = _checkpoint_arguments(checkpoint_values)
    root = _directory(root_value)
    _validate_directory_relationships(root, checkpoint_dirs)

    if candidate_name is not None:
        try:
            _files.secure_chdir(root.path)
        except _files.PathUsageError:
            raise RetentionError("usage_error") from None
        _verify_root_identity(root)
        try:
            if _same_selected_file(selection_name, candidate_name):
                raise RetentionError("usage_error")
        except _files.PathUsageError:
            raise RetentionError("usage_error") from None

    try:
        _files.secure_chdir(root.path)
    except _files.PathUsageError:
        raise RetentionError("usage_error") from None
    _verify_root_identity(root)

    selection = (
        _load_selection(selection_name)
        if preloaded_selection is None
        else preloaded_selection
    )
    entries = {
        item["generation"]: item for item in selection.value["generations"]
    }
    if set(entries) != set(checkpoint_dirs):
        raise RetentionError("usage_error")
    if len(entries) > MAX_RETENTION_GENERATIONS:
        raise RetentionError("retention_limit")

    generation_rows: list[dict[str, Any]] = []
    files_used = 0
    bytes_used = 0
    for generation in sorted(entries):
        row, file_count = _checkpoint_generation(
            generation,
            entries[generation],
            checkpoint_dirs[generation],
            workspace_id=selection.value["workspace_id"],
            remaining_files=MAX_RETENTION_FILES - files_used,
            remaining_bytes=MAX_RETENTION_BYTES - bytes_used,
        )
        generation_rows.append(row)
        files_used += file_count
        bytes_used += row["logical_bytes"]

    for index, row in enumerate(generation_rows):
        if index:
            row["delta_bytes"] = (
                row["logical_bytes"] - generation_rows[index - 1]["logical_bytes"]
            )

    distinct_checkpoints = len(
        {row["checkpoint_sha256"] for row in generation_rows}
    )
    blockers: list[str] = []
    if distinct_checkpoints < selection.value["min_keep"]:
        blockers.append("insufficient_distinct_generations")
    if any(row["missing_references"] > 0 for row in generation_rows):
        blockers.append("unresolved_references")
    status = "hold" if blockers else "ready"

    suffix_start = len(generation_rows) - 1
    seen: set[str] = set()
    for index in range(len(generation_rows) - 1, -1, -1):
        seen.add(generation_rows[index]["checkpoint_sha256"])
        if len(seen) >= selection.value["min_keep"]:
            suffix_start = index
            break
    minimum_keep = set(range(suffix_start, len(generation_rows)))
    latest_generation = generation_rows[-1]["generation"]
    for index, row in enumerate(generation_rows):
        if row["generation"] == latest_generation:
            row["decision"], row["reason"] = "retain", "latest_verified"
        elif row["hold"]:
            row["decision"], row["reason"] = "retain", "declared_hold"
        elif status == "hold":
            row["decision"], row["reason"] = "retain", "policy_blocked"
        elif index in minimum_keep:
            row["decision"], row["reason"] = "retain", "minimum_keep"
        else:
            row["decision"], row["reason"] = (
                "cleanup_candidate",
                "outside_minimum",
            )

    retained = [row for row in generation_rows if row["decision"] == "retain"]
    candidates = [
        row for row in generation_rows if row["decision"] == "cleanup_candidate"
    ]
    plan = {
        "workspace_id": selection.value["workspace_id"],
        "selection_sha256": _digest(selection.payload),
        "selection_bytes": len(selection.payload),
        "min_keep": selection.value["min_keep"],
        "latest_verified_generation": latest_generation,
        "status": status,
        "blockers": blockers,
        "generations": generation_rows,
        "summary": {
            "generations": len(generation_rows),
            "distinct_checkpoints": distinct_checkpoints,
            "retained": len(retained),
            "cleanup_candidates": len(candidates),
            "logical_bytes": sum(row["logical_bytes"] for row in generation_rows),
            "retained_bytes": sum(row["logical_bytes"] for row in retained),
            "candidate_bytes": sum(row["logical_bytes"] for row in candidates),
        },
    }
    plan_sha256 = _digest(_json_bytes(plan))
    document = {
        "kind": PLAN_KIND,
        "schema_version": SCHEMA_VERSION,
        "plan": plan,
        "plan_sha256": plan_sha256,
    }
    try:
        payload = _json_bytes(document)
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        raise RetentionError("output_error") from None
    return document, payload, selection, root


def _within_root(
    root_value: object,
    selection_value: object,
    checkpoint_values: object,
    candidate_value: object | None,
    *,
    preloaded_selection: _Selection | None = None,
) -> tuple[dict[str, Any], bytes, _Selection, _Directory]:
    original_directory = os.getcwd()
    try:
        return _retention_plan(
            root_value,
            selection_value,
            checkpoint_values,
            candidate_value,
            preloaded_selection=preloaded_selection,
        )
    finally:
        try:
            os.chdir(original_directory)
        except OSError:
            pass


def _plan_from_selection_bytes(
    root: object,
    selection_name: object,
    selection_payload: bytes,
    selection_identity: os.stat_result,
    checkpoints: object,
) -> tuple[dict[str, Any], bytes]:
    """Build a plan from one already stable-read and validated selection."""

    name = _child_json_name(selection_name)
    if not isinstance(selection_payload, bytes) or len(selection_payload) > _files.MAX_INPUT_BYTES:
        raise RetentionError("selection_unreadable")
    try:
        value = _audit.decode_json(selection_payload)
    except _audit._InvalidJson:
        raise RetentionError("invalid_json") from None
    selected = _Selection(
        _validate_selection_value(value), selection_payload, selection_identity
    )
    document, payload, _, _ = _within_root(
        root,
        name,
        checkpoints,
        None,
        preloaded_selection=selected,
    )
    return document, payload


def plan(
    root: object, selection: object, checkpoints: object
) -> RetentionOutput:
    """Build one deterministic retention plan from explicitly selected inputs."""

    document, payload, _, _ = _within_root(root, selection, checkpoints, None)
    return RetentionOutput(
        payload, 1 if document["plan"]["status"] == "hold" else 0
    )


def verify(
    root: object,
    selection: object,
    checkpoints: object,
    candidate: object,
) -> RetentionOutput:
    """Rebuild the plan and byte-compare one explicitly selected candidate."""

    original_directory = os.getcwd()
    try:
        document, expected, selected, selected_root = _retention_plan(
            root, selection, checkpoints, candidate
        )
        candidate_name = _child_json_name(candidate)
        _verify_root_identity(selected_root)
        try:
            candidate_bytes = _files.read_candidate(
                candidate_name, len(expected), input_stat=selected.identity
            )
        except _files.PathUsageError:
            raise RetentionError("usage_error") from None
        except _files.InputUnreadable:
            raise RetentionError("candidate_unreadable") from None
    finally:
        try:
            os.chdir(original_directory)
        except OSError:
            pass
    if candidate_bytes != expected:
        raise RetentionError("candidate_mismatch")

    receipt = {
        "kind": VERIFICATION_KIND,
        "schema_version": SCHEMA_VERSION,
        "status": "matched",
        "plan_status": document["plan"]["status"],
        "plan_sha256": document["plan_sha256"],
        "candidate_sha256": _digest(expected),
        "candidate_bytes": len(expected),
    }
    try:
        payload = _json_bytes(receipt)
    except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
        raise RetentionError("output_error") from None
    return RetentionOutput(
        payload, 1 if document["plan"]["status"] == "hold" else 0
    )
