import { Fragment, useMemo, useState } from 'react';
import Icon from '../Icon';
import { EVIDENCE_LABEL, STATUS_LABEL, cap, fmt, ruleLabel, ruleStatus, toneVar } from '../../lib/format';

const FILTERS = [['all', 'All'], ['fail', 'Failed'], ['pass', 'Passed'], ['na', 'Not assessable']];

const Rules = ({ report }) => {
  const [filter, setFilter] = useState('all');
  const [dim, setDim] = useState('all');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(null);
  const rules = report.scores.rule_results;

  const dims = useMemo(() => [...new Set(Object.values(rules).map(r => r.dimension))], [rules]);
  const rows = Object.entries(rules)
    .filter(([, r]) => filter === 'all' || ruleStatus(r) === filter)
    .filter(([, r]) => dim === 'all' || r.dimension === dim)
    .filter(([k, r]) => !q || `${k} ${r.details} ${(r.columns || []).join(' ')}`.toLowerCase().includes(q.toLowerCase()))
    .sort(([, a], [, b]) => ({ fail: 0, pass: 1, na: 2 }[ruleStatus(a)] - { fail: 0, pass: 1, na: 2 }[ruleStatus(b)]) || b.weight - a.weight);

  const count = (f) => Object.values(rules).filter(r => f === 'all' || ruleStatus(r) === f).length;

  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="between" style={{ padding: 16, borderBottom: '1px solid var(--border)' }}>
        <div className="seg" role="group" aria-label="Filter by status">
          {FILTERS.map(([v, l]) => <button key={v} aria-pressed={filter === v} onClick={() => setFilter(v)}>{l} · {count(v)}</button>)}
        </div>
        <div className="row-wrap">
          <select className="select" value={dim} onChange={e => setDim(e.target.value)} aria-label="Dimension">
            <option value="all">All dimensions</option>
            {dims.map(d => <option key={d} value={d}>{cap(d)}</option>)}
          </select>
          <input className="input" placeholder="Search rules, columns…" value={q} onChange={e => setQ(e.target.value)} style={{ width: 220 }} />
        </div>
      </div>
      <div style={{ overflowX: 'auto' }}>
        <table className="table">
          <thead>
            <tr>
              <th>Rule</th><th>Status</th><th>Severity</th><th>Dimension</th><th className="r">Weight</th><th style={{ width: 160 }}>Score</th><th>Evidence</th><th className="hide-sm">Finding</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([k, r]) => {
              const st = ruleStatus(r);
              return (
                <Fragment key={k}>
                  <tr onClick={() => setOpen(open === k ? null : k)} style={{ cursor: 'pointer' }}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{cap(ruleLabel(k))}</div>
                      <div className="faint mono" style={{ fontSize: 11 }}>{k}</div>
                    </td>
                    <td><span className={`chip chip-${st}`}><span className="dot" />{STATUS_LABEL[st]}</span></td>
                    <td><span className={`chip ${r.severity === 'blocker' ? 'chip-fail' : r.severity === 'critical' ? 'chip-warn' : 'chip-outline'}`}>{r.severity}</span></td>
                    <td>{cap(r.dimension)}</td>
                    <td className="r num">{r.weight}</td>
                    <td>
                      {r.score === null ? <span className="faint">excluded</span> : (
                        <div className="row" style={{ gap: 8 }}>
                          <div className="bar" style={{ flex: 1 }}><i style={{ width: `${r.score}%`, background: toneVar(st === 'pass' ? 'pass' : r.score >= 50 ? 'warn' : 'fail') }} /></div>
                          <span className="num" style={{ width: 34, textAlign: 'right' }}>{fmt(r.score, 0)}</span>
                        </div>
                      )}
                    </td>
                    <td><span className="chip chip-outline">{EVIDENCE_LABEL[r.evidence] || r.evidence}</span></td>
                    <td className="muted hide-sm" style={{ maxWidth: 380 }}>{r.details}</td>
                  </tr>
                  {open === k && (
                    <tr>
                      <td colSpan={8} style={{ background: 'var(--bg-sunken)' }}>
                        <div className="grid g-3" style={{ fontSize: 12.5 }}>
                          <div><div className="eyebrow">Rule kind</div>{cap(r.kind)} rule{r.kind === 'prohibition' ? ' — any hit is a hard zero and forces an Adverse opinion' : ''}
                            {(report.analysis?.citations?.[k] || []).map(c => <div key={c.id} className="faint" style={{ marginTop: 4 }} title={c.summary}>📖 {c.id} — {c.title}</div>)}</div>
                          <div><div className="eyebrow">Columns examined</div>{r.columns?.length ? r.columns.map(c => <span key={c} className="chip chip-mono chip-outline" style={{ margin: '2px 4px 0 0' }}>{c}</span>) : <span className="faint">none</span>}</div>
                          <div><div className="eyebrow">Scoring effect</div>{r.assessable === false ? 'Removed from the denominator (no evidence observable in metadata).' : `Contributes ${fmt(r.weight * (r.score ?? 0) / 100)} of ${r.weight} weight.`}</div>
                        </div>
                        <div className="muted" style={{ marginTop: 8, fontSize: 12.5 }}><Icon name="info" size={13} /> {r.details}</div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
        {rows.length === 0 && <div className="empty">No rules match these filters.</div>}
      </div>
    </div>
  );
};

export default Rules;
