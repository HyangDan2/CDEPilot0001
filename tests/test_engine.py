"""T12-T19 at engine level: install, patch, import, compatibility rejections, rollback."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from client.engine import Engine
from tests.helpers import build_all, build_sample, rewrite


class EngineCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pk_dir = tempfile.mkdtemp()
        cls.pk = build_all(cls.pk_dir)

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.engine = Engine(os.path.join(self.dir, "data"), os.path.join(self.dir, "installed"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def upload(self, path):
        tmp = os.path.join(self.dir, "in.part")
        shutil.copy(path, tmp)
        return self.engine.receive(tmp, os.path.basename(path), None)

    def deploy(self, path, action="auto"):
        meta = self.upload(path)
        if not meta["validation"]["ok"]:
            return {"status": "rejected", "error": {"code": meta["validation"]["code"]}}
        return self.engine.deploy(meta["upload_id"], action, "test")

    def svc_file(self, *rel):
        return os.path.join(self.dir, "installed", "services", "demo-portal", *rel)


class InstallTests(EngineCase):
    def test_initial_install(self):  # T12
        rec = self.deploy(self.pk["initial-1.0.0"]["path"])
        self.assertEqual(rec["status"], "succeeded", rec)
        self.assertEqual(rec["action"], "install")
        with open(self.svc_file("index.html")) as fh:
            self.assertIn("Version 1.0.0", fh.read())
        self.assertEqual(self.engine.registry()["services"]["demo-portal"]["version"], "1.0.0")

    def test_patch_update(self):  # T13
        self.deploy(self.pk["initial-1.0.0"]["path"])
        os.makedirs(self.svc_file("data"))
        with open(self.svc_file("data", "user.json"), "w") as fh:
            fh.write("{}")
        rec = self.deploy(self.pk["patch-1.1.0"]["path"])
        self.assertEqual(rec["status"], "succeeded", rec)
        self.assertEqual(rec["action"], "update")
        self.assertTrue(os.path.exists(self.svc_file("news.html")))
        self.assertFalse(os.path.exists(self.svc_file("legacy.txt")))
        self.assertTrue(os.path.exists(self.svc_file("data", "user.json")))
        reg = self.engine.registry()["services"]["demo-portal"]
        self.assertEqual(reg["version"], "1.1.0")
        self.assertEqual(reg["modules"]["content-engine"], "1.1.0")

    def test_full_replacement_preserves(self):
        self.deploy(self.pk["initial-1.0.0"]["path"])
        os.makedirs(self.svc_file("data"))
        with open(self.svc_file("data", "keep.txt"), "w") as fh:
            fh.write("x")
        rec = self.deploy(self.pk["initial-1.1.0"]["path"])
        self.assertEqual(rec["status"], "succeeded", rec)
        self.assertTrue(os.path.exists(self.svc_file("data", "keep.txt")))

    def test_module_and_material_import(self):  # T14
        self.deploy(self.pk["initial-1.0.0"]["path"])
        rec = self.deploy(self.pk["module"]["path"])
        self.assertEqual(rec["status"], "succeeded", rec)
        self.assertTrue(os.path.exists(self.svc_file("modules", "theme-dark", "theme.css")))
        rec = self.deploy(self.pk["material"]["path"])
        self.assertEqual(rec["status"], "succeeded", rec)
        self.assertIn("lesson-hcp-intro", self.engine.registry()["materials"])

    def test_module_kept_across_patch(self):
        self.deploy(self.pk["initial-1.0.0"]["path"])
        self.deploy(self.pk["module"]["path"])
        self.assertEqual(self.deploy(self.pk["patch-1.1.0"]["path"])["status"], "succeeded")
        self.assertTrue(os.path.exists(self.svc_file("modules", "theme-dark", "theme.css")))

    def test_protocol_1_0_package_accepted(self):  # T15
        self.deploy(self.pk["initial-1.0.0"]["path"])
        out = tempfile.mkdtemp()
        old = build_sample("module", out, hcp_version="1.0")
        rec = self.deploy(old["path"])
        self.assertEqual(rec["status"], "succeeded", rec)


class RejectTests(EngineCase):
    def assertRejected(self, path, code):
        before = self.engine.snapshot()
        rec = self.deploy(path)
        self.assertEqual(rec["status"], "rejected", rec)
        self.assertEqual(rec["error"]["code"], code)
        self.assertEqual(self.engine.snapshot(), before, "a rejected package changed state")  # T19

    def setUp(self):
        super().setUp()
        self.deploy(self.pk["initial-1.0.0"]["path"])

    def test_higher_protocol(self):  # T16
        p = os.path.join(self.dir, "p12.hcp")
        rewrite(self.pk["material"]["path"], p, mutate_manifest=lambda m: m.__setitem__("hcp_version", "1.2"))
        self.assertRejected(p, "E_PROTOCOL_UNSUPPORTED")
        rewrite(self.pk["material"]["path"], p, mutate_manifest=lambda m: m.__setitem__("hcp_version", "2.0"))
        self.assertRejected(p, "E_PROTOCOL_UNSUPPORTED")

    def test_same_version_reinstall(self):  # T17
        self.assertRejected(self.pk["initial-1.0.0"]["path"], "E_PACKAGE_VERSION_INCOMPATIBLE")

    def test_patch_wrong_base(self):  # T17
        self.assertEqual(self.deploy(self.pk["patch-1.1.0"]["path"])["status"], "succeeded")
        self.assertRejected(self.pk["patch-1.1.0"]["path"], "E_PATCH_BASE_INVALID")

    def test_initial_out_of_supported_range(self):  # T17
        out = tempfile.mkdtemp()
        p = build_sample("initial-1.1.0", out, supported_range=">=0.0.0 <1.0.0")["path"]
        self.assertRejected(p, "E_PACKAGE_VERSION_INCOMPATIBLE")

    def test_module_requirement_unmet(self):  # T17
        out = tempfile.mkdtemp()
        p = build_sample("material", out, requires=[{"kind": "module", "service": "demo-portal", "id": "content-engine",
                                                      "range": ">=2.0.0 <3.0.0"}])["path"]
        self.assertRejected(p, "E_MODULE_VERSION_INCOMPATIBLE")

    def test_service_requirement_unmet(self):  # T17
        out = tempfile.mkdtemp()
        p = build_sample("module", out, requires=[{"kind": "service", "id": "demo-portal", "range": ">=2.0.0"}])["path"]
        self.assertRejected(p, "E_PACKAGE_VERSION_INCOMPATIBLE")

    def test_module_downgrade(self):  # T17
        out = tempfile.mkdtemp()
        p = build_sample("initial-1.1.0", out, modules=[{"id": "ui-shell", "version": "0.9.0"},
                                                        {"id": "content-engine", "version": "1.0.0"}])["path"]
        self.assertRejected(p, "E_MODULE_VERSION_INCOMPATIBLE")

    def test_action_mismatch(self):
        meta = self.upload(self.pk["module"]["path"])
        before = self.engine.snapshot()
        rec = self.engine.deploy(meta["upload_id"], "install", "t")
        self.assertEqual(rec["error"]["code"], "E_ACTION_MISMATCH")
        self.assertEqual(self.engine.snapshot(), before)

    def test_corrupt(self):  # T18
        p = os.path.join(self.dir, "bad.hcp")
        rewrite(self.pk["patch-1.1.0"]["path"], p, mutate_entries=lambda e: e.__setitem__("payload/news.html", b"x"))
        self.assertRejected(p, "E_CHECKSUM_MISMATCH")

    def test_rollback_on_failure(self):  # T19
        before = self.engine.snapshot()
        meta = self.upload(self.pk["patch-1.1.0"]["path"])
        real = self.engine._write_registry
        calls = {"n": 0}

        def flaky(reg):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("disk full (simulated)")
            return real(reg)

        with mock.patch.object(self.engine, "_write_registry", side_effect=flaky):
            rec = self.engine.deploy(meta["upload_id"], "auto", "t")
        self.assertEqual(rec["status"], "failed")
        self.assertTrue(rec.get("recovered"))
        self.assertEqual(rec["error"]["code"], "E_INSTALL_FAILED")
        self.assertEqual(self.engine.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
