"""HCP manifest: structure, validation and digest.

The manifest travels inside the package (``hcp-manifest.json``) and carries
everything a receiver needs to validate and install the package without ever
contacting the Provider. See ``spec/HCP-SPEC.md`` for the prose contract and
``spec/manifest.schema.json`` for the JSON Schema rendering of these rules.

Validation is strict: unknown keys, wrong types and missing fields are
errors. A receiver never guesses (fail-closed).
"""

from __future__ import annotations

import hashlib
import json
import re

from . import PACKAGE_TYPES, SUPPORTED_PROTOCOL_VERSIONS
from .versions import VersionError, is_range, is_version, parse_protocol

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

TOP_KEYS = {"hcp_version", "package", "modules", "compatibility", "payload", "origin", "install"}
PACKAGE_KEYS = {"id", "type", "version", "name", "description", "kind"}
MODULE_KEYS = {"id", "version"}
COMPAT_KEYS = {"supported_range", "patch_base", "requires"}
REQUIRE_KEYS = {"kind", "id", "service", "range"}
PAYLOAD_KEYS = {"files", "delete", "digest"}
FILE_KEYS = {"path", "size", "sha256"}
ORIGIN_KEYS = {"provider", "source", "created_at", "tool"}
INSTALL_KEYS_BY_PROTOCOL = {
    "1.0": {"service", "path", "entry"},
    # 1.1 adds "preserve": paths kept when a service is replaced or patched.
    "1.1": {"service", "path", "entry", "preserve"},
}

MAX_FILES = 100_000


