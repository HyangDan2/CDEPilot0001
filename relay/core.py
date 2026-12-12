"""HCP Relay core: Manual / Path adapters, target configuration, delivery jobs.

* Manual Relay Adapter — a supervisor uploads a package file through the UI.
* Path Relay Adapter — the Relay reads a package from an approved directory
  (e.g. an RDP-redirected drive such as ``\\\\tsclient\\D\\HCP\\Releases``).
  Only directories inside ``path_relay.allowed_roots`` can be read; the
  Relay never changes permissions or works around OS / RDP policy.

Both adapters produce the same *staged package*, which the Common HCP API
Connector then delivers to a configured target Client. Every delivery is an
explicit supervisor request (a job); there is no automatic import or
cross-network synchronisation.
"""

from __future__ import annotations

import datetime as _dt
import json
import ntpath
import os
import shutil
import threading
import uuid
from urllib.parse import urlsplit

from hcp import SUPPORTED_PROTOCOL_VERSIONS
from hcp.manifest import summary
from hcp.package import manifest_bytes, read_sidecar, verify

from relay.connector import ConnectorError, HcpClientConnector


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_json(path: str, obj) -> None:
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


class RelayError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _norm(p: str) -> str:
    """Normalise a local or UNC path for prefix comparison (case-insensitive on Windows)."""
    if p.startswith("\\\\") or (len(p) > 1 and p[1] == ":") or "\\" in p:
        return ntpath.normcase(ntpath.normpath(p))
    return os.path.normcase(os.path.realpath(p))


def _within(path: str, root: str) -> bool:
    np_, nr = _norm(path), _norm(root)
    sep = "\\" if "\\" in nr or nr.startswith("\\\\") else os.sep
    return np_ == nr or np_.startswith(nr.rstrip(sep) + sep)


