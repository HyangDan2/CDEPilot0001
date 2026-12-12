"""T01: protocol / version rules and manifest validation."""

import copy
import os
import tempfile
import unittest

from hcp.manifest import payload_digest, safe_relpath, validate
from hcp.versions import compare, is_range, is_version, satisfies
from tests.helpers import build_sample


class VersionTests(unittest.TestCase):
    def test_versions(self):
        self.assertTrue(is_version("1.2.3"))
        for bad in ("1.2", "01.2.3", "1.2.3-beta", "v1.2.3", "", None, 1):
            self.assertFalse(is_version(bad), bad)
        self.assertEqual(compare("1.10.0", "1.9.9"), 1)
        self.assertEqual(compare("1.0.0", "1.0.0"), 0)

    def test_ranges(self):
        self.assertTrue(satisfies("1.5.0", ">=1.0.0 <2.0.0"))
        self.assertFalse(satisfies("2.0.0", ">=1.0.0 <2.0.0"))
        self.assertTrue(satisfies("1.0.0", "=1.0.0"))
        self.assertTrue(satisfies("9.9.9", "*"))
        self.assertFalse(is_range(">=1.0 <2"))
        self.assertFalse(is_range(""))


class ManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.initial = build_sample("initial-1.0.0", cls.tmp)["manifest"]
        cls.patch = build_sample("patch-1.1.0", cls.tmp)["manifest"]

    def test_samples_valid(self):
        self.assertEqual(validate(self.initial), [])
        self.assertEqual(validate(self.patch), [])

    def _broken(self, fn):
        m = copy.deepcopy(self.initial)
        fn(m)
        return validate(m)

    def test_unknown_key_rejected(self):
        self.assertTrue(self._broken(lambda m: m.__setitem__("extra", 1)))
        self.assertTrue(self._broken(lambda m: m["package"].__setitem__("evil", "x")))

    def test_required_fields(self):
        self.assertTrue(self._broken(lambda m: m.pop("payload")))
        self.assertTrue(self._broken(lambda m: m["origin"].pop("provider")))
        self.assertTrue(self._broken(lambda m: m["package"].__setitem__("version", "1.0")))

    def test_protocol(self):
        self.assertIn("unsupported", self._broken(lambda m: m.__setitem__("hcp_version", "1.2"))[0])
        self.assertIn("unsupported", self._broken(lambda m: m.__setitem__("hcp_version", "2.0"))[0])
        # install.preserve is a 1.1 feature: a 1.0 manifest carrying it is invalid.
        self.assertTrue(self._broken(lambda m: m.__setitem__("hcp_version", "1.0")))

    def test_digest(self):
        self.assertTrue(self._broken(lambda m: m["payload"]["files"][0].__setitem__("size", 999)))

    def test_patch_rules(self):
        m = copy.deepcopy(self.patch)
        m["compatibility"].pop("patch_base")
        self.assertTrue(validate(m))
        m = copy.deepcopy(self.initial)
        m["compatibility"]["patch_base"] = "1.0.0"
        self.assertTrue(validate(m))

    def test_safe_relpath(self):
        for bad in ("../x", "a/../b", "/etc/passwd", "C:/x", "a\\b", "a//b", "./a", "", "a/\x01"):
            self.assertIsNone(safe_relpath(bad), bad)
        self.assertEqual(safe_relpath("a/b.txt"), "a/b.txt")

    def test_unsafe_path_in_manifest(self):
        def evil(m):
            m["payload"]["files"][0]["path"] = "../evil.txt"
            m["payload"]["digest"] = payload_digest(m["payload"]["files"], [])
        self.assertTrue(any("unsafe" in e for e in self._broken(evil)))


if __name__ == "__main__":
    unittest.main()
