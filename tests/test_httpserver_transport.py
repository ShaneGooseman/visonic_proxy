"""Tests for the panel-facing HTTP transport.

Covers the behaviours PIR camera film uploads depend on: several requests on one
TLS connection, `Connection: close` handling, chunked bodies, `Expect: 100-continue`
and the separate body-read budget.
"""

import asyncio
import unittest

try:
    from tests._stubs import install_missing_stubs
except ImportError:
    from _stubs import install_missing_stubs

install_missing_stubs()

from visonic_proxy.connections.httpserver.server import HttpServer, uri_pattern_mapping
from visonic_proxy.connections.httpserver.utils import (
    HttpResponse,
    http_parser,
)
from visonic_proxy.proxy import Proxy


class FakeWriter:
    """Minimal stand-in for asyncio.StreamWriter."""

    def __init__(self):
        self.data = bytearray()
        self.closed = False

    def write(self, data):
        self.data.extend(data)

    async def drain(self):
        return None

    def close(self):
        self.closed = True

    async def wait_closed(self):
        return None


class DummyHandler:
    """Handler that records every request and answers 200."""

    def __init__(self):
        self.calls = []

    @uri_pattern_mapping("(.*?)", "POST")
    async def default(self, request):
        self.calls.append(request)
        return HttpResponse(200, None, b"ok")


def _post(path: str, body: bytes, extra_headers: bytes = b"") -> bytes:
    return (
        b"POST " + path.encode() + b" HTTP/1.1\r\nHost: panel\r\n"
        + extra_headers
        + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    )


class TestHttpTransport(unittest.IsolatedAsyncioTestCase):
    """Panel <-> proxy HTTPS transport behaviours."""

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.proxy = Proxy(self.loop, None)
        self.proxy.config.PROXY_MODE = True
        self.handler = DummyHandler()
        self.server = HttpServer(self.proxy)
        self.server.add_handler(self.handler)

    async def _serve(self, payload: bytes) -> tuple[FakeWriter, asyncio.StreamReader]:
        reader = asyncio.StreamReader()
        reader.feed_data(payload)
        reader.feed_eof()
        writer = FakeWriter()
        await self.server._handle_client(reader, writer)
        return writer, reader

    async def test_serves_several_requests_on_one_connection(self):
        """A panel reusing one TLS socket for film frames must get every frame relayed."""
        frame = b"serial: 1\r\nframeNum: 0\r\ndata: 3\r\n" + b"\xff\xd8JPEG"
        writer, _ = await self._serve(_post("/scripts/pir_film.php", frame) * 3)

        self.assertEqual(len(self.handler.calls), 3)
        self.assertTrue(all(call.body == frame for call in self.handler.calls))
        self.assertEqual(writer.data.count(b"HTTP/1.1 200 OK"), 3)
        self.assertTrue(writer.closed)

    async def test_connection_close_is_honoured(self):
        """`Connection: close` must serve one request, then stop and answer accordingly."""
        payload = _post("/scripts/pir_film.php", b"x", b"Connection: close\r\n") * 2
        writer, _ = await self._serve(payload)

        self.assertEqual(len(self.handler.calls), 1)
        self.assertIn(b"connection: close", writer.data.lower())

    async def test_chunked_upload_body_is_reassembled(self):
        """A chunked film body must reach the handler intact instead of being dropped."""
        body = b"serial: 42\r\nframeNum: 1\r\ndata: 6\r\n" + b"JPEGDATA"
        chunked = (
            b"POST /scripts/pir_film.php HTTP/1.1\r\nHost: panel\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
            b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        )
        await self._serve(chunked)

        self.assertEqual(len(self.handler.calls), 1)
        self.assertEqual(self.handler.calls[0].body, body)

    async def test_expect_100_continue_is_answered(self):
        """The interim 100 Continue must be sent before the body is read."""
        body = b"x" * 16
        payload = (
            b"POST /scripts/pir_film.php HTTP/1.1\r\nHost: panel\r\n"
            b"Expect: 100-continue\r\nContent-Length: 16\r\n\r\n" + body
        )
        writer, _ = await self._serve(payload)

        self.assertIn(b"HTTP/1.1 100 Continue\r\n\r\n", writer.data)
        self.assertLess(
            writer.data.index(b"HTTP/1.1 100 Continue"), writer.data.index(b"200 OK")
        )
        self.assertEqual(self.handler.calls[0].body, body)

    async def test_body_read_uses_its_own_budget(self):
        """A body that arrives later than the header budget but inside the body budget is accepted."""
        reader = asyncio.StreamReader()
        reader.feed_data(
            b"POST /scripts/pir_film.php HTTP/1.1\r\nHost: panel\r\n"
            b"Content-Length: 4\r\n\r\n"
        )
        self.server.read_timeout = 0.05
        self.server.body_timeout = 1.0
        writer = FakeWriter()

        async def dribble():
            await asyncio.sleep(0.2)
            reader.feed_data(b"JPEG")
            reader.feed_eof()

        task = asyncio.create_task(dribble())
        await self.server._handle_client(reader, writer)
        await task

        self.assertEqual(len(self.handler.calls), 1)
        self.assertEqual(self.handler.calls[0].body, b"JPEG")

    async def test_parser_raises_when_body_exceeds_body_budget(self):
        """A stalled body must raise, never be forwarded as an empty request."""
        reader = asyncio.StreamReader()
        reader.feed_data(
            b"POST /scripts/pir_film.php HTTP/1.1\r\nHost: panel\r\n"
            b"Content-Length: 10\r\n\r\n"
        )
        with self.assertRaises(TimeoutError):
            await http_parser(reader, timeout=1.0, http_trace=False, body_timeout=0.05)


if __name__ == "__main__":
    unittest.main()
