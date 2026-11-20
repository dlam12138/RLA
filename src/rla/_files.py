"""Windows-local path checks and bounded file access for the synthetic CLI.

Trust boundary: the caller supplies a trusted local synthetic directory. These
checks reject ordinary aliases, remote drives, and reparse points, but they are
not a defense against a hostile process that races or mutates the directory.
After :func:`secure_chdir` succeeds, input and output names are handled as
relative direct children of the pinned working directory.
"""

from __future__ import annotations

import ctypes
import os
import re
import stat

MAX_INPUT_BYTES = 1024 * 1024

_DRIVE_UNKNOWN = 0
_DRIVE_NO_ROOT_DIR = 1
_DRIVE_REMOTE = 4

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_INVALID_NAME_CHARS = frozenset('<>:"/\\|?*')
_RESERVED_BASENAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CLOCK$",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
)


class PathUsageError(Exception):
    """The root or a direct child name is not acceptable to this CLI."""


class InputUnreadable(Exception):
    """The selected input is not a safe ordinary file within the size limit."""


class OutputFailure(Exception):
    """Creating or writing the selected output failed."""

    def __init__(self, created: bool) -> None:
        super().__init__("output failure")
        self.created = created


def validate_child_name(name: str) -> None:
    """Reject anything that is not one ordinary Windows file name."""

    if not isinstance(name, str) or name in {"", ".", ".."}:
        raise PathUsageError
    if any(character in _INVALID_NAME_CHARS for character in name):
        raise PathUsageError
    if "\x00" in name or any(ord(character) < 32 for character in name):
        raise PathUsageError
    if name.endswith((" ", ".")):
        raise PathUsageError

    is_reserved = getattr(os.path, "isreserved", None)
    if is_reserved is not None:
        try:
            if is_reserved(name):
                raise PathUsageError
        except (OSError, ValueError) as exc:
            raise PathUsageError from exc

    basename = name.split(".", 1)[0].rstrip(" ").upper()
    if basename in _RESERVED_BASENAMES:
        raise PathUsageError


def _validate_root_component(component: str) -> None:
    if component in {"", ".", ".."}:
        raise PathUsageError
    if ":" in component or "\x00" in component:
        raise PathUsageError
    if any(ord(character) < 32 for character in component):
        raise PathUsageError
    if any(character in '<>"|?*' for character in component):
        raise PathUsageError
    if component.endswith((" ", ".")):
        raise PathUsageError
    is_reserved = getattr(os.path, "isreserved", None)
    if is_reserved is not None:
        try:
            if is_reserved(component):
                raise PathUsageError
        except (OSError, ValueError) as exc:
            raise PathUsageError from exc
    basename = component.split(".", 1)[0].rstrip(" ").upper()
    if basename in _RESERVED_BASENAMES:
        raise PathUsageError


def _validate_root_form(root: str) -> str:
    if os.name != "nt":
        raise PathUsageError
    if not isinstance(root, str) or root == "" or "\x00" in root:
        raise PathUsageError
    if root.startswith(("\\\\", "//")):
        raise PathUsageError

    match = re.fullmatch(r"([A-Za-z]):([\\/].*)", root, re.DOTALL)
    if match is None:
        raise PathUsageError

    drive = match.group(1).upper()
    tail = match.group(2).replace("/", "\\")
    normalized = f"{drive}:{tail}"
    if "\\\\" in normalized:
        raise PathUsageError

    relative = normalized[3:]
    if relative.endswith("\\"):
        relative = relative[:-1]
    if relative:
        for component in relative.split("\\"):
            _validate_root_component(component)
    if not relative:
        return f"{drive}:\\"
    return f"{drive}:\\{relative}"


def _get_drive_type(drive_root: str) -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = kernel32.GetDriveTypeW
    function.argtypes = (ctypes.c_wchar_p,)
    function.restype = ctypes.c_uint
    return int(function(drive_root))


def _ensure_local_drive(drive_root: str) -> None:
    try:
        drive_type = _get_drive_type(drive_root)
    except (AttributeError, OSError, ValueError) as exc:
        raise PathUsageError from exc
    if drive_type in {_DRIVE_UNKNOWN, _DRIVE_NO_ROOT_DIR, _DRIVE_REMOTE}:
        raise PathUsageError


