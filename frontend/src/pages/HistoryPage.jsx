import { useEffect, useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import Icon from '../components/Icon';
import { api } from '../lib/api';
import { STANDARDS, fmt, scoreTone, timeAgo } from '../lib/format';

const PERIODS = [['', 'All time'], ['1', 'Last 24 hours'], ['7', 'Last 7 days'], ['30', 'Last 30 days']];
const OPINIONS = ['Unqualified', 'Qualified', 'Adverse'];

// Every audit this server has run: metadata-only (fingerprints, scores, signed profiles — never rows).
const HistoryPage = ({ onOpen }) => {
  const [f, setF] = useState({ q: '', standard: '', opinion: '', days: '', blockers: false });
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    const t = setTimeout(() => {
      api.historyRuns(f).then(d => {
        setData(d);
        // Warm every listed audit in the background (4 at a time) so Open is instant.
        const ids = (d.runs || []).filter(r => r.reopenable).map(r => r.id);
        const worker = async () => { while (ids.length) await api.historyRun(ids.shift()).catch(() => null); };
        Promise.all([worker(), worker(), worker(), worker()]);
      }).catch(e => setError(e.message));
    }, 200);
    return () => clearTimeout(t);
  }, [f]);

  const open = async (row) => {
    setBusy(row.id);
    setError(null);
    try {
      const { report, siblings } = await api.historyBundle(row.id);
      onOpen(report, siblings);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(null);
    }
  };

  const runs = data?.runs || [];
  const s = data?.summary || {};
  const chart = [...runs].reverse().map((r, i) => ({ i: i + 1, score: r.score, file: r.filename, std: r.standard, when: r.created_at }));
  const set = (k) => (e) => setF(x => ({ ...x, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }));
  const active = f.q || f.standard || f.opinion || f.days || f.blockers;

  return (
    <div className="stack fade-in" style={{ gap: 18 }}>
      <div>
        <div className="eyebrow">History</div>
        <h1 style={{ fontSize: 26, marginTop: 4 }}>All audits</h1>
        <p className="muted" style={{ marginTop: 6 }}>
          Every audit this server has run. Stored as fingerprints, scores and signed statistical profiles — never records.
          Open any row to re-score it without re-uploading.
        </p>
      </div>

      <div className="card">
        <div className="row-wrap" style={{ gap: 10 }}>
          <input className="input" style={{ flex: '1 1 220px' }} placeholder="Search file name or fingerprint…" value={f.q} onChange={set('q')} />
          <select className="select" value={f.standard} onChange={set('standard')} aria-label="Standard">
            <option value="">All standards</option>
            {STANDARDS.map(x => <option key={x}>{x}</option>)}
          </select>
          <select className="select" value={f.opinion} onChange={set('opinion')} aria-label="Opinion">
            <option value="">Any opinion</option>
            {OPINIONS.map(x => <option key={x}>{x}</option>)}
          </select>
          <select className="select" value={f.days} onChange={set('days')} aria-label="Period">
            {PERIODS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <label className="row" style={{ gap: 6, fontSize: 13 }}>
            <input type="checkbox" checked={f.blockers} onChange={set('blockers')} /> With blockers only
          </label>
          {active && <button className="btn btn-sm btn-ghost" onClick={() => setF({ q: '', standard: '', opinion: '', days: '', blockers: false })}>Clear filters</button>}
        </div>
      </div>

      <div className="grid g-4">
        <div className="card kpi"><span className="eyebrow">Audits</span><span className="kpi-v num">{s.count ?? '—'}</span></div>
        <div className="card kpi"><span className="eyebrow">Datasets</span><span className="kpi-v num">{s.datasets ?? '—'}</span></div>
        <div className="card kpi"><span className="eyebrow">Average score</span><span className="kpi-v num">{fmt(s.avg_score)}</span></div>
        <div className="card kpi"><span className="eyebrow">Adverse / with blockers</span>
          <span className="kpi-v num" style={{ color: s.adverse ? 'var(--fail)' : undefined }}>{s.adverse ?? 0}<small>/ {s.with_blockers ?? 0}</small></span></div>
      </div>

      {chart.length > 1 && (
        <div className="card">
          <div className="card-h"><span className="card-t">Score over time</span><span className="card-sub">filtered audits, oldest → newest</span></div>
          <div style={{ width: '100%', height: 200 }}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chart} margin={{ top: 8, right: 16, left: -16, bottom: 0 }}>
                <CartesianGrid vertical={false} />
                <XAxis dataKey="i" tickLine={false} axisLine={false} tick={{ fontSize: 11 }} />
                <YAxis domain={[0, 100]} tickLine={false} axisLine={false} tick={{ fontSize: 11 }} />
                <Tooltip formatter={(v) => [fmt(v), 'Score']} labelFormatter={(i) => `${chart[i - 1]?.file} · ${chart[i - 1]?.std}`} />
                <Line dataKey="score" stroke="var(--chart-1)" strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}

      {error && <div className="callout callout-fail"><Icon name="alert" /> {error}</div>}

      <div className="card" style={{ padding: 0 }}>
        <div style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr><th>When</th><th>File</th><th>Standard</th><th className="r">Rows</th><th className="r">Score</th>
                <th className="r">Coverage</th><th>Opinion</th><th>Fingerprint</th><th /></tr>
            </thead>
            <tbody>
              {runs.map(r => (
                <tr key={r.id} onMouseEnter={() => r.reopenable && api.historyRun(r.id).catch(() => null)}>
                  <td className="faint" style={{ whiteSpace: 'nowrap' }}>{timeAgo(r.created_at)}</td>
                  <td style={{ fontWeight: 600 }} className="truncate">{r.filename}</td>
                  <td>{r.standard}</td>
                  <td className="r num">{r.rows?.toLocaleString() ?? '—'}</td>
                  <td className="r"><span className={`chip chip-${scoreTone(r.score)}`}>{fmt(r.score)}</span></td>
                  <td className="r num">{fmt(r.coverage)}%</td>
                  <td>{r.opinion}{r.blockers > 0 && <span className="chip chip-fail" style={{ marginLeft: 6 }}>{r.blockers} blocker(s)</span>}</td>
                  <td className="mono faint">{r.fingerprint.slice(0, 10)}…</td>
                  <td className="r" style={{ whiteSpace: 'nowrap' }}>
                    <button className="btn btn-sm" disabled={!r.reopenable || busy === r.id} onClick={() => open(r)}
                      title={r.reopenable ? 'Open the stored signed report' : 'Recorded before reopening was supported'}>
                      {busy === r.id ? <span className="spinner" /> : <Icon name="eye" size={13} />} Open</button>
                    <a className="btn btn-sm btn-ghost" href={`#verify=${r.fingerprint}`}><Icon name="shield" size={13} /> Verify</a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {data && runs.length === 0 && <div className="empty">{active ? 'No audits match these filters.' : 'No audits yet — run one from New audit.'}</div>}
          {!data && <div className="empty"><span className="spinner" /></div>}
        </div>
      </div>
    </div>
  );
};

export default HistoryPage;
