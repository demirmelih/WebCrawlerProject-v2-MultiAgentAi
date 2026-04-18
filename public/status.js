let currentJob = null;
let currentJobMeta = null;   // full job object (includes queue_cap)
let logCursor = 0;
let pollTimer = null;

async function loadJobOptions() {
  try {
    const { jobs } = await (await fetch('/api/jobs')).json();
    const sel = document.getElementById('job-select');
    const prev = sel.value;
    sel.innerHTML = '<option value="">— select a job —</option>';
    for (const j of (jobs || [])) {
      const opt = document.createElement('option');
      opt.value = j.id;
      opt.textContent = `#${j.id}  ${(j.seeds||[])[0]||''}  [${j.status}]`;
      sel.appendChild(opt);
    }
    // Restore previous selection or use URL param
    const param = new URLSearchParams(location.search).get('job');
    if (param && !currentJob) {
      sel.value = param;
      onJobChange();
    } else if (prev) {
      sel.value = prev;
    }
  } catch (e) { /* network */ }
}

function onJobChange() {
  const sel = document.getElementById('job-select');
  const jid = sel.value;
  if (jid === currentJob) return;
  currentJob = jid || null;
  currentJobMeta = null;
  logCursor = 0;
  clearInterval(pollTimer);
  pollTimer = null;
  const term = document.getElementById('log-term');
  term.innerHTML = currentJob
    ? '<div class="log-line" style="color:#475569">Connecting…</div>'
    : '<div class="log-line" style="color:#475569">Select a job above to stream logs…</div>';
  // Hide stop button until we know job status
  document.getElementById('stop-btn').style.display = 'none';
  if (currentJob) {
    poll();
    pollTimer = setInterval(poll, 1000);
  }
}

async function stopCurrentJob() {
  if (!currentJob) return;
  try {
    await fetch(`/api/stop/${currentJob}`, { method: 'POST' });
    // Immediately reflect interrupted status
    set('s-status', 'interrupted');
    document.getElementById('stop-btn').style.display = 'none';
    // Refresh job list so the dropdown label also updates
    await loadJobOptions();
  } catch (e) {
    console.error('stopCurrentJob', e);
  }
}

async function poll() {
  if (!currentJob) return;
  try {
    const resp = await fetch(`/api/job/${currentJob}?last_log_idx=${logCursor}`);
    if (!resp.ok) return;
    const data = await resp.json();
    // Keep a reference to the full job metadata (contains queue_cap)
    if (data.queue_cap != null) currentJobMeta = data;
    updateStats(data);
    appendLogs(data.new_logs || []);
    logCursor = data.log_cursor ?? logCursor;
    // Show/hide stop button based on live status
    const stopBtn = document.getElementById('stop-btn');
    if (data.status === 'running') {
      stopBtn.style.display = '';
    } else {
      stopBtn.style.display = 'none';
    }
  } catch (e) { /* network hiccup */ }
}

function updateStats(d) {
  const s = d.stats || {};
  set('s-processed', s.processed);
  set('s-errors',    s.errors);
  set('s-queue',     s.queue_size);
  set('s-workers',   s.active_workers);
  set('s-visited',   s.visited);
  set('s-indexed',   s.indexed != null ? s.indexed : (s.processed != null ? s.processed : null));
  set('s-status',    d.status);

  const dot = document.getElementById('bp-dot');
  const lbl = document.getElementById('bp-label');
  // Use dynamic queue capacity from job metadata if available; fall back to 500
  const cap = (currentJobMeta && currentJobMeta.queue_cap) || (d.queue_cap) || 500;
  const ratio = (s.queue_size || 0) / cap;
  dot.className = ratio > 0.9 ? 'saturated' : ratio > 0.6 ? 'pressured' : '';
  lbl.textContent = ratio > 0.9 ? 'Saturated' : ratio > 0.6 ? 'Pressured' : 'OK';
}

function set(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val != null ? val : '—';
}

function appendLogs(lines) {
  if (!lines.length) return;
  const term = document.getElementById('log-term');
  // Remove placeholder
  const ph = term.querySelector('[style*="color:#475569"]');
  if (ph) ph.remove();
  for (const line of lines) {
    const div = document.createElement('div');
    div.className = 'log-line' + (line.match(/error|Error|HTTP [45]/i) ? ' log-error' : '');
    div.textContent = line;
    term.appendChild(div);
  }
  term.scrollTop = term.scrollHeight;
  // Trim to 1000 visible lines to avoid memory bloat
  while (term.children.length > 1000) term.removeChild(term.firstChild);
}

loadJobOptions();
setInterval(loadJobOptions, 4000);
