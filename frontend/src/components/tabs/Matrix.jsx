import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { STANDARDS, STANDARD_INFO, fmt, scoreTone, toneVar } from '../../lib/format';

const Matrix = ({ report, onSwitch }) => {
  const m = report.matrix || {};
  const data = STANDARDS.map(s => ({ name: s.replace(' Transaction', '').replace(' II / III', ''), graded: m[s]?.overall_score, binary: m[s]?.binary_score, coverage: m[s]?.coverage }));
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="callout callout-info">
        All six standards are scored from the same profile in a few milliseconds. Select a card to make it the active standard.
      </div>
      <div className="grid g-3 heat">
        {STANDARDS.map(s => {
          const r = m[s] || {};
          const tone = scoreTone(r.overall_score);
          return (
            <button key={s} className="heat-cell" aria-current={s === report.standard} onClick={() => onSwitch(s)}
              style={{ borderLeft: `4px solid ${toneVar(tone)}` }}>
              <div className="between">
                <span style={{ fontWeight: 700 }}>{s}</span>
                <span className={`chip chip-${tone}`}>{r.opinion}</span>
              </div>
              <div className="row" style={{ alignItems: 'baseline', gap: 6, marginTop: 10 }}>
                <span className="num" style={{ fontSize: 30, fontWeight: 800, color: toneVar(tone), letterSpacing: '-0.03em' }}>{fmt(r.overall_score)}</span>
                <span className="faint">/ 100</span>
              </div>
              <div className="bar" style={{ marginTop: 8 }}><i style={{ width: `${r.overall_score || 0}%`, background: toneVar(tone) }} /></div>
              <div className="row-wrap faint" style={{ fontSize: 12, marginTop: 10, gap: 12 }}>
                <span>binary {fmt(r.binary_score)}</span>
                <span>coverage {fmt(r.coverage)}%</span>
                <span>{r.rule_counts?.failed ?? 0} failed</span>
                {r.blockers?.length > 0 && <span style={{ color: 'var(--fail)', fontWeight: 700 }}>{r.blockers.length} blocker(s)</span>}
                <span title="Phase 1 scoring formula">P1 {fmt(r.legacy_score)}</span>
              </div>
              <div className="faint" style={{ fontSize: 12, marginTop: 8 }}>{STANDARD_INFO[s]}</div>
            </button>
          );
        })}
      </div>
      <div className="card">
        <div className="card-h">
          <div>
            <div className="card-t">Graded vs binary score by standard</div>
            <div className="card-sub">Graded keeps partial credit (a 2% duplicate rate is not a 100% failure); binary is pass/fail only.</div>
          </div>
        </div>
        <div style={{ width: '100%', height: 280 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 8, right: 8, left: -16, bottom: 0 }}>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="name" tickLine={false} axisLine={false} tick={{ fontSize: 12 }} />
              <YAxis domain={[0, 100]} tickLine={false} axisLine={false} tick={{ fontSize: 12 }} />
              <Tooltip cursor={{ fill: 'var(--bg-hover)' }} formatter={(v) => fmt(v)} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="graded" name="Graded" fill="var(--chart-1)" radius={[4, 4, 0, 0]} barSize={18} />
              <Bar dataKey="binary" name="Binary" fill="var(--chart-2)" radius={[4, 4, 0, 0]} barSize={18} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
};

export default Matrix;
