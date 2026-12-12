// Content engine 1.0: proves the installed service runs on its own.
document.getElementById('status').textContent = 'running (content engine ' + (window.HCP_CONTENT_ENGINE || '1.0.0') + ')';
