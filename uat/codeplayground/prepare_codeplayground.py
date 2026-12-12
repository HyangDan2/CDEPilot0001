"""Prepare CodePlayground (PKPilot0013) as HCP packages for the first UAT.

Runs on the HQ build PC (needs Node.js/npm with registry access for the build
step only). The PKPilot0013 checkout is only READ: it is copied into a work
folder and every change happens in that copy.

  python uat/codeplayground/prepare_codeplayground.py all --checkout <PKPilot0013> --work <dir> --version 2.2.0
  python uat/codeplayground/prepare_codeplayground.py patch --work <dir> --base-version 2.2.0 --version 2.2.1 [--checkout <newer checkout> | --marker]
  python uat/codeplayground/prepare_codeplayground.py lessons --checkout <PKPilot0013> --work <dir> --version 1.0.0

Steps of `all`:
  1. copy the checkout (without .git / node_modules)          -> <work>/src-<version>
  2. npm ci; tsc --noEmit; vite build --base ./                -> <work>/service-<version>
  3. vendor Pyodide core files (npm pack pyodide@<pin>)        -> <work>/service-<version>/pyodide/
  4. rewrite the jsDelivr Pyodide URL to the vendored folder
  5. scan for remaining external resource references (fails on any)
  6. write hcp-package.json and build the Initial package     -> <work>/packages/
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from hcp.packager import build  # noqa: E402

SERVICE_ID = "codeplayground"
LESSONS_ID = "codeplayground-lessons"
CDN_RE = re.compile(r"https://cdn\.jsdelivr\.net/pyodide/v(\d+\.\d+\.\d+)/full/")
LOCAL_PYODIDE = "../pyodide/"   # the worker lives in assets/, Pyodide is vendored next to it
PYODIDE_CORE = ("pyodide.js", "pyodide.mjs", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
SKIP = {".git", "node_modules", "dist", "test-results", "playwright-report"}

# Something the browser would fetch by itself. Plain <a href> navigation links and
# <meta>/<link rel=canonical> metadata are reported separately (they load nothing).
FETCHING = [
    ("script/img/iframe src", re.compile(r"""<(?:script|img|iframe|audio|video|source|embed)\b[^>]*\ssrc\s*=\s*["']\s*(?:https?:)?//""", re.I)),
    ("stylesheet/preload/icon link", re.compile(r"""<link\b(?=[^>]*\srel\s*=\s*["'](?:stylesheet|preload|modulepreload|icon|manifest|prefetch)["'])[^>]*\shref\s*=\s*["']\s*(?:https?:)?//""", re.I)),
    ("css url()/@import", re.compile(r"""(?:url\(\s*["']?|@import\s+["']?)(?:https?:)?//""", re.I)),
    ("importScripts/import()/fetch/Worker/WebSocket", re.compile(r"""(?:importScripts|import|fetch|Worker|SharedWorker|EventSource|WebSocket)\s*\(\s*["'`](?:https?:|wss?:)?//""", re.I)),
    ("jsDelivr / unpkg / cdnjs host", re.compile(r"cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com|fonts\.googleapis\.com|fonts\.gstatic\.com", re.I)),
]
INFO = re.compile(r"""https?://[^\s"'`<>)]+""")


def sh(cmd: list[str], cwd: str) -> None:
    print("+", " ".join(cmd), f"(in {cwd})", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, shell=(os.name == "nt"))


def copy_checkout(checkout: str, dest: str) -> None:
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.copytree(checkout, dest, ignore=lambda d, names: [n for n in names if n in SKIP])


def build_web(src: str, out: str) -> None:
    sh(["npm", "ci", "--no-audit", "--no-fund"], src)
    sh(["npx", "--no-install", "tsc", "--noEmit"], src)
    if os.path.exists(out):
        shutil.rmtree(out)
    sh(["npx", "--no-install", "vite", "build", "--base", "./", "--outDir", os.path.abspath(out), "--emptyOutDir"], src)


def find_pyodide_version(service: str) -> str:
    versions = set()
    for path in _text_files(service):
        versions.update(CDN_RE.findall(_read(path)))
    if len(versions) != 1:
        raise SystemExit(f"expected exactly one pinned Pyodide CDN version in the build, found {sorted(versions) or 'none'}")
    return versions.pop()


