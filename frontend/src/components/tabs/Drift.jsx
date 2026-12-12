import { useEffect, useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import Icon from '../Icon';
import { api } from '../../lib/api';
import { fmt, timeAgo } from '../../lib/format';

function DriftResult({ drift }) {
  if (!drift) return null;
  return (
    <>
      <div className="grid g-4">
        <div className="card kpi"><span className="eyebrow">Stability</span><span className="kpi-v num">{fmt(drift.stability)}<small>%</small></span></div>
        <div className="card kpi"><span className="eyebrow">Changes</span><span className="kpi-v num">{drift.change_count}</span></div>
        <div className="card kpi"><span className="eyebrow">New sensitive data</span>
          <span className="kpi-v num" style={{ color: (drift.new_sensitive.length + drift.newly_sensitive.length) ? 'var(--fail)' : 'var(--pass)' }}>
            {drift.new_sensitive.length + drift.newly_sensitive.length}</span></div>
        <div className="card kpi"><span className="eyebrow">Verdict</span>
          <span className={`chip ${drift.breaking ? 'chip-fail' : 'chip-pass'}`} style={{ alignSelf: 'flex-start', height: 28, fontSize: 13 }}>{drift.breaking ? 'Breaking change' : 'Compatible'}</span></div>
      </div>
      <div className="grid g-2">
        <div className="card">
          <div className="card-t" style={{ marginBottom: 10 }}>Structural changes</div>
          {[['New sensitive columns', drift.new_sensitive, 'fail'], ['Columns that started leaking', drift.newly_sensitive, 'fail'],
            ['Removed', drift.removed, 'fail'], ['Retyped', drift.type_changed, 'fail'], ['Added', drift.added, 'pass']].map(([l, list, t]) => (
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
  );
}

const Drift = ({ report, history, onScoreWithBaseline }) => {
  const [runs, setRuns] = useState(null);
  const [drift, setDrift] = useState(null);
  const [error, setError] = useState(null);
  const local = history.filter(h => h.metadata && h.id !== report.provenance?.fingerprint);
  const [sel, setSel] = useState(local[0]?.id || '');
  const auto = report.scores.rule_results.consistency_schema_drift;

  useEffect(() => {
    api.history(report.dataset_key || report.filename).then(r => setRuns(r.runs)).catch(() => setRuns([]));
  }, [report]);

  const compareLocal = async () => {
    const b = local.find(h => h.id === sel);
    if (!b) return;
    setError(null);
    try { setDrift(await api.drift(b.metadata, report.metadata)); } catch (e) { setError(e.message); }
  };

  const data = (runs || []).map((r, i) => ({ i: i + 1, score: r.score, coverage: r.coverage, standard: r.standard, when: r.created_at }));
  const earlier = (runs || []).filter(r => r.fingerprint !== report.provenance?.fingerprint);

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className={`callout ${auto?.assessable === false ? 'callout-info' : auto?.passed ? 'callout-pass' : 'callout-fail'}`}>
        <Icon name="drift" />
        <div>
          <b>Live schema-drift rule:</b> {auto?.details}
          {report.baseline && <span className="muted"> · baseline from {report.baseline.source}{report.baseline.created_at ? `, ${timeAgo(report.baseline.created_at)}` : ''}</span>}
        </div>
      </div>

      <div className="card">
        <div className="card-h">
          <div>
            <div className="card-t">Compliance trend · {report.dataset_key || report.filename}</div>
            <div className="card-sub">Server-side metadata-only history (fingerprints, scores, schema snapshots — never values)</div>
          </div>
          <span className="chip chip-outline">{data.length} audit(s)</span>
        </div>
        {data.length < 2 ? <div className="empty">Audit this dataset again later to see a trend.</div> : (
          <div style={{ width: '100%', height: 220 }}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 8, right: 16, left: -16, bottom: 0 }}>
                <CartesianGrid vertical={false} />
                <XAxis dataKey="i" tickLine={false} axisLine={false} tick={{ fontSize: 11 }} />
                <YAxis domain={[0, 100]} tickLine={false} axisLine={false} tick={{ fontSize: 11 }} />
                <Tooltip formatter={(v, n) => [fmt(v), n]} labelFormatter={(i) => `${data[i - 1]?.standard} · ${timeAgo(data[i - 1]?.when)}`} />
                <Line dataKey="score" name="Score" stroke="var(--chart-1)" strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} />
                <Line dataKey="coverage" name="Coverage" stroke="var(--chart-2)" strokeWidth={1.5} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
        {earlier.length > 0 && (
          <div style={{ overflowX: 'auto', marginTop: 10 }}>
            <table className="table">
              <thead><tr><th>When</th><th>Standard</th><th className="r">Score</th><th>Opinion</th><th>Fingerprint</th><th /></tr></thead>
              <tbody>
                {earlier.slice(-6).reverse().map(r => (
                  <tr key={r.fingerprint + r.created_at}>
                    <td className="faint">{timeAgo(r.created_at)}</td><td>{r.standard}</td>
                    <td className="r num">{fmt(r.score)}</td><td>{r.opinion}</td>
                    <td className="mono faint">{r.fingerprint.slice(0, 12)}…</td>
                    <td className="r"><button className="btn btn-sm" onClick={() => onScoreWithBaseline(r.fingerprint)}>Use as drift baseline</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {local.length > 0 && (
        <div className="card">
          <div className="card-h">
            <div>
              <div className="card-t">Compare with an audit saved in this browser</div>
              <div className="card-sub">Drift is computed from two metadata projections; neither upload's records are needed.</div>
            </div>
          </div>
          <div className="row-wrap">
            <select className="select" value={sel} onChange={e => { setSel(e.target.value); setDrift(null); }} style={{ minWidth: 280 }}>
              {local.map(h => <option key={h.id} value={h.id}>{h.filename} · {h.rows?.toLocaleString()} rows · {timeAgo(h.date)}</option>)}
            </select>
            <button className="btn btn-primary" onClick={compareLocal}>Compare schemas</button>
          </div>
          {error && <div className="callout callout-fail" style={{ marginTop: 12 }}>{error}</div>}
        </div>
      )}
      <DriftResult drift={drift} />
    </div>
  );
};

export default Drift;
