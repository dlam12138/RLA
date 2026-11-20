#!/usr/bin/env python3
r"""Offline P0-TEST acceptance entry for the RLA root project.

Run with the verified Windows x64 CPython 3.14.10 base interpreter::

    E:\RLA\.tools\cpython-3.14.10\python.exe -I -B E:\RLA\scripts\verify_p0_test.py

The project root is derived from this file, so any working directory works.
Every run creates an exclusive directory under <root>/.tools with the source
snapshot, both venvs, the wheel, logs, and summary. The first failing stage
stops the run. The script is not part of the installed wheel.
"""

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import sysconfig
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

EXPECTED_PYTHON = (3, 14, 10)
LOCK_RELATIVE = Path("requirements") / "build-win-py314.lock"
DEFAULT_WHEELHOUSE = Path(".tools") / "wheelhouse" / "build"
WORK_PREFIX = "verify-p0-test-"
DRIVE_REMOTE = 4
PIP_FLAGS = (
    "-m",
    "pip",
    "--isolated",
    "--disable-pip-version-check",
    "--no-cache-dir",
)


class Failure(Exception):
    """A preflight or stage failure; the message is shown to the user."""


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def configure_streams():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(
                encoding="utf-8", errors="backslashreplace", line_buffering=True
            )


def child_env():
    """Return a sanitized environment copy for every child process.

    PYTHON* and PIP_* variables are removed so the build backend's second-level
    interpreter cannot inherit PYTHONPATH or PYTHONHOME. The parent environment
    is never modified.
    """
    env = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper.startswith(("PYTHON", "PIP_")):
            continue
        if upper in {"VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT", "RLA_TEST_USE_SRC"}:
            continue
        env[key] = value
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PIP_CONFIG_FILE"] = os.devnull
    return env


def venv_python(venv, *args):
    return [str(venv / "Scripts" / "python.exe"), "-I", "-B", "-X", "utf8", *args]


def check_host(root):
    if not sys.flags.isolated:
        raise Failure(
            "must start the base interpreter with -I, for example: "
            "python.exe -I -B scripts/verify_p0_test.py"
        )
    if os.name != "nt" or sys.platform != "win32":
        raise Failure("this entry supports Windows x64 only")
    if sys.implementation.name != "cpython":
        raise Failure("this entry requires CPython")
    if tuple(sys.version_info[:3]) != EXPECTED_PYTHON:
        expected = ".".join(str(part) for part in EXPECTED_PYTHON)
        raise Failure(f"requires CPython {expected}, got {sys.version.split()[0]}")
    platform = sysconfig.get_platform()
    if platform != "win-amd64":
        raise Failure(f"requires the win-amd64 platform, got {platform}")
    if Path(sys.prefix).resolve() != Path(sys.base_prefix).resolve():
        raise Failure("must use the base interpreter, not an existing venv")
    if not sys.executable or not Path(sys.executable).is_file():
        raise Failure("current interpreter executable was not found")
    required = (Path("pyproject.toml"), Path("src") / "rla", Path("tests"), LOCK_RELATIVE)
    for relative in required:
        if not (root / relative).exists():
            raise Failure(f"missing project path: {relative.as_posix()}")


def is_unc_path(path):
    return os.fspath(path).replace("/", "\\").startswith("\\\\")


def drive_type(drive_root):
    return ctypes.windll.kernel32.GetDriveTypeW(
        ctypes.c_wchar_p(str(drive_root))
    )


def require_local_drive(path):
    if is_unc_path(path):
        raise Failure("wheelhouse must be a local directory, not a UNC path")
    drive, _ = os.path.splitdrive(os.fspath(path))
    if drive and drive_type(drive + "\\") == DRIVE_REMOTE:
        raise Failure(
            f"wheelhouse must be on a local drive, not a remote drive: {drive}"
        )


def resolve_wheelhouse(root, raw):
    if raw is None:
        path = root / DEFAULT_WHEELHOUSE
    else:
        if "://" in raw:
            raise Failure("--wheelhouse accepts a local directory, not a URL")
        path = Path(raw)
        require_local_drive(path)
        if not path.is_absolute():
            path = Path.cwd() / path
    require_local_drive(path)
    resolved = path.resolve()
    require_local_drive(resolved)
    if not resolved.is_dir():
        raise Failure(f"wheelhouse directory does not exist: {resolved}")
    return resolved


