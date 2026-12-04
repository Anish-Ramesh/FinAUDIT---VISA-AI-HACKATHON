import { useMemo, useState } from 'react';
import Icon from '../components/Icon';
import ChatAssistant from '../components/ChatAssistant';
import Overview from '../components/tabs/Overview';
import Matrix from '../components/tabs/Matrix';
import Rules from '../components/tabs/Rules';
import Columns from '../components/tabs/Columns';
import Drift from '../components/tabs/Drift';
import Trust from '../components/tabs/Trust';
import { api } from '../lib/api';
import { STANDARDS } from '../lib/format';

const Dashboard = ({ report, onReport, history }) => {
  const [tab, setTab] = useState('overview');
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [chatOpen, setChatOpen] = useState(false);

  const { scores, metadata, filename, standard } = report;
  const counts = scores.rule_counts || {};
  const flagged = useMemo(() => Object.values(report.column_map || {}).filter(c => c.sensitive).length, [report]);

  const switchStandard = async (std, baseline = null) => {
    if (std === standard && !baseline) return;
    setBusy(std);
    setError(null);
    try {
      onReport(await api.reEvaluate(metadata, std, filename, baseline));
    } catch (e) {
      setError(`Could not re-evaluate: ${e.message}`);
    } finally {
      setBusy(null);
    }
  };

  const TABS = [
    ['overview', 'Overview', 'chart'],
    ['matrix', 'Standards matrix', 'grid'],
    ['rules', 'Rules', 'list', counts.failed],
    ['columns', 'Column intelligence', 'columns', flagged || null],
    ['drift', 'Schema drift', 'drift'],
    ['trust', 'Trust & verification', 'key'],
  ];

  return (
    <div className="stack fade-in" style={{ gap: 20 }}>
      <div className="between">
        <div style={{ minWidth: 0 }}>
          <div className="eyebrow">Compliance audit</div>
          <h1 className="truncate" style={{ fontSize: 24, marginTop: 4 }}>{filename}</h1>
          <div className="row-wrap faint" style={{ fontSize: 12.5, marginTop: 6 }}>
            <span className="num">{metadata.total_rows?.toLocaleString()} rows</span>·
            <span className="num">{metadata.total_columns} columns</span>·
            <span>privacy: {metadata.privacy_mode || 'standard'}</span>
            {report.baseline_used && <span className="chip chip-brand">scored against baseline</span>}
          </div>
        </div>
        <div className="stack" style={{ gap: 6, alignItems: 'flex-end' }}>
          <span className="eyebrow">Standard</span>
          <div className="seg" role="group" aria-label="Compliance standard">
            {STANDARDS.map(s => (
              <button key={s} aria-pressed={s === standard} onClick={() => switchStandard(s)} disabled={!!busy}>
                {busy === s ? 'Scoring…' : s.replace(' Transaction', '')}
              </button>
            ))}
          </div>
        </div>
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
        {tab === 'matrix' && <Matrix report={report} onSwitch={(s) => { switchStandard(s); setTab('overview'); }} />}
        {tab === 'rules' && <Rules report={report} />}
        {tab === 'columns' && <Columns report={report} />}
        {tab === 'drift' && <Drift report={report} history={history} onScoreWithBaseline={(b) => switchStandard(standard, b)} />}
        {tab === 'trust' && <Trust report={report} />}
      </div>

      {busy && (
        <div className="overlay">
          <div className="card row" style={{ padding: '18px 22px' }}>
            <span className="spinner" /> Re-scoring the saved profile against <b>{busy}</b>… no re-upload needed.
          </div>
        </div>
      )}

      {!chatOpen && (
        <button className="fab" onClick={() => setChatOpen(true)}><Icon name="chat" /> Ask the auditor</button>
      )}
      {chatOpen && <ChatAssistant report={report} onClose={() => setChatOpen(false)} />}
    </div>
  );
};

export default Dashboard;
