"""Tiny HTTP application toolkit shared by HCP Relay and HCP Client.

Standard library only (``http.server``), so both servers run on a closed
network with nothing but Python 3.10+. Provides routing, JSON I/O, bearer
token auth, bounded request bodies, safe static file serving and an access
log. Configuration is always external (JSON file + environment).
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

COMMON_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-common")

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/markdown; charset=utf-8", ".md")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("image/svg+xml", ".svg")


class HttpError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


class Request:
    def __init__(self, handler: "Handler", method: str, path: str, query: dict, params: dict):
        self.handler, self.method, self.path, self.query, self.params = handler, method, path, query, params
        self.headers = handler.headers

    def arg(self, name: str, default=None):
        v = self.query.get(name)
        return v[0] if v else default

    def body_stream_to(self, dest_path: str, max_bytes: int) -> int:
        length = self.headers.get("Content-Length")
        if length is None:
            raise HttpError(411, "E_LENGTH_REQUIRED", "Content-Length required")
        try:
            n = int(length)
        except ValueError:
            raise HttpError(400, "E_BAD_REQUEST", "invalid Content-Length")
        if n < 0 or n > max_bytes:
            raise HttpError(413, "E_TOO_LARGE", f"body exceeds {max_bytes} bytes")
        remaining = n
        self.handler._body_read = True
        with open(dest_path, "wb") as out:
            while remaining:
                chunk = self.handler.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise HttpError(400, "E_BAD_REQUEST", "request body truncated")
                out.write(chunk)
                remaining -= len(chunk)
        return n

    def json(self, max_bytes: int = 1024 * 1024) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > max_bytes:
            raise HttpError(413, "E_TOO_LARGE", "JSON body too large")
        self.handler._body_read = True
        raw = self.handler.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "E_BAD_REQUEST", "body must be JSON")
        if not isinstance(data, dict):
            raise HttpError(400, "E_BAD_REQUEST", "body must be a JSON object")
        return data


class Response:
    def __init__(self, status: int = 200, body=None, headers: dict | None = None, file: str | None = None):
        self.status, self.body, self.headers, self.file = status, body, headers or {}, file


class App:
    """Route table + auth policy. ``routes``: (method, pattern, handler, needs_auth)."""

    def __init__(self, name: str, web_dir: str | None, auth_token: str | None, log_path: str | None = None):
        self.name = name
        self.web_dir = os.path.realpath(web_dir) if web_dir else None
        self.auth_token = auth_token
        self.routes: list[tuple[str, re.Pattern, callable, bool]] = []
        self.static_mounts: list[tuple[str, callable]] = []
        self.log_path = log_path
        self._log_lock = threading.Lock()

    def route(self, method: str, pattern: str, auth: bool = True):
        rx = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

        def deco(fn):
            self.routes.append((method, rx, fn, auth))
            return fn

        return deco

    def mount(self, prefix: str, resolver) -> None:
        """Serve files under ``prefix``; ``resolver(rest) -> directory or None``."""
        self.static_mounts.append((prefix, resolver))

    def check_auth(self, req: Request) -> None:
        if not self.auth_token:
            return
        header = req.headers.get("Authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        if not token or not hmac.compare_digest(token.encode(), self.auth_token.encode()):
            raise HttpError(401, "E_UNAUTHORIZED", "missing or invalid bearer token")

    def log(self, line: str) -> None:
        if not self.log_path:
            return
        with self._log_lock:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")


def safe_join(root: str, rel: str) -> str | None:
    root = os.path.realpath(root)
    rel = rel.lstrip("/")
    if "\\" in rel or "\x00" in rel:
        return None
    parts = [p for p in rel.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None
    target = os.path.realpath(os.path.join(root, *parts)) if parts else root
    if target != root and not target.startswith(root + os.sep):
        return None
    return target


class Handler(BaseHTTPRequestHandler):
    server_version = "HCP"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    app: App = None  # set by make_server

    def log_message(self, fmt, *args):  # route to the app's access log instead of stderr
        pass

    def _send(self, resp: Response) -> None:
        if resp.file:
            ctype = mimetypes.guess_type(resp.file)[0] or "application/octet-stream"
            size = os.path.getsize(resp.file)
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in resp.headers.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                with open(resp.file, "rb") as fh:
                    shutil.copyfileobj(fh, self.wfile, 1024 * 1024)
            return
        data = json.dumps(resp.body, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(resp.status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in resp.headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _handle(self):
        app = self.app
        self._body_read = False
        started = time.time()
        status = 500
        try:
            url = urlsplit(self.path)
            path = unquote(url.path)
            query = parse_qs(url.query)
            resp = None
            for method, rx, fn, needs_auth in app.routes:
                m = rx.match(path)
                if m and (method == self.command or (method == "GET" and self.command == "HEAD")):
                    req = Request(self, self.command, path, query, m.groupdict())
                    if needs_auth:
                        app.check_auth(req)
                    out = fn(req)
                    resp = out if isinstance(out, Response) else Response(200, out)
                    break
            else:
                if any(rx.match(path) for _, rx, _, _ in app.routes):
                    raise HttpError(405, "E_METHOD_NOT_ALLOWED", f"{self.command} not allowed on {path}")
                if self.command not in ("GET", "HEAD"):
                    raise HttpError(404, "E_NOT_FOUND", f"no route for {self.command} {path}")
                resp = self._static(path)
            status = resp.status
            self._send(resp)
        except HttpError as exc:
            status = exc.status
            body = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
            if exc.details is not None:
                body["error"]["details"] = exc.details
            self._drain()
            self._send(Response(exc.status, body))
        except (BrokenPipeError, ConnectionResetError):
            status = 499
        except Exception as exc:  # noqa: BLE001 - last-resort guard; never leak a traceback to clients
            status = 500
            traceback.print_exc(file=sys.stderr)
            self._send(Response(500, {"ok": False, "error": {"code": "E_INTERNAL", "message": type(exc).__name__}}))
        finally:
            app.log(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "client": self.client_address[0],
                                "method": self.command, "path": self.path.split("?")[0], "status": status,
                                "ms": int((time.time() - started) * 1000)}))

    def _drain(self):
        # Read (and discard) an unread body so the connection stays usable.
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if 0 < n <= 64 * 1024 * 1024 and not getattr(self, "_body_read", False):
            try:
                self.rfile.read(n)
            except OSError:
                self.close_connection = True
        elif n and not getattr(self, "_body_read", False):
            self.close_connection = True

    def _static(self, path: str) -> Response:
        app = self.app
        for prefix, resolver in app.static_mounts:
            if path == prefix.rstrip("/"):
                return Response(301, {"redirect": prefix}, {"Location": prefix})
            if path.startswith(prefix):
                rest = path[len(prefix):]
                root, rel = resolver(rest)
                if root is None:
                    raise HttpError(404, "E_NOT_FOUND", "not found")
                return self._file(root, rel)
        if app.web_dir:
            if path == "/assets/base.css" and not os.path.isfile(os.path.join(app.web_dir, "assets", "base.css")):
                return self._file(COMMON_WEB, "base.css")
            return self._file(app.web_dir, path)
        raise HttpError(404, "E_NOT_FOUND", "not found")

    def _file(self, root: str, rel: str) -> Response:
        target = safe_join(root, rel)
        if target is None:
            raise HttpError(400, "E_BAD_PATH", "invalid path")
        if os.path.isdir(target):
            if rel and not rel.endswith("/"):
                return Response(301, {"redirect": self.path.split("?")[0] + "/"}, {"Location": self.path.split("?")[0] + "/"})
            target = os.path.join(target, "index.html")
        if not os.path.isfile(target):
            raise HttpError(404, "E_NOT_FOUND", "not found")
        return Response(200, file=target)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = _handle


def make_server(app: App, host: str, port: int) -> ThreadingHTTPServer:
    handler = type(f"{app.name}Handler", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd


def load_config(path: str, required: tuple[str, ...]) -> dict:
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    base = os.path.dirname(os.path.abspath(path))
    missing = [k for k in required if k not in cfg]
    if missing:
        raise SystemExit(f"config {path}: missing {missing}")
    cfg["_config_dir"] = base
    return cfg


def resolve_path(cfg: dict, value: str) -> str:
    """Config paths may be relative to the config file."""
    value = os.path.expandvars(os.path.expanduser(value))
    return value if os.path.isabs(value) else os.path.normpath(os.path.join(cfg["_config_dir"], value))


def resolve_secret(cfg: dict, key: str) -> str | None:
    """``<key>`` may be given as ``<key>_env`` (env var name) or ``<key>_file`` (path). Literal values also work."""
    if cfg.get(f"{key}_env"):
        return os.environ.get(cfg[f"{key}_env"]) or None
    if cfg.get(f"{key}_file"):
        with open(resolve_path(cfg, cfg[f"{key}_file"]), encoding="utf-8") as fh:
            return fh.read().strip() or None
    return cfg.get(key) or None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def serve(app: App, host: str, port: int, banner: str) -> None:
    httpd = make_server(app, host, port)
    print(f"{banner} listening on http://{host}:{httpd.server_address[1]}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


__all__ = ["App", "HttpError", "Request", "Response", "serve", "load_config", "resolve_path", "resolve_secret", "new_token", "HTTPStatus"]
