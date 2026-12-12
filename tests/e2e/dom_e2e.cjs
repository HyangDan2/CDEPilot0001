/* DOM-level frontend E2E against REAL running HCP servers, using jsdom.
 *
 * What this is: the real HTML/JS of the Provider, Relay and Client UIs is loaded
 * from the real HTTP servers and executed in jsdom; the test clicks buttons,
 * picks/drops files and reads the rendered DOM. All network calls reach the
 * real servers.
 * What this is NOT: a real browser. jsdom has no layout/CSS rendering and no
 * built-in fetch(); a thin fetch shim forwards the page's fetch() calls to
 * Node's fetch (same URL, method, headers, body). Visual rendering is therefore
 * NOT verified here.
 *
 * Usage: NODE_PATH=<dir with node_modules> node dom_e2e.cjs <config.json>
 */
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { JSDOM, VirtualConsole } = require('jsdom');

const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const results = {};
let current = 'setup';
const consoleLog = [];
const httpLog = [];

function ok(cond, what, tid) {
  tid = tid || current;
  results[tid] = results[tid] || { assertions: [], result: 'PASS' };
  results[tid].assertions.push({ ok: !!cond, what });
  if (!cond) results[tid].result = 'FAIL';
  console.log((cond ? '  ok   ' : '  FAIL ') + '[' + tid + '] ' + what);
  return cond;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, what, timeout = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { const v = fn(); if (v) return v; } catch (e) { /* not yet */ }
    await sleep(50);
  }
  throw new Error('timeout waiting for ' + what);
}
function snap(dom, name) {
  fs.writeFileSync(path.join(cfg.evidence, 'dom-' + name + '.html'), dom.serialize());
}

function shim(window, label) {
  // Forward the page's fetch() to Node's fetch. The page decides URL, method,
  // headers and body; the shim only resolves relative URLs and converts Blob bodies.
  window.fetch = async function (input, init) {
    init = init || {};
    const url = new URL(String(input), window.location.href).toString();
    let body = init.body;
    if (body && typeof body.arrayBuffer === 'function') body = Buffer.from(await body.arrayBuffer());
    else if (body && body.constructor && body.constructor.name === 'ArrayBuffer') body = Buffer.from(body);
    const t0 = Date.now();
    const res = await fetch(url, { method: init.method || 'GET', headers: init.headers || {}, body, cache: 'no-store' });
    httpLog.push({ ui: label, check: current, method: init.method || 'GET', url, status: res.status, ms: Date.now() - t0,
      request_bytes: body ? (body.length || String(body).length) : 0 });
    return res;
  };
  if (!window.Blob.prototype.arrayBuffer) {
    window.Blob.prototype.arrayBuffer = function () {
      const blob = this;
      return new Promise((resolve, reject) => {
        const fr = new window.FileReader();
        fr.onload = () => resolve(fr.result);
        fr.onerror = () => reject(fr.error);
        fr.readAsArrayBuffer(blob);
      });
    };
  }
}

async function open(url, label) {
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => consoleLog.push({ ui: label, type: 'jsdomError', message: String(e && e.message || e) }));
  ['log', 'warn', 'error'].forEach((t) => vc.on(t, (...a) => consoleLog.push({ ui: label, type: t, message: a.join(' ') })));
  const dom = await JSDOM.fromURL(url, {
    runScripts: 'dangerously', resources: 'usable', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse: (w) => shim(w, label),
  });
  await new Promise((r) => dom.window.addEventListener('load', r, { once: true }) || setTimeout(r, 2000));
  return dom;
}

function sha256(buf) { return crypto.createHash('sha256').update(buf).digest('hex'); }
const click = (el) => el.dispatchEvent(new el.ownerDocument.defaultView.MouseEvent('click', { bubbles: true, cancelable: true }));

