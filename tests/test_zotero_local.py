"""Loopback contract tests for the read-only Zotero 10 Local API adapter.

Every test uses a synthetic HTTP server on 127.0.0.1. No test discovers or
contacts a real Zotero instance.
"""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import _support

from rla import _zotero_cli, _zotero_local
from rla._zotero_local import (
    API_VERSION,
    MAX_LOCATION_CHARS,
    MAX_RESPONSE_BYTES,
    ZoteroError,
    ZoteroLocal,
)

SERVER_ID = "AbCdEf123456"
OTHER_SERVER_ID = "Zx98Yw765432"
ITEM_KEY = "ABCD2345"
ATTACHMENT_KEY = "EFGH6789"
OTHER_KEY = "JKLM2345"
_UNSET = object()


def _respond(
    status=200,
    body=b"",
    *,
    server_id=SERVER_ID,
    api_version="3",
    location=None,
    delay=0.0,
    extra_headers=None,
    content_length=_UNSET,
):
    headers = {}
    if api_version is not None:
        headers["Zotero-API-Version"] = api_version
    if server_id is not None:
        headers["Zotero-Server-ID"] = server_id
    if location is not None:
        headers["Location"] = location
    if extra_headers:
        headers.update(extra_headers)
    if content_length is _UNSET:
        content_length = len(body)
    return status, headers, body, delay, content_length


def _json_respond(
    value,
    *,
    status=200,
    server_id=SERVER_ID,
    api_version="3",
    delay=0.0,
):
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    return _respond(
        status,
        body,
        server_id=server_id,
        api_version=api_version,
        delay=delay,
    )


def _envelope(
    key=ITEM_KEY,
    version=12,
    item_type="journalArticle",
    library_id=0,
    data=None,
    library=_UNSET,
    top=None,
):
    data_value = {"key": key, "version": version, "itemType": item_type}
    if data:
        data_value.update(data)
    if library is _UNSET:
        library_value = {"type": "user", "id": library_id}
    else:
        library_value = library
    value = {
        "key": key,
        "version": version,
        "library": library_value,
        "data": data_value,
    }
    if top:
        value.update(top)
    return value


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        server = self.server
        server.requests.append(
            {
                "method": self.command,
                "path": self.path,
                "headers": {
                    name.lower(): value for name, value in self.headers.items()
                },
            }
        )
        try:
            status, headers, body, delay, content_length = server.responder(
                self.path
            )
        except Exception:
            status, headers, body, delay, content_length = _respond(
                500, b"fixture error"
            )
        if delay:
            time.sleep(delay)
        try:
            self.send_response_only(status)
            for name, value in headers.items():
                self.send_header(name, value)
            if content_length is not None:
                self.send_header("Content-Length", str(content_length))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass
        self.close_connection = True

    def log_message(self, *args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, responder):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests = []
        self.responder = responder


def _router(routes, default=None):
    def responder(path):
        route = routes.get(path)
        if route is not None:
            return route
        if default is not None:
            return default(path)
        return _respond(404, b"not found")

    return responder


class _LoopbackCase(unittest.TestCase):
    def start(self, routes, default=None):
        httpd = _Server(_router(routes, default))
        thread = threading.Thread(
            target=httpd.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        thread.start()

        def stop():
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=10)

        self.addCleanup(stop)
        self.server = httpd
        self.port = httpd.server_address[1]
        return httpd

    def client(self, timeout=1.0):
        return ZoteroLocal(port=self.port, timeout=timeout)

    def assert_error(self, code, call, *args):
        with self.assertRaises(ZoteroError) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(str(caught.exception), code)

    def paths(self):
        return [request["path"] for request in self.server.requests]


class _CloseTrackingResponse:
    def __init__(self, status, headers, body, events):
        self.status = status
        self._headers = headers
        self._body = body
        self.length = len(body)
        self.events = events
        self.closed = False
        self.read_called = False

    def getheader(self, name):
        return self._headers.get(name)

    def read(self, amount=None):
        self.read_called = True
        if amount is None:
            return self._body
        return self._body[:amount]

    def close(self):
        self.events.append("response")
        self.closed = True


class _CloseTrackingConnection:
    def __init__(self, response, events):
        self.response = response
        self.events = events
        self.closed = False
        self.requests = []

    def request(self, method, path, headers=None):
        self.requests.append((method, path, headers))

    def getresponse(self):
        return self.response

    def close(self):
        self.events.append("connection")
        self.closed = True


