async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, options);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || JSON.stringify(body);
    } catch { /* non-JSON error */ }
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return res;
}

const json = (body) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

export const api = {
  health: () => request('/health').then(r => r.json()),
  analyze: (file, standard, privacyMode) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('standard', standard);
    fd.append('privacy_mode', privacyMode);
    return request('/analyze', { method: 'POST', body: fd }).then(r => r.json());
  },
  reEvaluate: (metadata, standard, filename, baseline = null) =>
    request('/analyze/re-evaluate', json({ metadata, standard, filename, baseline })).then(r => r.json()),
  drift: (baseline, current) => request('/drift', json({ baseline, current })).then(r => r.json()),
  chat: (question, context, history) => request('/chat', json({ question, context, history })).then(r => r.json()),
  verify: (provenance, report) => request('/verify', json({ provenance, report })).then(r => r.json()),
  ledger: (limit = 20) => request(`/ledger?limit=${limit}`).then(r => r.json()),
  publicKey: () => request('/public-key').then(r => r.json()),
  sample: async (kind) => {
    const res = await request(`/sample-dataset?kind=${kind}&rows=800`);
    const blob = await res.blob();
    return new File([blob], `finaudit_sample_${kind}.csv`, { type: 'text/csv' });
  },
};
