"""Internal preview of one synthetic CSL export with declared samples.

This module is a local fixture entry point, not a product interface. It has no
CLI and performs no I/O at import time. A caller explicitly names:

* one trusted local synthetic root;
* one direct-child CSL JSON export file;
* zero or more attachment declarations. Each declaration is a zero-based
  export record index, one caller-chosen role (``pdf`` or ``si``), and one
  direct-child file name in the same root.

The export is read, strictly decoded, and rendered by the existing CSL intake;
each declared attachment is read afterwards through the same shared file layer
that enforces the 1 MiB bound, rejects hard links, reparse points, and identity
mismatches, and never follows a name outside the direct children of the root.
Before any sample byte is read, each declared directory entry is compared with
the export's own entry by file identity, so an NTFS short-name alias of the
export is rejected even though its text differs from the export name. Missing
or unreadable sample entries are not aliases; they stay independent
``unreadable`` observations.
Export fields that look like URLs, notes, or paths are data only: the intake
renders the fields it already projects, and nothing here resolves or opens a
value taken from the export.

Declarations are caller data, not discovered relationships. Roles are labels,
not detected file formats, and no Zotero identity is inferred. Every declared
observation survives even when its bytes are unreadable, and identical bytes
never merge two record indices. An unreadable sample reports no size or digest
so that it cannot be mistaken for a verified relationship.

Trust boundary: the directory and every participant are controlled by the
caller. These checks reject ordinary aliases, reparse points, hard links,
remote drives, oversized inputs, and identity mismatches. They do not defend
against a hostile process racing the directory. The process working directory
is pinned only while reading and is restored before the call returns or raises,
so callers must not run reviews concurrently with other path-relative work.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import os
from collections.abc import Iterator

from . import _csl_intake, _files

ROLE_PDF = "pdf"
ROLE_SI = "si"
ROLES = (ROLE_PDF, ROLE_SI)

STATUS_READABLE = "readable"
STATUS_UNREADABLE = "unreadable"


class SyntheticReviewError(Exception):
    """The review request is outside the internal fixture contract.

    Stable codes are ``invalid_root``, ``invalid_export_name``,
    ``invalid_declaration``, ``name_conflict``, and ``export_unreadable``.
    ``name_conflict`` covers a declared name that is the export by text or by
    directory-entry identity. Export syntax and shape failures propagate
    unchanged from :func:`rla._csl_intake.parse_export`.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclasses.dataclass(frozen=True)
class AttachmentDeclaration:
    """One caller-declared sample; the role is a label, not a format probe."""

    record_index: int
    role: str
    name: str


DeclarationInput = list[AttachmentDeclaration] | tuple[
    AttachmentDeclaration, ...
]


@dataclasses.dataclass(frozen=True)
class AttachmentObservation:
    """One declaration plus its independently observed read state."""

    record_index: int
    role: str
    name: str
    status: str
    bytes: int | None
    sha256: str | None


@dataclasses.dataclass(frozen=True)
class ReviewResult:
    """Stable result fields for one synthetic review call."""

    root: str
    export_name: str
    export_bytes: int
    export_sha256: str
    record_count: int
    markdown: bytes
    attachments: tuple[AttachmentObservation, ...]


@contextlib.contextmanager
def _pinned_root(root: str) -> Iterator[str]:
    previous = os.getcwd()
    try:
        try:
            normalized = _files.secure_chdir(root)
        except _files.PathUsageError:
            raise SyntheticReviewError("invalid_root") from None
        yield normalized
    finally:
        os.chdir(previous)


def _validated_declarations(
    export_name: str,
    declarations: DeclarationInput,
) -> tuple[AttachmentDeclaration, ...]:
    if not isinstance(declarations, (list, tuple)):
        raise SyntheticReviewError("invalid_declaration")

    validated: list[AttachmentDeclaration] = []
    for declaration in declarations:
        if not isinstance(declaration, AttachmentDeclaration):
            raise SyntheticReviewError("invalid_declaration")
        if type(declaration.record_index) is not int or declaration.record_index < 0:
            raise SyntheticReviewError("invalid_declaration")
        if declaration.role not in ROLES:
            raise SyntheticReviewError("invalid_declaration")
        try:
            _files.validate_child_name(declaration.name)
        except _files.PathUsageError:
            raise SyntheticReviewError("invalid_declaration") from None
        if _files.same_child_name(declaration.name, export_name):
            raise SyntheticReviewError("name_conflict")
        validated.append(declaration)
    return tuple(validated)


def _reject_export_aliases(
    export_name: str,
    declarations: tuple[AttachmentDeclaration, ...],
) -> None:
    """Reject a declared entry that is the export file under another name.

    ``os.lstat`` reads only direct-child directory entries and never follows a
    reparse point. A missing or unreadable entry is left for ``_observe`` to
    report as an independent ``unreadable`` sample.
    """

    if not declarations:
        return
    try:
        export_stat = os.lstat(export_name)
    except (OSError, ValueError):
        raise SyntheticReviewError("export_unreadable") from None
    for declaration in declarations:
        try:
            entry_stat = os.lstat(declaration.name)
        except (OSError, ValueError):
            continue
        if os.path.samestat(export_stat, entry_stat):
            raise SyntheticReviewError("name_conflict")


def _observe(declaration: AttachmentDeclaration) -> AttachmentObservation:
    try:
        payload = _files.read_input(declaration.name)
    except _files.InputUnreadable:
        return AttachmentObservation(
            record_index=declaration.record_index,
            role=declaration.role,
            name=declaration.name,
            status=STATUS_UNREADABLE,
            bytes=None,
            sha256=None,
        )
    return AttachmentObservation(
        record_index=declaration.record_index,
        role=declaration.role,
        name=declaration.name,
        status=STATUS_READABLE,
        bytes=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
    )


def review_export(
    root: str,
    export_name: str,
    declarations: DeclarationInput,
) -> ReviewResult:
    """Read one explicit export, preview it, and observe declared samples.

    All declaration structures and names are validated before anything is
    read. Record indices are then validated against the number of records in
    the export before any declared attachment is opened.
    """

    try:
        _files.validate_child_name(export_name)
    except _files.PathUsageError:
        raise SyntheticReviewError("invalid_export_name") from None
    declared = _validated_declarations(export_name, declarations)

    with _pinned_root(root) as normalized:
        try:
            data = _files.read_input(export_name)
        except _files.InputUnreadable:
            raise SyntheticReviewError("export_unreadable") from None

        records = _csl_intake.parse_export(data)
        if any(item.record_index >= len(records) for item in declared):
            raise SyntheticReviewError("invalid_declaration")

        _reject_export_aliases(export_name, declared)
        markdown = _csl_intake.render_report(data, records)
        observations = tuple(_observe(item) for item in declared)
        return ReviewResult(
            root=normalized,
            export_name=export_name,
            export_bytes=len(data),
            export_sha256=hashlib.sha256(data).hexdigest(),
            record_count=len(records),
            markdown=markdown,
            attachments=observations,
        )
