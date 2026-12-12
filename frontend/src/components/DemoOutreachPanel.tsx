import React, { useCallback, useEffect, useState } from 'react';
import type { NavTab } from './Header';
import { fetchDemoSummary, maskNumber, resetDemoChat, type DemoSummary } from '../api/demo';
import { tilt3d } from '../utils/tilt3d';

/**
 * The demo account's part of the dashboard (12 Dec 2026, as asked): the total
 * messages sent with the estimated leads next to it, worked out from the count
 * (about 3%) and always labelled Estimated, and the live demo's actions.
 */
export const DemoOutreachPanel: React.FC<{ onNavigate: (tab: NavTab) => void }> = ({ onNavigate }) => {
  const [data, setData] = useState<DemoSummary | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);

  const load = useCallback(() => { fetchDemoSummary().then(setData).catch(e => setMsg(e.message)); }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);

  const n = (v: number) => v.toLocaleString('en-IN');
  const pct = Math.round((data?.lead_rate ?? 0.03) * 1000) / 10;
  const digits = (data?.demo_number || '').replace(/\D/g, '');

  const reset = async () => {
    setResetting(true);
    try {
      const r = await resetDemoChat();
      setMsg(r.reset ? 'The demo chat starts from the beginning again. Earlier messages are kept.' : (r.reason || 'Nothing to reset.'));
    } catch (e: any) {
      setMsg(e.message);
    } finally {
      setResetting(false);
    }
  };

  return (
    <section className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
      <div {...tilt3d(2)} className="card-3d lg:col-span-7 rounded-2xl border border-slate-800 bg-slate-900 p-5 flex flex-col gap-4">
        <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
          <span className="h-8 w-8 rounded-lg bg-sky-950 text-sky-300 flex items-center justify-center"><span className="material-symbols-outlined text-[18px]">forum</span></span>
          WhatsApp outreach
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div {...tilt3d(6)} className="card-3d-sm rounded-xl border border-slate-800 bg-slate-950 p-4">
            <div className="flex items-center gap-1.5 text-[12px] text-slate-400"><span className="material-symbols-outlined text-[16px] text-sky-400">send</span>Total messages sent</div>
            <div className="text-3xl font-bold tabular-nums text-slate-100 mt-1">{data ? n(data.messages_sent) : '—'}</div>
            <div className="text-[11.5px] text-slate-500 mt-0.5">WhatsApp campaign messages</div>
          </div>
          <div {...tilt3d(6)} className="card-3d-sm rounded-xl border border-amber-800/60 bg-slate-950 p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-[12px] text-slate-400"><span className="material-symbols-outlined text-[16px] text-amber-400">trending_up</span>Estimated leads</span>
              <span className="text-[10.5px] font-bold uppercase tracking-wide px-1.5 py-0.5 rounded bg-amber-950 text-amber-300 ring-1 ring-amber-800">Estimated</span>
            </div>
            <div className="text-3xl font-bold tabular-nums text-amber-400 mt-1">{data ? `~${n(data.estimated_leads)}` : '—'}</div>
            <div className="text-[11.5px] text-slate-500 mt-0.5">about {pct}% of messages sent</div>
          </div>
        </div>
        <p className="text-[11.5px] text-slate-500">
          The estimate uses a common rule of thumb for WhatsApp outreach to small businesses (2–5%). It is not a measured result.
        </p>
      </div>

      <div {...tilt3d(2)} className="card-3d lg:col-span-5 rounded-2xl border border-slate-800 bg-slate-900 p-5 flex flex-col gap-4">
        <h3 className="text-[15px] font-semibold text-slate-100 flex items-center gap-2">
          <span className="h-8 w-8 rounded-lg bg-amber-950 text-amber-300 flex items-center justify-center"><span className="material-symbols-outlined text-[18px]">bolt</span></span>
          Live demo
          {data?.can_send && <span className="ml-auto text-[11.5px] font-normal text-slate-500">to {maskNumber(data.demo_number)} only</span>}
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {([
            { key: 'run', icon: 'play_circle', tint: 'bg-sky-950 text-sky-300', title: 'Run the demo campaign', onClick: () => onNavigate('whatsapp-campaign') },
            { key: 'chat', icon: 'forum', tint: 'bg-emerald-950 text-emerald-300', title: 'Open the demo chat',
              onClick: () => { window.location.hash = digits ? `inbox/${digits}` : 'whatsapp-inbox'; } },
            { key: 'history', icon: 'history', tint: 'bg-violet-950 text-violet-300', title: 'Campaign History', onClick: () => onNavigate('whatsapp-history') },
            { key: 'reset', icon: 'restart_alt', tint: 'bg-amber-950 text-amber-300', title: 'Reset demo chat', onClick: reset, disabled: resetting },
          ]).map(a => (
            <button key={a.key} onClick={a.onClick} disabled={a.disabled} {...tilt3d(6)}
              className="card-3d-sm group flex items-center gap-3 text-left rounded-xl border border-slate-800 bg-slate-950 px-3.5 py-3 hover:border-slate-700 disabled:opacity-50 cursor-pointer disabled:cursor-not-allowed">
              <span className={`h-9 w-9 rounded-xl flex items-center justify-center shrink-0 ${a.tint}`}>
                <span className="material-symbols-outlined text-[18px]">{a.icon}</span>
              </span>
              <span className="text-[13px] font-semibold text-slate-100 flex-1">{a.title}</span>
              <span className="material-symbols-outlined text-[18px] text-slate-600 group-hover:text-slate-300 transition">chevron_right</span>
            </button>
          ))}
        </div>
        {msg && <p className="text-[12px] text-sky-300">{msg}</p>}
      </div>
    </section>
  );
};