class ManifestError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def payload_digest(files: list[dict], delete: list[str]) -> str:
    """sha256 over the canonical JSON of the payload file list and delete list."""
    canon = json.dumps(
        {"files": sorted(([f["path"], f["size"], f["sha256"]] for f in files)), "delete": sorted(delete)},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def safe_relpath(path: object) -> str | None:
    """Return ``path`` if it is a safe, normalised, relative POSIX path, else None.

    Rejects absolute paths, drive letters, backslashes, ``.``/``..`` segments,
    empty segments, control characters and over-long names. This is the single
    guard against path traversal used by the packager, Relay and Client.
    """
    if not isinstance(path, str) or not path or len(path) > 1024:
        return None
    if "\\" in path or path.startswith("/") or ":" in path:
        return None
    if any(ord(c) < 32 for c in path):
        return None
    parts = path.split("/")
    for p in parts:
        if p in ("", ".", "..") or len(p) > 255:
            return None
    return path


def _check_keys(obj: dict, allowed: set, where: str, errors: list[str]) -> None:
    extra = set(obj) - allowed
    if extra:
        errors.append(f"{where}: unknown field(s) {sorted(extra)}")


def validate(manifest: object) -> list[str]:
    """Return a list of problems. An empty list means the manifest is valid."""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]

    proto = manifest.get("hcp_version")
    try:
        parse_protocol(proto)
    except VersionError as exc:
        return [f"hcp_version: {exc}"]
    if proto not in SUPPORTED_PROTOCOL_VERSIONS:
        # Forward incompatible: never try to read a version we do not know.
        return [f"hcp_version: unsupported protocol version {proto} (supported: {', '.join(SUPPORTED_PROTOCOL_VERSIONS)})"]

    _check_keys(manifest, TOP_KEYS, "manifest", errors)
    for key in ("package", "compatibility", "payload", "origin", "install"):
        if not isinstance(manifest.get(key), dict):
            errors.append(f"{key}: required object")
    if errors:
        return errors

    pkg = manifest["package"]
    _check_keys(pkg, PACKAGE_KEYS, "package", errors)
    if not isinstance(pkg.get("id"), str) or not ID_RE.match(pkg["id"]):
        errors.append("package.id: required, [a-z0-9][a-z0-9._-]{0,63}")
    ptype = pkg.get("type")
    if ptype not in PACKAGE_TYPES:
        errors.append(f"package.type: must be one of {list(PACKAGE_TYPES)}")
    if not is_version(pkg.get("version")):
        errors.append("package.version: required MAJOR.MINOR.PATCH")
    for k in ("name", "description", "kind"):
        if k in pkg and not isinstance(pkg[k], str):
            errors.append(f"package.{k}: must be a string")

    modules = manifest.get("modules", [])
    if not isinstance(modules, list):
        errors.append("modules: must be a list")
        modules = []
    seen = set()
    for i, mod in enumerate(modules):
        if not isinstance(mod, dict):
            errors.append(f"modules[{i}]: must be an object")
            continue
        _check_keys(mod, MODULE_KEYS, f"modules[{i}]", errors)
        if not isinstance(mod.get("id"), str) or not ID_RE.match(mod["id"]):
            errors.append(f"modules[{i}].id: invalid")
        elif mod["id"] in seen:
            errors.append(f"modules[{i}].id: duplicate {mod['id']}")
        else:
            seen.add(mod["id"])
        if not is_version(mod.get("version")):
            errors.append(f"modules[{i}].version: required MAJOR.MINOR.PATCH")
    if ptype == "module" and modules:
        errors.append("modules: a module package describes itself in package.*; leave modules empty")
    if ptype == "material" and modules:
        errors.append("modules: material packages carry no modules")

    comp = manifest["compatibility"]
    _check_keys(comp, COMPAT_KEYS, "compatibility", errors)
    if "supported_range" in comp and not is_range(comp["supported_range"]):
        errors.append("compatibility.supported_range: invalid range")
    if ptype == "patch":
        if not is_version(comp.get("patch_base")):
            errors.append("compatibility.patch_base: required for patch packages (MAJOR.MINOR.PATCH)")
    elif "patch_base" in comp:
        errors.append("compatibility.patch_base: only allowed on patch packages")
    reqs = comp.get("requires", [])
    if not isinstance(reqs, list):
        errors.append("compatibility.requires: must be a list")
        reqs = []
    for i, req in enumerate(reqs):
        where = f"compatibility.requires[{i}]"
        if not isinstance(req, dict):
            errors.append(f"{where}: must be an object")
            continue
        _check_keys(req, REQUIRE_KEYS, where, errors)
        kind = req.get("kind")
        if kind not in ("service", "module", "material"):
            errors.append(f"{where}.kind: service | module | material")
        if not isinstance(req.get("id"), str) or not ID_RE.match(req["id"]):
            errors.append(f"{where}.id: invalid")
        if kind == "module" and "service" in req and not (isinstance(req["service"], str) and ID_RE.match(req["service"])):
            errors.append(f"{where}.service: invalid")
        if kind != "module" and "service" in req:
            errors.append(f"{where}.service: only allowed for module requirements")
        if not is_range(req.get("range")):
            errors.append(f"{where}.range: invalid range")

    payload = manifest["payload"]
    _check_keys(payload, PAYLOAD_KEYS, "payload", errors)
    files = payload.get("files")
    if not isinstance(files, list):
        errors.append("payload.files: required list")
        files = []
    if len(files) > MAX_FILES:
        errors.append("payload.files: too many files")
    paths = set()
    for i, f in enumerate(files):
        where = f"payload.files[{i}]"
        if not isinstance(f, dict):
            errors.append(f"{where}: must be an object")
            continue
        _check_keys(f, FILE_KEYS, where, errors)
        p = safe_relpath(f.get("path"))
        if p is None:
            errors.append(f"{where}.path: unsafe or invalid path {f.get('path')!r}")
        elif p in paths:
            errors.append(f"{where}.path: duplicate {p}")
        else:
            paths.add(p)
        if not isinstance(f.get("size"), int) or isinstance(f.get("size"), bool) or f["size"] < 0:
            errors.append(f"{where}.size: non-negative integer required")
        if not isinstance(f.get("sha256"), str) or not SHA256_RE.match(f["sha256"]):
            errors.append(f"{where}.sha256: 64 lowercase hex characters required")
    delete = payload.get("delete", [])
    if not isinstance(delete, list):
        errors.append("payload.delete: must be a list")
        delete = []
    if delete and ptype != "patch":
        errors.append("payload.delete: only allowed on patch packages")
    for i, d in enumerate(delete):
        if safe_relpath(d) is None:
            errors.append(f"payload.delete[{i}]: unsafe or invalid path {d!r}")
        elif d in paths:
            errors.append(f"payload.delete[{i}]: path is also in payload.files")
    if not files and not delete:
        errors.append("payload: package carries no change")
    if not errors:
        if payload.get("digest") != payload_digest(files, delete):
            errors.append("payload.digest: does not match payload.files/delete")

    origin = manifest["origin"]
    _check_keys(origin, ORIGIN_KEYS, "origin", errors)
    for k in ORIGIN_KEYS:
        if k in origin and not isinstance(origin[k], str):
            errors.append(f"origin.{k}: must be a string")
    if not origin.get("provider"):
        errors.append("origin.provider: required")

    install = manifest["install"]
    _check_keys(install, INSTALL_KEYS_BY_PROTOCOL[proto], f"install (protocol {proto})", errors)
    if "service" in install:
        if ptype != "module":
            errors.append("install.service: only allowed on module packages")
        elif not (isinstance(install["service"], str) and ID_RE.match(install["service"])):
            errors.append("install.service: invalid")
    if "path" in install:
        if ptype != "module" or "service" not in install:
            errors.append("install.path: only allowed on module packages with install.service")
        elif safe_relpath(install["path"]) is None:
            errors.append("install.path: unsafe or invalid path")
    if "entry" in install:
        if ptype not in ("initial", "patch"):
            errors.append("install.entry: only allowed on service packages")
        elif safe_relpath(install["entry"]) is None:
            errors.append("install.entry: unsafe or invalid path")
    if "preserve" in install:
        pres = install["preserve"]
        if ptype not in ("initial", "patch") or not isinstance(pres, list):
            errors.append("install.preserve: list, only on service packages")
        else:
            for i, p in enumerate(pres):
                if safe_relpath(str(p).rstrip("/")) is None:
                    errors.append(f"install.preserve[{i}]: unsafe or invalid path")
    return errors


def require_valid(manifest: object) -> dict:
    errors = validate(manifest)
    if errors:
        raise ManifestError(errors)
    return manifest  # type: ignore[return-value]


def summary(manifest: dict) -> dict:
    """Small, display-friendly view of a manifest (used by Provider, Relay, Client UIs)."""
    pkg = manifest.get("package", {})
    comp = manifest.get("compatibility", {})
    payload = manifest.get("payload", {})
    files = payload.get("files", []) if isinstance(payload.get("files"), list) else []
    return {
        "hcp_version": manifest.get("hcp_version"),
        "id": pkg.get("id"),
        "type": pkg.get("type"),
        "version": pkg.get("version"),
        "name": pkg.get("name") or pkg.get("id"),
        "kind": pkg.get("kind"),
        "description": pkg.get("description", ""),
        "modules": manifest.get("modules", []),
        "supported_range": comp.get("supported_range"),
        "patch_base": comp.get("patch_base"),
        "requires": comp.get("requires", []),
        "file_count": len(files),
        "delete_count": len(payload.get("delete", []) or []),
        "payload_bytes": sum(f.get("size", 0) for f in files if isinstance(f, dict) and isinstance(f.get("size"), int)),
        "install": manifest.get("install", {}),
        "origin": manifest.get("origin", {}),
    }
