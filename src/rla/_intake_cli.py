"""Command-line entry point for the P2 recoverable intake workspace.

The public ``python -m rla intake`` command prepares one explicitly selected
local PDF or DOI as a reviewable candidate, freezes one write operation at a
time, records approval of the exact plan digest, applies the plan with a
caller-held request key, and reads the result back. Checkpoints and restores
use the same workspace boundary.

The command never contacts the network and never opens Zotero, Obsidian, a
real Vault, or a real library. It operates only on caller-selected synthetic
workspaces below ordinary local paths. ``init`` reads the selected P1 catalog
and its manifest, not the attachment tree, so the new workspace binds the P1
``workspace_id`` and the exact ``catalog.json`` SHA-256.

Results are one UTF-8 JSON document on stdout with LF and no BOM. Fixed
diagnostics go to stderr. The exit codes are:

``0``  The command completed and delivered its result. For ``scan`` this
       means the stored candidate is ``ready``.
``1``  ``scan`` stored a ``needs_review`` candidate. The JSON status is the
       machine-readable signal; this is not a write failure.
``2``  Command-line usage error, including malformed local path text.
``3``  A fixed workspace, candidate, recovery, or selected-input failure.
       For ``scan`` a stored ``missing`` candidate also returns ``3``; the
       JSON status distinguishes it from an execution failure.
``4``  The result could not be delivered, or a domain operation reported a
       partial effect. ``partial_output_possible`` accompanies the latter.

Domain modules are imported only inside their handlers. This keeps ``python -m
rla`` startup and the P0/P1 commands unchanged, and lets the CLI contract be
tested with a stand-in before the gateway, candidate, and recovery modules are
available. Only exception classes with a string ``code`` attribute defined by
those modules are translated; unexpected exceptions are not hidden.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable

from . import _audit, _workbench_catalog as _catalog
from ._cli import _FixedArgumentParser, _write_stderr, _write_stdout

_VERSION_KINDS = (
    "unknown",
    "preprint",
    "accepted_manuscript",
    "published",
)
_ROLES = ("pdf", "si")
_SCAN_STATUSES = frozenset({"ready", "needs_review", "missing"})
_OUTPUT_CODES = frozenset({"output_error"})
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_RECORD_ID_RE = re.compile(r"[0-9a-f]{32}")
_PACKAGE_RE = re.compile(
    r"pkg-[0-9a-f]{12}-(?:pdf|si)-[0-9a-f]{16}"
)
_MAX_PROJECTED_CONFLICTS = 100
_MAX_REVISION = 2**63 - 1


class _CliUsage(Exception):
    """A parsed argument violates the frozen command syntax."""


class _CliInputError(Exception):
    """One selected local input or the P1 catalog cannot be used."""


def _gateway_module():
    from . import _intake_gateway

    return _intake_gateway


def _candidate_module():
    from . import _intake_candidate

    return _intake_candidate


def _recovery_module():
    from . import _intake_recovery

    return _intake_recovery


def _trigger_module():
    from . import _checkpoint_trigger

    return _checkpoint_trigger


def _retention_module():
    from . import _checkpoint_retention

    return _checkpoint_retention


def _json_bytes(value: Any, *, sort_keys: bool = False) -> bytes:
    # Escape non-ASCII, control, and surrogate code points so a title, DOI, or
    # path cannot write terminal control bytes through stdout.
    text = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=sort_keys,
        indent=2,
        allow_nan=False,
    ) + "\n"
    return text.encode("utf-8")


def _write_document(value: Any, *, sort_keys: bool = False) -> bool:
    try:
        payload = _json_bytes(value, sort_keys=sort_keys)
    except (TypeError, ValueError, RecursionError):
        _write_stderr("output_error\n")
        return False
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        _write_stderr("output_error\n")
        return False
    return True


def _deliver(
    value: Any, status_code: int = 0, *, sort_keys: bool = False
) -> int:
    if not _write_document(value, sort_keys=sort_keys):
        return 4
    return status_code


def _deliver_payload(result: Any) -> int:
    """Deliver one already canonical trigger document unchanged."""

    payload = getattr(result, "payload", None)
    exit_code = getattr(result, "exit_code", None)
    if not isinstance(payload, bytes) or type(exit_code) is not int:
        _write_stderr("output_error\n")
        return 4
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        _write_stderr("output_error\n")
        return 4
    return exit_code


def _fixed_failure(code: str, status_code: int = 3) -> int:
    _write_stderr(f"{code}\n")
    return status_code


def _safe_code(value: Any, fallback: str) -> str:
    if isinstance(value, str) and _CODE_RE.fullmatch(value) is not None:
        return value
    return fallback


def _project_failure_evidence(
    code: str, evidence: Any
) -> dict[str, Any] | None:
    """Return only the bounded evidence shapes safe for public output."""

    if type(evidence) is not dict:
        return None
    if code == "duplicate_conflict":
        if set(evidence) != {"conflicts"}:
            return None
        conflicts = evidence["conflicts"]
        if (
            type(conflicts) is not list
            or not 1 <= len(conflicts) <= _MAX_PROJECTED_CONFLICTS
        ):
            return None
        projected = []
        for item in conflicts:
            if type(item) is not dict or set(item) != {
                "record_id",
                "revision",
            }:
                return None
            record_id = item["record_id"]
            revision = item["revision"]
            if (
                type(record_id) is not str
                or _RECORD_ID_RE.fullmatch(record_id) is None
                or type(revision) is not int
                or not 1 <= revision <= _MAX_REVISION
            ):
                return None
            projected.append(
                {"record_id": record_id, "revision": revision}
            )
        return {"conflicts": projected}
    if code == "restore_failed":
        if set(evidence) != {"reason", "package"}:
            return None
        reason = evidence["reason"]
        package = evidence["package"]
        if (
            type(reason) is not str
            or reason != "package_unclear"
            or type(package) is not str
            or _PACKAGE_RE.fullmatch(package) is None
        ):
            return None
        return {"reason": reason, "package": package}
    return None


def _domain_failure(exc: BaseException, fallback: str) -> int:
    """Translate one gateway or recovery failure to a fixed diagnostic.

    Only duplicate-conflict record identities and a generated unclear restore
    package are projected into a failure document on stdout. Any other
    evidence keeps stdout empty.
    """

    code = _safe_code(getattr(exc, "code", None), fallback)
    partial = bool(getattr(exc, "partial", False))
    evidence = _project_failure_evidence(
        code, getattr(exc, "evidence", None)
    )
    if evidence is not None:
        document = {
            "status": "failed",
            "error": code,
            "partial": partial,
            "evidence": evidence,
        }
        if not _write_document(document):
            return 4
    if partial:
        _write_stderr(f"{code}\npartial_output_possible\n")
        return 4
    if code == "usage_error":
        _write_stderr("usage_error\n")
        return 2
    if code in _OUTPUT_CODES:
        _write_stderr("output_error\n")
        return 4
    _write_stderr(f"{code}\n")
    return 3


def _usage_path(value: str) -> Path:
    try:
        return _catalog._absolute_local_path(value)
    except ValueError as exc:
        raise _CliUsage from exc


def _text(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or "\x00" in value
        or not value.strip()
    ):
        raise _CliUsage
    return value


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    return _text(value)


def _sha256(value: Any) -> str:
    if not isinstance(value, str) or _HEX64_RE.fullmatch(value) is None:
        raise _CliUsage
    return value


def _list_of(value: Any, item_type: type) -> bool:
    return isinstance(value, (list, tuple)) and all(
        isinstance(item, item_type) for item in value
    )


def _run_init(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    catalog_root = _usage_path(args.catalog_workspace)

    try:
        workspace_id = _catalog.open_workspace(catalog_root)
        manifest_payload = _catalog.read_file(
            catalog_root / _catalog.CATALOG_NAME,
            _catalog.MAX_CATALOG_BYTES,
        )
        manifest = _audit.decode_json(manifest_payload)
        _catalog._validate_manifest(manifest, workspace_id)
    except (ValueError, OSError) as exc:
        raise _CliInputError from exc

    categories = [category["name"] for category in manifest["categories"]]
    catalog_source = {
        "workspace_id": workspace_id,
        "catalog_sha256": hashlib.sha256(manifest_payload).hexdigest(),
    }

    module = _gateway_module()
    try:
        result = module.init_workspace(
            root,
            categories,
            catalog_source,
            paused=False,
        )
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_scan(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    pdf = _usage_path(args.pdf) if args.pdf is not None else None
    csl = _usage_path(args.csl) if args.csl is not None else None
    doi = _text(args.doi) if args.doi is not None else None
    if (csl is None) != (args.index is None):
        raise _CliUsage
    if args.index is not None and args.index < 0:
        raise _CliUsage
    edition = _optional_text(args.edition)
    labels = tuple(_text(label) for label in args.category_hint)

    module = _gateway_module()
    try:
        gateway = module.IntakeGateway(root)
        categories = gateway.categories()
        records = gateway.records()
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    if not _list_of(categories, str) or not _list_of(records, dict):
        return _fixed_failure("gateway_error")

    candidate_module = _candidate_module()
    try:
        candidate = candidate_module.scan_candidate(
            pdf=pdf,
            doi=doi,
            csl=csl,
            index=args.index,
            version_kind=args.version,
            edition=edition,
            labels=labels,
            categories=tuple(categories),
            records=tuple(records),
        )
    except (ValueError, OSError) as exc:
        raise _CliInputError from exc
    if not isinstance(candidate, dict):
        return _fixed_failure("candidate_invalid")
    candidate_status = candidate.get("status")
    if candidate_status not in _SCAN_STATUSES:
        return _fixed_failure("candidate_invalid")

    try:
        stored = gateway.store_candidate(candidate)
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    if not isinstance(stored, dict):
        return _fixed_failure("gateway_error")
    stored_status = stored.get("status")
    if stored_status is not None and stored_status not in _SCAN_STATUSES:
        return _fixed_failure("candidate_invalid")

    status = stored_status if stored_status is not None else candidate_status
    if status == "ready":
        return _deliver(stored)
    if status == "needs_review":
        return _deliver(stored, 1)
    return _deliver(stored, 3)


def _run_plan(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    action = args.plan_action
    if action == "create":
        candidate_id = _text(args.candidate)
        target = None
        category = _optional_text(args.category)
        file = None
        role = None
    elif action == "update":
        candidate_id = _text(args.candidate)
        target = _text(args.target)
        category = _optional_text(args.category)
        file = None
        role = None
    else:
        candidate_id = None
        target = _text(args.target)
        category = None
        file = _usage_path(args.file)
        role = args.role

    module = _gateway_module()
    try:
        result = module.IntakeGateway(root).plan(
            action,
            candidate_id=candidate_id,
            target=target,
            category=category,
            file=file,
            role=role,
        )
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_approve(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    plan_id = _text(args.plan)
    plan_sha256 = _sha256(args.approve)

    module = _gateway_module()
    try:
        result = module.IntakeGateway(root).approve(plan_id, plan_sha256)
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_apply(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    plan_id = _text(args.plan)
    request_key = _text(args.request_key)

    module = _gateway_module()
    try:
        result = module.IntakeGateway(root).apply(plan_id, request_key)
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_reconcile(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    plan_id = _text(args.plan)

    module = _gateway_module()
    try:
        result = module.IntakeGateway(root).reconcile(plan_id)
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_status(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)

    module = _gateway_module()
    try:
        result = module.IntakeGateway(root).status()
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_check_compat(args: argparse.Namespace) -> int:
    if args.root is not None:
        root = _usage_path(args.root)
        module = _gateway_module()
        try:
            result = module.IntakeGateway(root).check_compatibility()
        except module.GatewayError as exc:
            code = _safe_code(getattr(exc, "code", None), "state_unavailable")
            if code == "busy":
                return _deliver({"status": "busy"}, 1, sort_keys=True)
            if code not in {
                "state_missing",
                "state_invalid",
                "state_unavailable",
            }:
                code = "state_unavailable"
            return _fixed_failure(code)
        return _deliver(result, sort_keys=True)

    state = _usage_path(args.state)
    module = _trigger_module()
    try:
        result = module.check_compatibility(state)
    except module.TriggerError as exc:
        code = _safe_code(getattr(exc, "code", None), "state_unavailable")
        exit_code = getattr(exc, "exit_code", 3)
        if code == "usage_error" and exit_code == 2:
            return _fixed_failure("usage_error", 2)
        if code == "busy":
            return _deliver({"status": "busy"}, 1)
        if code not in {
            "state_missing",
            "state_invalid",
            "state_unavailable",
        }:
            code = "state_unavailable"
        if exit_code not in {2, 3}:
            exit_code = 3
        return _fixed_failure(code, exit_code)
    return _deliver_payload(result)


def _run_resume(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)

    module = _gateway_module()
    try:
        result = module.IntakeGateway(root).resume()
    except module.GatewayError as exc:
        return _domain_failure(exc, "gateway_error")
    return _deliver(result)


def _run_checkpoint(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    output = _usage_path(args.output)

    module = _recovery_module()
    try:
        result = module.checkpoint(root, output)
    except module.RecoveryError as exc:
        return _domain_failure(exc, "recovery_error")
    return _deliver(result)


def _run_verify_checkpoint(args: argparse.Namespace) -> int:
    checkpoint = _usage_path(args.checkpoint)
    checkpoint_sha256 = _sha256(args.checkpoint_sha256)

    module = _recovery_module()
    try:
        result = module.verify_checkpoint(checkpoint, checkpoint_sha256)
    except module.RecoveryError as exc:
        return _domain_failure(exc, "recovery_error")
    return _deliver(result)


def _run_checkpoint_retention(args: argparse.Namespace) -> int:
    module = _retention_module()
    try:
        if args.retention_action == "plan":
            result = module.plan(args.root, args.selection, args.checkpoint)
        else:
            result = module.verify(
                args.root, args.selection, args.checkpoint, args.candidate
            )
    except module.RetentionError as exc:
        code = _safe_code(getattr(exc, "code", None), "checkpoint_invalid")
        if code == "usage_error":
            return _fixed_failure("usage_error", 2)
        if code == "output_error":
            return _fixed_failure("output_error", 4)
        return _fixed_failure(code)
    return _deliver_payload(result)


def _run_category_eval(args: argparse.Namespace) -> int:
    # Keep the pure evaluator and its file boundary out of every existing
    # intake command's import path.
    from . import _intake_category_eval_cli

    return _intake_category_eval_cli.run(args)


def _run_checkpoint_trigger(args: argparse.Namespace) -> int:
    state = _usage_path(args.state)
    module = _trigger_module()
    try:
        if args.trigger_action == "init":
            result = module.init_trigger(
                state,
                _usage_path(args.checkpoint),
                _sha256(args.checkpoint_sha256),
            )
        elif args.trigger_action == "due":
            result = module.due(
                state, args.start, args.every_seconds, args.slots, args.wake
            )
        else:
            retry_of = (
                None if args.retry_of is None else _sha256(args.retry_of)
            )
            result = module.tick(state, args.slot, retry_of)
    except module.TriggerError as exc:
        code = _safe_code(getattr(exc, "code", None), "trigger_error")
        exit_code = getattr(exc, "exit_code", 3)
        if exit_code not in {2, 3, 4}:
            exit_code = 3
        _write_stderr(f"{code}\n")
        return exit_code
    return _deliver_payload(result)


def _run_restore_plan(args: argparse.Namespace) -> int:
    checkpoint = _usage_path(args.checkpoint)
    checkpoint_sha256 = _sha256(args.checkpoint_sha256)
    root = _usage_path(args.root)

    module = _recovery_module()
    try:
        result = module.plan_restore(checkpoint, checkpoint_sha256, root)
    except module.RecoveryError as exc:
        return _domain_failure(exc, "recovery_error")
    return _deliver(result)


def _run_restore(args: argparse.Namespace) -> int:
    root = _usage_path(args.root)
    plan_sha256 = _sha256(args.approve)

    module = _recovery_module()
    try:
        result = module.restore(root, plan_sha256)
    except module.RecoveryError as exc:
        return _domain_failure(exc, "recovery_error")
    return _deliver(result)


def _add_root(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        required=True,
        help="existing or new synthetic intake workspace (absolute path)",
    )


def _add_plan_parser(
    commands: argparse._SubParsersAction,
    name: str,
    help_text: str,
) -> argparse.ArgumentParser:
    return commands.add_parser(
        name,
        help=help_text,
        allow_abbrev=False,
        color=False,
    )


class _OnceAction(argparse.Action):
    """Reject repeated scalar options in read-only intake commands."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "option may be specified once")
        setattr(namespace, self.dest, values)