def vendor_pyodide(service: str, work: str, version: str, tarball: str | None) -> None:
    if not tarball:
        dl = os.path.join(work, "pyodide-npm")
        os.makedirs(dl, exist_ok=True)
        sh(["npm", "pack", f"pyodide@{version}", "--pack-destination", os.path.abspath(dl)], work)
        tarball = os.path.join(dl, f"pyodide-{version}.tgz")
    dest = os.path.join(service, "pyodide")
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(tarball) as tf:
        members = {m.name.split("/", 1)[1]: m for m in tf.getmembers() if m.isfile() and "/" in m.name}
        pkg = json.load(tf.extractfile(members["package.json"]))
        if pkg.get("version") != version:
            raise SystemExit(f"tarball is pyodide {pkg.get('version')}, build pins {version}")
        for name in PYODIDE_CORE:
            if name not in members:
                raise SystemExit(f"{name} missing from {tarball}")
            with tf.extractfile(members[name]) as src, open(os.path.join(dest, name), "wb") as out:
                shutil.copyfileobj(src, out)
    with open(os.path.join(dest, "VERSION.txt"), "w") as fh:
        fh.write(f"pyodide {version} (core files from npm package pyodide@{version})\n")


def rewrite_cdn(service: str) -> int:
    """Point every jsDelivr Pyodide URL at the vendored copy, resolved from the worker script's own URL."""
    expr = 'new URL("' + LOCAL_PYODIDE + '",self.location.href).href'
    pat = re.compile(r"""(["'`])https://cdn\.jsdelivr\.net/pyodide/v\d+\.\d+\.\d+/full/""")

    def repl(m: re.Match) -> str:
        q = m.group(1)
        return "`${" + expr + "}" if q == "`" else expr + "+" + q

    n = 0
    for path in _text_files(service, (".js", ".mjs")):
        if "/pyodide/" in path.replace(os.sep, "/"):
            continue
        text = _read(path)
        new, k = pat.subn(repl, text)
        if k:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new)
            n += k
    return n


def scan(service: str) -> dict:
    blocking, info = [], {}
    for path in _text_files(service):
        rel = os.path.relpath(path, service).replace(os.sep, "/")
        if rel.startswith("pyodide/"):
            continue  # vendored runtime: checked by its own version pin
        text = _read(path)
        for label, rx in FETCHING:
            for m in rx.finditer(text):
                blocking.append({"file": rel, "kind": label, "at": text[max(0, m.start() - 40):m.end() + 60]})
        for m in INFO.finditer(text):
            info.setdefault(m.group(0).rstrip(".,;"), set()).add(rel)
    return {"blocking": blocking, "other_urls": {u: sorted(f) for u, f in sorted(info.items())}}


def _text_files(root: str, exts=(".js", ".mjs", ".css", ".html", ".json", ".webmanifest", ".svg")):
    for dp, _, fns in os.walk(root):
        for fn in fns:
            if fn.endswith(exts):
                yield os.path.join(dp, fn)


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def service_spec(version: str, source: str, pyodide: str, app_version: str, ptype="initial", base_source=None, base=None) -> dict:
    spec = {
        "type": ptype, "id": SERVICE_ID, "version": version, "name": "HD2Lab CodePlayground",
        "description": "Lesson IDE (Python via vendored Pyodide, Git) built from PKPilot0013 for closed networks.",
        "source": source,
        "modules": [{"id": "lesson-ide-shell", "version": app_version}, {"id": "python-runtime", "version": pyodide},
                    {"id": "git-runtime", "version": app_version}],
        "install": {"entry": "index.html"},
        "origin": {"provider": "HD HQ", "source": "github.com/HyangDan2/PKPilot0013"},
    }
    if ptype == "initial":
        spec["supported_range"] = f">=2.0.0 <{version}"
    else:
        spec["base_source"], spec["patch_base"] = base_source, base
    return spec


