import React, { useState } from 'react';
import { sendVerdict, type BriefView } from '../api/agentDesk';
import { AgentBanner, EmptyRun, Icon, OutcomePill, Sparkline, useDesk } from './AgentDeskBits';

/**
 * Daily Brief Agent on the Dashboard (24 Dec 2026): yesterday in six numbers with their
 * change against the day before and a 7-day line, then what to do today.
 */

const TINT: Record<string, string> = {
  sent: '#38bdf8', replies: '#a78bfa', documents: '#f9ab10', applications: '#34d399',
  followups: '#f472b6', agent_actions: '#60a5fa',
};
const TONE: Record<string, string> = {
  bad: 'bg-rose-950 text-rose-300 border-rose-800/60', warn: 'bg-amber-950 text-amber-300 border-amber-800/60',
  good: 'bg-emerald-950 text-emerald-300 border-emerald-800/60', info: 'bg-sky-950 text-sky-300 border-sky-800/60',
};

const Delta: React.FC<{ d: number | null }> = ({ d }) => {
  if (d === null) return <span className="text-[11px] text-slate-500">no change</span>;
  const up = d > 0, flat = d === 0;
  return (
    <span className={`inline-flex items-center text-[11px] font-semibold ${flat ? 'text-slate-400' : up ? 'text-emerald-400' : 'text-rose-400'}`}>
      <Icon name={flat ? 'trending_flat' : up ? 'trending_up' : 'trending_down'} className="text-[15px]" />
      {flat ? '0%' : `${up ? '+' : ''}${Math.round(d * 100)}%`}
    </span>
  );
};

const dayName = (iso: string) => new Date(`${iso}T12:00:00+05:30`).toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'short' });

export const DailyBriefCard: React.FC = () => {
  const { view, setView } = useDesk<BriefView>('daily_brief');
  const [busy, setBusy] = useState(false);
  if (!view) return null;
  const r = view.result;

  const verdict = (v: 'useful' | 'not_useful') => {
    setBusy(true);
    sendVerdict('daily_brief', 'brief', v)
      .then(x => setView({ ...view, result: r ? { ...r, outcome: x.outcome, verdict: x.verdict } : r }))
      .finally(() => setBusy(false));
  };

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 shadow-sm overflow-hidden">
      <AgentBanner agent="daily_brief" view={view} title="Good morning — your Daily Brief"
        subtitle={r ? <>Yesterday, {dayName(r.day)}, against the day before; and what to do today.</> : view.does}
        onRan={v => setView(v as BriefView)} compact />
      {!r ? <EmptyRun view={view} what="brief" /> : (
        <div className="p-4 space-y-4">
          <div className="grid gap-3 grid-cols-2 md:grid-cols-3 xl:grid-cols-6">
            {r.cards.map(c => (
              <div key={c.key} className="rounded-xl border border-slate-800 bg-slate-950/50 p-3 flex flex-col gap-1.5">
                <div className="flex items-center gap-1.5 text-[11.5px] text-slate-400">
                  <span className="h-6 w-6 rounded-md flex items-center justify-center" style={{ background: `${TINT[c.key]}22`, color: TINT[c.key] }}>
                    <Icon name={c.icon} className="text-[15px]" />
                  </span>
                  <span className="truncate">{c.label}</span>
                </div>
                <div className="flex items-baseline gap-2 flex-wrap">
                  <div className="text-2xl font-bold tabular-nums text-slate-100 leading-none">{c.yesterday.toLocaleString('en-IN')}</div>
                  <div className="flex items-center gap-1.5 whitespace-nowrap"><Delta d={c.delta} /><span className="text-[10.5px] text-slate-500">vs {c.before}</span></div>
                </div>
                <Sparkline values={c.series} color={TINT[c.key] || '#38bdf8'} width={120} height={26} fluid />
                {c.people !== undefined && <div className="text-[11px] text-slate-500">{c.people} {c.people === 1 ? 'person' : 'people'} wrote</div>}
              </div>
            ))}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3.5">
            <div className="flex items-center gap-2 mb-2.5">
              <span className="h-7 w-7 rounded-md bg-amber-950 text-amber-300 flex items-center justify-center"><Icon name="checklist" className="text-[16px]" /></span>
              <h3 className="text-[13px] font-semibold text-slate-100 flex-1">Today</h3>
              {view.can_act && r.outcome === 'pending' ? (
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] text-slate-500">Was this brief useful?</span>
                  <button disabled={busy} onClick={() => verdict('useful')} className="rounded-md border border-emerald-800/60 bg-emerald-950 text-emerald-300 px-2 py-0.5 text-[11px] font-semibold cursor-pointer inline-flex items-center gap-1"><Icon name="thumb_up" className="text-[13px]" />Useful</button>
                  <button disabled={busy} onClick={() => verdict('not_useful')} className="rounded-md border border-slate-700 bg-slate-800 text-slate-300 px-2 py-0.5 text-[11px] font-semibold cursor-pointer inline-flex items-center gap-1"><Icon name="thumb_down" className="text-[13px]" />Not useful</button>
                </div>
              ) : r.outcome && r.outcome !== 'pending' ? <OutcomePill outcome={r.outcome} verdict={r.verdict} /> : null}
            </div>
            {r.today.length ? (
              <ul className="grid gap-2 md:grid-cols-2">
                {r.today.map(t => (
                  <li key={t.key}>
                    <a href={`#${t.tab}`} className={`flex items-center gap-2.5 rounded-lg border px-3 py-2 text-[12.5px] hover:brightness-110 ${TONE[t.tone]}`}>
                      <Icon name={t.icon} className="text-[18px]" />
                      <span className="flex-1">{t.text}</span>
                      <Icon name="arrow_forward" className="text-[16px] opacity-70" />
                    </a>
                  </li>
                ))}
              </ul>
            ) : <div className="text-[12.5px] text-emerald-300 flex items-center gap-1.5"><Icon name="verified" className="text-[16px]" />Nothing waiting: a clear day.</div>}
          </div>
        </div>
      )}
    </section>
  );
};
