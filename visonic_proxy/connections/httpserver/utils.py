#
# Licensed to the Apache Software Foundation (ASF) under one or more
# contributor license agreements.  See the NOTICE file distributed with
# this work for additional information regarding copyright ownership.
# The ASF licenses this file to You under the Apache License, Version 2.0
# (the "License"); you may not use this file except in compliance with
# the License.  You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
from __future__ import annotations

import asyncio
from collections.abc import Generator, KeysView
from dataclasses import dataclass
from http import HTTPStatus
import logging
import os
from time import monotonic
from urllib.parse import parse_qs


class HttpHeaders:
    def __init__(self) -> None:
        self._headers = {}

    def set(self, key, value):
        self._headers[key.lower()] = [value]
        return self

    def add(self, key, value):
        self._headers.setdefault(key.lower(), []).append(value)
        return self

    def get_list(self, key):
        return self._headers.get(key.lower())

    def get(self, key, default=None, transform=lambda x: x):
        v = self.get_list(key)
        return transform(v[0]) if v else default

    def merge(self, other):
        if isinstance(other, HttpHeaders):
            for k, values in other._headers.items():
                self._headers.setdefault(k, []).extend(values)
        else:
            for k, v in other.items():
                hlist = self._headers.setdefault(k, [])
                if isinstance(v, list):
                    hlist.extend(v)
                else:
                    hlist.append(v)

    def keys(self) -> KeysView:
        return self._headers.keys()

    def items(self) -> Generator[tuple[str, str]]:
        for k, values in self._headers.items():
            for v in values:
                yield k, v

    def __len__(self) -> int:
        return sum(len(values) for values in self._headers.values())

    def __getitem__(self, key):
        return self._headers[key.lower()]

    def __repr__(self) -> str:
        return repr(self._headers)


@dataclass
class HttpRequest:
    stamp: float
    method: str
    path: str
    query_params: dict[str, list[str]]
    version: str
    headers: HttpHeaders
    body: bytes | None = None


@dataclass
class HttpResponse:
    status_code: int
    headers: HttpHeaders | None = None
    body: bytes | None = None
    file_path: str | None = None


def _clean_path(path):
    # gh-87389: The purpose of replacing '//' with '/' is to protect
    # against open redirect attacks possibly triggered if the path starts
    # with '//' because http clients treat //path as an absolute URI
    # without scheme (similar to http://path) rather than a path.
    if path.startswith("//"):
        path = "/" + path.lstrip("/")  # Reduce to a single /
    return path


def _parse_path(path):
    index = path.find("?")
    if index < 0:
        return path, {}
    return path[:index], parse_qs(path[index + 1 :])


# Safety limit against OOM/DoS. PIR film frames are uploaded one per request, but a
# panel may also send a whole film in a single body, so keep some head room.
MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MiB

CONTINUE_RESPONSE = b"HTTP/1.1 100 Continue\r\n\r\n"


class HttpBadRequestError(Exception):
    """Raised when an incoming HTTP request is malformed."""


class HttpPayloadTooLargeError(Exception):
    """Raised when an incoming HTTP request exceeds MAX_CONTENT_LENGTH."""


async def _read_chunked_body(
    reader: asyncio.StreamReader, timeout: float, max_content_length: int
) -> bytes | None:
    """Read a Transfer-Encoding: chunked body, honouring max_content_length."""
    body = bytearray()
    while True:
        line = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout)
        if not line:
            raise HttpBadRequestError("Truncated chunked body")
        size_token = line.strip().split(b";", 1)[0].strip()
        try:
            chunk_size = int(size_token, 16)
        except ValueError as ex:
            raise HttpBadRequestError("Invalid chunk size") from ex
        if chunk_size < 0:
            raise HttpBadRequestError("Negative chunk size")
        if chunk_size == 0:
            # Consume optional trailers up to the terminating empty line.
            while True:
                trailer = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout)
                if not trailer or trailer == b"\r\n":
                    return bytes(body) or None
        if len(body) + chunk_size > max_content_length:
            raise HttpPayloadTooLargeError(
                f"Chunked body exceeds limit {max_content_length}"
            )
        body.extend(await asyncio.wait_for(reader.readexactly(chunk_size), timeout))
        await asyncio.wait_for(reader.readexactly(2), timeout)  # trailing CRLF


