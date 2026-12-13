"""Real-browser screen capture of the HCP Provider, Relay and Client UIs.

Starts the same real servers as the jsdom UI test (sample packages, static Provider,
Relay and Client processes on 127.0.0.1), then drives each UI in a real Chromium
through Playwright and saves a screenshot at every key screen. It also records
console errors and any request that leaves 127.0.0.1.

Run it on a PC that has a browser (not needed by HCP itself, only by this script):

    pip install playwright
    python -m playwright install chromium
    python tests/e2e/capture_screens.py --out hcp-screens            # headless
    python tests/e2e/capture_screens.py --out hcp-screens --headed   # watch it run

    python tests/e2e/capture_screens.py --serve   # only start the servers and print URLs and tokens

Output: <out>/NN-<screen>.png, <out>/summary.json (each step ok/FAIL, console errors,
external requests) and the server logs. Exit code 0 when every step passed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from tests.e2e.run_dom_e2e import start_stack  # noqa: E402
from tests.e2e.run_e2e import Run  # noqa: E402

TIMEOUT = 30_000


class Capture:
    def __init__(self, page, out: str):
        self.page, self.out, self.n = page, out, 0
        self.steps: list[dict] = []
        self.console: list[dict] = []
        self.external: list[str] = []

    def shot(self, name: str, what: str) -> None:
        self.n += 1
        fn = f"{self.n:02d}-{name}.png"
        self.page.screenshot(path=os.path.join(self.out, fn), full_page=True)
        self.steps.append({"screenshot": fn, "shows": what})
        print(f"  shot {fn}: {what}")

    def ok(self, cond: bool, what: str) -> bool:
        self.steps.append({"ok": bool(cond), "what": what})
        print(("  ok   " if cond else "  FAIL ") + what)
        return bool(cond)

    def wait(self, js: str, what: str) -> bool:
        try:
            self.page.wait_for_function(js, timeout=TIMEOUT)
            return self.ok(True, what)
        except Exception as e:  # noqa: BLE001
            return self.ok(False, f"{what} (timed out: {str(e).splitlines()[0]})")


def watch(cap: Capture, page, label: str) -> None:
    page.on("console", lambda m: m.type == "error" and cap.console.append({"ui": label, "text": m.text}))
    page.on("pageerror", lambda e: cap.console.append({"ui": label, "text": str(e)}))
    page.on("request", lambda r: (r.url.startswith("http://127.0.0.1:") or r.url.startswith("data:")
                                  or r.url.startswith("blob:") or cap.external.append(r.url)))


def provider(cap: Capture, ctx, cfg: dict) -> None:
    page = ctx.new_page(); cap.page = page; watch(cap, page, "provider")
    page.goto(cfg["provider_url"] + "index.html")
    cap.wait("document.body.dataset.ready === '1'", "Provider home loaded")
    cap.ok(page.locator(".project").count() == 3, "home lists 3 projects")
    cap.shot("provider-home", "Provider home: projects, protocol version, module and material catalogues")
    page.click('.project[data-id="demo-portal"]')
    cap.wait("document.querySelectorAll('.release').length > 0", "project page with releases")
    cap.shot("provider-project", "Provider project page: demo-portal releases 1.1.0 and 1.0.0 with download buttons")
    links = page.locator("a.btn.download")
    for i in range(links.count()):
        with page.expect_download() as dl:
            links.nth(i).click()
        d = dl.value
        d.save_as(os.path.join(cfg["local_pc"], d.suggested_filename))
        cap.ok(d.suggested_filename.endswith(".hcp"), f"real browser download: {d.suggested_filename}")
    page.click("a.btn.secondary[href$='/1.1.0/patch']")
    cap.wait("/patch_base/.test((document.getElementById('manifest')||{}).textContent||'')", "package page shows the manifest")
    cap.shot("provider-package", "Provider package page: full manifest of the 1.1.0 patch")
    page.evaluate("location.hash = '#/package/nope/9.9.9/initial'")
    cap.wait("/찾을 수 없|not found|없습니다/i.test(document.getElementById('view').textContent + document.getElementById('error').textContent)",
             "unknown package shows a not-found message")
    cap.shot("provider-not-found", "Provider: unknown package message")


def relay(cap: Capture, ctx, cfg: dict) -> None:
    page = ctx.new_page(); cap.page = page; watch(cap, page, "relay")
    page.goto(cfg["relay_url"] + "/")
    cap.wait("document.body.dataset.ready === 'login'", "Relay asks for a token")
    cap.shot("relay-login", "Relay login screen")
    page.fill("#token", "wrong-token"); page.click("#login-btn")
    cap.wait("!document.getElementById('login-error').hidden", "wrong token refused")
    cap.shot("relay-login-refused", "Relay: wrong token refused")
    page.fill("#token", cfg["relay_token"]); page.click("#login-btn")
    cap.wait("document.body.dataset.ready === '1'", "Relay app opened")
    page.click("#check-target")
    cap.wait("!!document.getElementById('installed-table')", "target connection check")
    cap.shot("relay-target-check", "Relay: AF Server target connected, HCP 1.1, nothing installed yet")
    initial = os.path.join(cfg["local_pc"], "demo-portal-1.0.0-initial.hcp")
    page.set_input_files("#file", initial)
    cap.wait("/1\\.0\\.0/.test(document.getElementById('selected').textContent) && /PASS/.test((document.getElementById('relay-verify')||{}).textContent||'')",
             "Manual Relay: package received and verified")
    page.click("#btn-check")
    cap.wait("document.getElementById('job-status').dataset.status === 'checked'", "compatibility check passed")
    cap.shot("relay-manual-checked", "Relay Manual: Initial 1.0.0 verified, current 'not installed', compatible")
    page.click("#btn-deliver")
    cap.wait("document.getElementById('job-status').dataset.status === 'succeeded'", "install job succeeded")
    cap.wait("/1\\.0\\.0/.test((document.getElementById('current-version')||{}).textContent||'')", "current version now 1.0.0")
    cap.shot("relay-manual-installed", "Relay Manual: install succeeded, every step in the log")
    page.click('.tabs button[data-mode="path"]')
    page.fill("#path-input", cfg["rdp_path"])
    page.click("#path-check")
    cap.wait("/접근 가능/.test(document.getElementById('path-status').textContent)", "Path Relay folder accessible")
    page.click("#path-list")
    cap.wait("document.querySelectorAll('tr.path-file').length === 5", "Path Relay lists 5 packages")
    cap.shot("relay-path-list", "Relay Path mode: packages in the folder that stands in for \\\\tsclient\\D\\HCP\\Releases")
    page.click('button.take[data-file="demo-portal-1.1.0-patch.hcp"]')
    cap.wait("/patch/.test(document.getElementById('selected').textContent)", "patch selected")
    page.click("#btn-deliver")
    cap.wait("document.getElementById('job-status').dataset.status === 'succeeded' && /설치 후 1\\.1\\.0/.test(document.getElementById('job-status').textContent)",
             "patch update succeeded through Path Relay")
    cap.shot("relay-path-patched", "Relay Path: patch 1.0.0 -> 1.1.0 succeeded")
    for f, pid in (("theme-dark-1.0.0-module.hcp", "theme-dark"), ("lesson-hcp-intro-1.0.0-material.hcp", "lesson-hcp-intro")):
        page.click(f'button.take[data-file="{f}"]')
        cap.wait(f"document.getElementById('selected').textContent.includes('{f}')", f"{f} selected")
        page.click("#btn-deliver")
        cap.wait(f"document.getElementById('job-status').textContent.includes('{pid}') && "
                 f"document.getElementById('job-status').dataset.status === 'succeeded'", f"{f} imported")
    cap.shot("relay-imports", "Relay: module and lesson material imported")
    page.click('button.take[data-file="demo-portal-1.0.0-initial.hcp"]')
    cap.wait("/demo-portal-1\\.0\\.0-initial/.test(document.getElementById('selected').textContent)", "old initial selected")
    page.click("#btn-check")
    cap.wait("document.getElementById('job-status').dataset.status === 'incompatible'", "older initial rejected as incompatible")
    cap.shot("relay-incompatible", "Relay: older Initial rejected with E_PACKAGE_VERSION_INCOMPATIBLE")
    page.click('.tabs button[data-mode="manual"]')
    with open(initial, "rb") as fh:
        bad = bytearray(fh.read())
    bad[len(bad) // 2] ^= 0xFF
    page.set_input_files("#file", files=[{"name": "corrupt.hcp", "mimeType": "application/octet-stream", "buffer": bytes(bad)}])
    cap.wait("/E_(PACKAGE_CORRUPT|CHECKSUM_MISMATCH)/.test((document.getElementById('relay-verify')||{}).textContent||'')",
             "corrupt package flagged by Relay verification")
    cap.shot("relay-corrupt", "Relay: corrupt package flagged, nothing sent")


def client(cap: Capture, ctx, cfg: dict) -> None:
    page = ctx.new_page(); cap.page = page; watch(cap, page, "client")
    page.goto(cfg["client_url"] + "/")
    cap.wait("document.body.dataset.ready === 'login'", "Client asks for a token")
    page.fill("#token", cfg["client_token"]); page.click("#login-btn")
    cap.wait("!!document.querySelector('.service[data-id=\"demo-portal\"]')", "Client shows the installed service")
    cap.ok("v1.1.0" in page.inner_text('.service[data-id="demo-portal"]'), "Client shows demo-portal v1.1.0")
    cap.shot("client-installed", "Client: installed service v1.1.0, module versions, version history, material")
    page.click('.tabs button[data-tab="deployments"]')
    cap.wait("document.querySelectorAll('tr.dep').length > 0", "deployment history")
    cap.shot("client-deployments", "Client: deployment history")
    page.click('.tabs button[data-tab="uploads"]')
    cap.wait("document.querySelectorAll('tr.upload').length > 0", "upload history")
    cap.shot("client-uploads", "Client: upload history")
    page.goto(cfg["client_url"] + "/apps/demo-portal/")
    cap.wait("/content engine 1\\.1\\.0/.test(document.getElementById('status').textContent)", "installed service page runs its own script")
    cap.shot("service-page", "Installed service served by the Client: Version 1.1.0, patched content engine")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="hcp-screens")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--serve", action="store_true", help="only start the servers and wait (Ctrl+C to stop)")
    a = ap.parse_args()
    if not a.serve:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except ImportError:
            print("Playwright is not installed: pip install playwright && python -m playwright install chromium")
            return 2
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    work = tempfile.mkdtemp(prefix="hcp-screens-")
    run = Run(os.path.join(out, "server-logs"))
    try:
        cfg = start_stack(run, work)
        if a.serve:
            print(json.dumps({k: v for k, v in cfg.items()}, indent=2, ensure_ascii=False))
            print("Servers are running. Ctrl+C to stop.")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                return 0
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not a.headed)
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True, locale="ko-KR")
            cap = Capture(None, out)
            for step in (provider, relay, client):
                try:
                    step(cap, ctx, cfg)
                except Exception as e:  # noqa: BLE001
                    cap.ok(False, f"{step.__name__} aborted: {e}")
                    try:
                        cap.shot(f"{step.__name__}-aborted", f"{step.__name__}: screen when it stopped")
                    except Exception:  # noqa: BLE001
                        pass
            cap.ok(not cap.external, f"no request left 127.0.0.1 ({len(cap.external)} external)")
            cap.ok(not cap.console, f"no console errors ({len(cap.console)})")
            summary = {"browser": f"chromium {browser.version}", "steps": cap.steps,
                       "console_errors": cap.console, "external_requests": cap.external}
            browser.close()
        with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2, ensure_ascii=False)
        failed = [s for s in summary["steps"] if s.get("ok") is False]
        print(f"\n{len([s for s in summary['steps'] if 'screenshot' in s])} screenshots in {out}; "
              f"{'all steps passed' if not failed else str(len(failed)) + ' step(s) FAILED'}")
        return 0 if not failed else 1
    finally:
        for n in list(run.procs):
            run.stop(n)
        run.http_log.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
