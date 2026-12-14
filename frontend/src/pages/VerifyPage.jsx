import { useEffect, useState } from 'react';
import Icon from '../components/Icon';
import { api } from '../lib/api';
import { verifyInBrowser } from '../lib/verify';
import { timeAgo } from '../lib/format';

function CheckList({ title, result }) {
  if (!result) return null;
  return (
    <div className={`callout ${result.valid ? 'callout-pass' : 'callout-fail'}`} style={{ display: 'block' }}>
      <div style={{ fontWeight: 700, marginBottom: 6 }}>{title}: {result.valid ? 'valid' : 'NOT valid'}</div>
      {result.checks.map((c, i) => (
        <div key={i} className="row" style={{ gap: 8, fontSize: 12.5, alignItems: 'flex-start' }}>
          <Icon name={c.ok ? 'check' : c.informational ? 'info' : 'x'} size={14}
            style={{ color: c.ok ? 'var(--pass)' : c.informational ? 'var(--na)' : 'var(--fail)', marginTop: 2 }} />
          <span>{c.detail}</span>
        </div>
      ))}
    </div>
  );
}

// Public verification portal: anyone holding a FinAUDIT report (or the QR code on its PDF) can check it here.
const VerifyPage = ({ fingerprint, onBack }) => {
  const [fp, setFp] = useState(fingerprint || '');
  const [lookup, setLookup] = useState(null);
  const [browser, setBrowser] = useState(null);
  const [server, setServer] = useState(null);
  const [key, setKey] = useState(null);
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => { api.publicKey().then(setKey).catch(() => setKey(null)); }, []);
  useEffect(() => {
    if (fingerprint) api.ledgerEntry(fingerprint).then(setLookup).catch(e => setError(e.message));
  }, [fingerprint]);

  const [loading, setLoading] = useState(null);

  const check = async (obj) => {
    setError(null); setBrowser(null); setServer(null); setLookup(null);
    try {
      if (!obj.provenance) throw new Error('This file has no provenance block');
      setSummary({ filename: obj.filename, standard: obj.standard, score: obj.scores?.health_score, opinion: obj.opinion });
      setFp(obj.provenance.fingerprint);
      const pk = key || await api.publicKey();
      setBrowser(await verifyInBrowser(obj.provenance, pk.public_key_pem, pk.salt_length || 222));
      setServer(await api.verify(obj.provenance, obj.scores ? obj : null));
      setLookup(await api.ledgerEntry(obj.provenance.fingerprint));
    } catch (err) {
      setError(err.message);
    }
  };

  const onFile = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try { await check(JSON.parse(await f.text())); } catch (err) { setError(err.message); }
  };

  const loadSample = async (which) => {
    setLoading(which);
    try { await check((await api.verifySample())[which]); } catch (err) { setError(err.message); }
    setLoading(null);
  };

  const downloadSample = async () => {
    const obj = (await api.verifySample()).genuine;
    const url = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' }));
    const link = Object.assign(document.createElement('a'), { href: url, download: 'finaudit_sample_signed_report.json' });
    link.click(); URL.revokeObjectURL(url);
  };

  return (
    <div className="stack fade-in" style={{ gap: 18, maxWidth: 920 }}>
      <div className="between">
        <div>
          <div className="eyebrow">Attestation verification</div>
          <h1 style={{ fontSize: 26, marginTop: 4 }}>Verify a FinAUDIT report</h1>
          <p className="muted" style={{ marginTop: 6 }}>
            The signature is checked twice: in your browser with WebCrypto against the published key, and by the
            service, which also rebuilds the attested record from the report body.
          </p>
        </div>
        <button className="btn" onClick={onBack}>← Back</button>
      </div>

      <div className="grid g-2">
        <div className="card stack" style={{ gap: 12 }}>
          <div className="card-t">1. Signed report file</div>
          <label className="drop" style={{ padding: 28 }}>
            <input type="file" accept=".json,application/json" onChange={onFile} />
            <div className="drop-icon"><Icon name="file" size={22} /></div>
            <div style={{ fontWeight: 700 }}>Drop the signed JSON exported from FinAUDIT</div>
          </label>
          <div className="faint" style={{ fontSize: 11.5, fontWeight: 600, letterSpacing: '.06em', textTransform: 'uppercase' }}>
            No report handy? Try a sample
          </div>
          <div className="grid g-2" style={{ gap: 10 }}>
            <button className="btn sample-card" disabled={!!loading} onClick={() => loadSample('genuine')}>
              <b>{loading === 'genuine' ? 'Loading…' : 'Sample A — Genuine report'}</b>
              <span>Dataset 1 audited under PCI DSS and signed. Expected: every check valid.</span>
            </button>
            <button className="btn sample-card" disabled={!!loading} onClick={() => loadSample('tampered')}>
              <b>{loading === 'tampered' ? 'Loading…' : 'Sample B — Tampered report'}</b>
              <span>Same report with the score edited to 99.5 after signing. Expected: NOT valid.</span>
            </button>
          </div>
          <button className="btn btn-ghost" style={{ alignSelf: 'flex-start', fontSize: 12.5 }} onClick={downloadSample}>
            <Icon name="download" /> Download sample signed JSON
          </button>
          {summary && (
            <div className="row-wrap" style={{ fontSize: 13 }}>
              <span className="chip chip-outline">{summary.filename}</span>
              <span className="chip chip-outline">{summary.standard}</span>
              <span className="chip chip-brand">{summary.score}/100 · {summary.opinion}</span>
            </div>
          )}
        </div>
        <div className="card stack" style={{ gap: 12 }}>
          <div className="card-t">2. Ledger lookup by fingerprint</div>
          <input className="input mono" value={fp} onChange={e => setFp(e.target.value.trim())} placeholder="SHA-256 fingerprint (from the PDF QR code)" />
          <button className="btn" disabled={!fp} onClick={() => api.ledgerEntry(fp).then(setLookup).catch(e => setError(e.message))}>
            <Icon name="link" /> Look up in the audit ledger
          </button>
          {lookup && (
            <div className={`callout ${lookup.found ? 'callout-pass' : 'callout-warn'}`} style={{ display: 'block', fontSize: 12.5 }}>
              {lookup.found
                ? <>Found as ledger entry <b>#{lookup.entry.seq}</b> ({lookup.entry.standard}, {timeAgo(lookup.entry.timestamp)}). Chain {lookup.integrity.valid ? 'intact' : 'BROKEN'}.</>
                : 'Not in this instance\'s ledger (issued elsewhere or before a restart).'}
            </div>
          )}
        </div>
      </div>

      {error && <div className="callout callout-fail"><Icon name="alert" /> {error}</div>}
      <CheckList title="In-browser check (WebCrypto)" result={browser} />
      <CheckList title="Service check (record + body)" result={server} />

      <div className="card">
        <div className="card-h"><span className="card-t">Published verification key</span>
          {key && <span className="chip chip-mono chip-outline">key {key.key_id}</span>}</div>
        <pre className="mono" style={{ margin: 0, fontSize: 10.5, maxHeight: 110, overflow: 'auto', background: 'var(--bg-sunken)', padding: 10, borderRadius: 8 }}>
          {key?.public_key_pem || 'Unavailable'}
        </pre>
        <p className="faint" style={{ fontSize: 11.5, marginTop: 8 }}>RSA-PSS · SHA-256 · salt length {key?.salt_length ?? 222} · payload "timestamp|fingerprint".</p>
      </div>
    </div>
  );
};

export default VerifyPage;
