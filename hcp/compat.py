"""Compatibility engine (HCP Compatibility Contract, spec section 6).

Three independent version axes are checked: protocol, package, module.
Policy: backward compatible / forward incompatible, fail-closed. There is no
dependency resolver: a requirement is either satisfied by what is installed
right now, or the package is rejected.

``registry`` is the Client's installed registry::

    {"services":  {id: {"version", "modules": {mid: ver}, "requires": [...]}},
     "modules":   {id: {"version", "requires": [...]}},
     "materials": {id: {"version", "kind", "requires": [...]}}}
"""

from __future__ import annotations

import copy

from . import SUPPORTED_PROTOCOL_VERSIONS
from .versions import VersionError, compare, satisfies

ACTION_FOR_TYPE = {"initial": None, "patch": "update", "module": None, "material": "import"}


def empty_registry() -> dict:
    return {"services": {}, "modules": {}, "materials": {}}


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.code = "OK"

    def add(self, name: str, ok: bool, detail: str, code: str | None = None) -> bool:
        self.checks.append({"check": name, "ok": ok, "detail": detail})
        if not ok and self.code == "OK":
            self.code = code or "E_INCOMPATIBLE"
        return ok

    @property
    def ok(self) -> bool:
        return all(c["ok"] for c in self.checks)


def _installed_version(registry: dict, kind: str, item_id: str, service: str | None = None) -> str | None:
    if kind == "service":
        s = registry["services"].get(item_id)
        return s["version"] if s else None
    if kind == "material":
        m = registry["materials"].get(item_id)
        return m["version"] if m else None
    if kind == "module":
        if service:
            s = registry["services"].get(service)
            return s.get("modules", {}).get(item_id) if s else None
        m = registry["modules"].get(item_id)
        return m["version"] if m else None
    return None


def _req_code(kind: str) -> str:
    return {"service": "E_PACKAGE_VERSION_INCOMPATIBLE", "module": "E_MODULE_VERSION_INCOMPATIBLE"}.get(kind, "E_REQUIREMENT_UNMET")


def _req_label(req: dict) -> str:
    if req["kind"] == "module" and req.get("service"):
        return f"module {req['service']}/{req['id']} {req['range']}"
    return f"{req['kind']} {req['id']} {req['range']}"


def apply_to_registry(registry: dict, manifest: dict, action: str) -> dict:
    """Return the registry as it would look after installing ``manifest``."""
    reg = copy.deepcopy(registry)
    pkg = manifest["package"]
    reqs = manifest.get("compatibility", {}).get("requires", [])
    mods = {m["id"]: m["version"] for m in manifest.get("modules", [])}
    if pkg["type"] in ("initial", "patch"):
        prev = reg["services"].get(pkg["id"], {})
        merged = dict(prev.get("modules", {})) if pkg["type"] == "patch" else {}
        # Modules installed into the service by module packages survive an update.
        for mid, ver in prev.get("modules", {}).items():
            if mid in prev.get("attached_modules", {}):
                merged.setdefault(mid, ver)
        merged.update(mods)
        reg["services"][pkg["id"]] = {
            **{k: v for k, v in prev.items() if k in ("attached_modules",)},
            "version": pkg["version"],
            "modules": merged,
            "requires": reqs,
        }
    elif pkg["type"] == "module":
        svc = manifest.get("install", {}).get("service")
        if svc:
            s = reg["services"].setdefault(svc, {"version": "0.0.0", "modules": {}})
            s.setdefault("modules", {})[pkg["id"]] = pkg["version"]
            s.setdefault("attached_modules", {})[pkg["id"]] = {"version": pkg["version"], "requires": reqs}
        else:
            reg["modules"][pkg["id"]] = {"version": pkg["version"], "requires": reqs}
    elif pkg["type"] == "material":
        reg["materials"][pkg["id"]] = {"version": pkg["version"], "kind": pkg.get("kind"), "requires": reqs}
    return reg


def _dependents(registry: dict, skip: tuple[str, str]):
    """Yield (owner label, requirement) for every requirement recorded in the registry."""
    for sid, s in registry["services"].items():
        if ("service", sid) != skip:
            for r in s.get("requires", []):
                yield f"service {sid}", r
        for mid, am in s.get("attached_modules", {}).items():
            if ("module", mid) != skip:
                for r in am.get("requires", []):
                    yield f"module {sid}/{mid}", r
    for mid, m in registry["modules"].items():
        if ("module", mid) != skip:
            for r in m.get("requires", []):
                yield f"module {mid}", r
    for aid, a in registry["materials"].items():
        if ("material", aid) != skip:
            for r in a.get("requires", []):
                yield f"material {aid}", r


