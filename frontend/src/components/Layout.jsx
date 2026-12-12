import Icon from './Icon';

const Layout = ({ children, hasData, isDark, onToggleTheme, onReset, onVerify, onExportPDF, onExportJSON }) => (
  <div className="shell">
    <header className="topbar">
      <div className="wrap topbar-inner">
        <button className="brand btn-ghost" onClick={onReset} style={{ border: 0, background: 'none', cursor: 'pointer', color: 'var(--text)', padding: 0 }}
          aria-label="FinAUDIT home">
          <span className="brand-mark">F</span>
          FinAUDIT <small>v2.1</small>
        </button>
        <nav className="row" style={{ gap: 8 }}>
          <button className="btn btn-sm btn-ghost" onClick={onVerify} title="Verify a signed report">
            <Icon name="shield" size={14} /><span className="hide-sm">Verify</span>
          </button>
          {hasData && (
            <>
              <button className="btn btn-sm hide-sm" onClick={onExportJSON} title="Download the signed report as JSON">
                <Icon name="download" size={14} /> Signed JSON
              </button>
              <button className="btn btn-sm" onClick={onExportPDF} aria-label="Download PDF report">
                <Icon name="file" size={14} /><span className="hide-sm">PDF report</span>
              </button>
              <button className="btn btn-sm btn-primary" onClick={onReset} aria-label="New audit">
                <Icon name="plus" size={14} /><span className="hide-sm">New audit</span>
              </button>
            </>
          )}
          <button className="btn btn-sm icon-btn btn-ghost" onClick={onToggleTheme} aria-label="Toggle dark mode" title="Toggle theme">
            <Icon name={isDark ? 'sun' : 'moon'} size={16} />
          </button>
        </nav>
      </div>
    </header>
    <main className="main">
      <div className="wrap">{children}</div>
    </main>
    <footer className="footer">
      <div className="wrap">
        <span>FinAUDIT · agentic, privacy-preserving financial data governance · RSA-PSS signed</span>
        <span>Raw records never leave the upload request.</span>
      </div>
    </footer>
  </div>
);

export default Layout;
