"""HCP Client — package validation, compatibility and installation engine.

All state lives under the configured data directory::

    <data>/registry.json             installed registry (services / modules / materials)
    <data>/uploads/<id>.hcp|.json    received packages and their validation result
    <data>/deployments/<id>.json     deployment records (status, steps, result, errors)
    <install_root>/services/<id>/    installed services (served at /apps/<id>/)
    <install_root>/modules/<id>/     standalone modules
    <install_root>/materials/<id>/   imported materials
    <data>/.staging/  <data>/.backup/

Guarantees:
* nothing is written to the install root until a package has passed
  validation and compatibility checks (a rejected package changes nothing);
* the new tree is fully built in staging, then swapped in with renames;
* a failure after the swap restores the previous tree and registry;
* package content is copied as files only — nothing in a package is executed.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import shutil
import threading
import uuid

from hcp import PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS
from hcp.compat import apply_to_registry, check, empty_registry
from hcp.manifest import safe_relpath, summary
from hcp.package import extract_payload, sha256_file, verify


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


class EngineError(Exception):
    def __init__(self, code: str, message: str, status: int = 422, record: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.record = code, message, status, record


class Engine:
    def __init__(self, data_dir: str, install_root: str, keep_backups: int = 3):
        self.data = os.path.realpath(data_dir)
        self.root = os.path.realpath(install_root)
        self.keep_backups = keep_backups
        self.lock = threading.RLock()
        for d in ("uploads", "deployments", ".staging", ".backup"):
            os.makedirs(os.path.join(self.data, d), exist_ok=True)
        for d in ("services", "modules", "materials"):
            os.makedirs(os.path.join(self.root, d), exist_ok=True)
        self.registry_path = os.path.join(self.data, "registry.json")
        if not os.path.exists(self.registry_path):
            _write_json(self.registry_path, empty_registry())

    # ----------------------------------------------------------------- registry
    def registry(self) -> dict:
        reg = _read_json(self.registry_path, empty_registry())
        for k in ("services", "modules", "materials"):
            reg.setdefault(k, {})
        return reg

    def _write_registry(self, reg: dict) -> None:
        _write_json(self.registry_path, reg)

    def installed_view(self) -> dict:
        reg = self.registry()
        return {
            "services": [{"id": k, **v} for k, v in sorted(reg["services"].items())],
            "modules": [{"id": k, **v} for k, v in sorted(reg["modules"].items())],
            "materials": [{"id": k, **v} for k, v in sorted(reg["materials"].items())],
        }

    # ------------------------------------------------------------------ uploads
    def upload_path(self, upload_id: str) -> str:
        if not upload_id or not all(c in "0123456789abcdef" for c in upload_id) or len(upload_id) != 32:
            raise EngineError("E_NOT_FOUND", "unknown upload id", 404)
        return os.path.join(self.data, "uploads", upload_id)

    def receive(self, tmp_file: str, original_name: str | None, expected_sha: str | None) -> dict:
        upload_id = uuid.uuid4().hex
        base = self.upload_path(upload_id)
        os.replace(tmp_file, base + ".hcp")
        res = verify(base + ".hcp", expected_sha)
        meta = {
            "upload_id": upload_id,
            "received_at": now(),
            "original_name": (original_name or "")[:200],
            "sha256": res.package_sha256,
            "size": res.package_bytes,
            "expected_sha256": expected_sha,
            "validation": res.to_dict(),
            "package": summary(res.manifest) if res.manifest else None,
        }
        if not res.ok:
            os.remove(base + ".hcp")  # never keep a package that failed validation
            meta["discarded"] = True
        _write_json(base + ".json", meta)
        return meta

    def upload_meta(self, upload_id: str) -> dict:
        meta = _read_json(self.upload_path(upload_id) + ".json")
        if meta is None:
            raise EngineError("E_NOT_FOUND", "unknown upload id", 404)
        return meta

    def list_uploads(self, limit: int = 50) -> list[dict]:
        d = os.path.join(self.data, "uploads")
        metas = [_read_json(os.path.join(d, n)) for n in os.listdir(d) if n.endswith(".json")]
        metas = [m for m in metas if m]
        metas.sort(key=lambda m: m["received_at"], reverse=True)
        return metas[:limit]

    def validate(self, upload_id: str) -> dict:
        meta = self.upload_meta(upload_id)
        path = self.upload_path(upload_id) + ".hcp"
        if not os.path.exists(path):
            return meta["validation"]
        res = verify(path, meta.get("sha256"))
        return res.to_dict()

    def compatibility(self, upload_id: str, action: str = "auto") -> dict:
        meta = self.upload_meta(upload_id)
        path = self.upload_path(upload_id) + ".hcp"
        if not meta["validation"]["ok"] or not os.path.exists(path):
            return {"compatible": False, "action": None, "code": meta["validation"]["code"],
                    "checks": [{"check": "validation", "ok": False, "detail": "; ".join(meta["validation"]["errors"])}]}
        res = verify(path, meta["sha256"])
        if not res.ok:
            return {"compatible": False, "action": None, "code": res.code,
                    "checks": [{"check": "validation", "ok": False, "detail": "; ".join(res.errors)}]}
        return check(res.manifest, self.registry(), action)

    # -------------------------------------------------------------- deployments
    def deployment(self, dep_id: str) -> dict:
        if not dep_id or len(dep_id) != 32 or not all(c in "0123456789abcdef" for c in dep_id):
            raise EngineError("E_NOT_FOUND", "unknown deployment id", 404)
        rec = _read_json(os.path.join(self.data, "deployments", dep_id + ".json"))
        if rec is None:
            raise EngineError("E_NOT_FOUND", "unknown deployment id", 404)
        return rec

    def list_deployments(self, limit: int = 50) -> list[dict]:
        d = os.path.join(self.data, "deployments")
        recs = [_read_json(os.path.join(d, n)) for n in os.listdir(d) if n.endswith(".json")]
        recs = [r for r in recs if r]
        recs.sort(key=lambda r: r["started_at"], reverse=True)
        return recs[:limit]

    def _save(self, rec: dict) -> None:
        _write_json(os.path.join(self.data, "deployments", rec["deployment_id"] + ".json"), rec)

    def _step(self, rec: dict, name: str, ok: bool, detail: str = "") -> None:
        rec["steps"].append({"step": name, "ok": ok, "detail": detail, "at": now()})
        self._save(rec)

    def deploy(self, upload_id: str, action: str = "auto", requested_by: str | None = None) -> dict:
        meta = self.upload_meta(upload_id)
        rec = {
            "deployment_id": uuid.uuid4().hex,
            "upload_id": upload_id,
            "requested_action": action,
            "requested_by": (requested_by or "")[:100],
            "package": meta.get("package"),
            "package_sha256": meta.get("sha256"),
            "status": "running",
            "started_at": now(),
            "finished_at": None,
            "steps": [],
            "result": None,
            "error": None,
        }
        self._save(rec)
        with self.lock:
            try:
                self._deploy(rec, meta, action)
                rec["status"] = "succeeded"
            except EngineError as exc:
                rec["status"] = "rejected" if exc.status == 422 else "failed"
                rec["error"] = {"code": exc.code, "message": exc.message}
                if exc.record:
                    rec.update(exc.record)
            except Exception as exc:  # noqa: BLE001 - any unexpected error is recorded, never half-applied
                rec["status"] = "failed"
                rec["error"] = {"code": "E_INSTALL_FAILED", "message": f"{type(exc).__name__}: {exc}"}
            finally:
                rec["finished_at"] = now()
                self._save(rec)
        return rec

    # ------------------------------------------------------------------ install
    def _target_dir(self, manifest: dict) -> tuple[str, str, str]:
        """Return (kind, registry id, absolute live directory) — always inside the install root."""
        pkg = manifest["package"]
        if pkg["type"] in ("initial", "patch"):
            kind, rel = "services", f"services/{pkg['id']}"
        elif pkg["type"] == "module":
            svc = manifest.get("install", {}).get("service")
            kind, rel = ("services", f"services/{svc}") if svc else ("modules", f"modules/{pkg['id']}")
        else:
            kind, rel = "materials", f"materials/{pkg['id']}"
        target = os.path.realpath(os.path.join(self.root, *rel.split("/")))
        if not target.startswith(self.root + os.sep):
            raise EngineError("E_UNAUTHORIZED_PATH", f"install target escapes the install root: {rel}")
        return kind, rel, target

    def _deploy(self, rec: dict, meta: dict, action: str) -> None:
        path = self.upload_path(rec["upload_id"]) + ".hcp"
        if not meta["validation"]["ok"] or not os.path.exists(path):
            self._step(rec, "validate", False, "; ".join(meta["validation"]["errors"]))
            raise EngineError(meta["validation"]["code"], "package failed validation")
        res = verify(path, meta["sha256"])
        rec["validation"] = res.to_dict()
        self._step(rec, "validate", res.ok, "structure, manifest and checksums verified" if res.ok else "; ".join(res.errors))
        if not res.ok:
            raise EngineError(res.code, "package failed validation")
        manifest = res.manifest
        rec["hcp_version"] = manifest["hcp_version"]

        registry = self.registry()
        comp = check(manifest, registry, action)
        rec["compatibility"] = comp
        self._step(rec, "compatibility", comp["compatible"],
                   "; ".join(c["detail"] for c in comp["checks"] if not c["ok"]) or f"compatible, action {comp['action']}")
        if not comp["compatible"]:
            raise EngineError(comp["code"], "package is not compatible with the installed state")
        resolved = comp["action"]
        rec["action"] = resolved

        kind, rel, live = self._target_dir(manifest)
        self._step(rec, "target", True, f"{rel} (inside install root)")
        pkg = manifest["package"]
        install = manifest.get("install", {})

        stage_root = os.path.join(self.data, ".staging", rec["deployment_id"])
        stage = os.path.join(stage_root, "tree")
        os.makedirs(stage_root)
        try:
            prev_entry = registry[kind].get(pkg["id"] if kind != "services" or pkg["type"] != "module" else install["service"], {})
            if pkg["type"] == "patch" or (pkg["type"] == "module" and install.get("service")):
                # Start from the live tree, then change it.
                shutil.copytree(live, stage, symlinks=False)
            else:
                os.makedirs(stage)
            if pkg["type"] == "patch":
                for d in manifest["payload"].get("delete", []):
                    p = os.path.join(stage, *safe_relpath(d).split("/"))
                    if os.path.isfile(p):
                        os.remove(p)
                extract_payload(path, manifest, stage)
            elif pkg["type"] == "module" and install.get("service"):
                sub = install.get("path") or f"modules/{pkg['id']}"
                dest = os.path.realpath(os.path.join(stage, *safe_relpath(sub).split("/")))
                if not dest.startswith(os.path.realpath(stage) + os.sep):
                    raise EngineError("E_UNAUTHORIZED_PATH", f"module path escapes the service: {sub}")
                if os.path.isdir(dest):
                    shutil.rmtree(dest)
                os.makedirs(dest)
                extract_payload(path, manifest, dest)
            else:
                extract_payload(path, manifest, stage)
                if pkg["type"] == "initial" and os.path.isdir(live):
                    # Full replacement update: carry over preserved data and attached modules.
                    keep = list(install.get("preserve", []))
                    keep += [am.get("path") for am in prev_entry.get("attached_modules", {}).values() if am.get("path")]
                    for k in keep:
                        relk = safe_relpath(str(k).rstrip("/"))
                        if not relk:
                            continue
                        src = os.path.join(live, *relk.split("/"))
                        dst = os.path.join(stage, *relk.split("/"))
                        if os.path.isdir(src):
                            if os.path.isdir(dst):
                                shutil.rmtree(dst)
                            shutil.copytree(src, dst, symlinks=False)
                        elif os.path.isfile(src):
                            os.makedirs(os.path.dirname(dst), exist_ok=True)
                            shutil.copy2(src, dst)
            # A patch starts from the live tree, so preserved paths stay untouched unless the patch names them.
            entry = install.get("entry") if pkg["type"] in ("initial", "patch") else None
            if entry and not os.path.isfile(os.path.join(stage, *entry.split("/"))):
                raise EngineError("E_INSTALL_VERIFY", f"entry file {entry} missing after staging")
            n_del = len(manifest["payload"].get("delete", []))
            self._step(rec, "stage", True, f"new tree built in staging ({len(manifest['payload']['files'])} files"
                       + (f", {n_del} deleted" if n_del else "") + ")")

            # Swap in, then record. Roll back if anything after this point fails.
            backup = os.path.join(self.data, ".backup", rec["deployment_id"])
            had_live = os.path.isdir(live)
            if had_live:
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                os.replace(live, backup)
            try:
                os.makedirs(os.path.dirname(live), exist_ok=True)
                os.replace(stage, live)
                new_reg = self._registry_after(registry, manifest, resolved, rel, rec)
                self._write_registry(new_reg)
            except Exception as exc:
                if os.path.isdir(live):
                    shutil.rmtree(live, ignore_errors=True)
                if had_live:
                    os.replace(backup, live)
                self._write_registry(registry)
                rec["recovered"] = True
                self._step(rec, "recover", True, f"previous state restored after: {type(exc).__name__}: {exc}")
                raise EngineError("E_INSTALL_FAILED", f"installation failed and was rolled back: {exc}", 500)
            self._step(rec, "activate", True, f"{rel} now at {pkg['version']}")
            rec["result"] = {
                "action": resolved,
                "id": pkg["id"],
                "type": pkg["type"],
                "version": pkg["version"],
                "previous_version": (prev_entry.get("attached_modules", {}).get(pkg["id"], {}) or {}).get("version")
                if pkg["type"] == "module" and install.get("service") else prev_entry.get("version"),
                "location": rel,
                "url": f"/apps/{pkg['id']}/" if kind == "services" and pkg["type"] != "module" else None,
            }
            self._prune_backups()
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)

    def _registry_after(self, registry: dict, manifest: dict, action: str, rel: str, rec: dict) -> dict:
        reg = apply_to_registry(registry, manifest, action)
        pkg = manifest["package"]
        install = manifest.get("install", {})
        stamp = {"installed_at": now(), "deployment_id": rec["deployment_id"], "package_sha256": rec["package_sha256"],
                 "hcp_version": manifest["hcp_version"]}
        hist = {"version": pkg["version"], "type": pkg["type"], "at": stamp["installed_at"], "deployment_id": rec["deployment_id"]}
        if pkg["type"] in ("initial", "patch"):
            s = reg["services"][pkg["id"]]
            prev = registry["services"].get(pkg["id"], {})
            s.update(stamp)
            s.update({"name": pkg.get("name", pkg["id"]), "entry": install.get("entry"), "path": rel,
                      "history": (prev.get("history") or []) + [hist]})
        elif pkg["type"] == "module" and install.get("service"):
            s = reg["services"][install["service"]]
            am = s["attached_modules"][pkg["id"]]
            am.update(stamp)
            am.update({"name": pkg.get("name", pkg["id"]), "path": install.get("path") or f"modules/{pkg['id']}",
                       "history": (registry["services"][install["service"]].get("attached_modules", {}).get(pkg["id"], {}).get("history") or []) + [hist]})
        else:
            group = "modules" if pkg["type"] == "module" else "materials"
            item = reg[group][pkg["id"]]
            prev = registry[group].get(pkg["id"], {})
            item.update(stamp)
            item.update({"name": pkg.get("name", pkg["id"]), "path": rel, "history": (prev.get("history") or []) + [hist]})
        return reg

    def _prune_backups(self) -> None:
        d = os.path.join(self.data, ".backup")
        entries = sorted((os.path.getmtime(os.path.join(d, n)), n) for n in os.listdir(d))
        for _, n in entries[:-self.keep_backups] if self.keep_backups else entries:
            shutil.rmtree(os.path.join(d, n), ignore_errors=True)

    # --------------------------------------------------------------- utilities
    def protocol(self) -> dict:
        return {"version": PROTOCOL_VERSION, "supported_versions": list(SUPPORTED_PROTOCOL_VERSIONS)}

    def material_dir(self, material_id: str) -> str | None:
        reg = self.registry()
        if material_id not in reg["materials"]:
            return None
        return os.path.join(self.root, "materials", material_id)

    def service_dir(self, service_id: str) -> str | None:
        reg = self.registry()
        if service_id not in reg["services"]:
            return None
        return os.path.join(self.root, "services", service_id)

    def file_index(self, rel_dir: str) -> list[dict]:
        base = os.path.join(self.root, *rel_dir.split("/"))
        out = []
        for dp, _, fns in os.walk(base):
            for f in sorted(fns):
                full = os.path.join(dp, f)
                out.append({"path": os.path.relpath(full, base).replace(os.sep, "/"), "size": os.path.getsize(full)})
        return sorted(out, key=lambda x: x["path"])

    def snapshot(self) -> dict:
        """Registry + file hashes, used by tests to prove a rejected package changed nothing."""
        files = {}
        for dp, _, fns in os.walk(self.root):
            for f in fns:
                full = os.path.join(dp, f)
                files[os.path.relpath(full, self.root).replace(os.sep, "/")] = sha256_file(full)
        return {"registry": copy.deepcopy(self.registry()), "files": files}
