import { useState } from 'react';
import Icon from '../Icon';
import { api } from '../../lib/api';
import { fmt, timeAgo } from '../../lib/format';

const Drift = ({ report, history, onScoreWithBaseline }) => {
  const candidates = history.filter(h => h.metadata && h.id !== report.provenance?.fingerprint);
  const [sel, setSel] = useState(candidates[0]?.id || '');
  const [drift, setDrift] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const baseline = candidates.find(h => h.id === sel);

  const compare = async () => {
    if (!baseline) return;
    setBusy(true);
    setError(null);
    try {
      setDrift(await api.drift(baseline.metadata, report.metadata));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!candidates.length) {
    return (
      <div className="card empty">
        <Icon name="drift" size={28} />
        <p style={{ marginTop: 10, fontWeight: 600, color: 'var(--text)' }}>No baseline yet</p>
        <p style={{ marginTop: 4 }}>Audit an earlier extract of the same feed first. Profiles are saved in this browser and can be compared here without re-uploading.</p>
      </div>
    );
  }

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="card">
        <div className="card-h">
          <div>
            <div className="card-t">Compare against a baseline profile</div>
            <div className="card-sub">Drift is computed from two metadata projections. Neither upload's records are needed.</div>
          </div>
        </div>
        <div className="row-wrap">
          <select className="select" value={sel} onChange={e => { setSel(e.target.value); setDrift(null); }} style={{ minWidth: 280 }}>
            {candidates.map(h => <option key={h.id} value={h.id}>{h.filename} · {h.rows?.toLocaleString()} rows · {timeAgo(h.date)}</option>)}
          </select>
          <button className="btn btn-primary" onClick={compare} disabled={busy}>{busy ? 'Comparing…' : 'Compare schemas'}</button>
          {drift && <button className="btn" onClick={() => onScoreWithBaseline(baseline.metadata)}>Score drift rule with this baseline</button>}
        </div>
        {error && <div className="callout callout-fail" style={{ marginTop: 12 }}>{error}</div>}
      </div>

      {drift && (
        <>
          <div className="grid g-4">
            <div className="card kpi"><span className="eyebrow">Stability</span><span className="kpi-v num">{fmt(drift.stability)}<small>%</small></span></div>
            <div className="card kpi"><span className="eyebrow">Changes</span><span className="kpi-v num">{drift.change_count}</span></div>
            <div className="card kpi"><span className="eyebrow">Row delta</span><span className="kpi-v num">{drift.row_delta > 0 ? '+' : ''}{drift.row_delta.toLocaleString()}</span></div>
            <div className="card kpi"><span className="eyebrow">Verdict</span>
              <span className={`chip ${drift.breaking ? 'chip-fail' : 'chip-pass'}`} style={{ alignSelf: 'flex-start', height: 28, fontSize: 13 }}>{drift.breaking ? 'Breaking change' : 'Compatible'}</span></div>
          </div>
          <div className="grid g-2">
            <div className="card">
              <div className="card-t" style={{ marginBottom: 10 }}>Structural changes</div>
              {[['Removed', drift.removed, 'fail'], ['Retyped', drift.type_changed, 'fail'], ['Added', drift.added, 'pass']].map(([l, list, t]) => (
                <div key={l} style={{ marginBottom: 10 }}>
                  <div className="eyebrow">{l} · {list.length}</div>
                  <div className="row-wrap" style={{ gap: 4, marginTop: 4 }}>
                    {list.length ? list.map(c => <span key={c} className={`chip chip-${t} chip-mono`}>{c}</span>) : <span className="faint">none</span>}
                  </div>
                </div>
              ))}
            </div>
            <div className="card">
              <div className="card-t" style={{ marginBottom: 10 }}>Distribution shifts</div>
              {drift.null_shift.length + drift.cardinality_shift.length === 0 ? <div className="empty">No significant shifts.</div> : (
                <table className="table">
                  <thead><tr><th>Column</th><th>Shift</th><th className="r">Baseline</th><th className="r">Current</th></tr></thead>
                  <tbody>
                    {drift.null_shift.map(s => <tr key={`n${s.column}`}><td className="mono">{s.column}</td><td>Null %</td><td className="r num">{fmt(s.baseline)}</td><td className="r num">{fmt(s.current)}</td></tr>)}
                    {drift.cardinality_shift.map(s => <tr key={`c${s.column}`}><td className="mono">{s.column}</td><td>Unique ratio</td><td className="r num">{fmt(s.baseline_ratio, 3)}</td><td className="r num">{fmt(s.current_ratio, 3)}</td></tr>)}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
};

export default Drift;