async function provider() {
  current = 'T06';
  const dom = await open(cfg.provider_url + 'index.html', 'provider');
  const w = dom.window, d = w.document;
  await waitFor(() => d.body.getAttribute('data-ready') === '1', 'provider ready');
  ok(d.querySelectorAll('.project').length === 3, 'home lists 3 projects (' + d.querySelectorAll('.project').length + ')');
  ok(/1\.1/.test(d.getElementById('proto').textContent), 'header shows protocol version: ' + d.getElementById('proto').textContent.trim());
  const text = d.getElementById('view').textContent;
  ok(text.includes('theme-dark') && text.includes('lesson-hcp-intro'), 'module and material catalogues rendered');
  snap(dom, 'provider-home');
  click(d.querySelector('.project[data-id="demo-portal"]'));
  await waitFor(() => d.querySelectorAll('.release').length > 0, 'release list');
  const rel = Array.from(d.querySelectorAll('.release')).map((r) => r.getAttribute('data-version'));
  ok(rel.includes('1.0.0') && rel.includes('1.1.0'), 'project page lists releases ' + rel.join(', '));
  snap(dom, 'provider-project');
  // Real downloads from the download buttons the page rendered.
  const links = Array.from(d.querySelectorAll('a.btn.download'));
  ok(links.length === 3, links.length + ' download buttons for demo-portal');
  for (const a of links) {
    const url = new URL(a.getAttribute('href'), w.location.href).toString();
    const blob = Buffer.from(await (await fetch(url)).arrayBuffer());
    const side = (await (await fetch(url + '.sha256')).text());
    const name = path.basename(new URL(url).pathname);
    fs.writeFileSync(path.join(cfg.local_pc, name), blob);
    fs.writeFileSync(path.join(cfg.local_pc, name + '.sha256'), side);
    ok(sha256(blob) === side.split(/\s+/)[0], 'download button ' + name + ': ' + blob.length + ' B, sha256 matches sidecar');
  }
  const detail = Array.from(d.querySelectorAll('a.btn.secondary')).find((a) => a.getAttribute('href').endsWith('/1.1.0/patch'));
  click(detail);
  await waitFor(() => /patch_base/.test(d.getElementById('manifest') && d.getElementById('manifest').textContent), 'manifest view');
  const m = JSON.parse(d.getElementById('manifest').textContent);
  ok(m.compatibility.patch_base === '1.0.0' && m.payload.delete[0] === 'legacy.txt', 'package page shows the full manifest (patch_base 1.0.0)');
  snap(dom, 'provider-package');
  // module + material via their detail pages and download buttons
  for (const [hash, file] of [['#/package/theme-dark/1.0.0/module', 'theme-dark-1.0.0-module.hcp'],
                               ['#/package/lesson-hcp-intro/1.0.0/material', 'lesson-hcp-intro-1.0.0-material.hcp']]) {
    w.location.hash = hash;
    await waitFor(() => d.getElementById('manifest') && /payload/.test(d.getElementById('manifest').textContent) && d.querySelector('a.btn.download').getAttribute('href').endsWith(file), hash);
    const url = new URL(d.querySelector('a.btn.download').getAttribute('href'), w.location.href).toString();
    const blob = Buffer.from(await (await fetch(url)).arrayBuffer());
    const side = await (await fetch(url + '.sha256')).text();
    fs.writeFileSync(path.join(cfg.local_pc, file), blob);
    fs.writeFileSync(path.join(cfg.local_pc, file + '.sha256'), side);
    ok(sha256(blob) === side.split(/\s+/)[0], hash + ' download ok');
  }
  w.location.hash = '#/package/nope/9.9.9/initial';
  await waitFor(() => /찾을 수 없|not found|없습니다/i.test(d.getElementById('view').textContent + d.getElementById('error').textContent), 'not-found message');
  ok(true, 'unknown package shows a not-found message');
  await sleep(300); // windows stay open until the process exits (closing mid-request is a jsdom artefact, not app behaviour)
}

