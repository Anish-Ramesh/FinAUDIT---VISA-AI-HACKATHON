// Per-browser conveniences only (theme, recent audits). The stored audit
// history contains metadata projections and scores — never raw records.
const KEY = 'finaudit.history.v2';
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
    date: report.provenance?.timestamp || new Date().toISOString(),
    standard: report.standard,
    score: report.scores?.health_score,
    opinion: report.opinion,
    rows: report.metadata?.total_rows,
    columns: report.metadata?.total_columns,
    metadata: report.metadata,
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
