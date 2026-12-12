// Per-browser conveniences only (theme, recent audits). The stored audit
// history contains metadata projections, scores and the signed provenance —
// never raw records. Provenance is kept so a reopened audit can prove to the
// server that its metadata is exactly what was signed.
const KEY = 'finaudit.history.v3';
const MAX = 8;

export function loadHistory() {
  try {
    return JSON.parse(localStorage.getItem(KEY) || '[]');
  } catch {
    return [];
  }
}

export function saveToHistory(report) {
  const entry = {
    id: report.provenance?.fingerprint || String(Date.now()),
    filename: report.filename,
    dataset_key: report.dataset_key,
    date: report.provenance?.timestamp || new Date().toISOString(),
    standard: report.standard,
    score: report.scores?.health_score,
    opinion: report.opinion,
    rows: report.metadata?.total_rows,
    columns: report.metadata?.total_columns,
    metadata: report.metadata,
    aliases: report.aliases || null,
    provenance: report.provenance,
  };
  const list = [entry, ...loadHistory().filter(h => h.id !== entry.id)].slice(0, MAX);
  try {
    localStorage.setItem(KEY, JSON.stringify(list));
  } catch {
    try { localStorage.setItem(KEY, JSON.stringify(list.slice(0, 3))); } catch { /* storage unavailable */ }
  }
  return list;
}

export function clearHistory() {
  try { localStorage.removeItem(KEY); } catch { /* ignore */ }
  return [];
}

export function loadTheme() {
  try { return localStorage.getItem('finaudit.theme') || 'system'; } catch { return 'system'; }
}

export function saveTheme(t) {
  try { localStorage.setItem('finaudit.theme', t); } catch { /* ignore */ }
}
