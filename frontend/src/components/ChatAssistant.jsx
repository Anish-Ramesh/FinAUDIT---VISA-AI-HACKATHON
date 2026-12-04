import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import Icon from './Icon';
import { api } from '../lib/api';

const SUGGESTIONS = [
  'What is the audit opinion and why?',
  'Which failures carry the most regulatory risk?',
  'Which rules could not be assessed, and why?',
  'What should we fix first to pass PCI DSS?',
];

const ChatAssistant = ({ report, onClose }) => {
  const [messages, setMessages] = useState([
    { role: 'assistant', text: `I'm the independent auditor for **${report.filename}** (${report.standard}). I answer only from the signed audit record.` },
  ]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const end = useRef(null);

  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }); }, [messages, busy]);
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const send = async (q = input) => {
    const question = q.trim();
    if (!question || busy) return;
    setInput('');
    const history = messages.slice(1);
    setMessages(m => [...m, { role: 'user', text: question }]);
    setBusy(true);
    try {
      const ctx = { standard: report.standard, scores: report.scores, metadata: report.metadata, analysis: report.analysis };
      const res = await api.chat(question, ctx, history);
      setMessages(m => [...m, { role: 'assistant', text: res.response }]);
    } catch (e) {
      setMessages(m => [...m, { role: 'assistant', text: `Could not reach the auditor: ${e.message}` }]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="Auditor chat">
        <div className="between" style={{ padding: 16, borderBottom: '1px solid var(--border)' }}>
          <div className="row">
            <div className="feature-ic"><Icon name="chat" /></div>
            <div><div className="card-t">Independent auditor</div><div className="card-sub">Grounded in this report · sensitive names pseudonymised</div></div>
          </div>
          <button className="btn btn-ghost icon-btn" onClick={onClose} aria-label="Close chat"><Icon name="x" /></button>
        </div>
        <div className="stack scroll-y" style={{ flex: 1, padding: 16, gap: 10 }}>
          {messages.map((m, i) => (
            <div key={i} className={`msg ${m.role === 'user' ? 'msg-user' : 'msg-bot'}`}>
              <ReactMarkdown>{m.text}</ReactMarkdown>
            </div>
          ))}
          {busy && <div className="msg msg-bot row" style={{ gap: 8 }}><span className="spinner" /> Reviewing the audit record…</div>}
          {messages.length === 1 && (
            <div className="stack" style={{ gap: 6, marginTop: 6 }}>
              {SUGGESTIONS.map(s => <button key={s} className="btn btn-sm" style={{ justifyContent: 'flex-start' }} onClick={() => send(s)}>{s}</button>)}
            </div>
          )}
          <div ref={end} />
        </div>
        <form className="row" style={{ padding: 12, borderTop: '1px solid var(--border)', gap: 8 }} onSubmit={(e) => { e.preventDefault(); send(); }}>
          <input className="input" style={{ flex: 1, height: 40 }} placeholder="Ask about scores, rules or remediation…"
            value={input} onChange={e => setInput(e.target.value)} autoFocus />
          <button className="btn btn-primary icon-btn" style={{ height: 40, width: 40 }} disabled={busy || !input.trim()} aria-label="Send"><Icon name="send" /></button>
        </form>
      </aside>
    </>
  );
};

export default ChatAssistant;
