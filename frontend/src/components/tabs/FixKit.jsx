import { useState } from 'react';
import Icon from '../Icon';

const KINDS = [
  ['sql', 'DuckDB fix script', 'finaudit_fix.sql', 'text/sql',
    'Masks or drops prohibited data, normalises formats, de-duplicates and adds governance columns. Run it on a copy first.'],
  ['great_expectations', 'Great Expectations suite', 'finaudit_expectations.json', 'application/json',
    'Locks the fixed state into your data-quality checkpoint so the problem cannot silently return.'],
  ['dbt', 'dbt schema tests', 'finaudit_schema.yml', 'text/yaml',
    'Adds not_null / unique / accepted_values tests to the model in your dbt project.'],
];

function download(text, name, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const FixKit = ({ report }) => {
  const art = report.artifacts || {};
  const [kind, setKind] = useState('sql');
  const [copied, setCopied] = useState(false);
  const current = KINDS.find(k => k[0] === kind);
  const text = art[kind] || '';
  const lines = text ? text.split('\n').length : 0;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard blocked */ }
  };

  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="callout callout-info">
        <Icon name="code" />
        <div>
          <b>Executable remediation.</b> Generated from the failing rules and column names only — no values were used.
          Each fix maps back to a rule id and is signed with the report (the artifact digest is part of the attested record).
        </div>
      </div>
      <div className="grid g-3">
        {KINDS.map(([id, title, , , desc]) => (
          <button key={id} className="heat-cell" aria-current={id === kind} onClick={() => setKind(id)}>
            <div className="row" style={{ gap: 8 }}><Icon name={id === 'sql' ? 'db' : id === 'dbt' ? 'list' : 'check'} /><b>{title}</b></div>
            <div className="faint" style={{ fontSize: 12.5, marginTop: 6 }}>{desc}</div>
          </button>
        ))}
      </div>
      <div className="card" style={{ padding: 0 }}>
        <div className="between" style={{ padding: '12px 16px', borderBottom: '1px solid var(--border)' }}>
          <div className="row" style={{ gap: 8 }}>
            <span className="card-t">{current[1]}</span>
            <span className="chip chip-outline num">{lines} lines</span>
            {kind !== 'great_expectations' && <span className="chip chip-outline mono">table: {art.table || 'dataset'}</span>}
          </div>
          <div className="row" style={{ gap: 8 }}>
            <button className="btn btn-sm" onClick={copy} disabled={!text}><Icon name="copy" size={14} /> {copied ? 'Copied' : 'Copy'}</button>
            <button className="btn btn-sm btn-primary" onClick={() => download(text, current[2], current[3])} disabled={!text}>
              <Icon name="download" size={14} /> {current[2]}
            </button>
          </div>
        </div>
        <pre className="mono" style={{ margin: 0, padding: 16, fontSize: 12, lineHeight: 1.55, maxHeight: 520, overflow: 'auto',
          background: 'var(--bg-sunken)', color: 'var(--text)', whiteSpace: 'pre' }}>
          {text || 'Nothing to generate for this standard.'}
        </pre>
      </div>
      <p className="faint" style={{ fontSize: 12 }}>
        The same files are produced in CI by <code>finaudit audit … --sql-fix fix.sql --expectations ge.json --dbt schema.yml</code>.
      </p>
    </div>
  );
};

export default FixKit;
