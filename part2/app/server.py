"""HTTP API for the lab queue.

Bodies are plain text, not JSON:
  GET  /health                  200  ok
  POST /join   {"name": "..."}  200  ticket number, or 400 if the name is rejected
  POST /next                    200  name, or 404 empty

Listen on PORT (default 8000). The queue file is DATA_DIR/queue.txt
(DATA_DIR defaults to /data). main() must bind 0.0.0.0 so the published
port is reachable. serve() must use the host it is given.
"""
#small change
from __future__ import annotations

import json
import os
import socket
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app import queue as file_queue

MAX_BODY = 64 * 1024
HOSTNAME = socket.gethostname()  # container id -> shows which replica served a request


class FileBackend:
    """Default backend: the file protected by flock in app/queue.py."""

    name = "file"

    def __init__(self, data_dir: str) -> None:
        self.path = Path(data_dir) / "queue.txt"

    def join(self, name: str) -> int:
        return file_queue.join(self.path, name)

    def take(self) -> str:
        return file_queue.take(self.path)


class BackendUnavailable(Exception):
    """The storage backend cannot be reached (maps to HTTP 503)."""


def make_backend(data_dir: str):
    if os.environ.get("QUEUE_BACKEND", "file") == "redis":
        from app.redis_backend import RedisBackend  # lazy: needs the 'redis' package

        return RedisBackend.from_env()
    return FileBackend(data_dir)


def make_handler(backend, metrics=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "LabQueue/1.0"

        # ---- helpers -------------------------------------------------------
        def _send(
            self, status: int, body: str, content_type: str = "text/plain; charset=utf-8"
        ) -> None:
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            self._status = status

        def _read_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self.close_connection = True
                return b""
            return self.rfile.read(length) if length else b""

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write(f"[{HOSTNAME}] {self.address_string()} {fmt % args}\n")

        # ---- routing -------------------------------------------------------
        def _route(self, method: str) -> None:
            start = time.perf_counter()
            self._status = 500
            route = self.path.split("?", 1)[0]
            try:
                body = self._read_body() if method == "POST" else b""
                self._dispatch(method, route, body)
            except BackendUnavailable:
                self._send(503, "backend unavailable")
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # never leak a traceback to the client
                self._send(500, "internal error")
            finally:
                if metrics is not None:
                    metrics.observe_request(
                        method, route, self._status, time.perf_counter() - start
                    )

        def _dispatch(self, method: str, route: str, body: bytes) -> None:
            if route == "/health":
                if method == "GET":
                    return self._send(200, "ok")
                return self._send(405, "method not allowed")
            if route == "/join":
                if method != "POST":
                    return self._send(405, "method not allowed")
                return self._join(body)
            if route == "/next":
                if method != "POST":
                    return self._send(405, "method not allowed")
                try:
                    return self._send(200, backend.take())
                except LookupError:
                    return self._send(404, "empty")
            if route == "/metrics" and metrics is not None:
                if method != "GET":
                    return self._send(405, "method not allowed")
                text, ctype = metrics.render()
                return self._send(200, text, ctype)
            return self._send(404, "not found")

        def _join(self, body: bytes) -> None:
            try:
                data = json.loads(body.decode("utf-8"))
                name = data["name"]
                if not isinstance(name, str):
                    raise ValueError("name must be a string")
                ticket = backend.join(name)
            except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                # json.JSONDecodeError is a ValueError; queue.join raises ValueError for bad names
                return self._send(400, "invalid name")
            return self._send(200, str(ticket))

        def do_GET(self) -> None:
            self._route("GET")

        def do_POST(self) -> None:
            self._route("POST")

        def do_PUT(self) -> None:
            self._route("PUT")

        def do_DELETE(self) -> None:
            self._route("DELETE")

    return Handler


class QueueServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256  # default is 5: 200 simultaneous clients would overflow the backlog


def serve(host: str, port: int, data_dir: str) -> None:
    """Listen until the process is stopped. Use join and take from app.queue."""
    backend = make_backend(data_dir)
    metrics = None
    if os.environ.get("METRICS_ENABLED") == "1":
        from app.metrics import Metrics  # lazy: needs the 'prometheus_client' package

        metrics = Metrics(backend)
        backend.metrics = metrics
    with QueueServer((host, port), make_handler(backend, metrics)) as httpd:
        httpd.serve_forever()


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    data_dir = os.environ.get("DATA_DIR", "/data")
    serve("0.0.0.0", port, data_dir)


if __name__ == "__main__":
    main()
