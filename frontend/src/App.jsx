import { useCallback, useEffect, useRef, useState } from 'react';
import Layout from './components/Layout';
import Upload from './components/Upload';
import Dashboard from './pages/Dashboard';
import HistoryPage from './pages/HistoryPage';
import VerifyPage from './pages/VerifyPage';
import { clearHistory, loadHistory, loadTheme, saveTheme, saveToHistory } from './lib/storage';
import { api } from './lib/api';
import { STANDARDS } from './lib/format';

const readRoute = () => {
  const h = (window.location.hash || '').replace(/^#\/?/, '');
  if (h.startsWith('verify')) return { page: 'verify', fp: decodeURIComponent(h.split('=')[1] || '') };
  if (h.startsWith('history')) return { page: 'history' };
  if (h.startsWith('live')) return { page: 'live' };
  return { page: 'new' };
};
const go = (page) => { window.location.hash = page === 'new' ? '' : `/${page}`; };

// Reports for one signed profile, keyed by standard. A new profile, a new mapping or a new
// drift baseline starts a new bundle; switching standard inside a bundle is instant.
const bundleKey = (r) => [r.provenance?.record?.metadata_hash, JSON.stringify(r.aliases || null),
  r.baseline?.fingerprint || ''].join('|');

const LIVE_KEY = 'finaudit.live.v1';
const loadLive = () => { try { return JSON.parse(sessionStorage.getItem(LIVE_KEY)) || null; } catch { return null; } };

function App() {
  const [report, setReport] = useState(() => loadLive()?.report || null);
  const [bundle, setBundle] = useState(() => {
    const l = loadLive();
    return l ? { key: l.key, reports: l.reports || {}, pending: [] } : { key: null, reports: {}, pending: [] };
  });
  const [history, setHistory] = useState(loadHistory);
  const [theme, setTheme] = useState(loadTheme);
  const [route, setRoute] = useState(readRoute);
  const [landingTab, setLandingTab] = useState('overview');
  const inflight = useRef(new Set());

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', theme);
    saveTheme(theme);
  }, [theme]);

  // Persist the live run for this tab so a refresh keeps the dashboard (and every computed standard).
  useEffect(() => {
    if (!report) return;
    const save = (reports) => sessionStorage.setItem(LIVE_KEY, JSON.stringify({ report, key: bundle.key, reports }));
    try { save(bundle.reports); } catch { try { save({ [report.standard]: report }); } catch { /* storage full */ } }
  }, [report, bundle.key, bundle.reports]);

  useEffect(() => {
    const onHash = () => setRoute(readRoute());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  // Pre-compute every other standard for this profile in the background (not recorded as audits).
  const prefetch = useCallback(async (base, { wait = false, onProgress, have = {} } = {}) => {
    const key = bundleKey(base);
    const todo = STANDARDS.filter(s => s !== base.standard && !have[s] && !inflight.current.has(`${key}|${s}`));
    todo.forEach(s => inflight.current.add(`${key}|${s}`));
    setBundle(b => (b.key === key ? { ...b, pending: [...new Set([...b.pending, ...todo])] } : b));
    let done = 0;
    const jobs = todo.map(std => api.reEvaluate(base, std, { record: false })
      .then(r => {
        setBundle(b => (b.key === key ? { ...b, reports: { ...b.reports, [std]: r }, pending: b.pending.filter(p => p !== std) } : b));
      })
      .catch(() => setBundle(b => (b.key === key ? { ...b, pending: b.pending.filter(p => p !== std) } : b)))
      .finally(() => { inflight.current.delete(`${key}|${std}`); done += 1; onProgress?.(done, todo.length); }));
    if (wait) await Promise.all(jobs);
  }, []);

  const accept = useCallback((r, { prefetchOthers = true, siblings = {} } = {}) => {
    const key = bundleKey(r);
    // Stored siblings: same signed profile and mapping (each may carry its own drift baseline).
    const profile = (x) => `${x.provenance?.record?.metadata_hash}|${JSON.stringify(x.aliases || null)}`;
    const known = Object.fromEntries(Object.entries(siblings).filter(([, s]) => profile(s) === profile(r)));
    setReport(r);
    setBundle(b => (b.key === key ? { ...b, reports: { ...b.reports, ...known, [r.standard]: r } }
      : { key, reports: { ...known, [r.standard]: r }, pending: [] }));
    setHistory(saveToHistory(r));
    if (prefetchOthers) prefetch(r, { have: known });
  }, [prefetch]);

  const openReport = (r, { tab = 'overview', all = false, siblings } = {}) => {
    setLandingTab(tab);
    accept(r, { prefetchOthers: !all, siblings });
    go('live');
  };

  const selectStandard = (std) => {
    const cached = bundle.reports[std];
    if (cached) { setReport(cached); return true; }
    return false;
  };

  const isDark = theme === 'dark' || (theme === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches);
  const page = route.page === 'live' && !report ? 'new' : route.page;

  return (
    <Layout page={page} report={report} isDark={isDark} onNavigate={go}
      onToggleTheme={() => setTheme(isDark ? 'light' : 'dark')}>
      {page === 'verify' && <VerifyPage fingerprint={route.fp} onBack={() => go(report ? 'live' : 'new')} />}
      {page === 'history' && <HistoryPage onOpen={(r, siblings) => openReport(r, { siblings })} />}
      {page === 'new' && (
        <Upload history={history} onClearHistory={() => setHistory(clearHistory())}
          onComplete={(r) => openReport(r)}
          onCompleteAll={async (r, onProgress) => {
            accept(r, { prefetchOthers: false });
            await prefetch(r, { wait: true, onProgress });
            setLandingTab('matrix');
            go('live');
          }} />
      )}
      {page === 'live' && report && (
        <Dashboard key={bundle.key} report={report} onReport={(r) => accept(r)} history={history}
          initialTab={landingTab} cached={bundle.reports} pending={bundle.pending} onSelectStandard={selectStandard} />
      )}
    </Layout>
  );
}

export default App;
