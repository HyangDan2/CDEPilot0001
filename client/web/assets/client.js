/* HCP Client frontend: installed services, versions, modules, deployment
   history, validation results, errors and recovery. Talks only to its own
   backend (same origin). No external resources. */
(function () {
  'use strict';
  var KEY = 'hcp-client-token';
  var tab = 'installed';
  var data = {};
  var $ = function (id) { return document.getElementById(id); };
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function badge(text, cls) { return '<span class="badge ' + esc(cls || text) + '">' + esc(text) + '</span>'; }
  function statusBadge(s) { return badge(s, { succeeded: 'ok', rejected: 'bad', failed: 'bad', running: 'run' }[s] || 'neutral'); }
  function token() { return sessionStorage.getItem(KEY) || ''; }
  function api(path) {
    return fetch(path, { headers: { Authorization: 'Bearer ' + token() }, cache: 'no-store' }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (body) {
        if (r.status === 401) { var e = new Error('unauthorized'); e.auth = true; throw e; }
        if (!r.ok) throw new Error((body.error && (body.error.code + ': ' + body.error.message)) || ('HTTP ' + r.status));
        return body;
      });
    });
  }
  function showError(m) { $('error').hidden = !m; $('error').textContent = m || ''; }

  function load() {
    showError('');
    return Promise.all([api('/api/client/overview'), api('/hcp/v1/deployments?limit=100'), api('/api/client/uploads?limit=100')])
      .then(function (r) {
        data.overview = r[0]; data.deployments = r[1].deployments; data.uploads = r[2].uploads;
        $('instance').textContent = r[0].instance;
        $('proto').textContent = r[0].protocol.protocol + ' ' + r[0].protocol.version + ' (지원 ' + r[0].protocol.supported_versions.join(', ') + ')';
        $('login').hidden = true; $('app').hidden = false;
        render();
        document.body.setAttribute('data-ready', '1');
      })
      .catch(function (e) {
        if (e.auth) { $('app').hidden = true; $('login').hidden = false; $('login-error').hidden = !token(); $('login-error').textContent = '토큰이 올바르지 않습니다.'; document.body.setAttribute('data-ready', 'login'); return; }
        showError(e.message);
      });
  }

  function render() {
    Array.prototype.forEach.call(document.querySelectorAll('.tabs button[data-tab]'), function (b) { b.classList.toggle('active', b.getAttribute('data-tab') === tab); });
    if (tab === 'installed') renderInstalled();
    else if (tab === 'deployments') renderDeployments();
    else renderUploads();
  }

  function history(h) { return (h || []).map(function (x) { return esc(x.version) + ' (' + esc(x.type) + ')'; }).join(' → '); }

  function renderInstalled() {
    var o = data.overview, h = '';
    h += '<div class="panel small">서비스 ' + o.counts.services + ' · 독립 모듈 ' + o.counts.modules + ' · Material ' + o.counts.materials +
      ' · 배포 ' + o.deployments.total + ' (성공 ' + o.deployments.succeeded + ', 거부 ' + o.deployments.rejected + ', 실패 ' + o.deployments.failed + ')</div>';
    h += '<h2>설치된 프로젝트 및 서비스</h2>';
    if (!o.services.length) h += '<div class="panel muted">설치된 서비스가 없습니다.</div>';
    o.services.forEach(function (s) {
      var mods = Object.keys(s.modules || {}).sort().map(function (k) {
        var attached = (s.attached_modules || {})[k];
        return '<tr><td>' + esc(k) + '</td><td>' + esc(s.modules[k]) + '</td><td>' + (attached ? '독립 모듈 (' + esc(attached.path) + ')' : '내부 모듈') + '</td></tr>';
      }).join('');
      h += '<div class="panel service" data-id="' + esc(s.id) + '"><div class="row"><h3>' + esc(s.name || s.id) + '</h3>' + badge('v' + s.version, 'initial') +
        badge('HCP ' + s.hcp_version, 'neutral') + '<span class="spacer"></span><a class="btn" href="/apps/' + encodeURIComponent(s.id) + '/" target="_blank">서비스 열기</a></div>' +
        '<table><tr><th>패키지 버전</th><td>' + esc(s.version) + '</td></tr><tr><th>설치 시각</th><td>' + esc(s.installed_at) + '</td></tr>' +
        '<tr><th>버전 이력</th><td>' + history(s.history) + '</td></tr><tr><th>SHA-256</th><td><code>' + esc(s.package_sha256) + '</code></td></tr></table>' +
        '<h3>모듈 버전</h3><table><tr><th>모듈</th><th>버전</th><th>구분</th></tr>' + (mods || '<tr><td colspan=3 class="muted">없음</td></tr>') + '</table></div>';
    });
    h += '<h2>독립 모듈</h2>' + simpleTable(o.modules, false);
    h += '<h2>Material</h2>' + simpleTable(o.materials, true);
    $('view').innerHTML = h;
  }
  function simpleTable(items, isMaterial) {
    if (!items.length) return '<div class="panel muted small">없음</div>';
    return '<div class="panel"><table><tr><th>ID</th><th>버전</th>' + (isMaterial ? '<th>종류</th>' : '') + '<th>요구 사항</th><th>이력</th><th></th></tr>' +
      items.map(function (i) {
        return '<tr class="' + (isMaterial ? 'material' : 'module') + '" data-id="' + esc(i.id) + '"><td>' + esc(i.name || i.id) + '<br><span class="small muted">' + esc(i.id) + '</span></td><td>' + esc(i.version) + '</td>' +
          (isMaterial ? '<td>' + esc(i.kind || '') + '</td>' : '') + '<td class="small">' + (i.requires || []).map(function (r) { return esc(r.kind + ' ' + (r.service ? r.service + '/' : '') + r.id + ' ' + r.range); }).join('<br>') +
          '</td><td class="small">' + history(i.history) + '</td><td>' + (isMaterial ? '<a class="btn secondary" href="/materials/' + encodeURIComponent(i.id) + '/" target="_blank">열기</a>' : '') + '</td></tr>';
      }).join('') + '</table></div>';
  }

  function renderDeployments() {
    var deps = data.deployments, h = '<h2>배포 이력</h2>';
    if (!deps.length) { $('view').innerHTML = h + '<div class="panel muted">배포 기록이 없습니다.</div>'; return; }
    h += '<div class="panel"><table id="dep-table"><tr><th>시작</th><th>패키지</th><th>요청/결정</th><th>상태</th><th>결과 / 오류</th></tr>' + deps.map(function (d) {
      var p = d.package || {};
      var res = d.result ? esc(d.result.action + ' → ' + d.result.version + (d.result.previous_version ? ' (이전 ' + d.result.previous_version + ')' : '')) : '';
      var err = d.error ? '<span class="badge bad">' + esc(d.error.code) + '</span> ' + esc(d.error.message) : '';
      return '<tr class="dep" data-id="' + esc(d.deployment_id) + '" data-status="' + esc(d.status) + '"><td class="small">' + esc(d.started_at) + '</td><td>' + esc(p.id || '?') + ' ' + esc(p.version || '') + ' ' + (p.type ? badge(p.type) : '') +
        '</td><td class="small">' + esc(d.requested_action) + ' / ' + esc(d.action || '-') + '</td><td>' + statusBadge(d.status) + (d.recovered ? ' ' + badge('복구됨', 'run') : '') +
        '</td><td class="small">' + res + err + '<details><summary>단계</summary>' + d.steps.map(function (s) { return (s.ok ? '✓ ' : '✗ ') + esc(s.step) + ': ' + esc(s.detail); }).join('<br>') +
        (d.compatibility ? '<br><b>호환성</b><br>' + d.compatibility.checks.map(function (c) { return (c.ok ? '✓ ' : '✗ ') + esc(c.check) + ': ' + esc(c.detail); }).join('<br>') : '') + '</details></td></tr>';
    }).join('') + '</table></div>';
    $('view').innerHTML = h;
  }

  function renderUploads() {
    var ups = data.uploads, h = '<h2>수신 패키지 및 검증 결과</h2>';
    if (!ups.length) { $('view').innerHTML = h + '<div class="panel muted">수신한 패키지가 없습니다.</div>'; return; }
    h += '<div class="panel"><table><tr><th>수신</th><th>파일</th><th>패키지</th><th>검증</th><th>SHA-256</th></tr>' + ups.map(function (u) {
      var p = u.package || {};
      return '<tr class="upload" data-ok="' + (u.validation.ok ? '1' : '0') + '"><td class="small">' + esc(u.received_at) + '</td><td class="small">' + esc(u.original_name) + '</td><td>' + esc(p.id || '?') + ' ' + esc(p.version || '') + ' ' + (p.type ? badge(p.type) : '') +
        '</td><td>' + (u.validation.ok ? badge('PASS', 'ok') : badge(u.validation.code, 'bad') + '<div class="small">' + esc(u.validation.errors.join('; ')) + '</div>') +
        '</td><td class="small"><code>' + esc((u.sha256 || '').slice(0, 16)) + '…</code></td></tr>';
    }).join('') + '</table></div>';
    $('view').innerHTML = h;
  }

  Array.prototype.forEach.call(document.querySelectorAll('.tabs button[data-tab]'), function (b) {
    b.addEventListener('click', function () { tab = b.getAttribute('data-tab'); render(); });
  });
  $('refresh').addEventListener('click', load);
  $('logout').addEventListener('click', function () { sessionStorage.removeItem(KEY); load(); });
  $('login-btn').addEventListener('click', function () { sessionStorage.setItem(KEY, $('token').value.trim()); load(); });
  $('token').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('login-btn').click(); });
  load();
})();
