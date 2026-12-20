"""Standard-library HTTP transport for the Exposure API."""

import logging
import os
import re
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .contract import RequestError, canonical
from .service import Service


ASSETS = Path(__file__).with_name("dashboard")
DASHBOARD = {
    url: ((ASSETS / filename).read_bytes(), content_type)
    for url, filename, content_type in (
        ("/dashboard", "index.html", "text/html; charset=utf-8"),
        ("/dashboard.css", "dashboard.css", "text/css; charset=utf-8"),
        ("/dashboard.js", "dashboard.js", "text/javascript; charset=utf-8"),
        ("/dashboard-icon.svg", "icon.svg", "image/svg+xml"),
    )
}


class Server(ThreadingHTTPServer):
    request_queue_size = 1024

    def __init__(self, address, service):
        self.service = service
        super().__init__(address, Handler)

    def get_request(self):
        connection, address = super().get_request()
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return connection, address


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Exposure"
    sys_version = ""

    def _header(self, name):
        values = self.headers.get_all(name, ())
        if len(values) != 1:
            return None
        value = values[0]
        if "\r" in value or "\n" in value or "\x00" in value:
            return None
        try:
            return value.encode("latin-1").decode("utf-8")
        except UnicodeDecodeError:
            return value

    def _read_exact(self, length):
        chunks = bytearray()
        while len(chunks) < length:
            block = self.rfile.read(min(65_536, length - len(chunks)))
            if not block:
                raise ValueError("Short request body")
            chunks.extend(block)
        return bytes(chunks)

    def _chunked(self):
        chunks = bytearray()
        while True:
            line = self.rfile.readline(8193)
            if len(line) > 8192 or not line.endswith(b"\r\n"):
                raise ValueError("Invalid chunk header")
            size_text = line[:-2].split(b";", 1)[0]
            if not re.fullmatch(rb"[0-9A-Fa-f]+", size_text):
                raise ValueError("Invalid chunk size")
            size = int(size_text, 16)
            if size == 0:
                while True:
                    trailer = self.rfile.readline(8193)
                    if trailer == b"\r\n":
                        return bytes(chunks)
                    if len(trailer) > 8192 or not trailer.endswith(b"\r\n") or b":" not in trailer:
                        raise ValueError("Invalid chunk trailer")
            chunks.extend(self._read_exact(size))
            if self._read_exact(2) != b"\r\n":
                raise ValueError("Invalid chunk ending")

    def _body(self):
        encodings = self.headers.get_all("Transfer-Encoding", ())
        lengths = self.headers.get_all("Content-Length", ())
        if encodings:
            if lengths or len(encodings) != 1 or encodings[0].strip().lower() != "chunked":
                raise ValueError("Invalid transfer encoding")
            return self._chunked()
        if not lengths:
            return b""
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            raise ValueError("Invalid content length")
        return self._read_exact(int(lengths[0]))

    def _respond(self, status, payload, content_type="application/json"):
        if not isinstance(payload, bytes):
            payload = b"" if payload is None else canonical(payload).encode("ascii")
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
        if content_type.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD" and payload:
            self.wfile.write(payload)

    def _dispatch(self):
        path, _, query = self.path.partition("?")
        try:
            raw = self._body()
        except (OSError, ValueError):
            self.close_connection = True
            raw = b""
        content_type = "application/json"
        try:
            if self.command in ("GET", "HEAD") and path in DASHBOARD:
                response, content_type = DASHBOARD[path]
                status = 200
            else:
                status, response = self.server.service.handle(
                    self.command, path, query, self._header("Authorization"), self._header("Idempotency-Key"), raw
                )
        except Exception:
            logging.exception("Request failed")
            error = RequestError(500, "internal_error")
            status, response = error.status, error.response()
        try:
            self._respond(status, response, content_type)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _dispatch

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        error = RequestError(422, "validation_failed")
        self._respond(error.status, error.response())

    def log_message(self, _format, *_args):
        pass


def main():
    # The API treats days as exact, unbounded integers.
    sys.set_int_max_str_digits(0)
    service = Service(os.environ.get("EXPOSURE_DB", "data/exposure.sqlite3"))
    try:
        with Server(("0.0.0.0", int(os.environ.get("PORT", "8080"))), service) as server:
            server.serve_forever()
    finally:
        service.close()


if __name__ == "__main__":
    main()
