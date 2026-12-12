"""Static Registry generation (HCP Download Protocol, spec section 7).

Turns a directory of built ``.hcp`` packages into plain JSON files that any
static web server (or GitHub Pages) can serve. No dynamic backend.

Layout under ``<out>/``::

    hcp/v1/protocol.json
    hcp/v1/registry.json                         projects -> releases -> packages
    hcp/v1/catalogue.json                        every package, flat
    hcp/v1/modules.json  hcp/v1/materials.json   module / material catalogues
    hcp/v1/packages/<id>/versions.json           version list of one package id
    hcp/v1/packages/<id>/<version>/<type>.json   manifest of one package
    artifacts/<id>-<version>-<type>.hcp(.sha256) the downloadable artifacts
"""

from __future__ import annotations

import json
import os
import shutil

from . import PROTOCOL_FULL_NAME, PROTOCOL_NAME, PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS, __version__
from .manifest import summary
from .package import verify
from .versions import parse_version

TYPE_ORDER = {"initial": 0, "patch": 1, "module": 2, "material": 3}


class RegistryError(Exception):
    pass


def _write(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")


def protocol_info(role: str) -> dict:
    return {
        "protocol": PROTOCOL_NAME,
        "name": PROTOCOL_FULL_NAME,
        "version": PROTOCOL_VERSION,
        "supported_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "role": role,
        "implementation": f"hcp-reference/{__version__}",
        "package_format": "zip: hcp-manifest.json + payload/<path>",
    }


def build_static_registry(packages_dir: str, out_dir: str, projects_file: str | None = None,
                          provider_name: str = "HCP Provider", generated_at: str | None = None) -> dict:
    projects_meta: dict[str, dict] = {}
    if projects_file and os.path.isfile(projects_file):
        with open(projects_file, encoding="utf-8") as fh:
            for p in json.load(fh).get("projects", []):
                projects_meta[p["id"]] = p

    entries = []
    for name in sorted(os.listdir(packages_dir)):
        if not name.endswith(".hcp"):
            continue
        path = os.path.join(packages_dir, name)
        res = verify(path)
        if not res.ok:
            raise RegistryError(f"{name}: {res.code} {res.errors}")
        m = res.manifest
        entries.append({"file": name, "path": path, "sha256": res.package_sha256, "size": res.package_bytes, "manifest": m})

    art_dir = os.path.join(out_dir, "artifacts")
    os.makedirs(art_dir, exist_ok=True)
    api = os.path.join(out_dir, "hcp", "v1")
    catalogue, by_id = [], {}
    for e in entries:
        m = e["manifest"]
        pkg = m["package"]
        shutil.copyfile(e["path"], os.path.join(art_dir, e["file"]))
        with open(os.path.join(art_dir, e["file"] + ".sha256"), "w", encoding="utf-8") as fh:
            fh.write(f"{e['sha256']}  {e['file']}\n")
        manifest_rel = f"hcp/v1/packages/{pkg['id']}/{pkg['version']}/{pkg['type']}.json"
        _write(os.path.join(out_dir, manifest_rel), m)
        item = {
            **summary(m),
            "artifact": f"artifacts/{e['file']}",
            "sha256": e["sha256"],
            "size": e["size"],
            "manifest": manifest_rel,
        }
        catalogue.append(item)
        by_id.setdefault(pkg["id"], []).append(item)

    def sort_key(i):
        return (parse_version(i["version"]), -TYPE_ORDER[i["type"]])

    catalogue.sort(key=lambda i: (i["id"], sort_key(i)))
    projects = []
    for pid, items in sorted(by_id.items()):
        items.sort(key=sort_key, reverse=True)
        meta = projects_meta.get(pid, {})
        kinds = {i["type"] for i in items}
        category = "service" if kinds & {"initial", "patch"} else ("module" if "module" in kinds else "material")
        releases: dict[str, list] = {}
        for i in items:
            releases.setdefault(i["version"], []).append(i)
        projects.append({
            "id": pid,
            "name": meta.get("name") or items[0]["name"],
            "description": meta.get("description") or items[0].get("description", ""),
            "category": category,
            "latest": items[0]["version"],
            "releases": [{"version": v, "packages": sorted(p, key=lambda x: TYPE_ORDER[x["type"]])} for v, p in releases.items()],
        })
        _write(os.path.join(api, "packages", pid, "versions.json"),
               {"id": pid, "versions": [{"version": i["version"], "type": i["type"], "artifact": i["artifact"],
                                         "sha256": i["sha256"], "manifest": i["manifest"]} for i in items]})

    stamp = generated_at or ""
    _write(os.path.join(api, "protocol.json"), {**protocol_info("provider"), "provider": provider_name, "generated_at": stamp})
    _write(os.path.join(api, "registry.json"), {"provider": provider_name, "generated_at": stamp, "projects": projects})
    _write(os.path.join(api, "catalogue.json"), {"provider": provider_name, "generated_at": stamp, "packages": catalogue})
    embedded = sorted({(i["id"], i["version"], m["id"], m["version"]) for i in catalogue for m in i.get("modules", [])})
    _write(os.path.join(api, "modules.json"), {
        "modules": [i for i in catalogue if i["type"] == "module"],
        "embedded": [{"service": s, "service_version": sv, "id": mid, "version": mv} for s, sv, mid, mv in embedded],
    })
    _write(os.path.join(api, "materials.json"), {"materials": [i for i in catalogue if i["type"] == "material"]})
    return {"packages": len(catalogue), "projects": len(projects)}