def cmd_all(a) -> int:
    work = os.path.abspath(a.work)
    src, service = os.path.join(work, f"src-{a.version}"), os.path.join(work, f"service-{a.version}")
    os.makedirs(work, exist_ok=True)
    copy_checkout(a.checkout, src)
    with open(os.path.join(src, "package.json"), encoding="utf-8") as fh:
        app_version = json.load(fh)["version"]
    if a.dist:
        shutil.copytree(a.dist, service, dirs_exist_ok=False)
    else:
        build_web(src, service)
    pyv = find_pyodide_version(service)
    vendor_pyodide(service, work, pyv, a.pyodide_tarball)
    n = rewrite_cdn(service)
    print(f"rewrote {n} Pyodide CDN reference(s) to {LOCAL_PYODIDE}")
    report = scan(service)
    with open(os.path.join(work, f"scan-{a.version}.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    if report["blocking"]:
        print(json.dumps(report["blocking"], indent=2, ensure_ascii=False))
        raise SystemExit("external resources remain in the build; not packaging")
    out = os.path.join(work, "packages")
    os.makedirs(out, exist_ok=True)
    info = build(service_spec(a.version, service, pyv, app_version), out)
    print(f"built {info['path']} sha256 {info['sha256']}")
    return 0


def cmd_patch(a) -> int:
    work = os.path.abspath(a.work)
    base = os.path.join(work, f"service-{a.base_version}")
    new = os.path.join(work, f"service-{a.version}")
    if not os.path.isdir(base):
        raise SystemExit(f"{base} not found: run `all` for {a.base_version} first")
    if a.checkout:
        # Build the new tree exactly like `all`, without packaging it as an Initial.
        src = os.path.join(work, f"src-{a.version}")
        copy_checkout(a.checkout, src)
        build_web(src, new)
        vendor_pyodide(new, work, find_pyodide_version(new), a.pyodide_tarball)
        rewrite_cdn(new)
    else:
        # UAT marker patch: same application, one added file that shows the patched version.
        if os.path.exists(new):
            shutil.rmtree(new)
        shutil.copytree(base, new)
        with open(os.path.join(new, "hcp-uat-build.json"), "w") as fh:
            json.dump({"service": SERVICE_ID, "version": a.version, "patch_base": a.base_version,
                       "note": "UAT marker patch: application files are unchanged"}, fh, indent=2)
    report = scan(new)
    if report["blocking"]:
        raise SystemExit("external resources remain in the new build; not packaging")
    with open(os.path.join(new, "pyodide", "VERSION.txt"), encoding="utf-8") as fh:
        pyv = fh.read().split()[1]
    info = build(service_spec(a.version, new, pyv, a.app_version or a.version, "patch", base, a.base_version),
                 os.path.join(work, "packages"))
    m = info["manifest"]["payload"]
    print(f"built {info['path']} ({len(m['files'])} changed, {len(m.get('delete', []))} deleted) sha256 {info['sha256']}")
    return 0


def cmd_lessons(a) -> int:
    work = os.path.abspath(a.work)
    src = os.path.join(a.checkout, "src", "lessons")
    dest = os.path.join(work, f"lessons-{a.version}")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)
    names = sorted(n for n in os.listdir(src) if n.endswith(".md"))
    for n in names:
        shutil.copy2(os.path.join(src, n), dest)
    pub = os.path.join(a.checkout, "public", "lessons")
    if os.path.isdir(pub):
        shutil.copytree(pub, os.path.join(dest, "assets"))
    with open(os.path.join(dest, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"lessons": names, "source": "PKPilot0013/src/lessons"}, fh, indent=2)
    spec = {"type": "material", "id": LESSONS_ID, "version": a.version, "kind": "lesson",
            "name": "CodePlayground lessons", "description": f"{len(names)} markdown lessons from PKPilot0013",
            "source": dest,
            "requires": [{"kind": "service", "id": SERVICE_ID, "range": a.requires}],
            "origin": {"provider": "HD HQ", "source": "github.com/HyangDan2/PKPilot0013/src/lessons"}}
    out = os.path.join(work, "packages")
    os.makedirs(out, exist_ok=True)
    info = build(spec, out)
    print(f"built {info['path']} ({len(names)} lessons) sha256 {info['sha256']}")
    return 0


def cmd_scan(a) -> int:
    report = scan(a.service)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if report["blocking"] else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("all", help="build, vendor Pyodide, rewrite, scan and package the Initial")
    s.add_argument("--checkout", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--version", required=True)
    s.add_argument("--dist", help="use an already built vite output instead of running npm")
    s.add_argument("--pyodide-tarball", dest="pyodide_tarball", help="pyodide-<ver>.tgz already downloaded")
    s.set_defaults(fn=cmd_all)
    s = sub.add_parser("patch", help="build a file-level Patch from service-<base> to service-<version>")
    s.add_argument("--work", required=True)
    s.add_argument("--base-version", dest="base_version", required=True)
    s.add_argument("--version", required=True)
    s.add_argument("--checkout", help="newer PKPilot0013 checkout (omit for a UAT marker patch)")
    s.add_argument("--app-version", dest="app_version")
    s.add_argument("--pyodide-tarball", dest="pyodide_tarball")
    s.set_defaults(fn=cmd_patch)
    s = sub.add_parser("lessons", help="package src/lessons/*.md as a Material")
    s.add_argument("--checkout", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--version", required=True)
    s.add_argument("--requires", default=">=2.2.0 <3.0.0", help="service range the lessons need")
    s.set_defaults(fn=cmd_lessons)
    s = sub.add_parser("scan", help="report external resource references in a built service folder")
    s.add_argument("--service", required=True)
    s.set_defaults(fn=cmd_scan)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
