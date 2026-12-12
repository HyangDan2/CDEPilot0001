"""T02/T03/T18: package building, determinism, integrity and secret refusal."""

import json
import os
import tempfile
import unittest
import zipfile

from hcp.manifest import payload_digest
from hcp.package import read_sidecar, sha256_file, verify
from hcp.packager import PackagerError, build, collect
from tests.helpers import build_all, build_sample, make_package, rewrite


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.pk = build_all(cls.tmp)

    def test_all_types_verify(self):  # T02, T03
        for name, info in self.pk.items():
            res = verify(info["path"])
            self.assertTrue(res.ok, (name, res.errors))
            self.assertEqual(read_sidecar(info["path"]), sha256_file(info["path"]))
        self.assertEqual({i["manifest"]["package"]["type"] for i in self.pk.values()}, {"initial", "patch", "module", "material"})

    def test_patch_is_file_level(self):  # T02
        m = self.pk["patch-1.1.0"]["manifest"]
        self.assertEqual(m["compatibility"]["patch_base"], "1.0.0")
        self.assertEqual(m["payload"]["delete"], ["legacy.txt"])
        paths = {f["path"] for f in m["payload"]["files"]}
        self.assertIn("news.html", paths)
        self.assertNotIn("about.html", paths)  # unchanged file is not carried

    def test_deterministic(self):
        other = tempfile.mkdtemp()
        again = build_sample("initial-1.0.0", other)
        self.assertEqual(again["sha256"], self.pk["initial-1.0.0"]["sha256"])

    def test_protocol_1_0_build(self):
        out = tempfile.mkdtemp()
        info = build_sample("module", out, hcp_version="1.0")
        self.assertEqual(info["manifest"]["hcp_version"], "1.0")
        self.assertTrue(verify(info["path"]).ok)


class IntegrityTests(unittest.TestCase):  # T18
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.src = build_sample("initial-1.0.0", cls.tmp)["path"]

    def out(self, name):
        return os.path.join(self.tmp, name)

    def test_truncated(self):
        p = self.out("trunc.hcp")
        with open(self.src, "rb") as f, open(p, "wb") as g:
            g.write(f.read()[:400])
        self.assertEqual(verify(p).code, "E_PACKAGE_CORRUPT")

    def test_payload_tampered(self):
        p = self.out("tamper.hcp")
        rewrite(self.src, p, mutate_entries=lambda e: e.__setitem__("payload/index.html", b"<h1>evil</h1>"))
        self.assertEqual(verify(p).code, "E_CHECKSUM_MISMATCH")

    def test_expected_sha_mismatch(self):
        self.assertEqual(verify(self.src, "0" * 64).code, "E_CHECKSUM_MISMATCH")

    def test_undeclared_entry(self):
        p = self.out("extra.hcp")
        rewrite(self.src, p, mutate_entries=lambda e: e.__setitem__("payload/extra.js", b"alert(1)"))
        self.assertFalse(verify(p).ok)

    def test_traversal_entry(self):
        p = self.out("trav.hcp")
        rewrite(self.src, p, mutate_entries=lambda e: e.__setitem__("payload/../../evil", b"x"))
        self.assertFalse(verify(p).ok)

    def test_manifest_invalid(self):
        p = self.out("badman.hcp")
        rewrite(self.src, p, mutate_manifest=lambda m: m["package"].__setitem__("type", "plugin"))
        self.assertEqual(verify(p).code, "E_MANIFEST_INVALID")

    def test_higher_protocol(self):
        p = self.out("proto.hcp")
        rewrite(self.src, p, mutate_manifest=lambda m: m.__setitem__("hcp_version", "1.2"))
        self.assertEqual(verify(p).code, "E_PROTOCOL_UNSUPPORTED")

    def test_unsafe_path_declared(self):
        m = json.loads(zipfile.ZipFile(self.src).read("hcp-manifest.json"))
        m["payload"]["files"] = [{"path": "../x", "size": 1, "sha256": "0" * 64}]
        m["payload"]["digest"] = payload_digest(m["payload"]["files"], [])
        p = self.out("unsafe.hcp")
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("hcp-manifest.json", json.dumps(m))
        self.assertIn(verify(p).code, ("E_UNSAFE_PATH", "E_MANIFEST_INVALID"))

    def test_symlink_entry(self):
        p = self.out("link.hcp")
        def add_link(e):
            pass
        rewrite(self.src, p)
        with zipfile.ZipFile(p, "a") as zf:
            info = zipfile.ZipInfo("payload/link")
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, "/etc/passwd")
        self.assertFalse(verify(p).ok)


class SecretTests(unittest.TestCase):
    def _tree(self, files):
        d = tempfile.mkdtemp()
        for rel, text in files.items():
            p = os.path.join(d, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write(text)
        return d

    def test_secret_filename_refused(self):
        with self.assertRaises(PackagerError):
            collect(self._tree({"index.html": "ok", ".env": "A=1"}))

    def test_secret_content_refused(self):
        with self.assertRaises(PackagerError):
            collect(self._tree({"cfg.js": "const k = 'ghp_" + "a" * 36 + "';"}))
        with self.assertRaises(PackagerError):
            collect(self._tree({"k.txt": "-----BEGIN RSA PRIVATE KEY-----\nabc"}))

    def test_build_refuses_unknown_protocol(self):
        with self.assertRaises(PackagerError):
            build({"type": "material", "id": "x", "version": "1.0.0", "source": self._tree({"a.md": "x"}),
                   "hcp_version": "2.0"}, tempfile.mkdtemp())


if __name__ == "__main__":
    unittest.main()
