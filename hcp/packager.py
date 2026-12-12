"""HCP Packager: builds Initial / Patch / Module / Material packages.

A package is described by a small JSON spec (see ``spec/HCP-SPEC.md`` §8 and
``samples/*/hcp-package.json``). The packager

* collects the source tree (skipping VCS/build noise),
* refuses secrets and credential files (it never silently ships them),
* computes per-file sha256, the payload digest and the manifest,
* for patches, diffs two trees file by file (no binary delta engine),
* writes a deterministic ``.hcp`` archive plus a ``.sha256`` sidecar.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import os
import re

from . import PACKAGE_EXTENSION, PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS, __version__
from .manifest import ManifestError, payload_digest, safe_relpath, validate
from .package import sha256_file, write_package

DEFAULT_EXCLUDES = [
    ".git", ".git/*", ".hg/*", ".svn/*", "node_modules/*", "__pycache__/*", "*.pyc",
    ".DS_Store", "Thumbs.db", "hcp-package.json",
]
# Files that must never travel inside a package. Listing one in the spec's
# "exclude" skips it; otherwise the build fails so nobody ships it by accident.
SECRET_NAME_PATTERNS = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.kdbx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    ".npmrc", ".pypirc", ".netrc", ".git-credentials", "credentials.json", "*credentials*.json", "secrets.*",
    "*.keystore", "service-account*.json",
]
SECRET_CONTENT_PATTERNS = [
    (re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"), "private key"),
    (re.compile(rb"\bAKIA[0-9A-Z]{16}\b"), "AWS access key id"),
    (re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), "GitHub token"),
    (re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{40,}\b"), "GitHub fine-grained token"),
    (re.compile(rb"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), "Slack token"),
    (re.compile(rb"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{32,}\b"), "API secret key"),
    (re.compile(rb"\bAIza[0-9A-Za-z_-]{35}\b"), "Google API key"),
]
CONTENT_SCAN_LIMIT = 8 * 1024 * 1024


class PackagerError(Exception):
    pass


def _match(rel: str, patterns: list[str]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    for pat in patterns:
        if fnmatch.fnmatchcase(rel, pat) or fnmatch.fnmatchcase(name, pat):
            return True
        if pat.endswith("/*") and (rel + "/").startswith(pat[:-1]):
            return True
        if pat.endswith("/*") and ("/" + pat[:-2] + "/") in ("/" + rel):
            return True
    return False


def collect(source: str, exclude: list[str] | None = None) -> dict[str, str]:
    """Return {payload path: absolute file path} for a source tree."""
    if not os.path.isdir(source):
        raise PackagerError(f"source directory not found: {source}")
    excl = DEFAULT_EXCLUDES + list(exclude or [])
    out: dict[str, str] = {}
    problems: list[str] = []
    root = os.path.realpath(source)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        keep = []
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            if os.path.islink(full):
                problems.append(f"symlink not allowed: {rel_dir}{d}")
                continue
            if not _match(rel_dir + d, excl) and not _match(rel_dir + d + "/x", excl):
                keep.append(d)
        dirnames[:] = keep
        for f in sorted(filenames):
            rel = rel_dir + f
            full = os.path.join(dirpath, f)
            if _match(rel, excl):
                continue
            if os.path.islink(full) or not os.path.isfile(full):
                problems.append(f"only regular files can be packaged: {rel}")
                continue
            if safe_relpath(rel) is None:
                problems.append(f"unsupported file name: {rel!r}")
                continue
            if _match(rel, SECRET_NAME_PATTERNS):
                problems.append(f"refusing to package credential/secret file: {rel} (add it to 'exclude' to skip it)")
                continue
            out[rel] = full
    for rel, full in out.items():
        if os.path.getsize(full) <= CONTENT_SCAN_LIMIT:
            with open(full, "rb") as fh:
                data = fh.read()
            for rx, label in SECRET_CONTENT_PATTERNS:
                if rx.search(data):
                    problems.append(f"refusing to package {rel}: contains what looks like a {label}")
                    break
    if problems:
        raise PackagerError("; ".join(problems))
    return out


def _entries(files: dict[str, str]) -> list[dict]:
    return [{"path": rel, "size": os.path.getsize(full), "sha256": sha256_file(full)} for rel, full in sorted(files.items())]


def load_spec(spec_path: str, overrides: dict | None = None) -> dict:
    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    spec = {**spec, **{k: v for k, v in (overrides or {}).items() if v is not None}}
    base = os.path.dirname(os.path.abspath(spec_path))
    for key in ("source", "base_source"):
        if spec.get(key) and not os.path.isabs(spec[key]):
            spec[key] = os.path.normpath(os.path.join(base, spec[key]))
    return spec


def artifact_name(pkg_id: str, version: str, ptype: str) -> str:
    return f"{pkg_id}-{version}-{ptype}{PACKAGE_EXTENSION}"


def build(spec: dict, out_dir: str, created_at: str | None = None) -> dict:
    """Build one package from ``spec``. Returns {path, sha256, manifest}."""
    ptype = spec.get("type")
    proto = spec.get("hcp_version", PROTOCOL_VERSION)
    if proto not in SUPPORTED_PROTOCOL_VERSIONS:
        raise PackagerError(f"cannot write protocol {proto}; this packager writes {', '.join(SUPPORTED_PROTOCOL_VERSIONS)}")
    if not spec.get("source"):
        raise PackagerError("spec.source is required")
    exclude = spec.get("exclude", [])
    new_files = collect(spec["source"], exclude)
    delete: list[str] = []
    if ptype == "patch":
        if not spec.get("base_source"):
            raise PackagerError("patch packages need spec.base_source (the tree of the base version)")
        old_files = collect(spec["base_source"], exclude)
        old_hash = {rel: sha256_file(p) for rel, p in old_files.items()}
        changed = {rel: p for rel, p in new_files.items() if old_hash.get(rel) != sha256_file(p)}
        delete = sorted(set(old_files) - set(new_files))
        payload_files = changed
    else:
        payload_files = new_files
    entries = _entries(payload_files)

    compat: dict = {}
    if spec.get("supported_range"):
        compat["supported_range"] = spec["supported_range"]
    if ptype == "patch":
        compat["patch_base"] = spec.get("patch_base")
    if spec.get("requires"):
        compat["requires"] = spec["requires"]

    pkg = {"id": spec.get("id"), "type": ptype, "version": spec.get("version")}
    for k in ("name", "description", "kind"):
        if spec.get(k):
            pkg[k] = spec[k]
    origin = {
        "provider": (spec.get("origin") or {}).get("provider", "HCP Provider"),
        "created_at": created_at or _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "tool": f"hcp-packager/{__version__}",
    }
    if (spec.get("origin") or {}).get("source"):
        origin["source"] = spec["origin"]["source"]

    manifest = {
        "hcp_version": proto,
        "package": pkg,
        "compatibility": compat,
        "payload": {"files": entries, "digest": payload_digest(entries, delete)},
        "origin": origin,
        "install": dict(spec.get("install") or {}),
    }
    if delete:
        manifest["payload"]["delete"] = delete
    if spec.get("modules"):
        manifest["modules"] = spec["modules"]
    errors = validate(manifest)
    if errors:
        raise ManifestError(errors)
    out_path = os.path.join(out_dir, artifact_name(pkg["id"], pkg["version"], ptype))
    digest = write_package(out_path, manifest, payload_files)
    return {"path": out_path, "sha256": digest, "manifest": manifest}
