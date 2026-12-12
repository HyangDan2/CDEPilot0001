"""Shared helpers for the HCP test suite: build sample packages into a temp dir."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.path.join(ROOT, "samples")

from hcp.package import write_package  # noqa: E402
from hcp.packager import build, load_spec  # noqa: E402

FIXED_TIME = "2026-01-01T00:00:00Z"

SAMPLE_SPECS = {
    "initial-1.0.0": "demo-portal/initial-1.0.0.json",
    "patch-1.1.0": "demo-portal/patch-1.1.0.json",
    "initial-1.1.0": "demo-portal/initial-1.1.0.json",
    "module": "demo-theme-dark/hcp-package.json",
    "material": "demo-lesson-intro/hcp-package.json",
}


def build_sample(name: str, out_dir: str, **overrides) -> dict:
    spec = load_spec(os.path.join(SAMPLES, SAMPLE_SPECS[name]), overrides)
    return build(spec, out_dir, FIXED_TIME)


def build_all(out_dir: str) -> dict[str, dict]:
    return {k: build_sample(k, out_dir) for k in SAMPLE_SPECS}


def rewrite(src: str, dst: str, mutate_manifest=None, mutate_entries=None) -> None:
    """Copy a package, optionally changing its manifest / entries (for negative tests)."""
    with zipfile.ZipFile(src) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    manifest = json.loads(entries["hcp-manifest.json"])
    if mutate_manifest:
        mutate_manifest(manifest)
    entries["hcp-manifest.json"] = json.dumps(manifest).encode()
    if mutate_entries:
        mutate_entries(entries)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, data in entries.items():
            zf.writestr(n, data)


def make_package(out_path: str, manifest: dict, files: dict[str, bytes]) -> str:
    """Write a package from in-memory files through the real writer (recomputes nothing)."""
    tmp = tempfile.mkdtemp()
    try:
        paths = {}
        for rel, data in files.items():
            p = os.path.join(tmp, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)
            paths[rel] = p
        return write_package(out_path, manifest, paths)
    finally:
        shutil.rmtree(tmp)
