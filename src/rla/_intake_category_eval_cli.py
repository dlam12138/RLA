"""Read-only file boundary and CLI execution for P2 category evaluation."""

from __future__ import annotations

import os
from typing import Any

from . import _files, _intake_category_eval as _evaluation
from ._cli import _write_stderr, _write_stdout


class _RootPin:
    """Keep one admitted root fixed for the complete input/output lifecycle."""

    def __init__(self, raw_root: str) -> None:
        self.raw_root = raw_root
        self.old_cwd: str | None = None
        self.directory: _files.DirectoryIdentity | None = None
        self.cwd_stat: os.stat_result | None = None

    def enter(self) -> None:
        self.old_cwd = os.getcwd()
        try:
            self.directory = _files.admit_absolute_directory(self.raw_root)
            _files.secure_chdir(self.directory.path)
            self.cwd_stat = os.stat(".", follow_symlinks=False)
            self.verify()
        except BaseException:
            self.close()
            raise

    def verify(self) -> None:
        if self.directory is None or self.cwd_stat is None:
            raise _files.PathUsageError
        _files.verify_directory_identity(self.directory)
        try:
            current = os.stat(".", follow_symlinks=False)
        except OSError as exc:
            raise _files.PathUsageError from exc
        if not os.path.samestat(self.cwd_stat, current):
            raise _files.PathUsageError

    def close(self) -> None:
        old_cwd = self.old_cwd
        self.old_cwd = None
        if old_cwd is not None:
            try:
                os.chdir(old_cwd)
            except OSError:
                pass


def _selected_names(args: Any) -> list[tuple[str, str]]:
    roles = [("rules", args.rules), ("benchmark", args.benchmark)]
    if args.category_eval_action == "verify":
        roles.append(("candidate", args.candidate))

    names: list[tuple[str, str]] = []
    for role, name in roles:
        try:
            _files.validate_child_name(name)
        except _files.PathUsageError:
            raise
        if not name.casefold().endswith(".json"):
            raise _files.PathUsageError
        names.append((role, name))
    for index, (_, name) in enumerate(names):
        if any(_files.same_child_name(name, prior) for _, prior in names[:index]):
            raise _files.PathUsageError
    return names


def _lstat_selected(pin: _RootPin, names: list[tuple[str, str]]) -> dict[str, os.stat_result | None]:
    stats: dict[str, os.stat_result | None] = {}
    for role, name in names:
        pin.verify()
        try:
            info = os.lstat(name)
        except (OSError, ValueError):
            info = None
        pin.verify()
        stats[role] = info
    present = [(role, info) for role, info in stats.items() if info is not None]
    for index, (left_role, left_info) in enumerate(present):
        for right_role, right_info in present[index + 1 :]:
            if left_info.st_ino and right_info.st_ino and os.path.samestat(left_info, right_info):
                # Different role names resolving to one physical object are an
                # argument binding error, before any role's content is read.
                raise _files.PathUsageError
    return stats


def _same_entity(left: os.stat_result | None, right: os.stat_result | None) -> bool:
    return bool(
        left is not None
        and right is not None
        and left.st_ino
        and right.st_ino
        and os.path.samestat(left, right)
    )


def _same_snapshot(left: os.stat_result | None, right: os.stat_result | None) -> bool:
    return bool(
        _same_entity(left, right)
        and _files._file_signature(left) == _files._file_signature(right)
    )


def _verify_bindings(
    pin: _RootPin,
    names: list[tuple[str, str]],
    preflight: dict[str, os.stat_result | None],
    opened: dict[str, os.stat_result],
) -> dict[str, os.stat_result | None]:
    current = _lstat_selected(pin, names)
    for role, handle_stat in opened.items():
        if not _same_snapshot(preflight.get(role), handle_stat) or not _same_snapshot(
            handle_stat, current.get(role)
        ):
            raise _evaluation.CategoryEvalError(f"{role}_unreadable")
    return current


def _read_input(
    pin: _RootPin,
    role: str,
    name: str,
    names: list[tuple[str, str]],
    preflight: dict[str, os.stat_result | None],
    opened: dict[str, os.stat_result],
) -> tuple[bytes, os.stat_result]:
    pin.verify()
    current = _verify_bindings(pin, names, preflight, opened)
    current_stat = current.get(role)
    prior_stats = tuple(opened.values())
    if any(_same_entity(current_stat, prior) for prior in prior_stats):
        raise _files.PathUsageError
    if not _same_snapshot(preflight.get(role), current_stat):
        raise _evaluation.CategoryEvalError(f"{role}_unreadable")
    try:
        payload, info = _files.read_input_with_identity(
            name,
            verify_stability=True,
            input_stats=prior_stats,
        )
    except _files.PathUsageError:
        pin.verify()
        raise
    except _files.InputUnreadable as exc:
        pin.verify()
        # A selected role may have been rebound to another selected role
        # after the preflight lstat. Preserve alias priority over unreadable.
        _lstat_selected(pin, names)
        raise _evaluation.CategoryEvalError(f"{role}_unreadable") from exc
    pin.verify()
    if any(_same_entity(info, prior) for prior in prior_stats):
        raise _files.PathUsageError
    final_stats = _lstat_selected(pin, names)
    for other_role, _ in names:
        if other_role != role and _same_entity(info, final_stats.get(other_role)):
            raise _files.PathUsageError
    if not _same_snapshot(preflight.get(role), info) or not _same_snapshot(
        info, final_stats.get(role)
    ):
        raise _evaluation.CategoryEvalError(f"{role}_unreadable")
    _verify_bindings(pin, names, preflight, {**opened, role: info})
    return payload, info


