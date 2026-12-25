import React, { useCallback, useEffect, useState } from 'react';
import { fetchDesk, runAgent, type DeskAgent, type DeskView, type Outcome } from '../api/agentDesk';
import { formatDateTime } from '../utils/datetime';

/**
 * What DISHA's four daily agents' cards share (24 Dec 2026): the gradient banner
 * with its stat tiles and "Run now", the outcome pill, a sparkline and a ring gauge.
 */

export const Icon: React.FC<{ name: string; className?: string; style?: React.CSSProperties }> = ({ name, className = '', style }) =>
  <span className={`material-symbols-outlined ${className}`} style={style} aria-hidden="true">{name}</span>;

export const GRADIENT: Record<DeskAgent, string> = {
  daily_brief: 'linear-gradient(120deg, #0a3543 0%, #16435a 55%, #1d5a6e 100%)',
  lead_priority: 'linear-gradient(120deg, #3b1320 0%, #6e2135 50%, #a8432f 100%)',
  dropoff_rescuer: 'linear-gradient(120deg, #2e1065 0%, #5b21b6 55%, #7c3aed 100%)',
  campaign_planner: 'linear-gradient(120deg, #052e2b 0%, #065f46 55%, #0f766e 100%)',
};
export const AGENT_ICON: Record<DeskAgent, string> = {
  daily_brief: 'wb_sunny', lead_priority: 'local_fire_department',
  dropoff_rescuer: 'health_and_safety', campaign_planner: 'event_upcoming',
};

/** The agent's latest view; every card on a page shares one request. */
export function useDesk<V extends DeskView<unknown>>(agent: DeskAgent) {
  const [view, setView] = useState<V | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback((fresh = false) => {
    fetchDesk(fresh).then(all => setView(all[agent] as V)).catch(e => setError(String(e.message || e)));
  }, [agent]);
  useEffect(() => { load(); }, [load]);
  return { view, setView, error, reload: () => load(true) };
}

interface Tile { label: string; value: React.ReactNode; hint?: string }

export const AgentBanner: React.FC<{
  agent: DeskAgent; view: DeskView<unknown>; title?: string; subtitle: React.ReactNode; tiles?: Tile[];
  onRan: (v: DeskView<unknown>) => void; compact?: boolean;
  /** In a popup: room at the top right for its close button. */
  roomForClose?: boolean;
}> = ({ agent, view, title, subtitle, tiles = [], onRan, compact, roomForClose }) => {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = () => {
    setBusy(true); setErr(null);
    runAgent<DeskView<unknown>>(agent).then(onRan).catch(e => setErr(String(e.message || e))).finally(() => setBusy(false));
  };
  return (
    <div className={`relative overflow-hidden text-white ${compact ? 'px-4 py-3' : 'px-5 py-4'} ${roomForClose ? 'pr-14' : ''}`} style={{ background: GRADIENT[agent] }}>
      <div className="pointer-events-none absolute -right-10 -top-12 h-40 w-40 rounded-full bg-white/10 blur-2xl" />
      <div className="relative flex flex-wrap items-center gap-3">
        <span className="h-10 w-10 rounded-xl bg-white/15 ring-1 ring-white/20 flex items-center justify-center shrink-0">
          <Icon name={AGENT_ICON[agent]} className="text-[22px]" style={{ color: '#f9ab10' }} />
        </span>
        <div className="flex-1 min-w-[200px]">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-[15px] font-bold tracking-tight">{title || view.label}</h2>
            <span className="text-[10.5px] uppercase tracking-wider font-semibold px-1.5 py-0.5 rounded bg-white/15">Rules · no AI</span>
            {!view.enabled && <span className="text-[10.5px] uppercase tracking-wider font-semibold px-1.5 py-0.5 rounded bg-rose-500/80">Switched off</span>}
          </div>
          <p className="text-[12.5px] text-white/80 mt-0.5">{subtitle}</p>
        </div>
        <div className="flex items-center gap-2">
          {view.generated_at && (
            <span className="text-[11px] text-white/70 flex items-center gap-1">
              <Icon name="schedule" className="text-[14px]" />
              {view.trigger === 'manual' ? 'Run' : 'Morning run'} {formatDateTime(view.generated_at)}
            </span>
          )}
          {view.can_act && view.enabled && (
            <button onClick={run} disabled={busy}
              className="inline-flex items-center gap-1 rounded-lg bg-white/15 hover:bg-white/25 ring-1 ring-white/25 px-2.5 py-1 text-[12px] font-semibold cursor-pointer disabled:opacity-60">
              <Icon name={busy ? 'progress_activity' : 'play_arrow'} className={`text-[16px] ${busy ? 'animate-spin' : ''}`} />
              {busy ? 'Running…' : 'Run now'}
            </button>
          )}
        </div>
      </div>
      {tiles.length > 0 && (
        <div className="relative mt-3 grid gap-2" style={{ gridTemplateColumns: `repeat(${Math.min(tiles.length, 4)}, minmax(0, 1fr))` }}>
          {tiles.map(t => (
            <div key={t.label} className="rounded-lg bg-white/10 ring-1 ring-white/10 px-3 py-2" title={t.hint}>
              <div className="text-[10.5px] uppercase tracking-wider text-white/70">{t.label}</div>
              <div className="text-lg font-bold tabular-nums" style={{ color: '#f9ab10' }}>{t.value}</div>
            </div>
          ))}
        </div>
      )}
      {err && <div className="relative mt-2 text-[12px] text-rose-200 flex items-center gap-1"><Icon name="error" className="text-[15px]" />{err}</div>}
    </div>
  );
};

