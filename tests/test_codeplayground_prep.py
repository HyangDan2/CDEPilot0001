"""T24 dry run: the CodePlayground preparation tool on a synthetic Vite build.

The real PKPilot0013 build (npm ci + vite build) runs on the HQ build PC. Here we
check the parts this repository owns: Pyodide vendoring, the CDN rewrite, the
external-reference scan, the Initial/Patch/Material packaging and the install of
those packages by the Client engine. The lesson Material is built from a real
PKPilot0013 checkout when HCP_PKPILOT0013 points at one (read only).
"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from client.engine import Engine
from tests.helpers import ROOT

spec = importlib.util.spec_from_file_location("prep", os.path.join(ROOT, "uat", "codeplayground", "prepare_codeplayground.py"))
prep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prep)

CDN = "https://cdn.jsdelivr.net/pyodide/v0.28.3/full/"
INDEX = """<!doctype html><html><head>
<link rel="canonical" href="https://hyangdan2.github.io/PKPilot0013/">
<meta property="og:image" content="https://hyangdan2.github.io/PKPilot0013/og-image.png">
<link rel="manifest" href="./manifest.json"><link rel="icon" href="./favicon.svg">
<script type="module" crossorigin src="./assets/index-abc.js"></script>
</head><body><div id="root"></div><a href="https://github.com/HyangDan2">GitHub</a></body></html>"""
# The three ways a minifier may leave the pinned URL in the worker chunk.
WORKER = ('(function(){const e="' + CDN + '";importScripts(`${e}pyodide.js`);'
          "self.idx=e;self.b='" + CDN + "pyodide.asm.js';"
          "self.c=`" + CDN + "python_stdlib.zip`;})();")


def fake_dist(root):
    os.makedirs(os.path.join(root, "assets"))
    files = {"index.html": INDEX, "manifest.json": '{"start_url":"./"}', "favicon.svg": "<svg/>",
             "assets/index-abc.js": 'new Worker(new URL("pyodide.worker-xyz.js",import.meta.url));',
             "assets/pyodide.worker-xyz.js": WORKER}
    for rel, text in files.items():
        with open(os.path.join(root, rel), "w") as fh:
            fh.write(text)


def fake_pyodide_tgz(path, version="0.28.3"):
    with tarfile.open(path, "w:gz") as tf:
        def add(name, data):
            info = tarfile.TarInfo("package/" + name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        add("package.json", json.dumps({"name": "pyodide", "version": version}).encode())
        for name in prep.PYODIDE_CORE:
            add(name, f"/* {name} */".encode())


class PrepTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.dist = os.path.join(self.dir, "vite-dist")
        fake_dist(self.dist)
        self.tgz = os.path.join(self.dir, "pyodide-0.28.3.tgz")
        fake_pyodide_tgz(self.tgz)
        self.work = os.path.join(self.dir, "work")
        self.checkout = os.path.join(self.dir, "checkout")
        os.makedirs(os.path.join(self.checkout, "src", "lessons"))
        with open(os.path.join(self.checkout, "package.json"), "w") as fh:
            json.dump({"version": "2.2.0"}, fh)
        with open(os.path.join(self.checkout, "src", "lessons", "hello.md"), "w") as fh:
            fh.write("# hello\n")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_all(self):
        prep.main(["all", "--checkout", self.checkout, "--work", self.work, "--version", "2.2.0",
                   "--dist", self.dist, "--pyodide-tarball", self.tgz])
        return os.path.join(self.work, "service-2.2.0")

    def test_scan_flags_cdn_before_rewrite(self):
        report = prep.scan(self.dist)
        kinds = {b["kind"] for b in report["blocking"]}
        self.assertIn("jsDelivr / unpkg / cdnjs host", kinds)
        # navigation links and metadata are reported, not blocking
        self.assertIn("https://github.com/HyangDan2", report["other_urls"])
        self.assertFalse(any("index.html" == b["file"] for b in report["blocking"]))

    def test_all_vendors_rewrites_and_packages(self):
        service = self.run_all()
        for name in prep.PYODIDE_CORE:
            self.assertTrue(os.path.isfile(os.path.join(service, "pyodide", name)), name)
        worker = open(os.path.join(service, "assets", "pyodide.worker-xyz.js")).read()
        self.assertNotIn("jsdelivr", worker)
        self.assertEqual(worker.count('new URL("../pyodide/",self.location.href).href'), 3)
        self.assertEqual(prep.scan(service)["blocking"], [])
        self.assertTrue(os.path.isfile(os.path.join(self.dist, "assets", "pyodide.worker-xyz.js")))
        self.assertIn("jsdelivr", open(os.path.join(self.dist, "assets", "pyodide.worker-xyz.js")).read())  # input untouched
        pkg = os.path.join(self.work, "packages", "codeplayground-2.2.0-initial.hcp")
        self.assertTrue(os.path.isfile(pkg))

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_rewritten_worker_resolves_local_urls(self):
        service = self.run_all()
        js = os.path.join(service, "assets", "pyodide.worker-xyz.js")
        probe = ("const seen=[];globalThis.self={location:{href:'http://af.local:8080/apps/codeplayground/assets/pyodide.worker-xyz.js'}};"
                 "globalThis.importScripts=u=>seen.push(u);"
                 "eval(require('fs').readFileSync(process.argv[1],'utf8'));"
                 "console.log(JSON.stringify([seen[0],self.idx,self.b,self.c]));")
        out = subprocess.run(["node", "-e", probe, js], capture_output=True, text=True, check=True).stdout
        base = "http://af.local:8080/apps/codeplayground/pyodide/"
        self.assertEqual(json.loads(out), [base + "pyodide.js", base, base + "pyodide.asm.js", base + "python_stdlib.zip"])

    def test_refuses_wrong_pyodide_tarball(self):
        bad = os.path.join(self.dir, "bad.tgz")
        fake_pyodide_tgz(bad, "0.27.0")
        with self.assertRaises(SystemExit):
            prep.main(["all", "--checkout", self.checkout, "--work", self.work, "--version", "2.2.0",
                       "--dist", self.dist, "--pyodide-tarball", bad])

    def test_refuses_remaining_external_resource(self):
        with open(os.path.join(self.dist, "index.html"), "a") as fh:
            fh.write('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=X">')
        with self.assertRaises(SystemExit):
            self.run_all()
        self.assertFalse(os.path.exists(os.path.join(self.work, "packages", "codeplayground-2.2.0-initial.hcp")))

    def test_engine_installs_initial_patch_and_lessons(self):
        self.run_all()
        prep.main(["patch", "--work", self.work, "--base-version", "2.2.0", "--version", "2.2.1", "--app-version", "2.2.0"])
        lessons_src = os.environ.get("HCP_PKPILOT0013") or self.checkout
        prep.main(["lessons", "--checkout", lessons_src, "--work", self.work, "--version", "1.0.0"])
        pk = os.path.join(self.work, "packages")
        eng = Engine(os.path.join(self.dir, "data"), os.path.join(self.dir, "installed"))

        def deploy(name):
            tmp = os.path.join(self.dir, "in.part")
            shutil.copy(os.path.join(pk, name), tmp)
            meta = eng.receive(tmp, name, None)
            self.assertTrue(meta["validation"]["ok"], meta)
            return eng.deploy(meta["upload_id"], "auto", "test")

        # lessons before the service: rejected, nothing changes
        rec = deploy("codeplayground-lessons-1.0.0-material.hcp")
        self.assertEqual(rec["status"], "rejected")
        self.assertEqual(deploy("codeplayground-2.2.0-initial.hcp")["status"], "succeeded")
        rec = deploy("codeplayground-2.2.1-patch.hcp")
        self.assertEqual(rec["status"], "succeeded", rec)
        svc = os.path.join(self.dir, "installed", "services", "codeplayground")
        self.assertTrue(os.path.isfile(os.path.join(svc, "hcp-uat-build.json")))
        self.assertTrue(os.path.isfile(os.path.join(svc, "pyodide", "pyodide.asm.wasm")))
        self.assertEqual(deploy("codeplayground-lessons-1.0.0-material.hcp")["status"], "succeeded")
        reg = eng.registry()
        self.assertEqual(reg["services"]["codeplayground"]["version"], "2.2.1")
        mats = os.path.join(self.dir, "installed", "materials", "codeplayground-lessons")
        self.assertTrue(os.path.isfile(os.path.join(mats, "index.json")))


if __name__ == "__main__":
    unittest.main()