def create_workdir(root):
    tools = root / ".tools"
    try:
        tools.mkdir(exist_ok=True)
    except OSError as exc:
        raise Failure(f"cannot use .tools directory: {exc}") from exc
    for _ in range(16):
        path = tools / f"{WORK_PREFIX}{utc_stamp()}-{uuid.uuid4().hex[:12]}"
        try:
            path.mkdir()
        except FileExistsError:
            continue
        except OSError as exc:
            raise Failure(f"cannot create work directory: {exc}") from exc
        return path
    raise Failure("cannot create a unique work directory")


def run_command(logs, name, argv, cwd, env):
    """Run one child command, keep its raw logs, and record it in the ledger."""
    command = [str(item) for item in argv]
    stdout_path = logs / f"{name}.stdout.txt"
    stderr_path = logs / f"{name}.stderr.txt"
    print(f"[{name}] $ {subprocess.list2cmdline(command)}")
    started = utc_now()
    begin = time.monotonic()
    error = None
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except OSError as exc:
        code = None
        stdout = b""
        stderr = (
            f"failed to start subprocess: {type(exc).__name__}: {exc}\n"
        ).encode("utf-8")
        error = f"{type(exc).__name__}: {exc}"
    duration = time.monotonic() - begin
    stdout_path.write_bytes(stdout)
    stderr_path.write_bytes(stderr)
    record = {
        "name": name,
        "argv": command,
        "cwd": str(cwd),
        "started_utc": started,
        "duration_seconds": round(duration, 3),
        "exit_code": code,
        "stdout_log": stdout_path.name,
        "stderr_log": stderr_path.name,
    }
    with (logs / "commands.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    shown = code if code is not None else "OSError"
    print(
        f"[{name}] exit {shown} in {duration:.2f}s; "
        f"stdout={stdout_path.name} stderr={stderr_path.name}"
    )
    if code != 0:
        detail = error or f"exit code {code}"
        raise Failure(
            f"{name}: {detail}; see logs/{stdout_path.name} and "
            f"logs/{stderr_path.name}"
        )


def check_sources(root):
    counts = []
    for relative in (Path("src") / "rla", Path("tests")):
        files = sorted(
            path for path in (root / relative).rglob("*.py") if path.is_file()
        )
        if not files:
            raise Failure(f"no Python files under {relative.as_posix()}")
        for path in files:
            try:
                compile(
                    path.read_bytes(),
                    str(path.relative_to(root)),
                    "exec",
                    dont_inherit=True,
                )
            except (OSError, SyntaxError, ValueError) as exc:
                raise Failure(
                    f"static compile failed {path.relative_to(root)}: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
        counts.append(f"{relative.as_posix()}={len(files)}")
    print("compile: " + ", ".join(counts))


def snapshot_sources(root, workdir):
    snapshot = workdir / "snapshot"
    package_dir = snapshot / "src" / "rla"
    package_dir.mkdir(parents=True)
    pyproject_data = (root / "pyproject.toml").read_bytes()
    pyproject_target = snapshot / "pyproject.toml"
    pyproject_target.write_bytes(pyproject_data)
    if pyproject_target.read_bytes() != pyproject_data:
        raise Failure("snapshot byte mismatch: pyproject.toml")
    source_dir = root / "src" / "rla"
    copied = 0
    for path in sorted(source_dir.rglob("*.py")):
        if not path.is_file():
            continue
        relative = path.relative_to(source_dir)
        label = f"src/rla/{relative.as_posix()}"
        if path.is_symlink():
            raise Failure(f"snapshot refuses symlink source: {label}")
        data = path.read_bytes()
        target = package_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if target.read_bytes() != data:
            raise Failure(f"snapshot byte mismatch: {label}")
        copied += 1
    if not copied:
        raise Failure("src/rla has no Python files")
    print(f"snapshot: pyproject.toml + {copied} source files")
    return snapshot


def select_wheel(dist):
    wheels = sorted(dist.glob("rla-*.whl"))
    if len(wheels) != 1:
        raise Failure(f"expected exactly one rla-*.whl in this run, found {len(wheels)}")
    wheel = wheels[0].resolve()
    data = wheel.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    print(f"select-wheel: {wheel.name} {len(data)} bytes sha256={digest}")
    return wheel, len(data), digest


def wheel_modules(wheel):
    try:
        with zipfile.ZipFile(wheel) as archive:
            return {
                name[len("rla/"):]: archive.read(name)
                for name in archive.namelist()
                if name.startswith("rla/") and name.endswith(".py")
            }
    except (OSError, zipfile.BadZipFile) as exc:
        raise Failure(f"cannot read wheel: {type(exc).__name__}: {exc}") from exc


def installed_modules(package_dir):
    if not package_dir.is_dir():
        raise Failure(f"rla package missing from the run venv: {package_dir}")
    return {
        path.relative_to(package_dir).as_posix(): path.read_bytes()
        for path in sorted(package_dir.rglob("*.py"))
        if path.is_file()
    }


def compare_modules(label, expected, actual, expected_label):
    if expected.keys() != actual.keys():
        missing = sorted(expected.keys() - actual.keys())
        extra = sorted(actual.keys() - expected.keys())
        raise Failure(
            f"{label} module set differs from {expected_label}: "
            f"missing {missing}, extra {extra}"
        )
    changed = sorted(name for name in expected if expected[name] != actual[name])
    if changed:
        raise Failure(f"{label} bytes differ from {expected_label}: {changed}")


def verify_install(root, wheel, wheel_sha, site_packages, run_venv, logs, env):
    package_dir = root / "src" / "rla"
    source = {
        path.relative_to(package_dir).as_posix(): path.read_bytes()
        for path in sorted(package_dir.rglob("*.py"))
        if path.is_file()
    }
    compare_modules("wheel", source, wheel_modules(wheel), "root source")
    installed = installed_modules(site_packages / "rla")
    compare_modules("install", source, installed, "root source")

    dist_infos = sorted(site_packages.glob("rla-*.dist-info"))
    if len(dist_infos) != 1:
        raise Failure(
            f"expected exactly one rla dist-info in the run venv, "
            f"found {len(dist_infos)}"
        )
    try:
        direct_url = json.loads(
            (dist_infos[0] / "direct_url.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as exc:
        raise Failure(
            f"cannot read pip direct_url.json: {type(exc).__name__}: {exc}"
        ) from exc
    info = direct_url.get("archive_info") if isinstance(direct_url, dict) else None
    info = info if isinstance(info, dict) else {}
    hashes = info.get("hashes") if isinstance(info.get("hashes"), dict) else {}
    recorded = hashes.get("sha256")
    legacy = info.get("hash")
    if not recorded and isinstance(legacy, str) and legacy.startswith("sha256="):
        recorded = legacy[len("sha256="):]
    if not recorded:
        raise Failure("pip direct_url.json has no sha256 record")
    if recorded.lower() != wheel_sha:
        raise Failure("pip direct_url.json SHA-256 differs from this run's wheel")

    probe = (
        "import os, sys, rla\n"
        "origin = os.path.realpath(rla.__file__)\n"
        "print(origin)\n"
        "ok = origin == os.path.realpath(sys.argv[1]) and "
        "os.path.realpath(sys.prefix) == os.path.realpath(sys.argv[2])\n"
        "raise SystemExit(0 if ok else 1)\n"
    )
    run_command(
        logs,
        "import-probe",
        venv_python(
            run_venv,
            "-c",
            probe,
            str(site_packages / "rla" / "__init__.py"),
            str(run_venv),
        ),
        root,
        env,
    )
    print(
        f"verify: {len(source)} modules match source, wheel, and install; "
        f"wheel sha256 {wheel_sha}"
    )


def main(argv=None):
    configure_streams()
    if os.environ.get("RLA_TEST_USE_SRC") == "1":
        print(
            "ERROR: refusing RLA_TEST_USE_SRC=1; acceptance must use the "
            "wheel installed in this run",
            file=sys.stderr,
        )
        return 1
    parser = argparse.ArgumentParser(
        description=(
            "Offline Windows x64 CPython 3.14.10 acceptance: compile, "
            "snapshot, hash-locked build, install provenance, root tests."
        )
    )
    parser.add_argument(
        "--wheelhouse",
        metavar="DIR",
        help=(
            "local build-dependency wheelhouse; defaults to "
            ".tools/wheelhouse/build under the project root"
        ),
    )
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    try:
        check_host(root)
        wheelhouse = resolve_wheelhouse(root, args.wheelhouse)
        workdir = create_workdir(root)
    except Failure as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    logs = workdir / "logs"
    logs.mkdir()
    env = child_env()
    lock = root / LOCK_RELATIVE
    summary = {
        "status": "failed",
        "started_utc": utc_now(),
        "finished_utc": None,
        "interpreter": sys.executable,
        "python": sys.version.split()[0],
        "root": str(root),
        "wheelhouse": str(wheelhouse),
        "lock": str(lock),
        "workdir": str(workdir),
        "wheel": None,
        "wheel_bytes": None,
        "wheel_sha256": None,
        "run_python": None,
        "failure": None,
        "manifest": "logs/commands.jsonl",
    }
    print(f"preflight: {sys.version.split()[0]} x64; wheelhouse {wheelhouse}")
    try:
        check_sources(root)
        snapshot = snapshot_sources(root, workdir)

        build_venv = workdir / "venv-build"
        run_command(
            logs,
            "build-venv",
            [sys.executable, "-I", "-B", "-m", "venv", str(build_venv)],
            root,
            env,
        )
        run_command(
            logs,
            "install-build-deps",
            venv_python(
                build_venv,
                *PIP_FLAGS,
                "install",
                "--no-index",
                "--find-links",
                str(wheelhouse),
                "--only-binary=:all:",
                "--require-hashes",
                "-r",
                str(lock),
            ),
            root,
            env,
        )
        run_command(
            logs, "check-build-deps", venv_python(build_venv, *PIP_FLAGS, "check"), root, env
        )

        dist = workdir / "dist"
        run_command(
            logs,
            "build-wheel",
            venv_python(
                build_venv,
                "-m",
                "build",
                "--wheel",
                "--no-isolation",
                "--outdir",
                str(dist),
            ),
            snapshot,
            env,
        )
        wheel, wheel_bytes, wheel_sha = select_wheel(dist)
        summary.update(
            wheel=str(wheel), wheel_bytes=wheel_bytes, wheel_sha256=wheel_sha
        )

        run_venv = workdir / "venv-run"
        run_command(
            logs,
            "run-venv",
            [sys.executable, "-I", "-B", "-m", "venv", str(run_venv)],
            root,
            env,
        )
        run_command(
            logs,
            "install-wheel",
            venv_python(
                run_venv,
                *PIP_FLAGS,
                "install",
                "--no-index",
                "--no-deps",
                str(wheel),
            ),
            root,
            env,
        )
        run_command(
            logs, "check-run-deps", venv_python(run_venv, *PIP_FLAGS, "check"), root, env
        )
        verify_install(
            root,
            wheel,
            wheel_sha,
            run_venv / "Lib" / "site-packages",
            run_venv,
            logs,
            env,
        )
        run_python = run_venv / "Scripts" / "python.exe"
        summary["run_python"] = str(run_python)

        run_command(
            logs,
            "unittest",
            venv_python(run_venv, "-m", "unittest", "discover", "-s", "tests", "-v"),
            root,
            env,
        )
        summary["status"] = "passed"
    except (Failure, OSError) as exc:
        if isinstance(exc, Failure):
            summary["failure"] = str(exc)
        else:
            summary["failure"] = f"{type(exc).__name__}: {exc}"

    summary["finished_utc"] = utc_now()
    summary_path = workdir / "summary.json"
    summary_error = None
    try:
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except OSError as exc:
        summary_error = exc

    if summary["status"] != "passed":
        print(f"FAIL: {summary['failure']}", file=sys.stderr)
    if summary_error is not None:
        print(
            f"FAIL: cannot write summary.json: {summary_path}: {summary_error}",
            file=sys.stderr,
        )
    if summary["status"] != "passed" or summary_error is not None:
        print(f"workdir: {workdir}", file=sys.stderr)
        print(f"logs: {logs}", file=sys.stderr)
        if summary_error is None:
            print(f"summary: {summary_path}", file=sys.stderr)
        return 1

    print("PASS: P0-TEST offline acceptance")
    print(f"workdir: {workdir}")
    print(f"wheel: {wheel}")
    print(f"wheel_sha256: {wheel_sha}")
    print(f"run_python: {run_python}")
    print(f"logs: {logs}")
    print(f"summary: {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