const PILL: Record<Outcome, { label: string; icon: string; cls: string }> = {
  pending: { label: 'Waiting', icon: 'hourglass_top', cls: 'bg-slate-800 text-slate-300 border-slate-700' },
  accepted: { label: 'Done', icon: 'task_alt', cls: 'bg-emerald-950 text-emerald-300 border-emerald-800/60' },
  edited: { label: 'Changed', icon: 'edit', cls: 'bg-amber-950 text-amber-300 border-amber-800/60' },
  rejected: { label: 'Turned down', icon: 'block', cls: 'bg-rose-950 text-rose-300 border-rose-800/60' },
  failed: { label: 'Failed', icon: 'error', cls: 'bg-rose-950 text-rose-300 border-rose-800/60' },
};
const VERDICT_LABEL: Record<string, string> = {
  called: 'Called', not_useful: 'Not useful', approved: 'Approved', rejected: 'Rejected',
  planned: 'Planned', not_now: 'Not now', useful: 'Useful',
};

export const OutcomePill: React.FC<{ outcome?: Outcome; verdict?: string | null }> = ({ outcome = 'pending', verdict }) => {
  const p = PILL[outcome] || PILL.pending;
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${p.cls}`}>
      <Icon name={p.icon} className="text-[13px]" />{(verdict && VERDICT_LABEL[verdict]) || p.label}
    </span>
  );
};

export const Sparkline: React.FC<{ values: number[]; color: string; width?: number; height?: number; fluid?: boolean }> = ({ values, color, width = 92, height = 28, fluid }) => {
  if (!values.length) return null;
  const max = Math.max(...values, 1);
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const pts = values.map((v, i) => [i * step, height - 3 - (v / max) * (height - 6)]);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area = `${line} L${width},${height} L0,${height} Z`;
  const id = `spark-${color.replace(/[^a-z0-9]/gi, '')}`;
  return (
    <svg width={fluid ? '100%' : width} height={height} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.35" /><stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${id})`} />
      <path d={line} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
      {!fluid && <circle cx={pts[pts.length - 1][0]} cy={pts[pts.length - 1][1]} r="2.6" fill={color} />}
    </svg>
  );
};

export const Ring: React.FC<{ value: number; max: number; color: string; size?: number; label?: React.ReactNode }> = ({ value, max, color, size = 54, label }) => {
  const r = (size - 8) / 2;
  const c = 2 * Math.PI * r;
  const share = max > 0 ? Math.min(1, value / max) : 0;
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="currentColor" strokeWidth="6" className="text-slate-800" />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth="6" strokeLinecap="round"
          strokeDasharray={`${c * share} ${c}`} />
      </svg>
      <div className="absolute inset-0 flex items-center justify-center text-[12px] font-bold tabular-nums text-slate-100">{label ?? value}</div>
    </div>
  );
};

export const EmptyRun: React.FC<{ view: DeskView<unknown>; what: string }> = ({ view, what }) => (
  <div className="px-4 py-6 text-center text-[13px] text-slate-400">
    <Icon name={view.enabled ? 'hourglass_empty' : 'toggle_off'} className="text-[28px] text-slate-500 block mx-auto mb-1" />
    {view.enabled
      ? <>No {what} yet. It runs every morning after 7:00 IST{view.can_act ? ', or press Run now.' : '.'}</>
      : <>This agent is switched off by the admin (Agent switches).</>}
  </div>
);