def _read_candidate(
    pin: _RootPin,
    name: str,
    expected: bytes,
    names: list[tuple[str, str]],
    preflight: dict[str, os.stat_result | None],
    opened: dict[str, os.stat_result],
) -> bytes:
    pin.verify()
    _verify_bindings(pin, names, preflight, opened)
    try:
        before = os.lstat(name)
        _lstat_selected(pin, names)
        if any(_same_entity(before, handle_stat) for handle_stat in opened.values()):
            raise _files.PathUsageError
        if not _same_snapshot(preflight.get("candidate"), before):
            raise _evaluation.CategoryEvalError("candidate_unreadable")
        if before.st_size > _evaluation.MAX_INPUT_BYTES:
            raise _evaluation.CategoryEvalError("candidate_unreadable")
        _files._plain_file_stat(before)
        payload, handle_stat = _files._read_child(
            name,
            len(expected) + 1,
            verify_stability=True,
            input_stats=tuple(opened.values()),
        )
        after = os.lstat(name)
        if (
            handle_stat.st_size > _evaluation.MAX_INPUT_BYTES
            or after.st_size > _evaluation.MAX_INPUT_BYTES
            or not os.path.samestat(before, after)
            or _files._file_signature(before) != _files._file_signature(after)
            or not _same_snapshot(before, handle_stat)
            or not _same_snapshot(handle_stat, after)
        ):
            raise _evaluation.CategoryEvalError("candidate_unreadable")
        if len(payload) > _evaluation.MAX_INPUT_BYTES:
            raise _evaluation.CategoryEvalError("candidate_unreadable")
        _verify_bindings(pin, names, preflight, opened)
        if not _same_snapshot(preflight.get("candidate"), after):
            raise _evaluation.CategoryEvalError("candidate_unreadable")
    except _files.PathUsageError:
        pin.verify()
        raise
    except _evaluation.CategoryEvalError:
        pin.verify()
        raise
    except (_files.InputUnreadable, OSError, ValueError) as exc:
        pin.verify()
        _lstat_selected(pin, names)
        raise _evaluation.CategoryEvalError("candidate_unreadable") from exc
    pin.verify()
    return payload


def _deliver_error(pin: _RootPin, code: str, exit_code: int = 3) -> int:
    try:
        pin.verify()
    except _files.PathUsageError:
        code, exit_code = "usage_error", 2
    _write_stderr(code + "\n")
    return exit_code


def _deliver(pin: _RootPin, payload: bytes, exit_code: int) -> int:
    try:
        pin.verify()
    except _files.PathUsageError:
        return _deliver_error(pin, "usage_error", 2)
    try:
        _write_stdout(payload)
    except (OSError, ValueError):
        _write_stderr("output_error\n")
        return 4
    return exit_code


def _execute(pin: _RootPin, args: Any) -> int:
    try:
        names = _selected_names(args)
        preflight = _lstat_selected(pin, names)
        opened: dict[str, os.stat_result] = {}
        rules_bytes, rules_stat = _read_input(
            pin, "rules", args.rules, names, preflight, opened
        )
        opened["rules"] = rules_stat
        rules, rules_sha256 = _evaluation.parse_rules(rules_bytes)
        benchmark_bytes, benchmark_stat = _read_input(
            pin, "benchmark", args.benchmark, names, preflight, opened
        )
        opened["benchmark"] = benchmark_stat
        benchmark, benchmark_sha256, token_count = _evaluation.parse_benchmark(
            benchmark_bytes, rules["category_keys"]
        )
        if benchmark["rules_sha256"] != rules_sha256:
            raise _evaluation.CategoryEvalError("rules_digest_mismatch")
        report, report_bytes = _evaluation.evaluate(
            rules,
            benchmark,
            rules_sha256,
            benchmark_sha256,
            token_count=token_count,
        )

        _verify_bindings(pin, names, preflight, opened)
        if args.category_eval_action == "report":
            exit_code = 0 if report["status"] == "ready" else 1
            return _deliver(pin, report_bytes, exit_code)

        candidate_bytes = _read_candidate(
            pin,
            args.candidate,
            report_bytes,
            names,
            preflight,
            opened,
        )
        if candidate_bytes != report_bytes:
            raise _evaluation.CategoryEvalError("candidate_mismatch")
        receipt = _evaluation.verification_receipt(
            report, report_bytes, len(candidate_bytes)
        )
        exit_code = 0 if report["status"] == "ready" else 1
        return _deliver(pin, receipt, exit_code)
    except _files.PathUsageError:
        return _deliver_error(pin, "usage_error", 2)
    except _evaluation.CategoryEvalError as exc:
        return _deliver_error(pin, exc.code, 3)


def run(args: Any) -> int:
    """Execute one report or verify action using only explicit direct children."""

    pin = _RootPin(args.root)
    try:
        pin.enter()
    except _files.PathUsageError:
        _write_stderr("usage_error\n")
        return 2
    try:
        return _execute(pin, args)
    finally:
        pin.close()
