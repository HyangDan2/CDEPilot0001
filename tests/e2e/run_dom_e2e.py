"""Start real HCP servers and run the jsdom UI test (tests/e2e/dom_e2e.cjs) against them.

Needs Node.js and jsdom: pass --node-modules DIR (a folder containing node_modules/jsdom).
Evidence (DOM snapshots, page fetch log, results) goes to --evidence.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from tests.e2e.run_e2e import ROOT, SAMPLES, Run, cli, free_port  # noqa: E402


def start_stack(run: Run, work: str) -> dict:
    """Build the sample packages, publish them on a static Provider and start real Relay and Client servers.

    Returns the URLs, tokens and folders the UI tests need. Shared by the jsdom test and the
    real-browser screen capture (tests/e2e/capture_screens.py).
    """
    hq, pages = os.path.join(work, "hq"), os.path.join(work, "pages")
    site = os.path.join(pages, "CDEPilot0001")
    local_pc, rdp = os.path.join(work, "local-pc"), os.path.join(work, "rdp-drive", "HCP", "Releases")
    cloud, af = os.path.join(work, "cloud-pc"), os.path.join(work, "af-server")
    for d in (hq, local_pc, rdp, cloud, af):
        os.makedirs(d, exist_ok=True)
    for spec in ("demo-portal/initial-1.0.0.json", "demo-portal/patch-1.1.0.json", "demo-portal/initial-1.1.0.json",
                 "demo-theme-dark/hcp-package.json", "demo-lesson-intro/hcp-package.json"):
        r = cli("hcp", "build", "--spec", os.path.join(SAMPLES, spec), "--out", hq, "--created-at", "2026-01-01T00:00:00Z")
        assert r.returncode == 0, r.stderr
    r = cli("hcp", "provider-build", "--packages", hq, "--out", site, "--projects", os.path.join(SAMPLES, "projects.json"),
            "--provider-name", "HD HQ", "--clean")
    assert r.returncode == 0, r.stderr
    pport, cport, rport = free_port(), free_port(), free_port()
    run.start("provider", ["-m", "http.server", str(pport), "--bind", "127.0.0.1", "--directory", pages],
              f"http://127.0.0.1:{pport}/CDEPilot0001/index.html", cwd=work)
    cli("client", "init-config", "--out", os.path.join(af, "client.json"), "--host", "127.0.0.1", "--port", str(cport), "--data-dir", "data")
    cli("relay", "init-config", "--out", os.path.join(cloud, "relay.json"), "--host", "127.0.0.1", "--port", str(rport), "--data-dir", "data")
    shutil.copy(os.path.join(af, "client.token"), os.path.join(cloud, "af-server.token"))
    with open(os.path.join(cloud, "relay.json"), encoding="utf-8") as fh:
        rcfg = json.load(fh)
    rcfg.update(targets=[{"name": "af-server", "url": f"http://127.0.0.1:{cport}", "token_file": "af-server.token"}],
                allowed_target_hosts=["127.0.0.1"],
                path_relay={"sources": [rdp], "allowed_roots": [os.path.dirname(os.path.dirname(rdp))]})
    with open(os.path.join(cloud, "relay.json"), "w", encoding="utf-8") as fh:
        json.dump(rcfg, fh, indent=2)
    run.start("client", ["-m", "client", "run", "--config", os.path.join(af, "client.json")], f"http://127.0.0.1:{cport}/hcp/v1/health", cwd=af)
    run.start("relay", ["-m", "relay", "run", "--config", os.path.join(cloud, "relay.json")], f"http://127.0.0.1:{rport}/api/relay/health", cwd=cloud)
    # The packages also sit in the folder that stands in for \\tsclient\D\HCP\Releases (Path Relay source).
    for f in os.listdir(os.path.join(site, "artifacts")):
        shutil.copy(os.path.join(site, "artifacts", f), rdp)

    def read(p):
        with open(p, encoding="utf-8") as fh:
            return fh.read().strip()
    return {"provider_url": f"http://127.0.0.1:{pport}/CDEPilot0001/", "relay_url": f"http://127.0.0.1:{rport}",
            "client_url": f"http://127.0.0.1:{cport}", "relay_token": read(os.path.join(cloud, "relay.token")),
            "client_token": read(os.path.join(af, "client.token")), "local_pc": local_pc, "rdp_path": rdp}


def main() -> int:
    ap = argparse.ArgumentParser()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ap.add_argument("--node-modules", required=True, help="folder that contains node_modules/jsdom")
    ap.add_argument("--evidence", default=os.path.join(ROOT, "qa", "runs", f"dom-{stamp}"))
    a = ap.parse_args()
    work = tempfile.mkdtemp(prefix="hcp-dom-")
    run = Run(a.evidence)
    try:
        cfg = start_stack(run, work)
        cfg["evidence"] = os.path.abspath(a.evidence)
        cfg_path = os.path.join(work, "dom-config.json")
        json.dump(cfg, open(cfg_path, "w"))

        env = dict(os.environ, NODE_PATH=os.path.join(os.path.abspath(a.node_modules), "node_modules"))
        p = subprocess.run(["node", os.path.join(HERE, "dom_e2e.cjs"), cfg_path], env=env, text=True, capture_output=True, timeout=600)
        sys.stdout.write(p.stdout)
        sys.stderr.write(p.stderr[-3000:])
        with open(os.path.join(a.evidence, "dom-run.log"), "w") as fh:
            fh.write(p.stdout + "\n--- stderr ---\n" + p.stderr)
        return p.returncode
    finally:
        for n in list(run.procs):
            run.stop(n)
        run.http_log.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
