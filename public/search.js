let debounce = null;

document.getElementById('q').addEventListener('input', function () {
  clearTimeout(debounce);
  const q = this.value.trim();
  if (!q) { reset(); return; }
  debounce = setTimeout(() => doSearch(q), 280);
});

document.getElementById('q').addEventListener('keydown', function (e) {
  if (e.key === 'Enter') {
    clearTimeout(debounce);
    const q = this.value.trim();
    if (q) doSearch(q);
  }
});

function reset() {
  document.getElementById('info').textContent = '';
  document.getElementById('results').innerHTML =
    '<div class="empty-state"><div class="icon">🔍</div><div>Type a query above to search the index</div></div>';
}

async function doSearch(q) {
  document.getElementById('info').textContent = 'Searching…';
  try {
    const resp = await fetch('/api/search?q=' + encodeURIComponent(q));
    const data = await resp.json();
    render(data.results || [], q);
  } catch (e) {
    document.getElementById('info').textContent = 'Search error: ' + e.message;
  }
}

function render(results, q) {
  const info = document.getElementById('info');
  const box  = document.getElementById('results');
  if (!results.length) {
    info.textContent = `No results for "${q}"`;
    box.innerHTML = '<div class="empty-state"><div class="icon">🕳️</div><div>No pages match this query</div></div>';
    return;
  }
  info.textContent = `${results.length} result${results.length === 1 ? '' : 's'} for "${q}"`;
  box.innerHTML = results.map(r => `
    <div class="result-item">
      <div class="result-title">${esc(r.title || '(no title)')}</div>
      <a class="result-url" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${esc(r.url)}</a>
      <div class="result-meta">
        <span>Origin: <span style="color:#94a3b8">${esc(r.origin || '')}</span></span>
        <span>Depth: ${r.depth}</span>
        <span>Score: ${r.score}</span>
      </div>
    </div>`).join('');
}

function esc(s) {
  return String(s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
