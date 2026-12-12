"""Build the independent deployment bundles into dist/ (reproducible).

  dist/hcp-provider-<ver>.zip  HQ toolkit (packager CLI + Provider UI) and a prebuilt
                               sample static site (site/) ready for any static host
  dist/hcp-relay-<ver>.zip     Relay server + UI (Enterprise Cloud PC)
  dist/hcp-client-<ver>.zip    Client server + UI + install engine (AF Server)
  dist/SHA256SUMS

Each bundle contains only the Python standard library code it needs; nothing
is downloaded at install or run time. Zips are deterministic (sorted entries,
fixed timestamps), so the same commit gives the same bytes:

  python tools/build_dist.py            # -> dist/
  python tools/build_dist.py --check    # rebuild into a temp dir and compare hashes
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from hcp import __version__  # noqa: E402

FIXED = (1980, 1, 1, 0, 0, 0)
SKIP_DIRS = {"__pycache__", ".git", "node_modules"}

COMMON = ["hcp", "web-common", "spec", "docs/OPERATIONS.md"]
BUNDLES = {
    "provider": COMMON + ["provider", "samples", "docs/PROVIDER.md", "docs/PACKAGING.md", "uat/codeplayground"],
    "relay": COMMON + ["relay", "config/relay.example.json", "docs/RELAY.md"],
    "client": COMMON + ["client", "config/client.example.json", "docs/CLIENT.md"],
}


def _files(rel: str):
    full = os.path.join(ROOT, rel)
    if not os.path.exists(full):
        return
    if os.path.isfile(full):
        yield rel
        return
    for dp, dns, fns in os.walk(full):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
        for fn in sorted(fns):
            if fn.endswith((".pyc", ".pyo")):
                continue
            yield os.path.relpath(os.path.join(dp, fn), ROOT).replace(os.sep, "/")


def _write_zip(path: str, prefix: str, entries: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in sorted(entries):
            info = zipfile.ZipInfo(f"{prefix}/{name}", FIXED)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, entries[name])


def _readme(kind: str) -> bytes:
    run = {
        "provider": "python -m hcp build --spec <hcp-package.json> --out packages\n"
                    "python -m hcp provider-build --packages packages --out site --projects <projects.json> --clean\n"
                    "# site/ 폴더를 정적 호스팅(GitHub Pages 등)에 그대로 올립니다. 예시: 이 번들의 site/\n",
        "relay": "python -m relay init-config --out relay.json --host 127.0.0.1 --port <포트> --data-dir data\n"
                 "# relay.json에 targets / allowed_target_hosts / path_relay 를 채운 뒤\n"
                 "python -m relay run --config relay.json\n",
        "client": "python -m client init-config --out client.json --host <주소> --port <포트> --data-dir data\n"
                  "python -m client run --config client.json\n",
    }[kind]
    return (f"HCP {kind.capitalize()} {__version__} (HyperDimensional Connection Protocol)\n\n"
            "필요: Python 3.11 이상 (표준 라이브러리만 사용, 설치할 패키지 없음, 인터넷 불필요)\n\n"
            f"실행:\n{run}\n자세한 내용: docs/ 와 spec/\n").encode("utf-8")


def build(out_dir: str) -> dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    sums = {}
    for kind, items in BUNDLES.items():
        entries: dict[str, bytes] = {}
        for item in items:
            for rel in _files(item):
                with open(os.path.join(ROOT, rel), "rb") as fh:
                    entries[rel] = fh.read()
        entries["README.txt"] = _readme(kind)
        if kind == "provider":
            entries.update(_sample_site())
        name = f"hcp-{kind}-{__version__}.zip"
        path = os.path.join(out_dir, name)
        _write_zip(path, f"hcp-{kind}-{__version__}", entries)
        with open(path, "rb") as fh:
            sums[name] = hashlib.sha256(fh.read()).hexdigest()
    with open(os.path.join(out_dir, "SHA256SUMS"), "w", encoding="utf-8") as fh:
        for n in sorted(sums):
            fh.write(f"{sums[n]}  {n}\n")
    return sums


def _sample_site() -> dict[str, bytes]:
    """Build the sample packages and static site with fixed timestamps (reproducible)."""
    tmp = tempfile.mkdtemp()
    try:
        env = dict(os.environ, PYTHONPATH=ROOT, PYTHONDONTWRITEBYTECODE="1")
        pk, site = os.path.join(tmp, "pk"), os.path.join(tmp, "site")
        for spec in ("demo-portal/initial-1.0.0.json", "demo-portal/patch-1.1.0.json", "demo-portal/initial-1.1.0.json",
                     "demo-theme-dark/hcp-package.json", "demo-lesson-intro/hcp-package.json"):
            subprocess.run([sys.executable, "-m", "hcp", "build", "--spec", os.path.join(ROOT, "samples", spec), "--out", pk,
                            "--created-at", "2026-01-01T00:00:00Z"], check=True, env=env, capture_output=True)
        subprocess.run([sys.executable, "-m", "hcp", "provider-build", "--packages", pk, "--out", site, "--projects",
                        os.path.join(ROOT, "samples", "projects.json"), "--provider-name", "HD HQ",
                        "--generated-at", "2026-01-01T00:00:00Z", "--clean"], check=True, env=env, capture_output=True)
        out = {}
        for dp, _, fns in os.walk(site):
            for fn in fns:
                full = os.path.join(dp, fn)
                with open(full, "rb") as fh:
                    out["site/" + os.path.relpath(full, site).replace(os.sep, "/")] = fh.read()
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--check", action="store_true", help="build twice and confirm identical bytes")
    a = ap.parse_args()
    sums = build(a.out)
    for n, s in sorted(sums.items()):
        print(f"{s}  {n}")
    if a.check:
        again = build(tempfile.mkdtemp())
        same = again == sums
        print("reproducible:", "yes" if same else "NO")
        return 0 if same else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
