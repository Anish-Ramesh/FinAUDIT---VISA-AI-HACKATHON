import { Bar, BarChart, Cell, PolarAngleAxis, PolarGrid, Radar, RadarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import Icon from '../Icon';
import ScoreGauge from '../ScoreGauge';
import { cap, fmt, ruleLabel, scoreTone, toneVar } from '../../lib/format';

const OPINION_TEXT = {
  Unqualified: 'Data presents fairly against the selected standard.',
  Qualified: 'Fair except for the matters listed under remediation.',
  Adverse: 'Pervasive issues: the dataset does not meet the standard.',
};

function Kpi({ label, value, sub, tone }) {
  return (
    <div className="card kpi">
      <span className="eyebrow">{label}</span>
      <span className="kpi-v num" style={{ color: tone ? toneVar(tone) : undefined }}>{value}{sub && <small>{sub}</small>}</span>
    </div>
  );
}

function Grounding({ g, by }) {
  if (!g) return null;
  const ok = g.verified;
  return (
    <div className={`callout ${ok ? 'callout-pass' : 'callout-warn'}`} style={{ fontSize: 12.5 }}>
      <Icon name={ok ? 'check' : 'alert'} />
      <div>
        <b>{ok ? 'Narrative verified against verdicts' : 'Narrative corrected by verifier'}</b>
        <span className="muted"> · {by === 'llm' ? 'AI-written' : 'deterministic'} plan · covers {fmt(g.failing_rules_covered)}% of failing rules</span>
        {!ok && (
          <div className="muted" style={{ marginTop: 4 }}>
            {g.steps_dropped?.length > 0 && <div>Dropped {g.steps_dropped.length} step(s) citing rules that did not fail.</div>}
            {g.critical_injected?.length > 0 && <div>Added missing critical finding(s): {g.critical_injected.join(', ')}.</div>}
            {g.unsupported_numbers?.length > 0 && <div>Prose cited unsupported score(s): {g.unsupported_numbers.join(', ')}.</div>}
          </div>
        )}
      </div>
    </div>
  );
}

const Overview = ({ report, onTab }) => {
  const { scores, analysis = {}, opinion, standard, timings = {} } = report;
  const counts = scores.rule_counts || {};
  const dims = Object.entries(scores.dimension_scores || {}).map(([k, v]) => ({ name: cap(k), score: v ?? 0 }));
  const fails = Object.entries(scores.rule_results)
    .filter(([, r]) => r.assessable !== false && !r.passed)
    .map(([k, r]) => ({ k, r, loss: (r.weight * (100 - (r.score ?? 0))) / 100 }))
    .sort((a, b) => b.loss - a.loss);
  const steps = analysis.remediation_steps || [];

  const blockers = scores.blockers || [];
  const market = report.market_context;
  const cites = analysis.citations || {};

  return (
    <div className="stack" style={{ gap: 16 }}>
      {blockers.length > 0 && (
        <div className="callout callout-fail">
          <Icon name="alert" />
          <div>
            <b>{blockers.length} blocker{blockers.length > 1 ? 's' : ''} — opinion forced to Adverse.</b>
            <span className="muted"> Prohibited data cannot be offset by partial credit elsewhere: </span>
            {blockers.map(b => <span key={b} className="chip chip-fail chip-mono" style={{ marginLeft: 4 }}>{b}</span>)}
          </div>
        </div>
      )}
      <div className="grid g-hero">
        <div className="card" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12, textAlign: 'center' }}>
          <span className="eyebrow">{standard}</span>
          <ScoreGauge score={scores.health_score} coverage={scores.coverage} />
          <span className={`chip chip-${scoreTone(scores.health_score)}`} style={{ fontSize: 12.5, height: 26, padding: '0 12px' }}>
            {opinion} opinion
          </span>
          <p className="muted" style={{ fontSize: 12.5 }}>{OPINION_TEXT[opinion]}</p>
          <div className="row faint" style={{ fontSize: 11.5, gap: 14 }}>
            <span><span className="dot" style={{ color: toneVar(scoreTone(scores.health_score)) }} /> score</span>
            <span><span className="dot" style={{ color: 'var(--chart-2)' }} /> coverage {fmt(scores.coverage)}%</span>
          </div>
        </div>

        <div className="stack">
          <div className="grid g-4">
            <Kpi label="Binary pass score" value={fmt(scores.binary_score)} sub="/100" />
            <Kpi label="Rules passed" value={counts.passed ?? 0} sub={`/ ${(counts.passed ?? 0) + (counts.failed ?? 0)}`} tone="pass" />
            <Kpi label="Rules failed" value={counts.failed ?? 0} tone={counts.failed ? 'fail' : 'pass'} />
            <Kpi label="Not assessable" value={counts.not_assessable ?? 0} sub="excluded" />
          </div>
          <div className="card" style={{ flex: 1 }}>
            <div className="card-h">
              <div>
                <div className="card-t">Dimension profile</div>
                <div className="card-sub">Graded score per dimension (assessable rules only)</div>
              </div>
              <span className="chip chip-outline">{dims.length} dimensions</span>
            </div>
            <div style={{ width: '100%', height: 230 }}>
              <ResponsiveContainer width="100%" height="100%">
                {dims.length >= 3 ? (
                  <RadarChart data={dims} outerRadius="72%">
                    <PolarGrid />
                    <PolarAngleAxis dataKey="name" tick={{ fontSize: 11.5 }} />
                    <Radar dataKey="score" stroke="var(--chart-1)" fill="var(--chart-1)" fillOpacity={0.22} strokeWidth={2} />
                    <Tooltip formatter={(v) => [`${fmt(v)}`, 'Score']} />
                  </RadarChart>
                ) : (
                  <BarChart data={dims} layout="vertical" margin={{ left: 20, right: 20 }}>
                    <XAxis type="number" domain={[0, 100]} hide />
                    <YAxis dataKey="name" type="category" width={110} axisLine={false} tickLine={false} />
                    <Tooltip formatter={(v) => [`${fmt(v)}`, 'Score']} cursor={{ fill: 'var(--bg-hover)' }} />
                    <Bar dataKey="score" radius={[0, 6, 6, 0]} barSize={22}>
                      {dims.map((d) => <Cell key={d.name} fill={toneVar(scoreTone(d.score))} />)}
                    </Bar>
                  </BarChart>
                )}
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-h">
          <div className="row">
            <div className="feature-ic"><Icon name="spark" /></div>
            <div>
              <div className="card-t">Executive analysis</div>
              <div className="card-sub">{analysis.dataset_type || 'Dataset'} · {analysis.privacy_check}</div>
            </div>
          </div>
          <div className="row-wrap" style={{ gap: 6 }}>
            <span className="chip chip-brand">{analysis.generated_by === 'llm' ? `Gemini · ${analysis.output_mode || 'structured'}` : 'Deterministic advisory'}</span>
            <span className="chip chip-outline">{(analysis.pipeline || []).length || 7}-node pipeline</span>
          </div>
        </div>
        <div className="grid g-ai">
          <div className="stack" style={{ gap: 12 }}>
            <p style={{ fontSize: 15, lineHeight: 1.6 }}>{analysis.executive_summary || 'Analysis unavailable.'}</p>
            {analysis.risk_assessment && (
              <div className="callout callout-fail" style={{ display: 'block' }}>
                <div className="eyebrow" style={{ color: 'var(--fail)', marginBottom: 4 }}>Risk assessment</div>
                {analysis.risk_assessment}
              </div>
            )}
            <Grounding g={analysis.grounding} by={analysis.generated_by} />
            {analysis.note && <p className="faint" style={{ fontSize: 12 }}>{analysis.note}</p>}
          </div>
          <div className="stack" style={{ gap: 8 }}>
            <div className="between">
              <span className="eyebrow">Remediation plan · {steps.length} step(s)</span>
              <button className="btn btn-sm btn-ghost" onClick={() => onTab('rules')}>All rules →</button>
            </div>
            <div className="stack scroll-y" style={{ gap: 8, maxHeight: 360, paddingRight: 4 }}>
              {steps.length === 0 && <div className="empty">No remediation needed — every assessable rule passed.</div>}
              {steps.map((s, i) => (
                <div key={i} className="row" style={{ alignItems: 'flex-start', padding: 12, border: '1px solid var(--border)', borderRadius: 'var(--r-md)', background: 'var(--bg-sunken)' }}>
                  <span className={`prio prio-${s.priority}`}>{s.priority}</span>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 700, fontSize: 13.5 }}>{s.issue}</div>
                    <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>{s.action}</div>
                    <div className="row-wrap" style={{ marginTop: 6, gap: 6 }}>
                      {(s.rule_ids || []).map(id => <span key={id} className="chip chip-mono chip-outline">{id}</span>)}
                      {(s.citations || []).map(c => {
                        const clause = Object.values(cites).flat().find(x => x.id === c);
                        return <span key={c} className="chip chip-brand" title={clause ? `${clause.title}: ${clause.summary}` : c}>
                          <Icon name="book" size={11} /> {c}</span>;
                      })}
                      {s.source === 'verifier' && <span className="chip chip-warn">added by verifier</span>}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {market && !market.error && (
        <div className="card">
          <div className="card-h">
            <div className="row">
              <div className="feature-ic"><Icon name="globe" /></div>
              <div>
                <div className="card-t">Volume normalised to USD</div>
                <div className="card-sub">Per-currency totals (groups under 10 rows pooled) × live ECB / market rates via Apizie</div>
              </div>
            </div>
            <span className="kpi-v num" style={{ fontSize: 22 }}>${Number(market.total_usd).toLocaleString(undefined, { maximumFractionDigits: 0 })}</span>
          </div>
          <div className="row-wrap" style={{ gap: 6 }}>
            {Object.entries(market.by_currency_usd || {}).map(([c, v]) => (
              <span key={c} className="chip chip-outline num">{c} ≈ ${Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 })}</span>
            ))}
          </div>
          <p className="faint" style={{ fontSize: 11.5, marginTop: 8 }}>
            Rates {market.rates_date ? `of ${market.rates_date} ` : ''}from {(market.sources || []).map(s => s.provider).join(', ')} — informational, not part of any verdict.
          </p>
        </div>
      )}

      <div className="grid g-2">
        <div className="card">
          <div className="card-h">
            <span className="card-t">Largest score losses</span>
            <span className="card-sub">weight × shortfall</span>
          </div>
          {fails.length === 0 ? <div className="empty">Nothing failed.</div> : (
            <div className="stack" style={{ gap: 10 }}>
              {fails.slice(0, 6).map(({ k, r, loss }) => (
                <div key={k}>
                  <div className="between" style={{ fontSize: 13 }}>
                    <span className="truncate" style={{ fontWeight: 600 }}>{cap(ruleLabel(k))}</span>
                    <span className="num faint">−{fmt(loss)} pts</span>
                  </div>
                  <div className="bar" style={{ marginTop: 5 }}><i style={{ width: `${Math.min(100, loss / 7 * 100)}%`, background: 'var(--fail)' }} /></div>
                  <div className="faint truncate" style={{ fontSize: 12, marginTop: 3 }}>{r.details}</div>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="card">
          <div className="card-h"><span className="card-t">How this score was produced</span></div>
          <div className="stack" style={{ gap: 10, fontSize: 13 }}>
            {[
              ['db', `Profiled ${report.metadata.total_rows?.toLocaleString()} rows into a ${(JSON.stringify(report.metadata).length / 1024).toFixed(1)} KB projection`, timings.profile_ms ? `${fmt(timings.profile_ms, 0)} ms` : ''],
              ['list', `${Object.keys(scores.rule_results).length} deterministic rules evaluated`, `${fmt(timings.engine_ms, 2)} ms`],
              ['shield', 'Sensitive column names pseudonymised before model access', ''],
              ['book', `${Object.keys(cites).length} failing rule(s) grounded in regulatory clauses (BM25 retrieval)`, ''],
              ['spark', `Remediation by ${analysis.generated_by === 'llm' ? `Gemini (${analysis.models?.reasoning || 'reasoning model'})` : 'templates'}, then mechanically verified`, ''],
              ['code', 'SQL, Great Expectations and dbt fixes generated', ''],
              ['lock', `Signed RSA-PSS · ledger entry #${report.provenance?.ledger_seq ?? '—'}`, ''],
            ].map(([ic, t, v]) => (
              <div key={t} className="row" style={{ justifyContent: 'space-between' }}>
                <span className="row" style={{ gap: 10 }}><Icon name={ic} size={15} style={{ color: 'var(--brand)' }} /> {t}</span>
                <span className="faint num">{v}</span>
              </div>
            ))}
            <div className="divider" style={{ margin: '4px 0' }} />
            <p className="faint" style={{ fontSize: 12 }}>
              Graded score = Σ weight × score / Σ weight over assessable rules. Phase 1 formula for comparison: {fmt(scores.legacy_score)}.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Overview;