async function relay() {
  current = 'T22';
  const dom = await open(cfg.relay_url + '/', 'relay');
  const w = dom.window, d = w.document, $ = (id) => d.getElementById(id);
  await waitFor(() => d.body.getAttribute('data-ready') === 'login', 'relay login screen');
  ok(!$('login').hidden && $('app').hidden, 'Relay asks for a token first');
  $('token').value = 'wrong-token'; click($('login-btn'));
  await waitFor(() => !$('login-error').hidden, 'login error');
  ok(true, 'wrong token is refused with a message');
  $('token').value = cfg.relay_token; click($('login-btn'));
  await waitFor(() => d.body.getAttribute('data-ready') === '1', 'relay app');
  ok($('target').value === 'af-server', 'target selector shows af-server');
  click($('check-target'));
  await waitFor(() => $('installed-table'), 'target check result');
  ok(/연결됨/.test($('target-status').textContent) && /HCP 1\.1/.test($('target-status').textContent), 'connection check: 연결됨, HCP 1.1');
  snap(dom, 'relay-target-check');

  // Manual Relay: drag & drop a downloaded package
  const initial = fs.readFileSync(path.join(cfg.local_pc, 'demo-portal-1.0.0-initial.hcp'));
  const file = new w.File([initial], 'demo-portal-1.0.0-initial.hcp');
  const drop = new w.Event('drop', { bubbles: true, cancelable: true });
  Object.defineProperty(drop, 'dataTransfer', { value: { files: [file] } });
  $('dropzone').dispatchEvent(drop);
  await waitFor(() => /반입 완료/.test($('manual-status').textContent), 'manual upload');
  await waitFor(() => /1\.0\.0/.test($('selected').textContent) && $('relay-verify'), 'selected package');
  ok(/PASS/.test($('relay-verify').textContent), 'dropped package staged and verified by the Relay (PASS)');
  await waitFor(() => /미설치/.test($('current-version').textContent), 'current version');
  ok(true, 'current version shown as 미설치, target version 1.0.0');
  click($('btn-check'));
  await waitFor(() => ['checked', 'incompatible', 'failed'].includes($('job-status').getAttribute('data-status')), 'check job');
  ok($('job-status').getAttribute('data-status') === 'checked' && /호환/.test($('job-status').textContent), 'compatibility check result: 호환');
  click($('btn-deliver'));
  await waitFor(() => ['succeeded', 'failed'].includes($('job-status').getAttribute('data-status')), 'deliver job');
  ok($('job-status').getAttribute('data-status') === 'succeeded', 'install job succeeded');
  ok($('job-log').querySelectorAll('.ok').length >= 9 && /verify-installed/.test($('job-log').textContent), 'progress log shows every step');
  await waitFor(() => /1\.0\.0/.test(($('current-version') || {}).textContent || ''), 'current version after install');
  ok(true, 'current version refreshes to 1.0.0');
  snap(dom, 'relay-manual-installed');

  // Path Relay: generic directory standing in for \\tsclient\D\HCP\Releases
  click(d.querySelector('.tabs button[data-mode="path"]'));
  ok(!$('mode-path').hidden && $('mode-manual').hidden, 'Path Relay mode selected');
  $('path-input').value = cfg.rdp_path;
  click($('path-check'));
  await waitFor(() => /접근 가능/.test($('path-status').textContent), 'path check');
  ok(true, 'path access check: 접근 가능');
  click($('path-list'));
  await waitFor(() => d.querySelectorAll('tr.path-file').length > 0, 'path list');
  ok(d.querySelectorAll('tr.path-file').length === 5, d.querySelectorAll('tr.path-file').length + ' packages listed in the source directory');
  click(d.querySelector('button.take[data-file="demo-portal-1.1.0-patch.hcp"]'));
  await waitFor(() => /patch/.test($('selected').textContent) && /Path Relay/.test($('selected').textContent), 'patch selected');
  ok(/1\.0\.0/.test($('current-version').textContent), 'patch selected: current 1.0.0 vs target 1.1.0');
  ok($('btn-deliver').textContent.includes('업데이트'), 'action button reads 업데이트 요청 for a patch');
  click($('btn-deliver'));
  await waitFor(() => ['succeeded', 'failed'].includes($('job-status').getAttribute('data-status')), 'patch job');
  ok($('job-status').getAttribute('data-status') === 'succeeded', 'patch update succeeded through Path Relay');
  for (const f of ['theme-dark-1.0.0-module.hcp', 'lesson-hcp-intro-1.0.0-material.hcp']) {
    const prevJob = $('job-status').innerHTML;
    click(d.querySelector('button.take[data-file="' + f + '"]'));
    await waitFor(() => $('selected').textContent.includes(f), f + ' selected');
    ok($('btn-deliver').textContent.includes('Import'), f + ': action button reads Import 요청');
    click($('btn-deliver'));
    await waitFor(() => $('job-status').innerHTML !== prevJob && ['succeeded', 'failed'].includes($('job-status').getAttribute('data-status')) && $('job-status').textContent.includes(f.split('-1.0.0')[0]), f + ' job');
    ok($('job-status').getAttribute('data-status') === 'succeeded', f + ' imported');
  }
  snap(dom, 'relay-path-imported');

  // Error display: an incompatible package (same initial again) and a corrupt one
  click(d.querySelector('button.take[data-file="demo-portal-1.0.0-initial.hcp"]'));
  await waitFor(() => /Path Relay: .*demo-portal-1\.0\.0-initial/.test($('selected').textContent), 'old initial selected');
  click($('btn-check'));
  await waitFor(() => $('job-status').getAttribute('data-status') === 'incompatible', 'incompatible result');
  ok(/E_PACKAGE_VERSION_INCOMPATIBLE/.test($('job-status').textContent), 'incompatibility shown with its code');
  click(d.querySelector('.tabs button[data-mode="manual"]'));
  const bad = Buffer.from(initial); bad[Math.floor(bad.length / 2)] ^= 0xff;
  Object.defineProperty($('file'), 'files', { value: [new w.File([bad], 'corrupt.hcp')], configurable: true });
  $('file').dispatchEvent(new w.Event('change', { bubbles: true }));
  await waitFor(() => /corrupt\.hcp/.test($('selected').textContent), 'corrupt selected');
  ok(/E_(PACKAGE_CORRUPT|CHECKSUM_MISMATCH)/.test($('relay-verify').textContent), 'file picker: corrupt package flagged by Relay verification');
  click($('btn-deliver'));
  await waitFor(() => $('job-status').getAttribute('data-status') === 'failed', 'failed job');
  ok($('job-error') && /E_(PACKAGE_CORRUPT|CHECKSUM_MISMATCH)/.test($('job-error').textContent), 'error log shows why nothing was sent');
  snap(dom, 'relay-errors');
  ok(d.querySelectorAll('tr.job').length >= 6, 'job history lists ' + d.querySelectorAll('tr.job').length + ' jobs');
  await sleep(300); // windows stay open until the process exits (closing mid-request is a jsdom artefact, not app behaviour)
}

