"""Contract tests for the ``python -m rla intake`` command.

The gateway, candidate, and recovery modules are implemented independently.
These tests therefore replace those three modules with strict stand-ins while
exercising the real parser, path checks, fixed diagnostics, and JSON delivery
contract. One ``init`` test uses a real P1 synthetic demo workspace, because
that catalog validation belongs to the CLI itself. Every path is a new
temporary local directory; no test reads a real Vault, Zotero library, or
network service.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401  (keeps the shared test path contract explicit)

from rla import __main__ as rla_main
from rla import _cli
from rla import _intake_cli as intake
from rla import _workbench_catalog as catalog

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64
RECORD = {
    "record_id": "r" * 64,
    "revision": 1,
    "fields": {"title": "合成记录"},
    "doi_key": "10.5555/rla.test",
    "version": {"kind": "published", "edition": None},
    "original_pdf_sha256": None,
    "category": "理论与方法",
    "attachments": [],
}


class FakeGatewayError(Exception):
    def __init__(self, code, partial=False, evidence=None):
        super().__init__(code)
        self.code = code
        self.partial = partial
        self.evidence = evidence


class FakeRecoveryError(Exception):
    def __init__(self, code, partial=False, evidence=None):
        super().__init__(code)
        self.code = code
        self.partial = partial
        self.evidence = evidence


class FakeGatewayModule:
    def __init__(
        self,
        *,
        categories=("理论与方法", "实验与证据"),
        records=(RECORD,),
        init_result=None,
    ):
        self.init_result = (
            {"workspace_id": "w" * 32, "paused": False}
            if init_result is None
            else init_result
        )
        self.init_workspace = mock.Mock(return_value=self.init_result)
        self.gateway = mock.Mock()
        self.gateway.categories.return_value = list(categories)
        self.gateway.records.return_value = list(records)
        self.gateway.store_candidate.side_effect = lambda candidate: candidate
        self.gateway.plan.return_value = {
            "plan_id": "p" * 64,
            "plan_sha256": SHA_A,
        }
        self.gateway.approve.return_value = {"status": "approved"}
        self.gateway.apply.return_value = {"status": "complete"}
        self.gateway.reconcile.return_value = {"status": "complete"}
        self.gateway.status.return_value = {"paused": False, "records": 1}
        self.gateway.resume.return_value = {"paused": False}
        self.gateway.check_compatibility.return_value = {
            "kind": "rla_intake_state_check",
            "layout_sha256": "5" * 64,
            "schema_version": 1,
            "status": "compatible",
            "store": "intake",
            "store_id": "w" * 32,
            "store_schema_version": 1,
        }
        self.IntakeGateway = mock.Mock(return_value=self.gateway)
        self.GatewayError = FakeGatewayError

    def module(self):
        return types.SimpleNamespace(
            init_workspace=self.init_workspace,
            IntakeGateway=self.IntakeGateway,
            GatewayError=self.GatewayError,
        )


class FakeCandidateModule:
    def __init__(self, result=None):
        self.result = (
            {
                "candidate_id": "c" * 64,
                "status": "ready",
                "fields": {"title": "合成记录"},
            }
            if result is None
            else result
        )
        self.scan_candidate = mock.Mock(return_value=self.result)

    def module(self):
        return types.SimpleNamespace(scan_candidate=self.scan_candidate)


class FakeRecoveryModule:
    def __init__(self):
        self.checkpoint = mock.Mock(
            return_value={"checkpoint_sha256": SHA_A, "files": 2}
        )
        self.verify_checkpoint = mock.Mock(
            return_value={
                "status": "verified",
                "workspace_id": "w" * 32,
                "checkpoint_schema_version": 1,
                "checkpoint_sha256": SHA_A,
                "counts": {"records": 1, "attachments": 1},
            }
        )
        self.plan_restore = mock.Mock(
            return_value={"plan_sha256": SHA_B, "paused": True}
        )
        self.restore = mock.Mock(return_value={"status": "complete"})
        self.RecoveryError = FakeRecoveryError

    def module(self):
        return types.SimpleNamespace(
            checkpoint=self.checkpoint,
            verify_checkpoint=self.verify_checkpoint,
            plan_restore=self.plan_restore,
            restore=self.restore,
            RecoveryError=self.RecoveryError,
        )


class Result:
    def __init__(self, code, stdout, stderr):
        self.code = code
        self.stdout = stdout
        self.stderr = stderr

    def json(self):
        return json.loads(self.stdout)


class IntakeCliCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(
            prefix="rla-intake-cli-test-"
        )
        self.base = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def write(self, name, data=b"synthetic\n"):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_intake(
        self,
        *argv,
        gateway=None,
        candidate=None,
        recovery=None,
        stdout_error=False,
    ):
        stdout = bytearray()
        stderr = bytearray()

        def write_stdout(payload):
            if stdout_error:
                raise OSError("closed")
            stdout.extend(payload)

        def write_stderr(message):
            stderr.extend(message.encode("utf-8"))

        patches = []
        if gateway is not None:
            patches.append(
                mock.patch.object(
                    intake,
                    "_gateway_module",
                    return_value=gateway.module(),
                )
            )
        if candidate is not None:
            patches.append(
                mock.patch.object(
                    intake,
                    "_candidate_module",
                    return_value=candidate.module(),
                )
            )
        if recovery is not None:
            patches.append(
                mock.patch.object(
                    intake,
                    "_recovery_module",
                    return_value=recovery.module(),
                )
            )
        patches.extend(
            (
                mock.patch.object(intake, "_write_stdout", write_stdout),
                mock.patch.object(intake, "_write_stderr", write_stderr),
                mock.patch.object(_cli, "_write_stdout", write_stdout),
                mock.patch.object(_cli, "_write_stderr", write_stderr),
            )
        )
        for patcher in patches:
            patcher.start()
        try:
            code = intake.main(list(argv))
        finally:
            for patcher in reversed(patches):
                patcher.stop()
        return Result(code, bytes(stdout), bytes(stderr))


class JsonContractTests(IntakeCliCase):
    def test_json_is_utf8_without_bom_or_cr(self):
        payload = intake._json_bytes(
            {"title": "中文", "control": "\x1b", "link": "a\nb"}
        )
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))
        self.assertNotIn("中文".encode("utf-8"), payload)
        self.assertEqual(
            json.loads(payload),
            {"title": "中文", "control": "\x1b", "link": "a\nb"},
        )

    def test_non_serializable_result_is_an_output_error(self):
        result = self.run_intake(
            "status",
            "--root",
            str(self.base / "workspace"),
            gateway=FakeGatewayModule(),
        )
        self.assertEqual(result.code, 0)

        gateway = FakeGatewayModule()
        gateway.gateway.status.return_value = {"bad": object()}
        result = self.run_intake(
            "status",
            "--root",
            str(self.base / "workspace"),
            gateway=gateway,
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(result.stdout, b"")

    def test_stdout_failure_is_an_output_error(self):
        result = self.run_intake(
            "status",
            "--root",
            str(self.base / "workspace"),
            gateway=FakeGatewayModule(),
            stdout_error=True,
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(result.stderr, b"output_error\n")


class HelpAndUsageTests(IntakeCliCase):
    def test_help_lists_every_command(self):
        result = self.run_intake("--help")
        self.assertEqual(result.code, 0)
        self.assertEqual(result.stderr, b"")
        text = result.stdout.decode("utf-8")
        self.assertIn("usage: python -m rla intake", text)
        for command in (
            "init",
            "scan",
            "plan",
            "approve",
            "apply",
            "reconcile",
            "status",
            "check-compat",
            "checkpoint",
            "verify-checkpoint",
            "restore-plan",
            "restore",
            "resume",
        ):
            self.assertIn(command, text)

    def test_unknown_command_is_a_usage_error(self):
        result = self.run_intake("unknown")
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")
        self.assertEqual(result.stdout, b"")

    def test_invalid_choice_does_not_echo_argument_text(self):
        result = self.run_intake(
            "scan",
            "--root",
            str(self.base / "workspace"),
            "--doi",
            "10.5555/rla.test",
            "--version",
            "SECRET-VALUE",
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")
        self.assertNotIn(b"SECRET-VALUE", result.stderr)
        self.assertNotIn(b"SECRET-VALUE", result.stdout)

    def test_plan_root_comes_before_the_action(self):
        result = self.run_intake(
            "plan",
            "create",
            "--candidate",
            "c" * 64,
            "--root",
            str(self.base / "workspace"),
            gateway=FakeGatewayModule(),
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")

    def test_plan_requires_one_action(self):
        result = self.run_intake(
            "plan",
            "--root",
            str(self.base / "workspace"),
            gateway=FakeGatewayModule(),
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")

    def test_check_compat_requires_exactly_one_target(self):
        for argv in (
            ("check-compat",),
            ("check-compat", "--root", "relative-root"),
            ("check-compat", "--state", "relative-state"),
            (
                "check-compat",
                "--root",
                str(self.base / "intake"),
                "--state",
                str(self.base / "trigger"),
            ),
        ):
            with self.subTest(argv=argv):
                result = self.run_intake(*argv)
                self.assertEqual(result.code, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"usage_error\n")

    def test_check_compat_reports_success_busy_and_output_failure(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "check-compat",
            "--root",
            str(self.base / "intake"),
            gateway=gateway,
        )
        self.assertEqual((result.code, result.stderr), (0, b""))
        document = result.json()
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
        self.assertEqual(document["status"], "compatible")
        self.assertEqual(document["store"], "intake")
        self.assertEqual(
            result.stdout, intake._json_bytes(document, sort_keys=True)
        )

        gateway.gateway.check_compatibility.side_effect = FakeGatewayError(
            "busy"
        )
        result = self.run_intake(
            "check-compat",
            "--root",
            str(self.base / "intake"),
            gateway=gateway,
        )
        self.assertEqual((result.code, result.stderr), (1, b""))
        self.assertEqual(result.json(), {"status": "busy"})

        gateway.gateway.check_compatibility.side_effect = None
        result = self.run_intake(
            "check-compat",
            "--root",
            str(self.base / "intake"),
            gateway=gateway,
            stdout_error=True,
        )
        self.assertEqual((result.code, result.stdout), (4, b""))
        self.assertEqual(result.stderr, b"output_error\n")


class InitTests(IntakeCliCase):
    def test_init_binds_the_p1_catalog_without_reading_assets(self):
        catalog_root = self.base / "catalog"
        workspace_id = catalog.init_demo(catalog_root)
        intake_root = self.base / "intake"
        catalog_payload = (catalog_root / catalog.CATALOG_NAME).read_bytes()
        category_names = [
            category["name"]
            for category in json.loads(catalog_payload)["categories"]
        ]
        gateway = FakeGatewayModule(
            init_result={
                "workspace_id": workspace_id,
                "categories": category_names,
                "paused": False,
            }
        )
        read_paths = []
        original_read = catalog.read_file

        def record_read(path, limit):
            read_paths.append(Path(path))
            return original_read(path, limit)

        with mock.patch.object(catalog, "read_file", record_read):
            result = self.run_intake(
                "init",
                "--root",
                str(intake_root),
                "--catalog-workspace",
                str(catalog_root),
                gateway=gateway,
            )

        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.json(), gateway.init_result)
        gateway.init_workspace.assert_called_once_with(
            intake_root,
            category_names,
            {
                "workspace_id": workspace_id,
                "catalog_sha256": hashlib.sha256(catalog_payload).hexdigest(),
            },
            paused=False,
        )
        self.assertTrue(read_paths)
        self.assertTrue(
            all(
                path.name in {catalog.CATALOG_NAME, catalog.MARKER_NAME}
                for path in read_paths
            )
        )
        self.assertFalse(any("Assets" in path.parts for path in read_paths))

    def test_init_rejects_a_missing_catalog_workspace(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "init",
            "--root",
            str(self.base / "intake"),
            "--catalog-workspace",
            str(self.base / "missing"),
            gateway=gateway,
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"input_error\n")
        self.assertEqual(result.stdout, b"")
        gateway.init_workspace.assert_not_called()

    def test_init_rejects_a_malformed_catalog(self):
        catalog_root = self.base / "catalog"
        catalog.init_demo(catalog_root)
        (catalog_root / catalog.CATALOG_NAME).write_bytes(b"{not json")
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "init",
            "--root",
            str(self.base / "intake"),
            "--catalog-workspace",
            str(catalog_root),
            gateway=gateway,
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"input_error\n")
        gateway.init_workspace.assert_not_called()

    def test_init_requires_absolute_paths(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "init",
            "--root",
            "relative-intake",
            "--catalog-workspace",
            str(self.base),
            gateway=gateway,
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")
        gateway.init_workspace.assert_not_called()

    def test_init_propagates_a_gateway_failure(self):
        catalog_root = self.base / "catalog"
        catalog.init_demo(catalog_root)
        gateway = FakeGatewayModule()
        gateway.init_workspace.side_effect = FakeGatewayError(
            "workspace_exists"
        )
        result = self.run_intake(
            "init",
            "--root",
            str(self.base / "intake"),
            "--catalog-workspace",
            str(catalog_root),
            gateway=gateway,
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"workspace_exists\n")


class ScanTests(IntakeCliCase):
    def run_scan(self, *extra, gateway=None, candidate=None, **kwargs):
        return self.run_intake(
            "scan",
            "--root",
            str(self.base / "workspace"),
            *extra,
            gateway=gateway or FakeGatewayModule(),
            candidate=candidate or FakeCandidateModule(),
            **kwargs,
        )

    def test_scan_passes_the_explicit_selection_to_the_candidate(self):
        pdf = self.write("paper.pdf")
        csl = self.write("export.json", b"[]")
        candidate = FakeCandidateModule()
        gateway = FakeGatewayModule()
        result = self.run_scan(
            "--pdf",
            str(pdf),
            "--csl",
            str(csl),
            "--index",
            "2",
            "--version",
            "preprint",
            "--edition",
            "second",
            "--category-hint",
            "理论",
            "--category-hint",
            "方法",
            gateway=gateway,
            candidate=candidate,
        )

        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.json(), candidate.result)
        candidate.scan_candidate.assert_called_once_with(
            pdf=pdf,
            doi=None,
            csl=csl,
            index=2,
            version_kind="preprint",
            edition="second",
            labels=("理论", "方法"),
            categories=("理论与方法", "实验与证据"),
            records=(RECORD,),
        )
        gateway.gateway.store_candidate.assert_called_once_with(
            candidate.result
        )
        gateway.IntakeGateway.assert_called_once_with(self.base / "workspace")

    def test_scan_accepts_a_doi_only_candidate(self):
        candidate = FakeCandidateModule()
        result = self.run_scan(
            "--doi",
            "10.5555/RLA.TEST",
            candidate=candidate,
        )
        self.assertEqual(result.code, 0, result.stderr)
        candidate.scan_candidate.assert_called_once_with(
            pdf=None,
            doi="10.5555/RLA.TEST",
            csl=None,
            index=None,
            version_kind="unknown",
            edition=None,
            labels=(),
            categories=("理论与方法", "实验与证据"),
            records=(RECORD,),
        )

    def test_needs_review_is_stored_and_delivered_with_exit_one(self):
        candidate = FakeCandidateModule(
            {"candidate_id": "c" * 64, "status": "needs_review"}
        )
        gateway = FakeGatewayModule()
        result = self.run_scan(
            "--doi",
            "10.5555/rla.test",
            gateway=gateway,
            candidate=candidate,
        )
        self.assertEqual(result.code, 1)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.json()["status"], "needs_review")
        gateway.gateway.store_candidate.assert_called_once_with(
            candidate.result
        )

    def test_missing_is_stored_without_a_write_success_claim(self):
        candidate = FakeCandidateModule(
            {"candidate_id": "c" * 64, "status": "missing"}
        )
        gateway = FakeGatewayModule()
        result = self.run_scan(
            "--pdf",
            str(self.base / "missing.pdf"),
            gateway=gateway,
            candidate=candidate,
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.json()["status"], "missing")
        self.assertNotIn(b"success", result.stdout)
        self.assertNotIn(b"written", result.stdout)
        gateway.gateway.store_candidate.assert_called_once_with(
            candidate.result
        )

    def test_scan_requires_exactly_one_source(self):
        for extra in (
            (),
            ("--pdf", str(self.base / "a.pdf"), "--doi", "10.1/x"),
        ):
            with self.subTest(extra=extra):
                result = self.run_scan(*extra)
                self.assertEqual(result.code, 2)
                self.assertEqual(result.stderr, b"usage_error\n")

    def test_scan_requires_csl_and_index_together(self):
        csl = self.write("export.json", b"[]")
        for extra in (
            ("--doi", "10.1/x", "--csl", str(csl)),
            ("--doi", "10.1/x", "--index", "0"),
        ):
            with self.subTest(extra=extra):
                result = self.run_scan(*extra)
                self.assertEqual(result.code, 2)
                self.assertEqual(result.stderr, b"usage_error\n")

    def test_scan_rejects_a_negative_index(self):
        csl = self.write("export.json", b"[]")
        result = self.run_scan(
            "--doi", "10.1/x", "--csl", str(csl), "--index", "-1"
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")

    def test_scan_rejects_a_blank_category_hint(self):
        result = self.run_scan("--doi", "10.1/x", "--category-hint", "  ")
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")

    def test_scan_propagates_a_gateway_failure(self):
        gateway = FakeGatewayModule()
        gateway.gateway.records.side_effect = FakeGatewayError(
            "workspace_paused"
        )
        candidate = FakeCandidateModule()
        result = self.run_scan(
            "--doi", "10.1/x", gateway=gateway, candidate=candidate
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"workspace_paused\n")
        candidate.scan_candidate.assert_not_called()

    def test_scan_rejects_a_bad_gateway_projection(self):
        gateway = FakeGatewayModule()
        gateway.gateway.categories.return_value = [1]
        candidate = FakeCandidateModule()
        result = self.run_scan(
            "--doi", "10.1/x", gateway=gateway, candidate=candidate
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"gateway_error\n")
        candidate.scan_candidate.assert_not_called()

    def test_scan_maps_candidate_input_failure_to_exit_three(self):
        candidate = FakeCandidateModule()
        candidate.scan_candidate.side_effect = ValueError("bad input")
        gateway = FakeGatewayModule()
        result = self.run_scan(
            "--doi", "10.1/x", gateway=gateway, candidate=candidate
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"input_error\n")
        gateway.gateway.store_candidate.assert_not_called()

    def test_scan_rejects_an_unknown_candidate_status(self):
        candidate = FakeCandidateModule(
            {"candidate_id": "c" * 64, "status": "bogus"}
        )
        gateway = FakeGatewayModule()
        result = self.run_scan(
            "--doi", "10.1/x", gateway=gateway, candidate=candidate
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"candidate_invalid\n")
        gateway.gateway.store_candidate.assert_not_called()

    def test_scan_propagates_a_store_failure(self):
        gateway = FakeGatewayModule()
        gateway.gateway.store_candidate.side_effect = FakeGatewayError(
            "candidate_conflict"
        )
        result = self.run_scan(
            "--doi", "10.1/x", gateway=gateway
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"candidate_conflict\n")


class PlanTests(IntakeCliCase):
    def run_plan(self, *extra, gateway=None):
        return self.run_intake(
            "plan",
            "--root",
            str(self.base / "workspace"),
            *extra,
            gateway=gateway or FakeGatewayModule(),
        )

    def test_create_plan_delegates_one_operation(self):
        gateway = FakeGatewayModule()
        result = self.run_plan(
            "create",
            "--candidate",
            "c" * 64,
            "--category",
            "理论与方法",
            gateway=gateway,
        )
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(result.json(), gateway.gateway.plan.return_value)
        gateway.gateway.plan.assert_called_once_with(
            "create",
            candidate_id="c" * 64,
            target=None,
            category="理论与方法",
            file=None,
            role=None,
        )

    def test_update_plan_delegates_one_operation(self):
        gateway = FakeGatewayModule()
        result = self.run_plan(
            "update",
            "--candidate",
            "c" * 64,
            "--target",
            RECORD["record_id"],
            gateway=gateway,
        )
        self.assertEqual(result.code, 0, result.stderr)
        gateway.gateway.plan.assert_called_once_with(
            "update",
            candidate_id="c" * 64,
            target=RECORD["record_id"],
            category=None,
            file=None,
            role=None,
        )

    def test_link_attachment_plan_uses_an_absolute_file(self):
        file = self.write("Inbox/si.pdf")
        gateway = FakeGatewayModule()
        result = self.run_plan(
            "link-attachment",
            "--target",
            RECORD["record_id"],
            "--file",
            str(file),
            "--role",
            "si",
            gateway=gateway,
        )
        self.assertEqual(result.code, 0, result.stderr)
        gateway.gateway.plan.assert_called_once_with(
            "link-attachment",
            candidate_id=None,
            target=RECORD["record_id"],
            category=None,
            file=file,
            role="si",
        )

    def test_link_attachment_rejects_an_unknown_role(self):
        file = self.write("Inbox/si.pdf")
        result = self.run_plan(
            "link-attachment",
            "--target",
            RECORD["record_id"],
            "--file",
            str(file),
            "--role",
            "other",
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")

    def test_plan_propagates_a_guard_failure(self):
        gateway = FakeGatewayModule()
        gateway.gateway.plan.side_effect = FakeGatewayError("plan_stale")
        result = self.run_plan(
            "create", "--candidate", "c" * 64, gateway=gateway
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"plan_stale\n")

    def test_plan_maps_gateway_usage_error_to_exit_two(self):
        gateway = FakeGatewayModule()
        gateway.gateway.plan.side_effect = FakeGatewayError("usage_error")
        result = self.run_plan(
            "create", "--candidate", "c" * 64, gateway=gateway
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")


class ExecutionTests(IntakeCliCase):
    def test_approve_delegates_the_exact_digest(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "approve",
            "--root",
            str(self.base / "workspace"),
            "--plan",
            "p" * 64,
            "--approve",
            SHA_A,
            gateway=gateway,
        )
        self.assertEqual(result.code, 0, result.stderr)
        gateway.gateway.approve.assert_called_once_with("p" * 64, SHA_A)
        self.assertEqual(result.json(), {"status": "approved"})

    def test_approve_rejects_a_malformed_digest(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "approve",
            "--root",
            str(self.base / "workspace"),
            "--plan",
            "p" * 64,
            "--approve",
            "not-a-digest",
            gateway=gateway,
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")
        gateway.gateway.approve.assert_not_called()

    def test_apply_delegates_the_request_key(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "apply",
            "--root",
            str(self.base / "workspace"),
            "--plan",
            "p" * 64,
            "--request-key",
            "request-1",
            gateway=gateway,
        )
        self.assertEqual(result.code, 0, result.stderr)
        gateway.gateway.apply.assert_called_once_with("p" * 64, "request-1")
        self.assertEqual(result.json(), {"status": "complete"})

    def test_apply_partial_failure_is_an_output_error(self):
        gateway = FakeGatewayModule()
        gateway.gateway.apply.side_effect = FakeGatewayError(
            "state_error", partial=True
        )
        result = self.run_intake(
            "apply",
            "--root",
            str(self.base / "workspace"),
            "--plan",
            "p" * 64,
            "--request-key",
            "request-1",
            gateway=gateway,
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(
            result.stderr, b"state_error\npartial_output_possible\n"
        )

    def test_reconcile_delegates_the_plan(self):
        gateway = FakeGatewayModule()
        result = self.run_intake(
            "reconcile",
            "--root",
            str(self.base / "workspace"),
            "--plan",
            "p" * 64,
            gateway=gateway,
        )
        self.assertEqual(result.code, 0, result.stderr)
        gateway.gateway.reconcile.assert_called_once_with("p" * 64)

    def test_status_and_resume_delegate(self):
        gateway = FakeGatewayModule()
        status = self.run_intake(
            "status",
            "--root",
            str(self.base / "workspace"),
            gateway=gateway,
        )
        self.assertEqual(status.code, 0, status.stderr)
        self.assertEqual(status.json(), {"paused": False, "records": 1})
        gateway.gateway.status.assert_called_once_with()

        resume = self.run_intake(
            "resume",
            "--root",
            str(self.base / "workspace"),
            gateway=gateway,
        )
        self.assertEqual(resume.code, 0, resume.stderr)
        self.assertEqual(resume.json(), {"paused": False})
        gateway.gateway.resume.assert_called_once_with()

    def test_unknown_gateway_code_is_not_echoed(self):
        gateway = FakeGatewayModule()
        gateway.gateway.status.side_effect = FakeGatewayError(
            "bad code\nwith text"
        )
        result = self.run_intake(
            "status",
            "--root",
            str(self.base / "workspace"),
            gateway=gateway,
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"gateway_error\n")


class RecoveryTests(IntakeCliCase):
    def test_checkpoint_delegates_to_recovery(self):
        recovery = FakeRecoveryModule()
        output = self.base / "checkpoint"
        result = self.run_intake(
            "checkpoint",
            "--root",
            str(self.base / "workspace"),
            "--output",
            str(output),
            recovery=recovery,
        )
        self.assertEqual(result.code, 0, result.stderr)
        recovery.checkpoint.assert_called_once_with(
            self.base / "workspace", output
        )
        self.assertEqual(result.json()["checkpoint_sha256"], SHA_A)

    def test_checkpoint_rejects_a_relative_output(self):
        recovery = FakeRecoveryModule()
        result = self.run_intake(
            "checkpoint",
            "--root",
            str(self.base / "workspace"),
            "--output",
            "relative-checkpoint",
            recovery=recovery,
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")
        recovery.checkpoint.assert_not_called()

    def test_checkpoint_propagates_a_recovery_failure(self):
        recovery = FakeRecoveryModule()
        recovery.checkpoint.side_effect = FakeRecoveryError("output_exists")
        result = self.run_intake(
            "checkpoint",
            "--root",
            str(self.base / "workspace"),
            "--output",
            str(self.base / "checkpoint"),
            recovery=recovery,
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"output_exists\n")

    def test_verify_checkpoint_delegates_the_checkpoint_digest(self):
        recovery = FakeRecoveryModule()
        checkpoint = self.base / "checkpoint"
        result = self.run_intake(
            "verify-checkpoint",
            "--checkpoint",
            str(checkpoint),
            "--checkpoint-sha256",
            SHA_A,
            recovery=recovery,
        )
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        recovery.verify_checkpoint.assert_called_once_with(
            checkpoint, SHA_A
        )
        self.assertEqual(
            result.json(), recovery.verify_checkpoint.return_value
        )

    def test_verify_checkpoint_rejects_invalid_arguments(self):
        recovery = FakeRecoveryModule()
        malformed_digest = self.run_intake(
            "verify-checkpoint",
            "--checkpoint",
            str(self.base / "checkpoint"),
            "--checkpoint-sha256",
            "bad",
            recovery=recovery,
        )
        self.assertEqual(malformed_digest.code, 2)
        self.assertEqual(malformed_digest.stderr, b"usage_error\n")

        relative_path = self.run_intake(
            "verify-checkpoint",
            "--checkpoint",
            "relative-checkpoint",
            "--checkpoint-sha256",
            SHA_A,
            recovery=recovery,
        )
        self.assertEqual(relative_path.code, 2)
        self.assertEqual(relative_path.stderr, b"usage_error\n")
        recovery.verify_checkpoint.assert_not_called()

    def test_verify_checkpoint_reports_fixed_checkpoint_failures(self):
        for code in ("checkpoint_changed", "checkpoint_invalid"):
            with self.subTest(code=code):
                recovery = FakeRecoveryModule()
                recovery.verify_checkpoint.side_effect = FakeRecoveryError(
                    code
                )
                result = self.run_intake(
                    "verify-checkpoint",
                    "--checkpoint",
                    str(self.base / "checkpoint"),
                    "--checkpoint-sha256",
                    SHA_A,
                    recovery=recovery,
                )
                self.assertEqual(result.code, 3)
                self.assertEqual(result.stderr, code.encode() + b"\n")
                self.assertEqual(result.stdout, b"")

    def test_verify_checkpoint_output_failure_is_exit_four(self):
        recovery = FakeRecoveryModule()
        result = self.run_intake(
            "verify-checkpoint",
            "--checkpoint",
            str(self.base / "checkpoint"),
            "--checkpoint-sha256",
            SHA_A,
            recovery=recovery,
            stdout_error=True,
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(result.stderr, b"output_error\n")

    def test_restore_plan_delegates_the_checkpoint_digest_and_new_root(self):
        recovery = FakeRecoveryModule()
        checkpoint = self.base / "checkpoint"
        restored = self.base / "restored"
        result = self.run_intake(
            "restore-plan",
            "--checkpoint",
            str(checkpoint),
            "--checkpoint-sha256",
            SHA_A,
            "--root",
            str(restored),
            recovery=recovery,
        )
        self.assertEqual(result.code, 0, result.stderr)
        recovery.plan_restore.assert_called_once_with(
            checkpoint, SHA_A, restored
        )
        self.assertEqual(result.json()["plan_sha256"], SHA_B)

    def test_restore_plan_rejects_a_malformed_digest(self):
        recovery = FakeRecoveryModule()
        result = self.run_intake(
            "restore-plan",
            "--checkpoint",
            str(self.base / "checkpoint"),
            "--checkpoint-sha256",
            "bad",
            "--root",
            str(self.base / "restored"),
            recovery=recovery,
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")
        recovery.plan_restore.assert_not_called()

    def test_restore_delegates_the_approved_plan(self):
        recovery = FakeRecoveryModule()
        result = self.run_intake(
            "restore",
            "--root",
            str(self.base / "restored"),
            "--approve",
            SHA_B,
            recovery=recovery,
        )
        self.assertEqual(result.code, 0, result.stderr)
        recovery.restore.assert_called_once_with(
            self.base / "restored", SHA_B
        )
        self.assertEqual(result.json(), {"status": "complete"})

    def test_recovery_usage_error_maps_to_exit_two(self):
        recovery = FakeRecoveryModule()
        recovery.restore.side_effect = FakeRecoveryError("usage_error")
        result = self.run_intake(
            "restore",
            "--root",
            str(self.base / "restored"),
            "--approve",
            SHA_B,
            recovery=recovery,
        )
        self.assertEqual(result.code, 2)
        self.assertEqual(result.stderr, b"usage_error\n")


class FailureEvidenceTests(IntakeCliCase):
    RECORD_ID = "1" * 32
    PACKAGE = "pkg-" + "2" * 12 + "-pdf-" + "3" * 16

    def apply_failure(self, error, *, stdout_error=False):
        gateway = FakeGatewayModule()
        gateway.gateway.apply.side_effect = error
        return self.run_intake(
            "apply",
            "--root",
            str(self.base / "workspace"),
            "--plan",
            "p" * 64,
            "--request-key",
            "request-1",
            gateway=gateway,
            stdout_error=stdout_error,
        )

    def restore_failure(self, error, *, stdout_error=False):
        recovery = FakeRecoveryModule()
        recovery.restore.side_effect = error
        return self.run_intake(
            "restore",
            "--root",
            str(self.base / "restored"),
            "--approve",
            SHA_B,
            recovery=recovery,
            stdout_error=stdout_error,
        )

    def test_duplicate_conflict_projects_bounded_record_identity(self):
        result = self.apply_failure(
            FakeGatewayError(
                "duplicate_conflict",
                evidence={
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": 4}
                    ]
                },
            )
        )
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"duplicate_conflict\n")
        self.assertEqual(
            result.json(),
            {
                "status": "failed",
                "error": "duplicate_conflict",
                "partial": False,
                "evidence": {
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": 4}
                    ]
                },
            },
        )

    def test_restore_package_unclear_projects_the_generated_package(self):
        result = self.restore_failure(
            FakeRecoveryError(
                "restore_failed",
                partial=True,
                evidence={
                    "reason": "package_unclear",
                    "package": self.PACKAGE,
                },
            )
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(
            result.stderr, b"restore_failed\npartial_output_possible\n"
        )
        self.assertEqual(
            result.json(),
            {
                "status": "failed",
                "error": "restore_failed",
                "partial": True,
                "evidence": {
                    "reason": "package_unclear",
                    "package": self.PACKAGE,
                },
            },
        )

    def test_failure_without_evidence_keeps_stdout_empty(self):
        result = self.apply_failure(FakeGatewayError("state_error"))
        self.assertEqual(result.code, 3)
        self.assertEqual(result.stderr, b"state_error\n")
        self.assertEqual(result.stdout, b"")

    def test_duplicate_conflict_rejects_unsafe_evidence(self):
        cases = (
            ("opaque object", object()),
            ("raw text", r"C:\private\record"),
            (
                "path record id",
                {
                    "conflicts": [
                        {
                            "record_id": r"C:\private\record",
                            "revision": 1,
                        }
                    ]
                },
            ),
            (
                "uppercase record id",
                {
                    "conflicts": [
                        {"record_id": "A" * 32, "revision": 1}
                    ]
                },
            ),
            (
                "zero revision",
                {
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": 0}
                    ]
                },
            ),
            (
                "boolean revision",
                {
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": True}
                    ]
                },
            ),
            (
                "oversized revision",
                {
                    "conflicts": [
                        {
                            "record_id": self.RECORD_ID,
                            "revision": 2**63,
                        }
                    ]
                },
            ),
            (
                "extra conflict text",
                {
                    "conflicts": [
                        {
                            "record_id": self.RECORD_ID,
                            "revision": 1,
                            "title": "private",
                        }
                    ]
                },
            ),
            (
                "extra evidence text",
                {
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": 1}
                    ],
                    "path": r"C:\private",
                },
            ),
            (
                "oversized list",
                {
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": n + 1}
                        for n in range(101)
                    ]
                },
            ),
        )
        for label, evidence in cases:
            with self.subTest(label):
                result = self.apply_failure(
                    FakeGatewayError(
                        "duplicate_conflict", evidence=evidence
                    )
                )
                self.assertEqual(result.code, 3)
                self.assertEqual(result.stderr, b"duplicate_conflict\n")
                self.assertEqual(result.stdout, b"")

    def test_restore_package_unclear_rejects_unsafe_evidence(self):
        cases = (
            ("opaque object", object()),
            (
                "raw path",
                {
                    "reason": "package_unclear",
                    "package": r"C:\private\package.pdf",
                },
            ),
            (
                "wrong reason",
                {
                    "reason": "target_unclear",
                    "package": self.PACKAGE,
                },
            ),
            (
                "extra evidence text",
                {
                    "reason": "package_unclear",
                    "package": self.PACKAGE,
                    "path": r"C:\private",
                },
            ),
            (
                "bad role",
                {
                    "reason": "package_unclear",
                    "package": "pkg-" + "2" * 12 + "-doc-" + "3" * 16,
                },
            ),
            (
                "uppercase digest",
                {
                    "reason": "package_unclear",
                    "package": "pkg-" + "2" * 12 + "-pdf-" + "A" * 16,
                },
            ),
        )
        for label, evidence in cases:
            with self.subTest(label):
                result = self.restore_failure(
                    FakeRecoveryError(
                        "restore_failed",
                        partial=True,
                        evidence=evidence,
                    )
                )
                self.assertEqual(result.code, 4)
                self.assertEqual(
                    result.stderr,
                    b"restore_failed\npartial_output_possible\n",
                )
                self.assertEqual(result.stdout, b"")

    def test_failure_evidence_stdout_error_is_an_output_error(self):
        result = self.apply_failure(
            FakeGatewayError(
                "duplicate_conflict",
                evidence={
                    "conflicts": [
                        {"record_id": self.RECORD_ID, "revision": 1}
                    ]
                },
            ),
            stdout_error=True,
        )
        self.assertEqual(result.code, 4)
        self.assertEqual(result.stderr, b"output_error\n")
        self.assertEqual(result.stdout, b"")


class DispatchTests(IntakeCliCase):
    def test_public_entry_point_dispatches_intake(self):
        with mock.patch.object(
            intake, "main", return_value=7
        ) as delegated:
            code = rla_main.main(
                ["intake", "status", "--root", str(self.base / "workspace")]
            )
        self.assertEqual(code, 7)
        delegated.assert_called_once_with(
            ["status", "--root", str(self.base / "workspace")]
        )


if __name__ == "__main__":
    unittest.main()
