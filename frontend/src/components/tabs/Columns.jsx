import { useEffect, useState } from 'react';
import Icon from '../Icon';
import { api } from '../../lib/api';
import { CONCEPT_LABEL, FLAG_LABEL, MAPPABLE, fmt } from '../../lib/format';

const DETECTORS = [
  ['pan_luhn_match_percentage', 'Luhn PAN'],
  ['masked_pan_match_percentage', 'Masked PAN'],
  ['track_data_match_percentage', 'Track data'],
  ['lei_valid_percentage', 'LEI valid'],
  ['freetext_pii_percentage', 'PII in text'],
  ['date_like_match_percentage', 'Date-like'],
  ['iso_date_match_percentage', 'ISO-8601'],
  ['iso4217_active_percentage', 'Live ccy'],
  ['iso4217_valid_percentage', 'ISO-4217'],
  ['iso3166_valid_percentage', 'ISO-3166'],
  ['email_match_percentage', 'Email'],
];

function MappingPanel({ report, onApply }) {
  const [sug, setSug] = useState(null);
  const [choice, setChoice] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const applied = report.aliases || {};

  const suggest = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.suggestMappings(report);
      setSug(res);
      setChoice(Object.fromEntries(res.suggestions.map(s => [s.column, { concept: s.concept, on: s.confidence >= 0.6 }])));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const accepted = Object.fromEntries(Object.entries(choice).filter(([, v]) => v.on).map(([c, v]) => [c, v.concept]));

  return (
    <div className="card">
      <div className="card-h">
        <div className="row">
          <div className="feature-ic"><Icon name="spark" /></div>
          <div>
            <div className="card-t">Semantic schema mapping (human-in-the-loop)</div>
            <div className="card-sub">For opaque columns. Suggestions use names + statistics only; nothing is applied until you confirm.</div>
          </div>
        </div>
        <button className="btn" onClick={suggest} disabled={busy}>{busy ? <span className="spinner" /> : <Icon name="spark" size={14} />} Suggest mappings</button>
      </div>
      {Object.keys(applied).length > 0 && (
        <div className="row-wrap" style={{ gap: 6, marginBottom: 10 }}>
          <span className="eyebrow">Applied</span>
          {Object.entries(applied).map(([c, k]) => <span key={c} className="chip chip-brand chip-mono">{c} → {CONCEPT_LABEL[k] || k}</span>)}
        </div>
      )}
      {error && <div className="callout callout-fail">{error}</div>}
      {sug && (sug.suggestions.length === 0 ? <div className="empty">Every column is already mapped.</div> : (
        <>
          <div className="faint" style={{ fontSize: 12, marginBottom: 8 }}>
            Source: {sug.mode === 'model' ? `fast model (${sug.model}) + value heuristics` : 'value heuristics (no model key)'}
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead><tr><th>Use</th><th>Column</th><th>Concept</th><th className="r">Confidence</th><th>Why</th></tr></thead>
              <tbody>
                {sug.suggestions.map(s => (
                  <tr key={s.column}>
                    <td><input type="checkbox" checked={!!choice[s.column]?.on}
                      onChange={e => setChoice(c => ({ ...c, [s.column]: { ...c[s.column], on: e.target.checked } }))} /></td>
                    <td className="mono">{s.column}</td>
                    <td>
                      <select className="select" value={choice[s.column]?.concept || s.concept}
                        onChange={e => setChoice(c => ({ ...c, [s.column]: { on: true, concept: e.target.value } }))}>
                        {MAPPABLE.map(k => <option key={k} value={k}>{CONCEPT_LABEL[k] || k}</option>)}
                      </select>
                    </td>
                    <td className="r num">{Math.round(s.confidence * 100)}%</td>
                    <td className="faint">{s.reason} <span className="chip chip-outline">{s.source}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ justifyContent: 'flex-end', marginTop: 12 }}>
            <button className="btn btn-primary" disabled={!Object.keys(accepted).length}
              onClick={() => onApply({ ...applied, ...accepted })}>
              <Icon name="check" /> Apply {Object.keys(accepted).length} mapping(s) and re-score
            </button>
          </div>
        </>
      ))}
    </div>
  );
}

function ReferencePanel({ report }) {
  const [status, setStatus] = useState(null);
  const [lei, setLei] = useState('');
  const [leiRes, setLeiRes] = useState(null);
  const [sym, setSym] = useState('AAPL');
  const [comp, setComp] = useState(null);
  const ref = report.metadata.reference;
  const regChecks = report.metadata.reference_checks?.lei;

  useEffect(() => { api.referenceStatus().then(setStatus).catch(() => setStatus(null)); }, []);
  const tag = (v) => <span className={`chip ${v === 'ok' ? 'chip-pass' : v === 'finance_plan_required' ? 'chip-warn' : 'chip-na'}`}>
    {v === 'ok' ? 'available' : v === 'finance_plan_required' ? 'needs Finance plan' : v || '—'}</span>;

  return (
    <div className="card">
      <div className="card-h">
        <div className="row">
          <div className="feature-ic"><Icon name="globe" /></div>
          <div>
            <div className="card-t">External reference data · Apizie</div>
            <div className="card-sub">Public reference data in, never rows out. Every answer carries its source.</div>
          </div>
        </div>
        {status && <span className={`chip ${status.configured ? 'chip-pass' : 'chip-na'}`}>{status.configured ? 'key configured' : 'no APIZIE_API_KEY'}</span>}
      </div>
      {status?.configured && (
        <div className="row-wrap" style={{ gap: 8, fontSize: 12.5, marginBottom: 12 }}>
          <span>Live currency list {tag(status.free?.live_currencies)}</span>
          <span>FX rates {tag(status.free?.fx_rates)}</span>
          <span>GLEIF LEI registry {tag(status.premium?.gleif_lei)}</span>
          <span>SEC/GLEIF company profile {tag(status.premium?.company_profile)}</span>
        </div>
      )}
      {ref && (
        <p className="faint" style={{ fontSize: 12, marginBottom: 10 }}>
          This audit used a live list of {ref.currency_count} traded currencies from {ref.currency_source?.provider} ({ref.currency_as_of}).
          {regChecks && <> LEI registry check: <b>{regChecks.status === 'ok' ? `${regChecks.active}/${regChecks.checked} active` : regChecks.status.replace(/_/g, ' ')}</b>.</>}
        </p>
      )}
      <div className="grid g-2">
        <div className="stack" style={{ gap: 8 }}>
          <span className="eyebrow">Check one LEI</span>
          <div className="row" style={{ gap: 8 }}>
            <input className="input mono" style={{ flex: 1 }} placeholder="20-character LEI" value={lei} onChange={e => setLei(e.target.value)} />
            <button className="btn" disabled={lei.trim().length !== 20} onClick={() => api.lei(lei).then(setLeiRes).catch(e => setLeiRes({ error: e.message }))}>Check</button>
          </div>
          {leiRes && (leiRes.error ? <div className="callout callout-fail">{leiRes.error}</div> : (
            <div className="row-wrap" style={{ gap: 6, fontSize: 12.5 }}>
              <span className={`chip ${leiRes.checksum_valid ? 'chip-pass' : 'chip-fail'}`}>ISO 7064 check digits {leiRes.checksum_valid ? 'valid' : 'invalid'}</span>
              <span className="chip chip-outline">registry: {leiRes.registry?.status ? leiRes.registry.status.replace(/_/g, ' ') : (Object.values(leiRes.registry?.results || {})[0]?.status || 'not found')}</span>
            </div>
          ))}
        </div>
        <div className="stack" style={{ gap: 8 }}>
          <span className="eyebrow">Company profile (SEC EDGAR + GLEIF)</span>
          <div className="row" style={{ gap: 8 }}>
            <input className="input mono" style={{ flex: 1 }} value={sym} onChange={e => setSym(e.target.value)} />
            <button className="btn" disabled={!sym.trim()} onClick={() => api.company(sym).then(setComp).catch(e => setComp({ error: e.message, status: e.status }))}>Look up</button>
          </div>
          {comp && (comp.error
            ? <div className={`callout ${comp.status === 402 ? 'callout-warn' : 'callout-fail'}`} style={{ fontSize: 12.5 }}>{comp.error}</div>
            : comp.status === 'plan_required'
              ? <div className="callout callout-warn" style={{ fontSize: 12.5 }}>{comp.message}</div>
              : <div className="callout callout-pass" style={{ display: 'block', fontSize: 12.5 }}>
                <b>{comp.data?.name}</b>
                <div className="faint">{comp.source?.attribution}</div>
              </div>)}
        </div>
      </div>
    </div>
  );
}

const Columns = ({ report, onApplyMappings }) => {
  const [onlyFlagged, setOnlyFlagged] = useState(false);
  const [q, setQ] = useState('');
  const cols = report.metadata.columns || {};
  const map = report.column_map || {};
  const names = Object.keys(cols)
    .filter(c => !onlyFlagged || map[c]?.sensitive)
    .filter(c => !q || c.toLowerCase().includes(q.toLowerCase()));
  const flagged = Object.values(map).filter(m => m.sensitive).length;
  const valueOnly = Object.values(map).filter(m => Object.values(m.concepts || {}).includes('value')).length;
  const unmapped = Object.values(map).filter(m => !Object.keys(m.concepts || {}).length).length;

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="grid g-4">
        <div className="card kpi"><span className="eyebrow">Columns profiled</span><span className="kpi-v num">{Object.keys(cols).length}</span></div>
        <div className="card kpi"><span className="eyebrow">Sensitive columns</span><span className="kpi-v num" style={{ color: flagged ? 'var(--fail)' : 'var(--pass)' }}>{flagged}</span></div>
        <div className="card kpi"><span className="eyebrow">Mapped by value only</span><span className="kpi-v num">{valueOnly}</span></div>
        <div className="card kpi"><span className="eyebrow">Unmapped</span><span className="kpi-v num" style={{ color: unmapped ? 'var(--warn)' : undefined }}>{unmapped}</span></div>
      </div>

      <MappingPanel report={report} onApply={onApplyMappings} />
      <ReferencePanel report={report} />

      <div className="card" style={{ padding: 0 }}>
        <div className="between" style={{ padding: 16, borderBottom: '1px solid var(--border)' }}>
          <div>
            <div className="card-t">Column intelligence</div>
            <div className="card-sub">Statistics only. Detector rates are counted inside the privacy boundary; no value is retained.</div>
          </div>
          <div className="row-wrap">
            <label className="row" style={{ gap: 6, fontSize: 13 }}>
              <input type="checkbox" checked={onlyFlagged} onChange={e => setOnlyFlagged(e.target.checked)} /> Sensitive only
            </label>
            <input className="input" placeholder="Filter columns…" value={q} onChange={e => setQ(e.target.value)} style={{ width: 180 }} />
          </div>
        </div>
        <div style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead><tr><th>Column</th><th>Type</th><th className="r">Null %</th><th className="r">Unique</th><th>Mapped concepts</th><th>Value detectors</th></tr></thead>
            <tbody>
              {names.map(c => {
                const s = cols[c];
                const m = map[c] || { concepts: {}, flags: [] };
                const det = DETECTORS.filter(([k]) => (s[k] || 0) >= 1);
                return (
                  <tr key={c}>
                    <td>
                      <div className="row" style={{ gap: 6 }}>
                        {m.sensitive && <Icon name="alert" size={14} style={{ color: 'var(--fail)' }} />}
                        <span className="mono" style={{ fontWeight: 600 }}>{c}</span>
                      </div>
                      <div className="row-wrap" style={{ gap: 4, marginTop: 4 }}>
                        {(m.flags || []).map(f => <span key={f} className="chip chip-fail">{FLAG_LABEL[f] || f}</span>)}
                      </div>
                    </td>
                    <td className="faint mono">{s.dtype}</td>
                    <td className="r num">{fmt(s.null_percentage)}</td>
                    <td className="r num">{s.unique_count?.toLocaleString()}</td>
                    <td>
                      <div className="row-wrap" style={{ gap: 4 }}>
                        {Object.entries(m.concepts || {}).map(([k, ev]) => (
                          <span key={k} className={`chip ${ev === 'value' ? 'chip-brand' : ev === 'mapping' ? 'chip-pass' : 'chip-outline'}`} title={`Evidence: ${ev}`}>
                            {CONCEPT_LABEL[k] || k}{ev !== 'name' && <small style={{ opacity: .7 }}>· {ev === 'value' ? 'value' : ev === 'mapping' ? 'mapped' : 'both'}</small>}
                          </span>
                        ))}
                        {!Object.keys(m.concepts || {}).length && <span className="faint">unmapped</span>}
                      </div>
                    </td>
                    <td>
                      <div className="row-wrap" style={{ gap: 4 }}>
                        {det.map(([k, l]) => <span key={k} className="chip chip-outline num">{l} {fmt(s[k], 0)}%</span>)}
                        {s.benford_mad !== undefined && m.concepts?.amount && <span className={`chip ${s.benford_mad > 0.015 ? 'chip-warn' : 'chip-outline'} num`}>Benford MAD {s.benford_mad}</span>}
                        {s.extrema_suppressed && <span className="chip chip-na">extrema withheld</span>}
                        {s.negative_count > 0 && <span className="chip chip-warn">{s.negative_count} negative</span>}
                        {s.future_date_count > 0 && <span className="chip chip-warn">{s.future_date_count} future</span>}
                        {s.impossible_date_count > 0 && <span className="chip chip-fail">{s.impossible_date_count} impossible</span>}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {names.length === 0 && <div className="empty">No columns match.</div>}
        </div>
      </div>
    </div>
  );
};

export default Columns;
