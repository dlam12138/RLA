"""Offline contract tests for multi-generation checkpoint retention."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401

from rla import _checkpoint_retention as _retention
from rla import _attachment_import as _import
from rla import _intake_cli, _intake_recovery

WORKSPACE = "0123456789abcdef0123456789abcdef"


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


def _selection_payload(generations, min_keep=1, workspace=WORKSPACE):
    return _intake_cli._json_bytes(
        {
            "kind": _retention.SELECTION_KIND,
            "schema_version": 1,
            "workspace_id": workspace,
            "min_keep": min_keep,
            "generations": generations,
        },
        sort_keys=True,
    )


def _member(attachment_id, relation, role, package, name, payload):
    return {
        "attachment_id": attachment_id,
        "relation": relation,
        "role": role,
        "sha256": _digest(payload),
        "bytes": len(payload),
        "package": package,
        "source_name": name,
    }


def _write_checkpoint(
    path: Path,
    *,
    workspace=WORKSPACE,
    categories=(),
    records=(),
    candidates=(),
    payloads=None,
):
    path.mkdir(parents=True)
    (path / "attachments").mkdir()
    snapshot = {
        "workspace_id": workspace,
        "categories": list(categories),
        "catalog_source": {},
        "candidates": copy.deepcopy(list(candidates)),
        "records": copy.deepcopy(list(records)),
        "active_revisions": {},
    }
    normalized = _intake_recovery._normalize_snapshot(snapshot)
    snapshot_payload = _canonical(normalized.value)
    files = [
        {
            "path": "snapshot.json",
            "bytes": len(snapshot_payload),
            "sha256": _digest(snapshot_payload),
        }
    ]
    payloads = {} if payloads is None else dict(payloads)
    for relative in sorted(normalized.payloads):
        data = payloads[relative]
        destination = path.joinpath(*relative.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        files.append(
            {"path": relative, "bytes": len(data), "sha256": _digest(data)}
        )
    files.sort(key=lambda item: item["path"])
    manifest = {
        "kind": _intake_recovery.CHECKPOINT_KIND,
        "schema_version": 1,
        "workspace_id": workspace,
        "snapshot": {
            "path": "snapshot.json",
            "bytes": len(snapshot_payload),
            "sha256": _digest(snapshot_payload),
        },
        "files": files,
        "counts": normalized.counts,
        "sanitized": {"p0_fields": normalized.stripped_p0},
        "candidate_evidence": normalized.evidence,
    }
    (path / "snapshot.json").write_bytes(snapshot_payload)
    manifest_payload = _canonical(manifest)
    (path / "manifest.json").write_bytes(manifest_payload)
    return _digest(manifest_payload), manifest, snapshot_payload


def _tree_bytes(root: Path):
    return sorted(
        (
            item.relative_to(root).as_posix(),
            item.read_bytes(),
        )
        for item in root.rglob("*")
        if item.is_file()
    )


class CheckpointRetentionTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(
            prefix="rla-checkpoint-retention-"
        )
        self.addCleanup(self._temporary.cleanup)
        self.base = Path(self._temporary.name)
        self.root = self.base / "选定输入"
        self.root.mkdir()
        self.checkpoint_root = self.base / "backups"
        self.checkpoint_root.mkdir()

    def _checkpoint(self, generation, **kwargs):
        path = self.checkpoint_root / f"gen-{generation}"
        digest, manifest, snapshot = _write_checkpoint(path, **kwargs)
        return path, digest, manifest, snapshot

    def _selection(self, rows, *, min_keep=1, name="selection.json", workspace=WORKSPACE):
        value = [
            {
                "generation": generation,
                "checkpoint_sha256": sha256,
                "hold": hold,
            }
            for generation, sha256, hold in rows
        ]
        payload = _selection_payload(value, min_keep, workspace)
        (self.root / name).write_bytes(payload)
        return payload

    def _plan(self, rows, *, min_keep=1, selection="selection.json"):
        self._selection(rows, min_keep=min_keep, name=selection)
        return _retention.plan(
            str(self.root),
            selection,
            [
                (
                    str(generation),
                    str(self.checkpoint_root / f"gen-{generation}"),
                )
                for generation, _, _ in rows
            ],
        )

    def test_plan_from_stable_selection_bytes_matches_public_planner(self):
        checkpoint, digest, _, _ = self._checkpoint(1)
        selection = self._selection([(1, digest, False)])
        identity = os.lstat(self.root / "selection.json")
        checkpoints = [("1", str(checkpoint))]

        public = _retention.plan(
            str(self.root), "selection.json", checkpoints
        )
        _, rebuilt = _retention._plan_from_selection_bytes(
            str(self.root),
            "selection.json",
            selection,
            identity,
            checkpoints,
        )

        self.assertEqual(rebuilt, public.payload)

    def test_four_fixed_hand_calculated_objects_match_byte_for_byte(self):
        checkpoints = {}
        for generation, categories in (
            (10, []),
            (20, ["A", "BB"]),
            (30, ["A"]),
        ):
            checkpoints[generation] = self._checkpoint(
                generation, categories=categories
            )
        expected_hashes = {
            10: "fe057eb76584555a599da559512a4332e58754fd8b6600c38b529cfefc0c6940",
            20: "fe8ab84809a2c292e88c88b7db11343d6c75096183a51d687082b8fd989a9d30",
            30: "bbcf4ee1a65cbe2120062a33e4a6864ab529f556ce42024a01907fc5bf54d966",
        }
        self.assertEqual(
            {generation: value[1] for generation, value in checkpoints.items()},
            expected_hashes,
        )
        selection_payload = self._selection(
            [(30, expected_hashes[30], False), (10, expected_hashes[10], False), (20, expected_hashes[20], False)],
            min_keep=2,
        )
        self.assertEqual(len(selection_payload), 624)
        self.assertEqual(
            _digest(selection_payload),
            "6db172010b76ea66ec4a8f24d7b2caf15bec2aa4c8cbe6610404379e2fcd6240",
        )
        selected = [
            (str(generation), str(checkpoints[generation][0]))
            for generation in (30, 10, 20)
        ]
        result = _retention.plan(str(self.root), "selection.json", selected)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(len(result.payload), 2034)
        self.assertEqual(
            _digest(result.payload),
            "e816a03bc08007cba368d1ba5caedc5b2764e30451246339d721d3dd7a208713",
        )
        outer = json.loads(result.payload)
        self.assertEqual(
            set(outer), {"kind", "schema_version", "plan", "plan_sha256"}
        )
        plan = outer["plan"]
        self.assertEqual(
            set(plan),
            {
                "workspace_id",
                "selection_sha256",
                "selection_bytes",
                "min_keep",
                "latest_verified_generation",
                "status",
                "blockers",
                "generations",
                "summary",
            },
        )
        self.assertEqual(len(_intake_cli._json_bytes(plan, sort_keys=True)), 1747)
        self.assertEqual(
            _digest(_intake_cli._json_bytes(plan, sort_keys=True)),
            "b2a5ea9e60b140bc03ce9225aa2aeb69e9e5ee4321f56a61b1cd258c2c2c7977",
        )
        self.assertEqual(outer["plan_sha256"], "b2a5ea9e60b140bc03ce9225aa2aeb69e9e5ee4321f56a61b1cd258c2c2c7977")
        self.assertEqual(
            [
                (
                    row["generation"],
                    row["manifest_bytes"],
                    row["snapshot_bytes"],
                    row["attachment_files"],
                    row["attachment_bytes"],
                    row["logical_bytes"],
                    row["delta_bytes"],
                    row["decision"],
                    row["reason"],
                )
                for row in plan["generations"]
            ],
            [
                (10, 713, 164, 0, 0, 877, None, "cleanup_candidate", "outside_minimum"),
                (20, 713, 185, 0, 0, 898, 21, "retain", "minimum_keep"),
                (30, 713, 175, 0, 0, 888, -10, "retain", "latest_verified"),
            ],
        )
        self.assertTrue(
            all(
                set(row)
                == {
                    "generation",
                    "checkpoint_sha256",
                    "hold",
                    "manifest_bytes",
                    "snapshot_bytes",
                    "attachment_files",
                    "attachment_bytes",
                    "logical_bytes",
                    "delta_bytes",
                    "missing_references",
                    "decision",
                    "reason",
                }
                for row in plan["generations"]
            )
        )
        self.assertEqual(
            plan["summary"],
            {
                "generations": 3,
                "distinct_checkpoints": 3,
                "retained": 2,
                "cleanup_candidates": 1,
                "logical_bytes": 2663,
                "retained_bytes": 1786,
                "candidate_bytes": 877,
            },
        )
        (self.root / "candidate.json").write_bytes(result.payload)
        verified = _retention.verify(
            str(self.root), "selection.json", selected, "candidate.json"
        )
        self.assertEqual(verified.exit_code, 0)
        self.assertEqual(len(verified.payload), 328)
        self.assertEqual(
            _digest(verified.payload),
            "c34e7daf6a31858aa5e3f67c2e6ff0bbad4ccece209532f1b111f5b8fb5713a8",
        )
        receipt = json.loads(verified.payload)
        self.assertEqual(
            set(receipt),
            {
                "kind",
                "schema_version",
                "status",
                "plan_status",
                "plan_sha256",
                "candidate_sha256",
                "candidate_bytes",
            },
        )
        self.assertEqual(receipt["candidate_bytes"], 2034)
        self.assertEqual(
            receipt["candidate_sha256"],
            "e816a03bc08007cba368d1ba5caedc5b2764e30451246339d721d3dd7a208713",
        )

    def test_unicode_workspace_id_is_ascii_escaped(self):
        workspace = "合成工作区"
        checkpoint = self._checkpoint(1, workspace=workspace)
        self._selection([(1, checkpoint[1], False)], workspace=workspace)
        result = _retention.plan(
            str(self.root), "selection.json", [("1", str(checkpoint[0]))]
        )
        self.assertEqual(result.exit_code, 0)
        self.assertIn(b"\\u5408\\u6210\\u5de5\\u4f5c\\u533a", result.payload)
        self.assertNotIn(workspace.encode("utf-8"), result.payload)

    def test_attachment_metrics_count_snapshot_once_and_each_unique_file(self):
        pdf_bytes = b"same synthetic PDF"
        si_bytes = b"same synthetic PDF"
        pdf = _member("pdf-1", "main", "pdf", "paper-pdf", "paper.pdf", pdf_bytes)
        si = _member("si-1", "supplement", "si", "paper-si", "paper-si.pdf", si_bytes)
        records = [
            {"record_id": "record-1", "revision": revision, "attachments": [copy.deepcopy(pdf), copy.deepcopy(si)]}
            for revision in (1, 2)
        ]
        payload_map = {
            _intake_recovery._payload_relative(pdf): pdf_bytes,
            _intake_recovery._payload_relative(si): si_bytes,
        }
        first = self._checkpoint(10, categories=["A"], records=records, payloads=payload_map)
        second = self._checkpoint(30, categories=["B"], records=records, payloads=payload_map)
        selected = [(10, first), (30, second)]
        rows = [(generation, data[1], False) for generation, data in selected]
        result = self._plan(rows, min_keep=1)
        generations = json.loads(result.payload)["plan"]["generations"]
        self.assertEqual([row["generation"] for row in generations], [10, 30])
        for row, data in zip(generations, (first, second)):
            manifest_bytes = len((data[0] / "manifest.json").read_bytes())
            snapshot_bytes = len((data[0] / "snapshot.json").read_bytes())
            self.assertEqual(row["manifest_bytes"], manifest_bytes)
            self.assertEqual(row["snapshot_bytes"], snapshot_bytes)
            self.assertEqual(row["attachment_files"], 2)
            self.assertEqual(row["attachment_bytes"], len(pdf_bytes) + len(si_bytes))
            self.assertEqual(
                row["logical_bytes"],
                manifest_bytes + snapshot_bytes + len(pdf_bytes) + len(si_bytes),
            )

    def test_two_generation_attachment_metrics_match_fixed_byte_truth(self):
        pdf_bytes = b"P" * 601
        si_bytes = b"S" * 603
        pdf = _member(
            "pdf-1", "main", "pdf", "paper-pdf", "paper1234567.pdf", pdf_bytes
        )
        si = _member(
            "si-1", "supplement", "si", "paper-si", "paper-si1234.pdf", si_bytes
        )
        records_by_generation = {
            1: [
                {
                    "record_id": "record-1",
                    "revision": 1,
                    "attachments": [pdf],
                }
            ],
            2: [
                {
                    "record_id": "record-1",
                    "revision": 1,
                    "attachments": [pdf, si],
                }
            ],
        }
        targets = {1: 9542, 2: 11317}
        checkpoints = {}
        for generation, records in records_by_generation.items():
            base_snapshot = {
                "workspace_id": WORKSPACE,
                "categories": ["A"],
                "catalog_source": {},
                "candidates": [],
                "records": copy.deepcopy(records),
                "active_revisions": {},
            }
            base_bytes = _canonical(
                _intake_recovery._normalize_snapshot(base_snapshot).value
            )
            padding = targets[generation] - len(base_bytes)
            self.assertGreaterEqual(padding, 0)
            members = records[0]["attachments"]
            payloads = {
                _intake_recovery._payload_relative(member): (
                    pdf_bytes if member["role"] == "pdf" else si_bytes
                )
                for member in members
            }
            checkpoints[generation] = self._checkpoint(
                generation,
                categories=["A" + "x" * padding],
                records=records,
                payloads=payloads,
            )

        result = self._plan(
            [
                (1, checkpoints[1][1], False),
                (2, checkpoints[2][1], False),
            ],
            min_keep=2,
        )
        self.assertEqual(result.exit_code, 0)
        generations = json.loads(result.payload)["plan"]["generations"]
        self.assertEqual(
            [
                (
                    row["generation"],
                    row["manifest_bytes"],
                    row["snapshot_bytes"],
                    row["attachment_files"],
                    row["attachment_bytes"],
                    row["logical_bytes"],
                    row["delta_bytes"],
                )
                for row in generations
            ],
            [
                (1, 910, 9542, 1, 601, 11053, None),
                (2, 1107, 11317, 2, 1204, 13628, 2575),
            ],
        )

    def test_generation_order_skips_and_signed_zero_positive_negative_deltas(self):
        data = {
            10: self._checkpoint(10, categories=["A"]),
            20: self._checkpoint(20, categories=["A"]),
            30: self._checkpoint(30, categories=["A", "a longer category"]),
            40: self._checkpoint(40, categories=["A"]),
        }
        rows = [(generation, value[1], False) for generation, value in data.items()]
        self._selection(
            [(40, data[40][1], False), (10, data[10][1], False), (30, data[30][1], False), (20, data[20][1], False)],
            min_keep=1,
        )
        result = _retention.plan(
            str(self.root),
            "selection.json",
            [(str(generation), str(value[0])) for generation, value in ((40, data[40]), (20, data[20]), (10, data[10]), (30, data[30]))],
        )
        generations = json.loads(result.payload)["plan"]["generations"]
        self.assertEqual([row["generation"] for row in generations], [10, 20, 30, 40])
        self.assertEqual(generations[1]["delta_bytes"], 0)
        self.assertGreater(generations[2]["delta_bytes"], 0)
        self.assertLess(generations[3]["delta_bytes"], 0)

    def test_duplicate_hash_suffix_keeps_the_whole_contiguous_tail(self):
        data = {
            10: self._checkpoint(10, categories=["Z"]),
            20: self._checkpoint(20, categories=["A"]),
            30: self._checkpoint(30, categories=["B"]),
        }
        fourth = self.checkpoint_root / "gen-40"
        fourth.mkdir()
        import shutil

        shutil.copytree(data[30][0], fourth, dirs_exist_ok=True)
        data[40] = (fourth, data[30][1], data[30][2], None)
        rows = [(generation, value[1], False) for generation, value in data.items()]
        result = self._plan(rows, min_keep=2)
        generations = json.loads(result.payload)["plan"]["generations"]
        self.assertEqual(
            [(row["decision"], row["reason"]) for row in generations],
            [
                ("cleanup_candidate", "outside_minimum"),
                ("retain", "minimum_keep"),
                ("retain", "minimum_keep"),
                ("retain", "latest_verified"),
            ],
        )
        self.assertEqual(
            [row["checkpoint_sha256"] for row in generations][2:],
            [data[30][1], data[30][1]],
        )

    def test_hold_and_ready_without_cleanup_candidates(self):
        first = self._checkpoint(10, categories=["A"])
        second = self._checkpoint(20, categories=["B"])
        result = self._plan([(10, first[1], False), (20, second[1], False)], min_keep=2)
        plan = json.loads(result.payload)["plan"]
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["summary"]["cleanup_candidates"], 0)
        self.assertEqual(
            [(row["decision"], row["reason"]) for row in plan["generations"]],
            [("retain", "minimum_keep"), ("retain", "latest_verified")],
        )

        checkpoints = {
            generation: self._checkpoint(generation, categories=[f"C{generation}"])
            for generation in (110, 120, 130, 140)
        }
        rows = [
            (generation, checkpoints[generation][1], generation == 110)
            for generation in checkpoints
        ]
        held = self._plan(rows, min_keep=2)
        held_rows = json.loads(held.payload)["plan"]["generations"]
        self.assertEqual(held_rows[0]["reason"], "declared_hold")
        self.assertEqual(held_rows[1]["reason"], "outside_minimum")
        self.assertEqual(held_rows[1]["decision"], "cleanup_candidate")

    def test_blockers_are_ordered_and_hold_every_generation(self):
        same_a = self._checkpoint(10, categories=["same"])
        same_b = self._checkpoint(20, categories=["same"])
        missing = [{"candidate_id": "c", "record_id": "missing-record"}]
        missing_a = self._checkpoint(30, categories=["one"], candidates=missing)
        missing_b = self._checkpoint(40, categories=["two"], candidates=missing)
        cases = (
            (
                [(10, same_a[1], False), (20, same_b[1], False)],
                2,
                ["insufficient_distinct_generations"],
            ),
            (
                [(30, missing_a[1], False), (40, missing_b[1], False)],
                1,
                ["unresolved_references"],
            ),
            (
                [
                    (
                        11,
                        _write_checkpoint(
                            self.checkpoint_root / "gen-11",
                            categories=["same"],
                            candidates=missing,
                        )[0],
                        False,
                    ),
                    (
                        21,
                        _write_checkpoint(
                            self.checkpoint_root / "gen-21",
                            categories=["same"],
                            candidates=missing,
                        )[0],
                        False,
                    ),
                ],
                2,
                ["insufficient_distinct_generations", "unresolved_references"],
            ),
        )
        for rows, min_keep, blockers in cases:
            with self.subTest(blockers=blockers):
                result = self._plan(rows, min_keep=min_keep)
                plan = json.loads(result.payload)["plan"]
                self.assertEqual(result.exit_code, 1)
                self.assertEqual(plan["status"], "hold")
                self.assertEqual(plan["blockers"], blockers)
                self.assertEqual(plan["summary"]["cleanup_candidates"], 0)
                self.assertEqual(plan["summary"]["candidate_bytes"], 0)
                self.assertTrue(all(row["decision"] == "retain" for row in plan["generations"]))

    def test_verify_hold_plan_returns_one(self):
        first = self._checkpoint(10, categories=["A"])
        second = self._checkpoint(20, categories=["A"])
        rows = [(10, first[1], False), (20, second[1], False)]
        plan = self._plan(rows, min_keep=2)
        (self.root / "candidate.json").write_bytes(plan.payload)
        verified = _retention.verify(
            str(self.root),
            "selection.json",
            [(str(generation), str(data[0])) for generation, data in ((10, first), (20, second))],
            "candidate.json",
        )
        self.assertEqual(verified.exit_code, 1)
        self.assertEqual(json.loads(verified.payload)["plan_status"], "hold")

    def test_checkpoint_damage_workspace_mismatch_and_layout_failures(self):
        def attempt(path, approved, workspace=WORKSPACE):
            (self.root / "selection.json").write_bytes(
                _selection_payload(
                    [{"generation": 1, "checkpoint_sha256": approved, "hold": False}],
                    workspace=workspace,
                )
            )
            return _retention.plan(
                str(self.root), "selection.json", [("1", str(path))]
            )

        path, digest, manifest, _ = self._checkpoint(1, categories=["A"])
        with self.assertRaises(_retention.RetentionError) as caught:
            attempt(path, "0" * 64)
        self.assertEqual(caught.exception.code, "checkpoint_changed")

        altered = self.checkpoint_root / "same-length-payload"
        import shutil

        shutil.copytree(path, altered)
        snapshot_path = altered / "snapshot.json"
        data = bytearray(snapshot_path.read_bytes())
        data[data.index(ord("A"))] = ord("Z")
        snapshot_path.write_bytes(data)
        with self.assertRaises(_retention.RetentionError) as caught:
            attempt(altered, digest)
        self.assertEqual(caught.exception.code, "checkpoint_invalid")

        extra = self.checkpoint_root / "extra-file"
        shutil.copytree(path, extra)
        (extra / "attachments" / "extra-dir").mkdir()
        # Recompute the directory name from a valid attachment checkpoint in a
        # separate assertion below; a stray top-level file is independently
        # enough to violate the exact layout.
        (extra / "unexpected.txt").write_bytes(b"extra")
        with self.assertRaises(_retention.RetentionError) as caught:
            attempt(extra, digest)
        self.assertEqual(caught.exception.code, "checkpoint_invalid")

        future = self.checkpoint_root / "future-version"
        shutil.copytree(path, future)
        future_manifest = json.loads((future / "manifest.json").read_bytes())
        future_manifest["schema_version"] = 2
        future_bytes = _canonical(future_manifest)
        (future / "manifest.json").write_bytes(future_bytes)
        with self.assertRaises(_retention.RetentionError) as caught:
            attempt(future, _digest(future_bytes))
        self.assertEqual(caught.exception.code, "checkpoint_invalid")

        foreign = self._checkpoint(2, workspace="foreign-workspace", categories=["A"])
        with self.assertRaises(_retention.RetentionError) as caught:
            attempt(foreign[0], foreign[1])
        self.assertEqual(caught.exception.code, "checkpoint_workspace_mismatch")

    def test_missing_member_and_same_length_si_tampering_are_invalid(self):
        pdf_payload = b"synthetic main PDF"
        si_payload = b"synthetic supplement PDF"
        pdf = _member(
            "pdf-1", "main", "pdf", "package-pdf", "paper.pdf", pdf_payload
        )
        si = _member(
            "si-1", "supplement", "si", "package-si", "paper-si.pdf", si_payload
        )
        payloads = {
            _intake_recovery._payload_relative(pdf): pdf_payload,
            _intake_recovery._payload_relative(si): si_payload,
        }
        source, digest, _, _ = self._checkpoint(
            1,
            categories=["A"],
            records=[
                {
                    "record_id": "record-1",
                    "revision": 1,
                    "attachments": [pdf, si],
                }
            ],
            payloads=payloads,
        )

        missing = self.checkpoint_root / "missing-si"
        import shutil

        shutil.copytree(source, missing)
        missing.joinpath(
            *_intake_recovery._payload_relative(si).split("/")
        ).unlink()
        self._selection([(1, digest, False)])
        with self.assertRaises(_retention.RetentionError) as caught:
            _retention.plan(
                str(self.root), "selection.json", [("1", str(missing))]
            )
        self.assertEqual(caught.exception.code, "checkpoint_invalid")

        altered = self.checkpoint_root / "same-length-si"
        shutil.copytree(source, altered)
        si_path = altered.joinpath(
            *_intake_recovery._payload_relative(si).split("/")
        )
        original = si_path.read_bytes()
        tampered = bytes((original[0] ^ 1,)) + original[1:]
        self.assertEqual(len(tampered), len(original))
        si_path.write_bytes(tampered)
        self._selection([(1, digest, False)])
        with self.assertRaises(_retention.RetentionError) as caught:
            _retention.plan(
                str(self.root), "selection.json", [("1", str(altered))]
            )
        self.assertEqual(caught.exception.code, "checkpoint_invalid")

    def test_exact_cumulative_budgets_pass_and_one_below_fails(self):
        first = self._checkpoint(10, categories=["A"])
        second_path = self.checkpoint_root / "gen-20"
        second_path.mkdir()
        import shutil

        shutil.copytree(first[0], second_path, dirs_exist_ok=True)
        rows = [(10, first[1], False), (20, first[1], False)]
        self._selection(rows, min_keep=1)
        checkpoint_pairs = [("10", str(first[0])), ("20", str(second_path))]
        measured = _retention.plan(str(self.root), "selection.json", checkpoint_pairs)
        plan = json.loads(measured.payload)["plan"]
        metrics = plan["generations"]
        files_total = sum(
            1 + len(json.loads((first[0] / "manifest.json").read_bytes())["files"])
            for _ in range(2)
        )
        bytes_total = sum(row["logical_bytes"] for row in metrics)
        with mock.patch.object(_retention, "MAX_RETENTION_FILES", files_total), mock.patch.object(
            _retention, "MAX_RETENTION_BYTES", bytes_total
        ):
            exact = _retention.plan(str(self.root), "selection.json", checkpoint_pairs)
            self.assertEqual(exact.exit_code, 0)
        with mock.patch.object(_retention, "MAX_RETENTION_FILES", files_total - 1):
            with self.assertRaises(_retention.RetentionError) as caught:
                _retention.plan(str(self.root), "selection.json", checkpoint_pairs)
            self.assertEqual(caught.exception.code, "retention_limit")
        with mock.patch.object(_retention, "MAX_RETENTION_BYTES", bytes_total - 1):
            with self.assertRaises(_retention.RetentionError) as caught:
                _retention.plan(str(self.root), "selection.json", checkpoint_pairs)
            self.assertEqual(caught.exception.code, "retention_limit")

        second_snapshot = os.path.normcase(
            os.path.abspath(str(second_path / "snapshot.json"))
        )
        original_read_bytes = _import._read_bytes
        for limit_name, limit in (
            ("MAX_RETENTION_FILES", files_total - 1),
            ("MAX_RETENTION_BYTES", bytes_total - 1),
        ):
            payload_reads = []

            def track_second_snapshot(path, maximum, code):
                normalized = os.path.normcase(os.path.abspath(str(path)))
                if normalized == second_snapshot:
                    payload_reads.append(normalized)
                return original_read_bytes(path, maximum, code)

            with mock.patch.object(_retention, limit_name, limit), mock.patch.object(
                _import, "_read_bytes", side_effect=track_second_snapshot
            ):
                with self.assertRaises(_retention.RetentionError) as caught:
                    _retention.plan(
                        str(self.root), "selection.json", checkpoint_pairs
                    )
                self.assertEqual(caught.exception.code, "retention_limit")
            self.assertEqual(payload_reads, [])

        with mock.patch.object(_retention, "MAX_RETENTION_GENERATIONS", 1):
            with self.assertRaises(_retention.RetentionError) as caught:
                _retention.plan(str(self.root), "selection.json", checkpoint_pairs)
            self.assertEqual(caught.exception.code, "retention_limit")

    def test_misreported_payload_length_cannot_bypass_byte_budget(self):
        attachment_bytes = b"a payload larger than one byte"
        member = _member("pdf", "main", "pdf", "package-pdf", "paper.pdf", attachment_bytes)
        relative = _intake_recovery._payload_relative(member)
        path, digest, manifest, _ = self._checkpoint(
            1,
            categories=["A"],
            records=[{"record_id": "record", "revision": 1, "attachments": [member]}],
            payloads={relative: attachment_bytes},
        )
        manifest_path = path / "manifest.json"
        value = json.loads(manifest_path.read_bytes())
        payload_entry = next(item for item in value["files"] if item["path"] != "snapshot.json")
        payload_entry["bytes"] = 1
        value["files"] = sorted(value["files"], key=lambda item: item["path"])
        raw = _canonical(value)
        manifest_path.write_bytes(raw)
        declared_total = len(raw) + sum(item["bytes"] for item in value["files"])
        (self.root / "selection.json").write_bytes(
            _selection_payload(
                [{"generation": 1, "checkpoint_sha256": _digest(raw), "hold": False}]
            )
        )
        with mock.patch.object(_retention, "MAX_RETENTION_BYTES", declared_total):
            with self.assertRaises(_retention.RetentionError) as caught:
                _retention.plan(str(self.root), "selection.json", [("1", str(path))])
        self.assertEqual(caught.exception.code, "retention_limit")

    def test_read_time_attachment_replacement_is_rejected(self):
        payload = b"original attachment payload"
        member = _member("pdf", "main", "pdf", "package-pdf", "paper.pdf", payload)
        relative = _intake_recovery._payload_relative(member)
        path, digest, _, _ = self._checkpoint(
            1,
            records=[{"record_id": "record", "revision": 1, "attachments": [member]}],
            payloads={relative: payload},
        )
        self._selection([(1, digest, False)])
        target = path.joinpath(*relative.split("/"))
        original_walk = _import._walk
        replaced = False

        def replacing_walk(candidate, **kwargs):
            nonlocal replaced
            if candidate == str(target) and not replaced:
                replacement = target.with_name("replacement.tmp")
                replacement.write_bytes(b"replacement attachment data")
                os.replace(replacement, target)
                replaced = True
            return original_walk(candidate, **kwargs)

        with mock.patch.object(_import, "_walk", side_effect=replacing_walk):
            with self.assertRaises(_retention.RetentionError) as caught:
                _retention.plan(str(self.root), "selection.json", [("1", str(path))])
        self.assertTrue(replaced)
        self.assertEqual(caught.exception.code, "checkpoint_invalid")

    def test_read_only_path_does_not_open_gateway_sqlite_or_write_inputs(self):
        checkpoint = self._checkpoint(1, categories=["A"])
        rows = [(1, checkpoint[1], False)]
        self._selection(rows)
        before_root = _tree_bytes(self.root)
        before_checkpoint = _tree_bytes(checkpoint[0])
        with mock.patch.object(
            _intake_recovery, "_gateway_module", side_effect=AssertionError("gateway opened")
        ), mock.patch("sqlite3.connect", side_effect=AssertionError("SQLite opened")):
            result = _retention.plan(
                str(self.root), "selection.json", [("1", str(checkpoint[0]))]
            )
        self.assertTrue(result.payload)
        self.assertEqual(_tree_bytes(self.root), before_root)
        self.assertEqual(_tree_bytes(checkpoint[0]), before_checkpoint)


if __name__ == "__main__":
    unittest.main()
