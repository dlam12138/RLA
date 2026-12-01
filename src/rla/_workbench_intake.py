"""Authenticated P1 workbench routes for one bound synthetic P2 intake."""

from __future__ import annotations

import hashlib
import os
import copy
from pathlib import Path
from typing import Any

from . import _intake_candidate, _intake_gateway, _workbench_catalog

MAX_INPUT_ENTRIES = 10_000
MAX_INPUT_NAMES = 250
MAX_CATEGORY_HINTS = 64
MAX_HTTP_PLANS = 100


class WorkbenchIntakeError(Exception):
    """A fixed HTTP diagnostic for the optional P2 intake routes."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _fail(status: int, code: str) -> None:
    raise WorkbenchIntakeError(status, code)


def validate_workbench_roots(
    workbench_root: str | os.PathLike[str],
    intake_root: str | os.PathLike[str],
) -> tuple[Path, Path]:
    """Require two existing ordinary directories with disjoint subtrees."""

    try:
        workbench = _workbench_catalog.validate_dir(Path(workbench_root))
        intake = _workbench_catalog.validate_dir(Path(intake_root))
        left = os.path.normcase(os.path.abspath(os.fspath(workbench)))
        right = os.path.normcase(os.path.abspath(os.fspath(intake)))
    except (OSError, TypeError, ValueError):
        raise ValueError("invalid workbench or intake root") from None
    try:
        common = os.path.commonpath((left, right))
    except ValueError:
        common = None
    if common in (left, right):
        raise ValueError("workbench and intake roots must be disjoint")
    return workbench, intake


def _gateway_status(code: str) -> int:
    if code in {
        "candidate_missing",
        "plan_missing",
        "record_missing",
        "attachment_missing",
    }:
        return 404
    if code in {
        "usage_error",
        "candidate_invalid",
        "source_outside_inbox",
        "source_changed",
        "source_unreadable",
        "source_missing",
        "candidate_blocked",
        "category_required",
        "unknown_category",
        "plan_mismatch",
    }:
        return 400
    if code in {
        "busy",
        "state_unavailable",
        "state_error",
        "readback_unverified",
    }:
        return 503
    return 409


def _request_code(
    error: _intake_gateway.GatewayError, *, uncertain: bool = False
) -> WorkbenchIntakeError:
    if error.code == "intent_key_mismatch" and not error.partial:
        status = 409
    else:
        status = 503 if error.partial or uncertain else _gateway_status(error.code)
    return WorkbenchIntakeError(status, error.code)


class WorkbenchIntake:
    """Expose only Inbox-selected candidates and HTTP-admitted create plans."""

    def __init__(
        self,
        workbench_root: str | os.PathLike[str],
        intake_root: str | os.PathLike[str],
        workspace_id: str,
    ) -> None:
        workbench, intake = validate_workbench_roots(
            workbench_root, intake_root
        )
        if (
            not isinstance(workspace_id, str)
            or len(workspace_id) != 32
            or any(character not in "0123456789abcdef" for character in workspace_id)
        ):
            raise ValueError("invalid workbench identity")
        self.workbench_root = workbench
        self.intake_root = intake
        self.workspace_id = workspace_id
        try:
            self.gateway = _intake_gateway.IntakeGateway(
                intake,
                expected_catalog_workspace_id=workspace_id,
            )
            state = self.gateway.workbench_http_intake()
            self.intake_id = state["intake_id"]
            self.gateway.bind_workbench_http_intake(self.intake_id)
        except _intake_gateway.GatewayError as exc:
            raise ValueError(exc.code) from None

    def _route_intake(self, intake_id: str) -> None:
        if intake_id != self.intake_id:
            _fail(404, "not_found")

    def _identity(self) -> dict[str, str]:
        return {
            "workspace_id": self.workspace_id,
            "intake_id": self.intake_id,
        }

    def _snapshot(self) -> dict[str, Any]:
        try:
            state = self.gateway.workbench_http_intake()
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        if state["intake_id"] != self.intake_id:
            _fail(409, "workspace_binding_mismatch")
        return state

    def get(self, route: tuple[str, ...]) -> dict[str, Any]:
        kind = route[0]
        if kind == "intake_root":
            state = self._snapshot()
            return {
                **self._identity(),
                "categories": state["categories"],
                "paused": state["paused"],
                "restore_state": state["restore_state"],
            }
        self._route_intake(route[1])
        if kind == "intake_inputs":
            return {**self._identity(), **self._list_inputs()}
        if kind == "intake_plans":
            return {**self._identity(), **self._list_plans()}
        if kind == "intake_plan":
            return {
                **self._identity(),
                **self._project_plan(self._get_plan(route[2])),
            }
        if kind == "intake_request":
            return {
                **self._identity(),
                **self._get_request(route[2]),
            }
        _fail(404, "not_found")

    def post(
        self,
        route: tuple[str, ...],
        body: dict[str, Any],
        key: str,
        path: str,
        raw_body: bytes,
    ) -> dict[str, Any]:
        self._route_intake(route[1])
        operation = route[0]
        self._require_workspace(body)
        if operation == "intake_scan":
            self._validate_scan_body(body)
            request = self._request_record(
                key, path, raw_body, "scan", None
            )
            return self._execute_claimed(
                request, lambda commit: self._scan(body, commit)
            )
        if operation == "intake_plans_create":
            self._create_plan_arguments(body)
            request = self._request_record(
                key, path, raw_body, "plan.create", None
            )
            return self._execute_claimed(
                request, lambda commit: self._create_plan(body, commit)
            )
        plan_id = route[2]
        plan_sha256 = self._plan_action_arguments(body)
        request = self._request_record(
            key,
            path,
            raw_body,
            operation.removeprefix("intake_"),
            plan_id,
            plan_sha256=plan_sha256,
        )
        return self._execute_claimed(
            request,
            lambda commit: self._plan_action(operation, plan_id, body, key, commit),
        )

    def _require_workspace(self, body: dict[str, Any]) -> None:
        if "workspace_id" not in body or not isinstance(
            body["workspace_id"], str
        ):
            _fail(400, "invalid_request")
        if body["workspace_id"] != self.workspace_id:
            _fail(409, "workspace_mismatch")

    def _request_record(
        self,
        key: str,
        path: str,
        raw_body: bytes,
        operation: str,
        plan_id: str | None,
        *,
        plan_sha256: str | None = None,
    ) -> dict[str, Any]:
        request_digest = hashlib.sha256(
            b"POST\n"
            + operation.encode("ascii")
            + b"\n"
            + path.encode("utf-8")
            + b"\n"
            + hashlib.sha256(raw_body).hexdigest().encode("ascii")
        ).hexdigest()
        return {
            "key": key,
            "method": "POST",
            "path": path,
            "request_sha256": request_digest,
            "workspace_id": self.workspace_id,
            "intake_id": self.intake_id,
            "operation": operation,
            "plan_id": plan_id,
            "plan_sha256": plan_sha256,
        }

    def _execute_claimed(self, request: dict[str, Any], operation):
        try:
            existing = self.gateway.claim_workbench_http_request(request)
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        if existing is not None and existing["state"] == "recorded":
            saved = self.gateway.get_workbench_http_request(request["key"])
            result = self._verified_request_result(request["key"], saved)
            if result is None:
                _fail(503, "readback_unverified")
            if (
                result.get("workspace_id") != self.workspace_id
                or result.get("intake_id") != self.intake_id
            ):
                _fail(409, "state_mismatch")
            return result
        # An in-progress key reaches here only on a new, explicit POST. Each
        # operation then re-enters the P2 transaction, admission, or lease gate.
        try:
            def finish_request(
                conn,
                result,
                meta,
                *,
                plan_id=None,
                verification_required=False,
            ):
                self.gateway.finish_workbench_http_request(
                    conn,
                    request,
                    result,
                    meta,
                    plan_id=plan_id,
                    verification_required=verification_required,
                )

            operation(
                finish_request
            )
            saved = self.gateway.get_workbench_http_request(request["key"])
            result = self._verified_request_result(request["key"], saved)
            if result is not None:
                return result
            if request["operation"] in {"apply", "reconcile"}:
                _fail(503, "readback_unverified")
            _fail(409, "state_mismatch")
        except _intake_gateway.GatewayError as exc:
            try:
                saved = self.gateway.get_workbench_http_request(request["key"])
            except _intake_gateway.GatewayError:
                saved = None
            result = self._verified_request_result(request["key"], saved)
            if result is not None:
                return result
            if request["operation"] in {"scan", "plan.create", "approve"}:
                try:
                    self.gateway.abort_workbench_http_request(request)
                except _intake_gateway.GatewayError:
                    pass
                try:
                    saved = self.gateway.get_workbench_http_request(
                        request["key"]
                    )
                except _intake_gateway.GatewayError:
                    saved = None
                result = self._verified_request_result(
                    request["key"], saved
                )
                if result is not None:
                    return result
            raise _request_code(
                exc,
                uncertain=(
                    request["operation"] in {"apply", "reconcile"}
                ),
            ) from None
        except WorkbenchIntakeError as exc:
            try:
                saved = self.gateway.get_workbench_http_request(
                    request["key"]
                )
            except _intake_gateway.GatewayError:
                saved = None
            result = self._verified_request_result(request["key"], saved)
            if result is not None:
                return result
            if request["operation"] in {"scan", "plan.create", "approve"}:
                try:
                    self.gateway.abort_workbench_http_request(request)
                except _intake_gateway.GatewayError:
                    pass
            if request["operation"] in {"apply", "reconcile"}:
                if exc.status >= 500 or exc.code == "intent_key_mismatch":
                    raise
                raise WorkbenchIntakeError(503, exc.code) from None
            raise

    def _verified_request_result(
        self, key: str, saved: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if (
            not isinstance(saved, dict)
            or saved.get("state") not in {"recorded", "verification_pending"}
            or not isinstance(saved.get("result"), dict)
        ):
            return None
        if saved.get("effect_verification") is True:
            if saved.get("effect_verified") is not True:
                return None
            try:
                self.gateway.confirm_workbench_http_request(key)
                checked = self.gateway.get_workbench_http_request(key)
            except _intake_gateway.GatewayError:
                return None
            if (
                not isinstance(checked, dict)
                or checked.get("state") != "recorded"
                or checked.get("effect_verified") is not True
                or not isinstance(checked.get("result"), dict)
            ):
                return None
            return checked["result"]
        if saved.get("state") != "recorded":
            return None
        return saved["result"]

    def _validate_scan_body(self, body: dict[str, Any]) -> None:
        allowed = {
            "workspace_id",
            "pdf_name",
            "doi",
            "csl_name",
            "index",
            "version",
            "edition",
            "category_hints",
        }
        if set(body) - allowed:
            _fail(400, "invalid_request")
        has_pdf = "pdf_name" in body
        has_doi = "doi" in body
        if has_pdf == has_doi:
            _fail(400, "invalid_request")
        has_csl = "csl_name" in body
        has_index = "index" in body
        if has_csl != has_index:
            _fail(400, "invalid_request")
        if has_pdf:
            self._input_name(body["pdf_name"], ".pdf")
        else:
            doi = body["doi"]
            if (
                not isinstance(doi, str)
                or not 1 <= len(doi) <= _intake_gateway.MAX_DOI_CHARS
                or not doi.strip()
            ):
                _fail(400, "invalid_request")
        if has_csl:
            self._input_name(body["csl_name"], ".json")
            index = body["index"]
            if (
                type(index) is not int
                or not 0 <= index < _intake_candidate._csl_intake.MAX_RECORDS
            ):
                _fail(400, "invalid_request")
        version = body.get("version", "unknown")
        if (
            not isinstance(version, str)
            or version not in _intake_candidate.VERSION_KINDS
        ):
            _fail(400, "invalid_request")
        edition = body.get("edition")
        if edition is not None and (
            not isinstance(edition, str)
            or not 1 <= len(edition) <= _intake_gateway.MAX_EDITION_CHARS
            or not edition.strip()
        ):
            _fail(400, "invalid_request")
        hints = body.get("category_hints", [])
        if (
            not isinstance(hints, list)
            or len(hints) > MAX_CATEGORY_HINTS
            or any(
                not isinstance(hint, str)
                or not 1 <= len(hint) <= _intake_gateway.MAX_NAME_CHARS
                or not hint.strip()
                or _intake_gateway._attachment_import._unpaired_surrogate(hint)
                for hint in hints
            )
        ):
            _fail(400, "invalid_request")

    def _scan(self, body: dict[str, Any], commit) -> dict[str, Any]:
        allowed = {
            "workspace_id",
            "pdf_name",
            "doi",
            "csl_name",
            "index",
            "version",
            "edition",
            "category_hints",
        }
        if set(body) - allowed:
            _fail(400, "invalid_request")
        has_pdf = "pdf_name" in body
        has_doi = "doi" in body
        if has_pdf == has_doi:
            _fail(400, "invalid_request")
        has_csl = "csl_name" in body
        has_index = "index" in body
        if has_csl != has_index:
            _fail(400, "invalid_request")

        pdf_path = None
        doi = None
        if has_pdf:
            name = self._input_name(body["pdf_name"], ".pdf")
            pdf_path = self.intake_root / _intake_gateway.INBOX_DIR / name
        else:
            doi = body["doi"]
            if not isinstance(doi, str) or not 1 <= len(doi) <= _intake_gateway.MAX_DOI_CHARS:
                _fail(400, "invalid_request")

        csl_path = None
        index = None
        if has_csl:
            name = self._input_name(body["csl_name"], ".json")
            index = body["index"]
            if type(index) is not int or not 0 <= index < _intake_candidate._csl_intake.MAX_RECORDS:
                _fail(400, "invalid_request")
            csl_path = self.intake_root / _intake_gateway.INBOX_DIR / name

        version = body.get("version", "unknown")
        if not isinstance(version, str) or version not in _intake_candidate.VERSION_KINDS:
            _fail(400, "invalid_request")
        edition = body.get("edition")
        if edition is not None and (
            not isinstance(edition, str)
            or not 1 <= len(edition) <= _intake_gateway.MAX_EDITION_CHARS
            or not edition.strip()
        ):
            _fail(400, "invalid_request")
        hints = body.get("category_hints", [])
        if (
            not isinstance(hints, list)
            or len(hints) > MAX_CATEGORY_HINTS
            or any(
                not isinstance(hint, str)
                or not 1 <= len(hint) <= _intake_gateway.MAX_NAME_CHARS
                or not hint.strip()
                for hint in hints
            )
        ):
            _fail(400, "invalid_request")

        try:
            context = self.gateway.workbench_http_scan_context()
            candidate = _intake_candidate.scan_candidate(
                pdf=pdf_path,
                doi=doi,
                csl=csl_path,
                index=index,
                version_kind=version,
                edition=edition,
                labels=hints,
                categories=context["categories"],
                records=context["records"],
            )
            stored = self.gateway.store_candidate(
                candidate,
                _http_commit=lambda conn, value, meta: self._commit_candidate(
                    conn, value, meta, commit
                ),
            )
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        except (OSError, ValueError):
            _fail(400, "invalid_input")
        return self._candidate_response(stored)

    def _commit_candidate(self, conn, candidate, meta, commit) -> None:
        review_projection = candidate.get("http_review_projection") is True
        if not review_projection:
            self.gateway.mark_workbench_http_admission(
                conn,
                "candidate",
                candidate["candidate_id"],
                meta,
            )
        gate = self.gateway._workbench_http_candidate_gate(
            conn,
            meta,
            candidate,
            require_admitted=not review_projection,
        )
        reasons = gate["blocking_reasons"]
        response_candidate = gate["candidate"]
        if review_projection:
            response_candidate = copy.deepcopy(gate["candidate"])
            review_reasons = list(response_candidate["review_reasons"])
            reason = (
                "候选标识已存在；本次只返回更新的复核证据，保留原候选"
            )
            if reason not in review_reasons:
                review_reasons.append(reason)
            response_candidate["review_reasons"] = review_reasons
        response = self._candidate_response(
            response_candidate,
            can_freeze=(False if review_projection else gate["can_freeze"]),
            blocking_reasons=reasons,
        )
        response.update(self._identity())
        commit(conn, response, meta)

    def _candidate_response(
        self,
        candidate: dict[str, Any],
        *,
        can_freeze: bool | None = None,
        blocking_reasons: list[str] | None = None,
    ) -> dict[str, Any]:
        if can_freeze is None or blocking_reasons is None:
            try:
                gate = self.gateway.workbench_http_candidate(
                    candidate["candidate_id"]
                )
            except _intake_gateway.GatewayError as exc:
                raise _request_code(exc) from None
            candidate = gate["candidate"]
            can_freeze = gate["can_freeze"]
            blocking_reasons = gate["blocking_reasons"]
        return {
            "candidate_id": candidate["candidate_id"],
            "status": candidate["status"],
            "fields": candidate["fields"],
            "field_differences": candidate["field_differences"],
            "duplicate_candidates": candidate["duplicate_candidates"],
            "category_candidates": candidate["category_candidates"],
            "review_reasons": candidate["review_reasons"],
            "blocking_reasons": list(blocking_reasons),
            "sources": [
                {
                    "kind": source["kind"],
                    "name": Path(source["path"]).name,
                    "bytes": source["bytes"],
                    "sha256": source["sha256"],
                    "status": source["status"],
                }
                for source in candidate["sources"]
            ],
            "can_freeze": bool(can_freeze),
        }

    def _create_plan_arguments(
        self, body: dict[str, Any]
    ) -> tuple[str, str | None]:
        if set(body) != {"workspace_id", "operation", "candidate_id", "category"}:
            _fail(400, "invalid_request")
        candidate_id = body["candidate_id"]
        if (
            not isinstance(candidate_id, str)
            or len(candidate_id) != 64
            or any(character not in "0123456789abcdef" for character in candidate_id)
        ):
            _fail(400, "invalid_request")
        if body["operation"] != "create":
            _fail(400, "invalid_request")
        category = body["category"]
        if category is not None and (
            not isinstance(category, str)
            or not 1 <= len(category) <= _intake_gateway.MAX_NAME_CHARS
        ):
            _fail(400, "invalid_request")
        if category is not None:
            try:
                _intake_gateway._text(
                    category,
                    "usage_error",
                    limit=_intake_gateway.MAX_NAME_CHARS,
                )
            except _intake_gateway.GatewayError:
                _fail(400, "invalid_request")
        return candidate_id, category

    def _create_plan(self, body: dict[str, Any], commit) -> dict[str, Any]:
        candidate_id, category = self._create_plan_arguments(body)

        def finish(conn, result, meta):
            self.gateway.mark_workbench_http_admission(
                conn,
                "plan",
                result["plan_id"],
                meta,
                candidate_id=candidate_id,
            )
            view = self.gateway._workbench_http_plan_view(
                conn, meta, result["plan_id"]
            )
            response = self._project_plan(view)
            response.update(self._identity())
            commit(conn, response, meta, plan_id=result["plan_id"])

        try:
            result = self.gateway.plan(
                "create",
                candidate_id=candidate_id,
                category=category,
                _http_commit=finish,
            )
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        return result

    @staticmethod
    def _plan_action_arguments(body: dict[str, Any]) -> str:
        if set(body) != {"workspace_id", "plan_sha256"}:
            _fail(400, "invalid_request")
        plan_sha = body["plan_sha256"]
        if (
            not isinstance(plan_sha, str)
            or len(plan_sha) != 64
            or any(character not in "0123456789abcdef" for character in plan_sha)
        ):
            _fail(400, "invalid_request")
        return plan_sha

    def _plan_action(self, operation: str, plan_id: str, body: dict[str, Any], key: str, commit) -> dict[str, Any]:
        plan_sha = self._plan_action_arguments(body)

        def finish_approval(conn, result, meta):
            response = {
                **self._identity(),
                "plan_id": plan_id,
                "plan_sha256": result["plan_sha256"],
                "status": result["status"],
                "approval": {
                    "plan_sha256": result["plan_sha256"],
                    "approved_at": result["approved_at"],
                },
            }
            commit(conn, response, meta)

        def finish_execution(conn, result, meta):
            response = self._project_execution(result)
            response.update(self._identity())
            if (
                operation == "intake_reconcile"
                and result.get("status") == "complete"
                and result.get("adopted") is True
            ):
                linked = self.gateway.workbench_http_recovery_apply(
                    conn, plan_id, plan_sha, result, meta
                )
                if linked is not None:
                    original_request, original_result = linked
                    apply_response = self._project_execution(original_result)
                    apply_response["request_key"] = original_request["key"]
                    apply_response.update(self._identity())
                    self.gateway.finish_workbench_http_request(
                        conn,
                        original_request,
                        apply_response,
                        meta,
                        plan_id=plan_id,
                        verification_required=True,
                    )
            commit(
                conn,
                response,
                meta,
                plan_id=plan_id,
                verification_required=(
                    result.get("status") in {"applied", "complete"}
                ),
            )

        try:
            if operation == "intake_approve":
                result = self.gateway.approve(
                    plan_id, plan_sha, _http_commit=finish_approval
                )
                return {
                    **self._identity(),
                    "plan_id": result["plan_id"],
                    "plan_sha256": result["plan_sha256"],
                    "status": result["status"],
                    "approval": {
                        "plan_sha256": result["plan_sha256"],
                        "approved_at": result["approved_at"],
                    },
                }
            if operation == "intake_apply":
                result = self.gateway.apply(
                    plan_id,
                    key,
                    _expected_plan_sha256=plan_sha,
                    _http_commit=finish_execution,
                )
            else:
                result = self.gateway.reconcile(
                    plan_id,
                    _expected_plan_sha256=plan_sha,
                    _http_commit=finish_execution,
                )
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        response = self._project_execution(result)
        response.update(self._identity())
        return response

    def _get_intake_state(self) -> dict[str, Any]:
        return self._snapshot()

    def _list_inputs(self) -> dict[str, Any]:
        self._snapshot()
        inbox = self.intake_root / _intake_gateway.INBOX_DIR
        try:
            inbox = _workbench_catalog.validate_dir(inbox)
            first = self._input_snapshot(inbox)
            second = self._input_snapshot(inbox)
        except (OSError, ValueError):
            _fail(409, "inputs_unavailable")
        if first != second:
            _fail(409, "inputs_changed")
        pdf_entries, csl_entries = second
        truncated = (
            len(pdf_entries) > MAX_INPUT_NAMES
            or len(csl_entries) > MAX_INPUT_NAMES
        )
        return {
            "pdf_names": [
                entry[0] for entry in pdf_entries[:MAX_INPUT_NAMES]
            ],
            "csl_names": [
                entry[0] for entry in csl_entries[:MAX_INPUT_NAMES]
            ],
            "truncated": truncated,
        }

    @staticmethod
    def _input_snapshot(inbox: Path) -> tuple[list[tuple], list[tuple]]:
        found_pdf: list[tuple] = []
        found_csl: list[tuple] = []
        count = 0
        with os.scandir(inbox) as entries:
            for entry in entries:
                count += 1
                if count > MAX_INPUT_ENTRIES:
                    raise ValueError("too many Inbox entries")
                name = entry.name
                folded = name.casefold()
                if not (folded.endswith(".pdf") or folded.endswith(".json")):
                    continue
                try:
                    info = os.lstat(entry.path)
                    _workbench_catalog._plain_file_stat(info)
                except (OSError, ValueError):
                    continue
                signature = (
                    name,
                    int(info.st_dev),
                    int(info.st_ino),
                    int(info.st_size),
                    int(info.st_mtime_ns),
                )
                (found_pdf if folded.endswith(".pdf") else found_csl).append(
                    signature
                )
        found_pdf.sort(key=lambda item: (item[0].casefold(), item[0]))
        found_csl.sort(key=lambda item: (item[0].casefold(), item[0]))
        return found_pdf, found_csl

    @staticmethod
    def _input_name(value: Any, suffix: str) -> str:
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= _intake_gateway.MAX_NAME_CHARS
            or value in {".", ".."}
            or any(character in value for character in "/\\:")
            or any(ord(character) < 32 or ord(character) == 127 for character in value)
            or not value.casefold().endswith(suffix)
        ):
            _fail(400, "invalid_request")
        try:
            _intake_gateway._safe_child(value, "invalid_request")
        except _intake_gateway.GatewayError:
            _fail(400, "invalid_request")
        return value

    def _list_plans(self) -> dict[str, Any]:
        try:
            listed = self.gateway.workbench_http_plans(limit=MAX_HTTP_PLANS)
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        plans = []
        for plan in listed["plans"]:
            projected = self._project_plan(plan)
            plans.append(
                {
                    **self._identity(),
                    "plan_id": projected["plan_id"],
                    "plan_sha256": projected["plan_sha256"],
                    "operation": projected["operation"],
                    "candidate_id": projected["candidate_id"],
                    "record_id": projected["record_id"],
                    "revision_before": projected["revision_before"],
                    "revision_after": projected["revision_after"],
                    "category": projected["category"],
                    "status": projected["status"],
                    "approval": projected["approval"],
                    "execution_status": (
                        None
                        if projected["execution"] is None
                        else projected["execution"].get("status")
                    ),
                }
            )
        return {"plans": plans, "truncated": listed["truncated"]}

    def _get_plan(self, plan_id: str) -> dict[str, Any]:
        try:
            return self.gateway.workbench_http_plan(plan_id)
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None

    def _project_plan(self, plan: dict[str, Any]) -> dict[str, Any]:
        return {
            "plan_id": plan["plan_id"],
            "plan_sha256": plan["plan_sha256"],
            "operation": plan["operation"],
            "candidate_id": plan["candidate_id"],
            "record_id": plan["record_id"],
            "revision_before": plan["revision_before"],
            "revision_after": plan["revision_after"],
            "category": plan["category"],
            "fields_after": plan["fields_after"],
            "changes": plan["changes"],
            "target": self._relative_path(plan["target_path"]),
            "backup": self._relative_path(plan["backup_path"]),
            "status": plan["status"],
            "approval": plan["approval"],
            "execution": (
                None
                if plan["execution"] is None
                else self._project_execution(plan["execution"])
            ),
        }

    def _relative_path(self, value: str | None) -> str | None:
        if value is None:
            return None
        root = os.path.normcase(os.path.abspath(os.fspath(self.intake_root)))
        absolute = os.path.normcase(os.path.abspath(value))
        try:
            if os.path.commonpath((root, absolute)) != root:
                _fail(409, "state_mismatch")
            relative = os.path.relpath(absolute, root)
        except ValueError:
            _fail(409, "state_mismatch")
        parts = relative.replace("\\", "/").split("/")
        if any(part in {"", ".", ".."} for part in parts):
            _fail(409, "state_mismatch")
        return "/".join(parts)

    def _project_execution(self, value: dict[str, Any]) -> dict[str, Any]:
        result = dict(value)
        if "record_path" in result:
            result["record_path"] = self._relative_path(result["record_path"])
        backup = result.get("backup")
        if isinstance(backup, dict):
            safe_backup = dict(backup)
            for name in ("directory", "before", "source", "evidence"):
                if safe_backup.get(name) is not None:
                    safe_backup[name] = self._relative_path(safe_backup[name])
            if isinstance(safe_backup.get("restore"), list):
                safe_backup["restore"] = [
                    self._relative_path(path)
                    for path in safe_backup["restore"]
                ]
            result["backup"] = safe_backup
        nested_result = result.get("result")
        if isinstance(nested_result, dict):
            result["result"] = self._project_execution(nested_result)
        return result

    def _get_request(self, key: str) -> dict[str, Any]:
        try:
            saved = self.gateway.get_workbench_http_request(key)
        except _intake_gateway.GatewayError as exc:
            raise _request_code(exc) from None
        if saved is None:
            return {
                "request_status": "unknown",
                "operation": None,
                "plan_id": None,
                "result": None,
            }
        if (
            saved.get("workspace_id") != self.workspace_id
            or saved.get("intake_id") != self.intake_id
            or saved.get("key") != key
        ):
            _fail(409, "state_mismatch")
        state = saved.get("state")
        effect_pending = (
            saved.get("effect_verification") is True
            and saved.get("effect_verified") is not True
        )
        verification_waiting = (
            state == "verification_pending"
            and saved.get("effect_verified") is not True
        )
        if (
            state == "verification_pending"
            and saved.get("effect_verified") is True
        ):
            state = "recorded"
        if verification_waiting or effect_pending or state == "in_progress":
            plan_id = saved.get("result_plan_id") or saved.get("plan_id")
            plan_status = None
            recovery_action = (
                "verify_effect"
                if verification_waiting or effect_pending
                else "retry_same_request"
            )
            if plan_id is not None:
                try:
                    plan = self.gateway.workbench_http_plan(plan_id)
                    plan_status = plan["status"]
                except _intake_gateway.GatewayError as exc:
                    if exc.code not in {
                        "plan_missing",
                        "plan_not_http_admitted",
                    }:
                        raise _request_code(exc) from None
                if (
                    recovery_action != "verify_effect"
                    and plan_status in {"applying", "partial"}
                ):
                    recovery_action = "reconcile_plan"
                elif (
                    recovery_action != "verify_effect"
                    and plan_status in {"applied", "complete", "unchanged"}
                ):
                    recovery_action = "inspect_plan"
            return {
                "request_status": "in_progress",
                "operation": saved["operation"],
                "plan_id": plan_id,
                "recovery_action": recovery_action,
                "plan_status": plan_status,
                "result": None,
            }
        if state != "recorded":
            _fail(409, "state_mismatch")
        result = saved.get("result")
        if not isinstance(result, dict):
            _fail(409, "state_mismatch")
        return {
            "request_status": "recorded",
            "operation": saved["operation"],
            "plan_id": saved.get("result_plan_id") or saved.get("plan_id"),
            "result": result,
        }
