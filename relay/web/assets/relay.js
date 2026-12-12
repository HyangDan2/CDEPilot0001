/* HCP Relay frontend. Talks only to the Relay backend (same origin); the
   backend's HCP API Connector is the only thing that calls a Client.
   No external resources. */
(function () {
  'use strict';
  var KEY = 'hcp-relay-token';
  var $ = function (id) { return document.getElementById(id); };
  var state = { info: null, selected: null, targetCheck: {}, polling: null };
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function badge(t, cls) { return '<span class="badge ' + esc(cls || t) + '">' + esc(t) + '</span>'; }
  function token() { return sessionStorage.getItem(KEY) || ''; }
  function call(method, path, body, headers) {
    var h = { Authorization: 'Bearer ' + token() };
    var opts = { method: method, headers: h, cache: 'no-store' };
    if (body instanceof Blob || body instanceof ArrayBuffer) { opts.body = body; h['Content-Type'] = 'application/octet-stream'; }
    else if (body !== undefined) { opts.body = JSON.stringify(body); h['Content-Type'] = 'application/json'; }
    Object.keys(headers || {}).forEach(function (k) { h[k] = headers[k]; });
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) {
        if (r.status === 401) { var e = new Error('unauthorized'); e.auth = true; throw e; }
        if (!r.ok) { var err = new Error((b.error && (b.error.code + ': ' + b.error.message)) || ('HTTP ' + r.status)); err.body = b; throw err; }
        return b;
      });
    });
  }
  function showError(m) { $('error').hidden = !m; $('error').textContent = m || ''; }
  function fail(e) { if (e.auth) return toLogin(); showError(e.message); }
  function toLogin() { $('app').hidden = true; $('login').hidden = false; $('login-error').hidden = !token(); $('login-error').textContent = '토큰이 올바르지 않습니다.'; document.body.setAttribute('data-ready', 'login'); }

  function init() {
    call('GET', '/api/relay/info').then(function (info) {
      state.info = info;
      $('login').hidden = true; $('app').hidden = false;
      $('instance').textContent = info.instance;
      $('proto').textContent = 'HCP ' + info.protocol.version + ' (지원 ' + info.protocol.supported_versions.join(', ') + ')';
      renderTargets(info.targets);
      $('allowed-hosts').textContent = '허용된 Target 호스트: ' + (info.allowed_target_hosts.join(', ') || '없음 (설정 파일에서 지정)');
      var preset = $('path-preset');
      preset.innerHTML = '<option value="">설정된 경로 선택…</option>' + info.path_relay.sources.map(function (s) { return '<option>' + esc(s) + '</option>'; }).join('');
      if (info.path_relay.sources.length) $('path-input').value = info.path_relay.sources[0];
      refreshLists();
      document.body.setAttribute('data-ready', '1');
    }).catch(fail);
  }

  function renderTargets(list) {
    var sel = $('target'), cur = sel.value;
    sel.innerHTML = list.length ? list.map(function (t) { return '<option value="' + esc(t.name) + '">' + esc(t.name) + ' — ' + esc(t.url) + '</option>'; }).join('') : '<option value="">(Target 없음)</option>';
    if (cur) sel.value = cur;
    updateButtons();
  }

  function checkTarget() {
    var name = $('target').value; if (!name) return;
    $('target-status').innerHTML = '확인 중…';
    return call('POST', '/api/relay/targets/' + encodeURIComponent(name) + '/check').then(function (r) {
      var c = r.check; state.targetCheck[name] = c;
      var h = c.reachable ? badge('연결됨', 'ok') : badge('연결 실패', 'bad');
      if (c.protocol) h += ' ' + badge('HCP ' + c.protocol.version, c.protocol_compatible ? 'ok' : 'bad') + ' <span class="muted">' + esc(c.protocol.instance || '') + '</span>';
      if (c.error) h += '<div class="notice bad">' + esc(c.error.code + ': ' + c.error.message) + '</div>';
      if (c.installed) {
        var rows = [];
        c.installed.services.forEach(function (s) { rows.push(['service', s.id, s.version]); Object.keys(s.modules || {}).forEach(function (m) { rows.push(['module', s.id + '/' + m, s.modules[m]]); }); });
        c.installed.modules.forEach(function (m) { rows.push(['module', m.id, m.version]); });
        c.installed.materials.forEach(function (m) { rows.push(['material', m.id, m.version]); });
        h += '<table id="installed-table"><tr><th>구분</th><th>ID</th><th>현재 설치 버전</th></tr>' + (rows.length ? rows.map(function (r) { return '<tr><td>' + esc(r[0]) + '</td><td>' + esc(r[1]) + '</td><td>' + esc(r[2]) + '</td></tr>'; }).join('') : '<tr><td colspan=3 class="muted">설치된 항목 없음</td></tr>') + '</table>';
      }
      $('target-status').innerHTML = h;
      renderSelected();
    }).catch(fail);
  }

  function installedVersion(pkg) {
    var c = state.targetCheck[$('target').value];
    if (!c || !c.installed || !pkg) return undefined;
    var inst = c.installed;
    if (pkg.type === 'initial' || pkg.type === 'patch') { var s = inst.services.filter(function (x) { return x.id === pkg.id; })[0]; return s ? s.version : null; }
    if (pkg.type === 'module') {
      var svc = (pkg.install || {}).service;
      if (svc) { var h = inst.services.filter(function (x) { return x.id === svc; })[0]; return h ? (h.modules || {})[pkg.id] || null : null; }
      var m = inst.modules.filter(function (x) { return x.id === pkg.id; })[0]; return m ? m.version : null;
    }
    var a = inst.materials.filter(function (x) { return x.id === pkg.id; })[0]; return a ? a.version : null;
  }

  function renderSelected() {
    var s = state.selected;
    if (!s) { $('selected').innerHTML = '반입한 패키지를 선택하세요.'; updateButtons(); return; }
    var p = s.package || {}, v = s.verification;
    var cur = installedVersion(p);
    var h = '<table><tr><th>패키지</th><td>' + esc(p.name || '?') + ' ' + (p.type ? badge(p.type) : '') + '</td></tr>' +
      '<tr><th>ID / 대상 버전</th><td>' + esc(p.id) + ' <b>' + esc(p.version) + '</b>' + (p.patch_base ? ' (patch base ' + esc(p.patch_base) + ')' : '') + '</td></tr>' +
      '<tr><th>현재 설치 버전</th><td id="current-version">' + (cur === undefined ? '<span class="muted">연결 확인 후 표시</span>' : esc(cur || '미설치')) + '</td></tr>' +
      '<tr><th>Protocol</th><td>HCP ' + esc(p.hcp_version) + '</td></tr>' +
      '<tr><th>반입 경로</th><td>' + esc(s.source === 'path' ? 'Path Relay: ' + s.source_path : 'Manual Relay: ' + s.original_name) + '</td></tr>' +
      '<tr><th>SHA-256</th><td><code>' + esc(s.sha256) + '</code>' + (s.sidecar_sha256 ? ' ' + badge(s.sidecar_match ? 'sidecar 일치' : 'sidecar 불일치', s.sidecar_match ? 'ok' : 'bad') : '') + '</td></tr>' +
      '<tr><th>Relay 검증</th><td id="relay-verify">' + (v.ok ? badge('PASS', 'ok') : badge(v.code, 'bad') + ' ' + esc(v.errors.join('; '))) + '</td></tr></table>';
    $('selected').innerHTML = h;
    $('selected').className = 'small';
    updateButtons();
  }

  function updateButtons() {
    var ok = !!(state.selected && $('target').value);
    $('btn-check').disabled = !ok; $('btn-deliver').disabled = !ok;
    var t = state.selected && state.selected.package && state.selected.package.type;
    $('btn-deliver').textContent = t === 'patch' ? '업데이트 요청' : t === 'module' || t === 'material' ? 'Import 요청' : '설치 / 업데이트 요청';
  }

  function select(rec) { state.selected = rec; renderSelected(); if ($('target').value && !state.targetCheck[$('target').value]) checkTarget(); }

  function refreshLists() {
    call('GET', '/api/relay/staged').then(function (r) {
      $('staged').innerHTML = r.staged.length ? '<table><tr><th>반입</th><th>경로</th><th>패키지</th><th>검증</th><th></th></tr>' + r.staged.slice(0, 30).map(function (s) {
        var p = s.package || {};
        return '<tr class="staged" data-id="' + esc(s.staged_id) + '"><td class="small">' + esc(s.staged_at) + '</td><td>' + badge(s.source, 'neutral') + ' <span class="small">' + esc(s.original_name) + '</span></td><td>' + esc(p.id || '?') + ' ' + esc(p.version || '') + ' ' + (p.type ? badge(p.type) : '') + '</td><td>' + (s.verification.ok ? badge('PASS', 'ok') : badge(s.verification.code, 'bad')) + '</td><td><button class="secondary pick" data-id="' + esc(s.staged_id) + '">선택</button></td></tr>';
      }).join('') + '</table>' : '<span class="muted small">없음</span>';
      Array.prototype.forEach.call($('staged').querySelectorAll('button.pick'), function (b) {
        b.addEventListener('click', function () { var id = b.getAttribute('data-id'); select(r.staged.filter(function (x) { return x.staged_id === id; })[0]); });
      });
    }).catch(fail);
    call('GET', '/api/relay/jobs?limit=30').then(function (r) {
      $('jobs').innerHTML = r.jobs.length ? '<table><tr><th>시작</th><th>패키지</th><th>Target</th><th>모드</th><th>상태</th><th>오류</th></tr>' + r.jobs.map(function (j) {
        var p = j.package || {};
        return '<tr class="job" data-status="' + esc(j.status) + '"><td class="small">' + esc(j.created_at) + '</td><td>' + esc(p.id || '?') + ' ' + esc(p.version || '') + ' ' + (p.type ? badge(p.type) : '') + '</td><td>' + esc(j.target) + '</td><td>' + esc(j.mode) + '</td><td>' + jobBadge(j.status) + '</td><td class="small">' + esc(j.error ? j.error.code + ': ' + j.error.message : '') + '</td></tr>';
      }).join('') + '</table>' : '<span class="muted small">없음</span>';
    }).catch(fail);
  }
  function jobBadge(s) { return badge(s, { succeeded: 'ok', checked: 'ok', failed: 'bad', incompatible: 'bad', running: 'run', queued: 'run' }[s] || 'neutral'); }

  function uploadFile(file) {
    if (!file) return;
    $('manual-status').innerHTML = esc(file.name) + ' 업로드 중…';
    file.arrayBuffer().then(function (buf) {
      return call('POST', '/api/relay/manual/upload', new Blob([buf]), { 'X-HCP-File-Name': encodeURIComponent(file.name).replace(/%20/g, ' ') });
    }).then(function (r) {
      $('manual-status').innerHTML = badge('반입 완료', 'ok') + ' ' + esc(r.staged.original_name);
      select(r.staged); refreshLists();
    }).catch(function (e) { $('manual-status').innerHTML = '<span class="notice bad">' + esc(e.message) + '</span>'; fail(e); });
  }

  function pathBody() { return { path: $('path-input').value }; }
  function pathCheck() {
    return call('POST', '/api/relay/path/check', pathBody()).then(function (r) {
      var c = r.check;
      $('path-status').innerHTML = c.readable ? badge('접근 가능', 'ok') + ' ' + esc(c.path) : badge(c.error ? c.error.code : '접근 불가', 'bad') + ' ' + esc(c.error ? c.error.message : '');
    }).catch(function (e) { $('path-status').innerHTML = badge('거부', 'bad') + ' ' + esc(e.message); });
  }
  function pathList() {
    $('path-files').innerHTML = '<span class="muted small">조회 중…</span>';
    return call('POST', '/api/relay/path/list', pathBody()).then(function (r) {
      $('path-status').innerHTML = badge('접근 가능', 'ok') + ' ' + esc(r.path) + ' · 패키지 ' + r.packages.length + ' · ' + esc(r.checked_at);
      $('path-files').innerHTML = r.packages.length ? '<table><tr><th>파일</th><th>패키지</th><th>크기</th><th></th></tr>' + r.packages.map(function (f) {
        var p = f.package;
        return '<tr class="path-file"><td class="small">' + esc(f.file) + (f.has_sidecar ? ' ' + badge('sha256', 'neutral') : '') + '</td><td>' + (p ? esc(p.id + ' ' + p.version) + ' ' + badge(p.type) : '<span class="badge bad">' + esc(f.error || '읽기 실패') + '</span>') + '</td><td class="small">' + f.size + '</td><td><button class="secondary take" data-file="' + esc(f.file) + '">반입</button></td></tr>';
      }).join('') + '</table>' : '<span class="muted small">.hcp 파일이 없습니다.</span>';
      Array.prototype.forEach.call($('path-files').querySelectorAll('button.take'), function (b) {
        b.addEventListener('click', function () {
          call('POST', '/api/relay/path/stage', { path: $('path-input').value, file: b.getAttribute('data-file') }).then(function (s) { select(s.staged); refreshLists(); }).catch(fail);
        });
      });
    }).catch(function (e) { $('path-files').innerHTML = ''; $('path-status').innerHTML = badge('오류', 'bad') + ' ' + esc(e.message); });
  }

  function runJob(mode) {
    if (!state.selected) return;
    var body = { staged_id: state.selected.staged_id, target: $('target').value, action: 'auto', mode: mode, requested_by: 'supervisor-ui' };
    $('job-status').innerHTML = badge('요청', 'run') + ' ' + (mode === 'check' ? '호환성 확인' : '설치/업데이트');
    $('job-log').hidden = false; $('job-log').innerHTML = '';
    $('btn-check').disabled = $('btn-deliver').disabled = true;
    call('POST', '/api/relay/jobs', body).then(function (r) { poll(r.job.job_id); }).catch(function (e) { fail(e); updateButtons(); });
  }
  function poll(id) {
    clearTimeout(state.polling);
    call('GET', '/api/relay/jobs/' + id).then(function (r) {
      var j = r.job;
      $('job-log').innerHTML = j.log.map(function (l) { return '<div class="' + (l.ok ? 'ok' : 'err') + '">' + esc(l.at.slice(11, 19)) + ' ' + (l.ok ? '✓' : '✗') + ' [' + esc(l.step) + '] ' + esc(l.message) + '</div>'; }).join('');
      var res = j.result || {};
      var line = jobBadge(j.status) + ' ' + esc((j.package || {}).id || '') + ' · 설치 전 ' + esc(res.installed_before || '미설치') + ' → 패키지 ' + esc(res.package_version || '') +
        (res.installed_after ? ' · 설치 후 ' + esc(res.installed_after) : '');
      if (res.compatibility) line += '<div>' + (res.compatibility.compatible ? badge('호환', 'ok') : badge(res.compatibility.code, 'bad')) + ' ' + esc(res.compatibility.checks.map(function (c) { return (c.ok ? '✓ ' : '✗ ') + c.detail; }).join(' · ')) + '</div>';
      if (j.error) line += '<div class="notice bad" id="job-error">' + esc(j.error.code + ': ' + j.error.message) + '</div>';
      $('job-status').innerHTML = line;
      $('job-status').setAttribute('data-status', j.status);
      if (j.status === 'queued' || j.status === 'running') { state.polling = setTimeout(function () { poll(id); }, 600); return; }
      updateButtons(); refreshLists();
      if (state.targetCheck[$('target').value]) checkTarget();
    }).catch(fail);
  }

  // wiring
  $('login-btn').addEventListener('click', function () { sessionStorage.setItem(KEY, $('token').value.trim()); init(); });
  $('token').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('login-btn').click(); });
  $('check-target').addEventListener('click', checkTarget);
  $('target').addEventListener('change', function () { renderSelected(); });
  $('save-target').addEventListener('click', function () {
    call('POST', '/api/relay/targets', { name: $('t-name').value.trim(), url: $('t-url').value.trim(), token: $('t-token').value })
      .then(function () { $('t-token').value = ''; return call('GET', '/api/relay/targets'); })
      .then(function (r) { renderTargets(r.targets); showError(''); }).catch(fail);
  });
  Array.prototype.forEach.call(document.querySelectorAll('.tabs button[data-mode]'), function (b) {
    b.addEventListener('click', function () {
      var m = b.getAttribute('data-mode');
      Array.prototype.forEach.call(document.querySelectorAll('.tabs button[data-mode]'), function (x) { x.classList.toggle('active', x === b); });
      $('mode-manual').hidden = m !== 'manual'; $('mode-path').hidden = m !== 'path';
    });
  });
  $('file').addEventListener('change', function () { uploadFile($('file').files[0]); });
  var dz = $('dropzone');
  dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('over'); });
  dz.addEventListener('dragleave', function () { dz.classList.remove('over'); });
  dz.addEventListener('drop', function (e) { e.preventDefault(); dz.classList.remove('over'); uploadFile(e.dataTransfer.files[0]); });
  $('path-preset').addEventListener('change', function () { if ($('path-preset').value) $('path-input').value = $('path-preset').value; });
  $('path-check').addEventListener('click', pathCheck);
  $('path-list').addEventListener('click', pathList);
  $('btn-check').addEventListener('click', function () { runJob('check'); });
  $('btn-deliver').addEventListener('click', function () { runJob('deliver'); });
  init();
})();
