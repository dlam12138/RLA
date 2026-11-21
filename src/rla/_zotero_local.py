"""Read-only client for the Zotero 10 Local API on the loopback interface.

The client connects only to ``127.0.0.1`` at the configured port, issues GET
requests without authentication, and uses :mod:`http.client` directly so proxy
environment variables cannot apply. Redirects are never followed. The
``/file`` request returns the raw ``Location`` string to its caller; this
module never requests that location or opens the referenced file.

Identity probes and file-location responses are closed after their status and
headers are checked, without consuming any body. Only a successful item JSON
response is read, up to the fixed response limit; when the response declares a
Content-Length, a short body is rejected rather than treated as EOF. Both the
response and its connection are closed explicitly. Diagnostics are fixed
codes.
Response bodies, headers, paths, and exception text never enter an error
message. All identifiers are validated locally before they become part of a
request path.
"""

from __future__ import annotations

import http.client
import math
import re
from typing import Any

from . import _audit

API_VERSION = 3
DEFAULT_PORT = 23119
DEFAULT_TIMEOUT = 3.0
HOST = "127.0.0.1"
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_LOCATION_CHARS = 8192

_API_VERSION_HEADER = "Zotero-API-Version"
_SERVER_ID_HEADER = "Zotero-Server-ID"

# Zotero 10 generates a 12-character alphanumeric server ID with
# Zotero.Utilities.randomString(12) and 8-character object keys from
# Zotero.Utilities.allowedKeyChars ("23456789ABCDEFGHIJKLMNPQRSTUVWXYZ").
_SERVER_ID_RE = re.compile(r"[0-9A-Za-z]{12}")
_KEY_RE = re.compile(r"[23456789ABCDEFGHIJKLMNPQRSTUVWXYZ]{8}")

_LINK_MODES = frozenset(
    {"imported_file", "imported_url", "linked_file", "linked_url"}
)
_NON_REGULAR_TYPES = frozenset({"attachment", "note", "annotation"})
_BIBLIOGRAPHIC_FIELDS = (("title", "title"), ("date", "date"), ("DOI", "doi"))
_TEXT_WHITESPACE = " \t\r\n"