async def http_parser(
    reader: asyncio.StreamReader,
    timeout: float,
    http_trace: bool = True,
    max_content_length: int = MAX_CONTENT_LENGTH,
    body_timeout: float | None = None,
    writer: asyncio.StreamWriter | None = None,
) -> HttpRequest | None:
    try:
        line = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout)
    except TimeoutError:
        return None

    if not line:
        return None

    words = line.decode("latin-1").split()
    if len(words) < 3:
        raise HttpBadRequestError("Malformed HTTP request line")

    method, path, version = (words[0], words[1], words[2])
    path = _clean_path(path)
    path, query_params = _parse_path(path)

    headers = HttpHeaders()
    while True:
        line = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout)
        if not line or line == b"\r\n":
            break

        decoded_line = line.decode("latin-1")
        if ":" not in decoded_line:
            raise HttpBadRequestError("Malformed HTTP header line")
        key, value = decoded_line.split(":", 1)
        headers.add(key.strip(), value.strip())

    # Answer Expect: 100-continue so clients that wait for it send the body at all.
    if (headers.get("expect") or "").lower() == "100-continue" and writer is not None:
        writer.write(CONTINUE_RESPONSE)
        await writer.drain()

    if body_timeout is None:
        body_timeout = timeout

    transfer_encoding = (headers.get("transfer-encoding") or "").lower()
    if "chunked" in transfer_encoding:
        body = await _read_chunked_body(reader, body_timeout, max_content_length)
        content_length = len(body or b"")
    else:
        raw_content_length = headers.get("content-length")
        if raw_content_length is not None:
            try:
                content_length = int(raw_content_length)
            except ValueError as ex:
                raise HttpBadRequestError("Invalid Content-Length header") from ex
            if content_length < 0:
                raise HttpBadRequestError("Negative Content-Length header")
            if content_length > max_content_length:
                raise HttpPayloadTooLargeError(
                    f"Content-Length {content_length} exceeds limit {max_content_length}"
                )
        else:
            content_length = -1

        if content_length > 0:
            body = await asyncio.wait_for(
                reader.readexactly(content_length), body_timeout
            )
        else:
            body = None

    request = HttpRequest(monotonic(), method, path, query_params, version, headers, body)
    if http_trace:
        dump_http_request(request)
    return request


async def http_send_response(
    writer: asyncio.StreamWriter,
    request: HttpRequest,
    response: HttpResponse,
    http_trace: bool = True,
    keep_alive: bool = False,
) -> HttpRequest:
    http_status = HTTPStatus(response.status_code)
    headers = response.headers or HttpHeaders()

    content_length = 0
    if response.body:
        content_length = len(response.body)
    elif response.file_path:
        content_length = os.stat(response.file_path).st_size
    headers.set("content-length", content_length)
    headers.set("connection", "keep-alive" if keep_alive else "close")

    if http_trace:
        dump_http_response(request, response)

    writer.write(f"HTTP/1.1 {http_status.value} {http_status.phrase}\r\n".encode())
    for key, value in headers.items():
        writer.write(f"{key}: {value}\r\n".encode())
    writer.write(b"\r\n")
    if response.body:
        writer.write(response.body)
    elif response.file_path:
        await writer.drain()
        with open(response.file_path, "rb") as fd:
            await asyncio.get_event_loop().sendfile(writer.transport, fd, 0, fallback=True)
    await writer.drain()


http_logger = logging.getLogger("http_trace")


def _dump_http_body(tag: str, headers: HttpHeaders, body: bytes | None):
    content_type = headers.get("content-type")
    if body:
        if content_type and content_type.startswith("text/") or content_type == "application/json":
            http_logger.debug("%s: length:%s: %s", tag, len(body), body)
        else:
            http_logger.debug("%s: length:%s", tag, len(body))
    else:
        http_logger.debug("%s: length:0 NO-BODY", tag)


def dump_http_request(request: HttpRequest):
    http_logger.debug("REQ: %s %s", request.method, request.path)
    http_logger.debug("REQ-HEADERS: %s", dict(request.headers.items()))
    _dump_http_body("REQ-BODY", request.headers, request.body)


def dump_http_response(request: HttpRequest, response: HttpResponse):
    http_logger.debug("RESP: %s %s %s execTime:%s", response.status_code, request.method, request.path, monotonic() - request.stamp)
    http_logger.debug("RESP-HEADERS: %s", dict(response.headers.items()))
    _dump_http_body("RESP-BODY", response.headers, response.body)