class ResponseCloseTests(unittest.TestCase):
    def install(self, responses):
        connections = []
        events = []

        def factory(*args, **kwargs):
            status, headers, body = responses[len(connections)]
            response = _CloseTrackingResponse(
                status, headers, body, events
            )
            connection = _CloseTrackingConnection(response, events)
            connections.append(connection)
            return connection

        patcher = mock.patch.object(
            _zotero_local.http.client, "HTTPConnection", factory
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return connections, events

    def test_probe_closes_unconsumed_response_before_connection(self):
        headers = {
            "Zotero-API-Version": "3",
            "Zotero-Server-ID": SERVER_ID,
        }
        connections, events = self.install([(200, headers, b"")])
        result = ZoteroLocal(port=1, timeout=0.5).probe()
        self.assertEqual(result["server_id"], SERVER_ID)
        self.assertFalse(connections[0].response.read_called)
        self.assertTrue(connections[0].response.closed)
        self.assertTrue(connections[0].closed)
        self.assertEqual(events, ["response", "connection"])

    def test_file_location_closes_unconsumed_response_before_connection(self):
        headers = {
            "Zotero-API-Version": "3",
            "Zotero-Server-ID": SERVER_ID,
            "Location": "file:///synthetic/paper.pdf",
        }
        connections, events = self.install([(302, headers, b"")])
        result = ZoteroLocal(port=1, timeout=0.5).file_location(
            SERVER_ID, ATTACHMENT_KEY
        )
        self.assertEqual(result, "file:///synthetic/paper.pdf")
        self.assertFalse(connections[0].response.read_called)
        self.assertTrue(connections[0].response.closed)
        self.assertEqual(events, ["response", "connection"])

    def test_error_response_is_closed_before_connection(self):
        headers = {
            "Zotero-API-Version": "3",
            "Zotero-Server-ID": SERVER_ID,
        }
        connections, events = self.install([(500, headers, b"error")])
        with self.assertRaises(ZoteroError) as caught:
            ZoteroLocal(port=1, timeout=0.5).probe()
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertFalse(connections[0].response.read_called)
        self.assertTrue(connections[0].response.closed)
        self.assertEqual(events, ["response", "connection"])

    def test_successful_item_closes_response_before_connection(self):
        body = json.dumps(_envelope(), ensure_ascii=False).encode("utf-8")
        headers = {
            "Zotero-API-Version": "3",
            "Zotero-Server-ID": SERVER_ID,
        }
        connections, events = self.install(
            [(200, headers, b""), (200, headers, body)]
        )
        result = ZoteroLocal(port=1, timeout=0.5).inspect(
            SERVER_ID, ITEM_KEY
        )
        self.assertEqual(result["item"]["key"], ITEM_KEY)
        self.assertTrue(connections[0].response.closed)
        self.assertTrue(connections[1].response.closed)
        self.assertTrue(connections[1].response.read_called)
        self.assertEqual(
            events,
            ["response", "connection", "response", "connection"],
        )


class ClientValidationTests(unittest.TestCase):
    def test_port_is_a_bounded_integer(self):
        for port in (0, 65536, -1, True, "23119", 23119.0, None):
            with self.subTest(port=port):
                with self.assertRaises(ZoteroError) as caught:
                    ZoteroLocal(port=port)
                self.assertEqual(caught.exception.code, "usage_error")

    def test_timeout_is_a_positive_finite_number(self):
        for timeout in (0, -1, True, "3", float("inf"), float("nan"), None):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ZoteroError) as caught:
                    ZoteroLocal(port=23119, timeout=timeout)
                self.assertEqual(caught.exception.code, "usage_error")

    def test_valid_timeout_forms_are_accepted(self):
        ZoteroLocal(port=1, timeout=3)
        ZoteroLocal(port=65535, timeout=0.5)


class ProbeTests(_LoopbackCase):
    def test_probe_returns_identity_and_binds_no_server_id(self):
        self.start({"/api/": _respond(200, b"Nothing to see here.")})
        result = self.client().probe()
        self.assertEqual(
            result,
            {
                "api_version": 3,
                "host": "127.0.0.1",
                "port": self.port,
                "server_id": SERVER_ID,
            },
        )
        self.assertEqual(self.paths(), ["/api/"])
        request = self.server.requests[0]
        self.assertEqual(request["method"], "GET")
        self.assertEqual(request["headers"]["zotero-api-version"], "3")
        self.assertNotIn("zotero-server-id", request["headers"])
        self.assertNotIn("cookie", request["headers"])
        self.assertNotIn("authorization", request["headers"])
        self.assertNotIn("zotero-api-key", request["headers"])

    def test_probe_accepts_expected_server_id(self):
        self.start({"/api/": _respond()})
        result = self.client().probe(expected_server_id=SERVER_ID)
        self.assertEqual(result["server_id"], SERVER_ID)

    def test_probe_rejects_instance_drift(self):
        self.start({"/api/": _respond(server_id=OTHER_SERVER_ID)})
        self.assert_error(
            "instance_changed", self.client().probe, SERVER_ID
        )

    def test_probe_rejects_unsupported_or_missing_api_version(self):
        for api_version in ("2", "4", "", None):
            with self.subTest(api_version=api_version):
                self.start(
                    {"/api/": _respond(api_version=api_version)}
                )
                self.assert_error("unsupported_api", self.client().probe)

    def test_probe_rejects_malformed_server_ids(self):
        for server_id in ("short", "AbCdEf12345!", "AbCdEf1234567", None):
            with self.subTest(server_id=server_id):
                self.start({"/api/": _respond(server_id=server_id)})
                self.assert_error("invalid_response", self.client().probe)

    def test_probe_rejects_malformed_expected_server_id_without_request(self):
        self.start({"/api/": _respond()})
        for expected in ("short", "AbCdEf12345!", 123456789012, None):
            if expected is None:
                continue
            with self.subTest(expected=expected):
                self.assert_error(
                    "usage_error",
                    self.client().probe,
                    expected,
                )
        self.assertEqual(self.server.requests, [])

    def test_probe_status_mapping(self):
        cases = {
            400: "invalid_request",
            403: "api_disabled",
            404: "not_found",
            412: "instance_changed",
            428: "precondition_required",
            500: "unavailable",
            501: "unsupported_api",
            204: "unexpected_status",
        }
        for status, code in cases.items():
            with self.subTest(status=status):
                self.start({"/api/": _respond(status, b"")})
                self.assert_error(code, self.client().probe)

    def test_probe_rejects_redirect_without_following(self):
        self.start(
            {
                "/api/": _respond(
                    302, b"", location="http://127.0.0.1/followed"
                )
            }
        )
        self.assert_error("redirect_rejected", self.client().probe)
        self.assertEqual(self.paths(), ["/api/"])

    def test_probe_does_not_read_the_response_body(self):
        self.start(
            {"/api/": _respond(200, b"x" * (MAX_RESPONSE_BYTES + 1))}
        )
        result = self.client().probe()
        self.assertEqual(result["server_id"], SERVER_ID)
        self.assertEqual(self.paths(), ["/api/"])

    def test_probe_error_body_is_not_read(self):
        self.start(
            {"/api/": _respond(500, b"x" * (MAX_RESPONSE_BYTES + 1))}
        )
        self.assert_error("unavailable", self.client().probe)

    def test_probe_reports_timeout(self):
        self.start({"/api/": _respond(200, b"", delay=1.0)})
        self.assert_error("timeout", self.client(timeout=0.2).probe)

    def test_probe_maps_connection_failure_to_unavailable(self):
        class _RefusingConnection:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, *args, **kwargs):
                raise ConnectionRefusedError(10061, "refused")

            def close(self):
                pass

        with mock.patch.object(
            _zotero_local.http.client,
            "HTTPConnection",
            _RefusingConnection,
        ):
            self.assert_error(
                "unavailable", ZoteroLocal(port=1, timeout=0.5).probe
            )

    def test_probe_ignores_proxy_environment(self):
        self.start({"/api/": _respond()})
        proxy = "http://192.0.2.1:9"
        with mock.patch.dict(
            os.environ,
            {
                "HTTP_PROXY": proxy,
                "HTTPS_PROXY": proxy,
                "ALL_PROXY": proxy,
            },
        ):
            result = self.client().probe()
        self.assertEqual(result["server_id"], SERVER_ID)