def _build_parser() -> argparse.ArgumentParser:
    parser = _FixedArgumentParser(
        prog="python -m rla intake",
        description=(
            "Prepare reviewable candidates and execute one approved at a time "
            "in an isolated local intake workspace."
        ),
        allow_abbrev=False,
        color=False,
    )
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True
    )

    init = commands.add_parser(
        "init",
        help="create a new intake workspace from one P1 catalog",
        allow_abbrev=False,
        color=False,
    )
    init.add_argument(
        "--root",
        required=True,
        help="new intake workspace root (absolute path)",
    )
    init.add_argument(
        "--catalog-workspace",
        required=True,
        help="existing P1 synthetic workspace (absolute path)",
    )

    scan = commands.add_parser(
        "scan",
        help="analyze one selected PDF or DOI and store a candidate",
        allow_abbrev=False,
        color=False,
    )
    _add_root(scan)
    source = scan.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--pdf",
        help="explicitly selected local PDF (absolute path)",
    )
    source.add_argument(
        "--doi",
        help="DOI text for an offline bibliographic candidate",
    )
    scan.add_argument(
        "--csl",
        help="optional local CSL JSON export (absolute path)",
    )
    scan.add_argument(
        "--index",
        type=int,
        help="zero-based record index in the selected CSL export",
    )
    scan.add_argument(
        "--version",
        choices=_VERSION_KINDS,
        default="unknown",
        help="declared publication version (default: unknown)",
    )
    scan.add_argument(
        "--edition",
        help="optional version edition text",
    )
    scan.add_argument(
        "--category-hint",
        action="append",
        default=[],
        metavar="LABEL",
        help="existing category label to match (repeatable)",
    )

    plan = commands.add_parser(
        "plan",
        help="freeze one create, update, or link-attachment plan",
        allow_abbrev=False,
        color=False,
    )
    _add_root(plan)
    plan_commands = plan.add_subparsers(
        dest="plan_action", metavar="ACTION", required=True
    )

    create = _add_plan_parser(
        plan_commands,
        "create",
        "preview a new record from one stored candidate",
    )
    create.add_argument(
        "--candidate", required=True, help="stored candidate identifier"
    )
    create.add_argument(
        "--category", help="existing category name to assign"
    )

    update = _add_plan_parser(
        plan_commands,
        "update",
        "preview an update to one existing record",
    )
    update.add_argument(
        "--candidate", required=True, help="stored candidate identifier"
    )
    update.add_argument(
        "--target", required=True, help="existing record identifier"
    )
    update.add_argument(
        "--category", help="existing category name to assign"
    )

    link = _add_plan_parser(
        plan_commands,
        "link-attachment",
        "preview one attachment relation for an existing record",
    )
    link.add_argument(
        "--target", required=True, help="existing record identifier"
    )
    link.add_argument(
        "--file", required=True, help="Inbox file to link (absolute path)"
    )
    link.add_argument(
        "--role", required=True, choices=_ROLES, help="attachment role"
    )

    approve = commands.add_parser(
        "approve",
        help="record approval of one frozen plan digest",
        allow_abbrev=False,
        color=False,
    )
    _add_root(approve)
    approve.add_argument("--plan", required=True, help="plan identifier")
    approve.add_argument(
        "--approve", required=True, help="approved plan SHA-256"
    )

    apply = commands.add_parser(
        "apply",
        help="apply one approved plan with a caller request key",
        allow_abbrev=False,
        color=False,
    )
    _add_root(apply)
    apply.add_argument("--plan", required=True, help="plan identifier")
    apply.add_argument(
        "--request-key",
        required=True,
        help="caller-held idempotency key",
    )

    reconcile = commands.add_parser(
        "reconcile",
        help="read back one plan and its actual effect",
        allow_abbrev=False,
        color=False,
    )
    _add_root(reconcile)
    reconcile.add_argument("--plan", required=True, help="plan identifier")

    status = commands.add_parser(
        "status",
        help="read the workspace status",
        allow_abbrev=False,
        color=False,
    )
    _add_root(status)

    check_compat = commands.add_parser(
        "check-compat",
        help="read-only check a P2 workspace or checkpoint trigger ledger",
        allow_abbrev=False,
        color=False,
    )
    compatibility_target = check_compat.add_mutually_exclusive_group(
        required=True
    )
    compatibility_target.add_argument(
        "--root",
        help="existing synthetic intake workspace (absolute path)",
    )
    compatibility_target.add_argument(
        "--state",
        help="existing checkpoint trigger control directory (absolute path)",
    )

    checkpoint = commands.add_parser(
        "checkpoint",
        help="write a portable checkpoint to a new directory",
        allow_abbrev=False,
        color=False,
    )
    _add_root(checkpoint)
    checkpoint.add_argument(
        "--output",
        required=True,
        help="new checkpoint directory (absolute path)",
    )

    verify_checkpoint = commands.add_parser(
        "verify-checkpoint",
        help="read-only verify a portable checkpoint",
        allow_abbrev=False,
        color=False,
    )
    verify_checkpoint.add_argument(
        "--checkpoint",
        required=True,
        help="existing checkpoint directory (absolute path)",
    )
    verify_checkpoint.add_argument(
        "--checkpoint-sha256",
        required=True,
        help="expected checkpoint manifest SHA-256",
    )

    checkpoint_retention = commands.add_parser(
        "checkpoint-retention",
        help="read-only plan or byte-verify multi-generation checkpoint retention",
        allow_abbrev=False,
        color=False,
    )
    retention_commands = checkpoint_retention.add_subparsers(
        dest="retention_action", metavar="ACTION", required=True
    )
    for action, action_help in (
        ("plan", "build a read-only retention plan"),
        ("verify", "byte-verify a saved retention plan"),
    ):
        retention = retention_commands.add_parser(
            action,
            help=action_help,
            allow_abbrev=False,
            color=False,
        )
        retention.add_argument(
            "--root",
            required=True,
            action=_OnceAction,
            help="trusted local directory containing selection and candidate files",
        )
        retention.add_argument(
            "--selection",
            required=True,
            action=_OnceAction,
            help="direct child selection JSON file name",
        )
        retention.add_argument(
            "--checkpoint",
            required=True,
            nargs=2,
            action="append",
            metavar=("GEN", "DIR"),
            help="explicit checkpoint generation and directory (repeatable)",
        )
        if action == "verify":
            retention.add_argument(
                "--candidate",
                required=True,
                action=_OnceAction,
                help="direct child candidate plan JSON file name",
            )

    category_eval = commands.add_parser(
        "category-eval",
        help="read-only evaluate a frozen category rules table",
        allow_abbrev=False,
        color=False,
    )
    category_eval_commands = category_eval.add_subparsers(
        dest="category_eval_action", metavar="ACTION", required=True
    )
    for action, action_help in (
        ("report", "build a held-out offline category evaluation report"),
        ("verify", "byte-verify a saved category evaluation report"),
    ):
        category_eval_action = category_eval_commands.add_parser(
            action,
            help=action_help,
            allow_abbrev=False,
            color=False,
        )
        category_eval_action.add_argument(
            "--root",
            required=True,
            action=_OnceAction,
            help="trusted local directory containing the selected JSON files",
        )
        category_eval_action.add_argument(
            "--rules",
            required=True,
            action=_OnceAction,
            help="direct child category rules JSON file name",
        )
        category_eval_action.add_argument(
            "--benchmark",
            required=True,
            action=_OnceAction,
            help="direct child held-out benchmark JSON file name",
        )
        if action == "verify":
            category_eval_action.add_argument(
                "--candidate",
                required=True,
                action=_OnceAction,
                help="direct child candidate report JSON file name",
            )

    checkpoint_trigger = commands.add_parser(
        "checkpoint-trigger",
        help="run one explicit checkpoint verification trigger",
        allow_abbrev=False,
        color=False,
    )
    trigger_commands = checkpoint_trigger.add_subparsers(
        dest="trigger_action",
        metavar="ACTION",
        required=True,
    )
    trigger_init = trigger_commands.add_parser(
        "init",
        help="bind a checkpoint to a new trigger control directory",
        allow_abbrev=False,
        color=False,
    )
    trigger_init.add_argument(
        "--state",
        required=True,
        help="new trigger control directory (absolute path)",
    )
    trigger_init.add_argument(
        "--checkpoint",
        required=True,
        help="existing verified checkpoint directory (absolute path)",
    )
    trigger_init.add_argument(
        "--checkpoint-sha256",
        required=True,
        help="expected checkpoint manifest SHA-256",
    )
    trigger_tick = trigger_commands.add_parser(
        "tick",
        help="process one explicit UTC trigger slot",
        allow_abbrev=False,
        color=False,
    )
    trigger_tick.add_argument(
        "--state",
        required=True,
        help="existing trigger control directory (absolute path)",
    )
    trigger_tick.add_argument(
        "--slot",
        required=True,
        help="UTC slot in YYYY-MM-DDTHH:MM:SSZ form",
    )
    trigger_tick.add_argument(
        "--retry-of",
        help="failed receipt SHA-256 for the current failed slot",
    )

    trigger_due = trigger_commands.add_parser(
        "due",
        help="process one scheduled wake",
        allow_abbrev=False,
        color=False,
    )
    trigger_due.add_argument(
        "--state", required=True, help="existing trigger control directory"
    )
    trigger_due.add_argument(
        "--start", required=True, help="first slot as UTC whole seconds"
    )
    trigger_due.add_argument(
        "--every-seconds", required=True, type=int, help="slot interval in seconds"
    )
    trigger_due.add_argument(
        "--slots", required=True, type=int, help="number of scheduled slots"
    )
    trigger_due.add_argument(
        "--wake", required=True, help="wake time as UTC whole seconds"
    )

    restore_plan = commands.add_parser(
        "restore-plan",
        help="stage a paused restore plan in a new root",
        allow_abbrev=False,
        color=False,
    )
    restore_plan.add_argument(
        "--checkpoint",
        required=True,
        help="existing checkpoint directory (absolute path)",
    )
    restore_plan.add_argument(
        "--checkpoint-sha256",
        required=True,
        help="approved checkpoint SHA-256",
    )
    restore_plan.add_argument(
        "--root",
        required=True,
        help="new restore workspace root (absolute path)",
    )

    restore = commands.add_parser(
        "restore",
        help="restore one approved checkpoint into the staged root",
        allow_abbrev=False,
        color=False,
    )
    _add_root(restore)
    restore.add_argument(
        "--approve", required=True, help="approved restore plan SHA-256"
    )

    resume = commands.add_parser(
        "resume",
        help="resume the restored workspace queue",
        allow_abbrev=False,
        color=False,
    )
    _add_root(resume)

    return parser


_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "init": _run_init,
    "scan": _run_scan,
    "plan": _run_plan,
    "approve": _run_approve,
    "apply": _run_apply,
    "reconcile": _run_reconcile,
    "status": _run_status,
    "check-compat": _run_check_compat,
    "checkpoint": _run_checkpoint,
    "verify-checkpoint": _run_verify_checkpoint,
    "checkpoint-retention": _run_checkpoint_retention,
    "category-eval": _run_category_eval,
    "checkpoint-trigger": _run_checkpoint_trigger,
    "restore-plan": _run_restore_plan,
    "restore": _run_restore,
    "resume": _run_resume,
}


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        return _HANDLERS[args.command](args)
    except _CliUsage:
        _write_stderr("usage_error\n")
        return 2
    except _CliInputError:
        _write_stderr("input_error\n")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
