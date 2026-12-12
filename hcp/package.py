"""Reading, verifying and extracting ``.hcp`` packages.

Package format (HCP 1.x): a ZIP archive containing exactly

* ``hcp-manifest.json`` — the manifest (UTF-8 JSON), and
* ``payload/<path>`` — one entry per ``payload.files[*].path``.

Nothing else is allowed in the archive. Every receiver (Relay, Client) uses
:func:`open_package` / :func:`verify` before trusting anything in it.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import zipfile
import zlib
from dataclasses import dataclass, field

from . import MANIFEST_NAME, PAYLOAD_PREFIX
from .manifest import safe_relpath, validate

MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_PACKAGE_BYTES = 2 * 1024 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class VerifyResult:
    ok: bool
    manifest: dict | None = None
    errors: list[str] = field(default_factory=list)
    package_sha256: str | None = None
    package_bytes: int = 0
    code: str = "OK"

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "code": self.code,
            "errors": self.errors,
            "package_sha256": self.package_sha256,
            "package_bytes": self.package_bytes,
        }


def _fail(code: str, errors: list[str], **kw) -> VerifyResult:
    return VerifyResult(ok=False, code=code, errors=errors, **kw)


def verify(path: str, expected_sha256: str | None = None) -> VerifyResult:
    """Structural + integrity verification of a package file.

    Codes: ``OK``, ``E_PACKAGE_CORRUPT``, ``E_CHECKSUM_MISMATCH``,
    ``E_MANIFEST_INVALID``, ``E_PROTOCOL_UNSUPPORTED``, ``E_UNSAFE_PATH``.
    """
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return _fail("E_PACKAGE_CORRUPT", [f"cannot read package: {exc}"])
    if size > MAX_PACKAGE_BYTES:
        return _fail("E_PACKAGE_CORRUPT", ["package too large"], package_bytes=size)
    pkg_sha = sha256_file(path)
    if expected_sha256 and expected_sha256.lower() != pkg_sha:
        return _fail("E_CHECKSUM_MISMATCH", [f"package sha256 {pkg_sha} != expected {expected_sha256}"], package_sha256=pkg_sha, package_bytes=size)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        return _fail("E_PACKAGE_CORRUPT", [f"not a valid HCP archive: {exc}"], package_sha256=pkg_sha, package_bytes=size)
    with zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if MANIFEST_NAME not in names:
            return _fail("E_MANIFEST_INVALID", [f"{MANIFEST_NAME} missing"], package_sha256=pkg_sha, package_bytes=size)
        if len(names) != len(set(names)):
            return _fail("E_PACKAGE_CORRUPT", ["duplicate archive entries"], package_sha256=pkg_sha, package_bytes=size)
        total = 0
        for info in infos:
            mode = (info.external_attr >> 16) & 0o170000
            if mode and mode not in (stat.S_IFREG, stat.S_IFDIR):
                return _fail("E_UNSAFE_PATH", [f"non-regular archive entry: {info.filename}"], package_sha256=pkg_sha, package_bytes=size)
            if info.is_dir():
                return _fail("E_PACKAGE_CORRUPT", [f"unexpected directory entry: {info.filename}"], package_sha256=pkg_sha, package_bytes=size)
            total += info.file_size
        if total > MAX_UNCOMPRESSED_BYTES:
            return _fail("E_PACKAGE_CORRUPT", ["uncompressed size too large"], package_sha256=pkg_sha, package_bytes=size)
        minfo = zf.getinfo(MANIFEST_NAME)
        if minfo.file_size > MAX_MANIFEST_BYTES:
            return _fail("E_MANIFEST_INVALID", ["manifest too large"], package_sha256=pkg_sha, package_bytes=size)
        try:
            manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, zipfile.BadZipFile, OSError) as exc:
            return _fail("E_MANIFEST_INVALID", [f"manifest is not valid JSON: {exc}"], package_sha256=pkg_sha, package_bytes=size)
        errors = validate(manifest)
        if errors:
            code = "E_PROTOCOL_UNSUPPORTED" if errors[0].startswith("hcp_version") else "E_MANIFEST_INVALID"
            if any("unsafe" in e for e in errors):
                code = "E_UNSAFE_PATH"
            return _fail(code, errors, manifest=manifest if isinstance(manifest, dict) else None, package_sha256=pkg_sha, package_bytes=size)

        expected = {PAYLOAD_PREFIX + f["path"]: f for f in manifest["payload"]["files"]}
        actual = {n for n in names if n != MANIFEST_NAME}
        extra = sorted(actual - set(expected))
        missing = sorted(set(expected) - actual)
        if extra:
            unsafe = [n for n in extra if not n.startswith(PAYLOAD_PREFIX) or safe_relpath(n[len(PAYLOAD_PREFIX):]) is None]
            code = "E_UNSAFE_PATH" if unsafe else "E_PACKAGE_CORRUPT"
            return _fail(code, [f"archive entries not declared in manifest: {extra[:10]}"], manifest=manifest, package_sha256=pkg_sha, package_bytes=size)
        if missing:
            return _fail("E_PACKAGE_CORRUPT", [f"payload files missing from archive: {missing[:10]}"], manifest=manifest, package_sha256=pkg_sha, package_bytes=size)
        bad = []
        for name, f in expected.items():
            h = hashlib.sha256()
            n = 0
            try:
                with zf.open(name) as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(chunk)
                        n += len(chunk)
            except (zipfile.BadZipFile, OSError, EOFError, zlib.error) as exc:
                return _fail("E_PACKAGE_CORRUPT", [f"cannot read {name}: {exc}"], manifest=manifest, package_sha256=pkg_sha, package_bytes=size)
            if n != f["size"] or h.hexdigest() != f["sha256"]:
                bad.append(f["path"])
        if bad:
            return _fail("E_CHECKSUM_MISMATCH", [f"payload checksum mismatch: {bad[:10]}"], manifest=manifest, package_sha256=pkg_sha, package_bytes=size)
    return VerifyResult(ok=True, manifest=manifest, package_sha256=pkg_sha, package_bytes=size)


def extract_payload(path: str, manifest: dict, dest: str) -> None:
    """Extract the declared payload files of an already verified package into ``dest``.

    Paths come from the validated manifest (never from archive names) and are
    re-checked to stay inside ``dest``.
    """
    root = os.path.realpath(dest)
    with zipfile.ZipFile(path) as zf:
        for f in manifest["payload"]["files"]:
            rel = safe_relpath(f["path"])
            if rel is None:
                raise ValueError(f"unsafe path {f['path']!r}")
            target = os.path.realpath(os.path.join(root, *rel.split("/")))
            if not (target == root or target.startswith(root + os.sep)):
                raise ValueError(f"path escapes destination: {rel}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            h = hashlib.sha256()
            with zf.open(PAYLOAD_PREFIX + rel) as src, open(target, "wb") as out:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    h.update(chunk)
                    out.write(chunk)
            if h.hexdigest() != f["sha256"]:
                raise ValueError(f"checksum changed during extraction: {rel}")


def write_package(out_path: str, manifest: dict, files: dict[str, str]) -> str:
    """Write a deterministic package. ``files`` maps payload path -> source file path.

    Returns the package sha256 and writes ``<out_path>.sha256`` next to it.
    """
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    fixed = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        info = zipfile.ZipInfo(MANIFEST_NAME, date_time=fixed)
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        for rel in sorted(files):
            info = zipfile.ZipInfo(PAYLOAD_PREFIX + rel, date_time=fixed)
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(files[rel], "rb") as src, zf.open(info, "w") as dst:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    dst.write(chunk)
    os.replace(tmp, out_path)
    digest = sha256_file(out_path)
    with open(out_path + ".sha256", "w", encoding="utf-8") as fh:
        fh.write(f"{digest}  {os.path.basename(out_path)}\n")
    return digest


def read_sidecar(path: str) -> str | None:
    """Return the sha256 from ``<package>.sha256`` if present."""
    side = path + ".sha256"
    if not os.path.isfile(side):
        return None
    with open(side, encoding="utf-8") as fh:
        first = fh.read(200).split()
    return first[0].lower() if first else None


def manifest_bytes(path: str) -> bytes:
    with zipfile.ZipFile(path) as zf:
        return zf.read(MANIFEST_NAME)


def read_manifest_from_bytes(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
