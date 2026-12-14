import { useEffect, useRef, useState } from 'react';
import Icon from './Icon';
import { api } from '../lib/api';
import { STANDARDS, STANDARD_INFO, fmt, scoreTone, timeAgo } from '../lib/format';

const STEPS = [
  'Parsing file in memory',
  'Profiling statistics + value detectors',
  'Discarding raw records',
  'Evaluating 66 deterministic rules',
  'Retrieving regulatory clauses',
  'AI advisory + narrative verification',
  'Generating SQL / test fixes',
  'Signing report (RSA-PSS)',
];

const FEATURES = [
  ['shield', 'Metadata-only', 'Records are reduced to statistics in memory and discarded. No value reaches the AI.'],
  ['eye', 'Value-level detectors', 'Luhn PANs, LEI check digits, PII inside notes, Benford anomalies: counted inside the boundary.'],
  ['spark', 'Executable fixes', 'Every audit ships a DuckDB fix script, a Great Expectations suite and dbt tests.'],
  ['lock', 'Signed and chained', 'Every report is RSA-PSS signed and appended to a hash-chained audit ledger.'],
];

const ALL = 'All standards';
const SAMPLES = [
  ['governed', 'Dataset 1 — Clean payments', 'A well-kept payments file: masked cards, valid codes, recent dates. Expected: passes.'],
  ['risky', 'Dataset 2 — Risky payments', 'Stored card numbers and CVV, ID numbers in notes, wrong dates, duplicates. Expected: fails.'],
];

