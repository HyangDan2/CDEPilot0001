"""Integrated end-to-end verification over real HTTP servers (Engineering Gate).

Starts real processes on free localhost ports:
  * HCP Provider  — the static build served by ``python -m http.server`` under a
    sub-path (as on GitHub Pages: /<repo>/)
  * HCP Relay     — ``python -m relay run``
  * HCP Client    — ``python -m client run``
and drives the whole chain through HTTP only. Every HTTP exchange is written
to the evidence directory. Nothing here is mocked.

Usage: python tests/e2e/run_e2e.py [--evidence DIR] [--keep]
Exit code 0 only if every executed check passed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from tests.helpers import SAMPLES, rewrite  # noqa: E402

EXTERNAL = re.compile(r"""(?:src|href)\s*=\s*["']\s*(?:https?:)?//|url\(\s*["']?\s*(?:https?:)?//|(?:fetch|import|importScripts)\s*\(\s*["'](?:https?:)?//|@import\s+["']?(?:https?:)?//""", re.I)
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never use a proxy for local servers


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Run:
    def __init__(self, evidence: str):
        self.ev = evidence
        os.makedirs(evidence, exist_ok=True)
        self.http_log = open(os.path.join(evidence, "http-transcript.jsonl"), "w", encoding="utf-8")
        self.results: dict[str, dict] = {}
        self.procs: dict[str, subprocess.Popen] = {}
        self.current = "setup"

    # ---------------------------------------------------------------- http
    def http(self, method: str, url: str, body: bytes | dict | None = None, headers: dict | None = None,
             token: str | None = None, raw: bool = False):
        h = dict(headers or {})
        data = None
        if isinstance(body, dict):
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        elif body is not None:
            data = body
            h["Content-Type"] = "application/octet-stream"
        if token:
            h["Authorization"] = "Bearer " + token
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        t0 = time.time()
        try:
            with OPENER.open(req, timeout=120) as r:
                status, payload, ctype = r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            status, payload, ctype = e.code, e.read(), e.headers.get("Content-Type", "")
        except (urllib.error.URLError, ConnectionError, socket.timeout) as e:
            status, payload, ctype = 0, str(e).encode(), "error"
        entry = {"check": self.current, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"),
                 "method": method, "url": url, "request_bytes": len(data or b""),
                 "request_headers": {k: ("Bearer ***" if k == "Authorization" else v) for k, v in h.items()},
                 "status": status, "ms": round((time.time() - t0) * 1000), "response_bytes": len(payload)}
        if "json" in ctype:
            try:
                entry["response"] = json.loads(payload)
            except ValueError:
                entry["response_text"] = payload[:500].decode("utf-8", "replace")
        elif ctype == "error":
            entry["error"] = payload.decode()
        elif "text" in ctype:
            entry["response_text"] = payload[:300].decode("utf-8", "replace")
        self.http_log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.http_log.flush()
        if raw:
            return status, payload
        try:
            return status, json.loads(payload) if payload else {}
        except ValueError:
            return status, {"_text": payload.decode("utf-8", "replace")}

    # ---------------------------------------------------------------- checks
    def check(self, tid: str, title: str):
        run = self

        class Ctx:
            def __enter__(self_):
                run.current = tid
                run.results.setdefault(tid, {"title": title, "assertions": [], "result": "PASS"})
                return self_

            def __exit__(self_, et, ev, tb):
                if et is not None:
                    run.fail(tid, f"exception: {et.__name__}: {ev}")
                run.current = "between"
                return True  # keep going; the failure is recorded
        return Ctx()

    def ok(self, cond: bool, what: str, tid: str | None = None):
        tid = tid or self.current
        self.results[tid]["assertions"].append({"ok": bool(cond), "what": what})
        if not cond:
            self.results[tid]["result"] = "FAIL"
        print(("  ok   " if cond else "  FAIL ") + f"[{tid}] {what}")
        return cond

    def fail(self, tid: str, what: str):
        self.results.setdefault(tid, {"title": tid, "assertions": [], "result": "FAIL"})
        self.ok(False, what, tid)

    # ---------------------------------------------------------------- processes
    def start(self, name: str, args: list[str], health_url: str, cwd: str):
        log = open(os.path.join(self.ev, f"{name}.server.log"), "w")
        env = dict(os.environ, PYTHONPATH=ROOT, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.Popen([sys.executable] + args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, env=env)
        self.procs[name] = p
        for _ in range(100):
            try:
                with OPENER.open(health_url, timeout=1) as r:
                    if r.status == 200:
                        return p
            except Exception:  # noqa: BLE001
                time.sleep(0.1)
        raise RuntimeError(f"{name} did not start")

    def stop(self, name: str):
        p = self.procs.pop(name, None)
        if p:
            p.terminate()
            p.wait(10)


def sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def cli(*args, cwd=ROOT) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", *args], cwd=cwd, env=env, capture_output=True, text=True, check=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ap.add_argument("--evidence", default=os.path.join(ROOT, "qa", "runs", f"e2e-{stamp}"))
    ap.add_argument("--keep", action="store_true", help="keep the work directory")
    a = ap.parse_args()
    work = tempfile.mkdtemp(prefix="hcp-e2e-")
    run = Run(a.evidence)
    print(f"work dir: {work}\nevidence: {a.evidence}")
    try:
        scenario(run, work)
    except Exception as exc:  # noqa: BLE001 - record and still write the evidence
        run.fail("E2E", f"scenario aborted: {type(exc).__name__}: {exc}")
    finally:
        for n in list(run.procs):
            run.stop(n)
        summary = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                   "python": sys.version.split()[0], "platform": sys.platform, "results": run.results}
        with open(os.path.join(a.evidence, "results.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2, ensure_ascii=False)
        run.http_log.close()
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    failed = [k for k, v in run.results.items() if v["result"] != "PASS"]
    print("\n" + "\n".join(f"{k}: {v['result']} — {v['title']}" for k, v in sorted(run.results.items())))
    return 1 if failed else 0


def scenario(run: Run, work: str) -> None:
    hq = os.path.join(work, "hq")                 # HD HQ build machine
    pages = os.path.join(work, "pages")           # static host root; site lives under /CDEPilot0001/
    site = os.path.join(pages, "CDEPilot0001")
    local_pc = os.path.join(work, "local-pc")     # Enterprise Local PC download folder
    rdp = os.path.join(work, "rdp-drive", "HCP", "Releases")  # stand-in for \\tsclient\D\HCP\Releases (generic path)
    cloud = os.path.join(work, "cloud-pc")        # Relay host
    af = os.path.join(work, "af-server")          # Client host
    for d in (hq, local_pc, rdp, cloud, af):
        os.makedirs(d, exist_ok=True)

    # ------------------------------------------------------------ T01-T03: build packages with the CLI
    specs = [("demo-portal/initial-1.0.0.json", []), ("demo-portal/patch-1.1.0.json", []),
             ("demo-portal/initial-1.1.0.json", []), ("demo-theme-dark/hcp-package.json", []),
             ("demo-lesson-intro/hcp-package.json", []),
             ("demo-lesson-intro/hcp-package.json", ["--hcp-version", "1.0", "--version", "1.0.1"])]
    with run.check("T02", "Initial/Patch 패키지 생성·검증 (CLI)"), run.check("T03", "Module/Material 패키지 생성·검증 (CLI)"):
        for spec, extra in specs:
            r = cli("hcp", "build", "--spec", os.path.join(SAMPLES, spec), "--out", hq,
                    "--created-at", "2026-01-01T00:00:00Z", *extra)
            tid = "T03" if ("theme" in spec or "lesson" in spec) else "T02"
            run.ok(r.returncode == 0, f"hcp build {spec} {' '.join(extra)} -> exit {r.returncode} {r.stderr.strip()[-200:]}", tid)
        for f in sorted(os.listdir(hq)):
            if f.endswith(".hcp"):
                r = cli("hcp", "verify", os.path.join(hq, f))
                tid = "T03" if ("theme" in f or "lesson" in f) else "T02"
                run.ok(r.returncode == 0 and '"ok": true' in r.stdout, f"hcp verify {f} (sidecar checked)", tid)
    # The 1.0.1 lesson is a protocol-1.0 package used for T15; keep it out of the Provider catalogue.
    proto10 = os.path.join(work, "proto10")
    os.makedirs(proto10)
    for f in os.listdir(hq):
        if f.startswith("lesson-hcp-intro-1.0.1"):
            shutil.move(os.path.join(hq, f), os.path.join(proto10, f))

    # ------------------------------------------------------------ T04: Provider static build
    with run.check("T04", "Provider 정적 빌드"):
        r = cli("hcp", "provider-build", "--packages", hq, "--out", site, "--projects",
                os.path.join(SAMPLES, "projects.json"), "--provider-name", "HD HQ", "--clean")
        run.ok(r.returncode == 0, f"provider-build exit {r.returncode} {r.stderr.strip()[-200:]}")
        for rel in ("index.html", "assets/provider.js", "assets/base.css", "hcp/v1/protocol.json", "hcp/v1/registry.json",
                    "hcp/v1/catalogue.json", "hcp/v1/modules.json", "hcp/v1/materials.json", ".nojekyll"):
            run.ok(os.path.exists(os.path.join(site, *rel.split("/"))), f"{rel} exists")
        text = ""
        for dp, _, fns in os.walk(site):
            for fn in fns:
                if fn.endswith((".html", ".js", ".css", ".json")):
                    with open(os.path.join(dp, fn), encoding="utf-8") as fh:
                        text += fh.read()
        run.ok(not EXTERNAL.search(text), "no external resource reference (src/href/url()/fetch/import to http) in the static site")

    pport = free_port()
    run.start("provider", ["-m", "http.server", str(pport), "--bind", "127.0.0.1", "--directory", pages],
              f"http://127.0.0.1:{pport}/CDEPilot0001/hcp/v1/protocol.json", cwd=work)
    base = f"http://127.0.0.1:{pport}/CDEPilot0001/"

    # ------------------------------------------------------------ T05: real HTTP download
    with run.check("T05", "Provider 실제 HTTP 다운로드"):
        st, proto = run.http("GET", base + "hcp/v1/protocol.json")
        run.ok(st == 200 and proto.get("protocol") == "HCP" and proto.get("version") == "1.1", "protocol.json: HCP 1.1")
        st, reg = run.http("GET", base + "hcp/v1/registry.json")
        pkgs = [pk for pr in reg.get("projects", []) for rel in pr.get("releases", []) for pk in rel.get("packages", [])]
        run.ok(st == 200 and len(pkgs) == 5, f"registry.json lists {len(pkgs)} packages")
        for p in pkgs:
            st, blob = run.http("GET", base + p["artifact"], raw=True)
            st2, side = run.http("GET", base + p["artifact"] + ".sha256", raw=True)
            name = os.path.basename(p["artifact"])
            with open(os.path.join(local_pc, name), "wb") as fh:
                fh.write(blob)
            with open(os.path.join(local_pc, name + ".sha256"), "wb") as fh:
                fh.write(side)
            got = hashlib.sha256(blob).hexdigest()
            run.ok(st == 200 and st2 == 200 and got == p["sha256"] == side.split()[0].decode(),
                   f"downloaded {name} ({len(blob)} B) sha256 matches registry and sidecar")
        st, det = run.http("GET", base + "hcp/v1/packages/demo-portal/1.1.0/patch.json")
        run.ok(st == 200 and det.get("compatibility", {}).get("patch_base") == "1.0.0" and det.get("payload", {}).get("delete") == ["legacy.txt"],
               "package detail JSON is the full manifest")
        st, _ = run.http("GET", base + "index.html", raw=True)
        run.ok(st == 200, "Provider UI index.html served")

    # ------------------------------------------------------------ T07 / T10: Relay and Client standalone
    cport, rport = free_port(), free_port()
    r1 = cli("client", "init-config", "--out", os.path.join(af, "client.json"), "--host", "127.0.0.1", "--port", str(cport),
             "--data-dir", "data", "--name", "AF Server (E2E)")
    r2 = cli("relay", "init-config", "--out", os.path.join(cloud, "relay.json"), "--host", "127.0.0.1", "--port", str(rport),
             "--data-dir", "data", "--name", "Cloud PC Relay (E2E)")
    rcfg = json.load(open(os.path.join(cloud, "relay.json")))
    # The Client token reaches the Relay host by an operator copying it (here: a file copy).
    shutil.copy(os.path.join(af, "client.token"), os.path.join(cloud, "af-server.token"))
    rcfg["targets"] = [{"name": "af-server", "url": f"http://127.0.0.1:{cport}", "token_file": "af-server.token"}]
    rcfg["allowed_target_hosts"] = ["127.0.0.1"]
    rcfg["path_relay"] = {"sources": [rdp], "allowed_roots": [os.path.dirname(os.path.dirname(rdp))]}
    json.dump(rcfg, open(os.path.join(cloud, "relay.json"), "w"), indent=2)
    ctok = open(os.path.join(af, "client.token")).read().strip()
    rtok = open(os.path.join(cloud, "relay.token")).read().strip()
    cbase, rbase = f"http://127.0.0.1:{cport}", f"http://127.0.0.1:{rport}"

    with run.check("T10", "Client FE/BE 단독 실행"):
        run.ok(r1.returncode == 0, "client init-config wrote config + random token")
        run.start("client", ["-m", "client", "run", "--config", os.path.join(af, "client.json")], cbase + "/hcp/v1/health", cwd=af)
        st, p = run.http("GET", cbase + "/hcp/v1/protocol")
        run.ok(st == 200 and p.get("role") == "client" and p.get("supported_versions") == ["1.0", "1.1"], "GET /hcp/v1/protocol")
        st, _ = run.http("GET", cbase + "/hcp/v1/installed")
        run.ok(st == 401, "GET /hcp/v1/installed without token -> 401")
        st, _ = run.http("GET", cbase + "/hcp/v1/installed", token="wrong")
        run.ok(st == 401, "wrong token -> 401")
        st, inst = run.http("GET", cbase + "/hcp/v1/installed", token=ctok)
        run.ok(st == 200 and inst.get("services") == [], "installed registry empty at start")
        for rel in ("/", "/assets/client.js", "/assets/base.css"):
            st, body = run.http("GET", cbase + rel, raw=True)
            run.ok(st == 200 and not EXTERNAL.search(body.decode()), f"Client UI {rel} served, no external resource reference")
        st, _ = run.http("GET", cbase + "/apps/../data/registry.json", raw=True)
        run.ok(st in (400, 403, 404), f"traversal via /apps/../ refused ({st})")

    with run.check("T07", "Relay FE/BE 단독 실행"):
        run.ok(r2.returncode == 0, "relay init-config wrote config + random token")
        run.start("relay", ["-m", "relay", "run", "--config", os.path.join(cloud, "relay.json")], rbase + "/api/relay/health", cwd=cloud)
        st, _ = run.http("GET", rbase + "/api/relay/info")
        run.ok(st == 401, "GET /api/relay/info without token -> 401")
        st, info = run.http("GET", rbase + "/api/relay/info", token=rtok)
        run.ok(st == 200 and info["targets"][0]["name"] == "af-server" and ctok not in json.dumps(info),
               "info lists the target without exposing its token")
        for rel in ("/", "/assets/relay.js", "/assets/base.css"):
            st, body = run.http("GET", rbase + rel, raw=True)
            run.ok(st == 200 and not EXTERNAL.search(body.decode()), f"Relay UI {rel} served, no external resource reference")
        st, _ = run.http("POST", rbase + "/api/relay/targets", {"name": "evil", "url": "http://203.0.113.9:80", "token": "x"}, token=rtok)
        run.ok(st in (400, 403), f"target on a host outside allowed_target_hosts refused ({st})")

    def client_state():
        st, inst = run.http("GET", cbase + "/hcp/v1/installed", token=ctok)
        files = {}
        for kind in ("services", "modules", "materials"):
            for item in inst.get(kind, []):
                _, fl = run.http("GET", cbase + f"/api/client/files?path={kind}/{item['id']}", token=ctok)
                files[f"{kind}/{item['id']}"] = fl.get("files")
        return {"installed": inst, "files": files}

    def manual(fname, src_dir=local_pc, sidecar=True):
        with open(os.path.join(src_dir, fname), "rb") as fh:
            blob = fh.read()
        hdr = {"X-HCP-File-Name": fname}
        sc = os.path.join(src_dir, fname + ".sha256")
        if sidecar and os.path.exists(sc):
            hdr["X-HCP-Package-SHA256"] = open(sc).read().split()[0]
        return run.http("POST", rbase + "/api/relay/manual/upload", blob, hdr, token=rtok)

    def job(staged_id, mode="deliver", action="auto"):
        return run.http("POST", rbase + "/api/relay/jobs",
                        {"staged_id": staged_id, "target": "af-server", "mode": mode, "action": action, "wait": True,
                         "requested_by": "e2e-supervisor"}, token=rtok)

    # ------------------------------------------------------------ T20 setup: Provider goes away before installs
    run.stop("provider")
    with run.check("T20", "Provider 연결 없이 설치"):
        st, _ = run.http("GET", base + "hcp/v1/protocol.json")
        run.ok(st == 0, "Provider is stopped (connection refused) before any install")

    # ------------------------------------------------------------ T11: Relay <-> Client real HTTP
    with run.check("T11", "Relay↔Client 실제 HTTP"):
        st, c = run.http("POST", rbase + "/api/relay/targets/af-server/check", token=rtok)
        chk = c.get("check", {})
        run.ok(st == 200 and chk.get("reachable") and chk.get("protocol_compatible"), "target check: reachable, protocol compatible")
        run.ok(chk.get("installed", {}).get("services") == [], "target reports current installed state (empty)")

    # ------------------------------------------------------------ T08 + T12: Manual Relay, initial install
    with run.check("T08", "Manual Relay E2E"), run.check("T12", "Initial 설치"):
        st, up = manual("demo-portal-1.0.0-initial.hcp")
        s = up.get("staged", {})
        run.ok(st == 201 and s.get("verification", {}).get("ok") and s.get("sidecar_match"), "manual upload staged, Relay verified, sidecar matches", "T08")
        st, j = job(s["staged_id"], mode="check")
        run.ok(st == 200 and j["job"]["status"] == "checked", f"compatibility check job -> {j['job']['status']}", "T08")
        run.ok(client_state()["installed"]["services"] == [], "check mode changed nothing on the Client", "T08")
        st, j = job(s["staged_id"])
        jb = j["job"]
        run.ok(jb["status"] == "succeeded", f"deliver job -> {jb['status']} {jb.get('error')}", "T08")
        run.ok([x["step"] for x in jb["log"]] == ["relay-verify", "connect", "protocol", "installed", "upload", "validate",
                                                   "compatibility", "deploy", "verify-installed"], "job steps in order", "T08")
        run.ok(jb["result"]["installed_before"] is None and jb["result"]["installed_after"] == "1.0.0", "installed none -> 1.0.0", "T12")
        st, dep = run.http("GET", cbase + f"/hcp/v1/deployments/{jb['result']['deployment_id']}", token=ctok)
        run.ok(st == 200 and dep["deployment"]["status"] == "succeeded" and dep["deployment"]["action"] == "install",
               "Client deployment status API: succeeded/install", "T12")
        st, page = run.http("GET", cbase + "/apps/demo-portal/", raw=True)
        run.ok(st == 200 and b"Version 1.0.0" in page, "installed service serves Version 1.0.0", "T12")

    # ------------------------------------------------------------ T09 + T13: Path Relay (generic path), patch
    for f in os.listdir(local_pc):  # operator copies the downloads onto the redirected drive
        shutil.copy(os.path.join(local_pc, f), rdp)
    with run.check("T09", "Path Relay E2E (일반 경로)"), run.check("T13", "Patch 업데이트"):
        st, cfg = run.http("GET", rbase + "/api/relay/path/config", token=rtok)
        run.ok(st == 200 and cfg.get("sources") == [rdp], "configured source directory reported", "T09")
        st, c = run.http("POST", rbase + "/api/relay/path/check", {"path": rdp}, token=rtok)
        run.ok(st == 200 and c["check"]["readable"], "path check: readable", "T09")
        st, c = run.http("POST", rbase + "/api/relay/path/check", {"path": work}, token=rtok)
        run.ok(st in (400, 403) and c.get("error", {}).get("code") == "E_PATH_NOT_ALLOWED", "path outside allowed roots refused", "T09")
        st, c = run.http("POST", rbase + "/api/relay/path/list", {"path": os.path.join(rdp, "..", "..", "..")}, token=rtok)
        run.ok(st in (400, 403), "'..' escape from the allowed root refused", "T09")
        st, c = run.http("POST", rbase + "/api/relay/path/check", {"path": os.path.join(os.path.dirname(rdp), "Missing")}, token=rtok)
        run.ok(c.get("check", {}).get("readable") is False or st >= 400, "missing directory reported as not readable", "T09")
        st, lst = run.http("POST", rbase + "/api/relay/path/list", {"path": rdp}, token=rtok)
        run.ok(st == 200 and len(lst.get("packages", [])) == 5, f"path list shows {len(lst.get('packages', []))} packages", "T09")
        st, sg = run.http("POST", rbase + "/api/relay/path/stage", {"path": rdp, "file": "demo-portal-1.1.0-patch.hcp"}, token=rtok)
        s = sg.get("staged", {})
        run.ok(st == 201 and s.get("source") == "path" and s.get("sidecar_match"), "patch staged from path, sidecar matches", "T09")
        st, sg2 = run.http("POST", rbase + "/api/relay/path/stage", {"path": rdp, "file": "../../../etc/passwd"}, token=rtok)
        run.ok(st >= 400, "file name with traversal refused", "T09")
        st, j = job(s["staged_id"])
        jb = j["job"]
        run.ok(jb["status"] == "succeeded", f"deliver patch -> {jb['status']} {jb.get('error')}", "T09")
        run.ok(jb["result"]["installed_before"] == "1.0.0" and jb["result"]["installed_after"] == "1.1.0", "1.0.0 -> 1.1.0", "T13")
        st, page = run.http("GET", cbase + "/apps/demo-portal/", raw=True)
        run.ok(b"Version 1.1.0" in page, "service now serves Version 1.1.0", "T13")
        st, _ = run.http("GET", cbase + "/apps/demo-portal/news.html", raw=True)
        st2, _ = run.http("GET", cbase + "/apps/demo-portal/legacy.txt", raw=True)
        run.ok(st == 200 and st2 == 404, "patch added news.html and deleted legacy.txt", "T13")

    # ------------------------------------------------------------ T14: module + material
    with run.check("T14", "Module/Material Import"):
        for fname, expect_url in (("theme-dark-1.0.0-module.hcp", "/apps/demo-portal/modules/theme-dark/theme.css"),
                                  ("lesson-hcp-intro-1.0.0-material.hcp", None)):
            st, sg = run.http("POST", rbase + "/api/relay/path/stage", {"path": rdp, "file": fname}, token=rtok)
            st, j = job(sg["staged"]["staged_id"])
            run.ok(j["job"]["status"] == "succeeded" and j["job"]["result"]["deployment"]["action"] == "import",
                   f"{fname}: {j['job']['status']} ({j['job']['result'].get('deployment', {}).get('action')})")
            if expect_url:
                st, _ = run.http("GET", cbase + expect_url, raw=True)
                run.ok(st == 200, f"module file served at {expect_url}")
        st, inst = run.http("GET", cbase + "/hcp/v1/installed", token=ctok)
        svc = inst["services"][0]
        run.ok(svc["modules"].get("content-engine") == "1.1.0", "service module content-engine 1.1.0 (from patch)")
        mats = {m["id"]: m for m in inst["materials"]}
        run.ok(mats.get("lesson-hcp-intro", {}).get("version") == "1.0.0", "material lesson-hcp-intro 1.0.0 registered")
        st, md = run.http("GET", cbase + "/materials/lesson-hcp-intro/lesson.md", raw=True)
        run.ok(st == 200 and len(md) > 0, "material file served at /materials/lesson-hcp-intro/lesson.md")

    # ------------------------------------------------------------ T15: backward compatibility (protocol 1.0 package)
    with run.check("T15", "하위 호환 (프로토콜 1.0 패키지)"):
        st, up = manual("lesson-hcp-intro-1.0.1-material.hcp", src_dir=proto10)
        s = up["staged"]
        run.ok(s["package"]["hcp_version"] == "1.0", "package declares hcp_version 1.0")
        st, j = job(s["staged_id"])
        run.ok(j["job"]["status"] == "succeeded", f"1.0 package accepted by 1.1 Client: {j['job']['status']} {j['job'].get('error')}")
        run.ok(j["job"]["result"]["installed_after"] == "1.0.1", "material now 1.0.1")

    # ------------------------------------------------------------ T16-T19: rejections leave state unchanged
    bad = os.path.join(work, "bad")
    os.makedirs(bad)
    rewrite(os.path.join(local_pc, "theme-dark-1.0.0-module.hcp"), os.path.join(bad, "proto-1.2.hcp"),
            mutate_manifest=lambda m: (m.__setitem__("hcp_version", "1.2"), m["package"].__setitem__("version", "1.0.5")))
    rewrite(os.path.join(local_pc, "theme-dark-1.0.0-module.hcp"), os.path.join(bad, "proto-2.0.hcp"),
            mutate_manifest=lambda m: (m.__setitem__("hcp_version", "2.0"), m["package"].__setitem__("version", "1.0.6")))
    with open(os.path.join(local_pc, "demo-portal-1.1.0-initial.hcp"), "rb") as fh:
        blob = bytearray(fh.read())
    blob[len(blob) // 2] ^= 0xFF
    with open(os.path.join(bad, "corrupt.hcp"), "wb") as fh:
        fh.write(bytes(blob))
    rewrite(os.path.join(local_pc, "demo-portal-1.1.0-patch.hcp"), os.path.join(bad, "tampered.hcp"),
            mutate_entries=lambda e: e.__setitem__("payload/news.html", b"<script>alert(1)</script>"))
    # requires content-engine >=2: build a spec on the fly
    spec = json.load(open(os.path.join(SAMPLES, "demo-lesson-intro", "hcp-package.json")))
    spec["version"] = "1.0.3"
    spec["source"] = os.path.join(SAMPLES, "demo-lesson-intro", spec["source"])
    spec["requires"] = [{"kind": "module", "service": "demo-portal", "id": "content-engine", "range": ">=2.0.0 <3.0.0"}]
    json.dump(spec, open(os.path.join(bad, "needs-ce2.json"), "w"))
    r2 = cli("hcp", "build", "--spec", os.path.join(bad, "needs-ce2.json"), "--out", os.path.join(bad, "ce2"), "--created-at", "2026-01-01T00:00:00Z")

    def direct_upload(path):
        with open(path, "rb") as fh:
            return run.http("POST", cbase + "/hcp/v1/packages", fh.read(), {"X-HCP-Package-Name": os.path.basename(path)}, token=ctok)

    state0 = client_state()
    with run.check("T16", "상위 프로토콜 패키지 REJECT"):
        for f in ("proto-1.2.hcp", "proto-2.0.hcp"):
            st, up = manual(f, src_dir=bad, sidecar=False)
            s = up["staged"]
            run.ok(s["verification"]["code"] == "E_PROTOCOL_UNSUPPORTED", f"{f}: Relay verification -> {s['verification']['code']}")
            st, j = job(s["staged_id"])
            run.ok(j["job"]["status"] == "failed" and [x["step"] for x in j["job"]["log"]] == ["relay-verify"],
                   f"{f}: job stops at relay-verify, nothing sent to the Client")
            st, d = direct_upload(os.path.join(bad, f))
            run.ok(st == 422 and d["error"]["code"] == "E_PROTOCOL_UNSUPPORTED", f"{f}: Client also rejects it directly (422 {d['error']['code']})")
    with run.check("T17", "패키지·모듈 비호환 REJECT"):
        st, sg = run.http("POST", rbase + "/api/relay/path/stage", {"path": rdp, "file": "demo-portal-1.0.0-initial.hcp"}, token=rtok)
        st, j = job(sg["staged"]["staged_id"])
        run.ok(j["job"]["status"] == "failed" and j["job"]["error"]["code"] == "E_PACKAGE_VERSION_INCOMPATIBLE",
               f"initial 1.0.0 over installed 1.1.0 -> {j['job']['error']}")
        st, sg = run.http("POST", rbase + "/api/relay/path/stage", {"path": rdp, "file": "demo-portal-1.1.0-patch.hcp"}, token=rtok)
        st, j = job(sg["staged"]["staged_id"], mode="check")
        run.ok(j["job"]["status"] == "incompatible" and j["job"]["error"]["code"] == "E_PATCH_BASE_INVALID",
               f"patch base 1.0.0 vs installed 1.1.0 -> {j['job']['error']}")
        run.ok(r2.returncode == 0, "built material requiring content-engine >=2.0.0")
        ce2 = [f for f in os.listdir(os.path.join(bad, "ce2")) if f.endswith(".hcp")][0]
        st, up = manual(ce2, src_dir=os.path.join(bad, "ce2"))
        st, j = job(up["staged"]["staged_id"])
        run.ok(j["job"]["status"] == "failed" and j["job"]["error"]["code"] == "E_MODULE_VERSION_INCOMPATIBLE",
               f"module requirement unmet -> {j['job']['error']}")
        st, up = manual("theme-dark-1.0.0-module.hcp")
        st, j = job(up["staged"]["staged_id"], action="install")
        run.ok(j["job"]["status"] == "failed" and j["job"]["error"]["code"] in ("E_ACTION_MISMATCH", "E_PACKAGE_VERSION_INCOMPATIBLE"),
               f"re-import of same module version -> {j['job']['error']}")
    with run.check("T18", "손상 패키지 REJECT"):
        st, up = manual("corrupt.hcp", src_dir=bad, sidecar=False)
        run.ok(not up["staged"]["verification"]["ok"], f"corrupt.hcp: Relay verification -> {up['staged']['verification']['code']}")
        st, d = direct_upload(os.path.join(bad, "corrupt.hcp"))
        run.ok(st == 422 and d["error"]["code"] in ("E_PACKAGE_CORRUPT", "E_CHECKSUM_MISMATCH"), f"Client rejects corrupt.hcp ({d['error']['code']})")
        st, up = manual("tampered.hcp", src_dir=bad, sidecar=False)
        run.ok(up["staged"]["verification"]["code"] == "E_CHECKSUM_MISMATCH", "tampered payload -> E_CHECKSUM_MISMATCH at Relay")
        st, d = direct_upload(os.path.join(bad, "tampered.hcp"))
        run.ok(st == 422 and d["error"]["code"] == "E_CHECKSUM_MISMATCH", "Client rejects tampered payload")
        with open(os.path.join(local_pc, "demo-portal-1.1.0-initial.hcp"), "rb") as fh:
            good = fh.read()
        st, d = run.http("POST", cbase + "/hcp/v1/packages", good, {"X-HCP-Package-SHA256": "0" * 64}, token=ctok)
        run.ok(st == 422 and d["error"]["code"] == "E_CHECKSUM_MISMATCH", "expected-sha256 header mismatch rejected")
        bad_sc = os.path.join(bad, "sc")
        os.makedirs(bad_sc)
        shutil.copy(os.path.join(local_pc, "demo-portal-1.1.0-initial.hcp"), bad_sc)
        with open(os.path.join(bad_sc, "demo-portal-1.1.0-initial.hcp.sha256"), "w") as fh:
            fh.write("f" * 64 + "  demo-portal-1.1.0-initial.hcp\n")
        st, up = manual("demo-portal-1.1.0-initial.hcp", src_dir=bad_sc)
        run.ok(up["staged"]["sidecar_match"] is False and not up["staged"]["verification"]["ok"], "sidecar mismatch blocks delivery at Relay")
    with run.check("T19", "실패 시 상태 보존"):
        state1 = client_state()
        run.ok(state1 == state0, "installed registry and every installed file hash unchanged after T16-T18 rejections")
        # Deploy calls made straight to the Client (bypassing the Relay's pre-checks) are rejected too.
        for f, code in (("demo-portal-1.0.0-initial.hcp", "E_PACKAGE_VERSION_INCOMPATIBLE"),
                        ("demo-portal-1.1.0-patch.hcp", "E_PATCH_BASE_INVALID")):
            st, up = direct_upload(os.path.join(local_pc, f))
            st, d = run.http("POST", cbase + "/hcp/v1/deployments", {"upload_id": up["upload_id"], "action": "auto"}, token=ctok)
            dep = d.get("deployment", {})
            run.ok(st == 422 and dep.get("status") == "rejected" and dep.get("error", {}).get("code") == code,
                   f"direct deploy of {f} -> 422 rejected {dep.get('error', {}).get('code')}")
            run.ok(not any(x["step"] in ("stage", "activate") for x in dep.get("steps", [])), "rejected deployment never reached stage/activate")
        run.ok(client_state() == state0, "state still unchanged after direct rejected deployments")
        run.results["T19"]["note"] = "설치 도중 실패 시 롤백(복구)은 tests/test_engine.py::test_rollback_on_failure 에서 검증"

    # ------------------------------------------------------------ full replacement update with preserve, then T21
    with run.check("T21", "설치 서비스 독립 실행"):
        st, sg = run.http("POST", rbase + "/api/relay/path/stage", {"path": rdp, "file": "lesson-hcp-intro-1.0.0-material.hcp"}, token=rtok)
        run.stop("relay")
        st, _ = run.http("GET", rbase + "/api/relay/health")
        run.ok(st == 0, "Relay stopped")
        st, _ = run.http("GET", base + "hcp/v1/protocol.json")
        run.ok(st == 0, "Provider stopped")
        st, page = run.http("GET", cbase + "/apps/demo-portal/", raw=True)
        run.ok(st == 200 and b"Version 1.1.0" in page, "service still served by the Client (Version 1.1.0)")
        st, _ = run.http("GET", cbase + "/apps/demo-portal/modules/theme-dark/theme.css", raw=True)
        run.ok(st == 200, "module asset still served")
        run.stop("client")
        run.start("client", ["-m", "client", "run", "--config", os.path.join(af, "client.json")], cbase + "/hcp/v1/health", cwd=af)
        st, page = run.http("GET", cbase + "/apps/demo-portal/", raw=True)
        run.ok(st == 200 and b"Version 1.1.0" in page, "after a Client restart, with Provider and Relay down, the service is served")
        st, inst = run.http("GET", cbase + "/hcp/v1/installed", token=ctok)
        run.ok(inst["services"][0]["version"] == "1.1.0", "installed registry survived restart")

    with run.check("T20", "Provider 연결 없이 설치"):
        run.ok(True, "T08-T17 installs/imports ran after the Provider process was stopped (see T20 first assertion)")


if __name__ == "__main__":
    sys.exit(main())