def check(manifest: dict, registry: dict, requested_action: str = "auto") -> dict:
    """Decide whether ``manifest`` can be applied to ``registry``.

    Returns ``{"compatible", "action", "code", "checks"}``. ``action`` is the
    resolved action: ``install`` (first install), ``update`` (patch or full
    replacement) or ``import`` (module/material).
    """
    rep = Report()
    pkg = manifest["package"]
    ptype, pid, pver = pkg["type"], pkg["id"], pkg["version"]
    comp = manifest.get("compatibility", {})
    install = manifest.get("install", {})
    action = None

    proto = manifest.get("hcp_version")
    rep.add("protocol", proto in SUPPORTED_PROTOCOL_VERSIONS,
            f"package protocol {proto}; supported {', '.join(SUPPORTED_PROTOCOL_VERSIONS)}", "E_PROTOCOL_UNSUPPORTED")

    try:
        if ptype == "initial":
            cur = _installed_version(registry, "service", pid)
            if cur is None:
                action = "install"
                rep.add("package-version", True, f"{pid} not installed; first install of {pver}")
            else:
                action = "update"
                if compare(pver, cur) <= 0:
                    rep.add("package-version", False, f"{pid} {cur} installed; {pver} is not newer", "E_PACKAGE_VERSION_INCOMPATIBLE")
                elif not comp.get("supported_range"):
                    rep.add("package-version", False, f"{pid} {cur} installed; package declares no supported_range to replace it", "E_PACKAGE_VERSION_INCOMPATIBLE")
                elif not satisfies(cur, comp["supported_range"]):
                    rep.add("package-version", False, f"installed {cur} is outside supported_range {comp['supported_range']}", "E_PACKAGE_VERSION_INCOMPATIBLE")
                else:
                    rep.add("package-version", True, f"full replacement {cur} -> {pver} (supported_range {comp['supported_range']})")
        elif ptype == "patch":
            action = "update"
            cur = _installed_version(registry, "service", pid)
            base = comp["patch_base"]
            if cur is None:
                rep.add("patch-base", False, f"{pid} is not installed; patch needs base {base}", "E_PATCH_BASE_INVALID")
            elif cur != base:
                rep.add("patch-base", False, f"installed {pid} {cur} != patch base {base}", "E_PATCH_BASE_INVALID")
            else:
                rep.add("patch-base", True, f"installed {pid} {cur} == patch base {base}")
                rep.add("package-version", compare(pver, base) > 0, f"patch {base} -> {pver}", "E_PACKAGE_VERSION_INCOMPATIBLE")
        else:  # module / material
            action = "import"
            kind = "material" if ptype == "material" else "module"
            svc = install.get("service") if ptype == "module" else None
            if svc and _installed_version(registry, "service", svc) is None:
                rep.add("host-service", False, f"host service {svc} is not installed", "E_REQUIREMENT_UNMET")
            cur = _installed_version(registry, kind, pid, svc)
            if cur is None:
                rep.add("package-version", True, f"{kind} {pid} not installed; import {pver}")
            elif compare(pver, cur) <= 0:
                rep.add("package-version", False, f"{kind} {pid} {cur} installed; {pver} is not newer", "E_PACKAGE_VERSION_INCOMPATIBLE")
            elif comp.get("supported_range") and not satisfies(cur, comp["supported_range"]):
                rep.add("package-version", False, f"installed {cur} is outside supported_range {comp['supported_range']}", "E_PACKAGE_VERSION_INCOMPATIBLE")
            else:
                rep.add("package-version", True, f"{kind} {pid} {cur} -> {pver}")

        # Module versions inside a service package must not go backwards.
        if ptype in ("initial", "patch") and action == "update":
            prev = registry["services"].get(pid, {}).get("modules", {})
            for m in manifest.get("modules", []):
                old = prev.get(m["id"])
                if old is not None and compare(m["version"], old) < 0:
                    rep.add("module-version", False, f"module {pid}/{m['id']} {old} -> {m['version']} is a downgrade", "E_MODULE_VERSION_INCOMPATIBLE")
                elif old is not None:
                    rep.add("module-version", True, f"module {pid}/{m['id']} {old} -> {m['version']}")

        # Declared requirements, against what is installed now.
        for req in comp.get("requires", []):
            have = _installed_version(registry, req["kind"], req["id"], req.get("service"))
            if have is None:
                rep.add("requires", False, f"{_req_label(req)}: not installed", _req_code(req["kind"]))
            else:
                rep.add("requires", satisfies(have, req["range"]), f"{_req_label(req)}: installed {have}", _req_code(req["kind"]))

        # Nothing already installed may lose a requirement it depends on.
        if rep.ok and action:
            after = apply_to_registry(registry, manifest, action)
            skip = ("service" if ptype in ("initial", "patch") else "material" if ptype == "material" else "module", pid)
            for owner, req in _dependents(after, skip):
                have = _installed_version(after, req["kind"], req["id"], req.get("service"))
                if have is None or not satisfies(have, req["range"]):
                    rep.add("dependents", False,
                            f"{owner} requires {_req_label(req)}; after this change: {have or 'not installed'}",
                            _req_code(req["kind"]))
    except VersionError as exc:
        rep.add("versions", False, f"unparseable version data: {exc}", "E_MANIFEST_INVALID")

    if requested_action not in ("auto", None) and action and requested_action != action:
        rep.add("action", False, f"requested {requested_action}, package resolves to {action}", "E_ACTION_MISMATCH")

    return {"compatible": rep.ok, "action": action, "code": rep.code, "checks": rep.checks}
