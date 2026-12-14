async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, options);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail?.message || body.detail || JSON.stringify(body);
    } catch { /* non-JSON error */ }
    const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
    err.status = res.status;
    throw err;
  }
  return res;
}

const json = (body) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

// Short-lived memo for read-only GETs so switching tabs re-uses what was just fetched.
const memo = new Map();
const TTL_MS = 30000;
const get = (path, { fresh = false } = {}) => {
  const hit = memo.get(path);
  if (!fresh && hit && Date.now() - hit.at < TTL_MS) return hit.promise;
  const promise = request(path).then(r => r.json());
  memo.set(path, { at: Date.now(), promise });
  promise.catch(() => memo.delete(path));
  return promise;
};
export const clearApiCache = () => memo.clear();
const runCache = new Map();
const post = (path, body) => request(path, json(body)).then(r => r.json());

export const api = {
  health: () => get('/health'),
  analyze: (file, standard, privacyMode, referenceChecks) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('standard', standard);
    fd.append('privacy_mode', privacyMode);
    fd.append('reference_checks', referenceChecks ? 'true' : 'false');
    return request('/analyze', { method: 'POST', body: fd }).then(r => r.json());
  },
  // Every call that re-uses client-held context sends the signed provenance; the server refuses edited context.
  reEvaluate: (report, standard, extra = {}) => post('/analyze/re-evaluate', {
    metadata: report.metadata, standard, filename: report.filename, dataset_key: report.dataset_key,
    provenance: report.provenance, aliases: extra.aliases ?? report.aliases ?? null,
    baseline_fingerprint: extra.baselineFingerprint ?? null,
    record: extra.record ?? true, market_context: report.market_context ?? null,
  }),
  reopen: (entry) => post('/analyze/re-evaluate', {
    metadata: entry.metadata, standard: entry.standard, filename: entry.filename,
    dataset_key: entry.dataset_key, provenance: entry.provenance, aliases: entry.aliases ?? null, record: false,
  }),
  historyRuns: (f = {}) => {
    const qs = new URLSearchParams();
    Object.entries(f).forEach(([k, v]) => { if (v !== '' && v !== null && v !== undefined && v !== false) qs.set(k, v); });
    return get(`/history/runs?${qs}`, { fresh: true });
  },
  // Stored audits never change: keep them for the session so History opens instantly.
  historyRun: (id) => {
    if (!runCache.has(id)) {
      const p = request(`/history/run/${id}`).then(r => r.json());
      runCache.set(id, p);
      p.catch(() => runCache.delete(id));
    }
    return runCache.get(id);
  },
  // The stored report plus the same profile's reports under the other standards.
  historyBundle: async (id) => {
    const hit = await api.historyRun(id);
    if (!hit.report) return { report: await api.reopen(hit), siblings: {} };
    const sib = await Promise.all(Object.entries(hit.siblings || {})
      .map(([std, sid]) => api.historyRun(sid).then(s => [std, s.report]).catch(() => [std, null])));
    return { report: hit.report, siblings: Object.fromEntries(sib.filter(([, r]) => r)) };
  },
  suggestMappings: (report) => post('/mapping/suggest', {
    metadata: report.metadata, provenance: report.provenance, column_map: report.column_map,
  }),
  drift: (baseline, current) => post('/drift', { baseline, current }),
  history: (dataset) => get(`/history?dataset=${encodeURIComponent(dataset)}`, { fresh: true }),
  chat: (question, report, history) => post('/chat', {
    question, history, provenance: report.provenance,
    context: { standard: report.standard, scores: report.scores, metadata: report.metadata, analysis: report.analysis },
  }),
  verify: (provenance, report) => post('/verify', { provenance, report }),
  verifySample: () => get('/verify/sample'),
  ledger: (limit = 20) => get(`/ledger?limit=${limit}`, { fresh: true }),
  ledgerEntry: (fp) => get(`/ledger/${encodeURIComponent(fp)}`),
  publicKey: () => get('/attestation/public-key'),
  regulations: (q) => get(`/regulations${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  referenceStatus: () => get('/reference/status'),
  fx: (symbols) => get(`/reference/fx?base=USD&symbols=${encodeURIComponent(symbols.join(','))}`),
  company: (symbol) => get(`/reference/company?symbol=${encodeURIComponent(symbol)}`),
  lei: (lei) => get(`/reference/lei?lei=${encodeURIComponent(lei)}`),
  sample: async (kind) => {
    const res = await request(`/sample-dataset?kind=${kind}&rows=800`);
    const blob = await res.blob();
    const name = kind === 'risky' ? 'dataset2_risky_payments.csv' : 'dataset1_clean_payments.csv';
    return new File([blob], name, { type: 'text/csv' });
  },
};
