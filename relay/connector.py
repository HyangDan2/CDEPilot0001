"""Common HCP API Connector — the only code in the Relay that talks to a Client.

Both the Manual Relay and the Path Relay hand their package to this
connector, so every delivery takes the same HTTP path:

  health -> protocol -> installed -> upload -> validate -> compatibility -> deploy -> result
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class ConnectorError(Exception):
    def __init__(self, code: str, message: str, status: int | None = None, body: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.body = code, message, status, body or {}


class HcpClientConnector:
    def __init__(self, base_url: str, token: str | None, timeout: float = 120.0):
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ConnectorError("E_TARGET_INVALID", f"target URL must be http(s)://host[:port]: {base_url}")
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        # Never route Relay -> Client traffic through an environment proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None,
                 stream_path: str | None = None, ok_statuses=(200, 201)) -> tuple[int, dict]:
        h = {"Accept": "application/json", "User-Agent": "hcp-relay"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        h.update(headers or {})
        fh = None
        if stream_path:
            fh = open(stream_path, "rb")
            data = fh
            h["Content-Length"] = str(os.path.getsize(stream_path))
            h["Content-Type"] = "application/octet-stream"
        else:
            data = body
            if body is not None:
                h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ConnectorError("E_TARGET_UNREACHABLE", f"cannot reach {self.base}: {reason}")
        finally:
            if fh:
                fh.close()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            payload = {"raw": raw[:200].decode("utf-8", "replace")}
        if status == 401:
            raise ConnectorError("E_TARGET_UNAUTHORIZED", "target rejected the Relay's token", status, payload)
        if status not in ok_statuses:
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            raise ConnectorError(err.get("code", f"HTTP_{status}"), err.get("message", f"HTTP {status}"), status, payload)
        return status, payload

    # --- HCP standard API ---
    def health(self) -> dict:
        return self._request("GET", "/hcp/v1/health")[1]

    def protocol(self) -> dict:
        return self._request("GET", "/hcp/v1/protocol")[1]

    def installed(self) -> dict:
        return self._request("GET", "/hcp/v1/installed")[1]

    def upload(self, package_path: str, name: str, sha256: str) -> tuple[int, dict]:
        return self._request("POST", "/hcp/v1/packages", stream_path=package_path,
                             headers={"X-HCP-Package-Name": name, "X-HCP-Package-SHA256": sha256}, ok_statuses=(201, 422))

    def validate(self, upload_id: str) -> tuple[int, dict]:
        return self._request("POST", f"/hcp/v1/packages/{upload_id}/validate", body=b"{}", ok_statuses=(200, 422))

    def compatibility(self, upload_id: str, action: str) -> tuple[int, dict]:
        return self._request("POST", f"/hcp/v1/packages/{upload_id}/compatibility",
                             body=json.dumps({"action": action}).encode(), ok_statuses=(200, 422))

    def deploy(self, upload_id: str, action: str, requested_by: str) -> tuple[int, dict]:
        return self._request("POST", "/hcp/v1/deployments", body=json.dumps({"upload_id": upload_id, "action": action}).encode(),
                             headers={"X-HCP-Requested-By": requested_by}, ok_statuses=(201, 422, 500))

    def deployment(self, dep_id: str) -> dict:
        return self._request("GET", f"/hcp/v1/deployments/{dep_id}")[1]

    def deployments(self, limit: int = 20) -> dict:
        return self._request("GET", f"/hcp/v1/deployments?limit={int(limit)}")[1]
