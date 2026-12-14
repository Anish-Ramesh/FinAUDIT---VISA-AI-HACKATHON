import Icon from './Icon';

const NAV = [
  ['new', 'New audit', 'plus'],
  ['live', 'Live run', 'chart'],
  ['history', 'History', 'list'],
  ['verify', 'Verify a report', 'shield'],
];

const Layout = ({ children, page, report, isDark, onToggleTheme, onNavigate }) => (
  <div className="app">
    <aside className="sidenav" aria-label="Main navigation">
      <button className="brand sidenav-brand" onClick={() => onNavigate('new')} aria-label="FinAUDIT home">
        <span className="brand-mark">F</span>
        <span className="sidenav-label">FinAUDIT</span>
      </button>
      <nav className="sidenav-items">
        {NAV.map(([id, label, icon]) => {
          const disabled = id === 'live' && !report;
          return (
            <button key={id} className="sidenav-item" aria-current={page === id ? 'page' : undefined}
              disabled={disabled} onClick={() => onNavigate(id)} title={label}>
              <Icon name={icon} size={17} />
              <span className="sidenav-label">
                {label}
                {id === 'live' && report && <small className="truncate">{report.filename}</small>}
              </span>
            </button>
          );
        })}
      </nav>
      <div className="sidenav-foot">
        <button className="sidenav-item" onClick={onToggleTheme} title="Toggle theme" aria-label="Toggle dark mode">
          <Icon name={isDark ? 'sun' : 'moon'} size={17} />
          <span className="sidenav-label">{isDark ? 'Light mode' : 'Dark mode'}</span>
        </button>
        <p className="sidenav-label sidenav-note">Metadata only · RSA-PSS signed · raw records never leave the request</p>
      </div>
    </aside>
    <main className="app-main">
      <div className="wrap">{children}</div>
    </main>
  </div>
);

export default Layout;
