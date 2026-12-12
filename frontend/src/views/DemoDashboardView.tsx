import React, { useCallback, useEffect, useState } from 'react';
import type { NavTab } from '../components/Header';
import { fetchDemoSummary, maskNumber, type DemoSummary } from '../api/demo';

/**
 * The demo account's dashboard (12 Dec 2026): the messages DISHA has sent and
 * the leads estimated from them. The estimate is always labelled as one, so
 * a client never takes it for a measured result.
 */
export const DemoDashboardView: React.FC<{ onNavigate: (tab: NavTab) => void }> = ({ onNavigate }) => {
  const [data, setData] = useState<DemoSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    fetchDemoSummary().then(d => { setData(d); setError(null); }).catch(e => setError(e.message));
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);

  const sent = data?.messages_sent ?? 0;
  const leads = data?.estimated_leads ?? 0;
  const pct = Math.round((data?.lead_rate ?? 0.03) * 1000) / 10;
  const R = 46, C = 2 * Math.PI * R;
  // The ring shows the rate on a 0-10% scale, so 3% reads as a visible arc.
  const arc = Math.min(1, (data?.lead_rate ?? 0.03) / 0.1);
  const n = (v: number) => v.toLocaleString('en-IN');

  return (
    <div className="flex-1 p-4 lg:p-6 flex flex-col gap-6 overflow-y-auto select-none bg-slate-950 text-slate-100 [&>*]:shrink-0">
      <section className="relative overflow-hidden rounded-2xl shadow-md text-white"
        style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 55%, #1d5a6e 100%)' }}>
        <span className="material-symbols-outlined absolute -right-10 -bottom-16 text-[260px] text-white/5 pointer-events-none select-none">forum</span>
        <div className="relative p-6 flex flex-wrap items-center gap-6">
          <div className="relative h-[124px] w-[124px] shrink-0">
            <svg viewBox="0 0 110 110" className="h-full w-full -rotate-90" aria-hidden="true">
              <circle cx="55" cy="55" r={R} fill="none" stroke="rgba(255,255,255,0.14)" strokeWidth="10" />
              <circle cx="55" cy="55" r={R} fill="none" stroke="#f9ab10" strokeWidth="10" strokeLinecap="round"
                strokeDasharray={`${arc * C} ${C}`} className="transition-all duration-700" />
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center">
              <span className="text-[26px] font-bold tabular-nums leading-none">~{pct}%</span>
              <span className="text-[11px] text-white/70 mt-0.5">estimated rate</span>
            </div>
          </div>
          <div className="flex-1 min-w-[240px]">
            <div className="text-[11px] uppercase tracking-[0.14em] font-semibold" style={{ color: '#f9ab10' }}>
              DISHA · WhatsApp acquisition
            </div>
            <h1 className="text-2xl sm:text-3xl font-semibold mt-1">From Google Maps to a WhatsApp conversation</h1>
            <p className="text-sm text-white/70 mt-1 max-w-2xl">
              DISHA finds local shops, messages them on WhatsApp, qualifies the ones who reply and hands them to the team.
            </p>
          </div>
          <button onClick={() => onNavigate('whatsapp-campaign')}
            className="h-10 px-4 rounded-lg text-[13px] font-bold text-[#0a3543] inline-flex items-center gap-1.5 shadow-md hover:brightness-110 cursor-pointer"
            style={{ background: '#f9ab10' }}>
            <span className="material-symbols-outlined text-[18px]">play_arrow</span>Start the live demo
          </button>
        </div>
      </section>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950 border border-rose-800 text-[12.5px] text-rose-200 flex items-center gap-2">
          <span className="material-symbols-outlined text-[18px] text-rose-400">error</span>{error}
        </div>
      )}

      <section className="grid gap-5 md:grid-cols-2">
        <div className="rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-sm">
          <div className="flex items-center gap-2 text-[13px] text-slate-400">
            <span className="h-9 w-9 rounded-lg bg-sky-950 text-sky-300 flex items-center justify-center">
              <span className="material-symbols-outlined text-[20px]">send</span>
            </span>
            Total messages sent
          </div>
          <div className="text-5xl font-semibold tabular-nums mt-3 text-slate-100">{data ? n(sent) : '—'}</div>
          <p className="text-[12px] text-slate-500 mt-2">WhatsApp campaign messages accepted for delivery.</p>
        </div>

        <div className="relative overflow-hidden rounded-2xl border border-amber-700/60 bg-slate-900 p-6 shadow-sm">
          <div className="absolute inset-x-0 top-0 h-1" style={{ background: 'linear-gradient(90deg, #f9ab10, #f472b6)' }} />
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-[13px] text-slate-400">
              <span className="h-9 w-9 rounded-lg bg-amber-950 text-amber-300 flex items-center justify-center">
                <span className="material-symbols-outlined text-[20px]">trending_up</span>
              </span>
              Estimated leads
            </div>
            <span className="px-2.5 py-1 rounded-full text-[11px] font-bold uppercase tracking-wide bg-amber-400/15 text-amber-300 ring-1 ring-amber-500/40">
              Estimated
            </span>
          </div>
          <div className="text-5xl font-semibold tabular-nums mt-3 text-amber-300">{data ? `~${n(leads)}` : '—'}</div>
          <p className="text-[12px] text-slate-500 mt-2">
            About {pct}% of messages sent, a common rule of thumb for WhatsApp outreach to small businesses (2–5%).
            An estimate, not a measured result.
          </p>
        </div>
      </section>

      {/* Messages to estimated leads, drawn to scale. */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-sm">
        <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
          <span className="h-8 w-8 rounded-lg bg-violet-950 text-violet-300 flex items-center justify-center">
            <span className="material-symbols-outlined text-[18px]">filter_alt</span>
          </span>
          From messages to leads
        </h3>
        <div className="mt-4 space-y-3">
          {([
            ['Messages sent', sent, '#38bdf8', 1],
            ['Estimated leads', leads, '#f9ab10', sent ? Math.max(leads / sent, 0.02) : 0],
          ] as const).map(([label, value, colour, width]) => (
            <div key={label}>
              <div className="flex justify-between text-[12.5px] text-slate-400 mb-1">
                <span>{label}{label === 'Estimated leads' && <span className="ml-1.5 text-amber-300 font-semibold">(estimated)</span>}</span>
                <span className="tabular-nums text-slate-200 font-semibold">{data ? n(value) : '—'}</span>
              </div>
              <div className="h-3 rounded-full bg-slate-800 overflow-hidden">
                <div className="h-full rounded-full transition-all duration-700" style={{ width: `${width * 100}%`, background: colour }} />
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-sm">
        <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
          <span className="h-8 w-8 rounded-lg bg-emerald-950 text-emerald-300 flex items-center justify-center">
            <span className="material-symbols-outlined text-[18px]">smartphone</span>
          </span>
          The live demo
        </h3>
        <ol className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {([
            ['campaign', 'First message', 'A campaign goes to the demo phone'],
            ['chat', 'Replies', 'The shop owner answers on WhatsApp'],
            ['fact_check', 'Qualification', 'DISHA asks its questions and collects documents'],
            ['support_agent', 'Handover', 'A person from the team takes over'],
          ] as const).map(([icon, title, note], i) => (
            <li key={title} className="rounded-xl border border-slate-800 bg-slate-950 p-4">
              <div className="flex items-center gap-2 text-slate-200 font-semibold text-[13.5px]">
                <span className="h-6 w-6 rounded-full bg-sky-950 text-sky-300 text-[12px] flex items-center justify-center tabular-nums">{i + 1}</span>
                <span className="material-symbols-outlined text-[18px] text-sky-300">{icon}</span>{title}
              </div>
              <p className="text-[12px] text-slate-500 mt-1.5">{note}</p>
            </li>
          ))}
        </ol>
        <p className="text-[12px] text-slate-500 mt-4">
          {data?.can_send
            ? <>Demo campaigns reach one number only: <b className="text-slate-300">{maskNumber(data.demo_number)}</b>. No one else can be messaged from this account.</>
            : 'No demo number is set on the server yet, so this account cannot send.'}
        </p>
      </section>
    </div>
  );
};