class InspectParentTests(_LoopbackCase):
    def start_parent(self, value, *, root=None, item=None):
        routes = {
            "/api/": root if root is not None else _respond(),
            f"/api/users/0/items/{ITEM_KEY}": (
                item if item is not None else _json_respond(value)
            ),
        }
        self.start(routes)

    def test_inspect_projects_only_supported_bibliographic_fields(self):
        value = _envelope(
            data={
                "title": "合成题名",
                "date": "2024-01-02",
                "DOI": "10.1000/synthetic",
                "url": "https://example.invalid/private",
                "extra": "SYNTHETIC-PRIVATE-EXTRA",
                "creators": [{"firstName": "Private"}],
                "tags": [{"tag": "private"}],
                "collections": ["PRIVATE1"],
                "relations": {"dc:relation": ["PRIVATE2"]},
            }
        )
        self.start_parent(value)
        result = self.client().inspect(SERVER_ID, ITEM_KEY)
        self.assertEqual(
            result,
            {
                "api_version": API_VERSION,
                "host": "127.0.0.1",
                "port": self.port,
                "server_id": SERVER_ID,
                "library": {"type": "user", "id": 0},
                "item": {
                    "key": ITEM_KEY,
                    "version": 12,
                    "item_type": "journalArticle",
                    "title": "合成题名",
                    "date": "2024-01-02",
                    "doi": "10.1000/synthetic",
                },
                "attachment": None,
            },
        )
        self.assertEqual(
            self.paths(), ["/api/", f"/api/users/0/items/{ITEM_KEY}"]
        )
        item_request = self.server.requests[1]
        self.assertEqual(
            item_request["headers"]["zotero-server-id"], SERVER_ID
        )
        self.assertEqual(
            item_request["headers"]["zotero-api-version"], "3"
        )
        self.assertNotIn("zotero-api-key", item_request["headers"])
        rendered = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("private", rendered.lower())
        self.assertNotIn("PRIVATE", rendered)

    def test_explicit_non_negative_integer_library_ids_are_accepted(self):
        for identifier in (0, 1, 123456):
            with self.subTest(identifier=identifier):
                self.start_parent(
                    _envelope(library_id=identifier)
                )
                result = self.client().inspect(SERVER_ID, ITEM_KEY)
                self.assertEqual(
                    result["library"],
                    {"type": "user", "id": identifier},
                )

    def test_missing_or_blank_text_is_omitted(self):
        value = _envelope(
            data={"title": "  ", "date": "", "DOI": None, "extra": ""}
        )
        self.start_parent(value)
        result = self.client().inspect(SERVER_ID, ITEM_KEY)
        self.assertEqual(
            set(result["item"]), {"key", "version", "item_type"}
        )

    def test_deleted_false_is_accepted_and_true_is_rejected(self):
        self.start_parent(_envelope(data={"deleted": False}))
        result = self.client().inspect(SERVER_ID, ITEM_KEY)
        self.assertEqual(result["item"]["key"], ITEM_KEY)

        for deleted in (True, 1, 0, "yes", None):
            with self.subTest(deleted=deleted):
                self.start_parent(_envelope(data={"deleted": deleted}))
                code = (
                    "deleted_item"
                    if deleted is True
                    else "invalid_response"
                )
                self.assert_error(
                    code, self.client().inspect, SERVER_ID, ITEM_KEY
                )

    def test_non_regular_item_types_are_rejected(self):
        for item_type in ("attachment", "note", "annotation"):
            with self.subTest(item_type=item_type):
                self.start_parent(_envelope(item_type=item_type))
                self.assert_error(
                    "not_regular_item",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

    def test_parent_item_accepts_only_true_null_or_false(self):
        for parent_item in ("ABCD2346", 0, "", [], {}):
            with self.subTest(parent_item=parent_item):
                self.start_parent(
                    _envelope(data={"parentItem": parent_item})
                )
                self.assert_error(
                    "not_regular_item",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

        for parent_item in (None, False):
            with self.subTest(parent_item=parent_item):
                self.start_parent(
                    _envelope(data={"parentItem": parent_item})
                )
                result = self.client().inspect(SERVER_ID, ITEM_KEY)
                self.assertEqual(result["item"]["key"], ITEM_KEY)

    def test_versions_must_be_equal_non_boolean_integers(self):
        cases = [
            {"version": True},
            {"version": "12"},
            {"version": 12.0},
            {"data": {"version": 13}},
            {"data": {"version": True}},
            {"data": {"version": 12.0}},
            {"data": {"version": "12"}},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                value = _envelope()
                value.update(
                    {
                        key: items
                        for key, items in changes.items()
                        if key != "data"
                    }
                )
                if "data" in changes:
                    value["data"].update(changes["data"])
                self.start_parent(value)
                self.assert_error(
                    "invalid_response",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

    def test_top_and_data_keys_must_match_request(self):
        value = _envelope()
        value["key"] = OTHER_KEY
        self.start_parent(value)
        self.assert_error(
            "invalid_response", self.client().inspect, SERVER_ID, ITEM_KEY
        )

        value = _envelope()
        value["data"]["key"] = OTHER_KEY
        self.start_parent(value)
        self.assert_error(
            "invalid_response", self.client().inspect, SERVER_ID, ITEM_KEY
        )

    def test_library_requires_user_type_and_explicit_integer_id(self):
        libraries = [
            {"type": "group", "id": 1},
            {"type": "user"},
            {"type": "user", "id": None},
            {"type": "user", "id": "0"},
            {"type": "user", "id": True},
            {"type": "user", "id": False},
            {"type": "user", "id": -1},
            {"type": "user", "id": 1.5},
            None,
            [],
        ]
        for library in libraries:
            with self.subTest(library=library):
                self.start_parent(_envelope(library=library))
                self.assert_error(
                    "invalid_response",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

    def test_item_type_must_be_a_non_empty_string(self):
        for item_type in (None, "", 5, []):
            with self.subTest(item_type=item_type):
                self.start_parent(_envelope(item_type=item_type))
                self.assert_error(
                    "invalid_response",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

    def test_bibliographic_fields_must_be_strings(self):
        for field, value in (
            ("title", 5),
            ("date", ["2024"]),
            ("DOI", {"value": "10"}),
        ):
            with self.subTest(field=field):
                self.start_parent(_envelope(data={field: value}))
                self.assert_error(
                    "invalid_response",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

    def test_invalid_json_and_envelope_roots_are_rejected(self):
        cases = [
            b"{",
            b"\xef\xbb\xbf{}",
            b'{"a":1,"a":2}',
            b"[]",
            b"null",
            b'"text"',
        ]
        for body in cases:
            with self.subTest(body=body):
                self.start_parent(
                    _envelope(),
                    item=_respond(200, body),
                )
                self.assert_error(
                    "invalid_response",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                )

    def test_item_status_and_header_mapping(self):
        cases = [
            (404, None, "not_found"),
            (403, None, "api_disabled"),
            (412, None, "instance_changed"),
            (501, None, "unsupported_api"),
            (400, None, "invalid_request"),
            (500, None, "unavailable"),
            (204, None, "unexpected_status"),
            (200, "2", "unsupported_api"),
            (200, "4", "unsupported_api"),
        ]
        for status, api_version, code in cases:
            with self.subTest(status=status, api_version=api_version):
                if api_version is None:
                    response = _respond(status, b"")
                else:
                    response = _respond(
                        status, b"{}", api_version=api_version
                    )
                self.start_parent(_envelope(), item=response)
                self.assert_error(
                    code, self.client().inspect, SERVER_ID, ITEM_KEY
                )

    def test_item_response_identity_headers_are_checked(self):
        self.start_parent(
            _envelope(),
            item=_json_respond(_envelope(), server_id=OTHER_SERVER_ID),
        )
        self.assert_error(
            "instance_changed",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )

        self.start_parent(
            _envelope(),
            item=_json_respond(_envelope(), server_id=None),
        )
        self.assert_error(
            "invalid_response",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )

    def test_item_redirect_is_rejected_without_following(self):
        self.start_parent(
            _envelope(),
            item=_respond(
                302, b"", location="http://127.0.0.1/followed-item"
            ),
        )
        self.assert_error(
            "redirect_rejected",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )
        self.assertEqual(
            self.paths(), ["/api/", f"/api/users/0/items/{ITEM_KEY}"]
        )

    def test_item_body_limit_is_enforced(self):
        self.start_parent(
            _envelope(),
            item=_respond(200, b"x" * (MAX_RESPONSE_BYTES + 1)),
        )
        self.assert_error(
            "response_too_large",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )

    def test_item_body_without_content_length_is_accepted(self):
        body = json.dumps(_envelope(), ensure_ascii=False).encode("utf-8")
        self.start_parent(
            _envelope(),
            item=_respond(200, body, content_length=None),
        )
        result = self.client().inspect(SERVER_ID, ITEM_KEY)
        self.assertEqual(result["item"]["key"], ITEM_KEY)

    def test_item_truncated_body_is_rejected(self):
        body = json.dumps(_envelope(), ensure_ascii=False).encode("utf-8")
        self.start_parent(
            _envelope(),
            item=_respond(200, body, content_length=len(body) + 32),
        )
        self.assert_error(
            "invalid_response",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )

    def test_item_error_body_is_not_read(self):
        self.start_parent(
            _envelope(),
            item=_respond(404, b"x" * (MAX_RESPONSE_BYTES + 1)),
        )
        self.assert_error(
            "not_found",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )

    def test_inspect_probes_before_reading_and_detects_drift(self):
        self.start(
            {
                "/api/": _respond(server_id=SERVER_ID),
                f"/api/users/0/items/{ITEM_KEY}": _json_respond(
                    _envelope(), server_id=OTHER_SERVER_ID
                ),
            }
        )
        self.assert_error(
            "instance_changed",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
        )
        self.assertEqual(
            self.paths(), ["/api/", f"/api/users/0/items/{ITEM_KEY}"]
        )

    def test_inspect_rejects_malformed_identifiers_without_request(self):
        self.start({"/api/": _respond()})
        cases = [
            ("bad", ITEM_KEY),
            (SERVER_ID, "bad"),
            (SERVER_ID, "abcd2345"),
            (SERVER_ID, ITEM_KEY + "X"),
        ]
        for server_id, item_key in cases:
            with self.subTest(server_id=server_id, item_key=item_key):
                self.assert_error(
                    "usage_error",
                    self.client().inspect,
                    server_id,
                    item_key,
                )
        self.assertEqual(self.server.requests, [])


class InspectAttachmentTests(_LoopbackCase):
    def start_pair(self, parent, attachment):
        self.start(
            {
                "/api/": _respond(),
                f"/api/users/0/items/{ITEM_KEY}": _json_respond(parent),
                f"/api/users/0/items/{ATTACHMENT_KEY}": (
                    _json_respond(attachment)
                    if isinstance(attachment, dict)
                    or isinstance(attachment, list)
                    else attachment
                ),
            }
        )

    def _attachment(self, library_id=0, **overrides):
        data = {
            "parentItem": ITEM_KEY,
            "linkMode": "imported_file",
            "contentType": "application/pdf",
            "filename": "SYNTHETIC-PRIVATE-FILENAME.pdf",
        }
        data.update(overrides.pop("data", {}))
        return _envelope(
            key=ATTACHMENT_KEY,
            version=34,
            item_type="attachment",
            library_id=library_id,
            data=data,
            **overrides,
        )

    def test_imported_file_attachment_is_projected(self):
        self.start_pair(_envelope(), self._attachment())
        result = self.client().inspect(
            SERVER_ID, ITEM_KEY, ATTACHMENT_KEY
        )
        self.assertEqual(
            result["attachment"],
            {
                "key": ATTACHMENT_KEY,
                "version": 34,
                "parent_key": ITEM_KEY,
                "link_mode": "imported_file",
                "content_type": "application/pdf",
            },
        )
        self.assertEqual(
            self.paths(),
            [
                "/api/",
                f"/api/users/0/items/{ITEM_KEY}",
                f"/api/users/0/items/{ATTACHMENT_KEY}",
            ],
        )
        attachment_request = self.server.requests[2]
        self.assertEqual(
            attachment_request["headers"]["zotero-server-id"], SERVER_ID
        )
        rendered = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("SYNTHETIC-PRIVATE-FILENAME", rendered)

    def test_all_supported_link_modes_are_accepted(self):
        for link_mode in (
            "imported_file",
            "imported_url",
            "linked_file",
            "linked_url",
        ):
            with self.subTest(link_mode=link_mode):
                self.start_pair(
                    _envelope(),
                    self._attachment(
                        data={
                            "linkMode": link_mode,
                            "path": "E:\\SYNTHETIC-PRIVATE-PATH.pdf",
                        }
                    ),
                )
                result = self.client().inspect(
                    SERVER_ID, ITEM_KEY, ATTACHMENT_KEY
                )
                self.assertEqual(
                    result["attachment"]["link_mode"], link_mode
                )
                rendered = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("SYNTHETIC-PRIVATE-PATH", rendered)

    def test_empty_or_null_content_type_becomes_none(self):
        for content_type in ("", None):
            with self.subTest(content_type=content_type):
                self.start_pair(
                    _envelope(),
                    self._attachment(data={"contentType": content_type}),
                )
                result = self.client().inspect(
                    SERVER_ID, ITEM_KEY, ATTACHMENT_KEY
                )
                self.assertIsNone(result["attachment"]["content_type"])

    def test_attachment_must_be_a_child_of_the_requested_item(self):
        for parent_item in (None, OTHER_KEY, "", False):
            with self.subTest(parent_item=parent_item):
                data = {"parentItem": parent_item}
                if parent_item is None:
                    attachment = self._attachment()
                    del attachment["data"]["parentItem"]
                else:
                    attachment = self._attachment(data=data)
                self.start_pair(_envelope(), attachment)
                self.assert_error(
                    "attachment_parent_mismatch",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                    ATTACHMENT_KEY,
                )

    def test_non_attachment_child_is_rejected(self):
        for item_type in ("journalArticle", "note", "annotation"):
            with self.subTest(item_type=item_type):
                attachment = self._attachment()
                attachment["data"]["itemType"] = item_type
                self.start_pair(_envelope(), attachment)
                self.assert_error(
                    "not_attachment",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                    ATTACHMENT_KEY,
                )

    def test_unknown_or_missing_link_mode_is_rejected(self):
        for link_mode in ("embedded_image", "IMPORTED_FILE", "", None, 5):
            with self.subTest(link_mode=link_mode):
                data = {"linkMode": link_mode}
                if link_mode is None:
                    attachment = self._attachment()
                    del attachment["data"]["linkMode"]
                else:
                    attachment = self._attachment(data=data)
                self.start_pair(_envelope(), attachment)
                self.assert_error(
                    "unsupported_attachment",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                    ATTACHMENT_KEY,
                )

    def test_content_type_must_be_a_string_or_null(self):
        for content_type in (5, [], {}):
            with self.subTest(content_type=content_type):
                self.start_pair(
                    _envelope(),
                    self._attachment(data={"contentType": content_type}),
                )
                self.assert_error(
                    "invalid_response",
                    self.client().inspect,
                    SERVER_ID,
                    ITEM_KEY,
                    ATTACHMENT_KEY,
                )

    def test_deleted_attachment_is_rejected(self):
        self.start_pair(
            _envelope(),
            self._attachment(data={"deleted": True}),
        )
        self.assert_error(
            "deleted_item",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
            ATTACHMENT_KEY,
        )

    def test_attachment_library_must_match_parent(self):
        self.start_pair(
            _envelope(library_id=5),
            self._attachment(library_id=6),
        )
        self.assert_error(
            "invalid_response",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
            ATTACHMENT_KEY,
        )

    def test_attachment_library_id_must_be_present(self):
        self.start_pair(
            _envelope(library_id=0),
            self._attachment(library={"type": "user"}),
        )
        self.assert_error(
            "invalid_response",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
            ATTACHMENT_KEY,
        )

    def test_equal_nonzero_library_ids_are_accepted(self):
        self.start_pair(
            _envelope(library_id=5),
            self._attachment(library_id=5),
        )
        result = self.client().inspect(
            SERVER_ID, ITEM_KEY, ATTACHMENT_KEY
        )
        self.assertEqual(result["library"]["id"], 5)
        self.assertEqual(
            result["attachment"]["key"], ATTACHMENT_KEY
        )

    def test_attachment_version_must_match_envelope(self):
        attachment = self._attachment()
        attachment["data"]["version"] = 35
        self.start_pair(_envelope(), attachment)
        self.assert_error(
            "invalid_response",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
            ATTACHMENT_KEY,
        )

    def test_attachment_key_must_match_request(self):
        attachment = self._attachment()
        attachment["key"] = OTHER_KEY
        self.start_pair(_envelope(), attachment)
        self.assert_error(
            "invalid_response",
            self.client().inspect,
            SERVER_ID,
            ITEM_KEY,
            ATTACHMENT_KEY,
        )


class FileLocationTests(_LoopbackCase):
    FILE_PATH = f"/api/users/0/items/{ATTACHMENT_KEY}/file"

    def test_returns_location_without_following_it(self):
        location = "file:///Synthetic/private%20paper.pdf"
        self.start({self.FILE_PATH: _respond(302, b"", location=location)})
        result = self.client().file_location(SERVER_ID, ATTACHMENT_KEY)
        self.assertEqual(result, location)
        self.assertEqual(self.paths(), [self.FILE_PATH])
        request = self.server.requests[0]
        self.assertEqual(request["headers"]["zotero-server-id"], SERVER_ID)
        self.assertEqual(request["headers"]["zotero-api-version"], "3")
        self.assertNotIn("cookie", request["headers"])

    def test_file_location_does_not_read_the_response_body(self):
        location = "file:///Synthetic/private%20paper.pdf"
        self.start(
            {
                self.FILE_PATH: _respond(
                    302,
                    b"x" * (MAX_RESPONSE_BYTES + 1),
                    location=location,
                )
            }
        )
        result = self.client().file_location(SERVER_ID, ATTACHMENT_KEY)
        self.assertEqual(result, location)
        self.assertEqual(self.paths(), [self.FILE_PATH])

    def test_file_error_body_is_not_read(self):
        self.start(
            {
                self.FILE_PATH: _respond(
                    404, b"x" * (MAX_RESPONSE_BYTES + 1)
                )
            }
        )
        self.assert_error(
            "not_found",
            self.client().file_location,
            SERVER_ID,
            ATTACHMENT_KEY,
        )

    def test_missing_or_unsafe_location_is_rejected(self):
        for location in (
            None,
            "",
            "file:///synthetic/tab\tname.pdf",
            "file:///synthetic/del\x7fname.pdf",
            "x" * (MAX_LOCATION_CHARS + 1),
        ):
            with self.subTest(location=location):
                self.start(
                    {
                        self.FILE_PATH: _respond(
                            302, b"", location=location
                        )
                    }
                )
                self.assert_error(
                    "invalid_response",
                    self.client().file_location,
                    SERVER_ID,
                    ATTACHMENT_KEY,
                )

    def test_status_mapping_for_file_endpoint(self):
        cases = {
            200: "unexpected_status",
            301: "redirect_rejected",
            307: "redirect_rejected",
            400: "attachment_file_unavailable",
            403: "api_disabled",
            404: "not_found",
            412: "instance_changed",
            501: "unsupported_api",
            500: "unavailable",
        }
        for status, code in cases.items():
            with self.subTest(status=status):
                self.start({self.FILE_PATH: _respond(status, b"")})
                self.assert_error(
                    code,
                    self.client().file_location,
                    SERVER_ID,
                    ATTACHMENT_KEY,
                )

    def test_response_identity_headers_are_checked(self):
        self.start(
            {
                self.FILE_PATH: _respond(
                    302,
                    b"",
                    location="file:///synthetic/paper.pdf",
                    server_id=OTHER_SERVER_ID,
                )
            }
        )
        self.assert_error(
            "instance_changed",
            self.client().file_location,
            SERVER_ID,
            ATTACHMENT_KEY,
        )

        self.start(
            {
                self.FILE_PATH: _respond(
                    302,
                    b"",
                    location="file:///synthetic/paper.pdf",
                    api_version="2",
                )
            }
        )
        self.assert_error(
            "unsupported_api",
            self.client().file_location,
            SERVER_ID,
            ATTACHMENT_KEY,
        )

    def test_identifiers_are_validated_without_request(self):
        self.start({self.FILE_PATH: _respond(302, location="file:///x")})
        self.assert_error(
            "usage_error",
            self.client().file_location,
            "bad",
            ATTACHMENT_KEY,
        )
        self.assert_error(
            "usage_error",
            self.client().file_location,
            SERVER_ID,
            "bad",
        )
        self.assertEqual(self.server.requests, [])


class CliTests(_LoopbackCase):
    def zotero(self, *args):
        return _support.run_cli("zotero", *args)

    def assert_clean_stdout(self, payload):
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))

    def test_probe_command_prints_json(self):
        self.start({"/api/": _respond()})
        result = self.zotero("probe", "--port", str(self.port))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assert_clean_stdout(result.stdout)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "api_version": 3,
                "host": "127.0.0.1",
                "port": self.port,
                "server_id": SERVER_ID,
            },
        )

    def test_inspect_command_prints_json(self):
        self.start(
            {
                "/api/": _respond(),
                f"/api/users/0/items/{ITEM_KEY}": _json_respond(
                    _envelope(
                        data={"title": "合成题名", "DOI": "10.1000/x"}
                    )
                ),
            }
        )
        result = self.zotero(
            "inspect",
            "--server-id",
            SERVER_ID,
            "--item",
            ITEM_KEY,
            "--port",
            str(self.port),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assert_clean_stdout(result.stdout)
        self.assertTrue(all(byte < 0x80 for byte in result.stdout))
        value = json.loads(result.stdout)
        self.assertEqual(value["item"]["title"], "合成题名")
        self.assertEqual(value["item"]["doi"], "10.1000/x")
        self.assertIsNone(value["attachment"])

    def test_inspect_command_escapes_control_characters(self):
        title = "合成\x07\x1b[31m题名"
        self.start(
            {
                "/api/": _respond(),
                f"/api/users/0/items/{ITEM_KEY}": _json_respond(
                    _envelope(data={"title": title})
                ),
            }
        )
        result = self.zotero(
            "inspect",
            "--server-id",
            SERVER_ID,
            "--item",
            ITEM_KEY,
            "--port",
            str(self.port),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assert_clean_stdout(result.stdout)
        self.assertTrue(all(byte < 0x80 for byte in result.stdout))
        self.assertNotIn(b"\x07", result.stdout)
        self.assertNotIn(b"\x1b", result.stdout)
        self.assertEqual(json.loads(result.stdout)["item"]["title"], title)

    def test_failure_is_fixed_stderr_without_response_content(self):
        sentinel = b"SYNTHETIC-RESPONSE-SENTINEL"
        self.start({"/api/": _respond(200, sentinel, api_version="2")})
        result = self.zotero("probe", "--port", str(self.port))
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"unsupported_api\n")
        self.assertNotIn(sentinel, result.stderr)

    def test_unavailable_failure_is_fixed_stderr(self):
        self.start({"/api/": _respond(500, b"server error")})
        result = self.zotero("probe", "--port", str(self.port))
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"unavailable\n")

    def test_malformed_identifiers_are_usage_errors_without_request(self):
        self.start({"/api/": _respond()})
        for args in (
            (
                "inspect",
                "--server-id",
                "bad",
                "--item",
                ITEM_KEY,
                "--port",
                str(self.port),
            ),
            (
                "inspect",
                "--server-id",
                SERVER_ID,
                "--item",
                "bad",
                "--port",
                str(self.port),
            ),
            ("probe", "--port", "0"),
            (
                "plan",
                "--server-id",
                SERVER_ID,
                "--item",
                ITEM_KEY,
                "--attachment",
                ATTACHMENT_KEY,
                "--source",
                "E:\\synthetic\\paper.pdf",
                "--output-root",
                "E:\\synthetic\\out",
                "--name",
                "bundle",
                "--role",
                "pdf",
                "--port",
                "0",
            ),
            (
                "import",
                "--server-id",
                SERVER_ID,
                "--item",
                ITEM_KEY,
                "--attachment",
                ATTACHMENT_KEY,
                "--source",
                "E:\\synthetic\\paper.pdf",
                "--output-root",
                "E:\\synthetic\\out",
                "--name",
                "bundle",
                "--role",
                "pdf",
                "--approve",
                "a" * 64,
                "--port",
                "65536",
            ),
        ):
            with self.subTest(args=args):
                result = self.zotero(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"usage_error\n")
        self.assertEqual(self.server.requests, [])

    def test_argument_errors_are_usage_errors(self):
        cases = [
            ("probe", "--port", "not-a-port"),
            ("probe", "--unknown-option"),
            ("inspect", "--item", ITEM_KEY),
            (
                "plan",
                "--server-id",
                SERVER_ID,
                "--item",
                ITEM_KEY,
                "--attachment",
                ATTACHMENT_KEY,
            ),
            (
                "import",
                "--server-id",
                SERVER_ID,
                "--item",
                ITEM_KEY,
                "--attachment",
                ATTACHMENT_KEY,
                "--source",
                "E:\\synthetic\\paper.pdf",
                "--output-root",
                "E:\\synthetic\\out",
                "--name",
                "bundle",
                "--role",
                "pdf",
            ),
            ("verify", "--output-root", "E:\\synthetic\\out"),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = self.zotero(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"usage_error\n")

    def test_help_lists_commands(self):
        result = self.zotero("--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assert_clean_stdout(result.stdout)
        for command in (b"probe", b"inspect", b"plan", b"import", b"verify"):
            self.assertIn(command, result.stdout)

    def test_closed_stdout_reports_output_error(self):
        self.start({"/api/": _respond()})
        command = _support.cli_command(
            "zotero", "probe", "--port", str(self.port)
        )
        with contextlib.ExitStack() as stack:
            read_fd, write_fd = os.pipe()
            stack.callback(os.close, write_fd)
            os.close(read_fd)
            result = subprocess.run(
                command,
                stdout=write_fd,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
        self.assertEqual(result.returncode, 4)
        self.assertEqual(result.stderr, b"output_error\n")

    def test_root_help_mentions_local_import(self):
        result = _support.run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"csl-report --help", result.stdout)
        self.assertIn(b"attachment import", result.stdout)
        self.assertIn(b"zotero --help", result.stdout)

    def test_zotero_word_is_dispatched_only_as_first_argument(self):
        with tempfile.TemporaryDirectory(
            prefix="rla-zotero-dispatch-"
        ) as temp:
            root = Path(temp)
            manifest = {
                "kind": "synthetic_manifest",
                "schema_version": 1,
                "manifest_id": "sample-a",
                "records": [],
            }
            (root / "zotero").write_bytes(
                json.dumps(manifest, ensure_ascii=False).encode("utf-8")
            )
            result = _support.run_cli(
                "--root", str(root), "--input", "zotero"
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["kind"], "audit_summary")


class JsonOutputTests(unittest.TestCase):
    def test_json_bytes_escapes_controls_non_ascii_and_surrogates(self):
        value = {"title": "合成\x07\x1b", "surrogate": "\ud800"}
        payload = _zotero_cli._json_bytes(value)
        self.assertTrue(all(byte < 0x80 for byte in payload))
        for forbidden in (b"\x07", b"\x1b"):
            self.assertNotIn(forbidden, payload)
        self.assertEqual(json.loads(payload), value)


class _FakeImportFailure(Exception):
    def __init__(self, code, partial=False):
        super().__init__(code)
        self.code = code
        self.partial = partial


def _fake_import_module(**overrides):
    module = types.ModuleType("rla._attachment_import")
    module.ImportFailure = _FakeImportFailure
    module.freeze = lambda *args: {"status": "planned"}
    module.apply = lambda *args: {"status": "imported"}
    module.verify = lambda *args: {"status": "complete"}
    for name, value in overrides.items():
        setattr(module, name, value)
    return module


class _FakeStdout:
    def __init__(self):
        self.buffer = io.BytesIO()


class CliImportWiringTests(unittest.TestCase):
    PLAN_ARGS = (
        "plan",
        "--server-id",
        SERVER_ID,
        "--item",
        ITEM_KEY,
        "--attachment",
        ATTACHMENT_KEY,
        "--source",
        "E:\\synthetic\\paper.pdf",
        "--output-root",
        "E:\\synthetic\\out",
        "--name",
        "bundle",
        "--role",
        "pdf",
        "--port",
        "9",
    )
    IMPORT_ARGS = (
        "import",
        "--server-id",
        SERVER_ID,
        "--item",
        ITEM_KEY,
        "--attachment",
        ATTACHMENT_KEY,
        "--source",
        "E:\\synthetic\\paper.pdf",
        "--output-root",
        "E:\\synthetic\\out",
        "--name",
        "bundle",
        "--role",
        "si",
        "--approve",
        "b" * 64,
        "--port",
        "9",
    )
    VERIFY_ARGS = (
        "verify",
        "--output-root",
        "E:\\synthetic\\out",
        "--name",
        "bundle",
    )

    def run_zotero(self, argv, module=None):
        stdout = _FakeStdout()
        stderr = io.StringIO()
        patches = [mock.patch.object(sys, "stdout", stdout)]
        if module is not None:
            patches.append(
                mock.patch.object(
                    _zotero_cli, "_attachment_import", module
                )
            )
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            with contextlib.redirect_stderr(stderr):
                code = _zotero_cli.main(argv)
        return code, stdout.buffer.getvalue(), stderr.getvalue()

    def test_plan_passes_the_selected_client_and_arguments(self):
        calls = []

        def freeze(*args):
            calls.append(args)
            return {"status": "planned", "plan_sha256": "a" * 64}

        module = _fake_import_module(freeze=freeze)
        code, stdout, stderr = self.run_zotero(self.PLAN_ARGS, module)
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(
            json.loads(stdout),
            {"status": "planned", "plan_sha256": "a" * 64},
        )
        self.assertEqual(len(calls), 1)
        client, *rest = calls[0]
        self.assertIsInstance(client, ZoteroLocal)
        self.assertEqual(
            rest,
            [
                SERVER_ID,
                ITEM_KEY,
                ATTACHMENT_KEY,
                "E:\\synthetic\\paper.pdf",
                "E:\\synthetic\\out",
                "bundle",
                "pdf",
            ],
        )

    def test_import_passes_approval_last(self):
        calls = []

        def apply(*args):
            calls.append(args)
            return {"status": "imported"}

        module = _fake_import_module(apply=apply)
        code, stdout, stderr = self.run_zotero(
            self.IMPORT_ARGS, module
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(json.loads(stdout), {"status": "imported"})
        self.assertEqual(calls[0][-1], "b" * 64)
        self.assertEqual(calls[0][-2], "si")

    def test_import_failure_codes_map_to_fixed_stderr(self):
        cases = [
            (_FakeImportFailure("usage_error"), 2),
            (_FakeImportFailure("output_error", True), 4),
            (_FakeImportFailure("partial_output_possible", False), 4),
            (_FakeImportFailure("source_changed", False), 3),
            (_FakeImportFailure("source_changed", True), 4),
        ]
        for failure, expected_code in cases:
            with self.subTest(
                failure=failure.code, partial=failure.partial
            ):
                def freeze(*args, failure=failure):
                    raise failure

                module = _fake_import_module(freeze=freeze)
                code, stdout, stderr = self.run_zotero(
                    self.PLAN_ARGS, module
                )
                self.assertEqual(code, expected_code)
                self.assertEqual(stdout, b"")
                if failure.partial:
                    self.assertEqual(
                        stderr,
                        f"{failure.code}\npartial_output_possible\n",
                    )
                else:
                    self.assertEqual(stderr, f"{failure.code}\n")

    def test_business_errors_are_fixed_and_unexpected_errors_propagate(self):
        def freeze_zotero(*args):
            raise ZoteroError("instance_changed")

        module = _fake_import_module(freeze=freeze_zotero)
        code, stdout, stderr = self.run_zotero(self.PLAN_ARGS, module)
        self.assertEqual(code, 3)
        self.assertEqual(stdout, b"")
        self.assertEqual(stderr, "instance_changed\n")

        def freeze_unexpected(*args):
            raise RuntimeError("SYNTHETIC-PRIVATE-DETAIL")

        module = _fake_import_module(freeze=freeze_unexpected)
        with self.assertRaises(RuntimeError):
            self.run_zotero(self.PLAN_ARGS, module)

    def test_verify_status_controls_exit_code(self):
        cases = [
            ({"status": "complete"}, 0),
            ({"status": "incomplete"}, 4),
            ({"status": "inconsistent"}, 4),
            ({}, 4),
        ]
        for result, expected in cases:
            with self.subTest(result=result):
                module = _fake_import_module(
                    verify=lambda *args, result=result: result
                )
                code, stdout, stderr = self.run_zotero(
                    self.VERIFY_ARGS, module
                )
                self.assertEqual(code, expected)
                self.assertEqual(stderr, "")
                self.assertEqual(json.loads(stdout), result)

    def test_verify_failure_is_fixed_stderr(self):
        def verify(*args):
            raise _FakeImportFailure("inconsistent_output", True)

        module = _fake_import_module(verify=verify)
        code, stdout, stderr = self.run_zotero(
            self.VERIFY_ARGS, module
        )
        self.assertEqual(code, 4)
        self.assertEqual(stdout, b"")
        self.assertEqual(
            stderr, "inconsistent_output\npartial_output_possible\n"
        )

    def test_verify_non_mapping_result_is_not_masked(self):
        module = _fake_import_module(
            verify=lambda *args: ["not", "a", "map"]
        )
        with self.assertRaises(AttributeError):
            self.run_zotero(self.VERIFY_ARGS, module)


if __name__ == "__main__":
    unittest.main()
