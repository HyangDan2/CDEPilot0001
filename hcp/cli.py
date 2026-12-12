"""``python -m hcp`` — HCP Packager and Provider build tool."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from . import PROTOCOL_VERSION, __version__
from .manifest import ManifestError, summary
from .package import read_sidecar, verify
from .packager import PackagerError, build, load_spec
from .registry import RegistryError, build_static_registry

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def cmd_build(a) -> int:
    spec = load_spec(a.spec, {"version": a.version, "source": a.source, "base_source": a.base_source,
                              "patch_base": a.patch_base, "hcp_version": a.hcp_version})
    if a.source and not os.path.isabs(a.source):
        spec["source"] = os.path.abspath(a.source)
    if a.base_source and not os.path.isabs(a.base_source):
        spec["base_source"] = os.path.abspath(a.base_source)
    res = build(spec, a.out, created_at=a.created_at)
    _print({"package": res["path"], "sha256": res["sha256"], **{k: v for k, v in summary(res["manifest"]).items()
                                                               if k in ("id", "type", "version", "file_count", "delete_count")}})
    return 0


def cmd_verify(a) -> int:
    expected = a.sha256 or (read_sidecar(a.package) if not a.no_sidecar else None)
    res = verify(a.package, expected)
    out = res.to_dict()
    out["sidecar_checked"] = bool(expected)
    if res.manifest:
        out["summary"] = summary(res.manifest)
    _print(out)
    return 0 if res.ok else 2


def cmd_inspect(a) -> int:
    res = verify(a.package)
    if res.manifest is None:
        _print(res.to_dict())
        return 2
    _print(res.manifest)
    return 0 if res.ok else 2


def cmd_registry(a) -> int:
    _print(build_static_registry(a.packages, a.out, a.projects, a.provider_name, a.generated_at))
    return 0


def cmd_provider_build(a) -> int:
    """Static Provider bundle: frontend + static registry + artifacts in one folder."""
    if os.path.isdir(a.out) and os.listdir(a.out):
        if not a.clean:
            print(f"output directory not empty: {a.out} (use --clean)", file=sys.stderr)
            return 2
        shutil.rmtree(a.out)
    web = a.web or os.path.join(REPO_ROOT, "provider", "web")
    shutil.copytree(web, a.out)
    common = os.path.join(REPO_ROOT, "web-common", "base.css")
    if os.path.isfile(common) and not os.path.isfile(os.path.join(a.out, "assets", "base.css")):
        shutil.copyfile(common, os.path.join(a.out, "assets", "base.css"))
    stats = build_static_registry(a.packages, a.out, a.projects, a.provider_name, a.generated_at)
    # GitHub Pages: serve files as-is (no Jekyll processing).
    open(os.path.join(a.out, ".nojekyll"), "w").close()
    _print({"out": a.out, **stats})
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="hcp", description=f"HCP Packager {__version__} (protocol {PROTOCOL_VERSION})")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="build a package from a hcp-package.json spec")
    b.add_argument("--spec", required=True)
    b.add_argument("--out", required=True, help="output directory")
    b.add_argument("--version")
    b.add_argument("--source")
    b.add_argument("--base-source", dest="base_source")
    b.add_argument("--patch-base", dest="patch_base")
    b.add_argument("--hcp-version", dest="hcp_version", help="protocol version to write (default %(default)s)")
    b.add_argument("--created-at", dest="created_at", help="fixed timestamp for reproducible builds")
    b.set_defaults(fn=cmd_build)

    v = sub.add_parser("verify", help="verify structure, manifest and checksums of a package")
    v.add_argument("package")
    v.add_argument("--sha256", help="expected package sha256 (default: <package>.sha256 sidecar if present)")
    v.add_argument("--no-sidecar", action="store_true")
    v.set_defaults(fn=cmd_verify)

    i = sub.add_parser("inspect", help="print a package manifest")
    i.add_argument("package")
    i.set_defaults(fn=cmd_inspect)

    for name, fn, helptext in (("registry", cmd_registry, "generate the static registry only"),
                               ("provider-build", cmd_provider_build, "build the static Provider bundle")):
        r = sub.add_parser(name, help=helptext)
        r.add_argument("--packages", required=True, help="directory of .hcp files")
        r.add_argument("--out", required=True)
        r.add_argument("--projects", help="projects.json with display names/descriptions")
        r.add_argument("--provider-name", dest="provider_name", default="HCP Provider")
        r.add_argument("--generated-at", dest="generated_at")
        if name == "provider-build":
            r.add_argument("--web", help="frontend source directory (default provider/web)")
            r.add_argument("--clean", action="store_true", help="empty --out first")
        r.set_defaults(fn=fn)

    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (PackagerError, ManifestError, RegistryError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
