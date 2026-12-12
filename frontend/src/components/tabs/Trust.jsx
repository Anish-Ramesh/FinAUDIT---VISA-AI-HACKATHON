import { useEffect, useState } from 'react';
import Icon from '../Icon';
import { api } from '../../lib/api';
import { timeAgo } from '../../lib/format';
import { verifyInBrowser } from '../../lib/verify';

function Checks({ result, title }) {
  if (!result) return null;
  return (
    <div className={`callout ${result.valid ? 'callout-pass' : 'callout-fail'}`} style={{ display: 'block', marginTop: 12 }}>
      <div style={{ fontWeight: 700, marginBottom: 6 }}>{title ? `${title}: ` : ''}{result.valid ? 'Report is authentic and unmodified' : 'Verification failed'}</div>
      {result.checks.map((c, i) => (
        <div key={c.check || i} className="row" style={{ gap: 8, fontSize: 12.5, alignItems: 'flex-start' }}>
          <Icon name={c.ok ? 'check' : c.informational ? 'info' : 'x'} size={14}
            style={{ color: c.ok ? 'var(--pass)' : c.informational ? 'var(--na)' : 'var(--fail)', marginTop: 2 }} />
          <span>{c.detail}</span>
        </div>
      ))}
    </div>
  );
}

const Field = ({ label, value, mono = true }) => (
  <div style={{ minWidth: 0 }}>
    <div className="eyebrow">{label}</div>
    <div className={mono ? 'mono truncate' : 'truncate'} title={value} style={{ marginTop: 2 }}>{value}</div>
  </div>
);

const Trust = ({ report }) => {
  const p = report.provenance || {};
  const [result, setResult] = useState(null);
  const [local, setLocal] = useState(null);
  const [fileResult, setFileResult] = useState(null);
  const [ledger, setLedger] = useState(null);
  const [key, setKey] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.ledger(15).then(setLedger).catch(() => setLedger(null));
    api.publicKey().then(setKey).catch(() => setKey(null));
  }, [report]);

  const verifyThis = async () => {
    setBusy(true);
    try {
      const pk = key || await api.publicKey();
      setLocal(await verifyInBrowser(p, pk.public_key_pem, pk.salt_length || 222));
      setResult(await api.verify(p, report));
    } finally { setBusy(false); }
  };

  const verifyFile = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const obj = JSON.parse(await f.text());
      setFileResult(await api.verify(obj.provenance, obj));
    } catch (err) {
      setFileResult({ valid: false, checks: [{ check: 'parse', ok: false, detail: `Could not read file: ${err.message}` }] });
    }
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="grid g-2">
        <div className="card">
          <div className="card-h">
            <div className="row"><div className="feature-ic"><Icon name="lock" /></div>
              <div><div className="card-t">Digital seal</div><div className="card-sub">RSA-2048 · PSS · SHA-256 over a canonical record</div></div></div>
            <span className={`chip ${p.self_check ? 'chip-pass' : 'chip-fail'}`}>{p.self_check ? 'self-check passed' : 'self-check failed'}</span>
          </div>
          <div className="grid g-2" style={{ fontSize: 12.5 }}>
            <Field label="Issued" value={p.timestamp ? new Date(p.timestamp).toLocaleString() : '—'} mono={false} />
            <Field label="Key id" value={p.key_id} />
            <Field label="Fingerprint (SHA-256)" value={p.fingerprint} />
            <Field label="Ledger entry" value={`#${p.ledger_seq} · ${p.ledger_entry_hash?.slice(0, 16)}…`} />
            <Field label="Previous entry" value={p.prev_hash} />
            <Field label="Signature" value={p.signature} />
          </div>
          <div className="divider" />
          <div className="eyebrow" style={{ marginBottom: 6 }}>Attested record binds</div>
          <div className="row-wrap" style={{ gap: 4 }}>
            {Object.keys(p.record || {}).map(k => <span key={k} className="chip chip-outline chip-mono">{k}</span>)}
          </div>
          <button className="btn btn-primary" style={{ marginTop: 14 }} onClick={verifyThis} disabled={busy}>
            <Icon name="shield" /> {busy ? 'Verifying…' : 'Verify this report'}
          </button>
          <Checks result={local} title="In your browser (WebCrypto)" />
          <Checks result={result} title="Service (record + report body)" />
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-t">Verify a saved report</div>
            <p className="card-sub" style={{ margin: '4px 0 12px' }}>Load a signed JSON exported from FinAUDIT. Any edited score, rule or narrative breaks the seal.</p>
            <label className="btn" style={{ position: 'relative' }}>
              <Icon name="upload" /> Choose signed JSON
              <input type="file" accept=".json,application/json" onChange={verifyFile} style={{ position: 'absolute', inset: 0, opacity: 0, cursor: 'pointer' }} />
            </label>
            <Checks result={fileResult} />
          </div>
          <div className="card">
            <div className="card-h"><span className="card-t">Public verification key</span>
              {key && <button className="btn btn-sm" onClick={() => navigator.clipboard?.writeText(key.public_key_pem)}>Copy PEM</button>}</div>
            <pre className="mono" style={{ margin: 0, fontSize: 10.5, maxHeight: 120, overflow: 'auto', background: 'var(--bg-sunken)', padding: 10, borderRadius: 8, color: 'var(--text-2)' }}>
              {key?.public_key_pem || 'Unavailable'}
            </pre>
            <p className="faint" style={{ fontSize: 11.5, marginTop: 8 }}>Served at <code>/api/attestation/public-key</code>. Anyone can check a report at <a href="#verify">the verification page</a>. The timestamp is asserted by the issuer, not by a third-party time authority.</p>
          </div>
        </div>
      </div>

      <div className="card" style={{ padding: 0 }}>
        <div className="between" style={{ padding: 16, borderBottom: '1px solid var(--border)' }}>
          <div>
            <div className="card-t">Append-only audit ledger</div>
            <div className="card-sub">Each entry hashes the previous one. Deleting or reordering past audits breaks the chain. Fingerprints only, no data.</div>
          </div>
          {ledger && <span className={`chip ${ledger.integrity.valid ? 'chip-pass' : 'chip-fail'}`}>
            {ledger.integrity.valid ? `chain intact · ${ledger.integrity.length} entries` : `broken at #${ledger.integrity.broken_at}`}</span>}
        </div>
        <div style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead><tr><th>#</th><th>When</th><th>Standard</th><th>Fingerprint</th><th>Entry hash</th><th>Prev hash</th></tr></thead>
            <tbody>
              {(ledger?.entries || []).map(e => (
                <tr key={e.seq} style={e.fingerprint === p.fingerprint ? { background: 'var(--brand-soft)' } : undefined}>
                  <td className="num">{e.seq}</td>
                  <td className="faint">{timeAgo(e.timestamp)}</td>
                  <td>{e.standard}</td>
                  <td className="mono">{e.fingerprint.slice(0, 14)}…</td>
                  <td className="mono">{e.entry_hash.slice(0, 14)}…</td>
                  <td className="mono faint">{e.prev_hash.slice(0, 14)}…</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!ledger && <div className="empty">Ledger unavailable.</div>}
        </div>
      </div>
    </div>
  );
};

export default Trust;
