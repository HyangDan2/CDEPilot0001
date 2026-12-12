"""T23: the three dist bundles install and run independently.

Each bundle is extracted into its own folder and run from there, with no
PYTHONPATH pointing at the repository, so only the bundle's own files are used.
The Provider bundle's CLI builds a package, its prebuilt site/ is served over
HTTP, the Relay bundle delivers the downloaded package to the Client bundle.

Usage: python tests/e2e/run_dist_check.py [--dist dist] [--evidence DIR]
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from tests.e2e.run_e2e import ROOT, Run, free_port  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ap.add_argument("--dist", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--evidence", default=os.path.join(ROOT, "qa", "runs", f"dist-{stamp}"))
    a = ap.parse_args()
    run = Run(a.evidence)
    work = tempfile.mkdtemp(prefix="hcp-dist-")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    def py(cwd, *args):
        return subprocess.run([sys.executable, *args], cwd=cwd, env=env, capture_output=True, text=True)

    try:
        with run.check("T23", "독립 배포 산출물"):
            sums = {l.split()[1]: l.split()[0] for l in open(os.path.join(a.dist, "SHA256SUMS")).read().splitlines()}
            roots = {}
            for kind in ("provider", "relay", "client"):
                z = glob.glob(os.path.join(a.dist, f"hcp-{kind}-*.zip"))[0]
                got = hashlib.sha256(open(z, "rb").read()).hexdigest()
                run.ok(sums.get(os.path.basename(z)) == got, f"{os.path.basename(z)} matches SHA256SUMS")
                dest = os.path.join(work, kind)
                with zipfile.ZipFile(z) as zf:
                    names = zf.namelist()
                    zf.extractall(dest)
                roots[kind] = os.path.join(dest, names[0].split("/")[0])
                tops = sorted({n.split("/")[1] for n in names if n.count("/") > 1})
                run.ok(all(t not in tops for t in {"provider": ["relay", "client"], "relay": ["client", "provider"],
                                                    "client": ["relay", "provider"]}[kind]),
                       f"{kind} bundle carries only its own component: {tops}")
            pr, rr, cr = roots["provider"], roots["relay"], roots["client"]
            r = py(pr, "-m", "hcp", "build", "--spec", "samples/demo-portal/initial-1.0.0.json", "--out", os.path.join(work, "pk"))
            run.ok(r.returncode == 0, "provider bundle CLI builds a package (no repository on the path)")
            r = py(pr, "-m", "hcp", "provider-build", "--packages", os.path.join(work, "pk"), "--out", os.path.join(work, "site"),
                   "--projects", "samples/projects.json", "--clean")
            run.ok(r.returncode == 0 and os.path.exists(os.path.join(work, "site", "index.html")), "provider bundle builds a static site")
            lesson_src = os.path.join(work, "cp-checkout", "src", "lessons")
            os.makedirs(lesson_src)
            with open(os.path.join(lesson_src, "intro.md"), "w") as fh:
                fh.write("# intro\n")
            r = py(pr, os.path.join("uat", "codeplayground", "prepare_codeplayground.py"), "lessons", "--checkout",
                   os.path.join(work, "cp-checkout"), "--work", os.path.join(work, "cp-work"), "--version", "1.0.0")
            run.ok(r.returncode == 0 and os.path.exists(os.path.join(work, "cp-work", "packages", "codeplayground-lessons-1.0.0-material.hcp")),
                   "provider bundle carries the CodePlayground UAT tool and it runs from the bundle")
            pport, cport, rport = free_port(), free_port(), free_port()
            run.start("provider", ["-m", "http.server", str(pport), "--bind", "127.0.0.1", "--directory", os.path.join(pr, "site")],
                      f"http://127.0.0.1:{pport}/index.html", cwd=work)
            st, reg = run.http("GET", f"http://127.0.0.1:{pport}/hcp/v1/registry.json")
            art = [p for pj in reg["projects"] for rl in pj["releases"] for p in rl["packages"] if p["type"] == "initial"][0]
            st, blob = run.http("GET", f"http://127.0.0.1:{pport}/{art['artifact']}", raw=True)
            run.ok(st == 200 and hashlib.sha256(blob).hexdigest() == art["sha256"], "prebuilt site/ serves a verifiable download")

            r = py(cr, "-m", "client", "init-config", "--out", "client.json", "--host", "127.0.0.1", "--port", str(cport), "--data-dir", "data")
            run.ok(r.returncode == 0, "client bundle: init-config")
            r = py(rr, "-m", "relay", "init-config", "--out", "relay.json", "--host", "127.0.0.1", "--port", str(rport), "--data-dir", "data")
            run.ok(r.returncode == 0, "relay bundle: init-config")
            shutil.copy(os.path.join(cr, "client.token"), os.path.join(rr, "af.token"))
            cfg = json.load(open(os.path.join(rr, "relay.json")))
            cfg.update(targets=[{"name": "af", "url": f"http://127.0.0.1:{cport}", "token_file": "af.token"}])
            json.dump(cfg, open(os.path.join(rr, "relay.json"), "w"))
            # Start both without the repository on sys.path (Run.start adds PYTHONPATH=ROOT, so start them here).
            procs = []
            for cwd, mod, conf in ((cr, "client", "client.json"), (rr, "relay", "relay.json")):
                log = open(os.path.join(a.evidence, f"{mod}-bundle.server.log"), "w")
                procs.append(subprocess.Popen([sys.executable, "-m", mod, "run", "--config", conf], cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT))
            import time
            for _ in range(100):
                s1, _ = run.http("GET", f"http://127.0.0.1:{cport}/hcp/v1/health")
                s2, _ = run.http("GET", f"http://127.0.0.1:{rport}/api/relay/health")
                if s1 == 200 and s2 == 200:
                    break
                time.sleep(0.1)
            run.ok(s1 == 200 and s2 == 200, "client and relay bundles start from their own folders")
            rtok = open(os.path.join(rr, "relay.token")).read().strip()
            for u in (f"http://127.0.0.1:{rport}/", f"http://127.0.0.1:{rport}/assets/base.css", f"http://127.0.0.1:{cport}/assets/client.js"):
                st, _ = run.http("GET", u, raw=True)
                run.ok(st == 200, f"UI asset served by bundle: {u.split(':', 2)[2]}")
            st, up = run.http("POST", f"http://127.0.0.1:{rport}/api/relay/manual/upload", blob,
                              {"X-HCP-File-Name": os.path.basename(art["artifact"]), "X-HCP-Package-SHA256": art["sha256"]}, token=rtok)
            st, j = run.http("POST", f"http://127.0.0.1:{rport}/api/relay/jobs",
                             {"staged_id": up["staged"]["staged_id"], "target": "af", "mode": "deliver", "wait": True}, token=rtok)
            run.ok(j["job"]["status"] == "succeeded", f"relay bundle delivers to client bundle: {j['job']['status']}")
            st, page = run.http("GET", f"http://127.0.0.1:{cport}/apps/demo-portal/", raw=True)
            run.ok(st == 200 and f"Version {art['version']}".encode() in page, f"client bundle serves the installed service (Version {art['version']})")
            for p in procs:
                p.terminate()
                p.wait(10)
    finally:
        for n in list(run.procs):
            run.stop(n)
        with open(os.path.join(a.evidence, "results.json"), "w") as fh:
            json.dump({"results": run.results}, fh, indent=2, ensure_ascii=False)
        run.http_log.close()
        shutil.rmtree(work, ignore_errors=True)
    print("\n".join(f"{k}: {v['result']}" for k, v in run.results.items()))
    return 0 if all(v["result"] == "PASS" for v in run.results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
