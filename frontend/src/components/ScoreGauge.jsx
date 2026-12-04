import { fmt, scoreTone, toneVar } from '../lib/format';

export default function ScoreGauge({ score, coverage, size = 180, label = 'Compliance score' }) {
  const r = size / 2 - 12;
  const c = 2 * Math.PI * r;
  const pct = Math.max(0, Math.min(100, score || 0)) / 100;
  const cov = Math.max(0, Math.min(100, coverage ?? 100)) / 100;
  const r2 = r - 14;
  const c2 = 2 * Math.PI * r2;
  const color = toneVar(scoreTone(score));
  return (
    <div style={{ position: 'relative', width: size, height: size }} role="img"
      aria-label={`${label} ${fmt(score)} out of 100, coverage ${fmt(coverage)} percent`}>
      <svg width={size} height={size} style={{ transform: 'rotate(-90deg)' }}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--bg-sunken)" strokeWidth="10" />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth="10" strokeLinecap="round"
          strokeDasharray={`${c * pct} ${c}`} style={{ transition: 'stroke-dasharray .8s ease' }} />
        <circle cx={size / 2} cy={size / 2} r={r2} fill="none" stroke="var(--bg-sunken)" strokeWidth="4" />
        <circle cx={size / 2} cy={size / 2} r={r2} fill="none" stroke="var(--chart-2)" strokeWidth="4" strokeLinecap="round"
          strokeDasharray={`${c2 * cov} ${c2}`} opacity=".8" />
      </svg>
      <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', textAlign: 'center' }}>
        <div>
          <div className="num" style={{ fontSize: size * 0.22, fontWeight: 800, letterSpacing: '-0.04em', lineHeight: 1, color }}>{fmt(score)}</div>
          <div className="faint" style={{ fontSize: 11.5, marginTop: 4 }}>of 100</div>
        </div>
      </div>
    </div>
  );
}
