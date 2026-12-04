import { useEffect, useState } from 'react';
import Layout from './components/Layout';
import Upload from './components/Upload';
import Dashboard from './pages/Dashboard';
import { generatePDF } from './utils/reportGenerator';
import { clearHistory, loadHistory, loadTheme, saveTheme, saveToHistory } from './lib/storage';
import { downloadJSON } from './lib/format';

function App() {
  const [report, setReport] = useState(null);
  const [history, setHistory] = useState(loadHistory);
  const [theme, setTheme] = useState(loadTheme);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', theme);
    saveTheme(theme);
  }, [theme]);

  const accept = (r) => {
    setReport(r);
    setHistory(saveToHistory(r));
  };

  const isDark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches);

  return (
    <Layout
      hasData={!!report}
      isDark={isDark}
      onToggleTheme={() => setTheme(isDark ? 'light' : 'dark')}
      onReset={() => setReport(null)}
      onExportPDF={() => report && generatePDF(report)}
      onExportJSON={() => report && downloadJSON(report, `finaudit_signed_${report.filename}_${report.standard.replace(/\W+/g, '_')}.json`)}
    >
      {!report ? (
        <Upload onComplete={accept} history={history} onClearHistory={() => setHistory(clearHistory())} />
      ) : (
        <Dashboard report={report} onReport={accept} history={history} />
      )}
    </Layout>
  );
}

export default App;
