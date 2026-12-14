import { useMemo, useState } from 'react';
import Icon from '../components/Icon';
import { createPortal } from 'react-dom';
import ChatAssistant from '../components/ChatAssistant';
import Overview from '../components/tabs/Overview';
import Matrix from '../components/tabs/Matrix';
import Rules from '../components/tabs/Rules';
import Columns from '../components/tabs/Columns';
import FixKit from '../components/tabs/FixKit';
import Drift from '../components/tabs/Drift';
import Trust from '../components/tabs/Trust';
import { api } from '../lib/api';
import { STANDARDS, downloadJSON } from '../lib/format';
import { generatePDF } from '../utils/reportGenerator';

const Dashboard = ({ report, onReport, history, initialTab = 'overview', cached = {}, pending = [], onSelectStandard }) => {
  const [tab, setTab] = useState(initialTab);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [chatOpen, setChatOpen] = useState(false);

  const { scores, metadata, filename, standard } = report;
  const counts = scores.rule_counts || {};
  const flagged = useMemo(() => Object.values(report.column_map || {}).filter(c => c.sensitive).length, [report]);
  const ready = STANDARDS.filter(s => cached[s]).length;

  // Pre-computed standards switch instantly; anything else is re-scored from the signed profile.
  const rescore = async (std, extra = {}, label = std) => {
    if (!extra.aliases && !extra.baselineFingerprint && onSelectStandard?.(std)) return true;
    setBusy(label);
    setError(null);
    try {
      onReport(await api.reEvaluate(report, std, extra));
      return true;
    } catch (e) {
      setError(`Could not re-evaluate: ${e.message}`);
      return false;
    } finally {
      setBusy(null);
    }
  };

  const TABS = [
    ['overview', 'Overview', 'chart'],
    ['matrix', 'Standards matrix', 'grid'],
    ['rules', 'Rules', 'list', counts.failed],
    ['columns', 'Column intelligence', 'columns', flagged || null],
    ['fix', 'Fix kit', 'code'],
    ['drift', 'Drift & history', 'drift'],
    ['trust', 'Trust & verification', 'key'],
  ];

  return (
    <div className="stack fade-in" style={{ gap: 20 }}>
      <div className="between">
        <div style={{ minWidth: 0 }}>
          <div className="eyebrow">Live run · compliance audit</div>
          <h1 className="truncate" style={{ fontSize: 24, marginTop: 4 }}>{filename}</h1>
          <div className="row-wrap faint" style={{ fontSize: 12.5, marginTop: 6 }}>
            <span className="num">{metadata.total_rows?.toLocaleString()} rows</span>·
            <span className="num">{metadata.total_columns} columns</span>·
            <span>privacy: {metadata.privacy_mode || 'standard'}</span>·
            <span>engine: {metadata.engine}</span>
            {report.aliases && <span className="chip chip-brand">{Object.keys(report.aliases).length} confirmed mapping(s)</span>}
            {report.baseline && <span className="chip chip-outline">drift baseline: {report.baseline.source}</span>}
          </div>
        </div>
        <div className="row-wrap">
          <button className="btn btn-sm" onClick={() => downloadJSON(report, `finaudit_signed_${filename}_${standard.replace(/\W+/g, '_')}.json`)}
            title="Download the signed report as JSON"><Icon name="download" size={14} /> Signed JSON</button>
          <button className="btn btn-sm btn-primary" onClick={() => generatePDF(report)}>
            <Icon name="file" size={14} /> PDF report</button>
        </div>
      </div>

      <div className="between" style={{ gap: 10 }}>
        <div className="seg" role="group" aria-label="Compliance standard">
          {STANDARDS.map(s => (
            <button key={s} aria-pressed={s === standard} onClick={() => s !== standard && rescore(s)} disabled={!!busy}
              title={cached[s] ? 'Pre-computed: opens instantly' : pending.includes(s) ? 'Pre-computing…' : ''}>
              {busy === s ? 'Scoring…' : s.replace(' Transaction', '')}
              {cached[s] && s !== standard && <span className="dot" style={{ color: 'var(--pass)', marginLeft: 6, width: 6, height: 6 }} />}
            </button>
          ))}
        </div>
        <span className={`chip ${ready === STANDARDS.length ? 'chip-pass' : 'chip-outline'}`}>
          {ready === STANDARDS.length ? <><Icon name="check" size={12} /> All 6 standards ready — switching is instant</>
            : <><span className="spinner" style={{ width: 10, height: 10 }} /> Pre-computing standards {ready}/6</>}
        </span>
      </div>

      {error && <div className="callout callout-fail"><Icon name="alert" /> {error}</div>}

      <div className="tabs" role="tablist">
        {TABS.map(([id, label, icon, count]) => (
          <button key={id} role="tab" className="tab" aria-selected={tab === id} onClick={() => setTab(id)}>
            <Icon name={icon} size={15} /> {label}
            {count ? <span className="count">{count}</span> : null}
          </button>
        ))}
      </div>

      <div key={`${tab}-${standard}`} className="fade-in">
        {tab === 'overview' && <Overview report={report} onTab={setTab} />}
        {tab === 'matrix' && <Matrix report={report} onSwitch={(s) => { rescore(s); setTab('overview'); }} />}
        {tab === 'rules' && <Rules report={report} />}
        {tab === 'columns' && <Columns report={report}
          onApplyMappings={(aliases) => rescore(standard, { aliases }, 'mappings')} />}
        {tab === 'fix' && <FixKit report={report} />}
        {tab === 'drift' && <Drift report={report} history={history}
          onScoreWithBaseline={(fp) => rescore(standard, { baselineFingerprint: fp }, 'baseline')} />}
        {tab === 'trust' && <Trust report={report} />}
      </div>

      {busy && (
        <div className="overlay">
          <div className="card row" style={{ padding: '18px 22px' }}>
            <span className="spinner" /> Re-scoring the signed profile{busy === 'mappings' ? ' with your confirmed mappings'
              : busy === 'baseline' ? ' against the selected baseline' : ` against ${busy}`}… no re-upload needed.
          </div>
        </div>
      )}

      {!chatOpen && (
        createPortal(<button className="fab" onClick={() => setChatOpen(true)}><Icon name="chat" /> Ask the auditor</button>, document.body)
      )}
      {chatOpen && <ChatAssistant report={report} onClose={() => setChatOpen(false)} />}
    </div>
  );
};

export default Dashboard;