class RelayCore:
    def __init__(self, cfg: dict, data_dir: str, resolve_path, resolve_secret, instance: str):
        self.cfg = cfg
        self.data = os.path.realpath(data_dir)
        self.instance = instance
        self._resolve_path = resolve_path
        self._resolve_secret = resolve_secret
        self.lock = threading.RLock()
        for d in ("staged", "jobs"):
            os.makedirs(os.path.join(self.data, d), exist_ok=True)
        pr = cfg.get("path_relay", {}) or {}
        self.path_sources = [str(s) for s in pr.get("sources", [])]
        self.allowed_roots = [str(r) for r in pr.get("allowed_roots", [])] or list(self.path_sources)
        self.allowed_hosts = {h.lower() for h in cfg.get("allowed_target_hosts", [])}
        self.timeout = float(cfg.get("client_timeout_s", 120))

    # ------------------------------------------------------------------ targets
    def _config_targets(self) -> list[dict]:
        out = []
        for t in self.cfg.get("targets", []):
            token = self._resolve_secret(t, "token")
            out.append({"name": t["name"], "url": t["url"], "token": token, "source": "config"})
        return out

    def _ui_targets(self) -> list[dict]:
        return _read_json(os.path.join(self.data, "targets.json"), [])

    def targets(self) -> list[dict]:
        return self._config_targets() + [dict(t, source="ui") for t in self._ui_targets()]

    def public_targets(self) -> list[dict]:
        return [{"name": t["name"], "url": t["url"], "source": t["source"], "has_token": bool(t.get("token"))} for t in self.targets()]

    def target(self, name: str) -> dict:
        for t in self.targets():
            if t["name"] == name:
                return t
        raise RelayError("E_TARGET_UNKNOWN", f"unknown target {name!r}", 404)

    def save_target(self, name: str, url: str, token: str | None) -> dict:
        if not name or len(name) > 64 or not all(c.isalnum() or c in "-_." for c in name):
            raise RelayError("E_BAD_REQUEST", "target name: 1-64 letters, digits, - _ .")
        parts = urlsplit(url or "")
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise RelayError("E_BAD_REQUEST", "target URL must be http(s)://host:port")
        if parts.path not in ("", "/") or parts.query or parts.username:
            raise RelayError("E_BAD_REQUEST", "target URL must not contain a path, query or credentials")
        if parts.hostname.lower() not in self.allowed_hosts:
            raise RelayError("E_TARGET_NOT_ALLOWED",
                             f"host {parts.hostname} is not in allowed_target_hosts of the Relay configuration", 403)
        if any(t["name"] == name and t["source"] == "config" for t in self.targets()):
            raise RelayError("E_BAD_REQUEST", "a configured target with this name exists; edit the config file instead")
        with self.lock:
            items = [t for t in self._ui_targets() if t["name"] != name]
            prev = next((t for t in self._ui_targets() if t["name"] == name), {})
            items.append({"name": name, "url": url.rstrip("/"), "token": token if token else prev.get("token")})
            _write_json(os.path.join(self.data, "targets.json"), items)
            try:
                os.chmod(os.path.join(self.data, "targets.json"), 0o600)
            except OSError:
                pass
        return {"name": name, "url": url.rstrip("/")}

    def connector(self, name: str) -> HcpClientConnector:
        t = self.target(name)
        return HcpClientConnector(t["url"], t.get("token"), self.timeout)

    def check_target(self, name: str) -> dict:
        t = self.target(name)
        out = {"target": name, "url": t["url"], "checked_at": now(), "reachable": False}
        try:
            con = self.connector(name)
            out["health"] = con.health()
            out["reachable"] = True
            proto = con.protocol()
            out["protocol"] = proto
            out["protocol_compatible"] = bool(set(proto.get("supported_versions", [])) & set(SUPPORTED_PROTOCOL_VERSIONS))
            out["installed"] = con.installed()
            out["authorized"] = True
        except ConnectorError as exc:
            out["error"] = {"code": exc.code, "message": exc.message}
            out["authorized"] = exc.code != "E_TARGET_UNAUTHORIZED"
        return out

    # ------------------------------------------------------------------ staging
    def _stage(self, src_tmp: str, source: str, original_name: str, source_path: str | None, sidecar: str | None) -> dict:
        sid = uuid.uuid4().hex
        dest = os.path.join(self.data, "staged", sid + ".hcp")
        os.replace(src_tmp, dest)
        res = verify(dest, None)
        rec = {
            "staged_id": sid,
            "source": source,
            "source_path": source_path,
            "original_name": original_name,
            "staged_at": now(),
            "sha256": res.package_sha256,
            "size": res.package_bytes,
            "sidecar_sha256": sidecar,
            "sidecar_match": (sidecar == res.package_sha256) if sidecar else None,
            "verification": res.to_dict(),
            "package": summary(res.manifest) if res.manifest else None,
        }
        if sidecar and sidecar != res.package_sha256:
            rec["verification"] = {**rec["verification"], "ok": False, "code": "E_CHECKSUM_MISMATCH",
                                   "errors": [f"package sha256 {res.package_sha256} != sidecar {sidecar}"]}
        _write_json(os.path.join(self.data, "staged", sid + ".json"), rec)
        return rec

    def stage_upload(self, tmp_file: str, original_name: str, sidecar: str | None) -> dict:
        name = os.path.basename((original_name or "package.hcp").replace("\\", "/"))[:200]
        return self._stage(tmp_file, "manual", name, None, (sidecar or "").strip().lower() or None)

    def staged(self, sid: str) -> dict:
        if not sid or len(sid) != 32 or not all(c in "0123456789abcdef" for c in sid):
            raise RelayError("E_NOT_FOUND", "unknown staged package", 404)
        rec = _read_json(os.path.join(self.data, "staged", sid + ".json"))
        if rec is None:
            raise RelayError("E_NOT_FOUND", "unknown staged package", 404)
        return rec

    def list_staged(self) -> list[dict]:
        d = os.path.join(self.data, "staged")
        recs = [_read_json(os.path.join(d, n)) for n in os.listdir(d) if n.endswith(".json")]
        recs = [r for r in recs if r]
        recs.sort(key=lambda r: r["staged_at"], reverse=True)
        return recs

    # --------------------------------------------------------------- path relay
    def path_config(self) -> dict:
        return {"sources": self.path_sources, "allowed_roots": self.allowed_roots}

    def _check_dir(self, path: str) -> str:
        if not isinstance(path, str) or not path.strip():
            raise RelayError("E_BAD_REQUEST", "path is required")
        path = path.strip()
        if not any(_within(path, r) for r in self.allowed_roots):
            raise RelayError("E_PATH_NOT_ALLOWED", f"{path} is outside the approved Path Relay roots", 403)
        return path

    def check_path(self, path: str) -> dict:
        path = self._check_dir(path)
        out = {"path": path, "exists": False, "readable": False, "checked_at": now()}
        try:
            out["exists"] = os.path.isdir(path)
            if not out["exists"]:
                out["error"] = {"code": "E_PATH_NOT_FOUND", "message": f"directory not found or not mounted: {path}"}
                return out
            os.listdir(path)
            out["readable"] = True
        except PermissionError as exc:
            out["error"] = {"code": "E_PATH_ACCESS_DENIED",
                            "message": f"access denied by the operating system / session policy: {exc.strerror or exc}"}
        except OSError as exc:
            out["error"] = {"code": "E_PATH_UNAVAILABLE", "message": f"{exc.strerror or exc}"}
        return out

    def list_path(self, path: str) -> dict:
        info = self.check_path(path)
        if not info["readable"]:
            err = info.get("error", {"code": "E_PATH_UNAVAILABLE", "message": "not readable"})
            raise RelayError(err["code"], err["message"], 403 if err["code"] == "E_PATH_ACCESS_DENIED" else 404)
        items = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            if not name.endswith(".hcp") or not os.path.isfile(full):
                continue
            item = {"file": name, "size": os.path.getsize(full),
                    "modified": _dt.datetime.fromtimestamp(os.path.getmtime(full), _dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                    "has_sidecar": os.path.isfile(full + ".sha256")}
            try:
                m = json.loads(manifest_bytes(full).decode("utf-8"))
                s = summary(m)
                item["package"] = {k: s.get(k) for k in ("id", "type", "version", "name", "hcp_version", "patch_base")}
            except Exception as exc:  # noqa: BLE001 - listing must survive a broken file
                item["package"] = None
                item["error"] = f"cannot read manifest: {type(exc).__name__}"
            items.append(item)
        return {**info, "packages": items}

    def stage_from_path(self, path: str, file_name: str) -> dict:
        path = self._check_dir(path)
        if not file_name or "/" in file_name or "\\" in file_name or file_name in (".", "..") or not file_name.endswith(".hcp"):
            raise RelayError("E_BAD_REQUEST", "file must be a .hcp file name inside the directory")
        full = os.path.join(path, file_name)
        if not _within(full, path):
            raise RelayError("E_PATH_NOT_ALLOWED", "file escapes the directory", 403)
        tmp = os.path.join(self.data, "staged", uuid.uuid4().hex + ".part")
        try:
            shutil.copyfile(full, tmp)
        except PermissionError as exc:
            raise RelayError("E_PATH_ACCESS_DENIED", f"access denied reading {file_name}: {exc.strerror or exc}", 403)
        except FileNotFoundError:
            raise RelayError("E_PATH_NOT_FOUND", f"{file_name} not found in {path}", 404)
        except OSError as exc:
            raise RelayError("E_PATH_UNAVAILABLE", f"cannot read {file_name}: {exc.strerror or exc}", 409)
        sidecar = read_sidecar(full)
        return self._stage(tmp, "path", file_name, full, sidecar)

    # --------------------------------------------------------------------- jobs
    def job(self, jid: str) -> dict:
        if not jid or len(jid) != 32 or not all(c in "0123456789abcdef" for c in jid):
            raise RelayError("E_NOT_FOUND", "unknown job", 404)
        rec = _read_json(os.path.join(self.data, "jobs", jid + ".json"))
        if rec is None:
            raise RelayError("E_NOT_FOUND", "unknown job", 404)
        return rec

    def list_jobs(self, limit: int = 50) -> list[dict]:
        d = os.path.join(self.data, "jobs")
        recs = [_read_json(os.path.join(d, n)) for n in os.listdir(d) if n.endswith(".json")]
        recs = [r for r in recs if r]
        recs.sort(key=lambda r: r["created_at"], reverse=True)
        return recs[:limit]

    def start_job(self, staged_id: str, target: str, action: str, mode: str, requested_by: str, wait: bool = False) -> dict:
        staged = self.staged(staged_id)
        self.target(target)
        if mode not in ("deliver", "check"):
            raise RelayError("E_BAD_REQUEST", "mode must be deliver | check")
        if action not in ("auto", "install", "update", "import"):
            raise RelayError("E_BAD_REQUEST", "action must be auto | install | update | import")
        job = {"job_id": uuid.uuid4().hex, "staged_id": staged_id, "target": target, "action": action, "mode": mode,
               "requested_by": requested_by, "package": staged.get("package"), "source": staged.get("source"),
               "status": "queued", "created_at": now(), "finished_at": None, "log": [], "result": {}, "error": None}
        self._save_job(job)
        t = threading.Thread(target=self._run_job, args=(job,), daemon=True)
        t.start()
        if wait:
            t.join(self.timeout * 4)
            return self.job(job["job_id"])
        return job

    def _save_job(self, job: dict) -> None:
        _write_json(os.path.join(self.data, "jobs", job["job_id"] + ".json"), job)

    def _log(self, job: dict, step: str, ok: bool, msg: str) -> None:
        job["log"].append({"at": now(), "step": step, "ok": ok, "message": msg})
        self._save_job(job)

    def _run_job(self, job: dict) -> None:
        job["status"] = "running"
        self._save_job(job)
        try:
            staged = self.staged(job["staged_id"])
            path = os.path.join(self.data, "staged", staged["staged_id"] + ".hcp")
            v = staged["verification"]
            if not v["ok"]:
                self._log(job, "relay-verify", False, f"{v['code']}: {'; '.join(v['errors'])}")
                raise RelayError(v["code"], "package failed Relay verification; not sent")
            res = verify(path, staged["sha256"])
            if not res.ok:
                self._log(job, "relay-verify", False, f"{res.code}: {'; '.join(res.errors)}")
                raise RelayError(res.code, "staged package changed or is corrupt; not sent")
            self._log(job, "relay-verify", True, f"package intact (sha256 {staged['sha256'][:16]}…)")
            con = self.connector(job["target"])
            h = con.health()
            self._log(job, "connect", True, f"{job['target']} is up ({h.get('instance', '')})")
            proto = con.protocol()
            pv = res.manifest["hcp_version"]
            supported = proto.get("supported_versions", [])
            job["result"]["target_protocol"] = proto.get("version")
            if pv not in supported:
                self._log(job, "protocol", False, f"package protocol {pv} not supported by target ({', '.join(supported)})")
                # Still send it: the Client makes the binding decision and records the rejection.
            else:
                self._log(job, "protocol", True, f"package protocol {pv}; target supports {', '.join(supported)}")
            inst = con.installed()
            pkg = res.manifest["package"]
            cur = self._current_version(inst, res.manifest)
            job["result"]["installed_before"] = cur
            job["result"]["package_version"] = pkg["version"]
            self._log(job, "installed", True, f"{pkg['id']}: installed {cur or 'none'}, package {pkg['version']} ({pkg['type']})")
            status, up = con.upload(path, staged["original_name"], staged["sha256"])
            job["result"]["upload_id"] = up.get("upload_id")
            if status != 201:
                err = up.get("error", {})
                self._log(job, "upload", False, f"{err.get('code')}: {err.get('message')} {err.get('details', '')}")
                job["result"]["validation"] = up.get("validation")
                raise RelayError(err.get("code", "E_UPLOAD_FAILED"), "target rejected the package at upload", 422)
            self._log(job, "upload", True, f"uploaded {staged['size']} bytes, upload id {up['upload_id'][:12]}…")
            status, val = con.validate(up["upload_id"])
            job["result"]["validation"] = val.get("validation")
            self._log(job, "validate", status == 200, "valid" if status == 200 else f"{val['validation']['code']}: {'; '.join(val['validation']['errors'])}")
            if status != 200:
                raise RelayError(val["validation"]["code"], "target validation failed", 422)
            status, comp = con.compatibility(up["upload_id"], job["action"])
            c = comp.get("compatibility", {})
            job["result"]["compatibility"] = c
            self._log(job, "compatibility", status == 200,
                      f"compatible, action {c.get('action')}" if status == 200 else
                      f"{c.get('code')}: " + "; ".join(x["detail"] for x in c.get("checks", []) if not x["ok"]))
            why = "; ".join(x["detail"] for x in c.get("checks", []) if not x["ok"]) or "package is not compatible with the target"
            if job["mode"] == "check":
                job["status"] = "checked" if status == 200 else "incompatible"
                if status != 200:
                    job["error"] = {"code": c.get("code"), "message": why}
                return
            if status != 200:
                raise RelayError(c.get("code", "E_INCOMPATIBLE"), why, 422)
            status, dep = con.deploy(up["upload_id"], job["action"], f"relay:{self.instance}:{job['requested_by']}")
            d = dep.get("deployment", {})
            job["result"]["deployment_id"] = d.get("deployment_id")
            # Read the outcome back through the status API (not only the POST answer).
            if d.get("deployment_id"):
                d = con.deployment(d["deployment_id"]).get("deployment", d)
            job["result"]["deployment"] = {k: d.get(k) for k in ("deployment_id", "status", "action", "result", "error", "recovered", "steps")}
            if d.get("status") != "succeeded":
                err = d.get("error") or {}
                self._log(job, "deploy", False, f"{d.get('status')}: {err.get('code')} {err.get('message')}" + (" (previous state restored)" if d.get("recovered") else ""))
                raise RelayError(err.get("code", "E_DEPLOY_FAILED"), "deployment did not succeed", 422)
            self._log(job, "deploy", True, f"{d['action']} {pkg['id']} -> {d['result']['version']}")
            after = con.installed()
            job["result"]["installed_after"] = self._current_version(after, res.manifest)
            self._log(job, "verify-installed", job["result"]["installed_after"] == pkg["version"],
                      f"target now reports {pkg['id']} {job['result']['installed_after']}")
            job["status"] = "succeeded"
        except RelayError as exc:
            job["status"] = "failed"
            job["error"] = {"code": exc.code, "message": exc.message}
        except ConnectorError as exc:
            job["status"] = "failed"
            job["error"] = {"code": exc.code, "message": exc.message}
            self._log(job, "connector", False, f"{exc.code}: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            job["status"] = "failed"
            job["error"] = {"code": "E_RELAY_INTERNAL", "message": f"{type(exc).__name__}: {exc}"}
        finally:
            job["finished_at"] = now()
            self._save_job(job)

    @staticmethod
    def _current_version(installed: dict, manifest: dict) -> str | None:
        pkg = manifest["package"]
        if pkg["type"] in ("initial", "patch"):
            hit = [s for s in installed.get("services", []) if s["id"] == pkg["id"]]
            return hit[0]["version"] if hit else None
        if pkg["type"] == "module":
            svc = manifest.get("install", {}).get("service")
            if svc:
                hit = [s for s in installed.get("services", []) if s["id"] == svc]
                return (hit[0].get("modules", {}) or {}).get(pkg["id"]) if hit else None
            hit = [m for m in installed.get("modules", []) if m["id"] == pkg["id"]]
            return hit[0]["version"] if hit else None
        hit = [m for m in installed.get("materials", []) if m["id"] == pkg["id"]]
        return hit[0]["version"] if hit else None
