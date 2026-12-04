import { useState } from 'react';
import Icon from '../Icon';
import { CONCEPT_LABEL, FLAG_LABEL, fmt } from '../../lib/format';

const DETECTORS = [
  ['pan_luhn_match_percentage', 'Luhn PAN'],
  ['masked_pan_match_percentage', 'Masked PAN'],
  ['track_data_match_percentage', 'Track data'],
  ['date_like_match_percentage', 'Date-like'],
  ['iso_date_match_percentage', 'ISO-8601'],
  ['iso4217_valid_percentage', 'ISO-4217'],
  ['iso3166_valid_percentage', 'ISO-3166'],
  ['email_match_percentage', 'Email'],
];

const Columns = ({ report }) => {
  const [onlyFlagged, setOnlyFlagged] = useState(false);
  const [q, setQ] = useState('');
  const cols = report.metadata.columns || {};
  const map = report.column_map || {};
  const names = Object.keys(cols)
    .filter(c => !onlyFlagged || map[c]?.sensitive)
    .filter(c => !q || c.toLowerCase().includes(q.toLowerCase()));
  const flagged = Object.values(map).filter(m => m.sensitive).length;
  const valueOnly = Object.values(map).filter(m => Object.values(m.concepts || {}).includes('value')).length;

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="grid g-3">
        <div className="card kpi"><span className="eyebrow">Columns profiled</span><span className="kpi-v num">{Object.keys(cols).length}</span></div>
        <div className="card kpi"><span className="eyebrow">Sensitive columns</span><span className="kpi-v num" style={{ color: flagged ? 'var(--fail)' : 'var(--pass)' }}>{flagged}</span></div>
        <div className="card kpi"><span className="eyebrow">Mapped by value only</span><span className="kpi-v num">{valueOnly}</span>
          <span className="faint" style={{ fontSize: 12 }}>Concepts found from value detectors that the column name alone would have missed.</span></div>
      </div>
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
                          <span key={k} className={`chip ${ev === 'value' ? 'chip-brand' : 'chip-outline'}`} title={`Evidence: ${ev}`}>
                            {CONCEPT_LABEL[k] || k}{ev !== 'name' && <small style={{ opacity: .7 }}>· {ev === 'value' ? 'value' : 'both'}</small>}
                          </span>
                        ))}
                        {!Object.keys(m.concepts || {}).length && <span className="faint">unmapped</span>}
                      </div>
                    </td>
                    <td>
                      <div className="row-wrap" style={{ gap: 4 }}>
                        {det.map(([k, l]) => <span key={k} className="chip chip-outline num">{l} {fmt(s[k], 0)}%</span>)}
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
