"""标准库 HTTP 入站：JSON API + `web/dist` 静态文件。

API 与静态资源共用同一个端口。进程内只有一份 ``AppState``，所有 API
请求串行执行；这是当前 SQLite/Memory 适配器下最小且正确的并发模型。
"""

from __future__ import annotations

import json
import mimetypes
import os
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from staybalance.adapters.web.handlers import ApiError, dispatch_api
from staybalance.adapters.web.state import AppState

MAX_BODY = 10 << 20
WEB_DIST = Path(__file__).resolve().parents[4] / "web" / "dist"


def _json_error(status: int, code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def _guess_type(path: Path) -> str:
    media_type, _ = mimetypes.guess_type(str(path))
    if media_type is None:
        return "application/octet-stream"
    if media_type.startswith("text/") or media_type in {
        "application/javascript",
        "application/json",
        "image/svg+xml",
    }:
        return f"{media_type}; charset=utf-8"
    return media_type


def create_handler(state: AppState, dist: Path = WEB_DIST):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "StayBalance/0.1"

        def log_message(self, fmt: str, *args: object) -> None:
            print(f"{self.address_string()} - {fmt % args}", flush=True)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_file(self, path: Path) -> None:
            body = path.read_bytes()
            self._send_bytes(200, body, _guess_type(path))

        def _read_body(self) -> bytes:
            length_header = self.headers.get("Content-Length")
            if length_header is None:
                raise ApiError(400, "bad_request", "Content-Length is required")
            try:
                length = int(length_header)
            except ValueError as exc:
                raise ApiError(400, "bad_request", "invalid Content-Length") from exc
            if length < 0:
                raise ApiError(400, "bad_request", "invalid Content-Length")
            if length > MAX_BODY:
                raise ApiError(413, "payload_too_large", "request body exceeds 10 MiB")
            return self.rfile.read(length)

        def _api(self, method: str, path: str) -> None:
            split = urlsplit(self.path)
            rest = split.path[len("/api/v1") :]
            try:
                body = self._read_body() if method in {"POST", "PATCH"} else b""
                with state.lock:
                    payload = dispatch_api(
                        method,
                        rest,
                        split.query,
                        body,
                        self.headers.get("Content-Type", ""),
                        state,
                    )
                self._send_json(200, payload)
            except ApiError as exc:
                self._send_json(exc.status, exc.payload())
            except Exception:
                traceback.print_exc()
                self._send_json(
                    500,
                    _json_error(500, "internal_error", "unexpected server error"),
                )

        def _static(self) -> None:
            split = urlsplit(self.path)
            relative = unquote(split.path).lstrip("/")
            if not relative:
                relative = "index.html"
            candidate = (dist / relative).resolve()
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                self._send_json(404, _json_error(404, "not_found", "not found"))
                return

            if candidate.is_file():
                self._send_file(candidate)
                return
            if not Path(relative).suffix:
                index = dist / "index.html"
                if index.is_file():
                    self._send_file(index)
                    return
            self._send_json(404, _json_error(404, "not_found", "not found"))

        def _dispatch(self, method: str) -> None:
            split = urlsplit(self.path)
            if split.path == "/api/v1" or split.path.startswith("/api/v1/"):
                self._api(method, split.path)
                return
            if method in {"GET", "HEAD"}:
                self._static()
                return
            self._send_json(
                405, _json_error(405, "method_not_allowed", "method not allowed")
            )

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_HEAD(self) -> None:
            self._dispatch("HEAD")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PATCH(self) -> None:
            self._dispatch("PATCH")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

    return Handler


def run_server(
    *,
    settings_file: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8787,
) -> None:
    state = AppState(settings_file)
    server = ThreadingHTTPServer((host, port), create_handler(state))
    server.daemon_threads = True
    print(
        f"StayBalance web on http://{host}:{server.server_address[1]} "
        f"(settings={state.settings_file})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server(host="127.0.0.1", port=int(os.getenv("STAYBALANCE_PORT", "8787")))
