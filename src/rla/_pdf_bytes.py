"""Bounded local PDF type-check and digest shared by the P3 and P4 CLIs.

The selected PDF is an explicitly chosen direct child of the pinned trusted
root. The bytes actually read must begin with ``%PDF-``. This is only a local
file-type precheck: neither the page count nor the body is parsed, and the
caller keeps that limitation in its evidence. The whole file is hashed in
bounded chunks, so memory does not grow with the PDF size.
"""

from __future__ import annotations

import hashlib
import os

from . import _files

MAX_PDF_BYTES = 256 * 1024 * 1024
_READ_CHUNK = 1024 * 1024
_PDF_SIGNATURE = b"%PDF-"


class PdfFailure(Exception):
    """A fixed PDF input diagnostic: unreadable, too large, or unsigned."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def measure_pdf(
    name: str, *, max_bytes: int, check_deadline
) -> tuple[str, int]:
    """Type-check and hash one direct child PDF through a bounded read."""

    try:
        path_stat = os.lstat(name)
    except (OSError, ValueError):
        raise PdfFailure("input_unreadable") from None
    try:
        _files._plain_file_stat(path_stat)
    except _files.InputUnreadable:
        raise PdfFailure("input_unreadable") from None
    if path_stat.st_size > max_bytes:
        raise PdfFailure("input_too_large")

    try:
        stream = _files._open_input(name)
    except (OSError, ValueError):
        raise PdfFailure("input_unreadable") from None

    try:
        try:
            handle_stat = os.fstat(stream.fileno())
        except OSError:
            raise PdfFailure("input_unreadable") from None
        try:
            _files._plain_file_stat(handle_stat)
        except _files.InputUnreadable:
            raise PdfFailure("input_unreadable") from None
        if not os.path.samestat(path_stat, handle_stat):
            raise PdfFailure("input_unreadable")
        if handle_stat.st_size > max_bytes:
            raise PdfFailure("input_too_large")

        digest = hashlib.sha256()
        total = 0
        signed = False
        while True:
            check_deadline()
            try:
                chunk = stream.read(_READ_CHUNK)
            except (OSError, ValueError):
                raise PdfFailure("input_unreadable") from None
            if not chunk:
                break
            if not signed:
                if not chunk.startswith(_PDF_SIGNATURE):
                    raise PdfFailure("pdf_signature_missing")
                signed = True
            total += len(chunk)
            if total > max_bytes:
                raise PdfFailure("input_too_large")
            digest.update(chunk)

        if not signed:
            raise PdfFailure("pdf_signature_missing")

        try:
            after_stat = os.fstat(stream.fileno())
        except OSError:
            raise PdfFailure("input_unreadable") from None
        if not _files._same_identity(handle_stat, after_stat):
            raise PdfFailure("input_unreadable")
    finally:
        try:
            stream.close()
        except OSError:
            pass

    try:
        path_after = os.lstat(name)
        _files._plain_file_stat(path_after)
    except (OSError, ValueError):
        raise PdfFailure("input_unreadable") from None
    except _files.InputUnreadable:
        raise PdfFailure("input_unreadable") from None
    if not _files._same_identity(handle_stat, path_after):
        raise PdfFailure("input_unreadable")
    if total != handle_stat.st_size:
        raise PdfFailure("input_unreadable")
    return digest.hexdigest(), total
