/* HCP Provider frontend. Reads the static registry (hcp/v1/*.json) with
   relative URLs, so the same build works from any web server, a sub-path or
   GitHub Pages. No backend, no external resources. */
(function () {
  'use strict';
  var API = 'hcp/v1/';
  var state = { registry: null, protocol: null, modules: null, materials: null };
  var view = document.getElementById('view');

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function badge(t) { return '<span class="badge ' + esc(t) + '">' + esc(t) + '</span>'; }
  function bytes(n) { return n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
  function getJSON(path) {
    return fetch(path, { cache: 'no-store' }).then(function (r) {
      if (!r.ok) throw new Error(path + ': HTTP ' + r.status);
      return r.json();
    });
  }
  function showError(msg) { var e = document.getElementById('error'); e.hidden = !msg; e.textContent = msg || ''; }

  function renderHome() {
    var projects = state.registry.projects;
    var h = '<h1>등록된 프로젝트 및 서비스</h1>';
    h += '<div class="panel small muted">Provider: ' + esc(state.registry.provider) + ' · 프로젝트 ' + projects.length +
      ' · 패키지 ' + projects.reduce(function (a, p) { return a + p.releases.reduce(function (b, r) { return b + r.packages.length; }, 0); }, 0) + '</div>';
    h += '<div class="grid" id="projects">';
    projects.forEach(function (p) {
      var types = {};
      p.releases.forEach(function (r) { r.packages.forEach(function (k) { types[k.type] = 1; }); });
      h += '<div class="card project" data-id="' + esc(p.id) + '" tabindex="0">' +
        '<div class="row"><strong>' + esc(p.name) + '</strong><span class="badge neutral">' + esc(p.category) + '</span></div>' +
        '<div class="small muted">' + esc(p.id) + ' · 최신 ' + esc(p.latest) + ' · 릴리스 ' + p.releases.length + '</div>' +
        '<div class="small">' + esc(p.description) + '</div>' +
        '<div class="row">' + Object.keys(types).map(badge).join(' ') + '</div></div>';
    });
    h += '</div>';
    h += '<h2>Module Catalogue</h2>' + table(state.modules.modules, true);
    if (state.modules.embedded.length) {
      h += '<h3>서비스 내부 모듈</h3><div class="panel"><table><tr><th>서비스</th><th>서비스 버전</th><th>모듈</th><th>모듈 버전</th></tr>' +
        state.modules.embedded.map(function (m) { return '<tr><td>' + esc(m.service) + '</td><td>' + esc(m.service_version) + '</td><td>' + esc(m.id) + '</td><td>' + esc(m.version) + '</td></tr>'; }).join('') + '</table></div>';
    }
    h += '<h2>Material Catalogue</h2>' + table(state.materials.materials, true);
    view.innerHTML = h;
    Array.prototype.forEach.call(view.querySelectorAll('.project'), function (el) {
      el.addEventListener('click', function () { location.hash = '#/project/' + encodeURIComponent(el.getAttribute('data-id')); });
    });
  }

  function table(items, withId) {
    if (!items.length) return '<div class="panel muted small">없음</div>';
    return '<div class="panel"><table><tr>' + (withId ? '<th>ID</th>' : '') + '<th>유형</th><th>버전</th><th>요구 사항</th><th>크기</th><th></th></tr>' +
      items.map(function (i) {
        return '<tr>' + (withId ? '<td>' + esc(i.id) + '</td>' : '') + '<td>' + badge(i.type) + '</td><td>' + esc(i.version) + '</td><td class="small">' +
          (i.requires || []).map(function (r) { return esc(r.kind + ' ' + (r.service ? r.service + '/' : '') + r.id + ' ' + r.range); }).join('<br>') +
          '</td><td>' + bytes(i.size) + '</td><td><a class="btn secondary" href="#/package/' + encodeURIComponent(i.id) + '/' + encodeURIComponent(i.version) + '/' + i.type + '">상세</a></td></tr>';
      }).join('') + '</table></div>';
  }

  function findPkg(id, version, type) {
    var hit = null;
    state.registry.projects.forEach(function (p) { p.releases.forEach(function (r) { r.packages.forEach(function (k) {
      if (k.id === id && k.version === version && k.type === type) hit = k;
    }); }); });
    return hit;
  }

  function renderProject(id) {
    var p = state.registry.projects.filter(function (x) { return x.id === id; })[0];
    if (!p) { view.innerHTML = '<p>프로젝트를 찾을 수 없습니다: ' + esc(id) + '</p><a href="#/">목록</a>'; return; }
    var h = '<p><a href="#/">← 프로젝트 목록</a></p><h1>' + esc(p.name) + ' <span class="badge neutral">' + esc(p.category) + '</span></h1>' +
      '<div class="panel small">' + esc(p.description) + '<br><span class="muted">ID ' + esc(p.id) + ' · 최신 버전 ' + esc(p.latest) + '</span></div><h2>릴리스 버전</h2>';
    p.releases.forEach(function (r) {
      h += '<div class="panel release" data-version="' + esc(r.version) + '"><h3>' + esc(r.version) + '</h3><table><tr><th>유형</th><th>파일</th><th>크기</th><th>Patch Base</th><th></th></tr>' +
        r.packages.map(function (k) {
          return '<tr><td>' + badge(k.type) + '</td><td class="small">' + k.file_count + ' 파일' + (k.delete_count ? ', 삭제 ' + k.delete_count : '') + '</td><td>' + bytes(k.size) +
            '</td><td>' + esc(k.patch_base || '') + '</td><td class="row"><a class="btn secondary" href="#/package/' + encodeURIComponent(k.id) + '/' + encodeURIComponent(k.version) + '/' + k.type + '">상세 · Manifest</a>' +
            '<a class="btn download" href="' + esc(k.artifact) + '" download>다운로드</a></td></tr>';
        }).join('') + '</table></div>';
    });
    view.innerHTML = h;
  }

  function renderPackage(id, version, type) {
    var k = findPkg(id, version, type);
    if (!k) { view.innerHTML = '<p>패키지를 찾을 수 없습니다.</p><a href="#/">목록</a>'; return; }
    var h = '<p><a href="#/project/' + encodeURIComponent(k.id) + '">← ' + esc(k.name) + '</a></p>' +
      '<h1>' + esc(k.name) + ' ' + esc(k.version) + ' ' + badge(k.type) + '</h1><div class="cols"><div class="panel"><table>' +
      row('Package ID', k.id) + row('Package Type', k.type) + row('Package Version', k.version) + row('Protocol', 'HCP ' + k.hcp_version) +
      row('Supported Range', k.supported_range || '—') + row('Patch Base', k.patch_base || '—') +
      row('Modules', (k.modules || []).map(function (m) { return m.id + ' ' + m.version; }).join(', ') || '—') +
      row('Requires', (k.requires || []).map(function (r) { return r.kind + ' ' + (r.service ? r.service + '/' : '') + r.id + ' ' + r.range; }).join(', ') || '—') +
      row('Files', k.file_count + (k.delete_count ? ' (+' + k.delete_count + ' 삭제)' : '')) + row('Size', bytes(k.size)) +
      row('SHA-256', '<code>' + esc(k.sha256) + '</code>', true) + row('Origin', (k.origin.provider || '') + ' ' + (k.origin.source || ''), false) +
      '</table><p class="row"><a class="btn download" href="' + esc(k.artifact) + '" download>패키지 다운로드</a>' +
      '<a class="btn secondary" href="' + esc(k.artifact) + '.sha256" download>SHA-256</a>' +
      '<a class="btn secondary" href="' + esc(k.manifest) + '" target="_blank">Manifest JSON</a></p></div>' +
      '<div class="panel"><h3>Manifest</h3><pre id="manifest">불러오는 중…</pre></div></div>';
    view.innerHTML = h;
    getJSON(k.manifest).then(function (m) { document.getElementById('manifest').textContent = JSON.stringify(m, null, 2); })
      .catch(function (e) { document.getElementById('manifest').textContent = String(e); });
  }
  function row(k, v, raw) { return '<tr><th>' + esc(k) + '</th><td>' + (raw ? v : esc(v)) + '</td></tr>'; }

  function route() {
    showError('');
    var parts = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
    if (parts[0] === 'project' && parts[1]) return renderProject(parts[1]);
    if (parts[0] === 'package' && parts[3]) return renderPackage(parts[1], parts[2], parts[3]);
    renderHome();
  }

  Promise.all([getJSON(API + 'protocol.json'), getJSON(API + 'registry.json'), getJSON(API + 'modules.json'), getJSON(API + 'materials.json')])
    .then(function (r) {
      state.protocol = r[0]; state.registry = r[1]; state.modules = r[2]; state.materials = r[3];
      document.getElementById('proto').textContent = r[0].protocol + ' ' + r[0].version + ' · ' + r[0].name;
      window.addEventListener('hashchange', route);
      route();
      document.body.setAttribute('data-ready', '1');
    })
    .catch(function (e) { showError('레지스트리를 불러오지 못했습니다: ' + e.message); document.body.setAttribute('data-ready', 'error'); });
})();