def _directory_stat(path: str) -> os.stat_result:
    try:
        info = os.lstat(path)
    except (OSError, ValueError) as exc:
        raise PathUsageError from exc
    if stat.S_ISLNK(info.st_mode):
        raise PathUsageError
    if getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        raise PathUsageError
    if not stat.S_ISDIR(info.st_mode):
        raise PathUsageError
    return info


def _verify_root(root: str) -> os.stat_result:
    drive_root = root[:3]
    _ensure_local_drive(drive_root)

    current = drive_root
    final_stat = _directory_stat(current)
    relative = root[3:]
    if relative:
        for component in relative.split("\\"):
            current = current.rstrip("\\") + "\\" + component
            final_stat = _directory_stat(current)
    return final_stat


def secure_chdir(root: str) -> str:
    """Validate the root, pin it as the process directory, and verify identity."""

    normalized = _validate_root_form(root)
    root_stat = _verify_root(normalized)
    try:
        os.chdir(normalized)
    except OSError as exc:
        raise PathUsageError from exc

    try:
        current_stat = os.stat(".", follow_symlinks=False)
    except OSError as exc:
        raise PathUsageError from exc
    if not stat.S_ISDIR(current_stat.st_mode):
        raise PathUsageError
    if root_stat.st_ino == 0 or current_stat.st_ino == 0:
        raise PathUsageError
    if not os.path.samestat(root_stat, current_stat):
        raise PathUsageError
    return normalized


def _plain_file_stat(info: os.stat_result) -> None:
    if stat.S_ISLNK(info.st_mode):
        raise InputUnreadable
    if getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        raise InputUnreadable
    if not stat.S_ISREG(info.st_mode):
        raise InputUnreadable
    if info.st_nlink != 1:
        raise InputUnreadable
    if info.st_ino == 0:
        raise InputUnreadable


def _open_input(name: str):
    # buffering=0 returns the raw FileIO layer, so read(n) cannot prefetch
    # beyond the requested amount.
    return open(name, "rb", buffering=0)


def read_input(name: str) -> bytes:
    """Read one direct child input after identity and size checks."""

    validate_child_name(name)
    try:
        path_stat = os.lstat(name)
    except OSError as exc:
        raise InputUnreadable from exc
    _plain_file_stat(path_stat)

    try:
        stream = _open_input(name)
    except (OSError, ValueError) as exc:
        raise InputUnreadable from exc

    try:
        try:
            handle_stat = os.fstat(stream.fileno())
        except OSError as exc:
            raise InputUnreadable from exc
        _plain_file_stat(handle_stat)
        if not os.path.samestat(path_stat, handle_stat):
            raise InputUnreadable

        chunks: list[bytes] = []
        total = 0
        while total <= MAX_INPUT_BYTES:
            try:
                chunk = stream.read(MAX_INPUT_BYTES + 1 - total)
            except (OSError, ValueError) as exc:
                raise InputUnreadable from exc
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > MAX_INPUT_BYTES:
            raise InputUnreadable
        return b"".join(chunks)
    finally:
        try:
            stream.close()
        except OSError:
            pass


def same_child_name(left: str, right: str) -> bool:
    """Compare direct child names using Windows case-insensitive semantics."""

    return os.path.normcase(left) == os.path.normcase(right)


def _open_xb(name: str):
    return open(name, "xb")


def write_output(name: str, payload: bytes) -> None:
    """Create a new direct child output exclusively and write all payload bytes."""

    validate_child_name(name)
    try:
        stream = _open_xb(name)
    except (OSError, ValueError) as exc:
        raise OutputFailure(created=False) from exc

    try:
        try:
            written = stream.write(payload)
            if written != len(payload):
                raise OSError("short write")
        except (OSError, ValueError) as exc:
            raise OutputFailure(created=True) from exc
        try:
            stream.close()
        except (OSError, ValueError) as exc:
            raise OutputFailure(created=True) from exc
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass
