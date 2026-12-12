import React, { useEffect, useState } from 'react';
import { fetchDemoSummary, type DemoSummary } from '../api/demo';

/**
 * The demo account's estimate on the Applications page (12 Dec 2026): leads to
 * expect from the messages sent (about 3%), always labelled Estimated and set
 * beside the real counts, so a client never takes it for a measured result.
 */
export const EstimatedLeadsCard: React.FC<{ applications: number; leads: number }> = ({ applications, leads }) => {
  const [data, setData] = useState<DemoSummary | null>(null);
  useEffect(() => { fetchDemoSummary().then(setData).catch(() => setData(null)); }, []);
  if (!data) return null;
  const n = (v: number) => v.toLocaleString('en-IN');
  const pct = Math.round(data.lead_rate * 1000) / 10;

  return (
    <section className="rounded-2xl overflow-hidden shadow-md text-white"
      style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 60%, #1d5a6e 100%)' }}>
      <div className="px-5 py-4 flex flex-wrap items-center gap-2.5">
        <span className="h-9 w-9 rounded-lg flex items-center justify-center" style={{ background: '#f9ab10', color: '#0a3543' }}>
          <span className="material-symbols-outlined text-[20px]">trending_up</span>
        </span>
        <div>
          <h2 className="text-[15px] font-semibold">Leads from WhatsApp outreach</h2>
          <p className="text-xs text-white/65">What the messages sent should bring, beside what has come in so far</p>
        </div>
      </div>
      <div className="px-5 pb-5 grid gap-3 grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl bg-white/10 px-4 py-3">
          <div className="text-[12px] text-white/75 flex items-center gap-1.5">
            <span className="material-symbols-outlined text-[16px] text-sky-300">send</span>Messages sent
          </div>
          <div className="text-2xl font-semibold tabular-nums mt-1">{n(data.messages_sent)}</div>
        </div>
        <div className="rounded-xl px-4 py-3 ring-1 ring-amber-300/40" style={{ background: 'rgba(249,171,16,0.16)' }}>
          <div className="flex items-center justify-between gap-2">
            <span className="text-[12px] text-white/80 flex items-center gap-1.5">
              <span className="material-symbols-outlined text-[16px]" style={{ color: '#f9ab10' }}>trending_up</span>Estimated leads
            </span>
            <span className="text-[10.5px] font-bold uppercase tracking-wide px-1.5 py-0.5 rounded bg-amber-400/25 text-amber-100">Estimated</span>
          </div>
          <div className="text-3xl font-bold tabular-nums mt-1" style={{ color: '#fcd27b' }}>~{n(data.estimated_leads)}</div>
          <div className="text-[11px] text-white/60 mt-0.5">about {pct}% of messages sent</div>
        </div>
        <div className="rounded-xl bg-white/10 px-4 py-3">
          <div className="text-[12px] text-white/75 flex items-center gap-1.5">
            <span className="material-symbols-outlined text-[16px] text-emerald-300">assignment_ind</span>Applications so far
          </div>
          <div className="text-2xl font-semibold tabular-nums mt-1">{n(applications)}</div>
        </div>
        <div className="rounded-xl bg-white/10 px-4 py-3">
          <div className="text-[12px] text-white/75 flex items-center gap-1.5">
            <span className="material-symbols-outlined text-[16px] text-violet-300">star</span>Documents submitted so far
          </div>
          <div className="text-2xl font-semibold tabular-nums mt-1">{n(leads)}</div>
        </div>
      </div>
      <p className="px-5 pb-4 -mt-1 text-[11.5px] text-white/55">
        The estimate uses a common rule of thumb for WhatsApp outreach to small businesses (2–5%). It is not a measured result.
      </p>
    </section>
  );
};
