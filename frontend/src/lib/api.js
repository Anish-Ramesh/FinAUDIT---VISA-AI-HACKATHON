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

const get = (path) => request(path).then(r => r.json());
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
  }),
  reopen: (entry) => post('/analyze/re-evaluate', {
    metadata: entry.metadata, standard: entry.standard, filename: entry.filename,
    provenance: entry.provenance, aliases: entry.aliases ?? null,
  }),
  suggestMappings: (report) => post('/mapping/suggest', {
    metadata: report.metadata, provenance: report.provenance, column_map: report.column_map,
  }),
  drift: (baseline, current) => post('/drift', { baseline, current }),
  history: (dataset) => get(`/history?dataset=${encodeURIComponent(dataset)}`),
  chat: (question, report, history) => post('/chat', {
    question, history, provenance: report.provenance,
    context: { standard: report.standard, scores: report.scores, metadata: report.metadata, analysis: report.analysis },
  }),
  verify: (provenance, report) => post('/verify', { provenance, report }),
  ledger: (limit = 20) => get(`/ledger?limit=${limit}`),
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
    return new File([blob], `finaudit_sample_${kind}.csv`, { type: 'text/csv' });
  },
};
