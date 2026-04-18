async function loadJobs() {
  try {
    const resp = await fetch('/api/jobs');
    const { jobs } = await resp.json();
    renderJobs(jobs || []);
  } catch (e) {
    console.error('loadJobs', e);
  }
}

function renderJobs(jobs) {
  const tbody = document.getElementById('jobs-body');
  if (jobs.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:#475569;padding:32px 0;border:none">No jobs yet — start a crawl above.</td></tr>';
    return;
  }
  tbody.innerHTML = jobs.slice().reverse().map(j => {
    const seed = (j.seeds || []).map(s => `<div style="word-break:break-all;max-width:220px">${esc(s)}</div>`).join('');
    const ts = j.start_ts ? new Date(j.start_ts).toLocaleTimeString() : '—';
    const stopBtn = j.status === 'running'
      ? `<button class="btn btn-sm btn-danger" onclick="stopJob('${j.id}')">Stop</button> `
      : '';
    return `
      <tr>
        <td><strong>#${j.id}</strong></td>
        <td>${seed}</td>
        <td>${j.depth}</td>
        <td>${j.workers}</td>
        <td><span class="badge badge-${j.status}">${j.status}</span></td>
        <td style="white-space:nowrap">${ts}</td>
        <td style="white-space:nowrap">
          ${stopBtn}<a class="btn btn-sm btn-ghost" href="/status.html?job=${j.id}">View</a>
        </td>
      </tr>`;
  }).join('');
}

async function startCrawl() {
  const raw = document.getElementById('seeds').value.trim();
  if (!raw) { flash('Enter at least one seed URL.', 'error'); return; }
  const seeds = raw.split('\n').map(s => s.trim()).filter(Boolean);
  const body = {
    seeds,
    depth:     +document.getElementById('depth').value,
    workers:   +document.getElementById('workers').value,
    rate:      +document.getElementById('rate').value,
    queue_cap: +document.getElementById('qcap').value,
  };
  try {
    const resp = await fetch('/api/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (data.job_id) {
      flash(`Job #${data.job_id} started!`, 'success');
      loadJobs();
    }
  } catch (e) {
    flash('Failed: ' + e.message, 'error');
  }
}

async function stopJob(id) {
  try {
    await fetch(`/api/stop/${id}`, { method: 'POST' });
    await loadJobs();
  } catch (e) {
    console.error('stopJob', e);
  }
}

function flash(msg, type) {
  const el = document.getElementById('flash');
  el.innerHTML = `<div class="alert alert-${type}">${esc(msg)}</div>`;
  setTimeout(() => { el.innerHTML = ''; }, 4000);
}

function esc(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

loadJobs();
setInterval(loadJobs, 3000);