class ZoteroError(Exception):
    """A fixed diagnostic from the Local API adapter.

    ``code`` is one of the stable names used by the CLI. The exception never
    carries response content, paths, or exception text.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _checked_server_id(value: Any) -> str:
    if not isinstance(value, str) or _SERVER_ID_RE.fullmatch(value) is None:
        raise ZoteroError("usage_error")
    return value


def _checked_key(value: Any) -> str:
    if not isinstance(value, str) or _KEY_RE.fullmatch(value) is None:
        raise ZoteroError("usage_error")
    return value


def _checked_port(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= 65535:
        raise ZoteroError("usage_error")
    return value


def _checked_timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ZoteroError("usage_error")
    try:
        timeout = float(value)
    except (OverflowError, ValueError) as exc:
        raise ZoteroError("usage_error") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise ZoteroError("usage_error")
    return timeout


def _raise_status(status: int, *, file_endpoint: bool = False) -> None:
    if status == 400:
        raise ZoteroError(
            "attachment_file_unavailable"
            if file_endpoint
            else "invalid_request"
        )
    if status == 403:
        raise ZoteroError("api_disabled")
    if status == 404:
        raise ZoteroError("not_found")
    if status == 412:
        raise ZoteroError("instance_changed")
    if status == 428:
        raise ZoteroError("precondition_required")
    if status == 501:
        raise ZoteroError("unsupported_api")
    if 300 <= status < 400:
        raise ZoteroError("redirect_rejected")
    if 500 <= status < 600:
        raise ZoteroError("unavailable")
    raise ZoteroError("unexpected_status")


def _check_success_headers(
    headers: dict[str, str], expected_server_id: str | None
) -> str:
    if headers.get(_API_VERSION_HEADER) != str(API_VERSION):
        raise ZoteroError("unsupported_api")
    observed = headers.get(_SERVER_ID_HEADER)
    if observed is None or _SERVER_ID_RE.fullmatch(observed) is None:
        raise ZoteroError("invalid_response")
    if expected_server_id is not None and observed != expected_server_id:
        raise ZoteroError("instance_changed")
    return observed


def _parse_library(raw: Any) -> int:
    if not isinstance(raw, dict):
        raise ZoteroError("invalid_response")
    if raw.get("type") != "user":
        raise ZoteroError("invalid_response")
    identifier = raw.get("id")
    if type(identifier) is not int or identifier < 0:
        raise ZoteroError("invalid_response")
    return identifier


def _parse_envelope(
    value: Any, expected_key: str
) -> tuple[int, int, dict[str, Any], str]:
    if not isinstance(value, dict):
        raise ZoteroError("invalid_response")
    if value.get("key") != expected_key:
        raise ZoteroError("invalid_response")

    version = value.get("version")
    if type(version) is not int or version < 0:
        raise ZoteroError("invalid_response")

    library_id = _parse_library(value.get("library"))

    data = value.get("data")
    if not isinstance(data, dict):
        raise ZoteroError("invalid_response")
    if data.get("key") != expected_key:
        raise ZoteroError("invalid_response")
    data_version = data.get("version")
    if type(data_version) is not int or data_version != version:
        raise ZoteroError("invalid_response")

    item_type = data.get("itemType")
    if not isinstance(item_type, str) or item_type == "":
        raise ZoteroError("invalid_response")

    if "deleted" in data:
        deleted = data["deleted"]
        if deleted is True:
            raise ZoteroError("deleted_item")
        if deleted is not False:
            raise ZoteroError("invalid_response")

    return version, library_id, data, item_type


def _project_parent(
    value: Any, expected_key: str
) -> tuple[int, dict[str, Any]]:
    version, library_id, data, item_type = _parse_envelope(value, expected_key)
    if item_type in _NON_REGULAR_TYPES:
        raise ZoteroError("not_regular_item")
    parent_item = data.get("parentItem")
    if parent_item is not None and parent_item is not False:
        raise ZoteroError("not_regular_item")

    item: dict[str, Any] = {
        "key": expected_key,
        "version": version,
        "item_type": item_type,
    }
    for field, output in _BIBLIOGRAPHIC_FIELDS:
        if field not in data:
            continue
        text = data[field]
        if text is None:
            continue
        if not isinstance(text, str):
            raise ZoteroError("invalid_response")
        if text.strip(_TEXT_WHITESPACE) == "":
            continue
        item[output] = text
    return library_id, item


def _project_attachment(
    value: Any,
    expected_key: str,
    parent_key: str,
    parent_library_id: int,
) -> dict[str, Any]:
    version, library_id, data, item_type = _parse_envelope(value, expected_key)
    if item_type != "attachment":
        raise ZoteroError("not_attachment")
    if data.get("parentItem") != parent_key:
        raise ZoteroError("attachment_parent_mismatch")
    if library_id != parent_library_id:
        raise ZoteroError("invalid_response")

    link_mode = data.get("linkMode")
    if not isinstance(link_mode, str) or link_mode not in _LINK_MODES:
        raise ZoteroError("unsupported_attachment")

    content_type = data.get("contentType")
    if content_type is not None and not isinstance(content_type, str):
        raise ZoteroError("invalid_response")
    if content_type == "":
        content_type = None

    return {
        "key": expected_key,
        "version": version,
        "parent_key": parent_key,
        "link_mode": link_mode,
        "content_type": content_type,
    }


class ZoteroLocal:
    """A one-instance GET-only client for the Zotero 10 Local API."""

    def __init__(
        self, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT
    ) -> None:
        self._port = _checked_port(port)
        self._timeout = _checked_timeout(timeout)

    @staticmethod
    def _close(
        connection: http.client.HTTPConnection,
        response: http.client.HTTPResponse | None = None,
    ) -> None:
        if response is not None:
            try:
                response.close()
            except OSError:
                pass
        try:
            connection.close()
        except OSError:
            pass

    def _open(
        self, path: str, server_id: str | None = None
    ) -> tuple[
        http.client.HTTPConnection,
        http.client.HTTPResponse,
        dict[str, str],
    ]:
        headers = {_API_VERSION_HEADER: str(API_VERSION)}
        if server_id is not None:
            headers[_SERVER_ID_HEADER] = server_id

        connection = http.client.HTTPConnection(
            HOST, self._port, timeout=self._timeout
        )
        response = None
        try:
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            selected: dict[str, str] = {}
            for name in (_API_VERSION_HEADER, _SERVER_ID_HEADER, "Location"):
                value = response.getheader(name)
                if value is not None:
                    selected[name] = value
        except TimeoutError as exc:
            self._close(connection, response)
            raise ZoteroError("timeout") from exc
        except http.client.HTTPException as exc:
            self._close(connection, response)
            raise ZoteroError("invalid_response") from exc
        except OSError as exc:
            self._close(connection, response)
            raise ZoteroError("unavailable") from exc
        return connection, response, selected

    @staticmethod
    def _read_body(response: http.client.HTTPResponse) -> bytes:
        declared_length = response.length
        try:
            body = response.read(MAX_RESPONSE_BYTES + 1)
        except TimeoutError as exc:
            raise ZoteroError("timeout") from exc
        except http.client.HTTPException as exc:
            raise ZoteroError("invalid_response") from exc
        except OSError as exc:
            raise ZoteroError("unavailable") from exc
        if len(body) > MAX_RESPONSE_BYTES:
            raise ZoteroError("response_too_large")
        if declared_length is not None and len(body) != declared_length:
            raise ZoteroError("invalid_response")
        return body

    def probe(self, expected_server_id: str | None = None) -> dict[str, Any]:
        """Check the loopback instance and return its stable identity."""

        if expected_server_id is not None:
            expected_server_id = _checked_server_id(expected_server_id)

        connection, response, headers = self._open("/api/")
        try:
            if response.status != 200:
                _raise_status(response.status)
            server_id = _check_success_headers(
                headers, expected_server_id
            )
        finally:
            self._close(connection, response)
        return {
            "api_version": API_VERSION,
            "host": HOST,
            "port": self._port,
            "server_id": server_id,
        }

    def _fetch_item(self, server_id: str, key: str) -> Any:
        connection, response, headers = self._open(
            f"/api/users/0/items/{key}", server_id=server_id
        )
        try:
            if response.status != 200:
                _raise_status(response.status)
            _check_success_headers(headers, server_id)
            body = self._read_body(response)
        finally:
            self._close(connection, response)
        try:
            value = _audit.decode_json(body)
        except _audit._InvalidJson as exc:
            raise ZoteroError("invalid_response") from exc
        if not isinstance(value, dict):
            raise ZoteroError("invalid_response")
        return value

    def inspect(
        self,
        server_id: str,
        item_key: str,
        attachment_key: str | None = None,
    ) -> dict[str, Any]:
        """Read one parent item and, optionally, one child attachment."""

        server_id = _checked_server_id(server_id)
        item_key = _checked_key(item_key)
        if attachment_key is not None:
            attachment_key = _checked_key(attachment_key)

        probed = self.probe(expected_server_id=server_id)
        library_id, item = _project_parent(
            self._fetch_item(server_id, item_key), item_key
        )
        attachment = None
        if attachment_key is not None:
            attachment = _project_attachment(
                self._fetch_item(server_id, attachment_key),
                attachment_key,
                item_key,
                library_id,
            )

        return {
            "api_version": API_VERSION,
            "host": HOST,
            "port": self._port,
            "server_id": probed["server_id"],
            "library": {"type": "user", "id": library_id},
            "item": item,
            "attachment": attachment,
        }

    def file_location(self, server_id: str, attachment_key: str) -> str:
        """Return one attachment Location without following it."""

        server_id = _checked_server_id(server_id)
        attachment_key = _checked_key(attachment_key)

        connection, response, headers = self._open(
            f"/api/users/0/items/{attachment_key}/file", server_id=server_id
        )
        try:
            if response.status != 302:
                _raise_status(response.status, file_endpoint=True)
            _check_success_headers(headers, server_id)

            location = headers.get("Location")
            if not isinstance(location, str) or location == "":
                raise ZoteroError("invalid_response")
            if len(location) > MAX_LOCATION_CHARS:
                raise ZoteroError("invalid_response")
            if any(
                ord(character) < 0x20 or ord(character) == 0x7F
                for character in location
            ):
                raise ZoteroError("invalid_response")
            return location
        finally:
            self._close(connection, response)
