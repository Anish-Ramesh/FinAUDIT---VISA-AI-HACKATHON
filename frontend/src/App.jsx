import { useEffect, useState } from 'react';
import Layout from './components/Layout';
import Upload from './components/Upload';
import Dashboard from './pages/Dashboard';
import VerifyPage from './pages/VerifyPage';
import { generatePDF } from './utils/reportGenerator';
import { clearHistory, loadHistory, loadTheme, saveTheme, saveToHistory } from './lib/storage';
import { downloadJSON } from './lib/format';

const readHash = () => {
  const h = window.location.hash || '';
  if (!h.startsWith('#verify')) return { page: 'app', fp: '' };
  return { page: 'verify', fp: decodeURIComponent(h.split('=')[1] || '') };
};

function App() {
  const [report, setReport] = useState(null);
  const [history, setHistory] = useState(loadHistory);
  const [theme, setTheme] = useState(loadTheme);
  const [route, setRoute] = useState(readHash);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', theme);
    saveTheme(theme);
  }, [theme]);

  useEffect(() => {
    const onHash = () => setRoute(readHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const accept = (r) => {
    setReport(r);
    setHistory(saveToHistory(r));
  };
  const goHome = () => { window.location.hash = ''; setReport(null); };
  const isDark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches);

  return (
    <Layout
      hasData={!!report && route.page === 'app'}
      isDark={isDark}
      onToggleTheme={() => setTheme(isDark ? 'light' : 'dark')}
      onReset={goHome}
      onVerify={() => { window.location.hash = 'verify'; }}
      onExportPDF={() => report && generatePDF(report)}
      onExportJSON={() => report && downloadJSON(report, `finaudit_signed_${report.filename}_${report.standard.replace(/\W+/g, '_')}.json`)}
    >
      {route.page === 'verify' ? (
        <VerifyPage fingerprint={route.fp} onBack={goHome} />
      ) : !report ? (
        <Upload onComplete={accept} history={history} onClearHistory={() => setHistory(clearHistory())} />
      ) : (
        <Dashboard report={report} onReport={accept} history={history} />
      )}
    </Layout>
  );
}

export default App;