async function client() {
  current = 'T22';
  const dom = await open(cfg.client_url + '/', 'client');
  const w = dom.window, d = w.document, $ = (id) => d.getElementById(id);
  await waitFor(() => d.body.getAttribute('data-ready') === 'login', 'client login');
  $('token').value = cfg.client_token; click($('login-btn'));
  await waitFor(() => d.body.getAttribute('data-ready') === '1', 'client app');
  const svc = await waitFor(() => d.querySelector('.service[data-id="demo-portal"]'), 'service panel');
  ok(/v1\.1\.0/.test(svc.textContent) && /theme-dark/.test(svc.textContent) && /content-engine/.test(svc.textContent),
    'Client UI shows demo-portal v1.1.0 with module versions');
  ok(/1\.0\.0 \(initial\) → 1\.1\.0 \(patch\)/.test(svc.textContent), 'version history 1.0.0 (initial) → 1.1.0 (patch)');
  ok(/lesson-hcp-intro/.test($('view').textContent), 'material listed');
  snap(dom, 'client-installed');
  click(d.querySelector('.tabs button[data-tab="deployments"]'));
  await waitFor(() => d.querySelectorAll('tr.dep').length > 0, 'deployments');
  const st = Array.from(d.querySelectorAll('tr.dep')).map((r) => r.getAttribute('data-status'));
  ok(st.filter((s) => s === 'succeeded').length >= 4, 'deployment history: ' + st.join(', '));
  snap(dom, 'client-deployments');
  click(d.querySelector('.tabs button[data-tab="uploads"]'));
  await waitFor(() => d.querySelectorAll('tr.upload').length > 0, 'uploads');
  ok(true, d.querySelectorAll('tr.upload').length + ' uploads listed');
  await sleep(300); // windows stay open until the process exits (closing mid-request is a jsdom artefact, not app behaviour)

  current = 'T21';
  const app = await open(cfg.client_url + '/apps/demo-portal/', 'service');
  await waitFor(() => /running/.test(app.window.document.getElementById('status').textContent), 'service script ran');
  ok(app.window.document.getElementById('version').textContent.trim() === 'Version 1.1.0' && /content engine 1\.1\.0/.test(app.window.document.getElementById('status').textContent), 'installed service page runs its own script (Version 1.1.0, patched content engine, ' +
    app.window.document.getElementById('status').textContent + ')');
  snap(app, 'service-page');

}

(async () => {
  for (const step of [provider, relay, client]) {
    try { await step(); } catch (e) { ok(false, step.name + ' aborted: ' + e.message); }
  }
  const external = httpLog.filter((h) => !h.url.startsWith('http://127.0.0.1:'));
  ok(external.length === 0, 'no request left localhost (' + httpLog.length + ' page fetches)', 'T22');
  const errs = consoleLog.filter((c) => c.type === 'jsdomError' || c.type === 'error');
  ok(errs.length === 0, 'no script errors in any page (' + errs.length + ')', 'T22');
  fs.writeFileSync(path.join(cfg.evidence, 'dom-results.json'), JSON.stringify({ results, console: consoleLog }, null, 2));
  fs.writeFileSync(path.join(cfg.evidence, 'dom-http.jsonl'), httpLog.map((h) => JSON.stringify(h)).join('\n') + '\n');
  process.exit(Object.values(results).every((r) => r.result === 'PASS') ? 0 : 1);
})();