const Upload = ({ onComplete, onCompleteAll, history, onClearHistory }) => {
  const [file, setFile] = useState(null);
  const [standard, setStandard] = useState('General Transaction');
  const [privacy, setPrivacy] = useState('standard');
  const [refData, setRefData] = useState(true);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState(0);
  const [allProgress, setAllProgress] = useState(null);
  const [error, setError] = useState(null);
  const [over, setOver] = useState(false);
  const timer = useRef(null);

  useEffect(() => () => clearInterval(timer.current), []);

  const run = async (f = file) => {
    if (!f) return;
    setBusy(true);
    setError(null);
    setStep(0);
    timer.current = setInterval(() => setStep(s => Math.min(s + 1, STEPS.length - 1)), 650);
    try {
      const all = standard === ALL;
      const report = await api.analyze(f, all ? 'General Transaction' : standard, privacy, refData);
      if (all) {
        clearInterval(timer.current);
        setStep(STEPS.length);
        setAllProgress({ done: 1, total: STANDARDS.length });
        await onCompleteAll(report, (done) => setAllProgress({ done: done + 1, total: STANDARDS.length }));
      } else {
        onComplete(report);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      clearInterval(timer.current);
      setBusy(false);
      setAllProgress(null);
    }
  };

  const trySample = async (kind) => {
    try {
      const f = await api.sample(kind);
      setFile(f);
      run(f);
    } catch (e) {
      setError(e.message);
    }
  };

  const reopen = async (h) => {
    setBusy(true);
    setError(null);
    try {
      if (!h.provenance) throw new Error('This saved audit predates signed history; upload the file again.');
      onComplete(await api.reopen(h));
    } catch (e) {
      setError(e.status === 403 ? `The saved profile no longer matches its signature: ${e.message}` : e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack fade-in" style={{ gap: 28 }}>
      <section style={{ maxWidth: 760 }}>
        <h1 className="hero-title">Audit financial data for <em>six regulatory standards</em> without exposing a single record.</h1>
        <p className="muted" style={{ fontSize: 16, marginTop: 14, maxWidth: 640 }}>
          Upload a CSV, JSON, Excel or Parquet extract. FinAUDIT reduces it to a statistical profile, scores it with
          deterministic rules, explains the gaps with AI and signs the result.
        </p>
      </section>

      <section className="grid g-hero" style={{ gridTemplateColumns: 'minmax(0, 1.5fr) minmax(0, 1fr)' }}>
        <div className="card" style={{ padding: 24 }}>
          <label
            className={`drop ${over ? 'is-over' : ''}`}
            onDragOver={(e) => { e.preventDefault(); setOver(true); }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); }}
          >
            <input type="file" accept=".csv,.json,.xlsx,.xls,.parquet" disabled={busy}
              onChange={(e) => { setFile(e.target.files[0] || null); setError(null); }} />
            <div className="drop-icon"><Icon name={file ? 'file' : 'upload'} size={24} /></div>
            {file ? (
              <>
                <div style={{ fontWeight: 700, fontSize: 15 }} className="truncate">{file.name}</div>
                <div className="faint" style={{ marginTop: 4 }}>{(file.size / 1024).toFixed(1)} KB · ready to audit</div>
              </>
            ) : (
              <>
                <div style={{ fontWeight: 700, fontSize: 15 }}>Drop a dataset here or click to browse</div>
                <div className="faint" style={{ marginTop: 4 }}>CSV · JSON · Excel · Parquet · up to 50 MB</div>
              </>
            )}
          </label>

          <div className="grid g-2" style={{ marginTop: 18 }}>
            <div className="stack" style={{ gap: 6 }}>
              <span className="eyebrow">Compliance standard</span>
              <select className="select" value={standard} onChange={(e) => setStandard(e.target.value)} disabled={busy}>
                <option value={ALL}>All standards (compare all six)</option>
                {STANDARDS.map(s => <option key={s}>{s}</option>)}
              </select>
              <span className="faint" style={{ fontSize: 12 }}>
                {standard === ALL ? 'Scores all six standards up front and opens the side-by-side matrix.' : STANDARD_INFO[standard]}
              </span>
            </div>
            <div className="stack" style={{ gap: 6 }}>
              <span className="eyebrow">Privacy mode</span>
              <div className="seg" role="group" aria-label="Privacy mode">
                {[['standard', 'Standard'], ['strict', 'Strict']].map(([v, l]) => (
                  <button key={v} aria-pressed={privacy === v} onClick={() => setPrivacy(v)} disabled={busy}>{l}</button>
                ))}
              </div>
              <span className="faint" style={{ fontSize: 12 }}>
                {privacy === 'strict' ? 'Withholds min/max/mean for every column; rules use counts only.' : 'Extrema withheld only for very small datasets (n < 10).'}
              </span>
            </div>
          </div>

          <label className="row" style={{ marginTop: 14, gap: 10, fontSize: 13, alignItems: 'flex-start' }}>
            <input type="checkbox" checked={refData} onChange={e => setRefData(e.target.checked)} disabled={busy} style={{ marginTop: 3 }} />
            <span>
              <b>Live reference data</b> <span className="faint">(Apizie)</span> — check currencies against today's traded list,
              convert volume to USD with ECB rates, and look up LEIs in GLEIF when the plan allows. Only public reference
              data and distinct LEIs leave the server; never rows.
            </span>
          </label>

          {error && <div className="callout callout-fail" style={{ marginTop: 16 }}><Icon name="alert" /> {error}</div>}

          <button className="btn btn-primary btn-lg" style={{ width: '100%', marginTop: 18 }} disabled={!file || busy} onClick={() => run()}>
            {busy ? <><span className="spinner" style={{ borderTopColor: '#fff' }} /> Auditing…</> : <><Icon name="shield" /> Run compliance audit</>}
          </button>

          <div className="stack" style={{ gap: 8, marginTop: 16 }}>
            <span className="eyebrow">No data handy? Run a synthetic demo dataset (no real people)</span>
            <div className="grid g-2" style={{ gap: 10 }}>
              {SAMPLES.map(([kind, title, desc]) => (
                <button key={kind} className="btn sample-card" onClick={() => trySample(kind)} disabled={busy}>
                  <b>{title}</b><span>{desc}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="stack">
          {busy ? (
            <div className="card">
              <div className="card-t" style={{ marginBottom: 14 }}>{allProgress ? 'Scoring every standard' : 'Audit in progress'}</div>
              {allProgress && <div className="callout callout-info" style={{ marginBottom: 12 }}>
                <span className="spinner" /> {allProgress.done} of {allProgress.total} standards ready…</div>}
              <div className="steps">
                {STEPS.map((s, i) => (
                  <div key={s} className={`step ${i < step ? 'is-done' : i === step ? 'is-active' : ''}`}>
                    {i < step ? <Icon name="check" size={14} /> : i === step ? <span className="spinner" /> : <span className="dot" style={{ opacity: .35, margin: '0 3.5px' }} />}
                    {s}
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="card stack" style={{ gap: 16 }}>
              {FEATURES.map(([ic, t, d]) => (
                <div className="feature" key={t}>
                  <div className="feature-ic"><Icon name={ic} /></div>
                  <div><div style={{ fontWeight: 700 }}>{t}</div><div className="muted" style={{ fontSize: 13 }}>{d}</div></div>
                </div>
              ))}
            </div>
          )}

          {history.length > 0 && (
            <div className="card">
              <div className="card-h">
                <span className="card-t">Recent audits</span>
                <button className="btn btn-sm btn-ghost" onClick={onClearHistory}>Clear</button>
              </div>
              <div className="stack" style={{ gap: 4 }}>
                {history.slice(0, 5).map(h => (
                  <button key={h.id} className="btn btn-ghost" style={{ justifyContent: 'space-between', height: 'auto', padding: '8px 10px' }}
                    onClick={() => reopen(h)} disabled={busy} title="Re-score from the saved profile (no re-upload)">
                    <span className="stack" style={{ gap: 0, alignItems: 'flex-start', minWidth: 0 }}>
                      <span className="truncate" style={{ maxWidth: 220 }}>{h.filename}</span>
                      <span className="faint" style={{ fontSize: 11.5, fontWeight: 500 }}>{h.standard} · {timeAgo(h.date)}</span>
                    </span>
                    <span className={`chip chip-${scoreTone(h.score)}`}>{fmt(h.score)}</span>
                  </button>
                ))}
              </div>
              <p className="faint" style={{ fontSize: 11.5, marginTop: 8 }}>Stored in this browser only. Profiles contain statistics, not records.</p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
};

export default Upload;
