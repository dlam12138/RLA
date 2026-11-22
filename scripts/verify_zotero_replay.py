#!/usr/bin/env python3
r"""Synthetic Zotero 10 Local API replay from a clean checkout.

    python -I -B scripts/verify_zotero_replay.py \
        --wheel <trusted local wheel> --sha256 <digest> --work-dir <new dir>

The wheel is copied and hash-checked, installed into a new offline venv, its
actual import source and pip direct_url hash are verified, and the installed
``python -m rla zotero`` CLI is driven against a script-owned IPv4 loopback
server with an exact GET whitelist.  Covers a stored PDF, a >1 MiB SI, and a
percent-encoded linked_file name, plus plan no-writes, wrong approval, version
drift, existing-package and same-name protection, three-copy byte/SHA checks,
protected originals/controls, and disabled-API read-only verify.  No real
Zotero, library, SQLite, cloud service, or user file is contacted.

The work directory must not exist; it is created exclusively and never read
when present.  Evidence keeps argv/stdout/stderr/exit, the request ledger,
fixture hashes, and failures.  Exit codes: 0 pass, 1 check failure, 2 usage,
3 precondition.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

HOST, SERVER_ID = "127.0.0.1", "RLAReplay001"
PARENT_KEY, PARENT_VERSION = "PGUTKYGB", 1
PDF_KEY = "PDA23456"
SI_KEY = "SGA23456"
LINKED_KEY = "LKA23456"
PDF_NAME, SI_NAME, LINKED_NAME = "paper.pdf", "supplement.bin", "链接 样本 #2.pdf"
SI_BYTES = 1_248_000
DISABLED_BODY = b"Local API is not enabled"
REJECT_BODY = b"expected Zotero-Server-ID"
PLAN_KIND = "zotero_attachment_plan"
HEX = re.compile(r"[0-9a-f]{64}")
CONTROL, TAKEN, SENTINEL = "control.txt", "taken", "sentinel.txt"
JSON_TYPE = ("Content-Type", "application/json")
CLI_TIMEOUT, SETUP_TIMEOUT = 60.0, 300.0
CHILD_ENV = {key: value for key, value in os.environ.items()
             if not key.upper().startswith(("PYTHON", "PIP_"))
             and key.upper() not in {"VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT"}}
PIP_ENV = {**CHILD_ENV, "PIP_CONFIG_FILE": os.devnull}
UNCOVERED = [
    "Synthetic fixture replay on the invoking host; platform scope is this run only.",
    "No real Zotero, library, SQLite, cloud service, or user file contacted.",
    "linked_url, locator mismatch, tampering, permissions, 412/428/501, "
    "timeouts, interrupted imports, concurrency, and power loss not replayed.",
    "The historical 849-check matrix is not reproduced; a tester accepts from a clean tree.",
]


def sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def norm(value: object) -> str:
    return os.path.normcase(os.path.normpath(str(value)))


def inside(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath([norm(path), norm(root)]) == norm(root)
    except ValueError:
        return False


def obj(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def tree(root: Path) -> dict:
    """Names plus file sizes and SHA-256, without following links."""
    result = {}
    for base, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            result[path.relative_to(root).as_posix()] = (
                "link" if path.is_symlink() else "dir" if name in dirs
                else (path.stat().st_size, sha_file(path)))
    return result


def fixtures() -> list[dict]:
    pdf = b"%PDF-1.7\n% RLA synthetic stored PDF\n1 0 obj\n<< >>\nendobj\n%%EOF\n"
    linked = b"%PDF-1.7\n% RLA synthetic linked PDF\n1 0 obj\n<< >>\nendobj\n%%EOF\n"
    block = b"RLA synthetic supplementary information\n" + bytes(range(256))
    si = (block * (SI_BYTES // len(block) + 1))[:SI_BYTES]
    rows = [
        ("pdf", PDF_KEY, PDF_NAME, 3, "imported_file", "application/pdf", "pdf", pdf),
        ("si", SI_KEY, SI_NAME, 5, "imported_file", "application/octet-stream", "si", si),
        ("linked", LINKED_KEY, LINKED_NAME, 9, "linked_file", "application/pdf", "pdf", linked),
    ]
    return [{"label": label, "key": key, "name": name, "version": version,
             "mode": mode, "ctype": ctype, "role": role, "data": data,
             "sha256": hashlib.sha256(data).hexdigest()}
            for label, key, name, version, mode, ctype, role, data in rows]


def envelope(key: str, version: int, fields: dict) -> dict:
    return {"key": key, "version": version, "library": {"type": "user", "id": 0},
            "data": {"key": key, "version": version, **fields}}


class State:
    def __init__(self, items: list[dict]) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.disabled = False
        self.items = {item["key"]: item for item in items}
        self.versions = {item["key"]: item["version"] for item in items}
        self.uris: dict[str, str] = {}
        self.routes = {"/api/": ("root", None),
                       f"/api/users/0/items/{PARENT_KEY}": ("parent", None)}
        for item in items:
            key = item["key"]
            self.routes[f"/api/users/0/items/{key}"] = ("item", key)
            self.routes[f"/api/users/0/items/{key}/file"] = ("file", key)

    def set_version(self, key: str, version: int) -> None:
        with self.lock:
            self.versions[key] = version

    def set_disabled(self, disabled: bool) -> None:
        with self.lock:
            self.disabled = disabled

    def snapshot(self) -> list[dict]:
        with self.lock:
            return [dict(entry) for entry in self.requests]

    def route(self, path: str) -> str:
        return self.routes.get(path, ("unknown", None))[0]

    def view(self, path: str) -> tuple:
        """Called with the lock held; returns status/headers/body/length/loc."""
        headers = [("Zotero-API-Version", "3"), ("Zotero-Server-ID", SERVER_ID)]
        if self.disabled:
            return (403, headers + [("Content-Type", "text/plain")],
                    DISABLED_BODY, len(DISABLED_BODY), None)
        route = self.routes.get(path)
        if route is None:
            return 404, [], b"", 0, None
        kind, key = route
        if kind == "file":
            location = self.uris.get(key)
            return ((302, headers + [("Location", location)], b"", 0, location)
                    if location else (404, [], b"", 0, None))
        if kind == "root":
            body = {"api": "zotero", "version": 3}
        elif kind == "parent":
            body = envelope(PARENT_KEY, PARENT_VERSION, {"itemType": "journalArticle"})
        else:
            item = self.items[key]
            body = envelope(key, self.versions[key], {
                "itemType": "attachment", "parentItem": PARENT_KEY,
                "linkMode": item["mode"], "contentType": item["ctype"]})
        return 200, headers + [JSON_TYPE], json.dumps(body).encode(), None, None


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        state: State = self.server.state  # type: ignore[attr-defined]
        path = self.path.split("?", 1)[0]
        sid = self.headers.get("Zotero-Server-ID")
        with state.lock:
            route = state.route(path)
            if route != "root" and sid != SERVER_ID:
                body = REJECT_BODY
                headers = [("Zotero-API-Version", "3"),
                           ("Zotero-Server-ID", SERVER_ID),
                           ("Content-Type", "text/plain")]
                status, length, location = 400, len(body), None
            else:
                status, headers, body, length, location = state.view(path)
            state.requests.append({
                "method": "GET", "path": path, "route": route,
                "api": self.headers.get("Zotero-API-Version"),
                "sid": sid, "status": status, "length": length,
                "location": location})
        try:
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Connection", "close")
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.end_headers()
            if body:
                self.wfile.write(body)
        except OSError:
            pass
        self.close_connection = True


class ReplayError(Exception):
    pass


class Replay:
    def __init__(self, work: Path, state: State) -> None:
        self.work = work
        self.state = state
        self.checks = 0
        self.failures: list[str] = []
        self.commands: list[dict] = []
        self.environment: dict = {}

    def check(self, ok: object, label: str) -> bool:
        self.checks += 1
        if not ok:
            self.failures.append(label)
        return bool(ok)

    def need(self, ok: object, label: str) -> None:
        if not self.check(ok, label):
            raise ReplayError(label)

    def run(self, label: str, argv: list[str], timeout: float = CLI_TIMEOUT,
            env: dict | None = None) -> tuple[dict, list[dict]]:
        before = len(self.state.requests)
        timed_out, launch = False, None
        try:
            process = subprocess.run(
                argv, cwd=str(self.work), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout, check=False, env=env or CHILD_ENV)
            exit_code, out, err = process.returncode, process.stdout, process.stderr
        except subprocess.TimeoutExpired as exc:
            exit_code, timed_out = None, True
            out, err = exc.stdout or b"", exc.stderr or b""
        except OSError as exc:
            exit_code, launch, out, err = None, type(exc).__name__, b"", b""
        entries = self.state.snapshot()[before:]
        record = {"label": label, "argv": argv, "cwd": str(self.work),
                  "exit": exit_code, "timed_out": timed_out, "launch_error": launch,
                  "stdout": out.decode("utf-8", "replace"),
                  "stderr": err.decode("utf-8", "replace"), "requests": entries}
        self.commands.append(record)
        self.check("-I" in argv and "-B" in argv and not any("://" in a for a in argv),
                   f"{label} isolated, no URL argument")
        if "zotero" in argv:
            command = argv[argv.index("zotero") + 1]
            self.check(("--port" in argv) == (command != "verify"), f"{label} port usage")
        return record, entries


def output(replay: Replay, record: dict, label: str) -> dict:
    replay.need(record["exit"] == 0 and not record["timed_out"], f"{label} exit 0")
    try:
        value = json.loads(record["stdout"])
    except ValueError:
        replay.need(False, f"{label} JSON output")
    replay.need(isinstance(value, dict), f"{label} JSON object")
    return value


def failure(replay: Replay, record: dict, label: str, code: int, message: str) -> None:
    replay.check(record["exit"] == code and not record["timed_out"]
                 and record["stdout"] == "", f"{label} exit {code}")
    replay.check(record["stderr"].replace("\r\n", "\n") == message,
                 f"{label} stderr {message.strip()}")
    replay.check("Traceback" not in record["stderr"], f"{label} no traceback")


def zot(python: Path, verb: str, arguments: list[str]) -> list[str]:
    return [str(python), "-I", "-B", "-m", "rla", "zotero", verb, *arguments]


def attachment_argv(python: Path, verb: str, port: int, item: dict, source: Path,
                    root: Path, name: str, approve: str | None = None) -> list[str]:
    """Build one plan/import command with the correct verb and approval."""
    arguments = ["--server-id", SERVER_ID, "--item", PARENT_KEY,
                 "--attachment", item["key"], "--port", str(port),
                 "--source", str(source), "--output-root", str(root),
                 "--name", name, "--role", item["role"]]
    if approve is not None:
        arguments += ["--approve", approve]
    return zot(python, verb, arguments)


def verify_argv(python: Path, root: Path, name: str) -> list[str]:
    return zot(python, "verify", ["--output-root", str(root), "--name", name])


def serve(state: State) -> tuple[http.server.ThreadingHTTPServer, threading.Thread, int]:
    server = http.server.ThreadingHTTPServer((HOST, 0), Handler)
    server.state = state  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return server, thread, int(server.server_address[1])


def raw_get(port: int, path: str, sid: str | None = None) -> int:
    headers = {"Zotero-API-Version": "3"}
    if sid is not None:
        headers["Zotero-Server-ID"] = sid
    connection = http.client.HTTPConnection(HOST, port, timeout=5)
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def prepare(replay: Replay, work: Path, items: list[dict]) -> tuple[dict, dict]:
    for name in ("wheel", "venv", "sources", "library"):
        (work / name).mkdir()
    sources = {}
    for item in items:
        path = work / "sources" / item["name"]
        path.write_bytes(item["data"])
        sources[item["label"]] = path
        replay.state.uris[item["key"]] = path.resolve().as_uri()
    (work / "sources" / "other.txt").write_bytes(b"unselected synthetic original\n")
    (work / "library" / CONTROL).write_bytes(b"synthetic output control\n")
    taken = work / "library" / TAKEN
    taken.mkdir()
    (taken / SENTINEL).write_bytes(b"existing package sentinel\n")
    return sources, {"sources": tree(work / "sources"),
                     "control": sha_file(work / "library" / CONTROL),
                     "taken": sha_file(taken / SENTINEL)}


def setup(replay: Replay, work: Path, wheel: Path, expected: str) -> Path:
    copied = work / "wheel" / wheel.name
    shutil.copyfile(wheel, copied)
    replay.need(sha_file(copied) == expected, "copied wheel SHA-256")
    venv = work / "venv"
    record, _ = replay.run("venv_create", [sys.executable, "-I", "-B", "-m", "venv",
                                           str(venv)], SETUP_TIMEOUT)
    replay.need(record["exit"] == 0, "venv creation")
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    replay.need(python.is_file(), "venv python")
    record, _ = replay.run("pip_install", [
        str(python), "-I", "-B", "-m", "pip", "--isolated",
        "--disable-pip-version-check", "install", "--no-index", "--no-deps",
        "--no-cache-dir", str(copied)], SETUP_TIMEOUT, PIP_ENV)
    replay.need(record["exit"] == 0, "offline pip install")
    code = ("import json,sys\nimport rla\nprint(json.dumps({'file':rla.__file__,"
            "'prefix':sys.prefix,'base_prefix':sys.base_prefix}))\n")
    record, _ = replay.run("import_probe", [str(python), "-I", "-B", "-c", code])
    value = output(replay, record, "import probe")
    imported = Path(str(value.get("file", "")))
    replay.check(imported.name == "__init__.py" and inside(imported, venv),
                 "import source inside venv")
    replay.check(norm(value.get("prefix")) == norm(venv)
                 and norm(value.get("base_prefix")) != norm(venv), "venv prefix")
    dist = next(iter(imported.parent.parent.glob("rla-*.dist-info")), None)
    replay.need(dist is not None and (dist / "direct_url.json").is_file(),
                "direct_url.json present")
    direct = json.loads((dist / "direct_url.json").read_text("utf-8"))
    recorded = obj(direct.get("archive_info")).get("hash")
    replay.check(recorded == f"sha256={expected}", "direct_url wheel SHA-256")
    replay.environment.update(venv_python=str(python), import_file=str(imported),
                              prefix=value.get("prefix"), direct_url_hash=recorded,
                              copied_wheel_sha256=sha_file(copied))
    return python


def package(replay: Replay, root: Path, name: str, source: Path, label: str) -> None:
    path = root / name
    okay = path.is_dir() and sorted(os.listdir(path)) == \
        ["attachment", "backup", "intent.json", "receipt.json", "restore"]
    expected = (source.stat().st_size, sha_file(source))
    for kind in ("attachment", "backup", "restore"):
        copy = path / kind / source.name
        okay = okay and copy.is_file() and \
            (copy.stat().st_size, sha_file(copy)) == expected
    replay.check(okay, f"{label} layout and three exact copies (bytes/sha256)")


def do_plan(replay: Replay, python: Path, port: int, item: dict, source: Path,
            root: Path, name: str) -> tuple[str, dict]:
    label = f"plan_{item['label']}"
    before = tree(root)
    record, _ = replay.run(label, attachment_argv(
        python, "plan", port, item, source, root, name))
    value = output(replay, record, label)
    digest, plan = value.get("plan_sha256"), obj(value.get("plan"))
    stream, package, layout = (obj(plan.get("source")),
                               obj(plan.get("package")), obj(plan.get("layout")))
    expected_layout = {"attachment": f"attachment/{item['name']}",
                       "backup": f"backup/{item['name']}",
                       "restore": f"restore/{item['name']}",
                       "intent": "intent.json", "receipt": "receipt.json"}
    canonical = (json.dumps(plan, ensure_ascii=False, sort_keys=True, indent=2)
                 + "\n").encode("utf-8")
    span = {
        "kind": value.get("kind"), "library": plan.get("library"),
        "instance": plan.get("instance"),
        "item": {key: obj(plan.get("item")).get(key) for key in ("key", "version")},
        "attachment": {key: obj(plan.get("attachment")).get(key)
                       for key in ("key", "version", "parent_key")},
        "role": plan.get("role"),
        "source": {"name": stream.get("name"), "bytes": stream.get("bytes"),
                   "sha256": stream.get("sha256"),
                   "path": norm(stream.get("path"))},
        "package": {"name": package.get("name"),
                    "path": norm(package.get("path"))},
        "layout": {key: layout.get(key) for key in expected_layout},
        "locator": obj(plan.get("locator")).get("url"),
    }
    expected = {
        "kind": PLAN_KIND, "library": {"type": "user", "id": 0},
        "instance": {"api_version": 3, "host": HOST, "port": port,
                     "server_id": SERVER_ID},
        "item": {"key": PARENT_KEY, "version": PARENT_VERSION},
        "attachment": {"key": item["key"], "version": item["version"],
                       "parent_key": PARENT_KEY},
        "role": item["role"],
        "source": {"name": item["name"], "bytes": len(item["data"]),
                   "sha256": item["sha256"], "path": norm(source)},
        "package": {"name": name, "path": norm(root / name)},
        "layout": expected_layout,
        "locator": replay.state.uris[item["key"]],
    }
    replay.check(tree(root) == before, f"{label} no writes")
    replay.need(isinstance(digest, str) and HEX.fullmatch(digest) is not None,
                f"{label} plan_sha256")
    replay.check(hashlib.sha256(canonical).hexdigest() == digest,
                 f"{label} independent canonical plan_sha256")
    replay.check(span == expected and not (root / name).exists(),
                 f"{label} instance, relationship, role, source, package, layout")
    return digest, plan


def do_import(replay: Replay, python: Path, port: int, item: dict, source: Path,
              root: Path, name: str, digest: str) -> None:
    label = f"import_{item['label']}"
    record, _ = replay.run(label, attachment_argv(
        python, "import", port, item, source, root, name, digest))
    value = output(replay, record, label)
    replay.check((value.get("status"), value.get("plan_sha256"),
                  value.get("approval_sha256"), value.get("receipt_sha256"))
                 == ("complete", digest, digest, sha_file(root / name / "receipt.json")),
                 f"{label} result and receipt")
    package(replay, root, name, source, label)


def run_cases(replay: Replay, python: Path, port: int, items: list[dict],
              sources: dict[str, Path], work: Path, initial: dict) -> None:
    root = work / "library"
    by = {item["label"]: item for item in items}
    pdf, si, linked = by["pdf"], by["si"], by["linked"]
    record, _ = replay.run("probe", zot(python, "probe", ["--port", str(port)]))
    probe = output(replay, record, "probe")
    replay.check((probe.get("api_version"), probe.get("host"), probe.get("port"),
                  probe.get("server_id")) == (3, HOST, port, SERVER_ID),
                 "probe identity")
    record, _ = replay.run("inspect", zot(python, "inspect", [
        "--server-id", SERVER_ID, "--item", PARENT_KEY, "--attachment", pdf["key"],
        "--port", str(port)]))
    view = output(replay, record, "inspect")
    attachment = obj(view.get("attachment"))
    replay.check((view.get("library"), obj(view.get("item")).get("key"),
                  attachment.get("key"), attachment.get("version"),
                  attachment.get("link_mode"))
                 == ({"type": "user", "id": 0}, PARENT_KEY, pdf["key"],
                     pdf["version"], pdf["mode"]),
                 "inspect personal library and relationship")

    pdf_digest, _ = do_plan(replay, python, port, pdf, sources["pdf"], root, "pkg-pdf")
    record, entries = replay.run("wrong_approval_format", attachment_argv(
        python, "import", port, pdf, sources["pdf"], root, "pkg-pdf", "not-a-digest"))
    failure(replay, record, "wrong approval format", 2, "usage_error\n")
    replay.check(entries == [] and not (root / "pkg-pdf").exists(),
                 "wrong approval format makes no request or package")
    record, entries = replay.run("wrong_approval_digest", attachment_argv(
        python, "import", port, pdf, sources["pdf"], root, "pkg-pdf", "0" * 64))
    failure(replay, record, "wrong approval digest", 3, "plan_changed\n")
    replay.check(len(entries) == 4 and not (root / "pkg-pdf").exists(),
                 "wrong approval digest rebuilds plan without writing")
    record, _ = replay.run("existing_package_plan", attachment_argv(
        python, "plan", port, pdf, sources["pdf"], root, TAKEN))
    failure(replay, record, "existing package plan", 4, "output_error\n")
    replay.check((root / TAKEN).is_dir()
                 and sha_file(root / TAKEN / SENTINEL) == initial["taken"],
                 "existing package and sentinel untouched")

    si_digest, _ = do_plan(replay, python, port, si, sources["si"], root, "pkg-si")
    assert len(si["data"]) > 1 << 20
    replay.state.set_version(si["key"], si["version"] + 1)
    record, entries = replay.run("version_drift", attachment_argv(
        python, "import", port, si, sources["si"], root, "pkg-si", si_digest))
    failure(replay, record, "version drift", 3, "plan_changed\n")
    replay.check(len(entries) == 4 and not (root / "pkg-si").exists(),
                 "version drift rebuilds plan without writing")
    replay.state.set_version(si["key"], si["version"])
    do_import(replay, python, port, si, sources["si"], root, "pkg-si", si_digest)

    linked_digest, plan = do_plan(
        replay, python, port, linked, sources["linked"], root, "pkg-linked")
    url = str(obj(plan.get("locator")).get("url") or "")
    replay.check("%23" in url and "%20" in url and "%E9%93%BE" in url,
                 "linked locator percent-encodes #, space, and Chinese")
    do_import(replay, python, port, linked, sources["linked"], root, "pkg-linked",
              linked_digest)
    do_import(replay, python, port, pdf, sources["pdf"], root, "pkg-pdf", pdf_digest)

    before = tree(root / "pkg-pdf")
    record, _ = replay.run("same_name_rerun", attachment_argv(
        python, "import", port, pdf, sources["pdf"], root, "pkg-pdf", pdf_digest))
    failure(replay, record, "same-name rerun", 4, "output_error\n")
    replay.check(tree(root / "pkg-pdf") == before,
                 "same-name rerun leaves package untouched")

    for item, digest, name in ((pdf, pdf_digest, "pkg-pdf"),
                               (si, si_digest, "pkg-si"),
                               (linked, linked_digest, "pkg-linked")):
        record, entries = replay.run(f"verify_{item['label']}",
                                     verify_argv(python, root, name))
        value = output(replay, record, f"verify {item['label']}")
        files = value.get("files") or []
        replay.check((value.get("status"), value.get("reason"),
                      value.get("plan_sha256"), len(files),
                      all(obj(entry).get("ok") is True for entry in files))
                     == ("complete", None, digest, 3, True) and entries == [],
                     f"verify {item['label']} complete, offline, copies ok")

    item_path = f"/api/users/0/items/{PDF_KEY}"
    replay.check(raw_get(port, f"/api/users/0/items/{PARENT_KEY}") == 400
                 and raw_get(port, item_path, "WRONG-SERVER") == 400
                 and raw_get(port, f"{item_path}/file") == 400,
                 "handler rejects selected routes without the expected instance ID")
    replay.check(raw_get(port, "/api/") == 200,
                 "handler allows /api/ without an instance ID")
    replay.state.set_disabled(True)
    record, entries = replay.run("api_disabled_probe",
                                 zot(python, "probe", ["--port", str(port)]))
    failure(replay, record, "API-disabled probe", 3, "api_disabled\n")
    replay.check(len(entries) == 1 and entries[0]["status"] == 403,
                 "API-disabled probe sees 403 without echoing the body")
    before = tree(root / "pkg-pdf")
    record, entries = replay.run("api_disabled_verify",
                                 verify_argv(python, root, "pkg-pdf"))
    value = output(replay, record, "API-disabled verify")
    replay.check(value.get("status") == "complete" and entries == []
                 and tree(root / "pkg-pdf") == before,
                 "API-disabled verify is complete, offline, and read-only")
    replay.state.set_disabled(False)

    replay.check(tree(work / "sources") == initial["sources"],
                 "originals and unselected source untouched")
    replay.check(sha_file(root / CONTROL) == initial["control"],
                 "output control untouched")
    replay.check(sha_file(root / TAKEN / SENTINEL) == initial["taken"],
                 "existing package sentinel untouched at end")
    entries = replay.state.snapshot()
    selected = [entry for entry in entries
                if entry["route"] in {"parent", "item", "file"}]
    accepted = [entry for entry in selected if entry["status"] != 400]
    rejected = [entry for entry in selected if entry["status"] == 400]
    root = [entry for entry in entries if entry["route"] == "root"]
    replay.check(entries and all(entry["method"] == "GET"
                                 and entry["path"] in replay.state.routes
                                 and entry["api"] == "3"
                                 and entry["route"] != "unknown"
                                 for entry in entries)
                 and 404 not in {entry["status"] for entry in entries},
                 "ledger GET on whitelisted routes with API v3")
    replay.check({entry["status"] for entry in accepted} == {200, 302}
                 and all(entry["sid"] == SERVER_ID for entry in accepted)
                 and {entry["route"] for entry in rejected}
                 == {"parent", "item", "file"}
                 and all(entry["status"] == 400 and entry["sid"] != SERVER_ID
                         for entry in rejected),
                 "ledger selected routes require the expected instance ID")
    replay.check(all(entry["sid"] in (None, SERVER_ID)
                     and entry["status"] in (200, 403) for entry in root)
                 and any(entry["sid"] is None and entry["status"] == 200
                         for entry in root)
                 and any(entry["status"] == 403 for entry in root),
                 "ledger /api/ allows no ID; 403 probe preserved")
    replay.check(all(entry["length"] is None for entry in entries
                     if entry["status"] == 200)
                 and all(entry["length"] == 0
                         and str(entry["location"] or "").startswith("file:///")
                         for entry in entries if entry["status"] == 302),
                 "ledger 200 lengthless, 302 file URI")
    replay.check(any("%23" in str(entry["location"] or "")
                     and "%20" in str(entry["location"] or "")
                     for entry in entries), "ledger linked URI encoding")


def write_report(replay: Replay, state: State, work: Path, wheel: Path,
                 expected: str) -> Path:
    fixtures = [{key: item[key] for key in
                 ("label", "key", "name", "version", "mode", "role", "sha256")}
                | {"bytes": len(item["data"]), "locator": state.uris.get(item["key"])}
                for item in state.items.values()]
    report = {"kind": "zotero_local_synthetic_replay", "schema_version": 1,
              "status": "pass" if not replay.failures else "fail",
              "inputs": {"wheel": wheel.name, "expected_sha256": expected},
              "environment": replay.environment, "fixtures": fixtures,
              "checks": {"total": replay.checks, "failures": len(replay.failures)},
              "failures": replay.failures, "commands": replay.commands,
              "requests": state.snapshot(), "uncovered": UNCOVERED}
    payload = (json.dumps(report, ensure_ascii=True, indent=2) + "\n").encode()
    path = work / "evidence" / "replay-report.json"
    path.write_bytes(payload)
    (work / "evidence" / "replay-report.json.sha256").write_text(
        f"{hashlib.sha256(payload).hexdigest()}  replay-report.json\n", encoding="ascii")
    return path


def network_path(value: str) -> bool:
    """Reject Windows UNC and device paths before any filesystem call."""
    return os.name == "nt" and value.startswith(("\\\\", "//"))


def die(message: str) -> int:
    print(f"replay_error: {message}", file=sys.stderr)
    return 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verify_zotero_replay.py",
                                     allow_abbrev=False,
                                     description="Run the synthetic Zotero Local API replay.")
    parser.add_argument("--wheel", required=True, help="trusted local wheel file")
    parser.add_argument("--sha256", required=True, help="expected wheel SHA-256")
    parser.add_argument("--work-dir", required=True, help="new directory for evidence")
    args = parser.parse_args(argv)
    if HEX.fullmatch(args.sha256) is None:
        parser.error("--sha256 must be 64 lowercase hexadecimal characters")
    if network_path(args.work_dir) or network_path(args.wheel):
        return die("network_paths_are_not_supported")
    work = Path(os.path.abspath(args.work_dir))
    wheel = Path(os.path.abspath(args.wheel))
    if os.path.lexists(work):
        return die("work_directory_exists")
    if not wheel.is_file():
        return die("wheel_not_a_regular_file")
    if wheel.suffix.lower() != ".whl":
        return die("wheel_not_a_whl_file")
    try:
        actual = sha_file(wheel)
    except OSError:
        return die("wheel_unreadable")
    if actual != args.sha256:
        print(f"replay_error: wheel_sha256_mismatch\nexpected: {args.sha256}\n"
              f"actual:   {actual}", file=sys.stderr)
        return 3
    try:
        work.mkdir()
        (work / "evidence").mkdir()
    except FileExistsError:
        return die("work_directory_exists")
    except OSError:
        return die("work_directory_create_failed")

    items = fixtures()
    state = State(items)
    replay = Replay(work, state)
    server = thread = None
    try:
        sources, initial = prepare(replay, work, items)
        python = setup(replay, work, wheel, args.sha256)
        server, thread, port = serve(state)
        replay.environment.update({"host": HOST, "port": port})
        try:
            run_cases(replay, python, port, items, sources, work, initial)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
            replay.check(not thread.is_alive(), "server stopped")
    except ReplayError:
        pass
    except Exception as exc:  # noqa: BLE001 - preserve failure evidence
        replay.failures.append(f"unexpected {type(exc).__name__}: {exc}")
    try:
        report = write_report(replay, state, work, wheel, args.sha256)
    except OSError as exc:
        print(f"replay_error: report_write_failed ({type(exc).__name__})",
              file=sys.stderr)
        return 1
    status = "PASS" if not replay.failures else "FAIL"
    stream = sys.stdout if not replay.failures else sys.stderr
    lines = [f"Zotero synthetic replay: {status}",
             f"checks: {replay.checks} | failures: {len(replay.failures)}",
             f"commands: {len(replay.commands)} | requests: {len(state.snapshot())}",
             f"wheel sha256: {args.sha256}", f"evidence: {report}"]
    lines += [f"FAILED {item}" for item in replay.failures]
    print("\n".join(lines), file=stream)
    stream.flush()
    return 0 if not replay.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
