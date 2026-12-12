import React, { useEffect, useState } from 'react';
import { fetchDemoSummary, type DemoSummary } from '../api/demo';

/**
 * The demo account's card on the Applications page (12 Dec 2026, as asked): the
 * campaign messages delivered, and the leads estimated from them beside it,
 * labelled Estimated so it is never taken for a measured result.
 */
export const EstimatedLeadsCard: React.FC = () => {
  const [data, setData] = useState<DemoSummary | null>(null);
  useEffect(() => {
    const load = () => fetchDemoSummary().then(setData).catch(() => setData(null));
    load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, []);
  if (!data) return null;
  const n = (v: number) => v.toLocaleString('en-IN');

  return (
    <section className="rounded-2xl overflow-hidden shadow-md text-white"
      style={{ background: 'linear-gradient(120deg, #0a3543 0%, #16435a 60%, #1d5a6e 100%)' }}>
      <div className="px-5 py-4 flex items-center gap-2.5">
        <span className="h-9 w-9 rounded-lg flex items-center justify-center" style={{ background: '#f9ab10', color: '#0a3543' }}>
          <span className="material-symbols-outlined text-[20px]">trending_up</span>
        </span>
        <div>
          <h2 className="text-[15px] font-semibold">WhatsApp outreach</h2>
          <p className="text-xs text-white/65">Messages delivered and the leads expected from them</p>
        </div>
      </div>
      <div className="px-5 pb-5 grid gap-3 grid-cols-1 sm:grid-cols-2">
        <div className="rounded-xl bg-white/10 px-4 py-3">
          <div className="text-[12px] text-white/75 flex items-center gap-1.5">
            <span className="material-symbols-outlined text-[16px] text-sky-300">send</span>Total messages sent
          </div>
          <div className="text-3xl font-semibold tabular-nums mt-1">{n(data.messages_sent)}</div>
        </div>
        <div className="rounded-xl px-4 py-3 ring-1 ring-amber-300/40" style={{ background: 'rgba(249,171,16,0.16)' }}>
          <div className="flex items-center justify-between gap-2">
            <span className="text-[12px] text-white/80 flex items-center gap-1.5">
              <span className="material-symbols-outlined text-[16px]" style={{ color: '#f9ab10' }}>star</span>Estimated leads
            </span>
            <span className="text-[10.5px] font-bold uppercase tracking-wide px-1.5 py-0.5 rounded bg-amber-400/25 text-amber-100">Estimated</span>
          </div>
          <div className="text-3xl font-bold tabular-nums mt-1" style={{ color: '#fcd27b' }}>~{n(data.estimated_leads)}</div>
        </div>
      </div>
    </section>
  );
};
